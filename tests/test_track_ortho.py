# -*- coding: utf-8 -*-
"""track.write_track / read_track の正投影カメラの往復（pxr が要る。Blender 同梱の Python などで実行）
  python tests/test_track_ortho.py
約束: 正投影のカメラは hap / vap = 見える範囲の幅・高さ（ワールドの mm）。USD の正投影は見える幅 = アパーチャ × 0.1 シーン単位
（Gf.Camera.APERTURE_UNIT）。透視のカメラは今までどおり
"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from pxr import Usd, UsdGeom  # noqa: E402

from stock_paste_usd import track  # noqa: E402

I4 = [[1.0, 0, 0, 0], [0, 1.0, 0, 0], [0, 0, 1.0, 0], [0, 0, 0, 1.0]]


def _item(name, ortho, hap, vap):
    return {"kind": "camera", "chain": [name], "order": "XYZ", "res": [1920, 1080], "pa": 1.0, "ortho": ortho,
            "samples": [{"t": None, "world": I4, "focal": 50.0, "hap": hap, "vap": vap, "hoff": 0.0, "voff": 0.0,
                         "near": 0.1, "far": 100.0}]}


def run_case(up, mpu):
    d = tempfile.mkdtemp()
    p = os.path.join(d, "t.usda")
    # 幅 7 m・高さ 3.9375 m の正投影、36 × 20.25 mm の透視
    track.write_track(p, [_item("ocam", True, 7000.0, 3937.5), _item("pcam", False, 36.0, 20.25)], create=(up, mpu))
    st = Usd.Stage.Open(p)
    oc = UsdGeom.Camera(st.GetPrimAtPath("/ocam"))
    assert oc.GetProjectionAttr().Get() == UsdGeom.Tokens.orthographic
    w = oc.GetCamera(Usd.TimeCode.Default()).frustum.GetWindow()
    width_m = (w.GetMax()[0] - w.GetMin()[0]) * mpu
    assert abs(width_m - 7.0) < 1e-6, width_m
    assert UsdGeom.Camera(st.GetPrimAtPath("/pcam")).GetProjectionAttr().Get() == UsdGeom.Tokens.perspective
    tr = track.read_track(p, include_plain_xforms=False)
    by = {c["name"]: c for c in tr["cameras"]}
    assert by["ocam"]["ortho"] and not by["pcam"]["ortho"]
    assert abs(by["ocam"]["samples"][0]["hap"] - 7000.0) < 1e-3
    assert abs(by["ocam"]["samples"][0]["vap"] - 3937.5) < 1e-3
    assert abs(by["pcam"]["samples"][0]["hap"] - 36.0) < 1e-4       # アパーチャは float（単精度）


def test_ortho_roundtrip_m():
    run_case("Z", 1.0)


def test_ortho_roundtrip_cm():
    run_case("Y", 0.01)


if __name__ == "__main__":
    n = 0
    for k, f in sorted(globals().items()):
        if k.startswith("test_") and callable(f):
            f()
            print("ok", k)
            n += 1
    print("%d tests passed" % n)
