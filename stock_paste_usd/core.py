# -*- coding: utf-8 -*-
"""
共通コア: 設定・ストックの保存と一覧・ストック / ペーストの流れ。
DCC 固有の処理は host_*.py（アダプタ）に分けてあり、core.init(host) で差し込む。

アダプタが用意する関数:
  NAME, MATERIAL_TARGETS
  label() / scene_name() / up_and_mpu() / working_space() / main_window()
  selection_names() -> [名前]            選択が無ければ []
  export_usd(path, opts) -> {マテリアル名: 共通マテリアル}
  import_usd(path, mats, opts) -> [作られたルート名]
  notify(text, error=False, big=False)
  （任意）undo_last_paste() / start_timer(fn, sec) / stop_timer()
"""
from __future__ import annotations

import datetime
import getpass
import glob
import json
import os
import re
import shutil
import socket
import sys
import time
import traceback
import uuid

from . import VERSION, lights, usdkit
from .matlang import schema as matlang

host = None                  # host_*.py モジュール


# --------------------------------------------------------------------------------------
# 共通言語（マテリアル）の版合わせ。ストックの中身は常に v2、ホストとのやり取りはホストの版（host.MATLANG）で
# --------------------------------------------------------------------------------------
def _mats_from_host(mats):
    return {k: matlang.from_host(v, host) for k, v in (mats or {}).items()}


def _mats_for_host(mats):
    return {k: matlang.for_host(v, host) for k, v in (mats or {}).items()}


def _materials_json(path, cms, bindings):
    """USD を読めない読み込み側（Unity）向けの materials.json。
    "materials" は v1（v3.x の Unity パッケージが読める形）、"materials_v2" に共通言語 v2 をそのまま入れる"""
    _write_json(path, {"version": 1, "schema": matlang.SCHEMA_VERSION, "working_space": "lin_rec709",
                       "materials": {k: matlang.to_v1(v) for k, v in (cms or {}).items()},
                       "materials_v2": cms or {}, "bindings": bindings or {}})
POLL_SEC = 1.0

ENV_DIR = "STOCK_PASTE_USD_DIR"
CONFIG_DIR = os.path.join(os.path.expanduser("~"), ".stock_paste_usd")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
CONTROLS_FILE = "controls.json"     # 焼き込んだリグのコントローラー（rigbake → 各ツールの apply_controls）
DEFAULT_STOCK_DIR = os.path.join(os.path.expanduser("~"), "stock_paste_usd")

DEFAULT_OPTS = {
    "materials": True, "thumbnail": True, "format": ".usdc", "animation": True,
    "namespace": False, "material_target": "auto", "bundle_textures": True,
    "max_udim": "single", "rig": True, "include_hidden": False,
    "rig_bake": "auto",             # Maya: コンストレインなどで動くリグのジョイントを焼き込む（auto / always / never）
    "render_target": "auto",        # Painter: 貼る先で組むマテリアル（auto / arnold / vray / standard）。cm["render_target"] に入れる
    "native_materials": True,       # 同じツールへ戻すときは、元のマテリアル（ノード構成・全設定）をそのまま使う
    "point_cache": True,            # 頂点アニメーションは USD から直接読む（Maya: フレームごとのメッシュを作らないので速い）
    "paste_instances": True,        # ストックでまとめた同じ形のメッシュを、ツールのインスタンス（形の共有）として貼る
    # 動きの fps がシーンと違うとき（タイムコード = フレーム番号のツール。Blender）:
    #   time   = 秒を保つ（12 fps の 12 フレーム → 24 fps のシーンで 24 フレーム。今までの動き）
    #   scene  = シーンの fps をストックに合わせる（シーンを 12 fps にして 12 フレーム）
    #   frames = フレームをそのまま（fps は変えない。12 フレームとして貼るので、再生は速くなる）
    "paste_fps": "time",
}
PASTE_FPS_MODES = ("time", "scene", "frames")


def _paste_fps_mode():
    m = opt("paste_fps")
    return m if m in PASTE_FPS_MODES else "time"


def _paste_dst_fps(src_fps, animated):
    """prepare_import に渡す dst_fps（None = 時間を伸縮しない）。scene ならここでシーンの fps を変える"""
    if not getattr(host, "TIME_IS_FRAME", False):
        return None
    mode = _paste_fps_mode()
    if animated and src_fps and mode == "scene" and hasattr(host, "set_scene_fps"):
        if abs(host.scene_fps() - float(src_fps)) > 1e-6:
            host.set_scene_fps(float(src_fps))
            log("シーンの fps をストックに合わせました: %g fps" % float(src_fps))
    if animated and mode == "frames":
        return None
    return host.scene_fps()


def _range_fps(src_fps):
    """set_time_range に渡す fps。frames（フレームをそのまま）なら、シーンの fps（= 倍率 1）"""
    if getattr(host, "TIME_IS_FRAME", False) and _paste_fps_mode() == "frames":
        return host.scene_fps()
    return src_fps

_QT = False


def qt():
    """(QtCore, QtGui, QtWidgets) か None（Blender など Qt の無い環境）"""
    global _QT
    if _QT is False:
        try:
            from PySide6 import QtCore, QtGui, QtWidgets
            _QT = (QtCore, QtGui, QtWidgets)
        except Exception:
            try:
                from PySide2 import QtCore, QtGui, QtWidgets
                _QT = (QtCore, QtGui, QtWidgets)
            except Exception:
                _QT = None
    return _QT


def log(msg):
    print("[StockPasteUSD] %s" % msg)


def notify(text, error=False, big=False):
    log(text)
    try:
        if host is not None:
            host.notify(text, error, big)
    except Exception:
        pass


# --------------------------------------------------------------------------------------
# 設定
# --------------------------------------------------------------------------------------
def _read_json(path, default=None):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return default


def _write_json(path, data):
    d = os.path.dirname(path)
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    tmp = "%s.%s.tmp" % (path, uuid.uuid4().hex[:8])
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def load_config():
    cfg = _read_json(CONFIG_FILE, {})
    return cfg if isinstance(cfg, dict) else {}


def save_config(cfg):
    try:
        _write_json(CONFIG_FILE, cfg)
    except Exception as e:
        log("設定を保存できません: %s" % e)


def _host_name():
    return getattr(host, "NAME", "any")


def opt(key):
    return load_config().get("options", {}).get(_host_name(), {}).get(key, DEFAULT_OPTS.get(key))


def set_opt(key, value):
    cfg = load_config()
    cfg.setdefault("options", {}).setdefault(_host_name(), {})[key] = value
    save_config(cfg)


def _is_ascii(p):
    return all(ord(c) < 128 for c in str(p))


def _short_path(p):
    """Windows の短い名前（8.3 形式。日本語のフォルダ名にも半角の別名が付いていることが多い）。無ければそのまま"""
    if os.name != "nt":
        return p
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(str(p), buf, 1024)
        return buf.value if 0 < n < 1024 else p
    except Exception:
        return p


def _ascii_default():
    """ユーザー名が日本語などで、既定の保存先（ユーザーフォルダの下）が半角でないときの保存先"""
    for base in (os.environ.get("PUBLIC"), (os.environ.get("SystemDrive") or "C:") + "\\"):
        if base and _is_ascii(base):
            return os.path.join(base, "stock_paste_usd")
    return DEFAULT_STOCK_DIR


_ROOT_WARNED = set()


def usable_root(d):
    """保存先として使えるパス（Maya / 3ds Max の USD は、半角以外の文字を含むパスを読み書きできない）。
    半角でなければ、Windows の短い名前を使う。それも無ければ None"""
    d = os.path.normpath(os.path.expandvars(os.path.expanduser(d)))
    if os.name != "nt" or _is_ascii(d):
        return d
    if os.path.isdir(d):
        sp = _short_path(d)
        if _is_ascii(sp):
            return os.path.normpath(sp)
    return None


def _resolve_root():
    """各 PC の設定、環境変数、既定値の順。代替先を設定に書き戻さない。"""
    reason = ""
    for raw in (load_config().get("stock_dir"), os.environ.get(ENV_DIR), DEFAULT_STOCK_DIR):
        if not isinstance(raw, str) or not raw.strip():
            continue
        d = os.path.expandvars(os.path.expanduser(raw.strip()))
        drive, tail = os.path.splitdrive(d)
        if (not os.path.isabs(d) or (os.name == "nt" and not drive)
                or re.search(r"%[^%]+%", d) or os.path.isfile(d)):
            reason = "保存先の設定が無効"
            continue
        if drive and not os.path.isdir(drive + os.sep):
            reason = "ドライブ・共有先が未接続"
            continue
        root = usable_root(d)
        if root:
            return root, reason
        reason = "保存先の文字が非対応"
    return os.path.normpath(_ascii_default()), reason


def stock_root():
    root, reason = _resolve_root()
    if reason and (root, reason) not in _ROOT_WARNED:
        _ROOT_WARNED.add((root, reason))
        print("[StockPasteUSD] %s。代替先: %s" % (reason, root))
    return root


def stock_location():
    root, reason = _resolve_root()
    actual = stock_root()
    if actual != root:
        return "一時切替中 " + actual
    return ("%s・代替先 " % reason if reason else "") + root


def set_stock_root(path):
    cfg = load_config()
    if path:
        cfg["stock_dir"] = path
    else:
        cfg.pop("stock_dir", None)
    save_config(cfg)


def _dir(*parts):
    p = os.path.join(stock_root(), *parts)
    if not os.path.isdir(p):
        os.makedirs(p, exist_ok=True)
    return p


def stocks_dir():
    return _dir("stocks")


def texcache_dir():
    return _dir("texcache")


def temp_dir():
    """貼り付け用の一時ファイルの置き場（ストックの保存先と同じドライブ）。1 日以上前の残りは消す"""
    d = _dir(".tmp")
    usdkit.TEMP_DIR = d
    _sweep_leftovers()
    try:
        now = time.time()
        for n in os.listdir(d):
            p = os.path.join(d, n)
            if os.path.isfile(p) and now - os.path.getmtime(p) > 86400:
                os.remove(p)
    except OSError:
        pass
    return d


# --------------------------------------------------------------------------------------
# ストック
# --------------------------------------------------------------------------------------
class Stock(object):
    def __init__(self, path, meta):
        self.path = path
        self.meta = meta

    id = property(lambda s: s.meta.get("id") or os.path.basename(s.path))
    name = property(lambda s: s.meta.get("name") or s.id)
    created = property(lambda s: float(s.meta.get("created") or 0))
    # meta.json は共有フォルダ上の他人が書ける。ファイル名だけを使い、フォルダの外を指せないようにする
    usd_file = property(lambda s: os.path.join(s.path, os.path.basename(str(s.meta.get("file") or "stock.usdc"))))
    app = property(lambda s: (s.meta.get("source") or {}).get("app", ""))

    @property
    def thumb_key(self):
        try:
            return self.path, os.stat(os.path.join(self.path, "thumb.png")).st_mtime_ns
        except OSError:
            return self.path, None

    @property
    def thumb(self):
        p = os.path.join(self.path, "thumb.png")
        return p if os.path.isfile(p) else None

    def tooltip(self):
        src = self.meta.get("source") or {}
        lines = [
            self.name,
            "作成: %s" % datetime.datetime.fromtimestamp(self.created).strftime("%Y/%m/%d %H:%M:%S"),
            "元: %s  %s" % (src.get("label", "?"), src.get("scene", "")),
            "PC: %s / %s" % (src.get("host", "?"), src.get("user", "?")),
            "Up: %s   単位: %s m   作業色空間: %s" % (self.meta.get("up_axis", "?"), self.meta.get("meters_per_unit", "?"),
                                              self.meta.get("working_space", "?")),
            "マテリアル: %s   テクスチャ: %s%s" % (self.meta.get("n_materials", 0), self.meta.get("textures", 0),
                                         "   アニメーション付き" if self.meta.get("animation") else ""),
        ]
        if self.meta.get("material_warning"):
            lines.append("要確認: %s" % self.meta["material_warning"])
        for w in self.meta.get("warnings") or []:
            lines.append("要確認: %s" % w)
        objs = self.meta.get("objects") or []
        objs = [str(o) for o in objs] if isinstance(objs, list) else []
        if self.meta.get("kind") == "material":
            lines.append("マテリアルのストック: オブジェクトを選んでペーストすると、そのツールの標準マテリアルを作って割り当てます")
            if objs:
                lines.append("マテリアル: %s%s" % (", ".join(objs[:6]), " ..." if len(objs) > 6 else ""))
        elif objs:
            lines.append("オブジェクト: %s%s" % (", ".join(objs[:6]), " ..." if len(objs) > 6 else ""))
        return "\n".join(lines)


_LIST_CACHE = {"sig": None, "root": None, "list": []}


def list_stocks(signature=None, force=False):
    """新しい順のストック一覧。フォルダの更新時刻が変わらない限り、前回の結果を使い回す"""
    sig = stocks_signature() if signature is None else signature
    root = sig[0]
    if not force and _LIST_CACHE["sig"] == sig and _LIST_CACHE["root"] == root:
        return list(_LIST_CACHE["list"])
    result = _scan_stocks(root)
    _LIST_CACHE.update(sig=sig, root=root, list=result)
    return list(result)


def _scan_stocks(root):
    result = []
    try:
        entries = list(os.scandir(os.path.join(root, "stocks")))
    except OSError:
        return result
    for e in entries:
        if not e.is_dir() or e.name.startswith("."):
            continue
        meta = _read_json(os.path.join(e.path, "meta.json"))
        if not isinstance(meta, dict) or not meta:
            continue
        try:
            datetime.datetime.fromtimestamp(float(meta.get("created") or 0))
        except (TypeError, ValueError, OSError, OverflowError):
            meta["created"] = 0
        if not isinstance(meta.get("source"), dict):
            meta["source"] = {}
        for field in ("name", "id"):
            if not isinstance(meta.get(field), str):
                meta.pop(field, None)
        if not isinstance(meta["source"].get("app"), str):
            meta["source"]["app"] = ""
        if not isinstance(meta.get("kind"), str):
            meta["kind"] = "model"
        meta["id"] = e.name
        result.append(Stock(e.path, meta))
    result.sort(key=lambda s: s.created, reverse=True)
    return result


def stocks_signature():
    root = stock_root()
    sig = []
    try:
        for e in os.scandir(os.path.join(root, "stocks")):
            if e.is_dir() and not e.name.startswith("."):
                try:
                    st = os.stat(os.path.join(e.path, "meta.json"))
                    sig.append((e.name, st.st_mtime_ns, st.st_size, e.stat().st_mtime_ns))
                except OSError:
                    pass
    except OSError:
        pass
    return root, tuple(sorted(sig))


def get_stock(stock_id):
    stock_id = os.path.basename(str(stock_id or ""))        # ID でフォルダの外を指せないように
    if not stock_id or stock_id.startswith("."):
        return None
    p = os.path.join(stocks_dir(), stock_id)
    meta = _read_json(os.path.join(p, "meta.json"))
    return Stock(p, meta) if meta else None


def latest_stock():
    s = list_stocks()
    return s[0] if s else None


def rename_stock(stock, new_name):
    meta = dict(stock.meta)
    meta["name"] = new_name
    _write_json(os.path.join(stock.path, "meta.json"), meta)
    stock.meta = meta


def delete_stock(stock):
    trash = os.path.join(os.path.dirname(stock.path), ".trash_%s" % uuid.uuid4().hex[:8])
    try:
        os.rename(stock.path, trash)
    except OSError:
        trash = stock.path
    shutil.rmtree(trash, ignore_errors=True)
    _gc_texcache()


TEXCACHE_GRACE_SEC = 3600.0


def _gc_texcache():
    """どのストックからも使われなくなったテクスチャキャッシュを消す。
    消しすぎないように: ストックのフォルダが読めない・meta.json が読めないもの（別の PC が書いている途中・
    ネットワークの一時的な失敗）があるときは何もしない。最近使われたキャッシュ（作成中のストックが使っているかも
    しれない）も残す"""
    try:
        used = set()
        for e in os.scandir(stocks_dir()):          # 読めなければ例外 → 何も消さない
            if not e.is_dir():
                continue
            if e.name.startswith("."):
                if _STOCK_TMP_RE.match(e.name) and time.time() - e.stat().st_mtime < 86400:
                    return                          # ストックの作成中（.<id>）: 使うキャッシュがまだ分からない
                continue
            meta = _read_json(os.path.join(e.path, "meta.json"))
            if not isinstance(meta, dict):
                return
            used.update(meta.get("tex_dirs") or [])
        now = time.time()
        for e in os.scandir(texcache_dir()):
            if e.is_dir() and e.name not in used and now - e.stat().st_mtime > TEXCACHE_GRACE_SEC:
                shutil.rmtree(e.path, ignore_errors=True)
    except Exception:
        pass


def sanitize(name):
    n = re.sub(r"[^0-9A-Za-z_]", "_", name or "")
    if not n or n[0].isdigit():
        n = "stock_" + n
    return n


def _auto_name(names):
    if not names:
        return "stock"
    return names[0] if len(names) == 1 else "%s +%d" % (names[0], len(names) - 1)


# --------------------------------------------------------------------------------------
# ストック / ペースト
# --------------------------------------------------------------------------------------
def _material_warning(options, stage, info):
    if not options.get("materials") or options.get("anim_only"):
        return ""
    if stage.get("meshes") and not info.get("materials"):
        return "メッシュに共通マテリアルを保存できませんでした。元の材質と割り当てを確認してください。"
    if info.get("missing"):
        return "画像が %d 件見つかりません。" % len(info["missing"])
    return ""


def _host_ready():
    """ホストに必要な準備が済んでいるか（Unreal: USD Importer。無効なら有効にして再起動を勧める）。
    ready を持たないホストはいつでも True"""
    f = getattr(host, "ready", None)
    try:
        return True if f is None else bool(f())
    except Exception as e:
        log("準備の確認に失敗: %s" % e)
        return True


def stock_copy(name=None, **over):
    """選択をストック。戻り値: Stock または None"""
    if _hot_reload():
        return sys.modules[__name__].stock_copy(name, **over)
    if not _host_ready():
        return None
    o = {k: opt(k) for k in DEFAULT_OPTS}
    o.update({k: v for k, v in over.items() if v is not None})
    if o["format"] not in (".usdc", ".usda"):
        o["format"] = ".usdc"
    try:
        names = host.selection_names()
    except Exception:
        names = []
    if not names:
        notify(getattr(host, "NO_SELECTION_MSG", "オブジェクトを選択してください"), error=True)
        return None
    name = (name or "").strip() or _auto_name(names)
    sid = "%s_%s" % (datetime.datetime.now().strftime("%Y%m%d_%H%M%S"), uuid.uuid4().hex[:6])
    tmp_dir = os.path.join(stocks_dir(), "." + sid)
    os.makedirs(tmp_dir, exist_ok=True)
    usd_name = "stock" + o["format"]
    usd_path = os.path.join(tmp_dir, usd_name)
    # ツールの書き出し先は別名にして、仕上げ（マテリアル・同じ形のまとめ）の結果を stock.* として新しく書き出す
    export_path = os.path.join(tmp_dir, "_export" + o["format"])
    try:
        t0 = time.time()
        o["name"] = name
        mats = _mats_from_host(host.export_usd(export_path, o) or {})
        if not os.path.isfile(export_path):
            raise RuntimeError("USD が書き出されませんでした")
        anim_only = bool(over.get("anim_only"))
        if anim_only:
            # 動きだけ: 形・マテリアルを取り除く（仕上げで新しいファイルとして書き出すので、容量も小さくなる）
            n_skel, n_xf = usdkit.strip_to_animation(export_path)
            if not n_skel and not n_xf:
                raise RuntimeError("動きがありません（スケルトンのアニメーション・動くオブジェクトが見つかりません）")
            log("動きだけストック: スケルトン %d / 動くオブジェクト %d" % (n_skel, n_xf))
        t1 = time.time()
        ws = host.working_space()
        dirs = []
        try:
            dirs = [d for d in (host.texture_search_dirs() if hasattr(host, "texture_search_dirs") else []) if d and os.path.isdir(d)]
        except Exception:
            pass
        # コントローラー付きのリグはストック単体で移動できるよう画像も同じフォルダに収める。
        portable = bool(o.get("rig_controls") and o["materials"] and o["bundle_textures"] and not anim_only)
        cache = os.path.join(tmp_dir, "textures") if portable else texcache_dir()
        info = usdkit.finalize_stock(export_path, mats if o["materials"] else None, ws, cache, tmp_dir,
                                     bundle=bool(o["bundle_textures"]), search_dirs=dirs, out_path=usd_path)
        if portable:
            info["tex_dirs"] = []  # 共有キャッシュの回収対象に含めない
        if info.get("instances"):
            log("同じ形のメッシュをまとめました: %d 個 → 原型 %d 個" % (info["instances"], info.get("prototypes", 0)))
        _remove_quietly(export_path)
        if o.get("light_specs"):
            # ライト: ツールの書き出しはライトを書かないので、このツールが UsdLux として書く（IES・HDRI は texcache へ）
            try:
                li = lights.write_lights(usd_path, o["light_specs"], texcache_dir(), tmp_dir,
                                         bundle=bool(o["bundle_textures"]), search_dirs=dirs, fps=o.get("light_fps"),
                                         src_up=o.get("light_src_up"))
                info["tex_dirs"] = sorted(set(info.get("tex_dirs") or []) | set(li["tex_dirs"]))
                log("ライトを書きました: %d 個（ファイル %d）" % (li["lights"], li["files"]))
                if li["missing"]:
                    notify("ライトのファイル（IES・HDRI）が %d 個見つかりません: %s" % (
                        len(li["missing"]), ", ".join(os.path.basename(m) for m in li["missing"][:5])), error=True)
            except Exception:
                log("ライトを書けません:\n" + traceback.format_exc())
        for a_, b_ in info.get("relinked", []):
            log("テクスチャの場所を補いました: %s -> %s" % (a_, b_))
        if info.get("missing"):
            notify("テクスチャが %d 個見つかりません（貼り付け先では表示されません）: %s" % (
                len(info["missing"]), ", ".join(os.path.basename(m) for m in info["missing"][:5])), error=True)
        try:   # USD のブレンドシェイプ・頂点カラーを読めない読み込み側（Unity 2022 以前）用
            usdkit.write_mesh_extras(usd_path, os.path.join(tmp_dir, "mesh_extras.json"))   # + mesh_extras.bin
            usdkit.write_visible_layer(usd_path, os.path.join(tmp_dir, "visible.usda"))   # 非表示を外したレイヤー（Unity 用）
        except Exception as e:
            log("ブレンドシェイプ・頂点カラーの書き出しをスキップ: %s" % e)
        t2 = time.time()
        thumb_later = False
        if o["thumbnail"] and not anim_only:
            try:
                png = os.path.join(tmp_dir, "thumb.png")
                done = False
                if hasattr(host, "render_thumbnail"):       # Qt の無いツール（Blender）は自前で描く
                    try:
                        done = bool(host.render_thumbnail(usd_path, png)) and os.path.isfile(png)
                    except Exception:
                        done = False
                if not done:
                    thumb_later = True                      # USD から直接描くものは、ストックの後に裏で描く（待たせない）
            except Exception:
                log("サムネイルを作れませんでした:\n" + traceback.format_exc())
        t3 = time.time()
        si = usdkit.stage_info(usd_path)
        meta = {
            "id": sid, "name": name, "created": time.time(), "file": usd_name, "version": VERSION,
            "objects": names, "up_axis": si["up_axis"], "meters_per_unit": si["meters_per_unit"],
            "working_space": ws, "materials": bool(o["materials"]), "n_materials": info["materials"],
            "textures": info["textures"], "tex_dirs": info["tex_dirs"], "instances": int(info.get("instances") or 0),
            "animation": bool(o["animation"]) and si["animated"],
            "time": si.get("time") if (bool(o["animation"]) and si["animated"]) else None,
            "kind": "animation" if anim_only else "model",
            "cameras": int(si.get("cameras") or 0), "locators": int(si.get("locators") or 0),
            "lights": int(si.get("lights") or 0),
            "source": {"app": _host_name(), "label": host.label(), "scene": host.scene_name(),
                       "host": socket.gethostname(), "user": getpass.getuser()},
        }
        if meta["lights"]:
            # USD のライトを読めないツール（Unity）向けに、ライトを JSON でも置いておく
            try:
                _write_json(os.path.join(tmp_dir, "lights.json"), {"version": 1, "up_axis": si["up_axis"],
                                                                   "meters_per_unit": si["meters_per_unit"],
                                                                   "lights": lights.lights_json(usd_path)})
            except Exception:
                log("lights.json を書けません:\n" + traceback.format_exc())
        warning = _material_warning(o, si, info)
        if warning:
            meta["material_warning"] = warning
        # アダプタが書き出しの間に見つけた問題（失われたかもしれない情報）。黙って成功扱いにしない
        host_warnings = [str(w) for w in (o.get("warnings") or []) if w]
        if host_warnings:
            meta["warnings"] = host_warnings
            warning = " ".join([warning] + host_warnings).strip()
        if o.get("rig_controls") and not anim_only:
            # 焼き込んだリグのコントローラー（形と動かすボーン）。貼る側がボーンに形を付ける
            _write_json(os.path.join(tmp_dir, CONTROLS_FILE), o["rig_controls"])
            meta["controls"] = len(o["rig_controls"].get("controls") or [])
        if info.get("cms"):
            # USD を読めないツール（Unity）向けに、共通マテリアルを JSON でも置いておく（パスはストックからの相対）
            _materials_json(os.path.join(tmp_dir, "materials.json"), info["cms"], info.get("bindings"))
        _write_json(os.path.join(tmp_dir, "meta.json"), meta)
        final = os.path.join(stocks_dir(), sid)
        os.rename(tmp_dir, final)
        if thumb_later:
            _thumbnail_async(os.path.join(final, usd_name), os.path.join(final, "thumb.png"), info.get("colors"))
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        log("ストックに失敗しました\n" + traceback.format_exc())
        # アダプタが書き出しの間に足した問題（例: Max でインスタンスに戻せず、シーンが変わったまま）は、失敗しても必ず知らせる
        # （2026-12-19 自動レビュー 2153 No.1: meta.json の保存などで後から失敗すると、失敗の知らせだけになっていた）
        extra = [str(w) for w in (o.get("warnings") or []) if w]
        notify("ストックに失敗しました（詳細はスクリプトエディタ / リスナー / コンソール）%s"
               % ("  " + " ".join(extra) if extra else ""), error=True)
        return None
    log("ストック: %s  書き出し %.2fs / マテリアル・テクスチャ %.2fs / サムネイル %.2fs  -> %s"
        % (name, t1 - t0, t2 - t1, t3 - t2, final))
    if warning:
        notify("ストックを保存しました（要確認）: %s  %s" % (name, warning), error=True)
    else:
        notify("ストックしました: %s" % name)
    _refresh_ui()
    return Stock(final, meta)


# --------------------------------------------------------------------------------------
# マテリアルのストック（Painter などのテクスチャ → 各ツールの標準マテリアル）
# --------------------------------------------------------------------------------------
def stock_materials(name=None, **over):
    """
    ツールが書き出したテクスチャを「マテリアルだけのストック」にする（メッシュ無し）。
    host.export_material_set(tex_dir, o) -> (mats {名前: 共通マテリアル}, hints {名前: [メッシュ名]})
    貼り付けると、選んだオブジェクトにそのツールの標準マテリアルを作って割り当てる（assign_material_stock）
    """
    if _hot_reload():
        return sys.modules[__name__].stock_materials(name, **over)
    if not hasattr(host, "export_material_set"):
        notify("このツールではマテリアルをストックできません", error=True)
        return None
    o = {k: opt(k) for k in DEFAULT_OPTS}
    o.update({k: v for k, v in over.items() if v is not None})
    sid = "%s_%s" % (datetime.datetime.now().strftime("%Y%m%d_%H%M%S"), uuid.uuid4().hex[:6])
    tmp_dir = os.path.join(stocks_dir(), "." + sid)
    os.makedirs(tmp_dir, exist_ok=True)
    usd_path = os.path.join(tmp_dir, "stock.usdc")
    export_path = os.path.join(tmp_dir, "_export.usdc")
    try:
        t0 = time.time()
        mats, hints = host.export_material_set(os.path.join(tmp_dir, "textures"), o)
        mats = _mats_from_host(mats)
        if not mats:
            raise RuntimeError("書き出せるテクスチャがありません")
        name = (name or "").strip() or (host.scene_name() if hasattr(host, "scene_name") else "") or "materials"
        if name in ("untitled", "名称未設定"):
            name = _auto_name(list(mats))
        up, mpu = host.up_and_mpu()
        usdkit.write_material_scope(export_path, list(mats), up, mpu)
        t1 = time.time()
        info = usdkit.finalize_stock(export_path, mats, host.working_space(), texcache_dir(), tmp_dir,
                                     bundle=bool(o["bundle_textures"]), instance=False, out_path=usd_path,
                                     keep_unbound=True)
        _remove_quietly(export_path)
        meta = {
            "id": sid, "name": name, "created": time.time(), "file": "stock.usdc", "version": VERSION,
            "objects": sorted(mats), "up_axis": up, "meters_per_unit": mpu, "working_space": host.working_space(),
            "materials": True, "n_materials": info["materials"], "textures": info["textures"],
            "tex_dirs": info["tex_dirs"], "instances": 0, "animation": False, "time": None, "kind": "material",
            "mesh_hints": {k: list(v) for k, v in (hints or {}).items()},
            "source": {"app": _host_name(), "label": host.label(), "scene": host.scene_name(),
                       "host": socket.gethostname(), "user": getpass.getuser()},
        }
        _materials_json(os.path.join(tmp_dir, "materials.json"), info.get("cms") or {}, {})
        _write_json(os.path.join(tmp_dir, "meta.json"), meta)
        try:
            _material_swatch(os.path.join(tmp_dir, "thumb.png"), info.get("cms") or {}, tmp_dir, info.get("colors"))
        except Exception:
            log("マテリアルのサムネイルを作れませんでした:\n" + traceback.format_exc())
        final = os.path.join(stocks_dir(), sid)
        os.rename(tmp_dir, final)
    except Exception:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        log("マテリアルのストックに失敗しました\n" + traceback.format_exc())
        notify("マテリアルのストックに失敗しました（詳細はログ）", error=True)
        return None
    log("マテリアルをストック: %s  テクスチャ書き出し %.2fs / 仕上げ %.2fs  (マテリアル %d・テクスチャ %d) -> %s"
        % (name, t1 - t0, time.time() - t1, info["materials"], info["textures"], final))
    notify("マテリアルをストックしました: %s（%d 個）。ほかのツールでオブジェクトを選んでペーストすると割り当てます"
           % (name, info["materials"]))
    _refresh_ui()
    return Stock(final, meta)


def _material_swatch(png, cms, stock_dir, colors=None):
    """マテリアルのストックのサムネイル: ベースカラーの画像（無ければ色）を最大 4 つ並べる"""
    q_ = qt()
    if q_ is None:
        return False
    QtCore, QtGui = q_[0], q_[1]
    size = 256
    img = QtGui.QImage(size, size, QtGui.QImage.Format_RGB32)
    img.fill(QtGui.QColor(40, 40, 40))
    names = sorted(cms)[:4]
    if not names:
        return False
    n = 1 if len(names) == 1 else 2
    cell = size // n
    p = QtGui.QPainter(img)
    try:
        for i, k in enumerate(names):
            x, y = (i % n) * cell, (i // n) * cell
            bc = cms[k].get("base_color") or {}
            f = ((bc.get("tex") or {}).get("file") or "")
            if f and not os.path.isabs(f):
                f = os.path.normpath(os.path.join(stock_dir, f))
            f = usdkit.first_tile(f) if "<UDIM>" in f else f
            q = QtGui.QImage(f) if f and os.path.isfile(f) else QtGui.QImage()
            if not q.isNull():
                p.drawImage(QtCore.QRect(x, y, cell, cell), q.scaled(cell, cell, QtCore.Qt.IgnoreAspectRatio,
                                                                     QtCore.Qt.SmoothTransformation))
            else:
                v = bc.get("value") or [0.8, 0.8, 0.8]
                c = [int(255 * max(0.0, min(1.0, x_)) ** (1 / 2.2)) for x_ in v[:3]]
                p.fillRect(QtCore.QRect(x, y, cell, cell), QtGui.QColor(*c))
    finally:
        p.end()
    return img.save(png)


# 各ツールの既定のマテリアル名（照合キー）。新しく作ったオブジェクトにも付いているので、名前の一致だけでは決めない
DEFAULT_MATERIAL_KEYS = {"lambert1", "initialshadinggroup", "openpbrshader1", "standardsurface1", "defaultmaterial",
                         "material", "none", "default", "physicalmaterial", "01default", "02default"}


def match_material_targets(targets, mats, hints=None):
    """
    割り当て先（オブジェクト / マテリアルの枠）→ ストックのマテリアルの対応。
      1. 今付いているマテリアル名が同じ（Painter のテクスチャセット名は元のマテリアル名）
      2. オブジェクト名が、そのテクスチャセットのメッシュ名と同じ
      3. ストックのマテリアルが 1 つだけなら、それ
    戻り値: (plan [(target, key)], unmatched [target])
    """
    by_mesh, many = {}, set()
    for mk, meshes in (hints or {}).items():
        for m in meshes or []:
            k = usdkit.nkey(m.split("|")[-1].split(":")[-1])
            if k in by_mesh and by_mesh[k] != usdkit.nkey(mk):
                many.add(k)             # 複数のテクスチャセットにまたがるメッシュは、名前だけでは決めない
            by_mesh[k] = usdkit.nkey(mk)
    for k in many:
        by_mesh.pop(k, None)
    single = next(iter(mats)) if len(mats) == 1 else None
    plan, unmatched = [], []
    for t in targets:
        key, fallback = None, None
        for nm in t.get("material") or []:
            k = usdkit.nkey(nm.split(":")[-1])
            if k in mats:
                if k in DEFAULT_MATERIAL_KEYS:
                    fallback = fallback or k     # 既定のマテリアル名（lambert1 など）は、メッシュ名で決まらないときだけ使う
                else:
                    key = k
                    break
        if key is None:
            for nm in t.get("objects") or [t.get("object") or ""]:
                k = by_mesh.get(usdkit.nkey(nm.split("|")[-1].split(":")[-1]))
                if k in mats:
                    key = k
                    break
        if key is None:
            key = fallback or single
        if key is None:
            unmatched.append(t)
        else:
            plan.append((t, key))
    return plan, unmatched


def _ask_material(mats, unmatched):
    """対応の分からないものに割り当てるマテリアルを聞く（Qt の無いツールは None = 聞けない）"""
    q_ = qt()
    if q_ is None:
        return None
    QtWidgets = q_[2]
    parent = None
    try:
        parent = host.main_window()
    except Exception:
        pass
    names = sorted(mats, key=lambda k: mats[k].get("name") or k)
    items = [mats[k].get("name") or k for k in names] + ["（割り当てない）"]
    objs = sorted(set(t.get("object") or "" for t in unmatched))
    text, ok = QtWidgets.QInputDialog.getItem(
        parent, "Stock Paste USD",
        "どのマテリアルか分からないオブジェクトがあります（%d 個: %s%s）。\n割り当てるマテリアル:" % (
            len(objs), ", ".join(o_.split("|")[-1] for o_ in objs[:4]), " ほか" if len(objs) > 4 else ""),
        items, 0, False)
    if not ok or text == items[-1]:
        return False
    return names[items.index(text)]


def assign_material_stock(stock, quiet=False):
    """マテリアルのストックを、選んだオブジェクトに割り当てる（そのツールの標準マテリアルを作る）"""
    if isinstance(stock, str):
        stock = get_stock(stock)
    t0 = time.time()
    try:
        mats = _mats_for_host(usdkit.read_materials(stock.usd_file, host.working_space()))
    except Exception:
        log("マテリアルを読めません\n" + traceback.format_exc())
        notify("マテリアルを読めません（詳細はログ）", error=True)
        return []
    if not mats:
        notify("このストックにはマテリアルがありません", error=True)
        return []
    hints = stock.meta.get("mesh_hints") or {}
    try:
        if hasattr(host, "assign_material_stock"):          # ツール独自（Painter: テクスチャセットに塗りつぶしレイヤー）
            done = host.assign_material_stock(mats, hints, stock) or []
        elif hasattr(host, "material_targets") and hasattr(host, "assign_materials"):
            targets = host.material_targets()
            if not targets:
                notify("マテリアルを割り当てるオブジェクトを選択してください（何も選ばずに使うには、一覧の右クリック →「マテリアルを作るだけ」）",
                       error=True)
                return []
            plan, unmatched = match_material_targets(targets, mats, hints)
            if unmatched:
                k = _ask_material(mats, unmatched)
                if k is None:                                # 聞けないツール: 最初のマテリアル
                    k = sorted(mats)[0]
                    notify("対応の分からないオブジェクト %d 個に「%s」を割り当てました" % (len(unmatched), mats[k].get("name") or k))
                if k:
                    plan += [(t, k) for t in unmatched]
            done = host.assign_materials(plan, mats, stock) or []
        else:
            notify("このツールはマテリアルのストックの割り当てに対応していません", error=True)
            return []
    except Exception:
        log("マテリアルを割り当てられません\n" + traceback.format_exc())
        notify("マテリアルを割り当てられません（詳細はログ）", error=True)
        return []
    log("マテリアルを割り当て: %s  %d 個 / %.2fs" % (stock.name, len(done), time.time() - t0))
    if not quiet:
        notify("マテリアルを割り当てました: %s（%d 個）" % (stock.name, len(done)))
    return done


def build_material_stock(stock):
    """マテリアルのストックから、割り当てずにマテリアルだけを作る"""
    if isinstance(stock, str):
        stock = get_stock(stock)
    mats = _mats_for_host(usdkit.read_materials(stock.usd_file, host.working_space()))
    if not hasattr(host, "assign_materials"):
        notify("このツールでは使えません", error=True)
        return []
    done = host.assign_materials([(None, k) for k in mats], mats, stock) or []
    notify("マテリアルを作りました: %d 個" % len(done))
    return done


def _remove_quietly(path):
    """開いたままで消せないとき（Windows で USD が読み込み中など）は、あとで消す"""
    try:
        os.remove(path)
    except OSError:
        _LEFTOVERS.append(path)


_LEFTOVERS = []


def _sweep_leftovers():
    for p in list(_LEFTOVERS):
        try:
            if os.path.exists(p):
                os.remove(p)
            _LEFTOVERS.remove(p)
        except OSError:
            pass
    try:   # 前回までに消せなかった書き出しの残り（1 時間以上前のもの）
        now = time.time()
        for p in glob.glob(os.path.join(stocks_dir(), "*", "_export.usd*")):
            if now - os.path.getmtime(p) > 3600:
                os.remove(p)
        # 途中で落ちたストックの作成フォルダ（.<id>）・消し損ねた削除済みのストック（.trash_*）。1 日以上前のものだけ
        for e in os.scandir(stocks_dir()):
            if (e.is_dir() and (_STOCK_TMP_RE.match(e.name) or e.name.startswith(".trash_"))
                    and now - e.stat().st_mtime > 86400):
                shutil.rmtree(e.path, ignore_errors=True)
    except Exception:
        pass


_STOCK_TMP_RE = re.compile(r"^\.\d{8}_\d{6}_[0-9a-f]{6}$")


def _thumbnail_async(usd_path, png, colors):
    """サムネイルを別スレッドで描く（大きな背景では 1 秒近くかかるため、ストック自体はすぐ終わらせる）"""
    import threading

    def work():
        try:
            usdkit.render_thumbnail(usd_path, png, colors)
        except Exception:
            log("サムネイルを作れませんでした:\n" + traceback.format_exc())
    th = threading.Thread(target=work, name="StockPasteUSD-thumb", daemon=True)
    th.start()
    _THUMB_THREADS.append(th)
    del _THUMB_THREADS[:-4]


_THUMB_THREADS = []


def wait_thumbnails(timeout=10.0):
    """裏で描いているサムネイルを待つ（テストやバッチ処理の終了前に）"""
    for th in list(_THUMB_THREADS):
        th.join(timeout)


def stock_animation(name=None):
    """選んだキャラ（スケルトン）の動きだけをストックする（形・マテリアルは入れない）"""
    return stock_copy(name, materials=False, rig=True, animation=True, anim_only=True)


def paste_animation(stock, quiet=False):
    """動きのストックを、選んでいるキャラに付ける（ボーン・ブレンドシェイプ・オブジェクトを名前で対応付ける）"""
    if not hasattr(host, "apply_animation"):
        notify("このツールは「動きだけ貼る」に対応していません", error=True)
        return []
    if not _host_ready():
        return []
    targets = host.selection_names() if hasattr(host, "selection_names") else []
    if not targets:
        notify("動きを付けるキャラを選んでからペーストしてください", error=True)
        return []
    try:
        t0 = time.time()
        temp_dir()
        up, mpu = host.up_and_mpu()
        data = usdkit.read_animation(stock.usd_file, up, mpu, unique_joints=bool(getattr(host, "UNIQUE_JOINT_NAMES", False)))
        t1 = time.time()
        rep = host.apply_animation(data, {"stock": stock}) or {}
        tr = stock.meta.get("time")
        if tr and hasattr(host, "set_time_range"):
            try:
                host.set_time_range(float(tr[0]), float(tr[1]), float(_range_fps(float(tr[2] or 24.0))))
            except Exception as e:
                log("再生範囲を設定できません: %s" % e)
        t2 = time.time()
    except Exception:
        log("動きを付けられませんでした: %s\n%s" % (stock.name, traceback.format_exc()))
        notify("動きを付けられませんでした（詳細はスクリプトエディタ / リスナー / コンソール）", error=True)
        return []
    log("動きを付けました: %s  読み取り %.2fs / 適用 %.2fs  ボーン %d / ブレンドシェイプ %d / オブジェクト %d（見つからない名前 %d）"
        % (stock.name, t1 - t0, t2 - t1, rep.get("joints", 0), rep.get("shapes", 0), rep.get("xforms", 0), len(rep.get("missing", []))))
    if rep.get("missing"):
        log("対応する名前が見つからなかったもの: %s" % ", ".join(rep["missing"][:20]))
    if not quiet:
        notify("動きを付けました: %s" % stock.name)
    return rep


def _point_cache_mode(stock):
    """頂点アニメーションの扱い（usdkit.prepare_import の point_cache）。
    retarget（Blender）は読む先の付け替えなので常に行う。deformer（Maya）は設定で切れる"""
    mode = getattr(host, "POINT_CACHE", False)
    if not mode or not stock.meta.get("animation"):
        return False
    if mode == "retarget":
        return mode
    return mode if opt("point_cache") is not False else False


def paste_stock(stock, namespace=None, quiet=False, include=None):
    """ストックを今のシーンへ読み込む。戻り値: 作られたルートノード名
    include: 一部だけ貼るときの、プリムのパスのリスト（その子・親も入る）"""
    if _hot_reload():
        return sys.modules[__name__].paste_stock(getattr(stock, "id", stock), namespace, quiet, include)
    if isinstance(stock, str):
        stock = get_stock(stock)
    if stock is None:
        notify("ストックがありません", error=True)
        return []
    if not _host_ready():
        return []
    if not os.path.isfile(stock.usd_file):
        notify("ファイルが見つかりません: %s" % stock.usd_file, error=True)
        return []
    if stock.meta.get("kind") == "animation":
        return paste_animation(stock, quiet)
    if stock.meta.get("kind") == "material":
        return assign_material_stock(stock, quiet)
    if namespace is None:
        namespace = opt("namespace")
    tmp = None
    try:
        t0 = time.time()
        temp_dir()
        up, mpu = host.up_and_mpu()
        if hasattr(host, "paste_units"):
            # 単位を持たないツール（Nuke）: ストックごとに単位を選ぶ（3D トラッキングは元のツールの数値のまま）
            up, mpu = host.paste_units(stock, up, mpu)
        with_mats = bool(stock.meta.get("materials", True))
        mats = _mats_for_host(usdkit.read_materials(stock.usd_file, host.working_space())) if with_mats else {}
        if getattr(host, "NATIVE_USD", False):
            # USD をそのまま読むツール（Nuke など）: マテリアルは USD のものを使い、ファイルは参照し続ける
            mats, path = {}, stock.usd_file
            src_mpu = float(stock.meta.get("meters_per_unit") or mpu)
            if stock.meta.get("up_axis", up) != up or abs(src_mpu - mpu) > 1e-9:
                path = os.path.join(stock.path, "stock_%sup_%g.usdc" % (up, mpu))
                if not os.path.isfile(path):
                    usdkit.prepare_import(stock.usd_file, up, mpu, strip_materials=False, out_path=path)
        else:
            src_fps = (stock.meta.get("time") or [None, None, None])[2]
            if not src_fps and stock.meta.get("animation"):
                try:
                    src_fps = (usdkit.stage_info(stock.usd_file).get("time") or [None, None, None])[2]
                except Exception:
                    src_fps = None
            tmp = path = usdkit.prepare_import(stock.usd_file, up, mpu, strip_materials=set(mats) if mats else False,
                                               unique_joints=bool(getattr(host, "UNIQUE_JOINT_NAMES", False)),
                                               skip_hidden=not opt("include_hidden"),
                                               dst_fps=_paste_dst_fps(src_fps, bool(stock.meta.get("animation"))),
                                               include=include,
                                               point_cache=_point_cache_mode(stock),
                                               lens_mm=bool(getattr(host, "USD_LENS_MM", False)),
                                               ascii_materials=bool(getattr(host, "ASCII_NAMES_ONLY", False)))
        light_list = []
        if stock.meta.get("lights"):
            # ライトは各ツールの USD 読み込みに作らせず、このツールがそのツール（レンダラー）のライトとして作る
            try:
                light_list = lights.read_lights(path)
                if light_list and hasattr(host, "create_lights") and not getattr(host, "NATIVE_USD", False):
                    lights.strip_file(path)
            except Exception:
                log("ライトを読めません:\n" + traceback.format_exc())
                light_list = []
        t1 = time.time()
        o = {"namespace": stock.name if namespace else None, "animation": bool(stock.meta.get("animation")),
             "material_target": opt("material_target"), "stock": stock,
             "native_materials": opt("native_materials") is not False, "include": include, "instance_groups": [],
             "lights": light_list if hasattr(host, "create_lights") else []}
        if stock.meta.get("instances", 1) and opt("paste_instances") is not False and hasattr(host, "share_instances"):
            o["instance_groups"] = usdkit.instance_groups(stock.usd_file)
        new = host.import_usd(path, mats, o) or []
        if o.get("cancelled"):          # 読み込みの設定の画面で取り消した
            return []
        # アニメーションの範囲をシーンの再生範囲に入れる（元と同じ長さで再生できるように）
        if o["animation"] and hasattr(host, "set_time_range"):
            tr = stock.meta.get("time")
            if not tr:
                try:
                    tr = usdkit.stage_info(stock.usd_file).get("time")
                except Exception:
                    tr = None
            if tr:
                try:
                    host.set_time_range(float(tr[0]), float(tr[1]), float(_range_fps(float(tr[2] or 24.0))))
                except Exception as e:
                    log("再生範囲を設定できません: %s" % e)
        # 焼き込んだリグのコントローラー: 形をボーンに付ける（ボーンを選んで回せるように）
        if stock.meta.get("controls") and hasattr(host, "apply_controls") and include is None:
            try:
                from . import controls as _ctl
                cd = _ctl.load(stock)
                if cd:
                    n_c = host.apply_controls(cd, new, o)
                    log("コントローラーをボーンに付けました: %d / %d 個" % (n_c or 0, len(cd["controls"])))
            except Exception:
                log("コントローラーを付けられません:\n" + traceback.format_exc())
        t2 = time.time()
    except Exception:
        log("ペーストに失敗しました: %s\n%s" % (stock.name, traceback.format_exc()))
        notify("ペーストに失敗しました（詳細はスクリプトエディタ / リスナー / コンソール）", error=True)
        return []
    finally:
        if tmp:
            usdkit.remove_temp(tmp)
    log("ペースト: %s  準備 %.2fs / 読み込み・マテリアル %.2fs  -> %s%s" % (
        stock.name, t1 - t0, t2 - t1, ", ".join(new[:20]), " ほか %d 個" % (len(new) - 20) if len(new) > 20 else ""))
    if not quiet:
        notify("ペーストしました: %s" % stock.name)
    return new


def paste_latest():
    if _hot_reload():
        return sys.modules[__name__].paste_latest()
    s = latest_stock()
    if s is None:
        notify("ストックがありません", error=True)
        return []
    return paste_stock(s)


# --------------------------------------------------------------------------------------
# ポーリング
# --------------------------------------------------------------------------------------
_TIMER = None
_BUSY = False
_UI_REFRESH = None           # ui / Blender パネルが登録する再描画関数


def set_ui_refresh(fn):
    global _UI_REFRESH
    _UI_REFRESH = fn


def _refresh_ui(force=True):
    try:
        if _UI_REFRESH:
            _UI_REFRESH(force)
    except Exception:
        pass


def poll():
    global _BUSY
    if _BUSY or host is None:
        return
    _BUSY = True
    try:
        _refresh_ui(False)
    except Exception:
        log("poll error:\n" + traceback.format_exc())
    finally:
        _BUSY = False


def start_polling():
    global _TIMER
    stop_polling()
    if hasattr(host, "start_timer"):
        host.start_timer(poll, POLL_SEC)
        _TIMER = "host"
    else:
        Q = qt()
        if Q is None:
            return
        _TIMER = Q[0].QTimer(host.main_window())
        _TIMER.setInterval(int(POLL_SEC * 1000))
        _TIMER.timeout.connect(poll)
        _TIMER.start()


def stop_polling():
    global _TIMER
    try:
        if _TIMER == "host":
            host.stop_timer()
        elif _TIMER is not None:
            _TIMER.stop()
            _TIMER.deleteLater()
    except Exception:
        pass
    _TIMER = None


def init(host_module):
    """アダプタを差し込んでポーリングを開始する"""
    global host
    host = host_module
    start_polling()
    log("v%s 起動 (%s)  保存先: %s" % (VERSION, host.label(), stock_root()))


def shutdown():
    stop_polling()
    for m in ("ui", "ui_tk"):
        mod = sys.modules.get(__name__.rsplit(".", 1)[0] + "." + m)     # 開いていないウィンドウのために読み込まない
        try:
            if mod is not None:
                mod.close_window()
        except Exception:
            pass




# --------------------------------------------------------------------------------------
# 更新の自動反映
# --------------------------------------------------------------------------------------
def _source_sig():
    d = os.path.dirname(os.path.abspath(__file__))
    try:
        out = [(f, os.path.getmtime(os.path.join(d, f))) for f in os.listdir(d) if f.endswith(".py")]
        sub = os.path.join(d, "matlang")       # 共通言語（サブパッケージ）の更新も見る
        if os.path.isdir(sub):
            out += [("matlang/" + f, os.path.getmtime(os.path.join(sub, f))) for f in os.listdir(sub)
                    if f.endswith(".py")]
        return tuple(sorted(out))
    except OSError:
        return None


_LOADED_SIG = _source_sig()


def _hot_reload():
    """インストール先のファイルが更新されていたら、ツールを再起動しなくても新しいコードに入れ替える。
    （古いコードのまま動き続けて、直したはずの不具合が出るのを防ぐ）入れ替えたら True"""
    sig = _source_sig()
    if sig is None or sig == _LOADED_SIG or host is None:
        return False
    import importlib
    h, ui_refresh = host, _UI_REFRESH
    try:
        stop_polling()
        pkg = __name__.rsplit(".", 1)[0]
        proxy = sys.modules.get(pkg + ".usdproxy")
        if proxy is not None:
            proxy.shutdown()            # 別プロセスの USD 処理も新しいコードで起動し直す
        ml = pkg + ".matlang"
        for n in (ml + ".units", ml + ".schema", ml + ".graph", ml + ".bake", ml + ".dicts", ml,
                  pkg + ".track", pkg + ".lights", pkg + ".usdkit", pkg + ".usdproxy", __name__, pkg + ".rigbake",
                  h.__name__, pkg + ".ui"):
            if n in sys.modules:
                importlib.reload(sys.modules[n])
        if proxy is not None and getattr(h, "USD_PROXY", False):
            sys.modules[pkg + ".usdproxy"].install()
        if hasattr(h, "rebuild_menu"):
            try:
                h.rebuild_menu()            # メニューの項目が増えたときのため
            except Exception:
                pass
        new = sys.modules[__name__]
        new._LOADED_SIG = sig
        new.set_ui_refresh(ui_refresh)
        new.init(sys.modules[h.__name__])
        new.log("更新されたファイルを読み込み直しました")
        return True
    except Exception:
        log("読み込み直しに失敗しました（ツールを再起動してください）:\n" + traceback.format_exc())
        try:
            start_polling()
        except Exception:
            pass
        return False
