# -*- coding: utf-8 -*-
"""controls.py（コントローラーの空間の対応）の単体テスト。pxr・numpy 不要: python tests/test_controls.py"""
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# core を読み込まずに controls だけ試す（core は DCC の外でも読めるが、設定ファイルに触れないように差し替える）
pkg = types.ModuleType("stock_paste_usd")
pkg.__path__ = [os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "stock_paste_usd")]
sys.modules["stock_paste_usd"] = pkg
core = types.ModuleType("stock_paste_usd.core")
core.CONTROLS_FILE = "controls.json"
core.log = lambda m: None
sys.modules["stock_paste_usd.core"] = core
from stock_paste_usd import controls as ctl  # noqa: E402


def _yup_cm_to_zup_m(p):
    # Maya（Y-up, cm）→ Blender（Z-up, m）: (x, -z, y) / 100
    return (p[0] / 100.0, -p[2] / 100.0, p[1] / 100.0)


def test_planar_joints_not_mirrored():
    # ジョイントが z = 0 の平面に並ぶ。鏡像（z の符号違い）も同じ誤差になるが、鏡像は選ばない
    src = [(0, 0, 0), (0, 10, 0), (0, 20, 0), (3, 22, 0), (13, 22, 0)]
    dst = [_yup_cm_to_zup_m(p) for p in src]
    f, err, n = ctl.fit(src, dst)
    assert err < 1e-9 and n == 5
    q = f((0, 30, -4))                       # 平面の外の点（コントローラーの円）
    exp = _yup_cm_to_zup_m((0, 30, -4))
    assert max(abs(a - b) for a, b in zip(q, exp)) < 1e-9, (q, exp)


def test_mirror_for_left_handed():
    src = [(0, 0, 0), (0, 10, 0), (0, 20, 0), (3, 22, 0), (13, 22, 0)]
    dst = [(p[0], p[1], p[2]) for p in src]
    f, err, _ = ctl.fit(src, dst, mirror=True)
    assert err < 1e-9
    q = f((0, 30, -4))
    assert abs(q[2] - 4) < 1e-9, q           # 左手系: 平面の外の点は反転する側を選ぶ


def test_outlier_removed():
    src = [(float(i), float(i * i % 7), float(i % 3)) for i in range(20)]
    dst = [(p[0] * 2.54, p[2] * 2.54, -p[1] * 2.54) for p in src]
    dst[3] = (999.0, 0.0, 0.0)               # 名前が同じ別のノード
    f, err, n = ctl.fit(src, dst)
    assert n == 19 and err < 1e-9, (n, err)


def test_key_and_bone_for():
    c = {"joint": "root/sotusei_body02_rig_joint_L_wrist"}
    # 貼るときに名前空間が付いても同じボーン
    assert ctl.bone_for(c, ["x", "stock1:sotusei_body02_rig_joint_L_wrist"]) == "stock1:sotusei_body02_rig_joint_L_wrist"
    assert ctl.key("a/b/Joint_2") == "joint2"


def test_fit_shape():
    import math
    # 傾いた面の円（半径 7）
    n = [0.0, 0.6, 0.8]
    a = [1.0, 0.0, 0.0]
    b = ctl._cross(n, a)
    pts = [[3 + 7 * (math.cos(t) * a[k] + math.sin(t) * b[k]) for k in range(3)]
           for t in [i * 2 * math.pi / 32 for i in range(32)]]
    s = ctl.fit_shape(pts)
    assert s["kind"] == "circle" and abs(s["half"][0] - 7) < 1e-6, s
    assert abs(abs(sum(p * q for p, q in zip(s["z"], n))) - 1) < 1e-9
    assert all(abs(v - 3) < 1e-9 for v in s["center"])
    # 四角（半分の大きさ 2、30 度回した）: 角の向きが合う
    ang = math.radians(30)
    corners = [(2, 2), (-2, 2), (-2, -2), (2, -2), (2, 2)]
    sq = []
    for (x0, y0), (x1, y1) in zip(corners, corners[1:]):
        for i in range(8):
            t = i / 8.0
            x, y = x0 + (x1 - x0) * t, y0 + (y1 - y0) * t
            sq.append([x * math.cos(ang) - y * math.sin(ang), x * math.sin(ang) + y * math.cos(ang), 0.0])
    s = ctl.fit_shape(sq)
    assert s["kind"] == "square" and abs(s["half"][0] - 2) < 1e-6, s
    # x 軸は四角の辺の向き（30 度か、90 度ずつ回したもの）
    xa = math.degrees(math.atan2(s["x"][1], s["x"][0])) % 90
    assert abs(xa - 30) < 1e-6, xa
    # 右手の組
    z = ctl._cross(s["x"], s["y"])
    assert all(abs(p - q) < 1e-9 for p, q in zip(z, s["z"]))


if __name__ == "__main__":
    n = 0
    for k, v in sorted(globals().items()):
        if k.startswith("test_"):
            v()
            n += 1
    print("%d tests passed" % n)
