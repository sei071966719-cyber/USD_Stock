# -*- coding: utf-8 -*-
"""Autodesk Standard Surface（Arnold aiStandardSurface / Maya standardSurface / 3ds Max の Arnold・Physical など）
と共通言語 v2（OpenPBR）の、v1 の 19 項目に入っていなかったパラメータの対応。

出典: MaterialX 公式の変換グラフ（2026-12-16 確認、main ブランチ）
  https://raw.githubusercontent.com/AcademySoftwareFoundation/MaterialX/main/libraries/bxdf/translation/standard_surface_to_open_pbr.mtlx
  https://raw.githubusercontent.com/AcademySoftwareFoundation/MaterialX/main/libraries/bxdf/translation/open_pbr_to_standard_surface.mtlx
  - subsurface_radius(OpenPBR, float)        ← subsurface_scale(std, float)        そのまま
  - subsurface_radius_scale(OpenPBR, color3) ← subsurface_radius(std, color3)      そのまま（名前が交差している）
  - thin_film_thickness(OpenPBR)             ← thin_film_thickness(std) × 0.001   （std は nm、OpenPBR は µm）
  - thin_film_weight(OpenPBR)                ← std の thin_film_thickness > 0 なら 1、でなければ 0
    逆: std thin_film_thickness ← OpenPBR thin_film_weight > 0 なら thickness × 1000、でなければ 0
  - specular_anisotropy / coat_anisotropy / coat_IOR / thin_film_IOR / transmission_depth / transmission_scatter(_anisotropy)
    / transmission_dispersion(→ dispersion_scale) / thin_walled は、そのまま
  - coat_darkening は std に対応するものが無い（変換グラフは coat_affect_roughness を流用・逆は定数 1）→ ここでは扱わない
  - sheen_roughness ↔ fuzz_roughness は変換グラフでは目分量のべき乗（0.4 / 2.5）。v1 から名前の読み替えだけで
    往復している（どのホストも同じ扱いなので往復は一致する）ため、v4.0 では変えない（docs/PROGRESS.md に記録）
長さ（subsurface_scale・transmission_depth）は std ではシーン単位、共通言語では cm（units.LENGTH_UNIT）。
"""
from . import units

# (v2 の名前, std の名前（snake_case）, 変換)  変換: None / "length" / "film"
STD_EXTRA = (
    ("subsurface_weight", "subsurface", None),
    ("subsurface_color", "subsurface_color", None),
    ("subsurface_radius", "subsurface_scale", "length"),
    ("subsurface_radius_scale", "subsurface_radius", None),
    ("subsurface_scatter_anisotropy", "subsurface_anisotropy", None),
    ("specular_roughness_anisotropy", "specular_anisotropy", None),
    ("coat_ior", "coat_IOR", None),
    ("coat_roughness_anisotropy", "coat_anisotropy", None),
    ("transmission_depth", "transmission_depth", "length"),
    ("transmission_scatter", "transmission_scatter", None),
    ("transmission_scatter_anisotropy", "transmission_scatter_anisotropy", None),
    ("transmission_dispersion_scale", "transmission_dispersion", None),
    ("thin_film_thickness", "thin_film_thickness", "film"),
    ("thin_film_ior", "thin_film_IOR", None),
    ("geometry_thin_walled", "thin_walled", None),
)
NM_PER_UM = 1000.0       # 上の変換グラフの 0.001 / 1000


def camel(std_name):
    """snake_case → Maya の属性名（subsurface_scale → subsurfaceScale、coat_IOR → coatIOR）"""
    a, *rest = std_name.split("_")
    return a + "".join(r[:1].upper() + r[1:] for r in rest)


def std_to_v2(std_name, v, scene_mpu):
    """std の値 → v2 の値（v2 の名前と組で返す）"""
    for v2, s, conv in STD_EXTRA:
        if s == std_name:
            return v2, _conv_in(conv, v, scene_mpu)
    raise KeyError(std_name)


def _conv_in(conv, v, mpu):
    if conv == "length":
        return units.to_canonical_length(v, mpu)
    if conv == "film":
        return float(v) / NM_PER_UM
    return v


def _conv_out(conv, v, mpu):
    if conv == "length":
        return units.from_canonical_length(v, mpu)
    if conv == "film":
        return float(v) * NM_PER_UM
    return v


def read_std(get, scene_mpu):
    """std の値を読む関数 get(std_name) -> (value, tex) / None から、v2 のパラメータ dict を作る。
    既定値と同じものも書く（ホストの既定と OpenPBR の既定が違うことがあるので、読めたものは明示する）"""
    out = {}
    for v2, s, conv in STD_EXTRA:
        r = get(s)
        if r is None:
            continue
        v, tex = r
        P = {}
        if v is not None:
            P["value"] = _conv_in(conv, v, scene_mpu)
        if tex:
            P["tex"] = tex
        if P:
            out[v2] = P
    th = (out.get("thin_film_thickness") or {}).get("value")
    if th is not None:
        out["thin_film_weight"] = {"value": 1.0 if float(th) > 0 else 0.0}
    return out


def write_std(extra, scene_mpu):
    """v2 のパラメータ（v1 の写しの "_v2_only" か v2 の cm）→ [(std_name, value, tex)]。書かれているものだけ"""
    out = []
    tfw = (extra.get("thin_film_weight") or {}).get("value")
    for v2, s, conv in STD_EXTRA:
        P = extra.get(v2)
        if not isinstance(P, dict):
            if v2 == "thin_film_thickness" and tfw is not None:
                # 厚みが書かれていない: 薄膜が効いていれば OpenPBR の既定の厚み、効いていなければ 0（std の「なし」）
                from .schema import DEFAULT
                out.append((s, _conv_out(conv, DEFAULT[v2], scene_mpu) if float(tfw) > 0 else 0.0, None))
            continue
        v = P.get("value")
        if v2 == "thin_film_thickness" and tfw is not None and float(tfw) <= 0:
            v = 0.0
        elif v is not None:
            v = _conv_out(conv, v, scene_mpu)
        out.append((s, v, P.get("tex")))
    return out
