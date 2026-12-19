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


def test_v2_only_comes_back_through_v1_view():
    v2 = schema.upgrade({"name": "wax"})
    schema.set_value(v2, "subsurface_weight", 0.7)
    back = schema.upgrade(schema.to_v1(v2))
    assert back["subsurface_weight"] == {"value": 0.7} and "_v2_only" not in back
    assert schema.extras(v2) == schema.extras(schema.to_v1(v2)) == {"subsurface_weight": {"value": 0.7}}


def test_dict_std_matches_materialx_translation():
    from stock_paste_usd.matlang import dict_std
    vals = {"subsurface": 1.0, "subsurface_radius": [1.0, 0.4, 0.2], "subsurface_scale": 0.5,
            "thin_film_thickness": 400.0, "coat_IOR": 1.5, "thin_walled": True}
    v2 = dict_std.read_std(lambda s: (vals[s], None) if s in vals else None, scene_mpu=0.01)   # Maya（cm）
    assert v2["subsurface_radius"] == {"value": 0.5}                    # std の scale → OpenPBR の radius（cm）
    assert v2["subsurface_radius_scale"] == {"value": [1.0, 0.4, 0.2]}  # std の radius（色） → radius_scale
    assert abs(v2["thin_film_thickness"]["value"] - 0.4) < 1e-12        # nm → µm（× 0.001）
    assert v2["thin_film_weight"] == {"value": 1.0}
    # Blender（m）なら 0.5m = 50cm
    assert abs(dict_std.read_std(lambda s: (vals[s], None) if s in vals else None, 1.0)["subsurface_radius"]["value"]
               - 50.0) < 1e-9
    back = {s: v for s, v, _ in dict_std.write_std(v2, 0.01)}
    for k, v in vals.items():
        assert back[k] == v or abs(float(back[k]) - float(v)) < 1e-9, (k, back[k], v)
    # 薄膜が効いていない → 厚み 0、効いていて厚みが無い → OpenPBR 既定 0.5µm = 500nm
    assert dict(((s, v) for s, v, _ in dict_std.write_std({"thin_film_weight": {"value": 0.0},
                                                            "thin_film_thickness": {"value": 0.3}}, 0.01)))[
        "thin_film_thickness"] == 0.0
    assert dict(((s, v) for s, v, _ in dict_std.write_std({"thin_film_weight": {"value": 1.0}}, 0.01)))[
        "thin_film_thickness"] == 500.0
    assert dict_std.camel("coat_IOR") == "coatIOR" and dict_std.camel("subsurface_scale") == "subsurfaceScale"


def test_graph_evaluate_and_simplify():
    from stock_paste_usd.matlang import graph as G
    img = G.image({"file": "a.png", "ch": "rgb"})
    # 反転・チャンネルの取り出しは画像 1 枚に畳める
    s = G.simplify({"type": "extract", "index": 1, "in": {"type": "invert", "in": img}})
    assert s["type"] == "image" and s["tex"]["invert"] is True and s["tex"]["ch"] == "g"
    assert img["tex"].get("invert") is None          # 元は変えない
    lay2 = G.simplify({"type": "spu:layer", "layers": [{"in": img}, {"in": img, "mode": "multiply"}]})
    assert lay2["type"] == "multiply" and lay2["in1"]["type"] == "image"      # 同じ意味の形にそろえる
    assert G.is_trivial(s) and not G.is_trivial({"type": "spu:ramp", "keys": [[0, 0]]})
    ramp = {"type": "spu:ramp", "in": {"type": "texcoord", "index": 0}, "interp": "linear",
            "keys": [[0.0, [1, 0, 0]], [1.0, [0, 0, 1]]]}
    assert G.evaluate(ramp, uv=(0.25, 0)) == [0.75, 0.0, 0.25]
    assert G.evaluate(dict(ramp, interp="constant"), uv=(0.6, 0)) == [1.0, 0.0, 0.0]
    lay = {"type": "spu:layer", "layers": [{"in": [0.5, 0.5, 0.5]}, {"in": [0.5, 1, 0], "mode": "multiply", "alpha": 1.0}]}
    assert G.evaluate(lay) == [0.25, 0.5, 0.0]
    hsv = G.evaluate({"type": "hsvadjust", "in": [1, 0, 0], "amount": [1.0 / 3, 1.0, 0.5]})
    assert all(abs(a - b) < 1e-9 for a, b in zip(hsv, [0.0, 0.5, 0.0]))      # 赤を 120° → 緑、明るさ半分
    # space: その色空間で計算して戻す（ここでは 2 倍の空間 → 値を 2 倍 → 計算 → 半分）
    conv = lambda c, s, d: [x * 2 for x in c] if d == "x2" else [x / 2 for x in c]  # noqa: E731
    hv = G.evaluate({"type": "hsvadjust", "in": [0.25, 0.25, 0.25], "amount": [0, 1, 1], "space": "x2"}, convert=conv)
    assert hv == [0.25, 0.25, 0.25]
    cl = G.evaluate({"type": "clamp", "in": [0.75, 0.75, 0.75], "space": "x2"}, convert=conv)
    assert cl == [0.5, 0.5, 0.5]          # 1.5 で切られて 1.0 → 戻して 0.5
    assert G.validate(ramp) == [] and G.validate({"type": "spu:ramp", "keys": [[2.0, 0]]})
    assert G.has_untranslatable({"type": "mix", "fg": {"type": "spu:bake"}, "bg": 0, "mix": 0.5})
    images = list(G.iter_images({"type": "spu:layer", "layers": [{"in": img}, {"in": img, "alpha": img}]}))
    assert len(images) == 3


def test_graph_color_constants_are_converted():
    from stock_paste_usd.matlang import graph as G
    n = {"type": "spu:layer", "layers": [{"in": [1, 1, 1]}, {"in": {"type": "spu:ramp", "keys": [[0, [1, 0, 0]]],
                                                                       "in": {"type": "texcoord"}}, "mode": "multiply"}]}
    G.convert_colors(n, lambda c: [x * 2 for x in c])
    assert n["layers"][0]["in"] == [2, 2, 2] and n["layers"][1]["in"]["keys"][0][1] == [2, 0, 0]
    m = {"type": "multiply", "in1": {"type": "constant", "value": [1, 1, 1]}, "in2": [0.5, 0.5, 0.5]}
    G.convert_colors(m, lambda c: [x * 2 for x in c])
    assert m["in1"]["value"] == [2, 2, 2] and m["in2"] == [0.5, 0.5, 0.5]     # ゲインは変換しない


def test_v2_v1_v2_keeps_omitted_defaults():
    """Codex 通し点検 1219 No.5: v2 で省略した coat_ior（1.6）・fuzz_roughness（0.5）が v1 を通ると 1.5・0.3 になっていた"""
    from stock_paste_usd.matlang import schema as S
    v2 = {"schema": 2, "coat_weight": {"value": 1.0}, "fuzz_weight": {"value": 1.0}}
    b = S.upgrade(S.to_v1(v2))
    assert b["coat_ior"]["value"] == 1.6 and b["fuzz_roughness"]["value"] == 0.5, b
    old = S.upgrade({"coat_weight": {"value": 1.0}, "sheen_weight": {"value": 1.0}})    # 古い v1 は今まで通り 1.5・0.3
    assert old["coat_ior"]["value"] == 1.5 and old["fuzz_roughness"]["value"] == 0.3, old
    off = S.to_v1({"schema": 2, "coat_weight": {"value": 0.0}})                         # ローブが効いていなければ書かない
    assert "_v2_only" not in off and "sheen_roughness" not in off, off


def test_schema_version_float():
    """Codex 通し点検 1219 No.10: JSON の 2.0 を Python は v1、C# は v2 と読んでいた"""
    from stock_paste_usd.matlang import schema as S
    assert S.version({"schema": 2.0}) == 2 and S.version({"schema": 2}) == 2
    assert S.version({"schema": 2.5}) == 1 and S.version({"schema": True}) == 1 and S.version({}) == 1


def test_carry_partial_edit_keeps_unedited_origin():
    """Codex 通し点検 1219 No.2: 粗さだけ変えても、Unity が SSS で寄せた基本色（近似）を持ち帰っていた"""
    from stock_paste_usd.matlang import schema as S
    exp = ["base_color", "base_metalness", "specular_roughness", "geometry_normal", "emission_luminance", "emission_color",
           "geometry_opacity"]
    org = {"schema": 2, "base_color": {"value": [1, 0, 0]}, "subsurface_color": {"value": [0, 0, 1]},
           "subsurface_weight": {"value": 0.5}, "specular_roughness": {"value": 0.4},
           "emission_color": {"value": [1, 0.5, 0]}, "emission_luminance": {"value": 1000.0}}
    built = {"schema": 2, "base_color": {"value": [0.5, 0, 0.5]}, "specular_roughness": {"value": 0.4},
             "emission_color": {"value": [1, 0.5, 0]}, "emission_luminance": {"value": 1000.0}}
    cur = dict(built, specular_roughness={"value": 0.8})
    c = S.carry(cur, org, exp, "unity", built)
    assert c["base_color"]["value"] == [1, 0, 0] and c["specular_roughness"]["value"] == 0.8, c
    assert c["subsurface_weight"]["value"] == 0.5 and c["edited"] == ["specular_roughness"]
    # 発光の強さだけ変えた: 色と強さはいっしょに表すので、両方とも今の値
    cur2 = dict(built, emission_luminance={"value": 3000.0}, emission_color={"value": [1, 0.5, 0.001]})
    c2 = S.carry(cur2, org, exp, "unity", built)
    assert c2["emission_luminance"]["value"] == 3000.0 and c2["emission_color"]["value"] == [1, 0.5, 0.001], c2
    assert c2["base_color"]["value"] == [1, 0, 0]
    # 基本色を変えた: 今の値
    cur3 = dict(built, base_color={"value": [0.1, 0.9, 0.2]})
    assert S.carry(cur3, org, exp, "unity", built)["base_color"]["value"] == [0.1, 0.9, 0.2]


if __name__ == "__main__":
    n = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            n += 1
            print("ok", name)
    print("%d tests passed" % n)
