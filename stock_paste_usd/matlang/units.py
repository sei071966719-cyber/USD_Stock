# -*- coding: utf-8 -*-
"""共通言語 v2 の単位と、単位どうしの換算。

ここにある数値はすべて「出典」か「実測記録」が付いたものだけにする（CLAUDE.md のルール）。
まだ実測していない仮の値は PROVISIONAL に名前を入れて、使うときに警告できるようにしておく。
"""

# ---------------------------------------------------------------------------------------------
# 共通言語の基準単位（OpenPBR Surface 1.1.2 の既定単位に合わせる）
#   出典: https://academysoftwarefoundation.github.io/OpenPBR/  （2026-12-16 確認, spec 1.1.2 / 2026-10-28）
#   - subsurface_radius, transmission_depth : 既定単位 cm
#   - thin_film_thickness                   : µm
#   - emission_luminance                    : cd/m²（nits）
#   - subsurface_radius × subsurface_radius_scale = チャンネルごとの平均自由行程（MFP）
# ---------------------------------------------------------------------------------------------
import json as _json
import os as _os

# 定義の元は schema_v2.json（Python と C# で同じ値を使う）
with open(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "schema_v2.json"), encoding="utf-8") as _f:
    DEF = _json.load(_f)

UNITS = dict(DEF["units"])
LENGTH_UNIT = UNITS["length"]
THIN_FILM_UNIT = UNITS["thin_film"]
LUMINANCE_UNIT = UNITS["luminance"]

# 長さを持つパラメータ（ストック時に cm へ、ペースト時にシーン単位へ）
LENGTH_PARAMS = tuple(DEF["length_params"])

# ---------------------------------------------------------------------------------------------
# 発光の基準露出
#   v1 の emission_weight（× emission_color）は「単位なし・画素値に直結」の量だった
#   （Arnold standard_surface / Blender Strength / V-Ray 自己照明 と同じ考え方）。
#   v2 の emission_luminance（nits）との橋渡しに「単位なしの 1.0 が何 nits か」を 1 つ決める。
#   = 1000 nits。出典: Arnold Core 7.3.4.0 リリースノート（2024-08-29）
#     https://help.autodesk.com/cloudhelp/ENU/AR-Core/files/ac-release-notes/ac-rn-7x/arnold_core_7340_html.html
#     「options.nits_per_unit（既定 1000）で emission_luminance を割って Arnold の単位にする。
#       既定の上限 1000 nits が Standard Surface の emission 1 と同じ明るさになるように」
#   v3.x の host_maya / host_max もすでに 1000 で換算していた（OPBR_EMISSION_SCALE）ので互換。
#   各レンダラー（Cycles / Unreal / Unity）がこの基準で本当に同じ明るさになるかは P3 で実測する。
# ---------------------------------------------------------------------------------------------
DISPLAY_NITS_PER_UNIT = float(DEF["display_nits_per_unit"])

# ---------------------------------------------------------------------------------------------
# 発光の実測（P3、2026-12-16）。正投影のカメラで発光平面を正面から撮り、画素値（リニア）を測った。
#   シーン: _test\calib\emit_maya.ma（make_emit_maya.py）、測定: _test\tools\measure_emit.py、
#   記録: _test\matrix\units_emission.md
#   - Maya 2026 Arnold: aiStandardSurface emission 1.0 → 1.000 / 0.5 → 0.500、
#                       openPBRSurface emissionLuminance 500 → 0.500（= 1000 nits が 1.0。上の基準どおり）
#   - Blender 5.2 Cycles（貼り付け後）: Strength 1.0 → 0.999 / 0.5 → 0.500（基準どおり）
#   - 3ds Max 2026 Arnold（貼り付け後）: ai_standard_surface 1.0 → 1.000 / 0.5 → 0.500（基準どおり）
#   - 3ds Max 2026 OpenPBR_Material を Arnold で: weight 1 × luminance 1000 → 2.094、100 → 0.209、500 → 1.048、2000 → 4.20
#     （線形。画素値 1.0 = 477.7 nits。Maya の openPBRSurface とは違う。原因は不明 → 実測値で合わせる）
# ---------------------------------------------------------------------------------------------
MAX_OPENPBR_ARNOLD_NITS_PER_UNIT = 1000.0 / 2.0935

# まだ実測で確かめていない値の名前（P3 で実測したら消す）
PROVISIONAL = set()

_METERS = {"mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0, "in": 0.0254, "ft": 0.3048, "yd": 0.9144, "um": 1e-6,
           "nm": 1e-9}


def length_scale(src, dst):
    """長さの単位 src → dst の倍率。src / dst は単位名か、1 単位あたりのメートル数（USD の metersPerUnit）"""
    a = _METERS[src] if isinstance(src, str) else float(src)
    b = _METERS[dst] if isinstance(dst, str) else float(dst)
    if a <= 0 or b <= 0:
        raise ValueError("長さの単位が不正です: %r → %r" % (src, dst))
    return a / b


def to_canonical_length(value, scene_mpu):
    """シーン単位（metersPerUnit）の長さ → 共通言語の cm"""
    return _scale(value, length_scale(scene_mpu, LENGTH_UNIT))


def from_canonical_length(value, scene_mpu):
    """共通言語の cm → シーン単位（metersPerUnit）の長さ"""
    return _scale(value, length_scale(LENGTH_UNIT, scene_mpu))


def weight_to_luminance(weight):
    """v1 / 単位なしの発光の強さ → nits"""
    return float(weight) * DISPLAY_NITS_PER_UNIT


def luminance_to_weight(nits):
    """nits → v1 / 単位なしの発光の強さ"""
    return float(nits) / DISPLAY_NITS_PER_UNIT


def _scale(value, k):
    if isinstance(value, (list, tuple)):
        return [float(x) * k for x in value]
    return float(value) * k
