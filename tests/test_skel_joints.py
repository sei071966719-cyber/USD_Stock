# -*- coding: utf-8 -*-
"""usdkit._relative_joint_paths: 3ds Max の USD 書き出しの絶対パスのジョイント名を UsdSkel の相対パスに直す
（pxr が要る。Blender 同梱の Python などで実行）
  python tests/test_skel_joints.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from pxr import Sdf, Usd, UsdGeom, UsdSkel, Vt  # noqa: E402

from stock_paste_usd import usdkit  # noqa: E402


def _stage(joints):
    st = Usd.Stage.CreateInMemory()
    UsdSkel.Root.Define(st, "/root")
    sk = UsdSkel.Skeleton.Define(st, "/root/Bones")
    sk.GetJointsAttr().Set(Vt.TokenArray(joints))
    an = UsdSkel.Animation.Define(st, "/root/Bones/Anim")
    an.GetJointsAttr().Set(Vt.TokenArray(joints))
    m = UsdGeom.Mesh.Define(st, "/root/body")
    b = UsdSkel.BindingAPI.Apply(m.GetPrim())
    b.CreateJointsAttr().Set(Vt.TokenArray(joints[1:]))
    b.CreateSkeletonRel().SetTargets([Sdf.Path("/root/Bones")])
    return st


def test_max_absolute_joints():
    st = _stage(["/root/Bones/grp/rig/upper", "/root/Bones/grp/rig/upper/lower"])
    assert usdkit._relative_joint_paths(st) == 1
    assert list(UsdSkel.Skeleton.Get(st, "/root/Bones").GetJointsAttr().Get()) == ["upper", "upper/lower"]
    assert list(UsdSkel.Animation.Get(st, "/root/Bones/Anim").GetJointsAttr().Get()) == ["upper", "upper/lower"]
    assert list(st.GetPrimAtPath("/root/body").GetAttribute("skel:joints").Get()) == ["upper/lower"]


def test_two_roots_keep_distinct_names():
    st = _stage(["/root/Bones/a/hip", "/root/Bones/b/hip"])
    usdkit._relative_joint_paths(st)
    assert list(UsdSkel.Skeleton.Get(st, "/root/Bones").GetJointsAttr().Get()) == ["a/hip", "b/hip"]


def test_relative_joints_untouched():
    st = _stage(["hips", "hips/spine"])
    assert usdkit._relative_joint_paths(st) == 0
    assert list(UsdSkel.Skeleton.Get(st, "/root/Bones").GetJointsAttr().Get()) == ["hips", "hips/spine"]


if __name__ == "__main__":
    n = 0
    for k, f in sorted(globals().items()):
        if k.startswith("test_") and callable(f):
            f()
            print("ok", k)
            n += 1
    print("%d tests passed" % n)
