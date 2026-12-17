# -*- coding: utf-8 -*-
"""共通言語 v2 ── 意味層（OpenPBR Surface 1.1.2 準拠）。

マテリアル 1 つ = dict（以下 cm）。形は v1 と同じ流儀:

    cm = {
      "schema": 2,
      "name": "skin",
      "units": {"length": "cm", "thin_film": "um", "luminance": "nit"},
      "base_color": {"value": [0.8, 0.6, 0.5], "tex": {...}},   # パラメータ = {"value"} か {"tex"} かその両方
      "subsurface_weight": {"value": 1.0},
      "geometry_normal": {"tex": {...}, "strength": 1.0, "flip_y": False},
      "bump": {"tex": {...}, "depth": 0.1},              # spu 拡張（OpenPBR の外）
      "displacement": {"tex": {...}, "scale": 1.0},      # spu 拡張（OpenPBR の外）
      "native": {...},                                   # 母語層（そのソフトの原文）
      ...その他（model / render_target / source_type など）はそのまま通す
    }

v1（v3.x まで）との違いは upgrade() / to_v1() の 2 関数に閉じ込める。
各ホストは「v2 を読める」と宣言（host.MATLANG = 2）するまで、to_v1() で作った v1 の写しを受け取る。
"""
import copy

from . import units

SCHEMA_VERSION = 2

# (名前, 種類, 既定値)   種類: f = 数値 / c = 色(3) / b = 真偽
# 出典: OpenPBR Surface 1.1.2 のパラメータ表（https://academysoftwarefoundation.github.io/OpenPBR/ 2026-12-16 確認）
PARAMS = [
    # base
    ("base_weight", "f", 1.0), ("base_color", "c", (0.8, 0.8, 0.8)), ("base_metalness", "f", 0.0),
    ("base_diffuse_roughness", "f", 0.0),
    # specular
    ("specular_weight", "f", 1.0), ("specular_color", "c", (1.0, 1.0, 1.0)), ("specular_roughness", "f", 0.3),
    ("specular_roughness_anisotropy", "f", 0.0), ("specular_ior", "f", 1.5),
    # transmission
    ("transmission_weight", "f", 0.0), ("transmission_color", "c", (1.0, 1.0, 1.0)), ("transmission_depth", "f", 0.0),
    ("transmission_scatter", "c", (0.0, 0.0, 0.0)), ("transmission_scatter_anisotropy", "f", 0.0),
    ("transmission_dispersion_scale", "f", 0.0), ("transmission_dispersion_abbe_number", "f", 20.0),
    # subsurface
    ("subsurface_weight", "f", 0.0), ("subsurface_color", "c", (0.8, 0.8, 0.8)), ("subsurface_radius", "f", 1.0),
    ("subsurface_radius_scale", "c", (1.0, 0.5, 0.25)), ("subsurface_scatter_anisotropy", "f", 0.0),
    # coat
    ("coat_weight", "f", 0.0), ("coat_color", "c", (1.0, 1.0, 1.0)), ("coat_roughness", "f", 0.0),
    ("coat_roughness_anisotropy", "f", 0.0), ("coat_ior", "f", 1.6), ("coat_darkening", "f", 1.0),
    # fuzz
    ("fuzz_weight", "f", 0.0), ("fuzz_color", "c", (1.0, 1.0, 1.0)), ("fuzz_roughness", "f", 0.5),
    # thin film
    ("thin_film_weight", "f", 0.0), ("thin_film_thickness", "f", 0.5), ("thin_film_ior", "f", 1.4),
    # emission
    ("emission_luminance", "f", 0.0), ("emission_color", "c", (1.0, 1.0, 1.0)),
    # geometry
    ("geometry_opacity", "f", 1.0), ("geometry_thin_walled", "b", False),
]
KIND = {n: k for n, k, _ in PARAMS}
DEFAULT = {n: d for n, _, d in PARAMS}
COLOR_PARAMS = [n for n, k, _ in PARAMS if k == "c"]
NAMES = [n for n, _, _ in PARAMS]

# 値ではなく「繋ぎ方」を持つ枠（パラメータ表の外）
GEOMETRY_SLOTS = ("geometry_normal", "geometry_coat_normal", "geometry_tangent", "bump", "displacement")

# ---------------------------------------------------------------------------------------------
# v1 ↔ v2
# ---------------------------------------------------------------------------------------------
# v1 の名前 → v2 の名前（値の意味は同じ）
V1_RENAME = {
    "metalness": "base_metalness",
    "diffuse_roughness": "base_diffuse_roughness",
    "sheen_weight": "fuzz_weight", "sheen_color": "fuzz_color", "sheen_roughness": "fuzz_roughness",
    "opacity": "geometry_opacity",
    "normal": "geometry_normal",
}
V2_RENAME = {v: k for k, v in V1_RENAME.items()}

# v1 のパラメータ名（usdkit.PARAMS v3.x と同じ並び）
V1_NAMES = ("base_weight", "base_color", "metalness", "diffuse_roughness", "specular_weight", "specular_color",
            "specular_roughness", "specular_ior", "transmission_weight", "transmission_color", "coat_weight",
            "coat_color", "coat_roughness", "sheen_weight", "sheen_color", "sheen_roughness", "emission_weight",
            "emission_color", "opacity")

# v1 では「書かれていなければこの値」だったが、v2 では既定値が変わったもの。
# v1 → v2 で、そのローブが効いているときだけ明示的に書いて意味を保つ。
#   sheen_roughness : v1 既定 0.3（usdkit.PARAMS v3.x） / OpenPBR fuzz_roughness 既定 0.5
#   coat_ior        : v1 には無く、各ホストは Standard Surface の既定 1.5 で組んでいた / OpenPBR 既定 1.6
_V1_IMPLIED = {"fuzz_roughness": ("fuzz_weight", 0.3), "coat_ior": ("coat_weight", 1.5)}


def version(cm):
    if not isinstance(cm, dict):
        return 0
    v = cm.get("schema")
    if isinstance(v, int):
        return v
    return 1


def _weight_on(cm, name):
    P = cm.get(name)
    if not isinstance(P, dict):
        return False
    if P.get("tex"):
        return True
    v = P.get("value")
    try:
        return float(v) > 0.0
    except (TypeError, ValueError):
        return False


def upgrade(cm):
    """どの版の共通マテリアルでも v2 にした新しい dict を返す（元の dict は変えない）。何度呼んでも同じ結果"""
    if not isinstance(cm, dict):
        return cm
    if version(cm) >= SCHEMA_VERSION:
        out = copy.deepcopy(cm)
        out.setdefault("units", dict(units.UNITS))
        return out
    out = {}
    for k, v in cm.items():
        if k in ("emission_weight", "_v2_only"):
            continue
        out[V1_RENAME.get(k, k)] = copy.deepcopy(v)
    # to_v1 で退避した v2 だけの値を戻す（ホストが読み書きしたものが優先）
    for k, v in (cm.get("_v2_only") or {}).items():
        out.setdefault(k, copy.deepcopy(v))

    # 発光: 単位なしの強さ → nits（1.0 = 1000 nits。units.DISPLAY_NITS_PER_UNIT の出典参照）
    ew = cm.get("emission_weight")
    if isinstance(ew, dict):
        P = copy.deepcopy(ew)
        if "value" in P and P["value"] is not None:
            P["value"] = units.weight_to_luminance(P["value"])
        elif P.get("tex"):
            P["value"] = units.weight_to_luminance(1.0)     # テクスチャの値 × 1000 nits
        out["emission_luminance"] = P

    for name, (lobe, v1_default) in _V1_IMPLIED.items():
        if name not in out and _weight_on(out, lobe):
            out[name] = {"value": v1_default}

    out["schema"] = SCHEMA_VERSION
    out["units"] = dict(units.UNITS)
    return out


def to_v1(cm):
    """v2 → v1 の写し（まだ v2 に対応していないホスト用）。v1 に無いパラメータは "_v2_only" に退避して残す"""
    if not isinstance(cm, dict) or version(cm) < 2:
        return copy.deepcopy(cm)
    out, extra = {}, {}
    for k, v in cm.items():
        if k in ("schema", "units"):
            continue
        if k == "emission_luminance":
            P = copy.deepcopy(v)
            if isinstance(P, dict) and P.get("value") is not None:
                P["value"] = units.luminance_to_weight(P["value"])
            out["emission_weight"] = P
            continue
        if k in KIND and k not in V2_RENAME and k not in V1_NAMES:
            extra[k] = copy.deepcopy(v)
            continue
        out[V2_RENAME.get(k, k)] = copy.deepcopy(v)
    if extra:
        out["_v2_only"] = extra
    return out


def extras(cm):
    """v1 の 19 項目に無い v2 のパラメータ。v1 の写し（"_v2_only"）でも v2 の cm でも同じように取り出す"""
    if not isinstance(cm, dict):
        return {}
    if version(cm) >= 2:
        return {k: v for k, v in cm.items() if k in KIND and k not in V2_RENAME and k not in V1_NAMES}
    return dict(cm.get("_v2_only") or {})


def for_host(cm, host_module):
    """ホストが読める版に合わせて渡す"""
    if getattr(host_module, "MATLANG", 1) >= 2:
        return upgrade(cm)
    return to_v1(upgrade(cm))


def from_host(cm, host_module):
    """ホストが返したマテリアルを v2 にする（v1 ホストなら v1 として扱う）"""
    if isinstance(cm, dict) and getattr(host_module, "MATLANG", 1) < 2:
        cm = dict(cm)
        cm.pop("schema", None)
    return upgrade(cm)


# ---------------------------------------------------------------------------------------------
# 読み書きの小道具
# ---------------------------------------------------------------------------------------------
def value(cm, name, default=None):
    """パラメータの定数値（無ければ OpenPBR の既定値）"""
    P = cm.get(name) if isinstance(cm, dict) else None
    if isinstance(P, dict) and P.get("value") is not None:
        return P["value"]
    return DEFAULT.get(name, default) if default is None else default


def texture(cm, name):
    P = cm.get(name) if isinstance(cm, dict) else None
    return P.get("tex") if isinstance(P, dict) else None


def set_value(cm, name, v):
    if name not in KIND:
        raise KeyError("共通言語 v2 に無いパラメータです: %s" % name)
    P = cm.setdefault(name, {})
    k = KIND[name]
    if k == "c":
        v = [float(x) for x in (v if isinstance(v, (list, tuple)) else (v, v, v))][:3]
    elif k == "b":
        v = bool(v)
    else:
        v = float(v)
    P["value"] = v
    return P


def set_length(cm, name, v, scene_mpu):
    """長さ系パラメータをシーン単位の値から入れる（中では cm で持つ）"""
    if name not in units.LENGTH_PARAMS:
        raise KeyError("長さのパラメータではありません: %s" % name)
    return set_value(cm, name, units.to_canonical_length(v, scene_mpu))


def get_length(cm, name, scene_mpu):
    """長さ系パラメータをシーン単位で取り出す"""
    return units.from_canonical_length(value(cm, name), scene_mpu)


def validate(cm):
    """おかしなところを日本語の文で返す（空なら問題なし）。値の範囲は OpenPBR の物理的な範囲で見る"""
    msgs = []
    if version(cm) != SCHEMA_VERSION:
        msgs.append("schema が %r です（v2 ではありません）" % cm.get("schema"))
    u = cm.get("units") or {}
    for k, want in units.UNITS.items():
        if u.get(k) != want:
            msgs.append("単位 %s が %r です（%s のはず）" % (k, u.get(k), want))
    for k, P in cm.items():
        if k in V1_RENAME or k == "emission_weight":
            msgs.append("v1 の名前が残っています: %s" % k)
        if k not in KIND:
            continue
        if not isinstance(P, dict):
            msgs.append("%s が dict ではありません" % k)
            continue
        v = P.get("value")
        if v is None:
            continue
        kind = KIND[k]
        if kind == "c":
            if not (isinstance(v, (list, tuple)) and len(v) == 3):
                msgs.append("%s は 3 要素の色のはずです: %r" % (k, v))
                continue
            if min(v) < 0:
                msgs.append("%s に負の値があります: %r" % (k, v))
        elif kind == "f":
            try:
                fv = float(v)
            except (TypeError, ValueError):
                msgs.append("%s が数値ではありません: %r" % (k, v))
                continue
            lo, hi = _RANGE.get(k, (0.0, 1.0))
            if (lo is not None and fv < lo) or (hi is not None and fv > hi):
                msgs.append("%s = %g が範囲外です（%s〜%s）" % (k, fv, lo, hi))
    return msgs


# 物理的な範囲（OpenPBR の表の range 列。None = 上限/下限なし）。表に無いものは [0, 1]
_RANGE = {
    "specular_weight": (0.0, None), "specular_ior": (0.0, None), "coat_ior": (0.0, None), "thin_film_ior": (0.0, None),
    "subsurface_radius": (0.0, None), "transmission_depth": (0.0, None), "thin_film_thickness": (0.0, None),
    "transmission_dispersion_abbe_number": (0.0, None), "emission_luminance": (0.0, None),
    "subsurface_scatter_anisotropy": (-1.0, 1.0), "transmission_scatter_anisotropy": (-1.0, 1.0),
}
