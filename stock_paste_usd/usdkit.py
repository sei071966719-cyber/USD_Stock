# -*- coding: utf-8 -*-
"""
USD まわりの共通処理（どの DCC からも同じコードを使う）

  * 共通マテリアル記述（canonical material）と USD への書き込み / 読み出し
  * カラースペース名の正規化、作業色空間の変換
  * 軸・単位の変換（オーバーライドレイヤー方式・頂点配列は C 速度で処理）
  * テクスチャの共有キャッシュ（ハードリンク優先）
  * サムネイル描画（間引き）
"""
from __future__ import annotations

import glob
import hashlib
import itertools
import json
import math
import os
import re
import shutil
import tempfile

# 一時ファイルの置き場（core が「ストックの保存先\.tmp」を入れる。None ならシステムの一時フォルダ）
TEMP_DIR = None
import time

MAT_ATTR = "stockPaste:material"
UDIM_GLOB = "[0-9][0-9][0-9][0-9]"

# 共通マテリアルのパラメータ: (名前, 種類 c=色 / f=数値, 既定値)
PARAMS = [
    ("base_weight", "f", 1.0), ("base_color", "c", (0.8, 0.8, 0.8)), ("metalness", "f", 0.0),
    ("diffuse_roughness", "f", 0.0),
    ("specular_weight", "f", 1.0), ("specular_color", "c", (1.0, 1.0, 1.0)),
    ("specular_roughness", "f", 0.3), ("specular_ior", "f", 1.5),
    ("transmission_weight", "f", 0.0), ("transmission_color", "c", (1.0, 1.0, 1.0)),
    ("coat_weight", "f", 0.0), ("coat_color", "c", (1.0, 1.0, 1.0)), ("coat_roughness", "f", 0.0),
    ("sheen_weight", "f", 0.0), ("sheen_color", "c", (1.0, 1.0, 1.0)), ("sheen_roughness", "f", 0.3),
    ("emission_weight", "f", 0.0), ("emission_color", "c", (1.0, 1.0, 1.0)),
    ("opacity", "f", 1.0),
]
V1_PARAMS = PARAMS
# 種類の表は v1 と v2（共通言語 v2 = matlang.schema）の両方の名前で引ける（同じ名前は同じ種類）。
# ストック（USD の stockPaste:material）に書くのは v2。v1 のホストには core が schema.for_host() で v1 の写しを渡す
from .matlang import schema as matlang  # noqa: E402

KIND = {n: k for n, k, _ in PARAMS}
KIND.update(matlang.KIND)
DEFAULT = {n: d for n, _, d in PARAMS}
for _n, _d in matlang.DEFAULT.items():
    DEFAULT.setdefault(_n, _d)
COLOR_PARAMS = [n for n, k, _ in PARAMS if k == "c"] + [n for n in matlang.COLOR_PARAMS
                                                        if n not in [p[0] for p in PARAMS]]

# UsdPreviewSurface への対応（どの DCC でも読める最低限の共通表現）
PREVIEW_MAP = {
    "base_color": "diffuseColor", "metalness": "metallic", "specular_roughness": "roughness",
    "specular_ior": "ior", "coat_weight": "clearcoat", "coat_roughness": "clearcoatRoughness",
    "opacity": "opacity",
}


_U_RX = re.compile(r"__U([0-9A-F]{4})")


# --------------------------------------------------------------------------------------
# V-Ray（VRayMtl）と共通マテリアルの読み替え。Maya / 3ds Max の両方で使う
#   V-Ray は「反射 / 屈折 / シーンの色が黒 = オフ」、光沢は Use Roughness がオフならグロス（1 - ラフネス）
# --------------------------------------------------------------------------------------
VRAY_GLOSS = ("specular_roughness", "coat_roughness", "sheen_roughness")


def _vray_dark(cm, key):
    P = cm.get(key) or {}
    if P.get("tex"):
        return False
    v = P.get("value")
    if v is None:
        return True
    v = list(v)[:3] if isinstance(v, (list, tuple)) else [v]
    return max([float(x) for x in v] or [0.0]) <= 1e-6


def vray_read_fix(cm, use_roughness, lock_ior, refraction_ior, illum_mult=1.0):
    """VRayMtl から読んだ値（cm）を standard surface の意味にそろえる"""
    if not use_roughness:
        for k in VRAY_GLOSS:
            P = cm.get(k)
            if not P:
                continue
            if P.get("value") is not None:
                P["value"] = 1.0 - float(P["value"])
            if P.get("tex"):
                P["tex"]["invert"] = not P["tex"].get("invert")
    if lock_ior and refraction_ior is not None:
        cm["specular_ior"] = {"value": float(refraction_ior)}
    # 反射の色が黒でも、ラフネス / メタルネスにテクスチャがあるもの（Painter のマップをつないだだけのもの）は
    # PBR として作られたものなので反射ありとして渡す（他のツールでツヤが消えないように）
    pbr = bool((cm.get("specular_roughness") or {}).get("tex") or (cm.get("metalness") or {}).get("tex"))
    for w, c in (("specular_weight", "specular_color"), ("transmission_weight", "transmission_color"),
                 ("sheen_weight", "sheen_color")):
        if not _vray_dark(cm, c):
            cm.setdefault(w, {"value": 1.0})
            continue
        on = (w == "specular_weight" and pbr)
        cm[w] = {"value": 1.0 if on else 0.0}
        cm[c] = {"value": [1.0, 1.0, 1.0]}
    if not _vray_dark(cm, "emission_color"):
        cm["emission_weight"] = {"value": float(illum_mult if illum_mult is not None else 1.0)}
    else:
        cm.pop("emission_color", None)
        cm["emission_weight"] = {"value": 0.0}
    op = cm.get("opacity")
    if op and op.get("tex") and op["tex"].get("ch") not in ("r", "g", "b", "a", "lum"):
        op["tex"]["ch"] = "r"
    return cm


def vray_prepare(cm):
    """共通マテリアル → VRayMtl に入れる前の調整（VRayMtl には発光の強さが無いので色に掛ける、など）"""
    cm = dict(cm)
    ew = cm.get("emission_weight")
    ec = cm.get("emission_color")
    if ec:
        w = float((ew or {}).get("value", 1.0 if ec.get("tex") else 0.0))
        if w <= 0:
            cm.pop("emission_color", None)
        elif not ec.get("tex"):
            v = list(ec.get("value") or [0.0, 0.0, 0.0])[:3]
            cm["emission_color"] = dict(ec, value=[x * w for x in v])
    # 反射のウェイトが 0 なら反射の色を黒（V-Ray は色で反射のオン / オフを決める）
    sw = cm.get("specular_weight") or {}
    if sw.get("value") is not None and float(sw["value"]) <= 0 and not sw.get("tex"):
        cm["specular_color"] = {"value": [0.0, 0.0, 0.0]}
    # 屈折・シーン: ウェイト 0 なら色を入れない（V-Ray の既定の黒 = オフのまま）
    for w, c in (("transmission_weight", "transmission_color"), ("sheen_weight", "sheen_color")):
        P = cm.get(w) or {}
        if not P.get("tex") and float(P.get("value", 0.0) or 0.0) <= 0:
            cm.pop(c, None)
        elif not cm.get(c):
            cm[c] = {"value": [1.0, 1.0, 1.0]}       # ウェイトだけあって色が無い: 白
    return cm


def u_encode(s):
    """半角以外の文字を「__U + 16 進 4 桁」（UTF-16 の 1 単位ずつ）にする。Unity 版（StockPasteUsdNames.cs）と同じ形式。
    古い USD（Blender 4.x の書き出し・Unity の USD）でも名前が消えずに残り、u_decode で元に戻せる"""
    if not s or all(ord(c) < 128 for c in s):
        return s
    out = []
    for ch in s:
        c = ord(ch)
        if c < 128:
            out.append(ch)
        elif c > 0xFFFF:
            c -= 0x10000
            out.append("__U%04X__U%04X" % (0xD800 + (c >> 10), 0xDC00 + (c & 0x3FF)))
        else:
            out.append("__U%04X" % c)
    return "".join(out)


def u_decode(s):
    """「__U7ACB」の形を元の文字に戻す（Unity / Blender 4.x のストックの名前）。その形が無ければそのまま"""
    if not s or "__U" not in s:
        return s
    t = _U_RX.sub(lambda m: chr(int(m.group(1), 16)), s)
    try:
        return t.encode("utf-16-le", "surrogatepass").decode("utf-16-le")   # サロゲートペアを 1 文字にまとめる
    except Exception:
        return t.encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace")


def nkey(name):
    """マテリアル名の照合キー（DCC ごとの名前の丸め方の違いを吸収）。
    記号・空白・「_」を外して小文字にする。全角の文字（日本語など）は残す
    （半角英数字だけにすると「髪」「顔」「金属」がどれも空の同じキーになり、別のマテリアルの中身が入る）。
    「__U7ACB」の形（Unity / Blender 4.x のストック）は元の文字に戻してから比べる。半角だけの名前の結果は以前と同じ"""
    name = re.sub(r"\.\d{3}$", "", u_decode(name or ""))
    return re.sub(r"[\W_]+", "", name.lower())


def fkey(name):
    """末尾の .001 なども含めた照合キー（Blender の「head.002」は USD では「head_002」になる。nkey だと head と head002 で合わない）"""
    return re.sub(r"[\W_]+", "", u_decode(name or "").lower())


def _akey(name):
    """半角英数字だけの照合キー（書き出しで全角の文字が「_」に置き換わったときの照合用。候補が 1 つのときだけ使う）"""
    name = re.sub(r"\.\d{3}$", "", u_decode(name or ""))
    return re.sub(r"[^a-z0-9]", "", name.lower())


# --------------------------------------------------------------------------------------
# カラースペース
# --------------------------------------------------------------------------------------
AP1_TO_709 = ((1.70505, -0.62179, -0.08326), (-0.13026, 1.14080, -0.01055), (-0.02400, -0.12897, 1.15297))
R709_TO_AP1 = ((0.61310, 0.33952, 0.04737), (0.07019, 0.91635, 0.01345), (0.02062, 0.10957, 0.86961))

CS_CANDIDATES = {
    "srgb_texture": ["sRGB Encoded Rec.709 (sRGB)", "sRGB", "sRGB - Texture", "srgb_texture",
                     "Utility - sRGB - Texture", "Input - Generic - sRGB - Texture", "sRGB Texture"],
    "raw": ["Raw", "raw", "Non-Color", "Utility - Raw", "Data", "data"],
    "acescg": ["ACEScg", "ACES - ACEScg", "acescg"],
    "lin_rec709": ["scene-linear Rec.709-sRGB", "Linear Rec.709 (sRGB)", "Linear Rec.709", "lin_rec709",
                   "Utility - Linear - sRGB", "Linear sRGB", "lin_srgb", "Linear"],
    "aces2065_1": ["ACES2065-1", "ACES - ACES2065-1"],
    "g22_rec709": ["Gamma 2.2 Encoded Rec.709", "Gamma 2.2 / Rec.709", "Gamma 2.2 Rec.709 - Texture"],
}
USD_CS_NAME = {"srgb_texture": "srgb_texture", "raw": "raw", "acescg": "acescg", "lin_rec709": "lin_rec709",
               "aces2065_1": "aces2065_1", "g22_rec709": "g22_rec709"}
LDR_EXT = (".png", ".jpg", ".jpeg", ".tif", ".tiff", ".tga", ".bmp", ".psd", ".gif", ".webp", ".dds")


def norm_cs(name):
    """DCC / OCIO のカラースペース名 → 共通トークン。不明なら 'ocio:<元の名前>'、空なら None"""
    if not name:
        return None
    n = str(name).strip().lower()
    if n in ("", "auto", "default", "none"):
        return None
    if "raw" in n or "non-color" in n or "non-colour" in n or n in ("data", "linear data"):
        return "raw"
    if "aces2065" in n:
        return "aces2065_1"
    if "acescg" in n:
        return "acescg"
    if ("linear" in n or n.startswith("lin_") or "lin " in n) and ("709" in n or "srgb" in n):
        return "lin_rec709"
    if n in ("linear", "lin_srgb", "scene_linear"):
        return "lin_rec709"
    if "srgb" in n and "ap1" not in n and "p3" not in n:
        return "srgb_texture"
    if "gamma 2.2" in n and "709" in n:
        return "g22_rec709"
    return "ocio:" + str(name)


def default_cs(is_color, path):
    """カラースペース不明のテクスチャの既定（色: LDR は sRGB / HDR はリニア、データ: Raw）"""
    if not is_color:
        return "raw"
    ext = os.path.splitext(path or "")[1].lower()
    return "srgb_texture" if ext in LDR_EXT or not ext else "lin_rec709"


def pick_cs(token, available, fallback):
    """共通トークン → その DCC の設定に実在するカラースペース名"""
    if not token:
        return fallback
    avail = list(available or [])
    if token.startswith("ocio:"):
        name = token[5:]
        return name if (not avail or name in avail) else fallback
    cands = CS_CANDIDATES.get(token, [])
    for c in cands:
        if c in avail:
            return c
    low = {a.lower(): a for a in avail}
    for c in cands:
        if c.lower() in low:
            return low[c.lower()]
    return fallback


def convert_color(rgb, src, dst):
    """作業色空間どうしの変換（ACEScg ⇄ Linear Rec.709、Bradford 順応込み）"""
    if src == dst or rgb is None:
        return list(rgb) if rgb is not None else None
    if src == "acescg" and dst == "lin_rec709":
        m = AP1_TO_709
    elif src == "lin_rec709" and dst == "acescg":
        m = R709_TO_AP1
    else:
        return list(rgb)
    r, g, b = rgb[0], rgb[1], rgb[2]
    # 広色域の色は Rec.709 では負の値になり得る。往復で元に戻るよう、ここでは切り捨てない
    return [m[i][0] * r + m[i][1] * g + m[i][2] * b for i in range(3)]


# 3 要素だが「色」ではないもの（チャンネルごとの距離の倍率）。作業色空間の行列変換をかけると意味が壊れる
# （(1, 0.35, 0.2) が ACEScg→709 で (1.47, 0.27, 0.16) になる。2026-12-16 Maya の動物園で確認）
NON_COLOR_TRIPLES = ("subsurface_radius_scale",)


def _convert_material_colors(cm, src, dst):
    if src == dst:
        return
    for k in COLOR_PARAMS:
        if k in NON_COLOR_TRIPLES:
            continue
        p = cm.get(k)
        if p and p.get("value") is not None:
            p["value"] = convert_color(p["value"], src, dst)
        if p and isinstance(p.get("node"), dict):
            # ノード層の色の定数（ランプのキーなど）も同じ作業色空間で書かれている
            from .matlang import graph as _graph
            _graph.convert_colors(p["node"], lambda c: convert_color(c, src, dst))


def iter_textures(cm):
    """マテリアル内の全テクスチャ記述 (dict) と「色かどうか」を返す"""
    from .matlang import graph as _graph
    for k, v in cm.items():
        if isinstance(v, dict) and isinstance(v.get("tex"), dict):
            yield v["tex"], (KIND.get(k) == "c")
        if isinstance(v, dict) and _graph.is_node(v.get("node")):
            # ノード層の画像（同じ dict を返すので、パスの付け替えもそのまま効く）
            for T in _graph.iter_images(v["node"]):
                yield T, (KIND.get(k) == "c" and T.get("ch", "rgb") == "rgb")


def iter_native_files(cm):
    """ソフト専用データ（cm["native"]）が参照する画像の記述 {"path", "bundled", "resolved"} を返す"""
    nat = cm.get("native") if isinstance(cm, dict) else None
    if isinstance(nat, dict):
        for F in nat.get("files") or []:
            if isinstance(F, dict):
                yield F


def fill_default_colorspaces(cm):
    for T, is_color in iter_textures(cm):
        if not T.get("cs"):
            T["cs"] = default_cs(is_color, T.get("file"))


# --------------------------------------------------------------------------------------
# テクスチャの共有キャッシュ
# --------------------------------------------------------------------------------------
def udim_files(path):
    """<UDIM> を含むパスの実ファイル一覧（含まなければそのファイル）"""
    if "<UDIM>" in path or "<udim>" in path:
        pat = glob.escape(path).replace(glob.escape("<UDIM>"), UDIM_GLOB).replace(glob.escape("<udim>"), UDIM_GLOB)
        pat = pat.replace("<UDIM>", UDIM_GLOB).replace("<udim>", UDIM_GLOB)
        return sorted(f for f in glob.glob(pat) if re.search(r"\d{4}\.[^.\\/]+$", f))
    return [path] if os.path.isfile(path) else []


_udim_files = udim_files


def first_tile(path):
    f = udim_files(path)
    return f[0] if f else path.replace("<UDIM>", "1001").replace("<udim>", "1001")


# 先に並列で測ったハッシュ（prehash_files）: (パス, 大きさ, 更新時刻 ns, ファイル番号) → (測った時刻, sha1)。
# 1 回のストックの中だけで使う: 入れるのは prehash_files だけで、finalize_stock が始めと終わりに消す
# （途中で失敗して消せなかったときのために、_SHA1_TTL 秒より古いものは使わない）。
# その場で書き換えて更新時刻まで戻した画像を、次のストックで古いハッシュのまま扱わないため（2026-12-19）
_SHA1_MEMO = {}
_SHA1_TTL = 120.0


def _sha1_stat_key(path):
    # ファイル番号（st_ino）も入れる: 大きさ・更新時刻が同じ別のファイルに置き換えられた（コピーで時刻も写された）ときも測り直す
    st = os.stat(path)
    return (os.path.normcase(os.path.abspath(path)), st.st_size, st.st_mtime_ns, st.st_ino)


def _sha1_of(path):
    h = hashlib.sha1()
    with open(path, "rb") as fh:
        for b in iter(lambda: fh.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _file_sha1(path, memo=True):
    """ファイルの中身の sha1。先に測ってあれば（prehash_files）それを使う。memo=False は必ず測る（コピーしたものを確かめるとき）"""
    if memo and _SHA1_MEMO:
        try:
            hit = _SHA1_MEMO.get(_sha1_stat_key(path))
            if hit and time.time() - hit[0] < _SHA1_TTL:
                return hit[1]
        except OSError:
            pass
    return _sha1_of(path)


def _prehash_one(f):
    try:
        key = _sha1_stat_key(f)
        t0 = time.time()
        d = _sha1_of(f)
        if _sha1_stat_key(f) == key:          # 測っている間に変わったものは覚えない
            _SHA1_MEMO[key] = (t0, d)
    except OSError:
        pass


def prehash_files(paths, workers=None):
    """画像の sha1 を並列に先に測っておく（hashlib は大きなデータで GIL を離すので、スレッドで速くなる）。
    結果は _file_sha1 の覚え書きに入るだけで、失敗しても何も変えない（あとで 1 枚ずつ測る）"""
    files = []
    for p in paths:
        try:
            for f in udim_files(os.path.normpath(p)):
                if f not in files:
                    files.append(f)
        except Exception:
            pass
    if len(files) < 2:
        return 0
    try:
        from concurrent.futures import ThreadPoolExecutor
        n = workers or max(1, min(8, (os.cpu_count() or 2)))
        with ThreadPoolExecutor(max_workers=n) as ex:
            list(ex.map(_prehash_one, files))
    except Exception:
        return 0
    return len(files)


def bundle_texture(src, cache_root, stock_dir, used_dirs):
    """
    テクスチャを <保存先>/texcache/<中身のハッシュ>/ に置き、ストックからの相対パスを返す。
    フォルダ名は画像の中身（UDIM はタイル全部の名前と中身）から決めるので、元の画像をあとで描き直しても、
    前に作ったストックのキャッシュは変わらない（一度できたキャッシュのファイルは書き換えない）。
    元の画像とは別のコピーにする（ハードリンクだと、元の画像をその場で上書きする保存でストックも変わる。
    2026-12-17 外部レビュー No.1 で再現）。
    コピーできなかったときは、元の場所をそのまま返す（キャッシュに無いファイルを指さない。No.6）
    """
    src = os.path.normpath(src)
    files = udim_files(src)
    if not files:
        return src.replace("\\", "/")
    try:
        sums = [(os.path.basename(f), _file_sha1(f)) for f in files]
        h = hashlib.sha1("\n".join("%s %s" % s for s in sums).encode("utf-8")).hexdigest()[:16]
        dst_dir = os.path.join(cache_root, h)
        os.makedirs(dst_dir, exist_ok=True)
        try:
            os.utime(dst_dir, None)     # 使用中の印（core._gc_texcache は最近更新されたキャッシュを消さない）
        except OSError:
            pass
        for f, (name, sha) in zip(files, sums):
            dst = os.path.join(dst_dir, name)
            if os.path.isfile(dst) and os.path.getsize(dst) == os.path.getsize(f):
                continue                # 同じフォルダ・同じ名前 = 同じ中身（下の確かめてから置き換えで、違う中身は入らない）
            tmp = "%s.%d.tmp" % (dst, os.getpid())
            if os.path.exists(tmp):
                os.remove(tmp)
            shutil.copy2(f, tmp)
            # ハッシュを測ったあと・コピーの前に画像が描き直されると、フォルダ名（ハッシュ）と中身が食い違う
            # （2026-12-19 自動レビュー No.5 で再現）→ コピーした中身を測り直し、違えばキャッシュに入れない
            if _file_sha1(tmp, memo=False) != sha:
                os.remove(tmp)
                raise OSError("コピー中に画像が書き換わりました: %s" % f)
            os.replace(tmp, dst)
            if not os.path.isfile(dst):
                raise OSError("コピーしたファイルがありません: %s" % dst)
    except OSError as e:
        print("[StockPasteUSD] テクスチャをストックに入れられません（元の場所を使います）%s: %s" % (src, e))
        return src.replace("\\", "/")
    used_dirs.add(h)
    rel = os.path.relpath(os.path.join(dst_dir, os.path.basename(src)), stock_dir)
    return rel.replace("\\", "/")


# --------------------------------------------------------------------------------------
# マテリアル: USD への書き込み
# --------------------------------------------------------------------------------------
def author_material(stage, prim, cm):
    """Material prim の中身を、共通マテリアルから作った UsdPreviewSurface ネットワークで置き換える。
    cm は v1 / v2 どちらでもよい。USD には
      outputs:surface        … UsdPreviewSurface（v1 の写しから。どこでも読める最低限）
      outputs:mtlx:surface   … ND_open_pbr_surface_surfaceshader（v2 の全パラメータ）
      stockPaste:material    … v2 の JSON（①意味層＋③母語層。自分のツール同士はこれを最優先で読む）
    を書く（RELEASE_PLAN §2.2）"""
    from pxr import Sdf, UsdShade, Gf

    cm2 = matlang.upgrade(cm)
    cm = matlang.to_v1(cm2)          # UsdPreviewSurface は v1 の写しから組む（v3.x と同じ結果になるように）

    for c in list(prim.GetAllChildren()):
        stage.RemovePrim(c.GetPath())
    for p in list(prim.GetAuthoredProperties()):
        n = p.GetName()
        if n.startswith("inputs:") or n.startswith("outputs:"):
            prim.RemoveProperty(n)

    T_ = Sdf.ValueTypeNames
    base = prim.GetPath()
    mat = UsdShade.Material(prim)
    surf = UsdShade.Shader.Define(stage, base.AppendChild("surface"))
    surf.CreateIdAttr("UsdPreviewSurface")
    readers, texnodes = {}, {}

    def tex_node(T, normal=False, flip_y=False):
        key = (T.get("file"), T.get("cs"), normal, flip_y, bool(T.get("invert")), tuple(T.get("scale", (1, 1))),
               tuple(T.get("offset", (0, 0))), T.get("rot", 0), T.get("uv", "st"))
        if key in texnodes:
            return texnodes[key]
        sh = UsdShade.Shader.Define(stage, base.AppendChild("tex%d" % len(texnodes)))
        sh.CreateIdAttr("UsdUVTexture")
        fa = sh.CreateInput("file", T_.Asset)
        fa.Set(Sdf.AssetPath(T.get("file", "")))
        cs = T.get("cs") or "raw"
        sh.CreateInput("sourceColorSpace", T_.Token).Set("sRGB" if cs == "srgb_texture" else "raw")
        try:
            fa.GetAttr().SetColorSpace(USD_CS_NAME.get(cs, cs[5:] if cs.startswith("ocio:") else cs))
        except Exception:
            pass
        sh.CreateInput("wrapS", T_.Token).Set("repeat")
        sh.CreateInput("wrapT", T_.Token).Set("repeat")
        if T.get("invert") and not normal:
            # 反転（スムースネス → ラフネスなど）: 1 - x
            sh.CreateInput("scale", T_.Float4).Set(Gf.Vec4f(-1.0, -1.0, -1.0, -1.0))
            sh.CreateInput("bias", T_.Float4).Set(Gf.Vec4f(1.0, 1.0, 1.0, 1.0))
        if normal:
            y = -2.0 if flip_y else 2.0
            sh.CreateInput("scale", T_.Float4).Set(Gf.Vec4f(2.0, y, 2.0, 1.0))
            sh.CreateInput("bias", T_.Float4).Set(Gf.Vec4f(-1.0, -y / 2.0, -1.0, 0.0))
        uv = T.get("uv") or "st"
        rd = readers.get(uv)
        if rd is None:
            rd = UsdShade.Shader.Define(stage, base.AppendChild("uv_" + re.sub(r"\W", "_", uv)))
            rd.CreateIdAttr("UsdPrimvarReader_float2")
            rd.CreateInput("varname", T_.String).Set(uv)
            rd.CreateOutput("result", T_.Float2)
            readers[uv] = rd
        src = rd
        sc, of, rot = T.get("scale", (1, 1)), T.get("offset", (0, 0)), T.get("rot", 0)
        if tuple(sc) != (1, 1) or tuple(of) != (0, 0) or rot:
            xf = UsdShade.Shader.Define(stage, base.AppendChild("xf%d" % len(texnodes)))
            xf.CreateIdAttr("UsdTransform2d")
            xf.CreateInput("in", T_.Float2).ConnectToSource(rd.ConnectableAPI(), "result")
            xf.CreateInput("scale", T_.Float2).Set(Gf.Vec2f(float(sc[0]), float(sc[1])))
            xf.CreateInput("translation", T_.Float2).Set(Gf.Vec2f(float(of[0]), float(of[1])))
            xf.CreateInput("rotation", T_.Float).Set(float(rot))
            xf.CreateOutput("result", T_.Float2)
            src = xf
        sh.CreateInput("st", T_.Float2).ConnectToSource(src.ConnectableAPI(), "result")
        texnodes[key] = sh
        return sh

    def connect(inp, T, is_color):
        tn = tex_node(T)
        if is_color:
            tn.CreateOutput("rgb", T_.Float3)
            inp.ConnectToSource(tn.ConnectableAPI(), "rgb")
        else:
            ch = T.get("ch", "r")
            ch = ch if ch in ("r", "g", "b", "a") else "r"
            tn.CreateOutput(ch, T_.Float)
            inp.ConnectToSource(tn.ConnectableAPI(), ch)

    for key, iname in PREVIEW_MAP.items():
        p = cm.get(key)
        if not p:
            continue
        is_color = KIND[key] == "c"
        inp = surf.CreateInput(iname, T_.Color3f if is_color else T_.Float)
        v = p.get("value")
        if v is not None:
            inp.Set(Gf.Vec3f(*[max(0.0, float(x)) for x in v[:3]]) if is_color else float(v))
        if p.get("tex"):
            connect(inp, p["tex"], is_color)

    # スペキュラーを弱めた・切ったマテリアル（つや無しのキャラなど）: UsdPreviewSurface のメタリック方式には
    # スペキュラーの強さが無いので、金属でなければスペキュラー方式にして反射率（F0）で表す
    sw, mt = cm.get("specular_weight") or {}, cm.get("metalness") or {}
    w_ = sw.get("value")
    if (w_ is not None and float(w_) < 0.999 and not sw.get("tex") and not mt.get("tex")
            and float(mt.get("value") or 0.0) < 1e-3):
        ior = float((cm.get("specular_ior") or {}).get("value") or 1.5)
        f0 = ((ior - 1.0) / (ior + 1.0)) ** 2 * float(w_)
        sc = (cm.get("specular_color") or {}).get("value") or (1.0, 1.0, 1.0)
        surf.CreateInput("useSpecularWorkflow", T_.Int).Set(1)
        surf.CreateInput("specularColor", T_.Color3f).Set(Gf.Vec3f(*[max(0.0, f0 * float(c)) for c in sc[:3]]))
    ew, ec = cm.get("emission_weight") or {}, cm.get("emission_color") or {}
    w = float(ew.get("value", 0.0) or 0.0)
    if w > 0.0 or ew.get("tex") or ec.get("tex"):
        inp = surf.CreateInput("emissiveColor", T_.Color3f)
        col = ec.get("value") or (1.0, 1.0, 1.0)
        inp.Set(Gf.Vec3f(*[float(c) * (w if w > 0 else 1.0) for c in col[:3]]))
        if ec.get("tex"):
            connect(inp, ec["tex"], True)

    n = cm.get("normal")
    if n and n.get("tex"):
        tn = tex_node(n["tex"], True, bool(n.get("flip_y")))
        tn.CreateOutput("rgb", T_.Float3)
        surf.CreateInput("normal", T_.Normal3f).ConnectToSource(tn.ConnectableAPI(), "rgb")

    surf.CreateOutput("surface", T_.Token)
    mat.CreateSurfaceOutput().ConnectToSource(surf.ConnectableAPI(), "surface")
    d = cm.get("displacement")
    if d and d.get("tex"):
        connect(surf.CreateInput("displacement", T_.Float), d["tex"], False)
        surf.CreateOutput("displacement", T_.Token)
        mat.CreateDisplacementOutput().ConnectToSource(surf.ConnectableAPI(), "displacement")

    try:
        _author_mtlx(stage, prim, cm2)
    except Exception as e:
        print("[StockPasteUSD] MaterialX を書けません %s: %s" % (prim.GetName(), e))
    prim.CreateAttribute(MAT_ATTR, T_.String, True).Set(json.dumps(cm2, ensure_ascii=False))


# OpenPBR（MaterialX）への対応。UsdPreviewSurface に無いパラメーター（コート・シーン・スペキュラーの強さ・透過など）も
# 標準の形で残すので、Houdini（Karma）・usdview・Omniverse・UE の Interchange など、このツールが無い環境でも同じ見た目になる
MTLX_MAP = {
    "base_weight": "base_weight", "base_color": "base_color", "metalness": "base_metalness",
    "diffuse_roughness": "base_diffuse_roughness", "specular_weight": "specular_weight",
    "specular_color": "specular_color", "specular_roughness": "specular_roughness", "specular_ior": "specular_ior",
    "transmission_weight": "transmission_weight", "transmission_color": "transmission_color",
    "coat_weight": "coat_weight", "coat_color": "coat_color", "coat_roughness": "coat_roughness",
    "sheen_weight": "fuzz_weight", "sheen_color": "fuzz_color", "sheen_roughness": "fuzz_roughness",
    "emission_color": "emission_color", "opacity": "geometry_opacity",
}
MTLX_CS = {"srgb_texture": "srgb_texture", "lin_rec709": "lin_rec709", "acescg": "acescg", "acescc": "acescc",
           "g22_rec709": "g22_rec709", "lin_srgb": "lin_rec709", "srgb": "srgb_texture"}


def _author_mtlx(stage, prim, cm):
    """Material に OpenPBR（MaterialX）のネットワークを足す（render context "mtlx"）。cm は共通言語 v2（v1 でも可）。
    emission_luminance は MaterialX の実装どおり emission_color にそのまま掛かる倍率（単位なし）として書く。
    長さ（subsurface_radius / transmission_depth）は共通言語の cm のまま書く（OpenPBR 1.1.2 の既定単位）"""
    from pxr import Sdf, UsdShade, Gf

    T_ = Sdf.ValueTypeNames
    base = prim.GetPath()
    mat = UsdShade.Material(prim)
    surf = UsdShade.Shader.Define(stage, base.AppendChild("mx_surface"))
    surf.CreateIdAttr("ND_open_pbr_surface_surfaceshader")
    nodes, uvs, count = {}, {}, [0]

    def node(prefix, nid):
        count[0] += 1
        sh = UsdShade.Shader.Define(stage, base.AppendChild("%s%d" % (prefix, count[0])))
        sh.CreateIdAttr(nid)
        return sh

    def uv_src(T):
        uv = T.get("uv") or "st"
        sc, of, rot = T.get("scale", (1, 1)), T.get("offset", (0, 0)), T.get("rot", 0)
        key = (uv, tuple(sc), tuple(of), rot)
        if key in uvs:
            return uvs[key]
        if uv == "st":
            tc = node("mx_uv", "ND_texcoord_vector2")
        else:
            tc = node("mx_uv", "ND_geompropvalue_vector2")
            tc.CreateInput("geomprop", T_.String).Set(uv)
        tc.CreateOutput("out", T_.Float2)
        out = tc
        if tuple(sc) != (1, 1) or tuple(of) != (0, 0) or rot:
            # UsdTransform2d と同じ順（拡大 → 回転 → 移動）
            m = node("mx_uvscale", "ND_multiply_vector2")
            m.CreateInput("in1", T_.Float2).ConnectToSource(out.ConnectableAPI(), "out")
            m.CreateInput("in2", T_.Float2).Set(Gf.Vec2f(float(sc[0]), float(sc[1])))
            m.CreateOutput("out", T_.Float2)
            out = m
            if rot:
                r = node("mx_uvrot", "ND_rotate2d_vector2")
                r.CreateInput("in", T_.Float2).ConnectToSource(out.ConnectableAPI(), "out")
                r.CreateInput("amount", T_.Float).Set(float(rot))
                r.CreateOutput("out", T_.Float2)
                out = r
            a = node("mx_uvmove", "ND_add_vector2")
            a.CreateInput("in1", T_.Float2).ConnectToSource(out.ConnectableAPI(), "out")
            a.CreateInput("in2", T_.Float2).Set(Gf.Vec2f(float(of[0]), float(of[1])))
            a.CreateOutput("out", T_.Float2)
            out = a
        uvs[key] = out
        return out

    def image(T, kind):
        """kind: color3 / vector4 / vector3。同じ画像・同じ型は 1 つの image ノードにまとめる"""
        key = (T.get("file"), T.get("cs"), kind, T.get("uv"), tuple(T.get("scale", (1, 1))),
               tuple(T.get("offset", (0, 0))), T.get("rot", 0))
        if key in nodes:
            return nodes[key]
        typ = {"color3": T_.Color3f, "vector4": T_.Float4, "vector3": T_.Float3}[kind]
        im = node("mx_img", "ND_image_" + kind)
        fa = im.CreateInput("file", T_.Asset)
        fa.Set(Sdf.AssetPath(T.get("file", "")))
        cs = MTLX_CS.get(T.get("cs") or "")
        if cs and kind == "color3":
            fa.GetAttr().SetColorSpace(cs)
        for nm in ("uaddressmode", "vaddressmode"):
            im.CreateInput(nm, T_.String).Set("periodic")
        im.CreateInput("texcoord", T_.Float2).ConnectToSource(uv_src(T).ConnectableAPI(), "out")
        im.CreateOutput("out", typ)
        nodes[key] = im
        return im

    def scalar(T):
        im = image(T, "vector4")
        idx = {"r": 0, "g": 1, "b": 2, "a": 3}.get(T.get("ch", "r"), 0)
        ex = node("mx_ch", "ND_extract_vector4")
        ex.CreateInput("in", T_.Float4).ConnectToSource(im.ConnectableAPI(), "out")
        ex.CreateInput("index", T_.Int).Set(idx)
        ex.CreateOutput("out", T_.Float)
        src = ex
        if T.get("invert"):
            iv = node("mx_invert", "ND_subtract_float")
            iv.CreateInput("in1", T_.Float).Set(1.0)
            iv.CreateInput("in2", T_.Float).ConnectToSource(ex.ConnectableAPI(), "out")
            iv.CreateOutput("out", T_.Float)
            src = iv
        return src

    cm = matlang.upgrade(cm)
    # 意味層のパラメータは OpenPBR と同じ名前なので、そのまま入力にする
    for key in matlang.NAMES:
        P = cm.get(key)
        if not isinstance(P, dict) or key == "emission_luminance":
            continue
        kind = matlang.KIND[key]
        v = P.get("value")
        if kind == "b":
            if v is not None:
                surf.CreateInput(key, T_.Bool).Set(bool(v))
            continue
        is_color = kind == "c"
        inp = surf.CreateInput(key, T_.Color3f if is_color else T_.Float)
        if v is not None:
            inp.Set(Gf.Vec3f(*[max(0.0, float(x)) for x in v[:3]]) if is_color else float(v))
        if isinstance(P.get("node"), dict):
            # ノード層: MaterialX の標準ノードの nodegraph として書く（書けないものは焼いた画像）
            try:
                if _author_mtlx_graph(stage, base, key, P["node"], is_color, image, inp):
                    continue
            except Exception:
                pass
        if P.get("tex"):
            src = image(P["tex"], "color3") if is_color else scalar(P["tex"])
            inp.ConnectToSource(src.ConnectableAPI(), "out")
    # 発光: v3.x と同じく「単位なし（1.0 = 1000 nits）」で書く。MaterialX 1.39 の open_pbr_surface の実装は
    # emission_luminance を emission_color にそのまま掛けるだけで、nits の正規化はレンダラー側（Arnold: nits_per_unit）。
    # nits のまま書くと Karma / usdview などで 1000 倍に光るので、各レンダラーでの実測（P3）までは v3.x の挙動を保つ
    el = cm.get("emission_luminance") or {}
    if el.get("value") is not None or el.get("tex"):
        inp = surf.CreateInput("emission_luminance", T_.Float)
        inp.Set(matlang.units.luminance_to_weight(el.get("value") or 0.0))
        if el.get("tex"):
            inp.ConnectToSource(scalar(el["tex"]).ConnectableAPI(), "out")
    n = cm.get("geometry_normal")
    if n and n.get("tex"):
        im = image(dict(n["tex"], cs="raw"), "vector3")
        src = im
        if n.get("flip_y"):
            # DirectX 形式（Y-）→ OpenGL 形式: g → 1 - g
            m = node("mx_nflip", "ND_multiply_vector3")
            m.CreateInput("in1", T_.Float3).ConnectToSource(im.ConnectableAPI(), "out")
            m.CreateInput("in2", T_.Float3).Set(Gf.Vec3f(1.0, -1.0, 1.0))
            m.CreateOutput("out", T_.Float3)
            a = node("mx_nflip", "ND_add_vector3")
            a.CreateInput("in1", T_.Float3).ConnectToSource(m.ConnectableAPI(), "out")
            a.CreateInput("in2", T_.Float3).Set(Gf.Vec3f(0.0, 1.0, 0.0))
            a.CreateOutput("out", T_.Float3)
            src = a
        nm = node("mx_normalmap", "ND_normalmap_float")
        nm.CreateInput("in", T_.Float3).ConnectToSource(src.ConnectableAPI(), "out")
        nm.CreateInput("scale", T_.Float).Set(float(n.get("strength", 1.0) or 1.0))
        nm.CreateOutput("out", T_.Float3)
        surf.CreateInput("geometry_normal", T_.Float3).ConnectToSource(nm.ConnectableAPI(), "out")
    surf.CreateOutput("out", T_.Token)
    mat.CreateSurfaceOutput("mtlx").ConnectToSource(surf.ConnectableAPI(), "out")


def _mtlx_graph_ok(g):
    """MaterialX の標準ノードだけで書ける木か（spu:bake・作業色空間の違うノードは書かない）"""
    from .matlang import graph as G
    for x in G.walk(g):
        if x["type"] == "spu:bake" or (x.get("space") or "lin_rec709") != "lin_rec709":
            return False
        if x["type"] == "spu:layer" and any(L.get("mode", "over") not in G.LAYER_MODES for L in x.get("layers") or []):
            return False
    return True


def _author_mtlx_graph(stage, base, key, g, is_color, image, inp):
    """P["node"] を UsdShade.NodeGraph（mx_graph_<key>）に MaterialX の標準ノードで書いて inp につなぐ。
    中は全部 color3 で計算し、スカラーの入力には最後に R を取り出す。書けなければ False（呼び出し側は焼いた画像）。
    ノードの意味は MaterialX 1.39 の標準ライブラリ（https://materialx.org/assets/MaterialX.Specification.html）"""
    from pxr import Gf, Sdf, UsdShade
    from .matlang import graph as G
    if not _mtlx_graph_ok(g):
        return False
    T_ = Sdf.ValueTypeNames
    ng = UsdShade.NodeGraph.Define(stage, base.AppendChild("mx_graph_" + key))
    gp = ng.GetPath()
    n_ = [0]
    C3 = T_.Color3f

    def node(nid, out_type=C3):
        n_[0] += 1
        sh = UsdShade.Shader.Define(stage, gp.AppendChild("n%d" % n_[0]))
        sh.CreateIdAttr(nid)
        sh.CreateOutput("out", out_type)
        return sh

    def c3(v):
        v = [float(x) for x in v][:3] if isinstance(v, (list, tuple)) else [float(v)] * 3
        return Gf.Vec3f(*v)

    def put(sh, name, x, typ=C3):
        """入力 name に、ノード（Shader）か定数を入れる"""
        i = sh.CreateInput(name, typ)
        if isinstance(x, UsdShade.Shader):
            if typ == T_.Float and x.GetOutput("out").GetTypeName() != T_.Float:
                x = first(x)
            elif typ == C3 and x.GetOutput("out").GetTypeName() == T_.Float:
                cv = node("ND_convert_float_color3")
                cv.CreateInput("in", T_.Float).ConnectToSource(x.ConnectableAPI(), "out")
                x = cv
            i.ConnectToSource(x.ConnectableAPI(), "out")
        elif typ == T_.Float:
            i.Set(float(x[0] if isinstance(x, (list, tuple)) else x))
        else:
            i.Set(c3(x))

    def first(x):
        ex = node("ND_extract_color3", T_.Float)
        ex.CreateInput("in", C3).ConnectToSource(x.ConnectableAPI(), "out")
        ex.CreateInput("index", T_.Int).Set(0)
        return ex

    def b(x):
        if not G.is_node(x):
            return x if x is not None else 0.0
        t = x["type"]
        if t == "constant":
            return x.get("value", 0.0)
        if t == "image":
            T = x["tex"]
            ch = T.get("ch") or "rgb"
            if ch == "rgb":
                im = image(T, "color3")
                src = im
                if T.get("invert"):
                    s = node("ND_subtract_color3")
                    put(s, "in1", 1.0)
                    s.CreateInput("in2", C3).ConnectToSource(im.ConnectableAPI(), "out")
                    src = s
                return src
            im = image(dict(T, cs=T.get("cs") or "raw"), "vector4")
            ex = node("ND_extract_vector4", T_.Float)
            ex.CreateInput("in", T_.Float4).ConnectToSource(im.ConnectableAPI(), "out")
            ex.CreateInput("index", T_.Int).Set({"r": 0, "g": 1, "b": 2, "a": 3}.get(ch, 0))
            src = ex
            if T.get("invert"):
                s = node("ND_subtract_float", T_.Float)
                s.CreateInput("in1", T_.Float).Set(1.0)
                s.CreateInput("in2", T_.Float).ConnectToSource(ex.ConnectableAPI(), "out")
                src = s
            return src
        if t == "texcoord":
            tc = node("ND_texcoord_vector2", T_.Float2)
            ex = node("ND_extract_vector2", T_.Float)
            ex.CreateInput("in", T_.Float2).ConnectToSource(tc.ConnectableAPI(), "out")
            ex.CreateInput("index", T_.Int).Set(int(x.get("index", 0)))
            return ex
        if t in ("multiply", "add", "subtract"):
            s = node("ND_%s_color3" % t)
            put(s, "in1", b(x.get("in1", 0.0)))
            put(s, "in2", b(x.get("in2", 1.0 if t == "multiply" else 0.0)))
            return s
        if t == "mix":
            s = node("ND_mix_color3")
            put(s, "fg", b(x.get("fg", 0.0)))
            put(s, "bg", b(x.get("bg", 0.0)))
            put(s, "mix", b(x.get("mix", 0.0)), T_.Float)
            return s
        if t == "invert":
            s = node("ND_subtract_color3")
            put(s, "in1", b(x.get("amount", 1.0)))
            put(s, "in2", b(x.get("in", 0.0)))
            return s
        if t in ("clamp", "smoothstep"):
            s = node("ND_%s_color3" % t)
            put(s, "in", b(x.get("in", 0.0)))
            put(s, "low", b(x.get("low", 0.0)))
            put(s, "high", b(x.get("high", 1.0)))
            return s
        if t == "remap":
            s = node("ND_remap_color3")
            for k, d in (("in", 0.0), ("inlow", 0.0), ("inhigh", 1.0), ("outlow", 0.0), ("outhigh", 1.0)):
                put(s, k, b(x.get(k, d)))
            return s
        if t == "extract":
            s = node("ND_extract_color3", T_.Float)
            put(s, "in", b(x.get("in", 0.0)))
            s.CreateInput("index", T_.Int).Set(min(int(x.get("index", 0)), 2))
            return s
        if t == "combine3":
            s = node("ND_combine3_color3")
            for k in ("in1", "in2", "in3"):
                put(s, k, b(x.get(k, 0.0)), T_.Float)
            return s
        if t == "luminance":
            s = node("ND_luminance_color3")
            put(s, "in", b(x.get("in", 0.0)))
            return s
        if t == "hsvadjust":
            s = node("ND_hsvadjust_color3")
            put(s, "in", b(x.get("in", 0.0)))
            s.CreateInput("amount", T_.Float3).Set(Gf.Vec3f(*[float(a) for a in (x.get("amount") or [0, 1, 1])][:3]))
            return s
        if t == "ifgreater":
            s = node("ND_ifgreater_color3")
            put(s, "value1", b(x.get("value1", 0.0)), T_.Float)
            put(s, "value2", b(x.get("value2", 0.0)), T_.Float)
            put(s, "in1", b(x.get("in1", 0.0)))
            put(s, "in2", b(x.get("in2", 0.0)))
            return s
        if t == "spu:ramp":
            # キーの間を順に mix で重ねる（線形 = clamp した比、smooth = smoothstep、constant = 次のキーを越えたら切り替え）
            keys = sorted(x.get("keys") or [[0.0, 0.0]], key=lambda k: float(k[0]))
            xin = b(x.get("in", 0.0))
            out = keys[0][1]
            for (p0, _), (p1, c1) in zip(keys, keys[1:]):
                p0, p1 = float(p0), float(p1)
                interp = x.get("interp", "linear")
                if interp == "constant":
                    f = node("ND_ifgreatereq_float", T_.Float)
                    put(f, "value1", xin, T_.Float)
                    f.CreateInput("value2", T_.Float).Set(p1)
                    f.CreateInput("in1", T_.Float).Set(1.0)
                    f.CreateInput("in2", T_.Float).Set(0.0)
                elif interp == "smooth":
                    f = node("ND_smoothstep_float", T_.Float)
                    put(f, "in", xin, T_.Float)
                    f.CreateInput("low", T_.Float).Set(p0)
                    f.CreateInput("high", T_.Float).Set(max(p1, p0 + 1e-6))
                else:
                    f = node("ND_remap_float", T_.Float)
                    put(f, "in", xin, T_.Float)
                    f.CreateInput("inlow", T_.Float).Set(p0)
                    f.CreateInput("inhigh", T_.Float).Set(max(p1, p0 + 1e-6))
                    f.CreateInput("outlow", T_.Float).Set(0.0)
                    f.CreateInput("outhigh", T_.Float).Set(1.0)
                    cl = node("ND_clamp_float", T_.Float)
                    cl.CreateInput("in", T_.Float).ConnectToSource(f.ConnectableAPI(), "out")
                    cl.CreateInput("low", T_.Float).Set(0.0)
                    cl.CreateInput("high", T_.Float).Set(1.0)
                    f = cl
                m = node("ND_mix_color3")
                put(m, "fg", c1)
                put(m, "bg", out)
                m.CreateInput("mix", T_.Float).ConnectToSource(f.ConnectableAPI(), "out")
                out = m
            return out
        if t == "spu:layer":
            out = [0.0, 0.0, 0.0]
            for L in x.get("layers") or []:
                mode = L.get("mode", "over")
                c = b(L.get("in", 0.0))
                if mode == "over":
                    top = c
                elif mode == "screen":
                    top = node("ND_screen_color3")
                    put(top, "fg", c)
                    put(top, "bg", out)
                    top.CreateInput("mix", T_.Float).Set(1.0)
                elif mode == "difference":
                    d = node("ND_subtract_color3")
                    put(d, "in1", out)
                    put(d, "in2", c)
                    top = node("ND_absval_color3")
                    put(top, "in", d)
                else:
                    top = node({"multiply": "ND_multiply_color3", "add": "ND_add_color3", "subtract": "ND_subtract_color3",
                                "lighten": "ND_max_color3", "darken": "ND_min_color3"}[mode])
                    put(top, "in1", out)
                    put(top, "in2", c)
                a = L.get("alpha", 1.0)
                if not G.is_node(a) and float(a[0] if isinstance(a, (list, tuple)) else a) == 1.0:
                    out = top
                    continue
                m = node("ND_mix_color3")
                put(m, "fg", top)
                put(m, "bg", out)
                put(m, "mix", b(a), T_.Float)
                out = m
            return out
        raise LookupError(t)

    try:
        res = b(g)
    except Exception:
        res = None
    if not isinstance(res, UsdShade.Shader):
        stage.RemovePrim(gp)
        return False
    typ = C3 if is_color else T_.Float
    if not is_color and res.GetOutput("out").GetTypeName() != T_.Float:
        res = first(res)
    elif is_color and res.GetOutput("out").GetTypeName() == T_.Float:
        cv = node("ND_convert_float_color3")
        cv.CreateInput("in", T_.Float).ConnectToSource(res.ConnectableAPI(), "out")
        res = cv
    o = ng.CreateOutput("out", typ)
    o.ConnectToSource(res.ConnectableAPI(), "out")
    inp.ConnectToSource(o)
    return True


def relink_texture(src, search_dirs):
    """見つからないテクスチャを探す（プロジェクトを別の場所・別の PC に移したときなど）。
    パスの後ろの部分（sourceimages/tex/a.png など）を各フォルダにつないで探し、だめならファイル名で探す。
    見つからなければ元のパスのまま返す"""
    if not src or udim_files(src) or not search_dirs:
        return src
    parts = [p for p in re.split(r"[\\/]", src) if p]
    for d in search_dirs:
        for k in range(min(4, len(parts) - 1), 0, -1):
            cand = os.path.join(d, *parts[-k:])
            if udim_files(cand):
                return cand.replace("\\", "/")
    name = parts[-1].lower() if parts else ""
    if not name:
        return src
    idx = _file_index(tuple(search_dirs))
    if "<udim>" in name:
        pat = re.compile("^" + re.escape(name).replace(re.escape("<udim>"), r"\d{4}") + "$")
        for f, full in idx.items():
            if pat.match(f):
                return os.path.join(os.path.dirname(full), parts[-1]).replace("\\", "/")
        return src
    found = idx.get(name)
    return found.replace("\\", "/") if found else src


_FILE_INDEX = {}


def _file_index(search_dirs):
    """探す場所のファイル名一覧（小文字 → パス）。1 回のストックの間は使い回す（同じフォルダを何度も歩かない）"""
    key = (search_dirs, int(time.time() // 30))
    if key in _FILE_INDEX:
        return _FILE_INDEX[key]
    _FILE_INDEX.clear()
    idx, budget = {}, 50000
    for d in search_dirs:
        if not os.path.isdir(d):
            continue
        base_depth = d.rstrip("\\/").count(os.sep)
        for root, dirs, files in os.walk(d):
            if root.count(os.sep) - base_depth >= 4:
                dirs[:] = []
            dirs[:] = [x for x in dirs if not x.startswith(".")]
            for f in files:
                idx.setdefault(f.lower(), os.path.join(root, f))
            budget -= len(files)
            if budget <= 0:
                break
    _FILE_INDEX[key] = idx
    return idx


def finalize_stock(usd_path, mats, src_space, cache_root, stock_dir, bundle=True, search_dirs=None, instance=True,
                   out_path=None, keep_unbound=False):
    """
    書き出した USD の Material を共通マテリアルで上書きし、テクスチャをキャッシュへ。
    mats: {マテリアル名: 共通マテリアル}（色は書き出し元の作業色空間）
    戻り値: {'materials': n, 'textures': n, 'tex_dirs': [...], 'colors': {prim名: 表示色}}
    """
    from pxr import Sdf, Usd, UsdShade

    info = {"materials": 0, "textures": 0, "tex_dirs": [], "colors": {}, "cms": {}, "missing": [], "relinked": []}
    layer = Sdf.Layer.FindOrOpen(usd_path)
    try:
        info["native_instances"] = _expand_native_instances(layer)
    except Exception as e:
        print("[StockPasteUSD] ネイティブインスタンスを戻せません: %s" % e)
    stage = Usd.Stage.Open(layer)
    try:
        info["blendshapes_fixed"] = _sanitize_blendshapes(stage)
    except Exception:
        info["blendshapes_fixed"] = 0
    try:
        info["joints_fixed"] = _relative_joint_paths(stage)
    except Exception as e:
        print("[StockPasteUSD] ジョイントの名前を直せません: %s" % e)
    if not mats:
        if instance:
            try:
                info["prototypes"], info["instances"] = _instance_duplicates(layer)
            except Exception as e:
                print("[StockPasteUSD] 同じ形のメッシュをまとめられません: %s" % e)
        _finish_layer(layer, usd_path, out_path)
        return info
    _color_cache(cache_root)
    by_key = {nkey(k): v for k, v in mats.items()}
    by_full = {fkey(k): v for k, v in mats.items()}
    # USD の書き出し（Blender 4.2 など）が全角の名前を「___」にしたときの照合: 半角だけのキーで、候補が 1 つに決まるときだけ
    _ak = {}
    for k, v in mats.items():
        _ak.setdefault(_akey(k), []).append(v)
    by_ascii = {a: l[0] for a, l in _ak.items() if len(l) == 1}
    used, seen_tex = set(), {}
    try:
        info["pruned"] = 0 if keep_unbound else _prune_unused_materials(stage)
    except Exception:
        info["pruned"] = 0
    prims = [p for p in stage.TraverseAll() if p.IsA(UsdShade.Material)]
    _SHA1_MEMO.clear()
    if bundle:
        # 画像の中身のハッシュ（キャッシュのフォルダ名）を先に並列で測る（実リグ 22 枚 549 MB: 1 枚ずつ 1.3 s。2026-12-19 実測）
        try:
            pre = []
            for cm0 in mats.values():
                for T, _ in iter_textures(matlang.upgrade(cm0)):
                    if T.get("file"):
                        pre.append(T["file"])
            prehash_files(pre)
        except Exception:
            pass
    for prim in prims:
        cm = by_full.get(fkey(prim.GetName())) or by_key.get(nkey(prim.GetName()))
        if not cm and not re.search(r"[^\x00-\x7f]", u_decode(prim.GetName())):
            cm = by_ascii.get(_akey(prim.GetName()))
        if not cm:
            continue
        cm = matlang.upgrade(cm)             # 写しを作る。v1 で渡されても v2 にそろえる
        fill_default_colorspaces(cm)
        _convert_material_colors(cm, src_space, "lin_rec709")
        for T, _ in iter_textures(cm):
            src = T.get("file") or ""
            if src and src not in seen_tex and not udim_files(src):
                found = relink_texture(src, search_dirs)
                if found != src:
                    info["relinked"].append((src, found))
                    seen_tex[src] = bundle_texture(found, cache_root, stock_dir, used) if bundle else found
                elif src not in info["missing"]:
                    info["missing"].append(src)
            if src not in seen_tex:
                seen_tex[src] = bundle_texture(src, cache_root, stock_dir, used) if (bundle and src) else src.replace("\\", "/")
            T["src"] = src.replace("\\", "/")
            T["file"] = seen_tex[src]
        for F in iter_native_files(cm):
            # ソフト専用データ（元のノード構成など）が参照する画像も、同じキャッシュに入れる
            src = F.get("path") or ""
            if not src or "://" in src:
                continue
            if src not in seen_tex:
                found = src if udim_files(src) else relink_texture(src, search_dirs)
                seen_tex[src] = bundle_texture(found, cache_root, stock_dir, used) if (bundle and udim_files(found)) else None
            if seen_tex[src]:
                F["bundled"] = seen_tex[src]
        author_material(stage, prim, cm)
        # materials.json のキーは元の名前（Blender 4.x の書き出しは全角の名前を「__U7ACB」の形で USD に書く。
        # Unity などの読み込み側は、読んだ名前を元に戻してから照合する）
        info["cms"][u_decode(prim.GetName())] = cm
        info["materials"] += 1
        info["colors"][u_decode(prim.GetName())] = _display_color(cm, stock_dir)
    _SHA1_MEMO.clear()
    try:
        _merge_single_subsets(stage)
    except Exception:
        pass
    if instance:
        try:
            info["prototypes"], info["instances"] = _instance_duplicates(layer)
        except Exception as e:
            print("[StockPasteUSD] 同じ形のメッシュをまとめられません: %s" % e)
    info["bindings"] = collect_bindings(stage)
    _finish_layer(layer, usd_path, out_path)
    _color_cache(cache_root, save=True)
    info["textures"] = len(seen_tex)
    info["tex_dirs"] = sorted(used)
    return info


def _relative_joint_paths(stage):
    """
    ジョイントの名前を UsdSkel の決まり（スケルトンからの相対パス "upper/lower"）に直す。
    3ds Max 2026 の USD 書き出しは "/<ルート>/Bones/<ノードの階層>/upper" の形（先頭が / の絶対パス）で書き、
    Unity の USD パッケージはこれを読めない（Ill-formed SdfPath。ボーンの動きが付かない。2026-12-17 実測）。
    全ジョイントに共通する先頭の部分（ボーンでないノードの階層）を外す。Skeleton・SkelAnimation・メッシュの skel:joints を同じ規則で直す。
    戻り値: 直したスケルトンの数
    """
    from pxr import UsdSkel, Vt

    def common_dir(names):
        parts = [n.split("/") for n in names]
        k = 0
        while all(len(p) > k + 1 for p in parts) and len(set(p[k] for p in parts)) == 1:
            k += 1
        return k

    fixed, maps = 0, []
    for prim in stage.Traverse():
        if not prim.IsA(UsdSkel.Skeleton):
            continue
        attr = UsdSkel.Skeleton(prim).GetJointsAttr()
        joints = list(attr.Get() or [])
        if not joints or not all(str(j).startswith("/") for j in joints):
            continue
        names = [str(j).lstrip("/") for j in joints]
        k = common_dir(names)
        new = ["/".join(n.split("/")[k:]) for n in names]
        if len(set(new)) != len(new) or not all(new):
            continue
        m = dict(zip([str(j) for j in joints], new))
        attr.Set(Vt.TokenArray(new))
        maps.append(m)
        fixed += 1
    if not maps:
        return 0
    m_all = {}
    for m in maps:
        m_all.update(m)
    for prim in stage.Traverse():
        attrs = []
        if prim.IsA(UsdSkel.Animation):
            attrs.append(UsdSkel.Animation(prim).GetJointsAttr())
        if prim.HasAttribute("skel:joints"):
            attrs.append(prim.GetAttribute("skel:joints"))
        for a in attrs:
            v = a.Get()
            if v and any(str(j) in m_all for j in v):
                a.Set(Vt.TokenArray([m_all.get(str(j), str(j)) for j in v]))
    return fixed


def _sanitize_blendshapes(stage):
    """ブレンドシェイプを仕様どおりに直す（読み込み側が落ちたり、重くなったりしないように）
      * normalOffsets の数が offsets と違うもの（3ds Max の書き出し）は外す。Maya の読み込みがこれで強制終了する
      * 全頂点ぶんの offsets（3ds Max の書き出し）は、動く頂点だけ（pointIndices 付き）にする。ファイルも読み込みも軽くなる"""
    from pxr import UsdSkel, Vt
    np = _np()
    fixed = 0
    for prim in stage.Traverse():
        if not prim.IsA(UsdSkel.BlendShape):
            continue
        bs = UsdSkel.BlendShape(prim)
        offs = bs.GetOffsetsAttr().Get()
        if offs is None:
            continue
        na = bs.GetNormalOffsetsAttr()
        nrm = na.Get() if na and na.HasAuthoredValue() else None
        if nrm is not None and len(nrm) != len(offs):
            prim.RemoveProperty("normalOffsets")
            nrm = None
            fixed += 1
        pia = bs.GetPointIndicesAttr()
        if (not pia or not pia.HasAuthoredValue() or not len(pia.Get() or [])) and np is not None and len(offs) > 64:
            a = np.asarray(offs, dtype=np.float32).reshape(-1, 3)
            moving = np.nonzero(np.abs(a).max(1) > 1e-7)[0]
            if len(moving) < 0.9 * len(a):
                bs.GetOffsetsAttr().Set(Vt.Vec3fArray.FromNumpy(a[moving]) if hasattr(Vt.Vec3fArray, "FromNumpy") else Vt.Vec3fArray([tuple(map(float, v)) for v in a[moving]]))
                bs.CreatePointIndicesAttr().Set(Vt.IntArray([int(i) for i in moving]))
                if nrm is not None:
                    n = np.asarray(nrm, dtype=np.float32).reshape(-1, 3)[moving]
                    na.Set(Vt.Vec3fArray.FromNumpy(n) if hasattr(Vt.Vec3fArray, "FromNumpy") else Vt.Vec3fArray([tuple(map(float, v)) for v in n]))
                fixed += 1
    return fixed


def _prune_unused_materials(stage):
    """
    どのメッシュにも割り当てられていない Material を消す。
    Maya はシーン中のシェーディンググループをまとめて書き出すことがあり、
    背景シーンだと 100 個以上の未使用マテリアルが入って、各 DCC の読み込みが重くなる（Unity では余計なマテリアルも作られる）。
    """
    from pxr import UsdShade
    bound = set()
    mats = []
    for prim in stage.TraverseAll():
        if prim.IsA(UsdShade.Material):
            mats.append(prim)
            continue
        for rel in prim.GetRelationships():
            if rel.GetName().startswith("material:binding"):
                bound.update(rel.GetTargets())
    if not bound or not mats:
        return 0
    removed = 0
    for prim in mats:
        path = prim.GetPath()
        if path in bound or any(b.HasPrefix(path) or path.HasPrefix(b) for b in bound):
            continue
        if stage.RemovePrim(path):
            removed += 1
    return removed


def _np():
    try:
        import numpy
        return numpy
    except Exception:
        return None


def _point_colors(mesh, npts):
    """メッシュの頂点カラー（Maya のカラーセットなど。displayColor 以外）を、点ごとの RGBA（平らなリスト）にする。
    無いとき、全部白（= 頂点カラーなしと同じ）のときは None。numpy があれば速く処理する"""
    from pxr import UsdGeom

    cands = []
    for pv in UsdGeom.PrimvarsAPI(mesh.GetPrim()).GetPrimvars():
        name = pv.GetPrimvarName()
        if name in ("displayColor", "displayOpacity") or name.startswith("skel:"):
            continue
        tn = str(pv.GetTypeName())
        if tn in ("color3f[]", "color4f[]") or (tn in ("float4[]", "float3[]") and "col" in name.lower()):
            cands.append(pv)
    if not cands or not npts:
        return None
    np = _np()
    if np is None:
        fast = _point_colors_flat(mesh, npts, cands)
        if fast is not False:
            return fast

    def arr(v):
        if np is not None:
            a = np.asarray(v, dtype=np.float32).reshape(len(v), -1)
        else:
            a = [list(map(float, e)) for e in v]
        return a

    def varies(a):
        if np is not None:
            return bool(len(a) and (a.max(axis=0) - a.min(axis=0)).max() > 1e-3)
        # numpy の道と同じ「最大 − 最小 > 0.001」（Codex 通し点検 1219 No.11: 先頭からの差で見ると、選ぶカラーセットが変わることがあった）
        return bool(a) and any(max(e[i] for e in a) - min(e[i] for e in a) > 1e-3 for i in range(len(a[0])))

    # カラーセットが複数あるときは、値に変化がある（＝意味のある）ものを優先する
    pv, vals = None, None
    for c in sorted(cands, key=lambda x: x.GetPrimvarName()):
        v = c.ComputeFlattened()
        if not v:
            continue
        a = arr(v)
        if pv is None:
            pv, vals = c, a
        if varies(a):
            pv, vals = c, a
            break
    if vals is None or not len(vals):
        return None
    ncomp = len(vals[0])
    interp = pv.GetInterpolation()
    if np is not None:
        rgba = np.ones((len(vals), 4), dtype=np.float32)
        rgba[:, :min(4, ncomp)] = vals[:, :min(4, ncomp)]
        out = np.ones((npts, 4), dtype=np.float32)
        if interp in ("vertex", "varying") and len(rgba) >= npts:
            out = rgba[:npts]
        elif interp == "constant":
            out[:] = rgba[0]
        else:
            counts = np.asarray(mesh.GetFaceVertexCountsAttr().Get() or [], dtype=np.int64)
            fvi = np.asarray(mesh.GetFaceVertexIndicesAttr().Get() or [], dtype=np.int64)
            src = np.arange(len(fvi)) if interp == "faceVarying" else np.repeat(np.arange(len(counts)), counts)
            ok = (src < len(rgba)) & (fvi < npts)
            pts_, first = np.unique(fvi[ok], return_index=True)     # 点ごとに最初に出てくる面頂点の色
            out[pts_] = rgba[src[ok][first]]
        if np.all(np.abs(out - 1.0) < 1e-4):
            return None                                   # 全部白なら頂点カラーなしと同じ
        return [round(float(x), 4) for x in out.ravel()]
    # numpy が無い環境
    def c4(e):
        return [float(e[0]), float(e[1]), float(e[2]), float(e[3]) if len(e) > 3 else 1.0]
    out = [None] * npts
    if interp in ("vertex", "varying") and len(vals) >= npts:
        out = [c4(vals[i]) for i in range(npts)]
    elif interp == "constant":
        out = [c4(vals[0])] * npts
    else:
        counts = mesh.GetFaceVertexCountsAttr().Get() or []
        fvi = mesh.GetFaceVertexIndicesAttr().Get() or []
        k = 0
        for f, c in enumerate(counts):
            for j in range(c):
                pi = fvi[k]
                if pi < npts and out[pi] is None:
                    e = vals[k] if interp == "faceVarying" and k < len(vals) else vals[f] if f < len(vals) else None
                    if e is not None:
                        out[pi] = c4(e)
                k += 1
    flat = [round(x, 4) for col in out for x in (col if col is not None else (1.0, 1.0, 1.0, 1.0))]
    return None if all(abs(x - 1.0) < 1e-4 for x in flat) else flat


def _point_colors_flat(mesh, npts, cands):
    """_point_colors の numpy の無い環境（Unreal の Python）用: USD の配列のバイト列を array で扱う（numpy の道と同じ結果）。
    1 要素ずつリストにすると実リグ（32 メッシュ）で 1.5 秒かかった（2026-12-19 実測）。使えない配列なら False"""
    import array as _array
    import sys as _sys
    if _sys.byteorder != "little":
        return False

    def flat(v):
        try:
            m = memoryview(v)
        except TypeError:
            return None, 0
        if m.format != "f" or m.itemsize != 4 or m.ndim != 2:
            return None, 0
        a = _array.array("f")
        a.frombytes(m.tobytes())
        return a, m.shape[1]

    def varies(a, nc):
        return any(max(a[i::nc]) - min(a[i::nc]) > 1e-3 for i in range(nc)) if len(a) else False

    pv, vals, nc = None, None, 0
    for c in sorted(cands, key=lambda x: x.GetPrimvarName()):
        v = c.ComputeFlattened()
        if not v:
            continue
        a, n_ = flat(v)
        if a is None:
            return False
        if pv is None:
            pv, vals, nc = c, a, n_
        if varies(a, n_):
            pv, vals, nc = c, a, n_
            break
    if vals is None or not len(vals):
        return None
    nv = len(vals) // nc
    k4 = min(4, nc)
    interp = pv.GetInterpolation()
    out = _array.array("f", [1.0]) * (npts * 4)

    def copy_row(dst, src):
        for j in range(k4):
            out[dst * 4 + j] = vals[src * nc + j]
    if interp in ("vertex", "varying") and nv >= npts:
        for j in range(k4):
            out[j::4] = vals[j:npts * nc:nc]
    elif interp == "constant":
        for j in range(k4):
            out[j::4] = _array.array("f", [vals[j]]) * npts
    else:
        counts = mesh.GetFaceVertexCountsAttr().Get() or []
        fvi = list(mesh.GetFaceVertexIndicesAttr().Get() or [])
        if interp == "faceVarying":
            src = range(len(fvi))
        else:
            src = [f for f, c in enumerate(counts) for _ in range(c)]
        first = {}
        for k, pi in enumerate(fvi):
            if pi < npts and pi not in first and src[k] < nv:
                first[pi] = src[k]
        for pi, s in first.items():
            copy_row(pi, s)
    if max(out) - 1.0 < 1e-4 and 1.0 - min(out) < 1e-4:
        return None
    return [round(float(x), 4) for x in out]


def write_mesh_extras(usd_path, out_path):
    """USD の読み込みが弱いツール（Unity 2022 以前）向けに、ブレンドシェイプと頂点カラーを書き出す。
    out_path（.json）は目次、同じ名前の .bin に数値（float32 / int32、リトルエンディアン）をまとめて入れる。
    メッシュ名ごとに 元の頂点位置・各シェイプの差分・点ごとの頂点カラー。読み込み側は頂点位置で対応付けるので、
    三角形分割や頂点の分割があっても使える。どちらも無ければ何も書かない"""
    import array as _array
    import sys as _sys
    from pxr import Usd, UsdGeom, UsdSkel

    np = _np()
    stage = Usd.Stage.Open(usd_path)
    buf = bytearray()

    def put(values, kind="f"):
        off = len(buf)
        if np is None and _sys.byteorder == "little":
            # numpy の無い環境（Unreal の Python）: USD の配列（Vt）はバイト列をそのまま取り出せる（1 要素ずつ変換すると
            # 実リグ（32 メッシュ・ブレンドシェイプ）で 1.4 秒かかった。2026-12-19 実測）
            try:
                m = memoryview(values)
                if m.format == ("f" if kind == "f" else "i") and m.itemsize == 4:
                    buf.extend(m.tobytes())
                    return [off, m.nbytes // 4]
            except TypeError:
                pass
        if np is not None:
            a = np.asarray(values, dtype=np.float32 if kind == "f" else np.int32).ravel()
            data = a.astype("<f4" if kind == "f" else "<i4").tobytes()
            n = int(a.size)
        else:
            flat = [float(c) for v in values for c in (v if hasattr(v, "__len__") else (v,))] if kind == "f" \
                else [int(v) for v in values]
            arr = _array.array("f" if kind == "f" else "i", flat)
            if _sys.byteorder != "little":
                arr.byteswap()
            data, n = arr.tobytes(), len(flat)
        buf.extend(data)
        return [off, n]

    out = {}
    for prim in stage.TraverseAll():
        if not prim.IsA(UsdGeom.Mesh):
            continue
        mesh = UsdGeom.Mesh(prim)
        b = UsdSkel.BindingAPI(prim)
        names_attr, rel = b.GetBlendShapesAttr(), b.GetBlendShapeTargetsRel()
        names = list(names_attr.Get() or []) if names_attr else []
        targets = rel.GetTargets() if rel else []
        pts = mesh.GetPointsAttr().Get() or []
        try:
            colors = _point_colors(mesh, len(pts))
        except Exception:
            colors = None
        if not (names and targets) and not colors:
            continue
        d = {"points": put(pts)}
        shapes = []
        for nm, tp in zip(names, targets):
            bs = UsdSkel.BlendShape(stage.GetPrimAtPath(tp))
            if not bs:
                continue
            offs = bs.GetOffsetsAttr().Get() or []
            idx = bs.GetPointIndicesAttr().Get() if bs.GetPointIndicesAttr().HasAuthoredValue() else None
            idx = idx if idx else range(len(offs))
            # 名前はシェイプのプリム名（他のツールのシェイプキー / モーフと同じ名前）。
            # skel:blendShapes の名前は「_face_Deformer_mouth_a」のように変形ノード名が付くことがある
            shapes.append({"name": bs.GetPrim().GetName(), "token": str(nm), "indices": put(idx, "i"), "offsets": put(offs)})
        if shapes:
            d["shapes"] = shapes
        if colors:
            d["colors"] = put(colors)
        out[prim.GetName()] = d
    if out:
        bin_path = os.path.splitext(out_path)[0] + ".bin"
        with open(bin_path, "wb") as f:
            f.write(bytes(buf))
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump({"version": 2, "bin": os.path.basename(bin_path), "meshes": out}, f, ensure_ascii=False, separators=(",", ":"))
    return len(out)


def _merge_single_subsets(stage):
    """マテリアルの GeomSubset が 1 つだけで全部の面を覆っているメッシュは、メッシュ自体に割り当て直す。
    （Unity の USD パッケージなど、この形だとマテリアルも UV も読まない読み込み側があるため）"""
    from pxr import UsdGeom, UsdShade

    meshes = [p for p in stage.TraverseAll() if p.IsA(UsdGeom.Mesh)]
    for prim in meshes:
        subs = UsdGeom.Subset.GetGeomSubsets(UsdGeom.Imageable(prim), "", "materialBind")
        if len(subs) != 1:
            continue
        counts = UsdGeom.Mesh(prim).GetFaceVertexCountsAttr().Get()
        idx = subs[0].GetIndicesAttr().Get()
        nf = len(counts) if counts is not None else 0
        if not nf or idx is None or len(idx) < nf:
            continue
        np = _np()
        if np is not None:
            if len(np.unique(np.asarray(idx))) != nf:
                continue
        elif len(set(idx)) != nf:
            continue
        mat = UsdShade.MaterialBindingAPI(subs[0].GetPrim()).GetDirectBinding().GetMaterial()
        if not mat:
            continue
        UsdShade.MaterialBindingAPI.Apply(prim).Bind(mat)
        path = subs[0].GetPrim().GetPath()
        stage.RemovePrim(path)
        left = stage.GetPrimAtPath(path)
        if left:          # 別のレイヤーで定義されている場合は消せないので無効にする
            left.SetActive(False)


def _finish_layer(layer, usd_path, out_path=None):
    """書き換えた内容を保存する。out_path があれば新しいファイルとして書き出す
    （usdc は上書き保存だと古いデータを残したまま追記するので、まとめて小さくなった分が反映されない）"""
    if out_path and os.path.normcase(os.path.abspath(out_path)) != os.path.normcase(os.path.abspath(usd_path)):
        layer.Export(out_path)
    elif layer.dirty:
        layer.Save()


def _expand_native_instances(layer):
    """書き出し側が USD のネイティブインスタンス（instanceable + クラスの継承 / 参照）で書いたものを、普通のプリムに戻す。
    3ds Max はインスタンスのオブジェクトを「Xform（インスタンス）> クラスのメッシュ」の 2 段で書くので、
    インスタンスでないときと同じ 1 つのメッシュプリムにまとめ直す（同じ形はあとで _instance_duplicates がまとめ直す）。
    ネイティブインスタンスのままだと、マテリアルの割り当てが失われたり、位置がずれる読み込み側がある。戻り値: 戻した数"""
    from pxr import Sdf, Usd, UsdGeom, Gf

    stage = Usd.Stage.Open(layer, Usd.Stage.LoadAll)
    insts = [p for p in stage.Traverse() if p.IsInstance()]
    # インスタンスでなくても、ルートのクラス（_class_ など）を継承して形を受け取っているもの（Max が書く）
    classes = set(c.path for c in layer.pseudoRoot.nameChildren if c.specifier == Sdf.SpecifierClass
                  and c.name != PROTO_ROOT)
    if classes:
        seen = set(p.GetPath() for p in insts)
        for p in stage.Traverse():
            if p.GetPath() in seen:
                continue
            spec = layer.GetPrimAtPath(p.GetPath())
            if spec is not None and any(Sdf.Path(str(getattr(it, "primPath", it))) in classes
                                        for lst in (spec.inheritPathList, spec.referenceList, spec.specializesList)
                                        for it in lst.GetAddedOrExplicitItems() if not getattr(it, "assetPath", "")):
                insts.append(p)
    if not insts:
        return 0
    arcs = set()
    for p in insts:
        spec = layer.GetPrimAtPath(p.GetPath())
        if spec is not None:
            for lst in (spec.inheritPathList, spec.referenceList, spec.specializesList):
                for it in lst.GetAddedOrExplicitItems():
                    t = getattr(it, "primPath", it)
                    if t and not getattr(it, "assetPath", ""):
                        arcs.add(Sdf.Path(str(t)).GetPrimPath())
        if p.IsInstanceable():
            p.SetInstanceable(False)
    paths = [p.GetPath() for p in insts]
    flat = stage.Flatten(addSourceFileComment=False)
    del stage
    # 継承・参照の元（クラス）は、ほかから使われていなければ消す
    ed = Sdf.BatchNamespaceEdit()
    for a in arcs:
        sp = flat.GetPrimAtPath(a)
        if sp is not None and (sp.specifier == Sdf.SpecifierClass or a.GetParentPath() == Sdf.Path.absoluteRootPath
                               and a.name.startswith("_class_")):
            ed.Add(a, Sdf.Path.emptyPath)
    flat.Apply(ed)
    # 「Xform > メッシュ 1 つ」を 1 つのメッシュプリムに
    st2 = Usd.Stage.Open(flat)
    merged = 0
    for path in paths:
        P = flat.GetPrimAtPath(path)
        if P is None or P.typeName not in ("Xform", ""):
            continue
        meshes = [c for c in P.nameChildren if c.typeName == "Mesh"]
        if len(meshes) != 1:
            continue
        C = meshes[0]
        if any(c.name in [x.name for x in P.nameChildren if x is not C] for c in C.nameChildren):
            continue
        xa, xc = UsdGeom.Xformable(st2.GetPrimAtPath(path)), UsdGeom.Xformable(st2.GetPrimAtPath(C.path))
        if xa.TransformMightBeTimeVarying() or xc.TransformMightBeTimeVarying():
            continue
        m = xc.GetLocalTransformation(Usd.TimeCode.Default()) * xa.GetLocalTransformation(Usd.TimeCode.Default())
        vis_p = P.attributes.get("visibility")
        hidden = (vis_p is not None and vis_p.default == "invisible")
        for a in list(P.attributes):
            if a.name.startswith("xformOp"):
                P.RemoveProperty(a)
        for a in C.attributes:
            if a.name.startswith("xformOp"):
                continue
            if a.name == "visibility":
                hidden = hidden or a.default == "invisible"
                continue
            if a.name not in P.attributes:
                Sdf.CopySpec(flat, a.path, flat, path.AppendProperty(a.name))
        for r in C.relationships:
            if r.name not in P.relationships:
                Sdf.CopySpec(flat, r.path, flat, path.AppendProperty(r.name))
        for k in ("apiSchemas", "kind"):
            if C.HasInfo(k) and not P.HasInfo(k):
                P.SetInfo(k, C.GetInfo(k))
        P.typeName = "Mesh"
        kids = [c.path for c in C.nameChildren]
        e2 = Sdf.BatchNamespaceEdit()
        for k in kids:
            e2.Add(k, path.AppendChild(k.name))
        e2.Add(C.path, Sdf.Path.emptyPath)
        if not flat.Apply(e2):
            continue
        if hidden:
            a = P.attributes.get("visibility") or Sdf.AttributeSpec(P, "visibility", Sdf.ValueTypeNames.Token, Sdf.VariabilityUniform)
            a.default = "invisible"
        op = Sdf.AttributeSpec(P, "xformOp:transform", Sdf.ValueTypeNames.Matrix4d)
        op.default = Gf.Matrix4d(m)
        order = Sdf.AttributeSpec(P, "xformOpOrder", Sdf.ValueTypeNames.TokenArray, Sdf.VariabilityUniform)
        order.default = ["xformOp:transform"]
        merged += 1
    del st2
    layer.TransferContent(flat)
    return len(paths)


PROTO_ROOT = "__StockPastePrototypes"
_KEEP_ON_INSTANCE = ("xformOpOrder", "visibility", "purpose")


def _instance_duplicates(layer, min_points=500):
    """同じ形のメッシュ（頂点・面・UV・法線・マテリアル割り当てがすべて同じ）を 1 つの原型にまとめ、
    ほかは原型を参照する（内部参照）。ストックの容量と、軸・単位の変換の手間が減る。
    階層・名前・トランスフォームはそのまま（各メッシュは原型から形だけを受け取る）。
    スキン・ブレンドシェイプ・アニメーションのある形は対象外"""
    import array as _array
    from pxr import Sdf

    np = _np()
    root = layer.GetPrimAtPath("/")
    cands = {}

    def walk(spec):
        for c in spec.nameChildren:
            if c.typeName == "Mesh" and c.specifier == Sdf.SpecifierDef:
                pts = c.attributes.get("points")
                if (pts is not None and pts.default is not None and not layer.ListTimeSamplesForPath(pts.path)
                        and not any(r.name.startswith("skel:") for r in c.relationships)
                        and not any(a.name.startswith(("skel:", "primvars:skel:")) for a in c.attributes)
                        and all(ch.typeName == "GeomSubset" for ch in c.nameChildren)
                        and not c.referenceList.prependedItems and not c.payloadList.prependedItems):
                    cands.setdefault((len(pts.default), tuple(sorted(a.name for a in c.attributes
                                                                       if not a.name.startswith("xformOp")))), []).append(c)
            if c.name != PROTO_ROOT:
                walk(c)
    walk(root)

    def val_bytes(v, name=""):
        if v is None:
            return b"-"
        # USD の数値配列はバッファとして直接読める（numpy が無いツール（3ds Max）でも速い。repr だと非常に遅い）
        try:
            mv = memoryview(v)
            if mv.nbytes > 16:
                if mv.format in ("f", "d", "e") and "normals" in name:
                    return b"N%d" % mv.nbytes     # 法線は計算誤差（1e-7 程度）があるので、あとで許容差つきで比べる
                return mv.tobytes()
        except TypeError:
            pass
        if np is not None:
            try:
                a = np.asarray(v)
                if a.dtype != object and a.size > 1:
                    if a.dtype.kind == "f" and "normals" in name:
                        return b"N%d" % a.nbytes
                    return a.tobytes()
            except Exception:
                pass
        return repr(v).encode("utf-8")

    def sig(spec, top=True):
        h = hashlib.sha1()
        for a in sorted(spec.attributes, key=lambda a: a.name):
            if top and (a.name.startswith("xformOp") or a.name in _KEEP_ON_INSTANCE):
                continue
            if layer.ListTimeSamplesForPath(a.path):
                return None
            h.update(a.name.encode() + str(a.typeName).encode() + val_bytes(a.default, a.name))
            for k in ("interpolation", "elementSize"):
                if a.HasInfo(k):
                    h.update(repr(a.GetInfo(k)).encode())
        for r in sorted(spec.relationships, key=lambda r: r.name):
            h.update(r.name.encode() + repr(list(r.targetPathList.GetAddedOrExplicitItems())).encode())
        for ch in sorted(spec.nameChildren, key=lambda c: c.name):
            cs = sig(ch, False)
            if cs is None:
                return None
            h.update(ch.name.encode() + cs.encode())
        return h.hexdigest()

    def normals_of(spec):
        out = []
        for a in sorted(spec.attributes, key=lambda a: a.name):
            if "normals" in a.name and a.default is not None:
                if np is not None:
                    out.append(np.asarray(a.default, dtype=np.float32))
                else:
                    arr = _array.array("f")
                    arr.frombytes(memoryview(a.default).cast("B").tobytes())
                    out.append(arr)
        for ch in sorted(spec.nameChildren, key=lambda c: c.name):
            out.extend(normals_of(ch))
        return out

    def close(x, y):
        if np is not None:
            return x.shape == y.shape and np.allclose(x, y, atol=1e-4)
        if len(x) != len(y):
            return False
        if x == y:
            return True
        return all(abs(p - q) <= 1e-4 for p, q in zip(x, y))

    groups = {}
    for key, specs in cands.items():
        if len(specs) < 2 or key[0] < 3:
            continue
        for sp in specs:
            g = sig(sp)
            if g:
                groups.setdefault(g, []).append(sp)
    # 法線は許容差（1e-4）以内なら同じとみなす。違うものは別の組に分ける
    split = {}
    for g, specs in groups.items():
        buckets = []
        for sp in specs:
            n = normals_of(sp)
            for b in buckets:
                if len(b[0]) == len(n) and all(close(x, y) for x, y in zip(b[0], n)):
                    b[1].append(sp)
                    break
            else:
                buckets.append((n, [sp]))
        for i, b in enumerate(buckets):
            split["%s_%d" % (g, i)] = b[1]
    groups = split
    made = n_inst = 0
    for g, specs in groups.items():
        npts = len(specs[0].attributes["points"].default)
        if len(specs) < 2 or npts * (len(specs) - 1) < min_points:
            continue
        if made == 0:
            pr = Sdf.CreatePrimInLayer(layer, "/" + PROTO_ROOT)
            pr.specifier = Sdf.SpecifierClass
        proto = Sdf.Path("/%s/P%d" % (PROTO_ROOT, made))
        made += 1
        Sdf.CreatePrimInLayer(layer, proto.GetParentPath())
        if not Sdf.CopySpec(layer, specs[0].path, layer, proto):
            continue
        ps = layer.GetPrimAtPath(proto)
        for a in list(ps.attributes):
            if a.name.startswith("xformOp") or a.name in _KEEP_ON_INSTANCE:
                ps.RemoveProperty(a)
        # マテリアルの割り当て（material:binding と GeomSubset）は原型に置かず、各メッシュに残す。
        # 参照先の外（マテリアル）を指す関係は、参照を通すと無視される USD があるため
        for r in list(ps.relationships):
            ps.RemoveProperty(r)
        kids = [ch.path for ch in ps.nameChildren]
        if kids:
            ed = Sdf.BatchNamespaceEdit()
            for k in kids:
                ed.Add(k, Sdf.Path.emptyPath)
            layer.Apply(ed)
        for sp in specs:
            # 先に参照を付ける（途中で失敗しても、ローカルの値が残っていれば形は壊れない）
            sp.referenceList.Prepend(Sdf.Reference(primPath=proto))
            for a in list(sp.attributes):
                if not (a.name.startswith("xformOp") or a.name in _KEEP_ON_INSTANCE):
                    sp.RemoveProperty(a)
            n_inst += 1
    return made, n_inst


def instance_groups(usd_path):
    """ストック時にまとめた「同じ形のメッシュ」の組: [[プリムのパス, ...], ...]（各組の先頭を原型として使う）。
    ペースト側で、ツールのインスタンス（形の共有）に戻すために使う"""
    from pxr import Sdf

    layer = Sdf.Layer.FindOrOpen(usd_path)
    if layer is None or not layer.GetPrimAtPath("/" + PROTO_ROOT):
        return []
    groups = {}

    def walk(spec):
        for c in spec.nameChildren:
            if c.name == PROTO_ROOT:
                continue
            for r in c.referenceList.prependedItems:
                if not r.assetPath and str(r.primPath).startswith("/" + PROTO_ROOT + "/"):
                    groups.setdefault(str(r.primPath), []).append(str(c.path))
                    break
            walk(c)
    walk(layer.GetPrimAtPath("/"))
    return [sorted(g) for _k, g in sorted(groups.items()) if len(g) > 1]


def collect_bindings(stage):
    """メッシュ名 → サブメッシュ順のマテリアル名。USD のマテリアル割り当てを読めない読み込み側（Unity の旧パッケージなど）用"""
    from pxr import UsdGeom, UsdShade

    def bound(p):
        # USD の規則どおり: 自分の割り当てが無ければメッシュ・親の割り当てを継ぐ（GeomSubset も同じ）
        try:
            mat = UsdShade.MaterialBindingAPI(p).ComputeBoundMaterial()[0]
            return u_decode(mat.GetPrim().GetName()) if mat else ""
        except Exception:
            m = UsdShade.MaterialBindingAPI(p).GetDirectBinding().GetMaterialPath()
            return u_decode(m.name) if m and not m.isEmpty else ""

    out = {}
    for prim in stage.TraverseAll():
        if not prim.IsA(UsdGeom.Mesh):
            continue
        names = []
        try:
            subsets = UsdGeom.Subset.GetGeomSubsets(UsdGeom.Imageable(prim), "", "materialBind")
        except Exception:
            subsets = []
        for sub in subsets:
            names.append(bound(sub.GetPrim()))
        if not names:
            m = bound(prim)
            if m:
                names = [m]
        if names:
            out[u_decode(prim.GetName())] = names
    return out


# --------------------------------------------------------------------------------------
# マテリアル: USD からの読み出し
# --------------------------------------------------------------------------------------
def _from_preview(prim):
    """他ツール製の USD 用: UsdPreviewSurface ネットワークを共通マテリアルに読み替える"""
    from pxr import UsdShade

    try:
        src = UsdShade.Material(prim).ComputeSurfaceSource()
        shader = src[0] if isinstance(src, tuple) else src
    except Exception:
        shader = None
    if not shader or shader.GetIdAttr().Get() != "UsdPreviewSurface":
        return None
    cm = {"name": prim.GetName(), "model": "preview"}

    def read(iname, is_color):
        inp = shader.GetInput(iname)
        if not inp:
            return None
        P = {}
        if inp.HasConnectedSource():
            try:
                s = inp.GetConnectedSources()[0][0]
                sp, sname = UsdShade.Shader(s.source.GetPrim()), s.sourceName
            except Exception:
                sp = None
            if sp and sp.GetIdAttr().Get() == "UsdUVTexture":
                f = sp.GetInput("file")
                ap = f.Get() if f else None
                if ap and ap.path:
                    T = {"file": ap.path, "ch": sname if sname in ("r", "g", "b", "a") else "rgb"}
                    scs = sp.GetInput("sourceColorSpace")
                    tok = scs.Get() if scs else None
                    meta = norm_cs(f.GetAttr().GetColorSpace()) if f.GetAttr().HasColorSpace() else None
                    T["cs"] = meta or ("srgb_texture" if tok == "sRGB" else "raw" if tok == "raw" else None)
                    sc = sp.GetInput("scale")
                    scv = sc.Get() if sc else None
                    if scv is not None and len(scv) > 1 and scv[1] < 0:
                        T["_flip_y"] = True
                    P["tex"] = T
        else:
            v = inp.Get()
            if v is not None:
                P["value"] = [float(x) for x in v] if is_color else float(v)
        return P or None

    for key, iname in PREVIEW_MAP.items():
        P = read(iname, KIND[key] == "c")
        if P:
            cm[key] = P
    e = read("emissiveColor", True)
    if e:
        cm["emission_color"] = e
        cm["emission_weight"] = {"value": 1.0}
    n = read("normal", True)
    if n and n.get("tex"):
        flip = bool(n["tex"].pop("_flip_y", False))
        n["tex"]["cs"] = "raw"
        cm["normal"] = {"tex": n["tex"], "strength": 1.0, "flip_y": flip}
    return cm


_MTLX_STD = {"base": "base_weight", "base_color": "base_color", "metalness": "metalness",
             "diffuse_roughness": "diffuse_roughness", "specular": "specular_weight", "specular_color": "specular_color",
             "specular_roughness": "specular_roughness", "specular_IOR": "specular_ior", "transmission": "transmission_weight",
             "transmission_color": "transmission_color", "coat": "coat_weight", "coat_color": "coat_color",
             "coat_roughness": "coat_roughness", "sheen": "sheen_weight", "sheen_color": "sheen_color",
             "sheen_roughness": "sheen_roughness", "emission": "emission_weight", "emission_color": "emission_color"}


def _from_mtlx(prim):
    """他ツール製の USD 用: MaterialX の OpenPBR / Standard Surface を共通マテリアルに読み替える
    （値と、画像ノードへのつながり。途中の計算ノードは、チャンネルの取り出し・反転・UV のみ追う）"""
    from pxr import UsdShade

    shader = None
    for arg in (["mtlx"], "mtlx"):          # USD 24.11 以前は render context を 1 つだけ受け取る
        try:
            src = UsdShade.Material(prim).ComputeSurfaceSource(arg)
            shader = src[0] if isinstance(src, tuple) else src
            break
        except Exception:
            continue
    if not shader:
        return None
    sid = shader.GetIdAttr().Get() or ""
    if "open_pbr_surface" in sid:
        # v2 の名前そのまま（emission_luminance は単位なしの倍率として書かれている → 最後に nits にする。_author_mtlx と対）
        names = {n: n for n in matlang.NAMES}
    elif "standard_surface" in sid:
        names = dict(_MTLX_STD)
    else:
        return None
    cm = {"name": prim.GetName(), "model": "mtlx"}

    def trace(inp):
        T, sh = {}, None
        try:
            s_ = inp.GetConnectedSources()[0][0]
            sh = UsdShade.Shader(s_.source.GetPrim())
        except Exception:
            return None
        for _ in range(8):
            nid = sh.GetIdAttr().Get() or ""
            if nid.startswith("ND_image_") or nid.startswith("ND_tiledimage_"):
                f = sh.GetInput("file")
                ap = f.Get() if f else None
                if not ap or not ap.path:
                    return None
                T["file"] = ap.path
                if f.GetAttr().HasColorSpace():
                    T["cs"] = norm_cs(f.GetAttr().GetColorSpace())
                T.setdefault("ch", "rgb" if nid.endswith(("color3", "vector3")) else "r")
                return T
            nxt = None
            if nid.startswith("ND_extract_"):
                ix = sh.GetInput("index")
                T["ch"] = "rgba"[int(ix.Get() or 0)] if ix else "r"
                nxt = sh.GetInput("in")
            elif nid == "ND_subtract_float":
                T["invert"] = True
                nxt = sh.GetInput("in2")
            elif nid.startswith("ND_normalmap"):
                T["_normal"] = True
                nxt = sh.GetInput("in")
            elif nid.startswith(("ND_multiply_", "ND_add_", "ND_convert_")):
                nxt = sh.GetInput("in1") or sh.GetInput("in")
            if nxt is None or not nxt.HasConnectedSource():
                return None
            try:
                s_ = nxt.GetConnectedSources()[0][0]
                sh = UsdShade.Shader(s_.source.GetPrim())
            except Exception:
                return None
        return None

    for inp in shader.GetInputs():
        nm = inp.GetBaseName()
        if nm in ("normal", "geometry_normal") and inp.HasConnectedSource():
            T = trace(inp)
            if T:
                T.pop("_normal", None)
                T["cs"], T["ch"] = "raw", "rgb"
                cm["normal"] = {"tex": T, "strength": 1.0, "flip_y": False}
            continue
        key = names.get(nm)
        if not key:
            continue
        P = {}
        if inp.HasConnectedSource():
            T = trace(inp)
            if T:
                P["tex"] = T
        else:
            v = inp.Get()
            if v is not None:
                k_ = KIND.get(key)
                P["value"] = [float(x) for x in v] if k_ == "c" else bool(v) if k_ == "b" else float(v)
        if P:
            cm[key] = P
    if "open_pbr_surface" in sid:
        # すでに v2 の名前。発光だけ「単位なし → nits」にして v2 として返す（v1 の暗黙の既定値を足さないように）
        el = cm.get("emission_luminance")
        if el and el.get("value") is not None:
            el["value"] = matlang.units.weight_to_luminance(el["value"])
        elif el and el.get("tex"):
            el["value"] = matlang.units.weight_to_luminance(1.0)
        if "normal" in cm:
            cm["geometry_normal"] = cm.pop("normal")
        cm["schema"] = matlang.SCHEMA_VERSION
    return matlang.upgrade(cm)


def read_materials(usd_path, dst_space):
    """
    ストックの USD から {照合キー: 共通マテリアル} を返す。
    テクスチャは絶対パスに解決し、色は貼り付け先の作業色空間へ変換済み。
    """
    from pxr import Usd, UsdShade

    out = {}
    stage = Usd.Stage.Open(usd_path)
    base = os.path.dirname(os.path.abspath(usd_path))
    seen = {}

    def udim_files(p):          # 同じ画像を何度も調べない（UDIM はフォルダを探すので、マテリアルが多いと遅い）
        if p not in seen:
            seen[p] = _udim_files(p)
        return seen[p]
    for prim in stage.TraverseAll():
        if not prim.IsA(UsdShade.Material):
            continue
        cm = None
        a = prim.GetAttribute(MAT_ATTR)
        if a and a.Get():
            try:
                cm = json.loads(a.Get())
            except Exception:
                cm = None
        if cm is None:
            cm = _from_mtlx(prim)            # MaterialX があれば、そちらの方が情報が多い
        if cm is None:
            cm = _from_preview(prim)
        if not cm:
            continue
        cm = matlang.upgrade(cm)             # v3.x のストック（v1）もここで v2 にそろえる
        for T, is_color in iter_textures(cm):
            f = T.get("file") or ""
            if f and not os.path.isabs(f) and "://" not in f:
                f = os.path.normpath(os.path.join(base, f))
            if f and not udim_files(f) and T.get("src") and udim_files(T["src"]):
                f = T["src"]            # キャッシュが無ければ元の場所を使う
            T["file"] = f.replace("\\", "/")
            if not T.get("cs"):
                T["cs"] = default_cs(is_color, f)
        nat = cm.get("native")
        if isinstance(nat, dict) and nat.get("lib") and not os.path.isabs(nat["lib"]):
            nat["lib_abs"] = os.path.normpath(os.path.join(base, nat["lib"]))     # ストックに添えたライブラリ（Max の .mat など）
        for F in iter_native_files(cm):
            # 元の場所に画像があればそれを（同じ PC）、無ければストックに入れたものを使う
            orig = F.get("path") or ""
            if orig and udim_files(orig):
                F["resolved"] = orig
            elif F.get("bundled"):
                b = F["bundled"]
                F["resolved"] = os.path.normpath(os.path.join(base, b)).replace("\\", "/") if not os.path.isabs(b) else b
            else:
                F["resolved"] = orig
        _convert_material_colors(cm, "lin_rec709", dst_space)
        cm.setdefault("name", prim.GetName())
        out[nkey(prim.GetName())] = cm
    return out


# --------------------------------------------------------------------------------------
# 軸・単位の変換（オーバーライドレイヤー）
# --------------------------------------------------------------------------------------
def _axis_mapping(src_up, dst_up):
    """(perm, signs):  new[i] = signs[i] * old[perm[i]]"""
    if src_up == dst_up:
        return (0, 1, 2), (1, 1, 1)
    if src_up == "Z" and dst_up == "Y":
        return (0, 2, 1), (1, 1, -1)
    if src_up == "Y" and dst_up == "Z":
        return (0, 2, 1), (1, -1, 1)
    raise ValueError("unsupported up axis %s -> %s" % (src_up, dst_up))


def _conv_matrix(perm, signs, scale):
    from pxr import Gf
    v = [0.0] * 16
    for j in range(3):
        v[perm[j] * 4 + j] = float(signs[j] * scale)
    v[15] = 1.0
    return Gf.Matrix4d(*v)


def _conv_vec3(values, perm, signs, scale):
    """Vt.Vec3*Array の軸入れ替え＋スケール。掛け算は USD(C++)、並べ替えは memoryview で行う"""
    if values is None or len(values) == 0:
        return values
    cls = type(values)
    try:
        code = memoryview(values).format.lstrip("<=@")
        pos = values * float(scale) if scale != 1 else values
        fpos = memoryview(pos).cast("B").cast(code)
        fneg = None
        if any(s < 0 for s in signs):
            neg = values * float(-scale)
            fneg = memoryview(neg).cast("B").cast(code)
        out = memoryview(bytearray(fpos.nbytes)).cast(code)
        for i in range(3):
            out[i::3] = (fneg if signs[i] < 0 else fpos)[perm[i]::3]
        return cls.FromBuffer(out)
    except Exception:
        vec = type(values[0])
        return cls([vec(*[signs[i] * scale * v[perm[i]] for i in range(3)]) for v in values])


def _samples(attr, default):
    """属性の全サンプル [(時刻, 値)] を先に読む。
    書き換えながら読むと、強いレイヤー（貼り付け用の一時レイヤー）に書いた最初の値が残りの時刻にも見えてしまい、
    アニメーションの 2 フレーム目以降が何重にも変換されて壊れるため（ジョイントの移動が 0 になる等）"""
    from pxr import Usd
    ts = attr.GetTimeSamples()
    if not ts:
        return [(default, attr.Get(default))]
    out = [(t, attr.Get(t)) for t in ts]
    try:   # 時刻付きの値と別に既定値もあれば、それも変換する
        if attr.GetResolveInfo(Usd.TimeCode.Default()).GetSource() == Usd.ResolveInfoSourceDefault:
            out.append((default, attr.Get(default)))
    except Exception:
        pass
    return out


def _convert_skel(prim, perm, signs, scale, C, Ci, default):
    """
    UsdSkel（リグ・ウェイト・ブレンドシェイプ）の軸・単位変換。
    行列（バインド / レスト / メッシュのバインド）は C^-1 M C、移動は軸入れ替え＋スケール、回転はクォータニオンを同じ変換で置き換える。
    """
    from pxr import Gf
    tn = prim.GetTypeName()
    if tn not in ("Skeleton", "SkelAnimation", "BlendShape") and not prim.HasAttribute("primvars:skel:geomBindTransform"):
        return

    def conv_mats(attr):
        if not attr or not attr.HasAuthoredValue():
            return
        for t, v in _samples(attr, default):
            if v is None:
                continue
            if isinstance(v, Gf.Matrix4d):
                attr.Set(Ci * v * C, t)
            else:
                attr.Set(type(v)([Ci * m * C for m in v]), t)

    if tn == "Skeleton":
        conv_mats(prim.GetAttribute("bindTransforms"))
        conv_mats(prim.GetAttribute("restTransforms"))
    if prim.HasAttribute("primvars:skel:geomBindTransform"):
        conv_mats(prim.GetAttribute("primvars:skel:geomBindTransform"))
    if tn == "SkelAnimation":
        a = prim.GetAttribute("translations")
        if a and a.HasAuthoredValue():
            for t, v in _samples(a, default):
                if v is not None and len(v):
                    a.Set(_conv_vec3(v, perm, signs, scale), t)
        a = prim.GetAttribute("scales")
        if a and a.HasAuthoredValue():
            for t, v in _samples(a, default):
                if v is not None and len(v):
                    a.Set(_conv_vec3(v, perm, (1, 1, 1), 1.0), t)      # 並べ替えだけ（向きは変えない）
        a = prim.GetAttribute("rotations")
        if a and a.HasAuthoredValue():
            R3 = Gf.Matrix3d(*[float(signs[j]) if perm[j] == i else 0.0 for i in range(3) for j in range(3)])
            R3i = R3.GetInverse()
            for t, v in _samples(a, default):
                if v is None or not len(v):
                    continue
                fast = _conv_quats(v, perm, signs)
                if fast is not None:
                    a.Set(fast, t)
                    continue
                out = []
                for q in v:
                    m = Gf.Matrix3d(Gf.Rotation(Gf.Quatd(q.GetReal(), Gf.Vec3d(q.GetImaginary()))))
                    r = (R3i * m * R3).ExtractRotation().GetQuat()
                    out.append(type(q)(float(r.GetReal()), *[float(x) for x in r.GetImaginary()]))
                a.Set(type(v)(out), t)
    if tn == "BlendShape":
        for an, sc in (("offsets", scale), ("normalOffsets", 1.0)):
            a = prim.GetAttribute(an)
            if a and a.HasAuthoredValue():
                v = a.Get()
                if v is not None and len(v):
                    a.Set(_conv_vec3(v, perm, signs, sc))


def _conv_quats(v, perm, signs):
    """クォータニオンの配列（ジョイントの回転）の軸変換を numpy でまとめて行う。
    軸の入れ替えが回転（鏡映でない）なら、回転軸（虚部）は頂点と同じ入れ替えで変わり、角度（実部）は変わらない。
    従来の計算（行列を経由した 1 個ずつの変換）と同じく、正規化して実部を 0 以上にそろえる。
    numpy が無い・鏡映になる変換のときは None（従来の計算を使う）"""
    np = _np()
    cls = type(v)
    parity = 1 if tuple(perm) in ((0, 1, 2), (1, 2, 0), (2, 0, 1)) else -1
    if parity * signs[0] * signs[1] * signs[2] != 1:
        return None
    if np is None:
        return _conv_quats_flat(v, perm, signs)
    if not hasattr(cls, "FromNumpy"):
        return None
    try:
        src = np.asarray(v)
        a = src.astype(np.float64).reshape(-1, 4)          # (x, y, z, w)
    except Exception:
        return None
    n = np.linalg.norm(a, axis=1, keepdims=True)
    n[n == 0] = 1.0
    a = a / n
    out = np.empty_like(a)
    for i in range(3):
        out[:, i] = signs[i] * a[:, perm[i]]
    out[:, 3] = a[:, 3]
    out[out[:, 3] < 0] *= -1.0
    return cls.FromNumpy(out.astype(src.dtype))


def _conv_quats_flat(v, perm, signs):
    """_conv_quats の numpy の無い環境（Unreal の Python）用。バイト列を array で扱い、計算は numpy の道と同じ（float64 で正規化 →
    軸の入れ替え → 実部を 0 以上に）。1 個ずつ行列を経由すると、実リグ（280 本 × 120 フレーム）で 0.4 秒以上かかった。使えなければ None"""
    import array as _array
    import math
    try:
        m = memoryview(v)
    except TypeError:
        return None
    code = m.format.lstrip("<=@")
    if code not in ("f", "d") or m.ndim != 2 or m.shape[1] != 4 or not hasattr(type(v), "FromBuffer"):
        return None
    a = _array.array(code)
    a.frombytes(m.tobytes())
    out = _array.array(code, bytes(len(a) * a.itemsize))
    sqrt = math.sqrt
    p0, p1, p2 = perm
    s0, s1, s2 = (float(s) for s in signs)
    for k in range(0, len(a), 4):
        x, y, z, w = a[k], a[k + 1], a[k + 2], a[k + 3]
        n = sqrt(x * x + y * y + z * z + w * w) or 1.0
        q = (x / n, y / n, z / n)
        w = w / n
        r0, r1, r2 = s0 * q[p0], s1 * q[p1], s2 * q[p2]
        if w < 0:
            r0, r1, r2, w = -r0, -r1, -r2, -w
        out[k], out[k + 1], out[k + 2], out[k + 3] = r0, r1, r2, w
    try:
        return type(v).FromBuffer(memoryview(out))
    except Exception:
        return None


def _swap_side(name, path_parts):
    """左右を取り違えた名前（右腕の下の leftarm_... など）を、親の側に合わせて直した名前。直せなければ None"""
    anc = " ".join(path_parts).lower()
    low = name.lower()
    for a, b in (("left", "right"), ("right", "left")):
        if a in low and b in anc and a not in anc.replace(low, ""):
            out, i = "", 0
            while i < len(name):
                seg = name[i:i + len(a)]
                if seg.lower() == a:
                    out += b.upper() if seg.isupper() else (b.capitalize() if seg[0].isupper() else b)
                    i += len(a)
                else:
                    out += name[i]
                    i += 1
            return out
    return None


def _unique_joint_names(prims):
    """スケルトン内で名前が重複するジョイントを別名にし、メッシュとアニメーションの skel:joints も合わせる"""
    from collections import Counter
    from pxr import UsdSkel, Vt

    pathmap = {}
    for prim in prims:
        if not prim.IsA(UsdSkel.Skeleton):
            continue
        sk = UsdSkel.Skeleton(prim)
        J = [str(j) for j in (sk.GetJointsAttr().Get() or [])]
        counts = Counter(j.split("/")[-1] for j in J)
        if not any(v > 1 for v in counts.values()):
            continue
        used = set(counts)
        owner = {}
        for j in J:                                  # ジョイントは親が先に並んでいる
            parts = j.split("/")
            parent, name = "/".join(parts[:-1]), parts[-1]
            new_parent = pathmap.get(parent, parent)
            name2 = name
            if counts[name] > 1:
                if name not in owner:
                    owner[name] = j
                else:
                    cand = _swap_side(name, new_parent.split("/") if new_parent else [])
                    if not cand or cand in used:
                        k = 2
                        while "%s_%d" % (name, k) in used:
                            k += 1
                        cand = "%s_%d" % (name, k)
                    used.add(cand)
                    name2 = cand
            pathmap[j] = (new_parent + "/" + name2) if new_parent else name2
        sk.GetJointsAttr().Set(Vt.TokenArray([pathmap[j] for j in J]))
        jn = sk.GetPrim().GetAttribute("jointNames")
        if jn and jn.HasAuthoredValue():
            jn.Set(Vt.TokenArray([pathmap[j].split("/")[-1] for j in J]))
    if not pathmap or not any(k != v for k, v in pathmap.items()):
        return 0
    for prim in prims:                               # メッシュ（skel:joints）と SkelAnimation（joints）
        for an in ("skel:joints", "joints"):
            a = prim.GetAttribute(an)
            if not a or not a.HasAuthoredValue() or prim.IsA(UsdSkel.Skeleton):
                continue
            v = a.Get()
            if v and any(str(x) in pathmap for x in v):
                a.Set(Vt.TokenArray([pathmap.get(str(x), str(x)) for x in v]))
    return sum(1 for k, v in pathmap.items() if k != v)


def _deactivate_hidden(stage):
    """非表示（visibility = invisible）のプリムを読み込み対象から外す。スケルトンを含むものは外さない
    （隠したジョイントのグループを外すと、見えているメッシュのスキンが壊れるため）。
    見えるメッシュが 1 つも残らないときは何もしない"""
    from pxr import Usd, UsdGeom, UsdSkel

    hidden, visible_mesh = [], False
    it = iter(Usd.PrimRange(stage.GetPseudoRoot()))
    for prim in it:
        if prim.IsPseudoRoot():
            continue
        im = UsdGeom.Imageable(prim)
        vis = im.GetVisibilityAttr().Get() if im and im.GetVisibilityAttr() else None
        if vis == UsdGeom.Tokens.invisible and not prim.IsA(UsdSkel.Skeleton) and not prim.IsA(UsdSkel.Root):
            if not any(p.IsA(UsdSkel.Skeleton) for p in Usd.PrimRange(prim)):
                hidden.append(prim.GetPath())
                it.PruneChildren()
                continue
        if prim.IsA(UsdGeom.Mesh) and (not im or im.ComputeVisibility() != UsdGeom.Tokens.invisible):
            visible_mesh = True
    if not hidden or not visible_mesh:
        return 0
    for path in hidden:
        stage.OverridePrim(path).SetActive(False)
    return len(hidden)


def write_visible_layer(usd_path, out_path):
    """非表示のプリムを外したレイヤー（stock.usd をサブレイヤーにした小さな .usda）を書く。
    Python を使えない読み込み側（Unity）が、非表示のものを読まずに済むように。非表示が無ければ書かない"""
    from pxr import Sdf, Usd, UsdGeom

    src = Usd.Stage.Open(usd_path)
    layer = Sdf.Layer.CreateNew(out_path)
    layer.subLayerPaths.append("./" + os.path.basename(usd_path))
    stage = Usd.Stage.Open(layer)
    stage.SetEditTarget(layer)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.GetStageUpAxis(src))
    UsdGeom.SetStageMetersPerUnit(stage, UsdGeom.GetStageMetersPerUnit(src))
    if src.GetRootLayer().defaultPrim:
        layer.defaultPrim = src.GetRootLayer().defaultPrim
    n = _deactivate_hidden(stage)
    if n:
        layer.Save()
    else:
        del stage, layer
        try:
            os.remove(out_path)
        except OSError:
            pass
    return n


def _keep_only(stage, include):
    """一部だけ貼る: include（プリムのパス）とその子・親だけを残し、ほかのジオメトリを読み込み対象から外す。
    マテリアル・スケルトン・アニメーションは、残したものが使うので外さない"""
    from pxr import Sdf, Usd, UsdShade, UsdSkel

    inc = [Sdf.Path(p) for p in include if p]
    if not inc:
        return 0
    off = []
    it = iter(Usd.PrimRange(stage.GetPseudoRoot()))
    for prim in it:
        if prim.IsPseudoRoot():
            continue
        path = prim.GetPath()
        if any(path.HasPrefix(p) for p in inc):
            it.PruneChildren()                  # 選んだもの（の子）: そのまま
            continue
        if any(p.HasPrefix(path) for p in inc):
            continue                            # 選んだものの親: 残して中を見る
        if (prim.IsA(UsdShade.Material) or prim.IsA(UsdSkel.Skeleton) or prim.IsA(UsdSkel.Animation)
                or prim.GetTypeName() in ("Scope", "NodeGraph", "Shader")):
            it.PruneChildren()
            continue
        if any(q.IsA(UsdSkel.Skeleton) or q.IsA(UsdShade.Material) for q in Usd.PrimRange(prim)):
            continue                            # スケルトン・マテリアルを含むグループは中を見る
        off.append(path)
        it.PruneChildren()
    for path in off:
        stage.OverridePrim(path).SetActive(False)
    return len(off)


def list_prims(usd_path, max_depth=6):
    """一部だけ貼る画面用: ストックの階層 [(パス, 種類, 深さ, メッシュ数, 非表示か)]（マテリアル・スケルトン置き場は除く）"""
    from pxr import Usd, UsdGeom, UsdShade, UsdSkel

    stage = Usd.Stage.Open(usd_path, Usd.Stage.LoadNone)
    stage.Load()
    out, counts = [], {}
    for prim in stage.Traverse():
        if prim.IsA(UsdGeom.Mesh):
            p = prim.GetPath()
            while not p.IsAbsoluteRootPath():
                counts[p] = counts.get(p, 0) + 1
                p = p.GetParentPath()
    it = iter(Usd.PrimRange(stage.GetPseudoRoot()))
    for prim in it:
        if prim.IsPseudoRoot():
            continue
        path = prim.GetPath()
        if (prim.IsA(UsdShade.Material) or prim.GetTypeName() in ("Scope", "Shader", "NodeGraph", "GeomSubset")
                or prim.IsA(UsdSkel.Skeleton) or prim.IsA(UsdSkel.Animation) or not counts.get(path)):
            it.PruneChildren()
            continue
        depth = path.pathElementCount - 1
        im = UsdGeom.Imageable(prim)
        hidden = bool(im) and im.ComputeVisibility() == UsdGeom.Tokens.invisible
        out.append((str(path), prim.GetTypeName(), depth, counts.get(path, 0), hidden))
        if depth >= max_depth:
            it.PruneChildren()
    return out


LAST_TIMING = {}      # 直前の処理の内訳（秒）。重いときの調査用


class _Phases(object):
    def __init__(self):
        self.t = time.time()
        self.out = []

    def __call__(self, name):
        now = time.time()
        self.out.append((name, round(now - self.t, 3)))
        self.t = now

    def result(self):
        return self.out


def prepare_import(stock_usd, dst_up, dst_mpu, strip_materials=True, out_path=None, unique_joints=False,
                   skip_hidden=False, dst_fps=None, include=None, point_cache=False, lens_mm=False,
                   ascii_materials=False):
    """
    貼り付け用の一時レイヤーを作る。ストック本体をサブレイヤーとして参照し、差分だけを書く:
      * 軸・単位が違うとき: トランスフォームは C^-1 M C、頂点・法線は p C に置き換え
        （貼り付け後のノードに scale 2.54 や rotate -90 が付かない）
      * マテリアルは空のスタブにする（DCC 標準の変換を通さず、あとで自前で組み直すため）
      * unique_joints: 同じ名前のジョイント（Maya では親が違えば許される）を別名にする。
        ボーンやウェイトを名前で結び付けるツール（Blender / Unreal / 3ds Max）で、別のボーンに付くのを防ぐ
      * skip_hidden: 非表示のオブジェクトは読み込まない（大きな背景で、映り込み用の複製や差し替え用の小物など、
        非表示のものが多いと読み込みが重くなるため）
      * point_cache: 頂点アニメーション（毎フレームの頂点位置）のあるメッシュは、最初のフレームの形だけを読み込ませ、
        動きは USD から直接読むデフォーマーで付ける（Maya の USD 読み込みはフレームごとにメッシュを作るため非常に重い）。
        対象はレイヤーの customLayerData["stockPaste:pointCache"] = {"file": 動きを読む USD, "prims": 改行区切りのパス} に書く
      * ascii_materials: 全角の名前（日本語など）のマテリアル（スタブにするもの）を「__U7ACB」の形の名前の別のプリムに
        置き換え、割り当てをそちらに付け替える。ノード名に半角しか使えないツール（Maya）は全角の名前を「set1」などにするので、
        名前でストックのマテリアルと対応が取れなくなるため（usdkit.nkey は「__U」の形を元の名前と同じキーにする）
    UV やトポロジーはコピーしないので、頂点数が多くても速い。
    """
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade

    tm = _Phases()
    src_layer = Sdf.Layer.FindOrOpen(stock_usd)
    if out_path:
        # USD をそのまま参照し続けるツール用: ストックの隣に残る変換レイヤー（相対参照）
        tmp = out_path
        if os.path.isfile(tmp):
            os.remove(tmp)
        root = Sdf.Layer.CreateNew(tmp)
        root.subLayerPaths.append("./" + os.path.basename(stock_usd))
    else:
        # 一時レイヤーはストックの保存先（設定したドライブ）に作る。システムドライブへの書き込みを増やさないため
        fd, tmp = tempfile.mkstemp(prefix="stockPasteUSD_", suffix=".usdc", dir=TEMP_DIR if TEMP_DIR and os.path.isdir(TEMP_DIR) else None)
        os.close(fd)
        os.remove(tmp)
        root = Sdf.Layer.CreateNew(tmp)
        root.subLayerPaths.append(os.path.abspath(stock_usd).replace("\\", "/"))
    if src_layer.defaultPrim:
        root.defaultPrim = src_layer.defaultPrim
    for has, name in (("HasStartTimeCode", "startTimeCode"), ("HasEndTimeCode", "endTimeCode"),
                      ("HasTimeCodesPerSecond", "timeCodesPerSecond"), ("HasFramesPerSecond", "framesPerSecond")):
        try:
            if getattr(src_layer, has)():
                setattr(root, name, getattr(src_layer, name))
        except Exception:
            pass
    # 時間の合わせ込み: タイムコードをそのままフレーム番号として読むツール（Blender）で、シーンの fps が
    # ストックと違うときは、ルートレイヤーの timeCodesPerSecond をシーンの fps にする。USD はサブレイヤー（ストック）との
    # timeCodesPerSecond の違いを自動で時間の伸縮に換算するので、同じ秒数で再生される（値は書き換えないので速い）
    try:
        src_tcps = src_layer.timeCodesPerSecond if src_layer.HasTimeCodesPerSecond() else 24.0
    except Exception:
        src_tcps = 24.0
    if dst_fps and src_tcps and abs(dst_fps - src_tcps) > 1e-6:
        k = float(dst_fps) / float(src_tcps)
        for name in ("startTimeCode", "endTimeCode"):
            try:
                if getattr(src_layer, "Has" + name[0].upper() + name[1:])():
                    setattr(root, name, getattr(src_layer, name) * k)
            except Exception:
                pass
        root.timeCodesPerSecond = float(dst_fps)
        root.framesPerSecond = float(dst_fps)
    # 軸・単位はルートレイヤーのメタデータなので、サブレイヤー越しではなくストック本体から読む
    src_stage = Usd.Stage.Open(src_layer)
    src_up = UsdGeom.GetStageUpAxis(src_stage) or "Y"
    src_mpu = UsdGeom.GetStageMetersPerUnit(src_stage) or 0.01
    if dst_mpu is None:
        dst_mpu = src_mpu
    del src_stage
    tm("open")
    stage = Usd.Stage.Open(root)
    tm("compose")
    convert = not (src_up == dst_up and abs(src_mpu - dst_mpu) < 1e-9 * max(src_mpu, dst_mpu))
    if include:
        _keep_only(stage, include)
    if skip_hidden:
        try:
            _deactivate_hidden(stage)
        except Exception:
            pass
    prims = list(stage.TraverseAll())
    tm("hidden/include")
    if unique_joints:
        try:
            _unique_joint_names(prims)
        except Exception:
            pass

    pc = _point_cache_plan(prims, stock_usd, convert, dst_up, dst_mpu,
                           root.timeCodesPerSecond if root.HasTimeCodesPerSecond() else None) if point_cache else None
    skip_conv = pc["skip"] if pc else set()
    if pc:
        pc["mode"] = "retarget" if point_cache == "retarget" else "deformer"
        if pc["mode"] == "retarget" and pc["convert"] and pc["valid"]:
            # ツールが USD の頂点アニメーションをそのまま読む（Blender のメッシュシーケンスキャッシュ）: 変換済みの
            # キャッシュ用レイヤー（その下にストック）を下に敷けば、毎フレームの変換をしなくても正しい値が見える
            pc_paths = [p_.GetPath() for p_ in pc["prims"]]
            all_paths = [p_.GetPath() for p_ in prims]
            root.subLayerPaths.clear()
            root.subLayerPaths.append(pc["file"].replace("\\", "/"))
            # 下のレイヤーを差し替えるとプリムの参照は作り直しになるので、取り直す
            prims = [q for q in (stage.GetPrimAtPath(x) for x in all_paths) if q]
            pc["prims"] = [q for q in (stage.GetPrimAtPath(x) for x in pc_paths) if q]

    tm("plan")
    if convert:
        scale = src_mpu / dst_mpu
        perm, signs = _axis_mapping(src_up, dst_up)
        C = _conv_matrix(perm, signs, scale)
        Ci = C.GetInverse()
        default = Usd.TimeCode.Default()

        def conv_attr(attr, sc):
            if not attr or not attr.HasAuthoredValue():
                return
            if skip_conv and attr.GetPath() in skip_conv:
                return          # 頂点アニメーション: 変換済みのものをキャッシュ用レイヤーから使う
            if attr.GetPrim().HasAuthoredReferences() and src_layer.GetAttributeAtPath(attr.GetPath()) is None:
                return          # 原型（同じ形のメッシュ）から来る値: 原型の方を 1 回だけ変換する
            for t, v in _samples(attr, default):
                if v is not None and len(v):
                    attr.Set(_conv_vec3(v, perm, signs, sc), t)

        def scale_attr(attr):
            if not attr or not attr.HasAuthoredValue():
                return
            for t, v in _samples(attr, default):
                if v is not None:
                    attr.Set(v * scale, t)

        axis_names = ("X", "Y", "Z")
        # カメラ: 向き（ローカルの -Z が視線）を保つため、軸の入れ替えはワールド側だけに掛ける（P * C^-1 M C）。
        # レンズ（シーン単位の 1/10）とクリップ範囲は単位の倍率を掛ける
        P = _conv_matrix(perm, signs, 1.0)
        Pi = P.GetInverse()
        axis_change = src_up != dst_up
        cam_paths = set(p_.GetPath() for p_ in prims if p_.IsA(UsdGeom.Camera))
        # ライト（UsdLux）もカメラと同じ: ローカルの -Z が照らす向きなので、向きを保つ変換にする。
        # 大きさ（width / height / radius / length）は単位の倍率、normalize オンの強さ（面積で割る）は倍率の 2 乗
        light_prims = []
        try:
            from . import lights as _lights
            light_prims = [p_ for p_ in prims if _lights.is_light(p_) and not p_.IsA(UsdGeom.Mesh)]
        except Exception:
            _lights = None
        light_paths = set(p_.GetPath() for p_ in light_prims)
        cam_paths |= light_paths
        # 変更の通知を 1 回にまとめる（属性ごとに通知・再計算が走ると、大きな背景で遅い）。
        # ループの中では、書き換える前の値だけを読む（_samples で先に読む）ので、まとめても結果は変わらない
        with Sdf.ChangeBlock():
            for prim in prims:
                if prim.IsA(UsdGeom.Xformable):
                    xf = UsdGeom.Xformable(prim)
                    ops = xf.GetOrderedXformOps()
                    reset = xf.GetResetXformStack()
                    is_cam = prim.GetPath() in cam_paths
                    under_cam = (not reset) and prim.GetParent().GetPath() in cam_paths
                    if ops or ((is_cam or under_cam) and axis_change):
                        times = xf.GetTimeSamples() or [default]
                        mats_ = [(t, Ci * xf.GetLocalTransformation(t) * C) for t in times]
                        if is_cam and axis_change:
                            mats_ = [(t, P * m) for t, m in mats_]
                        elif under_cam and axis_change:
                            mats_ = [(t, m * Pi) for t, m in mats_]
                        op = xf.AddTransformOp(UsdGeom.XformOp.PrecisionDouble, "stockPaste")
                        xf.SetXformOpOrder([op], reset)
                        for t, m in mats_:
                            op.Set(m, t)
                if prim.IsA(UsdGeom.PointBased):
                    pb = UsdGeom.PointBased(prim)
                    conv_attr(pb.GetPointsAttr(), scale)
                    conv_attr(pb.GetNormalsAttr(), 1.0)
                    conv_attr(pb.GetVelocitiesAttr(), scale)
                    if prim.IsA(UsdGeom.Curves):
                        scale_attr(UsdGeom.Curves(prim).GetWidthsAttr())
                    pv = UsdGeom.PrimvarsAPI(prim).GetPrimvar("normals")
                    if pv and pv.HasAuthoredValue():
                        conv_attr(pv.GetAttr(), 1.0)
                elif prim.IsA(UsdGeom.Camera):
                    if scale != 1:
                        for an in ("focalLength", "horizontalAperture", "verticalAperture", "horizontalApertureOffset",
                                   "verticalApertureOffset", "focusDistance", "clippingRange"):
                            if prim.HasAttribute(an):
                                scale_attr(prim.GetAttribute(an))
                elif prim.IsA(UsdGeom.Gprim):
                    for an in ("size", "radius", "height"):
                        if prim.HasAttribute(an):
                            scale_attr(prim.GetAttribute(an))
                    if prim.HasAttribute("axis"):
                        a = prim.GetAttribute("axis")
                        old = a.Get()
                        if old in axis_names:
                            a.Set(axis_names[perm.index(axis_names.index(old))])
                _convert_skel(prim, perm, signs, scale, C, Ci, default)
                if scale != 1 and light_prims and prim.GetPath() in light_paths:
                    for an in ("inputs:width", "inputs:height", "inputs:radius", "inputs:length"):
                        if prim.HasAttribute(an):
                            scale_attr(prim.GetAttribute(an))
                    na = prim.GetAttribute("inputs:normalize")
                    if (na and na.Get() and prim.GetTypeName() not in ("DistantLight", "DomeLight")
                            and prim.HasAttribute("inputs:intensity")):
                        ia_ = prim.GetAttribute("inputs:intensity")
                        if ia_.HasAuthoredValue():
                            for t, v in _samples(ia_, default):
                                if v is not None:
                                    ia_.Set(v * scale * scale, t)
                if prim.IsA(UsdGeom.Boundable):
                    ea = UsdGeom.Boundable(prim).GetExtentAttr()
                    if ea and ea.HasAuthoredValue() and not (prim.HasAuthoredReferences()
                                                             and src_layer.GetAttributeAtPath(ea.GetPath()) is None):
                        for t, e in _samples(ea, default):
                            if e is None or len(e) != 2:
                                continue
                            e2 = _conv_vec3(e, perm, signs, scale)
                            vec = type(e[0])
                            ea.Set(type(e)([vec(*[min(e2[0][i], e2[1][i]) for i in range(3)]),
                                            vec(*[max(e2[0][i], e2[1][i]) for i in range(3)])]), t)


    tm("convert")
    if lens_mm and abs(dst_mpu - 0.01) > 1e-12:
        # 読み込み側が、カメラのレンズの値を（USD の仕様の「シーン単位の 1/10」ではなく）いつも mm として、
        # クリップ範囲・フォーカス距離をいつも cm として読む（Maya USD）: その数値にして渡す
        # （cm のステージなら同じ数値なので何もしない）
        k_mm = dst_mpu * 100.0
        default = Usd.TimeCode.Default()
        with Sdf.ChangeBlock():
            for prim in prims:
                if not prim.IsA(UsdGeom.Camera):
                    continue
                for an in ("focalLength", "horizontalAperture", "verticalAperture", "horizontalApertureOffset",
                           "verticalApertureOffset", "clippingRange", "focusDistance"):
                    a = prim.GetAttribute(an)
                    if a and a.HasAuthoredValue():
                        for t, v in _samples(a, default):
                            if v is not None:
                                a.Set(v * k_mm, t)
    if strip_materials:
        T_ = Sdf.ValueTypeNames
        only = strip_materials if isinstance(strip_materials, (set, frozenset, dict)) else None
        targets = [p_ for p_ in prims if p_.IsA(UsdShade.Material)
                   and (only is None or nkey(p_.GetName()) in only)]   # 組み直せないものは USD のまま残す
        stub_colors = _stub_colors(targets)
        if ascii_materials:
            stub_colors, targets = _ascii_material_prims(stage, prims, targets, stub_colors)
        for prim in targets:
            for c in prim.GetAllChildren():
                c.SetActive(False)
            for p in prim.GetProperties():
                n = p.GetName()
                if n.startswith("outputs:") and n != "outputs:surface":
                    try:
                        prim.GetAttribute(n).SetConnections([])
                    except Exception:
                        pass
            stub = UsdShade.Shader.Define(stage, prim.GetPath().AppendChild("stockPasteStub"))
            stub.CreateIdAttr("UsdPreviewSurface")
            stub.CreateOutput("surface", T_.Token)
            # スタブの色は、マテリアルごとにはっきり違う色にする（単色のマテリアルはその色）。
            #  * Painter の ID ベイク（カラーソース「マテリアルカラー」）はこの色を使う
            #  * 中身が同じスタブは、読み込み側（Unreal の USD Importer など）が 1 つにまとめてしまう
            stub.CreateInput("diffuseColor", T_.Color3f).Set(Gf.Vec3f(*stub_colors[prim.GetPath()]))
            out = UsdShade.Material(prim).CreateSurfaceOutput()
            out.GetAttr().SetConnections([stub.GetPath().AppendProperty("outputs:surface")])

    tm("materials")
    if pc:
        try:
            _split_point_cache(root, pc)
        except Exception:
            import traceback
            print("[StockPasteUSD] 頂点アニメーションのキャッシュ化に失敗（通常の読み込みにします）:\n" + traceback.format_exc())

    tm("pointcache")
    UsdGeom.SetStageUpAxis(stage, dst_up)
    UsdGeom.SetStageMetersPerUnit(stage, dst_mpu)
    root.Save()
    tm("save")
    LAST_TIMING["prepare_import"] = tm.result()
    return tmp


_PC_ATTRS = ("points", "normals", "primvars:normals", "velocities")


def _ascii_material_prims(stage, prims, targets, stub_colors):
    """
    全角の名前のマテリアルを、「__U7ACB」の形の名前の新しいマテリアル（中身はあとでスタブにする）に置き換える。
    元のマテリアルは無効にし、メッシュ・GeomSubset の割り当て（material:binding*）を新しいほうに付け替える（どちらも
    一時レイヤーへの上書きだけ。ストック本体は変えない）。戻り値: (スタブの色, スタブにするマテリアル)
    """
    from pxr import Sdf

    moved, out, colors = {}, [], dict(stub_colors)
    for prim in targets:
        name = prim.GetName()
        if all(ord(c) < 128 for c in name):
            out.append(prim)
            continue
        parent = prim.GetParent()
        base = u_encode(name)
        new_name, i = base, 1
        while parent.GetChild(new_name) or Sdf.Path(parent.GetPath().AppendChild(new_name)) in moved.values():
            new_name = "%s_%d" % (base, i)
            i += 1
        np_ = stage.DefinePrim(parent.GetPath().AppendChild(new_name), "Material")
        moved[prim.GetPath()] = np_.GetPath()
        colors[np_.GetPath()] = stub_colors.get(prim.GetPath())
        prim.SetActive(False)
        out.append(np_)
    if not moved:
        return stub_colors, targets

    def remap(p):
        for old, new in moved.items():
            if p == old or p.HasPrefix(old):
                return p.ReplacePrefix(old, new)
        return p

    for prim in prims:
        if not prim.IsValid() or not prim.IsActive():
            continue
        for rel in prim.GetRelationships():
            if not rel.GetName().startswith("material:binding"):
                continue
            tg = rel.GetTargets()
            tg2 = [remap(t) for t in tg]
            if tg2 != tg:
                rel.SetTargets(tg2)
    return colors, out


def _stub_colors(materials):
    """
    マテリアルのスタブの色: テクスチャの無い単色のマテリアルはその色（ID 用に色分けしたマテリアルをそのまま使える）、
    それ以外は、名前の順に色相を黄金比でずらした、はっきり違う色。同じ色が重なったら少しずらす
    """
    import colorsys
    from pxr import UsdShade

    def flat_color(mat):
        for c in mat.GetAllChildren():
            sh = UsdShade.Shader(c)
            if not sh or sh.GetIdAttr().Get() != "UsdPreviewSurface":
                continue
            inp = sh.GetInput("diffuseColor")
            if not inp or inp.HasConnectedSource():
                return None
            v = inp.Get()
            return (float(v[0]), float(v[1]), float(v[2])) if v is not None else None
        return None

    mats = sorted(materials, key=lambda m: m.GetName())
    flats = [flat_color(m) for m in mats]

    def far(a, b):
        return max(abs(a[k] - b[k]) for k in range(3)) > 0.08

    out, used = {}, []
    for i, (mat, c) in enumerate(zip(mats, flats)):
        # 単色でも、ほかのマテリアルと見分けがつかない色（既定の黒が並ぶなど）は使わない
        if c is not None and not all(far(c, o) for j, o in enumerate(flats) if o is not None and j != i):
            c = None
        if c is not None and not all(far(c, u) for u in used):
            c = None
        k = i
        while c is None or not all(far(c, u) for u in used):
            h = (k * 0.618033988749895 + 0.1) % 1.0
            c = colorsys.hsv_to_rgb(h, 0.65 if k % 2 == 0 else 0.85, 0.9 if (k // 2) % 2 == 0 else 0.7)
            k += 1
            if k > i + 64:
                break
        c = tuple(round(x, 4) for x in c)
        used.append(c)
        out[mat.GetPath()] = c
    return out


def _point_cache_plan(prims, stock_usd, convert, dst_up, dst_mpu, tcps=None):
    """頂点アニメーションのあるメッシュと、動きを読む USD（変換が要るときはストックの隣のキャッシュ用レイヤー）を決める"""
    from pxr import Sdf, UsdGeom

    pc = []
    for prim in prims:
        if not prim.IsActive() or not prim.IsA(UsdGeom.Mesh) or prim.IsInstanceProxy():
            continue
        if UsdGeom.Mesh(prim).GetPointsAttr().GetNumTimeSamples() > 1:
            pc.append(prim)
    if not pc:
        return None
    plan = {"prims": pc, "convert": convert, "skip": set(), "file": os.path.abspath(stock_usd), "valid": True,
            "stock": os.path.abspath(stock_usd)}
    if convert:
        # キャッシュは貼る先の軸・単位・fps ごとに作る（タイムコードを貼る先の fps に合わせて書くので、
        # fps の違うシーンに貼ったときのキャッシュを使い回すと、再生の長さがずれる）
        fps = "_%gfps" % float(tcps) if tcps else ""
        cache = os.path.join(os.path.dirname(os.path.abspath(stock_usd)), "pointcache_%sup_%g%s.usdc" % (dst_up, dst_mpu, fps))
        st = os.stat(stock_usd)
        stamp = "%d_%d%s" % (st.st_size, int(st.st_mtime), fps)
        valid = False
        if os.path.isfile(cache):
            try:
                cl = Sdf.Layer.FindOrOpen(cache)
                valid = cl is not None and cl.customLayerData.get("stockPaste:source") == stamp
            except Exception:
                valid = False
        plan.update(file=cache, stamp=stamp, valid=valid)
        if valid:
            # 2 回目からは、毎フレームの頂点の変換（重い）をせずに、前に変換したものを使う
            plan["skip"] = set(p.GetPath().AppendProperty(n) for p in pc for n in _PC_ATTRS)
    return plan


def _split_point_cache(root, plan):
    """頂点アニメーションのあるメッシュを「最初の形だけ」にし、動きを読む USD を customLayerData に書く（prepare_import の point_cache）"""
    from pxr import Sdf

    pc = plan["prims"]
    cl = None
    if plan["convert"]:
        cache = plan["file"]
        if plan["valid"]:
            cl = Sdf.Layer.FindOrOpen(cache)
        else:
            # 軸・単位を変換した動きは、ストックの隣のキャッシュ用レイヤーに残す（一時レイヤーは貼り付け後に消えるため）
            if os.path.isfile(cache):
                old = Sdf.Layer.Find(cache)
                if old is not None:
                    old.Clear()
                    old = None
                try:
                    os.remove(cache)
                except OSError:
                    pass
            cl = Sdf.Layer.CreateNew(cache)
            cl.subLayerPaths.append("./" + os.path.basename(plan["stock"]))
            for k in ("startTimeCode", "endTimeCode", "timeCodesPerSecond", "framesPerSecond"):
                try:
                    if getattr(root, "Has" + k[0].upper() + k[1:])():
                        setattr(cl, k, getattr(root, k))
                except Exception:
                    pass
            with Sdf.ChangeBlock():
                for prim in pc:
                    for n in _PC_ATTRS:
                        ap = prim.GetPath().AppendProperty(n)
                        if root.GetAttributeAtPath(ap) is not None:
                            Sdf.CreatePrimInLayer(cl, prim.GetPath())
                            Sdf.CopySpec(root, ap, cl, ap)
            d = dict(cl.customLayerData)
            d["stockPaste:source"] = plan["stamp"]
            cl.customLayerData = d
            cl.Save()
    if plan.get("mode") == "retarget":
        # 一時レイヤーは貼り付け後に消えるので、ツールがあとから読む先（キャッシュ用レイヤー / ストック）を伝える
        d = dict(root.customLayerData)
        d["stockPaste:pointCache"] = {"file": plan["file"].replace("\\", "/"), "mode": "retarget",
                                      "prims": "\n".join(str(p.GetPath()) for p in pc)}
        root.customLayerData = d
        return
    # 一時レイヤーには最初のフレームの値だけを書く（強いレイヤーの既定値があると、弱いレイヤーのタイムサンプルは使われない）
    done = []
    with Sdf.ChangeBlock():
        for prim in pc:
            for n in _PC_ATTRS:
                ap = prim.GetPath().AppendProperty(n)
                v = None
                if cl is not None and cl.GetAttributeAtPath(ap) is not None:
                    ts = cl.ListTimeSamplesForPath(ap)
                    if len(ts) < 2:
                        continue
                    v = cl.QueryTimeSample(ap, ts[0])
                    tn = cl.GetAttributeAtPath(ap).typeName
                else:
                    a = prim.GetAttribute(n)
                    if not a or a.GetNumTimeSamples() < 2:
                        continue
                    v = a.Get(a.GetTimeSamples()[0])
                    tn = a.GetTypeName()
                spec = Sdf.CreatePrimInLayer(root, prim.GetPath())
                asp = root.GetAttributeAtPath(ap)
                if asp is None:
                    asp = Sdf.AttributeSpec(spec, n, tn)
                if asp.HasInfo("timeSamples"):
                    asp.ClearInfo("timeSamples")
                asp.default = v
            done.append(str(prim.GetPath()))
    d = dict(root.customLayerData)
    # crate 形式はリストを書けないので、パスは改行区切りの文字列にする
    d["stockPaste:pointCache"] = {"file": plan["file"].replace("\\", "/"), "prims": "\n".join(done)}
    root.customLayerData = d


def meshes_without_uv(usd_path):
    """UV（texCoord2f の primvar）を持たない、表示されるメッシュのパス。Painter はこれがあるとプロジェクトを作れない"""
    from pxr import Sdf, Usd, UsdGeom

    stage = Usd.Stage.Open(usd_path)
    out = []
    it = iter(Usd.PrimRange(stage.GetPseudoRoot()))
    for prim in it:
        if not prim.IsActive():
            it.PruneChildren()
            continue
        if not prim.IsA(UsdGeom.Mesh):
            continue
        if UsdGeom.Imageable(prim).ComputeVisibility() == UsdGeom.Tokens.invisible:
            continue
        ok = False
        for pv in UsdGeom.PrimvarsAPI(prim).GetPrimvars():
            tn = pv.GetTypeName()
            if tn in (Sdf.ValueTypeNames.TexCoord2fArray, Sdf.ValueTypeNames.Float2Array, Sdf.ValueTypeNames.TexCoord2dArray,
                      Sdf.ValueTypeNames.Double2Array, Sdf.ValueTypeNames.TexCoord2hArray) and pv.HasValue():
                ok = True
                break
        if not ok:
            out.append(str(prim.GetPath()))
    return out


def uv_tiles(usd_path, limit=64):
    """メッシュの UV が乗っている UDIM タイルの番号（1001 など）。Painter は 0〜1 の外の UV を通常のワークフローで描けない"""
    from pxr import Sdf, Usd, UsdGeom
    try:
        import numpy as np
    except Exception:
        np = None
    stage = Usd.Stage.Open(usd_path)
    tiles = set()
    for prim in stage.Traverse():
        if not prim.IsA(UsdGeom.Mesh):
            continue
        for pv in UsdGeom.PrimvarsAPI(prim).GetPrimvars():
            if pv.GetTypeName() not in (Sdf.ValueTypeNames.TexCoord2fArray, Sdf.ValueTypeNames.Float2Array):
                continue
            v = pv.Get()
            if v is None or len(v) == 0:
                continue
            if np is not None:
                a = np.asarray(v, dtype=np.float64).reshape(-1, 2)
                a = np.floor(a - 1e-6 * np.sign(a))      # ちょうど 1.0 の端は内側のタイルに数える
                u = np.clip(a[:, 0], 0, 9).astype(int)
                w = np.clip(a[:, 1], 0, 99).astype(int)
                tiles.update(int(x) for x in np.unique(1001 + u + 10 * w))
            else:
                for x, y in v:
                    tiles.add(1001 + min(max(int((x - 1e-6) // 1), 0), 9) + 10 * min(max(int((y - 1e-6) // 1), 0), 99))
            break                                       # 最初の UV（st）だけ
        if len(tiles) >= limit:
            break
    return sorted(tiles)


def deactivate_prims(layer_path, paths):
    """レイヤーに「読み込まない」（active = false）の上書きを書く"""
    from pxr import Sdf

    layer = Sdf.Layer.FindOrOpen(layer_path)
    with Sdf.ChangeBlock():
        for p in paths:
            spec = Sdf.CreatePrimInLayer(layer, Sdf.Path(p))
            spec.active = False
    layer.Save()
    return len(paths)


def write_material_scope(usd_path, names, up="Y", mpu=0.01):
    """マテリアルだけのストック用の USD: /Materials の下に、名前だけの Material を並べる（中身は finalize_stock が書く）"""
    from pxr import Usd, UsdGeom, UsdShade

    if os.path.exists(usd_path):
        os.remove(usd_path)
    stage = Usd.Stage.CreateNew(usd_path)
    UsdGeom.SetStageUpAxis(stage, up)
    UsdGeom.SetStageMetersPerUnit(stage, mpu)
    root = UsdGeom.Scope.Define(stage, "/Materials")
    stage.SetDefaultPrim(root.GetPrim())
    used = set()
    for n in names:
        ident = re.sub(r"[^0-9A-Za-z_]", "_", n or "material") or "material"
        if ident[0].isdigit():
            ident = "_" + ident
        base, i = ident, 1
        while ident in used:
            i += 1
            ident = "%s_%d" % (base, i)
        used.add(ident)
        UsdShade.Material.Define(stage, "/Materials/" + ident)
    stage.GetRootLayer().Save()
    return len(used)


def _join_split_meshes(stage, layer):
    """
    Painter はメッシュをテクスチャセット（マテリアル）ごと・UV タイルごとに分けて書き出す（polySurface96, polySurface96_1, ...）。
    「Xform の子が全部メッシュ（2 つ以上）」を 1 つのメッシュに戻し、マテリアルは GeomSubset で付け分ける。
    戻り値: まとめた Xform の数
    """
    import numpy as np
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdShade, Vt

    groups = []
    for prim in stage.Traverse():
        if prim.GetTypeName() != "Xform" or prim.GetParent().IsPseudoRoot():
            continue
        kids = prim.GetChildren()
        if len(kids) < 2 or any(k.GetTypeName() != "Mesh" or k.GetChildren() for k in kids):
            continue
        if any(UsdGeom.Xformable(k).TransformMightBeTimeVarying() for k in kids):
            continue
        groups.append(prim.GetPath())
    done = 0
    for gpath in groups:
        prim = stage.GetPrimAtPath(gpath)
        kids = [UsdGeom.Mesh(k) for k in prim.GetChildren()]
        orient = set(k.GetOrientationAttr().Get() for k in kids)
        if len(orient) != 1:
            continue
        # 全部の子にある primvar（UV など）だけを残す。補間は faceVarying / vertex / uniform / constant をそのまま揃える
        pv_sets = []
        for k in kids:
            d = {}
            for pv in UsdGeom.PrimvarsAPI(k).GetPrimvars():
                if pv.HasValue() and pv.GetInterpolation() in ("faceVarying", "vertex", "varying", "uniform"):
                    d[pv.GetPrimvarName()] = (pv.GetTypeName(), pv.GetInterpolation())
            pv_sets.append(d)
        common = {n: v for n, v in pv_sets[0].items() if all(ps.get(n) == v for ps in pv_sets[1:])}
        pts, counts, idx, normals, subsets, pvs = [], [], [], [], {}, {n: [] for n in common}
        n_interp = set(k.GetNormalsInterpolation() for k in kids if k.GetNormalsAttr().HasValue())
        use_normals = len(n_interp) == 1 and all(k.GetNormalsAttr().HasValue() for k in kids)
        off_p, off_f = 0, 0
        ok = True
        for k in kids:
            m = UsdGeom.Xformable(k).GetLocalTransformation(Usd.TimeCode.Default())
            p = np.array(k.GetPointsAttr().Get() or [], dtype=np.float64).reshape(-1, 3)
            c = np.array(k.GetFaceVertexCountsAttr().Get() or [], dtype=np.int64)
            fi = np.array(k.GetFaceVertexIndicesAttr().Get() or [], dtype=np.int64)
            if len(p) == 0 or len(c) == 0:
                ok = False
                break
            ident = Gf.IsClose(m, Gf.Matrix4d(1.0), 1e-9)
            if not ident:
                M = np.array(m, dtype=np.float64)
                p = p @ M[:3, :3] + M[3, :3]
            pts.append(p)
            counts.append(c)
            idx.append(fi + off_p)
            if use_normals:
                nv = np.array(k.GetNormalsAttr().Get(), dtype=np.float64).reshape(-1, 3)
                if not ident:
                    nv = nv @ np.linalg.inv(np.array(m, dtype=np.float64)[:3, :3]).T
                    nv /= np.maximum(np.linalg.norm(nv, axis=1, keepdims=True), 1e-12)
                normals.append(nv)
            for n in common:
                pv = UsdGeom.PrimvarsAPI(k).GetPrimvar(n)
                pvs[n].append(np.array(pv.ComputeFlattened()))
            mat = UsdShade.MaterialBindingAPI(k).GetDirectBindingRel().GetTargets()
            key = str(mat[0]) if mat else ""
            subsets.setdefault(key, []).append(np.arange(off_f, off_f + len(c), dtype=np.int64))
            off_p += len(p)
            off_f += len(c)
        if not ok:
            continue
        # 元の Xform の場所に、まとめたメッシュを作る
        xf = UsdGeom.Xformable(prim)
        xm = xf.GetLocalTransformation(Usd.TimeCode.Default())
        vis = UsdGeom.Imageable(prim).GetVisibilityAttr().Get()
        tmp = gpath.GetParentPath().AppendChild(gpath.name + "__spu_join")
        mesh = UsdGeom.Mesh.Define(stage, tmp)
        P = np.concatenate(pts)
        mesh.CreatePointsAttr(Vt.Vec3fArray.FromNumpy(P.astype(np.float32)))
        mesh.CreateFaceVertexCountsAttr(Vt.IntArray.FromNumpy(np.concatenate(counts).astype(np.int32)))
        mesh.CreateFaceVertexIndicesAttr(Vt.IntArray.FromNumpy(np.concatenate(idx).astype(np.int32)))
        mesh.CreateOrientationAttr(orient.pop())
        mesh.CreateSubdivisionSchemeAttr(kids[0].GetSubdivisionSchemeAttr().Get() or "none")
        mn, mx = P.min(axis=0), P.max(axis=0)
        mesh.CreateExtentAttr(Vt.Vec3fArray([Gf.Vec3f(*map(float, mn)), Gf.Vec3f(*map(float, mx))]))
        if use_normals:
            mesh.CreateNormalsAttr(Vt.Vec3fArray.FromNumpy(np.concatenate(normals).astype(np.float32)))
            mesh.SetNormalsInterpolation(n_interp.pop())
        for n, (tn, interp) in common.items():
            arr = np.concatenate(pvs[n])
            pv = UsdGeom.PrimvarsAPI(mesh).CreatePrimvar(n, tn, interp)
            pv.Set(tn.type.pythonClass.FromNumpy(arr.astype(np.float32)) if hasattr(tn.type.pythonClass, "FromNumpy") else arr.tolist())
        if not Gf.IsClose(xm, Gf.Matrix4d(1.0), 1e-9):
            mesh.AddTransformOp().Set(xm)
        if vis == UsdGeom.Tokens.invisible:
            mesh.MakeInvisible()
        if len(subsets) == 1:
            key = next(iter(subsets))
            if key:
                UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(UsdShade.Material(stage.GetPrimAtPath(key)))
        else:
            for i, (key, faces) in enumerate(sorted(subsets.items())):
                name = (Sdf.Path(key).name if key else "default") or "subset%d" % i
                sub = UsdGeom.Subset.CreateGeomSubset(mesh, name, UsdGeom.Tokens.face,
                                                      Vt.IntArray.FromNumpy(np.concatenate(faces).astype(np.int32)),
                                                      "materialBind", UsdGeom.Tokens.nonOverlapping)
                if key:
                    UsdShade.MaterialBindingAPI.Apply(sub.GetPrim()).Bind(UsdShade.Material(stage.GetPrimAtPath(key)))
        stage.RemovePrim(gpath)
        ed = Sdf.BatchNamespaceEdit()
        ed.Add(tmp, gpath)
        layer.Apply(ed)
        _retarget(layer, tmp, gpath)
        done += 1
    return done


def tidy_painter_export(usd_path, root_name=None, out_path=None):
    """
    Substance 3D Painter の書き出し（/_ > 名前 (Xform) > 名前 (Mesh)）を、ほかのツールの書き出しと同じ形に整える。
      * 「Xform > メッシュ 1 つ」を 1 つのメッシュプリムに（ほかのツールに貼ったとき、余計なグループができない）
      * ルートの「_」をプロジェクト名に
    out_path: 別のファイル（形式は拡張子で決まる）に書き出す。Painter は .usdc で書き出せないため
    戻り値: まとめたメッシュの数
    """
    from pxr import Gf, Sdf, Usd, UsdGeom, Vt

    layer = Sdf.Layer.FindOrOpen(usd_path)
    stage = Usd.Stage.Open(layer)
    try:
        n_joined = _join_split_meshes(stage, layer)
    except Exception:
        import traceback
        print("[StockPasteUSD] Painter のメッシュをまとめられません（そのまま使います）:\n" + traceback.format_exc())
        n_joined = 0
    todo = []
    for prim in stage.Traverse():
        if prim.GetTypeName() != "Xform" or prim.GetParent().IsPseudoRoot():
            continue
        kids = prim.GetChildren()
        if len(kids) != 1 or kids[0].GetTypeName() != "Mesh":
            continue
        xa, xc = UsdGeom.Xformable(prim), UsdGeom.Xformable(kids[0])
        if xa.TransformMightBeTimeVarying() or xc.TransformMightBeTimeVarying():
            continue
        m = xc.GetLocalTransformation(Usd.TimeCode.Default()) * xa.GetLocalTransformation(Usd.TimeCode.Default())
        hidden = any(UsdGeom.Imageable(p).GetVisibilityAttr().Get() == UsdGeom.Tokens.invisible for p in (prim, kids[0]))
        todo.append((prim.GetPath(), kids[0].GetPath(), m, hidden))
    del stage                       # ここから先はレイヤーだけを書き換える（ステージの再計算をさせないので速い）
    with Sdf.ChangeBlock():
        for path, child, m, hidden in todo:
            parent = layer.GetPrimAtPath(path.GetParentPath())
            tmp = path.GetParentPath().AppendChild(path.name + "__spu_tmp")
            Sdf.CopySpec(layer, child, layer, tmp)
            del parent.nameChildren[path.name]
            layer.GetPrimAtPath(tmp).name = path.name
            spec = layer.GetPrimAtPath(path)
            for a in list(spec.attributes):
                if a.name.startswith("xformOp") or a.name == "visibility":
                    spec.RemoveProperty(a)
            if not Gf.IsClose(m, Gf.Matrix4d(1.0), 1e-9):
                Sdf.AttributeSpec(spec, "xformOp:transform", Sdf.ValueTypeNames.Matrix4d).default = m
                Sdf.AttributeSpec(spec, "xformOpOrder", Sdf.ValueTypeNames.TokenArray,
                                  Sdf.VariabilityUniform).default = Vt.TokenArray(["xformOp:transform"])
            if hidden:
                Sdf.AttributeSpec(spec, "visibility", Sdf.ValueTypeNames.Token).default = "invisible"
        if todo:
            _retarget_many(layer, [(c, p) for p, c, _m, _h in todo])
    # 「Xform > メッシュ 1 つ」をまとめたあとで、マテリアルごとに分かれていたメッシュが兄弟になる（Xform > メッシュ × マテリアル数）。
    # それも 1 つにまとめる
    try:
        n_joined += _join_split_meshes(Usd.Stage.Open(layer), layer)
    except Exception:
        import traceback
        print("[StockPasteUSD] Painter のメッシュをまとめられません（そのまま使います）:\n" + traceback.format_exc())
    old = layer.defaultPrim
    name = re.sub(r"_+", "_", re.sub(r"[^0-9A-Za-z_]", "_", root_name or "")).strip("_")
    if name and name[0].isdigit():
        name = "_" + name
    if old and name and name != old and not layer.GetPrimAtPath("/" + name):
        with Sdf.ChangeBlock():
            layer.GetPrimAtPath("/" + old).name = name
            _retarget_many(layer, [(Sdf.Path("/" + old), Sdf.Path("/" + name))])
            layer.defaultPrim = name
    if out_path:
        layer.Export(out_path)
    else:
        layer.Save()
    return len(todo)


def _retarget(layer, old, new):
    _retarget_many(layer, [(old, new)])


def _retarget_many(layer, pairs):
    """レイヤー内の関係（マテリアルの割り当てなど）とコネクションの行き先を old → new に付け替える"""
    from pxr import Sdf

    def conv(p):
        for old, new in pairs:
            if p.HasPrefix(old):
                return p.ReplacePrefix(old, new)
        return p

    def fix(lst):
        for attr in ("explicitItems", "prependedItems", "appendedItems", "addedItems"):
            try:
                items = list(getattr(lst, attr))
            except Exception:
                continue
            if items:
                new = [conv(p) for p in items]
                if new != items:
                    setattr(lst, attr, new)

    def visit(path):
        if not path.IsPropertyPath():
            return
        r = layer.GetRelationshipAtPath(path)
        if r is not None:
            fix(r.targetPathList)
            return
        a = layer.GetAttributeAtPath(path)
        if a is not None and a.connectionPathList.GetAddedOrExplicitItems():
            fix(a.connectionPathList)
    layer.Traverse(Sdf.Path.absoluteRootPath, visit)


def remove_temp(path):
    try:
        from pxr import Sdf
        l = Sdf.Layer.Find(path)
        del l
    except Exception:
        pass
    try:
        os.remove(path)
    except OSError:
        pass


# --------------------------------------------------------------------------------------
# 動きだけのストック（スケルトンのアニメーション・ブレンドシェイプの値・オブジェクトの動き）
# --------------------------------------------------------------------------------------
def strip_to_animation(usd_path):
    """ストックからメッシュ・マテリアルを取り除き、スケルトンとアニメーション（と、その親の動き）だけを残す。
    戻り値: (スケルトン数, アニメーションするオブジェクト数)"""
    from pxr import Sdf, Usd, UsdGeom, UsdShade, UsdSkel

    layer = Sdf.Layer.FindOrOpen(usd_path)
    stage = Usd.Stage.Open(layer)
    remove, n_skel, n_xf = [], 0, 0
    it = iter(Usd.PrimRange(stage.GetPseudoRoot()))
    for prim in it:
        if prim.IsPseudoRoot():
            continue
        if prim.IsA(UsdSkel.Skeleton):
            n_skel += 1
            it.PruneChildren()
            continue
        if prim.IsA(UsdSkel.Animation):
            it.PruneChildren()
            continue
        keep_sub = any(q.IsA(UsdSkel.Skeleton) or q.IsA(UsdSkel.Animation) or
                       (q.IsA(UsdGeom.Xformable) and UsdGeom.Xformable(q).TransformMightBeTimeVarying() and not q.IsA(UsdGeom.Gprim))
                       for q in Usd.PrimRange(prim))
        if prim.IsA(UsdGeom.Gprim) or prim.IsA(UsdShade.Material) or prim.GetTypeName() in ("Scope", "GeomSubset") \
                or prim.IsA(UsdSkel.BlendShape) or not keep_sub:
            if not (prim.GetTypeName() == "Scope" and keep_sub):
                remove.append(prim.GetPath())
                it.PruneChildren()
                continue
        if prim.IsA(UsdGeom.Xformable) and UsdGeom.Xformable(prim).TransformMightBeTimeVarying():
            n_xf += 1
    for p in reversed(remove):
        stage.RemovePrim(p)
    layer.Save()
    return n_skel, n_xf


def read_animation(stock_usd, dst_up, dst_mpu, unique_joints=False):
    """動きのストックを、貼り付け先の軸・単位に合わせて読む。
    戻り値: {"tcps", "times": [タイムコード], "skeletons": [{"name", "joints": [名前], "paths", "parents", "bind": [4x4],
             "local": [[4x4 × 関節] × 時刻], "world": [4x4 × 時刻], "shapes": [名前], "weights": [[値] × 時刻]}],
             "xforms": [{"name", "path", "is_root", "local": [4x4 × 時刻]}]}
    行列は USD の行ベクトル形式（p' = p M）の 4x4 リスト"""
    from pxr import Usd, UsdGeom, UsdSkel

    # 同じ名前のジョイントの付け替え（unique_joints）は、キャラを貼ったときと同じ規則で行う
    tmp = prepare_import(stock_usd, dst_up, dst_mpu, strip_materials=False, unique_joints=unique_joints)
    try:
        stage = Usd.Stage.Open(tmp)
        tcps = stage.GetTimeCodesPerSecond() or 24.0
        if stage.HasAuthoredTimeCodeRange():
            t0, t1 = stage.GetStartTimeCode(), stage.GetEndTimeCode()
            times = [float(t) for t in range(int(math.floor(t0)), int(math.ceil(t1)) + 1)]
        else:
            times = [0.0]
        M = lambda m: [[float(m[i][j]) for j in range(4)] for i in range(4)]
        cache = UsdSkel.Cache()
        out = {"tcps": tcps, "times": times, "skeletons": [], "xforms": []}
        roots = [p.GetPath() for p in stage.GetPseudoRoot().GetChildren()]
        for prim in stage.Traverse():
            if prim.IsA(UsdSkel.Skeleton):
                skel = UsdSkel.Skeleton(prim)
                sq = cache.GetSkelQuery(skel)
                order = [str(j) for j in sq.GetJointOrder()]
                topo = sq.GetTopology()
                aq = sq.GetAnimQuery()
                shapes = [str(s) for s in aq.GetBlendShapeOrder()] if aq else []
                bind = skel.GetBindTransformsAttr().Get() or []
                S = {"name": prim.GetName(), "path": str(prim.GetPath()), "joints": [j.split("/")[-1] for j in order],
                     "paths": order, "parents": [int(topo.GetParent(i)) for i in range(len(order))],
                     "bind": [M(m) for m in bind], "local": [], "world": [], "shapes": shapes, "weights": []}
                xf = UsdGeom.Xformable(prim)
                for t in times:
                    loc = sq.ComputeJointLocalTransforms(Usd.TimeCode(t))
                    S["local"].append([M(m) for m in loc])
                    S["world"].append(M(xf.ComputeLocalToWorldTransform(Usd.TimeCode(t))))
                    if shapes:
                        w = aq.ComputeBlendShapeWeights(Usd.TimeCode(t))
                        S["weights"].append([float(x) for x in w] if w is not None else [0.0] * len(shapes))
                out["skeletons"].append(S)
            elif prim.IsA(UsdGeom.Xformable) and UsdGeom.Xformable(prim).TransformMightBeTimeVarying():
                xf = UsdGeom.Xformable(prim)
                out["xforms"].append({"name": prim.GetName(), "path": str(prim.GetPath()),
                                      "is_root": prim.GetPath() in roots,
                                      "local": [M(xf.GetLocalTransformation(Usd.TimeCode(t))) for t in times]})
        return out
    finally:
        remove_temp(tmp)


def stage_info(usd_path):
    from pxr import Usd, UsdGeom
    st = Usd.Stage.Open(usd_path)
    meshes = sum(1 for p in st.Traverse() if p.IsA(UsdGeom.Mesh))
    animated = bool(st.HasAuthoredTimeCodeRange() and st.GetEndTimeCode() > st.GetStartTimeCode())
    try:
        from . import track
        n_cam, n_loc = track.stage_counts(st)
    except Exception:
        n_cam = n_loc = 0
    try:
        from . import lights
        n_light = lights.count_lights(st)
    except Exception:
        n_light = 0
    return {"up_axis": UsdGeom.GetStageUpAxis(st), "meters_per_unit": UsdGeom.GetStageMetersPerUnit(st),
            "meshes": meshes, "animated": animated, "cameras": n_cam, "locators": n_loc, "lights": n_light,
            "time": [st.GetStartTimeCode(), st.GetEndTimeCode(), st.GetTimeCodesPerSecond()] if animated else None}


# --------------------------------------------------------------------------------------
# サムネイル
# --------------------------------------------------------------------------------------
_TEX_COLOR_CACHE = {}
_TEX_COLOR_DIRTY = [False]
_TEX_COLOR_LOADED = set()


def _color_cache(cache_root, save=False):
    """テクスチャの平均色（サムネイル・表示色用）をキャッシュフォルダに保存して、次のストックで読み直さない"""
    path = os.path.join(cache_root, "_avg_colors.json")
    try:
        if save:
            if _TEX_COLOR_DIRTY[0]:
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(_TEX_COLOR_CACHE, f)
                _TEX_COLOR_DIRTY[0] = False
        elif path not in _TEX_COLOR_LOADED and os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                _TEX_COLOR_CACHE.update(json.load(f))
            _TEX_COLOR_LOADED.add(path)
    except Exception:
        pass


def _display_color(cm, base_dir, budget=[0.0]):
    """サムネイル用の表示色 (sRGB 0-1)。ベースカラーがテクスチャなら縮小読み込みして平均色を使う"""
    p = cm.get("base_color") or {}
    T = p.get("tex")
    if T and T.get("file"):
        f = T["file"]
        if not os.path.isabs(f):
            f = os.path.normpath(os.path.join(base_dir, f))
        f = first_tile(f)
        try:
            st_ = os.stat(f)
            ck = "%s|%d|%d" % (os.path.normcase(f), st_.st_size, int(st_.st_mtime))
        except OSError:
            ck = f
        if ck in _TEX_COLOR_CACHE:
            return tuple(_TEX_COLOR_CACHE[ck])
        try:
            from .core import qt
            Q = qt()
            if Q and os.path.isfile(f) and os.path.getsize(f) < 64 * 1024 * 1024:
                rd = Q[1].QImageReader(f)
                rd.setScaledSize(Q[0].QSize(8, 8))
                img = rd.read()
                if not img.isNull():
                    r = g = b = 0
                    for y in range(img.height()):
                        for x in range(img.width()):
                            c = img.pixelColor(x, y)
                            r, g, b = r + c.redF(), g + c.greenF(), b + c.blueF()
                    n = float(img.width() * img.height())
                    col = (r / n, g / n, b / n)
                    if T.get("cs") != "srgb_texture":
                        col = tuple(max(0.0, min(1.0, c)) ** (1 / 2.2) for c in col)
                    _TEX_COLOR_CACHE[ck] = col
                    _TEX_COLOR_DIRTY[0] = True
                    return col
        except Exception:
            pass
    v = p.get("value") or DEFAULT["base_color"]
    return tuple(max(0.0, min(1.0, float(c))) ** (1 / 2.2) for c in v[:3])


def render_thumbnail(usd_path, png_path, colors=None, size=256, max_faces=24000):
    """
    USD を直接読んで簡易描画する（ビューポートの状態に左右されない）。
    面は全体で max_faces 枚まで等間隔に間引き、間引いた分だけ少し拡大して隙間を埋める。
    読むのは間引いた面の頂点だけなので、数百万ポリゴンでも一瞬で終わる。
    """
    from .core import qt
    Q = qt()
    if Q is None:
        max_faces = min(max_faces, 6000)      # Qt が無い環境（Blender / Unreal）は numpy で描く
    from pxr import Usd, UsdGeom, Gf

    stage = Usd.Stage.Open(usd_path)
    up = UsdGeom.GetStageUpAxis(stage)
    xfc = UsdGeom.XformCache(Usd.TimeCode.EarliestTime())
    to_y = _conv_matrix((0, 2, 1), (1, 1, -1), 1.0) if up == "Z" else Gf.Matrix4d(1.0)
    view = (to_y * Gf.Matrix4d().SetRotate(Gf.Rotation(Gf.Vec3d(0, 1, 0), -35.0))
            * Gf.Matrix4d().SetRotate(Gf.Rotation(Gf.Vec3d(1, 0, 0), 28.0)))
    colors = {nkey(k): v for k, v in (colors or {}).items()}
    t = Usd.TimeCode.EarliestTime()

    meshes, total = [], 0
    for prim in stage.Traverse():
        if not prim.IsA(UsdGeom.Mesh):
            continue
        img = UsdGeom.Imageable(prim)
        if img.ComputeVisibility(t) == UsdGeom.Tokens.invisible:
            continue
        mesh = UsdGeom.Mesh(prim)
        counts = mesh.GetFaceVertexCountsAttr().Get(t)
        if not counts:
            continue
        col = None
        try:
            rel = prim.GetRelationship("material:binding")
            tg = rel.GetTargets() if rel else []
            if not tg:
                for ch in prim.GetChildren():
                    r2 = ch.GetRelationship("material:binding")
                    tg = r2.GetTargets() if r2 else []
                    if tg:
                        break
            if tg:
                col = colors.get(nkey(tg[0].name))
        except Exception:
            pass
        meshes.append((mesh, counts, xfc.GetLocalToWorldTransform(prim) * view, col or (0.62, 0.62, 0.62)))
        total += len(counts)
    if not meshes:
        return False

    stride = max(1, int(math.ceil(total / float(max_faces))))
    grow = min(math.sqrt(stride), 8.0)
    L = (0.33, 0.52, 0.79)
    faces = []
    minx = miny = 1e30
    maxx = maxy = -1e30
    for mesh, counts, m, col in meshes:
        pts = mesh.GetPointsAttr().Get(t)
        idx = mesh.GetFaceVertexIndicesAttr().Get(t)
        if not pts or not idx:
            continue
        try:
            fp = memoryview(pts).cast("B").cast("f")
            fi = memoryview(idx).cast("B").cast("i")
        except Exception:
            continue
        nf = len(counts)
        c0 = counts[0]
        uniform = (len(idx) == c0 * nf)
        offs = None if uniform else list(itertools.accumulate(counts))
        a = [[m[i][j] for j in range(4)] for i in range(4)]
        a00, a01, a02 = a[0][0], a[0][1], a[0][2]
        a10, a11, a12 = a[1][0], a[1][1], a[1][2]
        a20, a21, a22 = a[2][0], a[2][1], a[2][2]
        a30, a31, a32 = a[3][0], a[3][1], a[3][2]
        npts = len(pts)
        for f in range(0, nf, stride):
            if uniform:
                n, o = c0, f * c0
            else:
                n = counts[f]
                o = offs[f] - n
            if n < 3:
                continue
            poly = []
            for k in range(o, o + n):
                vi = fi[k]
                if vi < 0 or vi >= npts:
                    poly = None
                    break
                x, y, z = fp[3 * vi], fp[3 * vi + 1], fp[3 * vi + 2]
                poly.append((x * a00 + y * a10 + z * a20 + a30, x * a01 + y * a11 + z * a21 + a31,
                             x * a02 + y * a12 + z * a22 + a32))
            if not poly:
                continue
            nx = ny = nz = cx = cy = cz = 0.0
            for i in range(n):
                x1, y1, z1 = poly[i]
                x2, y2, z2 = poly[(i + 1) % n]
                nx += (y1 - y2) * (z1 + z2)
                ny += (z1 - z2) * (x1 + x2)
                nz += (x1 - x2) * (y1 + y2)
                cx += x1; cy += y1; cz += z1
            cx /= n; cy /= n; cz /= n
            ln = math.sqrt(nx * nx + ny * ny + nz * nz) or 1.0
            k = 0.3 + 0.7 * abs((nx * L[0] + ny * L[1] + nz * L[2]) / ln)
            if grow > 1.0:
                poly = [(cx + (p[0] - cx) * grow, cy + (p[1] - cy) * grow, p[2]) for p in poly]
            for p in poly:
                if p[0] < minx: minx = p[0]
                if p[0] > maxx: maxx = p[0]
                if p[1] < miny: miny = p[1]
                if p[1] > maxy: maxy = p[1]
            faces.append((cz, poly, (col[0] * k, col[1] * k, col[2] * k)))
    if not faces:
        return False

    w, h = max(maxx - minx, 1e-9), max(maxy - miny, 1e-9)
    s = (size * 0.84) / max(w, h)
    ox, oy = (size - w * s) * 0.5, (size - h * s) * 0.5
    faces.sort(key=lambda f: f[0])
    if Q is None:
        return _raster_numpy(faces, minx, miny, s, ox, oy, size, png_path)
    QtCore, QtGui = Q[0], Q[1]
    image = QtGui.QImage(size, size, QtGui.QImage.Format_ARGB32_Premultiplied)
    image.fill(QtCore.Qt.transparent)
    painter = QtGui.QPainter(image)
    painter.setRenderHint(QtGui.QPainter.Antialiasing, True)
    pen = QtGui.QPen()
    pen.setWidthF(0.6)
    for _, poly, c in faces:
        qc = QtGui.QColor.fromRgbF(min(1.0, c[0]), min(1.0, c[1]), min(1.0, c[2]))
        pen.setColor(qc)
        painter.setPen(pen)
        painter.setBrush(qc)
        painter.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(ox + (p[0] - minx) * s, size - (oy + (p[1] - miny) * s))
                                              for p in poly]))
    painter.end()
    return image.save(png_path, "PNG")


def _raster_numpy(faces, minx, miny, s, ox, oy, size, png_path):
    """Qt が無い環境用: numpy で三角形を奥から順に塗り、PNG を標準ライブラリだけで書き出す"""
    try:
        import numpy as np
    except Exception:
        return False
    import struct
    import zlib

    img = np.zeros((size, size, 4), dtype=np.uint8)
    for _, poly, c in faces:
        pts = [(ox + (p[0] - minx) * s, size - (oy + (p[1] - miny) * s)) for p in poly]
        col = (int(min(1.0, c[0]) * 255), int(min(1.0, c[1]) * 255), int(min(1.0, c[2]) * 255), 255)
        for i in range(1, len(pts) - 1):
            (x0, y0), (x1, y1), (x2, y2) = pts[0], pts[i], pts[i + 1]
            xa, xb = max(int(min(x0, x1, x2)), 0), min(int(max(x0, x1, x2)) + 1, size - 1)
            ya, yb = max(int(min(y0, y1, y2)), 0), min(int(max(y0, y1, y2)) + 1, size - 1)
            if xb < xa or yb < ya:
                continue
            area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
            if abs(area) < 1e-9:
                img[ya:yb + 1, xa:xb + 1] = col
                continue
            X, Y = np.meshgrid(np.arange(xa, xb + 1) + 0.5, np.arange(ya, yb + 1) + 0.5)
            w0 = ((x1 - X) * (y2 - Y) - (x2 - X) * (y1 - Y)) / area
            w1 = ((x2 - X) * (y0 - Y) - (x0 - X) * (y2 - Y)) / area
            m = (w0 >= -0.02) & (w1 >= -0.02) & (w0 + w1 <= 1.02)
            img[ya:yb + 1, xa:xb + 1][m] = col
    raw = b"".join(b"\x00" + img[y].tobytes() for y in range(size))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    with open(png_path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))
    return True
