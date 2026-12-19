# -*- coding: utf-8 -*-
"""共通言語 v2 の定義（schema_v2.json）と Python・C# が一致するか / 見本の材質が往復で欠けないか / 表現できない値が残るか。

  "C:\\Program Files\\Blender Foundation\\Blender 5.2\\5.2\\python\\bin\\python.exe" -I tests/test_matlang_json.py
pxr があれば USD への書き込み・読み戻しも確かめる（無ければその部分だけ飛ばす）
"""
import copy
import glob
import json
import os
import re
import sys
import tempfile

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, ROOT)

from stock_paste_usd.matlang import schema, units  # noqa: E402

DEF = json.load(open(os.path.join(ROOT, "stock_paste_usd", "matlang", "schema_v2.json"), encoding="utf-8"))
FIX = sorted(glob.glob(os.path.join(ROOT, "tests", "fixtures", "materials", "*.json")))
CS = open(os.path.join(ROOT, "unity", "StockPasteUsdMatLang.cs"), encoding="utf-8").read()

# JSON にする前に schema.py に書かれていた表（2026-12-19 まで）。JSON から作った表が同じになること
OLD_PARAMS = [
    ("base_weight", "f", 1.0), ("base_color", "c", (0.8, 0.8, 0.8)), ("base_metalness", "f", 0.0),
    ("base_diffuse_roughness", "f", 0.0), ("specular_weight", "f", 1.0), ("specular_color", "c", (1.0, 1.0, 1.0)),
    ("specular_roughness", "f", 0.3), ("specular_roughness_anisotropy", "f", 0.0), ("specular_ior", "f", 1.5),
    ("transmission_weight", "f", 0.0), ("transmission_color", "c", (1.0, 1.0, 1.0)), ("transmission_depth", "f", 0.0),
    ("transmission_scatter", "c", (0.0, 0.0, 0.0)), ("transmission_scatter_anisotropy", "f", 0.0),
    ("transmission_dispersion_scale", "f", 0.0), ("transmission_dispersion_abbe_number", "f", 20.0),
    ("subsurface_weight", "f", 0.0), ("subsurface_color", "c", (0.8, 0.8, 0.8)), ("subsurface_radius", "f", 1.0),
    ("subsurface_radius_scale", "c", (1.0, 0.5, 0.25)), ("subsurface_scatter_anisotropy", "f", 0.0),
    ("coat_weight", "f", 0.0), ("coat_color", "c", (1.0, 1.0, 1.0)), ("coat_roughness", "f", 0.0),
    ("coat_roughness_anisotropy", "f", 0.0), ("coat_ior", "f", 1.6), ("coat_darkening", "f", 1.0),
    ("fuzz_weight", "f", 0.0), ("fuzz_color", "c", (1.0, 1.0, 1.0)), ("fuzz_roughness", "f", 0.5),
    ("thin_film_weight", "f", 0.0), ("thin_film_thickness", "f", 0.5), ("thin_film_ior", "f", 1.4),
    ("emission_luminance", "f", 0.0), ("emission_color", "c", (1.0, 1.0, 1.0)),
    ("geometry_opacity", "f", 1.0), ("geometry_thin_walled", "b", False),
]
OLD_V1_RENAME = {"metalness": "base_metalness", "diffuse_roughness": "base_diffuse_roughness", "sheen_weight": "fuzz_weight",
                 "sheen_color": "fuzz_color", "sheen_roughness": "fuzz_roughness", "opacity": "geometry_opacity",
                 "normal": "geometry_normal"}
OLD_RANGE = {"specular_weight": (0.0, None), "specular_ior": (0.0, None), "coat_ior": (0.0, None), "thin_film_ior": (0.0, None),
             "subsurface_radius": (0.0, None), "transmission_depth": (0.0, None), "thin_film_thickness": (0.0, None),
             "transmission_dispersion_abbe_number": (0.0, None), "emission_luminance": (0.0, None),
             "subsurface_scatter_anisotropy": (-1.0, 1.0), "transmission_scatter_anisotropy": (-1.0, 1.0)}


def _close(a, b, tol=1e-6):
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_close(x, y, tol) for x, y in zip(a, b))
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    return abs(float(a) - float(b)) <= tol * max(1.0, abs(float(a)))


def _params_equal(a, b):
    for k in schema.NAMES + list(schema.GEOMETRY_SLOTS):
        if (k in a) != (k in b):
            return "%s: 片方にしか無い" % k
        if k in a and a[k].get("value") is not None and not _close(a[k]["value"], b[k]["value"]):
            return "%s: %r != %r" % (k, a[k]["value"], b[k]["value"])
    return None


def test_json_reproduces_old_tables():
    assert schema.PARAMS == OLD_PARAMS, "JSON から作った PARAMS が前の表と違う"
    assert schema.V1_RENAME == OLD_V1_RENAME, schema.V1_RENAME
    for k, (lo, hi) in OLD_RANGE.items():
        assert schema._RANGE[k] == (lo, hi), (k, schema._RANGE[k])
    for n, kind, _ in schema.PARAMS:
        if n not in OLD_RANGE and kind == "f":
            assert schema._RANGE.get(n, (0.0, 1.0)) == (0.0, 1.0), n
    assert schema._V1_IMPLIED == {"fuzz_roughness": ("fuzz_weight", 0.3), "coat_ior": ("coat_weight", 1.5)}
    assert units.DISPLAY_NITS_PER_UNIT == 1000.0 and units.UNITS == {"length": "cm", "thin_film": "um", "luminance": "nit"}
    assert units.LENGTH_PARAMS == ("subsurface_radius", "transmission_depth")


def _cs_params():
    rx = re.compile(r'\("(\w+)", \'(\w)\', new\[\] \{ ([^}]*) \}, (null|"(\w+)")\)')
    return [(m.group(1), m.group(2), [float(x) for x in m.group(3).split(",")], m.group(5)) for m in rx.finditer(CS)]


def test_csharp_matches_json():
    cs = _cs_params()
    js = DEF["params"]
    assert len(cs) == len(js), (len(cs), len(js))
    for (n, k, d, v1), p in zip(cs, js):
        assert n == p["name"] and k == p["kind"], (n, p["name"])
        want = p["default"] if isinstance(p["default"], list) else [float(p["default"])]
        assert _close(d, want), (n, d, want)
        assert v1 == p.get("v1"), (n, v1, p.get("v1"))
    def arr(name):
        m = re.search(r"%s\s*=\s*\{([^}]*)\}" % name, CS)
        return re.findall(r'"(\w+)"', m.group(1))
    assert arr("V1Names") == DEF["v1_names"]
    assert arr("GeometrySlots") == DEF["geometry_slots"]
    assert arr("UnityExpressible") == DEF["expressible"]["unity"]
    assert float(re.search(r"NitsPerUnit = ([\d.]+)", CS).group(1)) == DEF["display_nits_per_unit"]
    assert arr("UnitValues") == [DEF["units"][k] for k in arr("UnitKeys")]
    imp = dict((n, (lobe, float(v))) for n, lobe, v in re.findall(r'\("(\w+)", "(\w+)", ([\d.]+)\)', CS))
    assert imp == schema._V1_IMPLIED, imp


def test_fixtures_valid_and_v1_roundtrip():
    assert len(FIX) >= 6, FIX
    for f in FIX:
        cm = json.load(open(f, encoding="utf-8"))
        assert schema.validate(cm) == [], (f, schema.validate(cm))
        back = schema.upgrade(schema.to_v1(cm))
        err = _params_equal(cm, back)
        assert err is None, (os.path.basename(f), err)


def test_fixtures_usd_roundtrip():
    try:
        from pxr import Usd, UsdShade
    except ImportError:
        print("  （pxr が無いので USD の往復は飛ばします）")
        return
    from stock_paste_usd import usdkit
    d = tempfile.mkdtemp(prefix="spu_fx_")
    path = os.path.join(d, "fx.usda")
    stage = Usd.Stage.CreateNew(path)
    src = {}
    for f in FIX:
        cm = json.load(open(f, encoding="utf-8"))
        src[cm["name"]] = cm
        usdkit.author_material(stage, UsdShade.Material.Define(stage, "/Looks/" + cm["name"]).GetPrim(), cm)
    stage.GetRootLayer().Save()
    got = {v.get("name"): v for v in usdkit.read_materials(path, "lin_rec709").values()}   # キーは記号を外した名前
    for n, cm in src.items():
        err = _params_equal(cm, got[n])
        assert err is None, (n, err)


def _maya_skin():
    cm = json.load(open(os.path.join(ROOT, "tests", "fixtures", "materials", "sss_skin.json"), encoding="utf-8"))
    cm["native"] = {"app": "maya", "ver": 1, "root": "skinSSS", "nodes": {"skinSSS": {"type": "aiStandardSurface"}}}
    return cm


def _unity_export(base_color, native_app="unity"):
    """Unity の書き出しが作る形（Unity が持てる値だけ・母語層は Unity）"""
    return {"schema": 2, "name": "fx_sss_skin", "base_color": {"value": list(base_color)},
            "base_metalness": {"value": 0.0}, "specular_roughness": {"value": 0.45},
            "native": {"app": native_app, "shader": "Universal Render Pipeline/Lit"}}


def test_keep_unexpressible_maya_unity_maya():
    org = _maya_skin()
    exp = DEF["expressible"]["unity"]
    # Unity は SSS を色寄せで近似する → 貼った直後の書き出し（built）は元と違う基本色
    built = _unity_export([0.85, 0.52, 0.42])
    # 1) 変えずに書き出す → 元の値そのまま（近似の色を持ち帰らない）＋ Maya の母語層が natives に
    out = schema.carry(_unity_export([0.85, 0.52, 0.42]), org, exp, "unity", built)
    assert _params_equal(schema.upgrade(org), out) is None, _params_equal(schema.upgrade(org), out)
    assert out["native"]["app"] == "unity" and out["natives"]["maya"]["root"] == "skinSSS", out.get("natives")
    assert "edited" not in out
    # Maya で貼ると natives の Maya の母語層が native に戻る（host_maya は native.app == "maya" で元のノードを作る）
    class Maya(object):
        NAME = "maya"
    back = schema.for_host(out, Maya)
    assert back["native"]["app"] == "maya" and back["native"]["root"] == "skinSSS"
    assert schema.extras(back).get("subsurface_radius_scale", {}).get("value") == [1.0, 0.35, 0.2]
    # Unity にもう一度貼るときは Unity の母語層のまま
    class Unity(object):
        NAME = "unity"
    assert schema.for_host(out, Unity)["native"]["app"] == "unity"
    # 2) Unity で基本色を変えた → 変えた値は Unity のもの、SSS は元の値、母語層は捨てる
    out2 = schema.carry(_unity_export([0.2, 0.3, 0.9]), org, exp, "unity", built)
    assert out2["edited"] == ["base_color"], out2.get("edited")
    assert _close(out2["base_color"]["value"], [0.2, 0.3, 0.9])
    for k in ("subsurface_weight", "subsurface_color", "subsurface_radius", "subsurface_radius_scale", "subsurface_scatter_anisotropy"):
        assert _close(out2[k]["value"], org[k]["value"]), k
    assert "natives" not in out2
    assert schema.for_host(out2, Maya)["native"]["app"] == "unity"   # Maya は共通言語から組む


def test_keep_through_every_fixture():
    exp = DEF["expressible"]["unity"]
    for f in FIX:
        org = json.load(open(f, encoding="utf-8"))
        org["native"] = {"app": "maya", "root": "x"}
        built = schema.upgrade({k: copy.deepcopy(v) for k, v in org.items() if k in exp or k in ("name", "schema", "units")})
        built["native"] = {"app": "unity"}
        out = schema.carry(copy.deepcopy(built), org, exp, "unity", built)
        assert _params_equal(schema.upgrade(org), out) is None, (os.path.basename(f), _params_equal(org, out))
        assert out["natives"]["maya"]["root"] == "x"


def test_edited_sees_slot_settings_and_folder():
    """自動点検 1209 No.3: 法線の強さ・緑の反転・同じ名前の別フォルダの画像・チャンネルの変更を「変えた」と見る"""
    N = lambda **k: {"schema": 2, "geometry_normal": dict({"tex": {"file": "C:/A/n.png"}, "strength": 1.0}, **k)}
    assert schema.edited(N(), N(), ["geometry_normal"]) == []
    assert schema.edited(N(strength=0.2), N(), ["geometry_normal"]) == ["geometry_normal"]
    assert schema.edited(N(flip_y=True), N(), ["geometry_normal"]) == ["geometry_normal"]
    assert schema.edited(N(tex={"file": "C:/B/n.png"}), N(), ["geometry_normal"]) == ["geometry_normal"]
    C = lambda t: {"schema": 2, "base_metalness": {"value": 0.0, "tex": t}}
    assert schema.edited(C({"file": "C:/A/m.png", "ch": "r"}), C({"file": "C:/A/m.png", "ch": "b"}), ["base_metalness"]) == ["base_metalness"]
    assert schema.edited(C({"file": "C:\\A\\M.png", "ch": "r"}), C({"file": "c:/a/m.png", "ch": "r"}), ["base_metalness"]) == []
    # C# にも同じ比べ方がある（文字列で確かめる。動作は Unity の U08 と maya>unity>maya で）
    assert 'SlotFields = { "strength", "flip_y", "depth", "scale" }' in CS
    assert '"strength", "flip_y", "depth", "scale"' in open(os.path.join(ROOT, "stock_paste_usd", "matlang", "schema.py"), encoding="utf-8").read()


if __name__ == "__main__":
    n = 0
    for k, fn in sorted(globals().items()):
        if k.startswith("test_") and callable(fn):
            fn()
            n += 1
    print("%d tests passed" % n)
