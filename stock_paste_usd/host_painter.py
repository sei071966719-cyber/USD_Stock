# -*- coding: utf-8 -*-
"""
Substance 3D Painter アダプタ（Painter 8 以降。Python 3 の API を使う）

  ペースト: 読み込みの設定（新規プロジェクト / メッシュの置き換え・テンプレート・解像度・ノーマルマップ形式・
            タンジェント空間・UV タイル・カメラ・UV 自動展開・サブディビジョン）を画面で選んで読み込む。
            ストックのマテリアル（色・テクスチャ）は、テクスチャセットごとの塗りつぶしレイヤーとして入れる
            （ベースカラー / メタリック / ラフネス / ノーマル / 発光 / 不透明度。パックされたテクスチャのチャンネルも取り出す）。
  ストック: 今のプロジェクトのメッシュ（USD）とテクスチャ（PBR メタリック / ラフネス）を書き出す。

Painter の Python には USD（pxr）が無いので、USD の処理は usdproxy 経由で別プロセス（Blender 付属の Python など）で行う。
"""
from __future__ import annotations

import glob
import hashlib
import os
import re
import shutil
import time
import traceback

import substance_painter.event as EV
import substance_painter.export as EX
import substance_painter.layerstack as LS
import substance_painter.project as PJ
import substance_painter.resource as RS
import substance_painter.textureset as TS
import substance_painter.ui as UI

try:
    import substance_painter.colormanagement as CM
except Exception:      # 古い版
    CM = None

from . import core, usdkit, usdproxy

NAME = "painter"
MATERIAL_TARGETS = []
USD_PROXY = True
STOCK_LABEL = "ストック"
UI_HIDE = ("animation_only", "animation", "rig", "namespace", "paste_instances", "native_materials")
NO_SELECTION_MSG = "プロジェクトを開いてください（Painter では今のプロジェクト全体をストックします）"

# 読み込みの設定（core.opt("painter_import") に保存）
IMPORT_DEFAULTS = {
    "mode": "new",               # new = 新しいプロジェクト / reload = 今のプロジェクトのメッシュを置き換え
    "preserve": True,            # メッシュの置き換えで描いた内容を残す（同じモデルの更新のとき）
    "template": "",              # .spt（空 = 標準）
    "resolution": 2048,
    "normal": "OpenGL",          # OpenGL / DirectX
    "tangent": "PerFragment",    # PerFragment / PerVertex
    "workflow": "auto",          # auto / Default / UVTile / TextureSetPerUVTile
    "cameras": False,
    "unwrap": False,
    "unwrap_margin": 2.0,
    "subdiv": 0,
    "no_uv": "skip",             # UV の無いメッシュ: skip = 読み込まない / unwrap = そのメッシュだけ UV を自動で作る
    "materials": True,           # ストックのマテリアルを塗りつぶしレイヤーで入れる
    "id_source": "mesh",         # ID のベイクの色分け（ID_SOURCES）
    "ask": True,                 # ペーストのたびにこの画面を出す
}
RESOLUTIONS = [256, 512, 1024, 2048, 4096, 8192]
WORKFLOWS = [("auto", "自動（UV かテクスチャが複数の UDIM タイルにあれば UV タイル）"), ("Default", "通常（UV タイルを使わない）"),
             ("UVTile", "UV タイル（UDIM）"), ("TextureSetPerUVTile", "UV タイルごとにテクスチャセット")]

# ID マップのベイクの色分け（Painter の ID ベイカーの Color Source）。
# Painter のテクスチャセットはマテリアルごとなので、「マテリアルカラー」だとローポリをハイポリに使うベイクでは
# セットの中が 1 色になってしまう。既定はオブジェクト（メッシュ）ごとに色分けする「メッシュ ID」
ID_SOURCES = [("mesh", "メッシュ ID（オブジェクトごとに色分け）", 3), ("material", "マテリアルカラー（ハイポリのマテリアルの色）", 1),
              ("vertex", "頂点カラー", 0), ("submesh", "サブメッシュ（オブジェクト内のマテリアル分け）", 5),
              ("keep", "Painter の設定のまま", None)]

NEXT_SETTINGS = None    # 次のペーストだけ、画面を出さずにこの設定で読み込む（テスト・スクリプト用）
_MENU = None
_IMPORT = [0]           # メッシュの置き換えの世代
_GEN = [0]              # 読み込みの世代（前の読み込みの完了待ちが、あとから作ったプロジェクトに手を出さないように）
_PENDING = []           # 読み込みの完了を待っているもの（関数への参照を保つ）


# --------------------------------------------------------------------------------------
# 基本情報
# --------------------------------------------------------------------------------------
def label():
    try:
        import substance_painter.application as A
        return "Substance 3D Painter %s" % A.version()
    except Exception:
        return "Substance 3D Painter"


def scene_name():
    try:
        if PJ.is_open():
            return PJ.name() or "untitled"
    except Exception:
        pass
    return "untitled"


def up_and_mpu():
    return "Y", 0.01


def working_space():
    return "lin_rec709"


def scene_fps():
    return 24.0


def main_window():
    try:
        return UI.get_main_window()
    except Exception:
        return None


def notify(text, error=False, big=False):
    try:
        import substance_painter.logging as LG
        (LG.warning if error else LG.info)("[StockPasteUSD] " + text)
    except Exception:
        pass
    try:
        from . import ui
        ui.toast(text, error)
    except Exception:
        pass


def selection_names():
    """Painter には「選択」が無いので、開いているプロジェクト全体を対象にする"""
    try:
        if PJ.is_open() and PJ.is_in_edition_state():
            return [PJ.name() or "painter"]
    except Exception:
        pass
    return []


def _tsn(ts):
    """テクスチャセットの名前（Painter 10 以降はプロパティ、それより前はメソッド）"""
    n = ts.name
    if isinstance(n, str):          # Painter 12: 呼び出しもできる文字列（呼ぶと「古い書き方」の警告が出る）
        return str(n)
    return n() if callable(n) else str(n)


def import_settings():
    s = dict(IMPORT_DEFAULTS)
    v = core.opt("painter_import")
    if isinstance(v, dict):
        s.update({k: v[k] for k in v if k in IMPORT_DEFAULTS})
    return s


def save_import_settings(s):
    core.set_opt("painter_import", {k: s[k] for k in IMPORT_DEFAULTS if k in s})


# --------------------------------------------------------------------------------------
# 色
# --------------------------------------------------------------------------------------
def _to_srgb(c):
    c = max(0.0, min(1.0, float(c)))
    return c * 12.92 if c <= 0.0031308 else 1.055 * (c ** (1.0 / 2.4)) - 0.055


def _color(rgb, srgb=True):
    r, g, b = (list(rgb) + [0, 0, 0])[:3] if isinstance(rgb, (list, tuple)) else (rgb, rgb, rgb)
    if srgb:                      # 色のチャンネル（ベースカラー・発光）は sRGB で渡す
        r, g, b = _to_srgb(r), _to_srgb(g), _to_srgb(b)
        try:
            return CM.Color(r, g, b, CM.GenericColorSpace.sRGB)
        except Exception:
            pass
    else:
        r, g, b = (max(0.0, min(1.0, float(x))) for x in (r, g, b))
    return CM.Color(r, g, b)


def _pick_space(src, token):
    """テクスチャのカラースペース（共通トークン）→ Painter のソースで選べるもの"""
    try:
        avail = list(src.list_available_color_spaces())
    except Exception:
        return
    names = {str(a).split(".")[-1].split(":")[0].strip("<> ").lower(): a for a in avail}

    def first(*keys):
        for k in keys:
            if k in names:
                return names[k]
        return None
    if token == "srgb_texture":
        cs = first("srgb")
    elif token in ("lin_rec709", "acescg"):
        cs = first("linear", "working", "raw")
    else:
        cs = first("raw", "data")
    if cs is not None:
        try:
            src.set_color_space(cs)
        except Exception:
            pass


# --------------------------------------------------------------------------------------
# テクスチャの下ごしらえ（チャンネルの取り出し・反転）
# --------------------------------------------------------------------------------------
def _tex_cache_dir():
    d = os.path.join(core.temp_dir(), "painter_tex")
    os.makedirs(d, exist_ok=True)
    return d


def _sweep(d, days):
    now = time.time()
    try:
        for n in os.listdir(d):
            p = os.path.join(d, n)
            if os.path.isfile(p) and now - os.path.getmtime(p) > days * 86400:
                os.remove(p)
    except OSError:
        pass


def _qt():
    from PySide6 import QtGui
    return QtGui


def _image_info(path):
    """(グレースケールか, アルファがあるか)。画像は読まずに形式だけ調べる"""
    QtGui = _qt()
    r = QtGui.QImageReader(path)
    fmt = r.imageFormat()
    gray = fmt in (QtGui.QImage.Format_Grayscale8, QtGui.QImage.Format_Grayscale16, QtGui.QImage.Format_Mono,
                   QtGui.QImage.Format_Indexed8) and fmt != QtGui.QImage.Format_Invalid
    try:
        alpha = QtGui.QImage(1, 1, fmt).hasAlphaChannel() if fmt != QtGui.QImage.Format_Invalid else False
    except Exception:
        alpha = False
    return gray, alpha


def _extract(path, ch, invert=False, min_check=False):
    """テクスチャの 1 チャンネルをグレースケールの PNG にして返す。min_check: 全部 1 なら None（意味の無いアルファ）"""
    QtGui = _qt()
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = hashlib.sha1(("%s|%s|%s|%s" % (os.path.abspath(path).lower(), st.st_mtime, st.st_size, ch + ("i" if invert else ""))
                        ).encode("utf-8")).hexdigest()[:20]
    dst = os.path.join(_tex_cache_dir(), "%s_%s.png" % (re.sub(r"[^0-9A-Za-z_-]", "_", os.path.splitext(os.path.basename(path))[0])[:40], key))
    none_mark = dst + ".none"
    if os.path.isfile(dst):
        return dst
    if os.path.isfile(none_mark):
        return None
    img = QtGui.QImage(path)
    if img.isNull():
        return None
    img = img.convertToFormat(QtGui.QImage.Format_RGBA8888)
    w, h = img.width(), img.height()
    raw = bytes(img.constBits())[: w * h * 4]
    data = raw[{"r": 0, "g": 1, "b": 2, "a": 3}.get(ch, 0)::4]
    if invert:
        data = data.translate(bytes(range(255, -1, -1)))
    if min_check and min(data) >= 250:
        open(none_mark, "w").close()
        return None
    g = QtGui.QImage(data, w, h, w, QtGui.QImage.Format_Grayscale8)
    g.save(dst)
    return dst


def _prep(T, data_channel):
    """共通マテリアルのテクスチャ記述 → Painter に読み込むファイル（チャンネルの取り出し・反転を済ませたもの）"""
    f = T.get("file") or ""
    if not f or not os.path.isfile(f):
        return None
    ch = (T.get("ch") or "rgb").lower()
    inv = bool(T.get("invert"))
    if not data_channel:
        return f
    if ch in ("rgb", "") and not inv:
        return f
    if ch == "r" and not inv:
        try:
            if _image_info(f)[0]:
                return f
        except Exception:
            pass
    try:
        return _extract(f, ch if ch in ("r", "g", "b", "a") else "r", inv) or f
    except Exception:
        core.log("チャンネルを取り出せません（そのまま使います）: %s\n%s" % (f, traceback.format_exc()))
        return f


class _Resources(object):
    """同じ画像を何度も読み込まないように"""

    def __init__(self):
        self.ids = {}

    def get(self, path):
        if not path:
            return None
        k = os.path.normcase(os.path.abspath(path))
        if k not in self.ids:
            try:
                self.ids[k] = RS.import_project_resource(path, RS.Usage.TEXTURE).identifier()
            except Exception as e:
                core.log("テクスチャを読み込めません: %s (%s)" % (path, e))
                self.ids[k] = None
        return self.ids[k]


# --------------------------------------------------------------------------------------
# マテリアル → 塗りつぶしレイヤー
# --------------------------------------------------------------------------------------
_CHANNELS = [  # (共通マテリアルのキー, Painter のチャンネル, 色か, 無ければ足すときの形式)
    ("base_color", "BaseColor", True, "sRGB8"),
    ("metalness", "Metallic", False, None),
    ("specular_roughness", "Roughness", False, None),
    ("emission_color", "Emissive", True, "sRGB8"),
    ("opacity", "Opacity", False, "L8"),
    ("transmission_weight", "Transmissive", False, "L8"),
]


def _tile_of(path):
    m = re.search(r"(\d{4})\.[^.\\/]+$", path or "")
    return int(m.group(1)) if m else None


def _tiles(cm):
    """UDIM のテクスチャのタイル番号（無ければ []）"""
    out = set()
    for T, _ in usdkit.iter_textures(cm):
        f = T.get("file") or ""
        if "<UDIM>" in f or "<udim>" in f:
            out.update(t for t in (_tile_of(x) for x in usdkit.udim_files(f)) if t)
    for k in ("normal", "bump"):
        T = (cm.get(k) or {}).get("tex") or {}
        f = T.get("file") or ""
        if "<UDIM>" in f or "<udim>" in f:
            out.update(t for t in (_tile_of(x) for x in usdkit.udim_files(f)) if t)
    return sorted(out)


def _for_tile(T, tile):
    if not T:
        return T
    f = T.get("file") or ""
    if "<UDIM>" in f or "<udim>" in f:
        if tile is None:
            tile = 1001
        T = dict(T, file=f.replace("<UDIM>", str(tile)).replace("<udim>", str(tile)))
    return T


def _sources(cm, tile, res, report):
    """{ChannelType 名: (resource id か Color, カラースペースのトークン か None)} と UV の変換"""
    out, uv = {}, None
    bw = (cm.get("base_weight") or {}).get("value")
    for key, chname, is_color, _fmt in _CHANNELS:
        P = cm.get(key)
        if not P:
            continue
        T = _for_tile(P.get("tex"), tile)
        if T and T.get("file"):
            rid = res.get(_prep(T, not is_color))
            if rid is not None:
                out[chname] = (rid, T.get("cs") if is_color else None)
                if uv is None:
                    uv = T
                if key == "emission_color" and P.get("value") and any(abs(c - 1.0) > 1e-3 for c in P["value"][:3]):
                    report.append("発光の色（%s）とテクスチャの掛け合わせは入れられません（テクスチャだけ使います）" % cm.get("name"))
                continue
        v = P.get("value")
        if v is None:
            continue
        if key == "emission_color":
            w = (cm.get("emission_weight") or {}).get("value")
            w = 1.0 if w is None else float(w)
            v = [c * w for c in v[:3]]
            if max(v) <= 1e-6:
                continue
        if key == "opacity" and float(v) >= 0.999:
            continue
        if key == "base_color" and bw is not None:
            v = [c * float(bw) for c in v[:3]]
        out[chname] = (_color(v, is_color), None)
    # ベースカラーの画像のアルファ（髪・葉っぱなど）。不透明度のテクスチャが無いときだけ
    bc = _for_tile((cm.get("base_color") or {}).get("tex"), tile)
    if "Opacity" not in out and bc and bc.get("file") and os.path.isfile(bc["file"]):
        try:
            if _image_info(bc["file"])[1]:
                a = _extract(bc["file"], "a", min_check=True)
                if a:
                    rid = res.get(a)
                    if rid is not None:
                        out["Opacity"] = (rid, None)
        except Exception:
            pass
    nrm = cm.get("normal") or {}
    T = _for_tile(nrm.get("tex"), tile)
    if T and T.get("file"):
        rid = res.get(T["file"] if os.path.isfile(T["file"]) else None)
        if rid is not None:
            out["Normal"] = (rid, "normal_dx" if nrm.get("flip_y") else "normal_gl")
            uv = uv or T
            if abs(float(nrm.get("strength", 1.0)) - 1.0) > 1e-3:
                report.append("ノーマルマップの強さ（%s: %.2f）は 1 として入れました" % (cm.get("name"), float(nrm.get("strength", 1.0))))
    else:
        bmp = cm.get("bump") or {}
        T = _for_tile(bmp.get("tex"), tile)
        if T and T.get("file"):
            rid = res.get(_prep(T, True))
            if rid is not None:
                out["Height"] = (rid, None)
                uv = uv or T
    return out, uv


def _uv_params(fill, T):
    if not T:
        return
    sc, of, rot = T.get("scale", (1, 1)), T.get("offset", (0, 0)), float(T.get("rot", 0) or 0)
    if (abs(sc[0] - 1) < 1e-6 and abs(sc[1] - 1) < 1e-6 and abs(of[0]) < 1e-6 and abs(of[1]) < 1e-6 and abs(rot) < 1e-6):
        return
    try:
        pp = fill.get_projection_parameters()
        tr = pp.uv_transformation
        tr.scale = [float(sc[0]), float(sc[1])]
        tr.offset = [float(of[0]), float(of[1])]
        tr.rotation = rot
        pp.uv_transformation = tr
        fill.set_projection_parameters(pp)
    except Exception as e:
        core.log("UV の繰り返し・ずらしを入れられません: %s" % e)


def _material_key(ts_name):
    """テクスチャセット名 → (照合キー, タイル)。「UV タイルごとにテクスチャセット」では名前の後ろにタイル番号が付く"""
    m = re.match(r"^(.*?)[._ ]?(10\d\d)$", ts_name)
    if m and m.group(1):
        return usdkit.nkey(m.group(1)), int(m.group(2))
    return usdkit.nkey(ts_name), None


def apply_materials(mats, only=None):
    """各テクスチャセットに、ストックのマテリアルを塗りつぶしレイヤーとして入れる。戻り値: 入れた数"""
    by_key = {}
    for k, cm in (mats or {}).items():
        by_key[usdkit.nkey(k)] = cm
        if cm.get("name"):
            by_key.setdefault(usdkit.nkey(cm["name"]), cm)
    res, report, done = _Resources(), [], 0
    CT = LS.ChannelType
    workflow = None
    for ts in TS.all_texture_sets():
        name = _tsn(ts)
        if only is not None and name not in only:
            continue
        key, ts_tile = _material_key(name)
        cm = by_key.get(usdkit.nkey(name)) or by_key.get(key)
        if not cm:
            continue
        if cm is by_key.get(usdkit.nkey(name)):
            ts_tile = None
        try:
            stack = ts.get_stack()
            tiles = _tiles(cm)
            if ts_tile is not None:
                plan = [(ts_tile, None)]
            elif tiles:
                try:
                    uv_tiles = ts.all_uv_tiles() if hasattr(ts, "all_uv_tiles") else []
                except Exception:
                    uv_tiles = []
                if uv_tiles and len(uv_tiles) > 1:
                    plan = [(t, t) for t in tiles]            # UV タイル（UDIM）: タイルごとのレイヤー（範囲をそのタイルに絞る）
                else:
                    plan = [(tiles[0], None)]
                    if len(tiles) > 1:
                        report.append("%s: UDIM のテクスチャを 1001 だけ入れました（UV タイルのワークフローで読み込むと全タイル入ります）" % name)
            else:
                plan = [(None, None)]
            for tile, mask_tile in plan:
                srcs, uvT = _sources(cm, tile, res, report)
                if not srcs:
                    continue
                with LS.ScopedModification("Stock Paste USD"):
                    for key_, chname, _c, fmt in _CHANNELS + [("bump", "Height", False, "L16F")]:
                        if chname in srcs and not stack.has_channel(getattr(CT, chname)):
                            if fmt:
                                stack.add_channel(getattr(CT, chname), getattr(TS.ChannelFormat, fmt))
                                if chname == "Opacity":
                                    report.append("%s: 不透明度のチャンネルを足しました（表示するにはシェーダーを pbr-metal-rough-with-alpha-blending に）" % name)
                            else:
                                srcs.pop(chname, None)
                    fill = LS.insert_fill(LS.InsertPosition.from_textureset_stack(stack))
                    fill.set_name("Stock %s%s" % (cm.get("name") or name, " %d" % mask_tile if mask_tile else ""))
                    fill.active_channels = set(getattr(CT, c) for c in srcs)
                    for chname, (src, cs) in srcs.items():
                        ct = getattr(CT, chname)
                        fill.set_source(ct, src)
                        if cs:
                            s = fill.get_source(ct)
                            if s is None:
                                continue
                            if cs in ("normal_gl", "normal_dx"):
                                try:
                                    s.set_color_space(CM.NormalColorSpace.NormalXYZLeft if cs == "normal_dx" else CM.NormalColorSpace.NormalXYZRight)
                                except Exception:
                                    pass
                            else:
                                _pick_space(s, cs)
                    _uv_params(fill, uvT)
                    if mask_tile:
                        try:
                            u, v = (mask_tile - 1001) % 10, (mask_tile - 1001) // 10
                            fill.set_geometry_mask_type(LS.GeometryMaskType.UVTile)
                            fill.set_geometry_mask_enabled_uv_tiles([TS.UVTile(u, v)])
                        except Exception as e:
                            report.append("%s: タイル %d の範囲を絞れません（%s）" % (name, mask_tile, e))
                done += 1
        except Exception:
            core.log("マテリアルを入れられません: %s\n%s" % (name, traceback.format_exc()))
    for r in report:
        core.log(r)
    return done


# --------------------------------------------------------------------------------------
# ペースト
# --------------------------------------------------------------------------------------
def _templates():
    out = []
    try:
        import substance_painter_plugins as spp
        user_py = [p for p in spp.path if os.path.basename(p.rstrip("/\\")) == "python"]
    except Exception:
        user_py = []
    roots = [os.path.join(os.path.dirname(p.rstrip("/\\")), "assets", "templates") for p in user_py]
    try:
        import sys
        roots.append(os.path.join(os.path.dirname(sys.executable), "resources", "starter_assets", "templates"))
    except Exception:
        pass
    seen = set()
    for r in roots:
        for f in sorted(glob.glob(os.path.join(r, "*.spt"))):
            k = os.path.normcase(os.path.abspath(f))
            if k not in seen:
                seen.add(k)
                out.append(f.replace("\\", "/"))
    return out


def _has_udim(mats):
    for cm in (mats or {}).values():
        for T, _ in usdkit.iter_textures(cm):
            if "<UDIM>" in (T.get("file") or ""):
                return True
        for k in ("normal", "bump"):
            if "<UDIM>" in (((cm.get(k) or {}).get("tex") or {}).get("file") or ""):
                return True
    return False


def settings_dialog(stock=None, mats=None, parent=None, settings_only=False, no_uv=None, tiles=None):
    """読み込みの設定の画面。no_uv: UV の無いメッシュのパス。戻り値: 設定（キャンセルなら None）"""
    from PySide6 import QtCore, QtWidgets

    s = import_settings()
    d = QtWidgets.QDialog(parent or main_window())
    d.setObjectName("StockPasteUSDPainterImport")
    d.setWindowTitle("Stock Paste USD - Painter への読み込み" + ("の設定" if settings_only else ""))
    lay = QtWidgets.QVBoxLayout(d)
    if stock is not None:
        src = (stock.meta.get("source") or {}).get("label") or stock.app
        info = QtWidgets.QLabel("<b>%s</b>　（%s から・マテリアル %d）%s" % (
            stock.name, src, len(mats or {}),
            ("　UV が %d タイル（UDIM）" % len(tiles)) if tiles and len(tiles) > 1 else ("　UDIM あり" if _has_udim(mats) else "")))
        info.setTextFormat(QtCore.Qt.RichText)
        lay.addWidget(info)

    g1 = QtWidgets.QGroupBox("読み込み先")
    l1 = QtWidgets.QVBoxLayout(g1)
    r_new = QtWidgets.QRadioButton("新しいプロジェクトを作る")
    r_rel = QtWidgets.QRadioButton("今のプロジェクトのメッシュを置き換える")
    try:
        can_reload = PJ.is_open()
    except Exception:
        can_reload = False
    r_rel.setEnabled(can_reload or settings_only)
    (r_rel if (s["mode"] == "reload" and (can_reload or settings_only)) else r_new).setChecked(True)
    pv = QtWidgets.QCheckBox("描いた内容を残す（同じモデルを更新したときだけ。形や位置が違うモデルでは置き換えに失敗します）")
    pv.setChecked(bool(s["preserve"]))
    l1.addWidget(r_new)
    l1.addWidget(r_rel)
    row0 = QtWidgets.QHBoxLayout()
    row0.addSpacing(22)
    row0.addWidget(pv)
    l1.addLayout(row0)
    lay.addWidget(g1)

    g2 = QtWidgets.QGroupBox("新しいプロジェクトの設定")
    f2 = QtWidgets.QFormLayout(g2)
    tpl = QtWidgets.QComboBox()
    tpl.addItem("（なし・標準の PBR メタリック / ラフネス）", "")
    for t in _templates():
        tpl.addItem(os.path.splitext(os.path.basename(t))[0], t)
    if s["template"] and tpl.findData(s["template"]) < 0 and os.path.isfile(s["template"]):
        tpl.addItem(os.path.splitext(os.path.basename(s["template"]))[0], s["template"])
    tpl.setCurrentIndex(max(0, tpl.findData(s["template"])))
    tb = QtWidgets.QPushButton("参照...")

    def browse():
        f, _ = QtWidgets.QFileDialog.getOpenFileName(d, "テンプレート", "", "Painter テンプレート (*.spt)")
        if f:
            if tpl.findData(f) < 0:
                tpl.addItem(os.path.splitext(os.path.basename(f))[0], f)
            tpl.setCurrentIndex(tpl.findData(f))
    tb.clicked.connect(browse)
    row = QtWidgets.QHBoxLayout()
    row.addWidget(tpl, 1)
    row.addWidget(tb)
    f2.addRow("テンプレート", row)
    resc = QtWidgets.QComboBox()
    for r in RESOLUTIONS:
        resc.addItem(str(r), r)
    resc.setCurrentIndex(max(0, resc.findData(int(s["resolution"]))))
    f2.addRow("テクスチャの解像度", resc)
    nf = QtWidgets.QComboBox()
    nf.addItem("OpenGL（Maya / Blender / Unity / Houdini）", "OpenGL")
    nf.addItem("DirectX（Unreal / 3ds Max）", "DirectX")
    nf.setCurrentIndex(max(0, nf.findData(s["normal"])))
    f2.addRow("ノーマルマップ形式", nf)
    tg = QtWidgets.QComboBox()
    tg.addItem("ピクセルごとに計算（標準）", "PerFragment")
    tg.addItem("頂点ごとに計算", "PerVertex")
    tg.setCurrentIndex(max(0, tg.findData(s["tangent"])))
    f2.addRow("タンジェント空間", tg)
    wf = QtWidgets.QComboBox()
    for k, t in WORKFLOWS:
        wf.addItem(t, k)
    wf.setCurrentIndex(max(0, wf.findData(s["workflow"])))
    f2.addRow("UV ワークフロー", wf)
    lay.addWidget(g2)

    g3 = QtWidgets.QGroupBox("メッシュ")
    f3 = QtWidgets.QFormLayout(g3)
    cam = QtWidgets.QCheckBox("カメラも読み込む")
    cam.setChecked(bool(s["cameras"]))
    f3.addRow(cam)
    uw = QtWidgets.QCheckBox("UV を自動で展開する（UV の無い・重なったメッシュ用。元の UV は使わない）")
    uw.setChecked(bool(s["unwrap"]))
    mg = QtWidgets.QDoubleSpinBox()
    mg.setRange(0.0, 32.0)
    mg.setDecimals(1)
    mg.setValue(float(s["unwrap_margin"]))
    mg.setEnabled(uw.isChecked())
    uw.toggled.connect(mg.setEnabled)
    f3.addRow(uw)
    f3.addRow("　UV アイランドの余白（ピクセル）", mg)
    sd = QtWidgets.QSpinBox()
    sd.setRange(0, 4)
    sd.setValue(int(s["subdiv"]))
    sd.setToolTip("USD でサブディビジョンが指定されたメッシュを、この回数だけ細かくして読み込む（0 = そのまま）")
    f3.addRow("サブディビジョン", sd)
    nu_skip = QtWidgets.QRadioButton("読み込まない")
    nu_unwrap = QtWidgets.QRadioButton("そのメッシュだけ UV を自動で作る")
    (nu_unwrap if s["no_uv"] == "unwrap" else nu_skip).setChecked(True)
    if no_uv or settings_only:
        names = ", ".join(p.rsplit("/", 1)[-1] for p in (no_uv or [])[:4]) + (" ほか" if len(no_uv or []) > 4 else "")
        w = QtWidgets.QLabel(("UV の無いメッシュ %d 個（%s）" % (len(no_uv), names)) if no_uv else "UV の無いメッシュがあるとき")
        if no_uv:
            w.setStyleSheet("color:#e0a030;")
        w.setWordWrap(True)
        f3.addRow(w)
        row2 = QtWidgets.QHBoxLayout()
        row2.addWidget(nu_skip)
        row2.addWidget(nu_unwrap)
        row2.addStretch(1)
        f3.addRow("　", row2)
    lay.addWidget(g3)

    g4 = QtWidgets.QGroupBox("マテリアル")
    l4 = QtWidgets.QVBoxLayout(g4)
    mt = QtWidgets.QCheckBox("ストックの色・テクスチャを塗りつぶしレイヤーで入れる（テクスチャセットごと）")
    mt.setChecked(bool(s["materials"]))
    l4.addWidget(mt)
    idr = QtWidgets.QHBoxLayout()
    idr.addWidget(QtWidgets.QLabel("ID マップのベイクの色分け"))
    ids = QtWidgets.QComboBox()
    for k, t, _v in ID_SOURCES:
        ids.addItem(t, k)
    ids.setCurrentIndex(max(0, ids.findData(s.get("id_source") or "mesh")))
    idr.addWidget(ids, 1)
    l4.addLayout(idr)
    lay.addWidget(g4)

    ask = QtWidgets.QCheckBox("ペーストのたびにこの画面を出す（オフでも Stock USD メニューの「ペーストの設定...」で変えられます）")
    ask.setChecked(bool(s["ask"]))
    lay.addWidget(ask)

    def sync():
        g2.setEnabled(r_new.isChecked() or settings_only)
        pv.setEnabled(r_rel.isChecked() or settings_only)
    r_new.toggled.connect(lambda _v: sync())
    sync()

    bb = QtWidgets.QDialogButtonBox()
    ok = bb.addButton("保存" if settings_only else "読み込み", QtWidgets.QDialogButtonBox.AcceptRole)
    bb.addButton("キャンセル", QtWidgets.QDialogButtonBox.RejectRole)
    ok.setDefault(True)
    bb.accepted.connect(d.accept)
    bb.rejected.connect(d.reject)
    lay.addWidget(bb)

    def values():
        return {"mode": "reload" if r_rel.isChecked() else "new", "preserve": pv.isChecked(),
                "template": tpl.currentData() or "",
                "resolution": int(resc.currentData()), "normal": nf.currentData(), "tangent": tg.currentData(),
                "workflow": wf.currentData(), "cameras": cam.isChecked(), "unwrap": uw.isChecked(),
                "unwrap_margin": float(mg.value()), "subdiv": int(sd.value()), "materials": mt.isChecked(),
                "no_uv": "unwrap" if nu_unwrap.isChecked() else "skip",
                "id_source": ids.currentData(), "ask": ask.isChecked()}
    d._values = values           # テスト用
    if d.exec() != QtWidgets.QDialog.Accepted:
        return None
    v = values()
    save_import_settings(v)
    return v


def show_settings():
    settings_dialog(settings_only=True)


def _setup_id_baker(source, only=None):
    """ID ベイカーの色分けを設定する（読み込んだテクスチャセットだけ）"""
    val = next((v for k, _t, v in ID_SOURCES if k == (source or "mesh")), 3)
    if val is None:
        return
    try:
        import substance_painter.baking as BK
        n = 0
        for ts in TS.all_texture_sets():
            if only is not None and _tsn(ts) not in only:
                continue
            p = BK.BakingParameters.from_texture_set(ts).baker(BK.MeshMapUsage.ID).get("ColorSource")
            if p is not None:
                BK.BakingParameters.set({p: val})
                n += 1
        core.log("ID のベイクの色分けを「%s」にしました（テクスチャセット %d 個）" % (
            next(t for k, t, _v in ID_SOURCES if k == (source or "mesh")), n))
    except Exception:
        core.log("ID のベイクの設定を変えられませんでした:\n" + traceback.format_exc())


def _persist_mesh(path, stock):
    """一時レイヤーを、読み込み（非同期）が終わったあとも残る場所へ（Painter はあとで「メッシュの再読み込み」にも使う）。
    拡張子は .usd（中身はバイナリのまま。Painter のメッシュの置き換えは .usdc を受け付けない）"""
    d = os.path.join(core.temp_dir(), "painter_mesh")
    os.makedirs(d, exist_ok=True)
    _sweep(d, 30)
    _sweep(_tex_cache_dir(), 7)
    base = core.sanitize(getattr(stock, "name", "") or "stock")[:40]
    # 毎回別の名前に（前の読み込みのファイルは Painter / USD の処理が開いたままのことがあり、上書きできない）
    dst = os.path.join(d, "%s_%s_%s.usd" % (base, getattr(stock, "id", "x")[-6:], time.strftime("%m%d%H%M%S")))
    shutil.copyfile(path, dst)
    return dst


def _close_current():
    """今のプロジェクトを閉じる（保存していない変更があれば聞く）。閉じたら True"""
    if not PJ.is_open():
        return True
    from PySide6 import QtWidgets
    try:
        dirty = PJ.needs_saving()
    except Exception:
        dirty = True
    if dirty:
        mb = QtWidgets.QMessageBox(main_window())
        mb.setIcon(QtWidgets.QMessageBox.Warning)
        mb.setWindowTitle("Stock Paste USD")
        mb.setText("今のプロジェクト「%s」に保存していない変更があります。\n新しいプロジェクトを作る前に閉じます。" % (PJ.name() or "untitled"))
        save = mb.addButton("保存して閉じる", QtWidgets.QMessageBox.AcceptRole) if PJ.file_path() else None
        discard = mb.addButton("保存せずに閉じる", QtWidgets.QMessageBox.DestructiveRole)
        mb.addButton("キャンセル", QtWidgets.QMessageBox.RejectRole)
        mb.exec()
        b = mb.clickedButton()
        if save is not None and b is save:
            PJ.save()
        elif b is not discard:
            return False
    PJ.close()
    return True


def _when_ready(fn, max_sec=1800):
    """読み込みが終わって編集できる状態になったら fn を呼ぶ（大きなシーンは数分かかるので、プロジェクトが閉じられるまで待つ）"""
    from PySide6 import QtCore
    _GEN[0] += 1
    gen = _GEN[0]
    t0 = time.time()
    seen_open = [False]

    def stop():
        if check in _PENDING:
            _PENDING.remove(check)

    def check():
        if gen != _GEN[0]:                  # あとから別の読み込みが始まった
            return stop()
        try:
            is_open = PJ.is_open()
            ready = is_open and PJ.is_in_edition_state() and not PJ.is_busy()
        except Exception:
            is_open, ready = False, False
        if is_open:
            seen_open[0] = True
        elif seen_open[0] or time.time() - t0 > 60:     # 読み込み中に閉じられた / 失敗した
            return stop()
        if ready:
            try:
                fn()
            finally:
                stop()
        elif time.time() - t0 < max_sec:
            QtCore.QTimer.singleShot(250, check)
        else:
            stop()
            notify("読み込みが終わらないため、マテリアルを入れられませんでした", error=True)
    _PENDING.append(check)
    QtCore.QTimer.singleShot(250, check)


def _auto_unwrap(s, missing_only=False):
    """UV の自動展開。missing_only: UV の無いメッシュだけ（ほかのメッシュの UV はそのまま）"""
    if not s.get("unwrap") and not missing_only:
        return None
    full = bool(s.get("unwrap"))
    try:
        return PJ.AutoUnwrapSettings(recompute_seams=full, recompute_uv_islands=full, recompute_packing=full,
                                     margin_size=float(s.get("unwrap_margin", 2.0)))
    except Exception:
        return PJ.AutoUnwrapSettings()


def import_usd(path, mats, o):
    global NEXT_SETTINGS
    stock = o.get("stock")
    try:
        no_uv = usdkit.meshes_without_uv(path)
    except Exception:
        core.log("UV の確認に失敗しました:\n" + traceback.format_exc())
        no_uv = []
    try:
        tiles = usdkit.uv_tiles(path)
    except Exception:
        core.log("UV タイルの確認に失敗しました:\n" + traceback.format_exc())
        tiles = []
    if NEXT_SETTINGS is not None:
        s = dict(import_settings(), **NEXT_SETTINGS)
        NEXT_SETTINGS = None
    elif import_settings()["ask"]:
        s = settings_dialog(stock, mats, no_uv=no_uv, tiles=tiles)
        if s is None:
            core.log("ペーストを取り消しました")
            o["cancelled"] = True
            return []
    else:
        s = import_settings()
    if PJ.is_busy():
        raise RuntimeError("Painter が処理中です。終わってからもう一度ペーストしてください")
    mesh = _persist_mesh(path, stock)
    name = getattr(stock, "name", "stock")
    unwrap_missing = bool(no_uv) and s.get("no_uv") == "unwrap"
    if no_uv and not unwrap_missing and not s.get("unwrap"):
        usdkit.deactivate_prims(mesh, no_uv)
        core.log("UV の無いメッシュ %d 個は読み込みません: %s" % (len(no_uv), ", ".join(no_uv[:10])))
    use_mats = bool(s.get("materials")) and bool(mats)
    usd = PJ.UsdSettings(subdivision_level=int(s.get("subdiv", 0)))

    def fill(only=None):
        def run():
            _setup_id_baker(s.get("id_source"), only)
            if not use_mats:
                notify("Painter に読み込みました: %s" % name)
                return
            t0 = time.time()
            n = apply_materials(mats, only)
            notify("Painter に読み込みました: %s（マテリアル %d 個を塗りつぶしレイヤーに・%.1f 秒）" % (name, n, time.time() - t0))
        return run

    if s.get("mode") == "reload" and PJ.is_open():
        before = set(_tsn(ts) for ts in TS.all_texture_sets())
        preserve = bool(s.get("preserve", True))
        rs = PJ.MeshReloadingSettings(import_cameras=bool(s.get("cameras")), preserve_strokes=preserve, mesh_settings=usd,
                                      auto_unwrap_settings=_auto_unwrap(s, unwrap_missing))

        _IMPORT[0] += 1
        my = _IMPORT[0]

        def done(status):
            if done in _PENDING:
                _PENDING.remove(done)
            if my != _IMPORT[0]:            # 古い置き換えの通知（Painter は失敗時に通知しないことがある）
                return
            _IMPORT[0] += 1                 # 1 回だけ
            if status == PJ.ReloadMeshStatus.SUCCESS:
                # 新しくできたテクスチャセットにだけ入れる（描いた内容のあるセットはそのまま）
                new = set(_tsn(ts) for ts in TS.all_texture_sets()) - before
                _when_ready(fill(new))
            else:
                notify("メッシュを置き換えられませんでした。" + (
                    "描いた内容を残す置き換えは、前のメッシュと重なる同じモデルのときだけできます。"
                    "別のモデルなら「描いた内容を残す」をオフにするか、新しいプロジェクトで読み込んでください"
                    if preserve else "Painter のログを見てください"), error=True)
        _PENDING.append(done)
        PJ.reload_mesh(mesh, rs, done)
        return [name]

    _IMPORT[0] += 1
    if not _close_current():
        o["cancelled"] = True
        return []
    wf = s.get("workflow") or "auto"
    if wf == "auto":
        # UV が 0〜1 の外（UDIM のタイル）にもあれば UV タイルのワークフローにする。
        # 通常のワークフローだと 0〜1 の外の面はベイクもペイントもできない（ID などが真っ黒になる）
        wf = "UVTile" if (_has_udim(mats) or len(tiles) > 1) else "Default"
        if len(tiles) > 1:
            core.log("UV が %d 個のタイルにあるので、UV タイル（UDIM）のワークフローで作ります: %s" % (
                len(tiles), ", ".join(str(t) for t in tiles[:10])))
    elif wf == "Default" and len(tiles) > 1:
        notify("UV が 0〜1 の外（%d タイル）にもあります。通常のワークフローでは外の面をベイク・ペイントできません"
               "（読み込みの設定の UV ワークフローを「自動」か「UV タイル」に）" % len(tiles), error=True)
    st = PJ.Settings(
        normal_map_format=getattr(PJ.NormalMapFormat, s.get("normal") or "OpenGL"),
        tangent_space_mode=getattr(PJ.TangentSpace, s.get("tangent") or "PerFragment"),
        project_workflow=getattr(PJ.ProjectWorkflow, wf),
        default_texture_resolution=int(s.get("resolution") or 2048),
        import_cameras=bool(s.get("cameras")),
        mesh_settings=usd,
        auto_unwrap_settings=_auto_unwrap(s, unwrap_missing))
    tpl = s.get("template") or None
    if tpl and not os.path.isfile(tpl):
        core.log("テンプレートが見つかりません（標準で作ります）: %s" % tpl)
        tpl = None
    PJ.create(mesh, [], tpl, st)
    _when_ready(fill())
    return [name]


# --------------------------------------------------------------------------------------
# ストック
# --------------------------------------------------------------------------------------
_MAPS = [  # (ファイル名の後ろ, 共通マテリアルのキー, 元の種類, 元の名前, 出力のチャンネル, ビット深度)
    ("BaseColor", "base_color", "documentMap", "basecolor", "RGB", "8"),
    ("Metallic", "metalness", "documentMap", "metallic", "L", "8"),
    ("Roughness", "specular_roughness", "documentMap", "roughness", "L", "8"),
    ("Normal", "normal", "virtualMap", "Normal_OpenGL", "RGB", "16"),
    ("Emissive", "emission_color", "documentMap", "emissive", "RGB", "8"),
    ("Opacity", "opacity", "documentMap", "opacity", "L", "8"),
    ("Transmission", "transmission_weight", "documentMap", "transmissive", "L", "8"),
]
_MAP_CH = {"BaseColor": "BaseColor", "Metallic": "Metallic", "Roughness": "Roughness", "Emissive": "Emissive",
           "Opacity": "Opacity", "Transmission": "Transmissive", "Normal": None}
# 全面が既定値のマップ（真っ黒な発光・真っ白な不透明度・0 のトランスミッション）は使わない（ノードが増えるだけ）
_FLAT_SKIP = {"Emissive": "black", "Opacity": "white", "Transmission": "black"}


def _preset(udim):
    maps = []
    for suffix, _k, mtype, mname, chans, bits in _MAPS:
        cl = [{"destChannel": c, "srcChannel": c, "srcMapType": mtype, "srcMapName": mname} for c in chans] \
            if chans != "L" else [{"destChannel": "L", "srcChannel": "L", "srcMapType": mtype, "srcMapName": mname}]
        maps.append({"fileName": "$textureSet_%s%s" % (suffix, "(.$udim)" if udim else ""), "channels": cl,
                     "parameters": {"fileFormat": "png", "bitDepth": bits, "dithering": False, "paddingAlgorithm": "infinite"}})
    return {"name": "StockPasteUSD", "maps": maps}


def export_textures(out_dir):
    """プロジェクトのテクスチャを書き出す。戻り値: {テクスチャセット名: {ファイル名の後ろ: パス（UDIM は <UDIM>）}}"""
    os.makedirs(out_dir, exist_ok=True)
    sets = TS.all_texture_sets()
    try:
        udim = any(len(ts.all_uv_tiles()) > 1 for ts in sets if hasattr(ts, "all_uv_tiles"))
    except Exception:
        udim = False
    cfg = {"exportShaderParams": False, "exportPath": out_dir.replace("\\", "/"), "defaultExportPreset": "StockPasteUSD",
           "exportPresets": [_preset(udim)], "exportList": [{"rootPath": _tsn(ts)} for ts in sets],
           "exportParameters": [{"parameters": {"paddingAlgorithm": "infinite"}}]}
    r = EX.export_project_textures(cfg)
    st = getattr(r, "status", None)
    if st is not None and str(st).split(".")[-1] not in ("Success", "Warning"):
        raise RuntimeError("テクスチャを書き出せません: %s" % getattr(r, "message", st))
    out = {}
    for key, files in (getattr(r, "textures", None) or {}).items():
        ts = key[0] if isinstance(key, tuple) else str(key)
        for f in files:
            b = os.path.basename(f)
            for suffix, *_ in _MAPS:
                m = re.match(r"^%s_%s(\.\d{4})?\.png$" % (re.escape(ts), suffix), b, re.I)
                if m:
                    p = f.replace("\\", "/")
                    if m.group(1):
                        p = p[: -len(m.group(1) + ".png")] + ".<UDIM>.png"
                    out.setdefault(ts, {})[suffix] = p
    return out


def export_usd(path, o):
    if not PJ.is_open():
        raise RuntimeError("プロジェクトが開かれていません")
    if not _wait_idle():
        raise RuntimeError("Painter が処理中です。終わってからもう一度ストックしてください")
    # Painter は .usdc で書き出せないので .usd で書き出し、整えたものを指定の形式で書き直す
    raw = os.path.splitext(path)[0] + "_painter.usd"
    r = EX.export_mesh(raw, EX.MeshExportOption.BaseMesh)
    st = getattr(r, "status", None)
    if st is not None and str(st).split(".")[-1] not in ("Success", "Warning"):
        raise RuntimeError("メッシュを書き出せません: %s" % getattr(r, "message", st))
    try:
        root = PJ.name() or ""
        if not re.sub(r"[^0-9A-Za-z]", "", root):      # 日本語だけの名前（「名称未設定」など）はストック名を使う
            root = o.get("name") or "painter"
        usdkit.tidy_painter_export(raw, root, out_path=path)
    except Exception:
        core.log("書き出した USD を整えられません（そのまま使います）:\n" + traceback.format_exc())
        usdkit.tidy_painter_export(raw, None, out_path=path)
    try:
        usdkit.remove_temp(raw)
    except Exception:
        pass
    if not o.get("materials"):
        return {}
    tex = export_textures(os.path.join(os.path.dirname(path), "textures"))
    return _mats_from_textures(tex)


def _flat(path, mode):
    """画像の全面が黒（mode=black）/ 白（white）か（縮小して調べる）"""
    try:
        QtGui = _qt()
        img = QtGui.QImage(path)
        if img.isNull():
            return False
        img = img.scaled(64, 64).convertToFormat(QtGui.QImage.Format_RGBA8888)
        data = bytes(img.constBits())[: 64 * 64 * 4]
        rgb = bytes(b for i, b in enumerate(data) if i % 4 != 3)
        return max(rgb) <= 2 if mode == "black" else min(rgb) >= 253
    except Exception:
        return False


# 書き出し先（貼る先でどのマテリアルで組むか）。ストックの各マテリアルに render_target として入れる
RENDER_TARGETS = [("auto", "書き出し先: 自動"), ("arnold", "Arnold（aiStandardSurface）"),
                  ("vray", "V-Ray（VRayMtl）"), ("standard", "Blender・標準（Principled / Standard Surface）")]


def _mats_from_textures(tex):
    """書き出したテクスチャ → テクスチャセットごとの共通マテリアル（ベースカラー・発光は sRGB、ほかは Raw）"""
    mats = {}
    target = core.opt("render_target")
    for ts in TS.all_texture_sets():
        name = _tsn(ts)
        files = tex.get(name) or {}
        try:
            chans = set(str(c).split(".")[-1] for c in ts.get_stack().all_channels().keys())
        except Exception:
            chans = None
        cm = {"name": name, "base_color": {"value": [1.0, 1.0, 1.0]}, "metalness": {"value": 0.0},
              "specular_roughness": {"value": 0.5}}
        for suffix, key, *_ in _MAPS:
            f = files.get(suffix)
            ch = _MAP_CH.get(suffix)
            if not f or (ch and chans is not None and ch not in chans):
                continue
            if suffix in _FLAT_SKIP:
                tiles_ = usdkit.udim_files(f) if "<UDIM>" in f else [f]
                if tiles_ and all(_flat(x, _FLAT_SKIP[suffix]) for x in tiles_):
                    continue
            if key == "normal":
                cm["normal"] = {"tex": {"file": f, "cs": "raw", "ch": "rgb"}, "strength": 1.0, "flip_y": False}
            elif key in ("base_color", "emission_color"):
                cm[key] = {"value": [1.0, 1.0, 1.0], "tex": {"file": f, "cs": "srgb_texture", "ch": "rgb"}}
                if key == "emission_color":
                    cm["emission_weight"] = {"value": 1.0}
            else:
                cm[key] = {"value": 1.0, "tex": {"file": f, "cs": "raw", "ch": "r"}}
        if target in ("arnold", "vray", "standard"):
            cm["render_target"] = target
        mats[name] = cm
    return mats


def export_material_set(out_dir, o):
    """
    テクスチャだけを書き出して、テクスチャセットごとのマテリアルにする（core.stock_materials から）。
    戻り値: (mats, hints {テクスチャセット名: [メッシュ名]}) … hints は割り当て先の自動判定に使う
    """
    if not PJ.is_open():
        raise RuntimeError("プロジェクトが開かれていません")
    if not _wait_idle():
        raise RuntimeError("Painter が処理中です。終わってからもう一度ストックしてください")
    tex = export_textures(out_dir)
    mats = _mats_from_textures(tex)
    hints = {}
    for ts in TS.all_texture_sets():
        try:
            hints[_tsn(ts)] = list(ts.all_mesh_names())
        except Exception:
            pass
    return mats, hints


def assign_material_stock(mats, hints, stock):
    """マテリアルのストックを Painter に: 名前の合うテクスチャセットに塗りつぶしレイヤーで入れる。
    合うものが無く、マテリアルが 1 つなら今のテクスチャセットに入れる"""
    if not PJ.is_open() or not PJ.is_in_edition_state():
        core.notify("プロジェクトを開いてください", error=True)
        return []
    n = apply_materials(mats)
    if n:
        return ["%d" % n] * n
    if len(mats) == 1:
        try:
            st = TS.get_active_stack()
            name = _tsn(st.material()) if hasattr(st, "material") else None
        except Exception:
            name = None
        if name:
            cm = next(iter(mats.values()))
            n = apply_materials({usdkit.nkey(name): dict(cm, name=name)}, {name})
            return [name] * n
    core.notify("名前の合うテクスチャセットがありません（%s）" % ", ".join(sorted(m.get("name") or k for k, m in mats.items())[:5]),
                error=True)
    return []


def _wait_idle(timeout=120.0):
    """Painter の処理（レイヤーの計算・ベイクなど）が終わるのを待つ。終わったら True"""
    if not PJ.is_busy():
        return True
    from PySide6 import QtWidgets
    t0 = time.time()
    while PJ.is_busy() and time.time() - t0 < timeout:
        QtWidgets.QApplication.processEvents()
        time.sleep(0.05)
    return not PJ.is_busy()


def when_idle(fn):
    """Painter が処理中（レイヤーの計算・ベイクなど）なら、終わってから実行する"""
    try:
        if PJ.is_open() and PJ.is_busy():
            notify("Painter の処理が終わったら実行します…")
            PJ.execute_when_not_busy(lambda: fn())
            return None
    except Exception:
        pass
    return fn()


UI_EXTRA_BUTTONS = [("マテリアルをストック", lambda: when_idle(core.stock_materials)),
                    ("読み込み設定...", lambda: show_settings())]


# --------------------------------------------------------------------------------------
# 起動
# --------------------------------------------------------------------------------------
def show_window():
    from . import ui
    return ui.show_window()


def _remove_menus():
    """前に作った「Stock USD」メニューを消す（読み直しで参照をなくしたものも名前で探す）"""
    from PySide6 import QtWidgets
    mw = main_window()
    found = list(mw.findChildren(QtWidgets.QMenu, "StockPasteUSDMenu")) if mw is not None else []
    if _MENU is not None and _MENU not in found:
        found.append(_MENU)
    for m in found:
        try:
            UI.delete_ui_element(m)
        except Exception:
            try:
                m.menuAction().setVisible(False)
                m.deleteLater()
            except Exception:
                pass


def startup():
    usdproxy.install()
    rebuild_menu()
    core.init(__import__(__name__, fromlist=["x"]))


def rebuild_menu():
    """「Stock USD」メニューを作り直す（更新を読み直したときにも呼ばれる）"""
    global _MENU
    from PySide6 import QtWidgets
    _remove_menus()
    m = QtWidgets.QMenu("Stock USD", main_window())
    m.setObjectName("StockPasteUSDMenu")
    for text, fn in (("今のプロジェクトをストック", lambda: when_idle(core.stock_copy)),
                     ("マテリアルをストック", lambda: when_idle(core.stock_materials)),
                     ("最新のストックをペースト", lambda: core.paste_latest()),
                     (None, None),
                     ("ペーストの設定...", show_settings),
                     ("Stock Paste USD ウィンドウ...", show_window)):
        if text is None:
            m.addSeparator()
            continue
        a = m.addAction(text)
        a.triggered.connect(lambda _c=False, f=fn: f())
    UI.add_menu(m)
    _MENU = m


def shutdown():
    global _MENU
    try:
        core.shutdown()
    except Exception:
        pass
    try:
        _remove_menus()
    except Exception:
        pass
    _MENU = None
    usdproxy.shutdown()
