# -*- coding: utf-8 -*-
"""実リグの動きの基準値: ストックの USD（UsdSkel）から、選んだ骨のワールド位置（メートル・Y-up・右手系）を計算する。
各ソフトの回帰テストは、貼ったあとの骨の位置をこの値と比べる（元のソフトが書いた USD = 正）。

  python -I tests/dcc/rig_reference.py <ストックの USD> [出力 JSON]
pxr が要る（Blender 同梱の Python など）。骨は名前で選ぶ（腰・頭・左右の手首・左右の足首。名前の末尾で照合）
"""
import json
import re
import sys

FRAMES = (1, 30, 60, 100, 150, 212)
# 骨の選び方: (ラベル, 名前の正規表現)。名前の最後の要素（パスの末尾）で、名前空間を外して照合
_S = r"(^|[_:|])"
PICK = [
    ("hips", _S + r"(hip|hips|pelvis)$"),
    ("head", _S + r"head$"),
    ("hand_l", _S + r"(l_wrist|l_hand|lefthand|hand_l)$"),
    ("hand_r", _S + r"(r_wrist|r_hand|righthand|hand_r)$"),
    ("foot_l", _S + r"(l_ankle|l_foot|leftfoot|foot_l)$"),
    ("foot_r", _S + r"(r_ankle|r_foot|rightfoot|foot_r)$"),
    ("knee_r", _S + r"(r_knee|rightleg|knee_r)$"),
    ("elbow_l", _S + r"(l_elbow|leftforearm|elbow_l)$"),
]


def leaf(j):
    return j.split("/")[-1].split(":")[-1].lower()


def compute(usd_path, frames=FRAMES):
    from pxr import Usd, UsdGeom, UsdSkel
    stage = Usd.Stage.Open(usd_path)
    mpu = UsdGeom.GetStageMetersPerUnit(stage) or 1.0
    up = UsdGeom.GetStageUpAxis(stage)
    cache = UsdSkel.Cache()
    out = {"usd": usd_path, "meters_per_unit": mpu, "up": up, "frames": list(frames), "joints": {}}
    for prim in stage.Traverse():
        if not prim.IsA(UsdSkel.Skeleton):
            continue
        skel = UsdSkel.Skeleton(prim)
        q = cache.GetSkelQuery(skel)
        joints = [str(j) for j in q.GetJointOrder()]
        xc = UsdGeom.XformCache()
        for label, rx in PICK:
            if label in out["joints"]:
                continue
            hit = [i for i, j in enumerate(joints) if re.search(rx, leaf(j))]
            if not hit:
                continue
            i = min(hit, key=lambda k: joints[k].count("/"))      # 一番根元に近いもの
            pos = {}
            for f in frames:
                xc.SetTime(Usd.TimeCode(f))
                w = xc.GetLocalToWorldTransform(prim)
                jw = q.ComputeJointSkelTransforms(Usd.TimeCode(f))[i]
                m = jw * w
                t = m.ExtractTranslation()
                p = [t[0] * mpu, t[1] * mpu, t[2] * mpu]
                if up == "Z":                                     # 比べる座標は Y-up にそろえる
                    p = [p[0], p[2], -p[1]]
                pos[str(f)] = p
            out["joints"][label] = {"joint": joints[i], "name": joints[i].split("/")[-1], "pos": pos}
    return out


if __name__ == "__main__":
    r = compute(sys.argv[1])
    s = json.dumps(r, ensure_ascii=False, indent=1)
    if len(sys.argv) > 2:
        open(sys.argv[2], "w", encoding="utf-8").write(s)
    print(s)
