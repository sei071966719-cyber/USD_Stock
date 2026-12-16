# -*- coding: utf-8 -*-
"""共通言語 v2（意味層・単位）の単体テスト。pxr / DCC 無しで動く:  python tests/test_matlang_schema.py"""
import copy
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from stock_paste_usd.matlang import schema, units  # noqa: E402

T = {"file": "C:/tex/skin_col.png", "cs": "srgb_texture", "ch": "rgb"}

# v3.x の host_maya が作っていた形（実データの形に合わせた見本）
V1 = {
    "name": "skin",
    "model": "standard",
    "base_color": {"value": [0.8, 0.6, 0.5], "tex": dict(T)},
    "metalness": {"value": 0.0},
    "specular_roughness": {"value": 0.45},
    "sheen_weight": {"value": 0.2},
    "sheen_color": {"value": [1.0, 0.9, 0.9]},
    "coat_weight": {"value": 0.5},
    "emission_weight": {"value": 0.25},
    "emission_color": {"value": [1.0, 0.5, 0.0]},
    "opacity": {"value": 1.0},
    "normal": {"tex": {"file": "C:/tex/n.png", "cs": "raw"}, "strength": 1.0, "flip_y": False},
    "bump": {"tex": {"file": "C:/tex/b.png", "cs": "raw"}, "depth": 0.1},
    "native": {"app": "maya", "type": "aiStandardSurface", "attrs": {"base": 1.0}},
}


def test_upgrade_renames_and_units():
    v2 = schema.upgrade(V1)
    assert v2["schema"] == 2
    assert v2["units"] == {"length": "cm", "thin_film": "um", "luminance": "nit"}
    assert v2["base_metalness"] == {"value": 0.0}
    assert v2["fuzz_weight"] == {"value": 0.2}
    assert v2["geometry_opacity"] == {"value": 1.0}
    assert v2["geometry_normal"]["tex"]["file"] == "C:/tex/n.png"
    assert "metalness" not in v2 and "sheen_weight" not in v2 and "normal" not in v2
    # 発光: 0.25 × 1000 nits
    assert abs(v2["emission_luminance"]["value"] - 250.0) < 1e-9
    assert "emission_weight" not in v2
    # 通過するもの
    assert v2["bump"]["depth"] == 0.1 and v2["native"]["app"] == "maya" and v2["model"] == "standard"
    assert schema.validate(v2) == [], schema.validate(v2)


def test_v1_implied_defaults_are_kept():
    v2 = schema.upgrade(V1)
    # fuzz が効いているので v1 の既定 0.3 を明示、coat が効いているので coat_ior 1.5 を明示
    assert v2["fuzz_roughness"] == {"value": 0.3}
    assert v2["coat_ior"] == {"value": 1.5}
    # 効いていなければ書かない（OpenPBR の既定値に任せる）
    plain = schema.upgrade({"name": "p", "base_color": {"value": [1, 0, 0]}})
    assert "fuzz_roughness" not in plain and "coat_ior" not in plain


def test_upgrade_does_not_mutate_and_is_idempotent():
    src = copy.deepcopy(V1)
    a = schema.upgrade(src)
    assert src == V1
    b = schema.upgrade(a)
    assert a == b


def test_round_trip_v1_v2_v1():
    back = schema.to_v1(schema.upgrade(V1))
    # v1 で意味のあるものはすべて元どおり（v1 には無かった implied の値は _v2_only へ）
    for k, v in V1.items():
        assert back[k] == v, (k, back.get(k), v)
    # fuzz_roughness は v1 の sheen_roughness に戻る（v1 の既定値 0.3 と同じ値が明示されるだけ）
    assert back["sheen_roughness"] == {"value": 0.3}
    assert back["_v2_only"] == {"coat_ior": {"value": 1.5}}


def test_v2_only_params_survive_in_v1_view():
    v2 = schema.upgrade({"name": "wax"})
    schema.set_value(v2, "subsurface_weight", 1.0)
    schema.set_value(v2, "subsurface_radius_scale", 0.5)
    v1 = schema.to_v1(v2)
    assert "subsurface_weight" not in v1
    assert v1["_v2_only"]["subsurface_radius_scale"]["value"] == [0.5, 0.5, 0.5]


def test_textured_emission_gets_reference_luminance():
    v2 = schema.upgrade({"name": "screen", "emission_weight": {"tex": dict(T)}})
    assert v2["emission_luminance"]["value"] == units.DISPLAY_NITS_PER_UNIT
    assert v2["emission_luminance"]["tex"]["file"] == T["file"]


def test_lengths_in_canonical_cm():
    cm = schema.upgrade({"name": "skin"})
    schema.set_length(cm, "subsurface_radius", 0.5, scene_mpu=0.01)      # Maya（cm）で 0.5
    assert abs(schema.value(cm, "subsurface_radius") - 0.5) < 1e-12
    assert abs(schema.get_length(cm, "subsurface_radius", scene_mpu=1.0) - 0.005) < 1e-12   # Blender（m）
    schema.set_length(cm, "transmission_depth", 0.02, scene_mpu=1.0)     # Blender で 2cm
    assert abs(schema.value(cm, "transmission_depth") - 2.0) < 1e-12
    assert abs(units.length_scale("in", "cm") - 2.54) < 1e-12


def test_validate_reports_problems():
    bad = {"schema": 2, "units": dict(units.UNITS), "base_color": {"value": [1, 2]}, "specular_roughness": {"value": 2},
           "metalness": {"value": 0}, "subsurface_scatter_anisotropy": {"value": -0.5}}
    msgs = schema.validate(bad)
    assert any("base_color" in m for m in msgs)
    assert any("specular_roughness" in m for m in msgs)
    assert any("metalness" in m for m in msgs)
    assert not any("subsurface_scatter_anisotropy" in m for m in msgs)


def test_for_host_and_from_host():
    class V1Host:
        pass

    class V2Host:
        MATLANG = 2

    v2 = schema.upgrade(V1)
    assert "metalness" in schema.for_host(v2, V1Host) and "schema" not in schema.for_host(v2, V1Host)
    assert "base_metalness" in schema.for_host(v2, V2Host)
    # v1 ホストが返した物は v1 として扱う
    assert schema.from_host(schema.for_host(v2, V1Host), V1Host)["emission_luminance"]["value"] == 250.0


def test_params_match_openpbr_count_and_json_safe():
    groups = {}
    for n in schema.NAMES:
        g = n.split("_")[0] if not n.startswith("thin_film") else "thin_film"
        groups[g] = groups.get(g, 0) + 1
    # OpenPBR 1.1.2 の表: base 4 / specular 5 / transmission 7 / subsurface 5 / coat 6 / fuzz 3 / thin_film 3 /
    # emission 2 / geometry（値を持つもの）2
    assert groups == {"base": 4, "specular": 5, "transmission": 7, "subsurface": 5, "coat": 6, "fuzz": 3,
                      "thin_film": 3, "emission": 2, "geometry": 2}, groups
    assert len(schema.PARAMS) == len(set(schema.NAMES)) == 37
    json.dumps(schema.upgrade(V1))


if __name__ == "__main__":
    n = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            n += 1
            print("ok", name)
    print("%d tests passed" % n)
