# -*- coding: utf-8 -*-
"""共通言語 v2 ⇄ USD の往復テスト（pxr が要る）。

  "C:\\Program Files\\Blender Foundation\\Blender 5.2\\5.2\\python\\bin\\python.exe" -I tests/test_matlang_usd.py [v3.x のストック.usdc ...]

引数にストックの USD を渡すと、それも読めるか（v1 → v2 にそろうか）を確かめる（ファイルは読むだけ）。
"""
import copy
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from pxr import Sdf, Usd, UsdShade  # noqa: E402

from stock_paste_usd import usdkit  # noqa: E402
from stock_paste_usd.matlang import schema  # noqa: E402

V1 = {
    "name": "skin", "model": "standard",
    "base_color": {"value": [0.8, 0.6, 0.5]},
    "metalness": {"value": 0.0}, "specular_roughness": {"value": 0.45},
    "sheen_weight": {"value": 0.2}, "sheen_color": {"value": [1.0, 0.9, 0.9]},
    "coat_weight": {"value": 0.5}, "emission_weight": {"value": 0.25}, "emission_color": {"value": [1.0, 0.5, 0.0]},
    "opacity": {"value": 1.0},
}


def _v2_full():
    cm = schema.upgrade({"name": "wax"})
    schema.set_value(cm, "base_color", [0.9, 0.7, 0.6])
    schema.set_value(cm, "subsurface_weight", 1.0)
    schema.set_value(cm, "subsurface_color", [0.9, 0.5, 0.4])
    schema.set_value(cm, "subsurface_radius", 0.7)
    schema.set_value(cm, "subsurface_radius_scale", [1.0, 0.4, 0.2])
    schema.set_value(cm, "specular_roughness_anisotropy", 0.3)
    schema.set_value(cm, "thin_film_weight", 0.5)
    schema.set_value(cm, "thin_film_thickness", 0.6)
    schema.set_value(cm, "emission_luminance", 120.0)
    schema.set_value(cm, "geometry_thin_walled", True)
    return cm


def _write(cms):
    d = tempfile.mkdtemp(prefix="spu_ml_")
    path = os.path.join(d, "m.usda")
    stage = Usd.Stage.CreateNew(path)
    for k, cm in cms.items():
        prim = UsdShade.Material.Define(stage, "/Looks/" + k).GetPrim()
        usdkit.author_material(stage, prim, cm)
    stage.GetRootLayer().Save()
    return path


def _close(a, b, tol=1e-5):
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(_close(x, y, tol) for x, y in zip(a, b))
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    return abs(float(a) - float(b)) <= tol * max(1.0, abs(float(a)))


def test_json_is_v2_and_reads_back():
    path = _write({"skin": V1, "wax": _v2_full()})
    stage = Usd.Stage.Open(path)
    js = json.loads(stage.GetPrimAtPath("/Looks/skin").GetAttribute(usdkit.MAT_ATTR).Get())
    assert js["schema"] == 2 and "base_metalness" in js and "metalness" not in js, js
    assert abs(js["emission_luminance"]["value"] - 250.0) < 1e-9
    mats = usdkit.read_materials(path, "lin_rec709")
    assert schema.validate(mats["wax"]) == [], schema.validate(mats["wax"])
    src = _v2_full()
    for k in schema.NAMES:
        if k in src:
            assert _close(mats["wax"][k]["value"], src[k]["value"]), (k, mats["wax"][k], src[k])


def test_mtlx_context_carries_v2_params():
    path = _write({"wax": _v2_full()})
    stage = Usd.Stage.Open(path)
    mat = UsdShade.Material(stage.GetPrimAtPath("/Looks/wax"))
    try:
        src = mat.ComputeSurfaceSource(["mtlx"])
    except Exception:
        src = mat.ComputeSurfaceSource("mtlx")       # USD の版によっては render context を 1 つだけ受け取る
    sh = src[0] if isinstance(src, tuple) else src
    assert sh.GetIdAttr().Get() == "ND_open_pbr_surface_surfaceshader"
    assert abs(sh.GetInput("subsurface_radius").Get() - 0.7) < 1e-6
    assert abs(sh.GetInput("thin_film_thickness").Get() - 0.6) < 1e-6
    assert sh.GetInput("geometry_thin_walled").Get() is True
    # 発光は単位なし（120 nits / 1000）
    assert abs(sh.GetInput("emission_luminance").Get() - 0.12) < 1e-6
    # UsdPreviewSurface も残る
    ps = mat.ComputeSurfaceSource()
    ps = ps[0] if isinstance(ps, tuple) else ps
    assert ps.GetIdAttr().Get() == "UsdPreviewSurface"


def test_foreign_mtlx_without_json():
    """JSON の無い（他ツール製の）OpenPBR を読むと v2 になり、OpenPBR の既定値の意味を壊さない"""
    path = _write({"wax": _v2_full()})
    layer = Sdf.Layer.FindOrOpen(path)
    stage = Usd.Stage.Open(layer)
    stage.GetPrimAtPath("/Looks/wax").RemoveProperty(usdkit.MAT_ATTR)
    sh = UsdShade.Shader(stage.GetPrimAtPath("/Looks/wax/mx_surface"))
    sh.CreateInput("fuzz_weight", Sdf.ValueTypeNames.Float).Set(0.5)
    stage.Save()
    cm = usdkit.read_materials(path, "lin_rec709")["wax"]
    assert cm["schema"] == 2
    assert abs(cm["emission_luminance"]["value"] - 120.0) < 1e-4
    assert abs(cm["subsurface_radius"]["value"] - 0.7) < 1e-6
    assert "fuzz_roughness" not in cm          # v1 の暗黙の 0.3 を足さない（OpenPBR の既定 0.5 のまま）


def test_v1_host_view_matches_v3():
    """v1 のホストが受け取る写しは、v3.x のストックから読んだものと同じ意味"""
    path = _write({"skin": V1})
    cm = usdkit.read_materials(path, "lin_rec709")["skin"]

    class V1Host:
        pass
    v1 = schema.for_host(cm, V1Host)
    for k, v in V1.items():
        assert k in v1, k
        if isinstance(v, dict) and "value" in v:
            assert _close(v1[k]["value"], v["value"]), (k, v1[k], v)


def _graph_cm():
    img = {"type": "image", "tex": {"file": "a.png", "cs": "srgb_texture", "ch": "rgb"}}
    gray = {"type": "image", "tex": {"file": "g.png", "cs": "raw", "ch": "r", "invert": True}}
    cm = schema.upgrade({"name": "graph"})
    cm["base_color"] = {"value": [1, 1, 1], "tex": {"file": "baked.exr", "cs": "lin_rec709", "baked": True}, "node": {
        "type": "spu:layer", "layers": [
            {"in": {"type": "spu:ramp", "in": {"type": "texcoord", "index": 1}, "interp": "smooth",
                    "keys": [[0.0, [1, 0, 0]], [0.5, [0, 1, 0]], [1.0, [0, 0, 1]]]}},
            {"in": {"type": "hsvadjust", "in": img, "amount": [0.1, 0.5, 1.0]}, "mode": "multiply", "alpha": gray},
            {"in": [0.2, 0.2, 0.2], "mode": "screen", "alpha": 0.5},
            {"in": img, "mode": "difference", "alpha": 0.3}]}}
    cm["specular_roughness"] = {"value": 0.5, "tex": {"file": "baked_r.exr", "ch": "r", "baked": True}, "node": {
        "type": "remap", "in": gray, "inlow": 0.0, "inhigh": 1.0, "outlow": 0.2, "outhigh": 0.8}}
    # 書けないもの（spu:bake・別の作業色空間）は焼いた画像
    cm["coat_color"] = {"value": [1, 1, 1], "tex": {"file": "baked_c.exr", "baked": True},
                        "node": {"type": "hsvadjust", "in": img, "amount": [0.1, 1, 1], "space": "acescg"}}
    cm["fuzz_color"] = {"value": [1, 1, 1], "tex": {"file": "baked_f.exr", "baked": True},
                        "node": {"type": "spu:bake", "source": "maya:noise"}}
    return cm


def test_mtlx_nodegraph_uses_materialx_stdlib():
    path = _write({"graph": _graph_cm()})
    stage = Usd.Stage.Open(path)
    sh = UsdShade.Shader(stage.GetPrimAtPath("/Looks/graph/mx_surface"))
    src = sh.GetInput("base_color").GetConnectedSources()[0][0].source
    assert src.GetPrim().IsA(UsdShade.NodeGraph), src.GetPrim().GetPath()
    src = sh.GetInput("specular_roughness").GetConnectedSources()[0][0].source
    assert src.GetPrim().IsA(UsdShade.NodeGraph)
    for k in ("coat_color", "fuzz_color"):
        s = sh.GetInput(k).GetConnectedSources()[0][0].source
        assert not s.GetPrim().IsA(UsdShade.NodeGraph), k          # 焼いた画像
    # UsdPreviewSurface 側は焼いた 1 枚
    mat = UsdShade.Material(stage.GetPrimAtPath("/Looks/graph"))
    ps = mat.ComputeSurfaceSource()
    ps = ps[0] if isinstance(ps, tuple) else ps
    bc = ps.GetInput("diffuseColor").GetConnectedSources()[0][0].source
    assert UsdShade.Shader(bc.GetPrim()).GetInput("file").Get().path.endswith("baked.exr")
    # 読み戻すとノード層はそのまま（JSON）
    cm = usdkit.read_materials(path, "lin_rec709")["graph"]
    assert cm["base_color"]["node"]["type"] == "spu:layer" and cm["fuzz_color"]["node"]["type"] == "spu:bake"
    try:
        import MaterialX  # noqa: F401
    except ImportError:
        print("  （MaterialX が無いので nodedef との照合は飛ばす）")
        return
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import mtlx_check
    probs, n = mtlx_check.check(stage)
    assert n > 20 and not probs, probs[:10]


def check_stock(usd):
    mats = usdkit.read_materials(usd, "lin_rec709")
    bad = {k: schema.validate(v) for k, v in mats.items()}
    bad = {k: v for k, v in bad.items() if v}
    print("  %s: %d マテリアル, 問題 %d" % (usd, len(mats), len(bad)))
    for k, v in list(bad.items())[:5]:
        print("    ", k, v[:3])
    return len(mats), bad


if __name__ == "__main__":
    n = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            n += 1
            print("ok", name)
    print("%d tests passed" % n)
    for p in sys.argv[1:]:
        check_stock(p)
