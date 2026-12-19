# -*- coding: utf-8 -*-
"""速くした処理が、元の処理（numpy の道）と同じ結果になるか（pxr と numpy のある Python で流す）。
  "C:\\Program Files\\Blender Foundation\\Blender 5.2\\5.2\\python\\bin\\python.exe" -I tests/test_usdkit_fast.py"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from pxr import Gf, Sdf, Usd, UsdGeom, Vt  # noqa: E402
from stock_paste_usd import usdkit  # noqa: E402


def _mesh(stage, path, interp, typ, values):
    m = UsdGeom.Mesh.Define(stage, path)
    m.GetPointsAttr().Set(Vt.Vec3fArray([Gf.Vec3f(i, i % 3, 0) for i in range(6)]))
    m.GetFaceVertexCountsAttr().Set([3, 3, 4])
    m.GetFaceVertexIndicesAttr().Set([0, 1, 2, 2, 3, 4, 4, 5, 0, 1])
    pv = UsdGeom.PrimvarsAPI(m.GetPrim()).CreatePrimvar("colorSet1", typ, interp)
    pv.Set(values)
    return m


class PointColors(unittest.TestCase):
    def check(self, interp, typ, values):
        st = Usd.Stage.CreateInMemory()
        m = _mesh(st, "/m", interp, typ, values)
        want = usdkit._point_colors(m, 6)                     # numpy の道
        keep = usdkit._np
        usdkit._np = lambda: None
        try:
            got = usdkit._point_colors(m, 6)                  # numpy の無い道（Unreal）
        finally:
            usdkit._np = keep
        self.assertEqual(want, got, "%s %s" % (interp, typ))

    def test_vertex_rgb(self):
        self.check("vertex", Sdf.ValueTypeNames.Color3fArray, Vt.Vec3fArray([Gf.Vec3f(i / 6.0, 0.5, 1) for i in range(6)]))

    def test_vertex_rgba(self):
        self.check("vertex", Sdf.ValueTypeNames.Color4fArray, Vt.Vec4fArray([Gf.Vec4f(i / 6.0, 0.5, 1, 0.3) for i in range(6)]))

    def test_face_varying(self):
        self.check("faceVarying", Sdf.ValueTypeNames.Color3fArray, Vt.Vec3fArray([Gf.Vec3f(k / 10.0, 1 - k / 10.0, 0.2) for k in range(10)]))

    def test_uniform(self):
        self.check("uniform", Sdf.ValueTypeNames.Color3fArray, Vt.Vec3fArray([Gf.Vec3f(0.1, 0.2, 0.3), Gf.Vec3f(0.4, 0.5, 0.6), Gf.Vec3f(0.7, 0.8, 0.9)]))

    def test_constant(self):
        self.check("constant", Sdf.ValueTypeNames.Color3fArray, Vt.Vec3fArray([Gf.Vec3f(0.25, 0.5, 0.75)]))

    def test_white_is_none(self):
        self.check("vertex", Sdf.ValueTypeNames.Color3fArray, Vt.Vec3fArray([Gf.Vec3f(1, 1, 1)] * 6))

    def test_short_vertex(self):
        self.check("vertex", Sdf.ValueTypeNames.Color3fArray, Vt.Vec3fArray([Gf.Vec3f(0.3, 0.2, 0.1)] * 2))

    def test_two_sets_choice_same_as_numpy(self):
        """Codex 通し点検 1219 No.11: カラーセットが 2 つ。A は先頭 0.5 から ±0.0006（幅 0.0012）、B ははっきり変わる。
        「変化がある」の判定を numpy の道（最大 − 最小 > 0.001）とどの道でも同じにする（前の numpy の無い道は先頭からの差で B を選んでいた）"""
        st = Usd.Stage.CreateInMemory()
        m = _mesh(st, "/m", "vertex", Sdf.ValueTypeNames.Color3fArray,
                  Vt.Vec3fArray([Gf.Vec3f(v, v, v) for v in (0.5, 0.4994, 0.5006, 0.5, 0.5, 0.5)]))
        UsdGeom.PrimvarsAPI(m.GetPrim()).CreatePrimvar("colorSet2", Sdf.ValueTypeNames.Color3fArray, "vertex").Set(
            Vt.Vec3fArray([Gf.Vec3f(i / 6.0, 0, 0) for i in range(6)]))
        want = usdkit._point_colors(m, 6)
        keep, keep_flat = usdkit._np, usdkit._point_colors_flat
        usdkit._np = lambda: None
        try:
            got = usdkit._point_colors(m, 6)
            usdkit._point_colors_flat = lambda *a: False          # 速い道が使えないときの道も
            got2 = usdkit._point_colors(m, 6)
        finally:
            usdkit._np, usdkit._point_colors_flat = keep, keep_flat
        self.assertAlmostEqual(want[0], 0.5, places=3)          # numpy の道は A（幅 0.0012 > 0.001）
        self.assertEqual(want, got)
        self.assertEqual(want, got2)


class Quats(unittest.TestCase):
    def test_same_as_numpy(self):
        """_conv_quats: numpy の無い道（Unreal）が numpy の道と同じ値"""
        import random
        rnd = random.Random(1)
        v = Vt.QuatfArray([Gf.Quatf(rnd.uniform(-1, 1), rnd.uniform(-1, 1), rnd.uniform(-1, 1), rnd.uniform(-1, 1)) for _ in range(500)]
                          + [Gf.Quatf(0, 0, 0, 0), Gf.Quatf(-1, 0, 0, 0)])
        for perm, signs in (((0, 2, 1), (1, 1, -1)), ((0, 2, 1), (1, -1, 1)), ((0, 1, 2), (1, 1, 1))):
            want = usdkit._conv_quats(v, perm, signs)
            got = usdkit._conv_quats_flat(v, perm, signs)
            self.assertIsNotNone(got)
            self.assertEqual(len(want), len(got))
            for a, b in zip(want, got):
                self.assertEqual((a.GetReal(), tuple(a.GetImaginary())), (b.GetReal(), tuple(b.GetImaginary())), (perm, signs))


class MeshExtrasBytes(unittest.TestCase):
    def test_same_files(self):
        """write_mesh_extras: numpy の道と無い道で、.json と .bin が同じ"""
        d = tempfile.mkdtemp()
        usd = os.path.join(d, "s.usda")
        st = Usd.Stage.CreateNew(usd)
        _mesh(st, "/m", "faceVarying", Sdf.ValueTypeNames.Color3fArray, Vt.Vec3fArray([Gf.Vec3f(k / 10.0, 0.5, 0.2) for k in range(10)]))
        st.GetRootLayer().Save()
        usdkit.write_mesh_extras(usd, os.path.join(d, "a.json"))
        keep = usdkit._np
        usdkit._np = lambda: None
        try:
            usdkit.write_mesh_extras(usd, os.path.join(d, "b.json"))
        finally:
            usdkit._np = keep
        self.assertEqual(open(os.path.join(d, "a.bin"), "rb").read(), open(os.path.join(d, "b.bin"), "rb").read())


if __name__ == "__main__":
    unittest.main()
