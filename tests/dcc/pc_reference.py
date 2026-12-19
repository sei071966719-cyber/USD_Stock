# -*- coding: utf-8 -*-
"""頂点キャッシュ（毎フレームの頂点位置）の基準値: ストックの USD から、頂点アニメーションのあるメッシュの
ワールド位置を pxr で計算する（m・Y-up・右手系）。比べるのは run_regression.py の pc_compare。

  python -I pc_reference.py <stock.usdc> <out.json>

出力: {"frames": [...], "meshes": {"<メッシュ名>": {"n": 頂点数, "pts": {"<f>": [[x, y, z], ...]}}}}
"""
import json
import sys

from pxr import Usd, UsdGeom

# 4 の倍数: 30 fps の Max でも整数のフレーム（× 1.25 = 5, 10, …, 30）になる。Max の頂点キャッシュ（PC2）は 30 fps で持つので、
# 間のフレーム（1 → 1.25 など）は直線の補間で最大 1.7 mm ずれる（2026-12-19 実測。Max の再生・レンダーは整数のフレームなので不具合ではない）
FRAMES = (4, 8, 12, 16, 20, 24)


def main(usd, out):
    st = Usd.Stage.Open(usd)
    up = UsdGeom.GetStageUpAxis(st)
    mpu = UsdGeom.GetStageMetersPerUnit(st)
    meshes = {}
    for p in st.Traverse():
        if not p.IsA(UsdGeom.Mesh):
            continue
        attr = UsdGeom.Mesh(p).GetPointsAttr()
        if len(attr.GetTimeSamples()) < 2:
            continue
        xf = UsdGeom.Xformable(p)
        row = {}
        for f in FRAMES:
            m = xf.ComputeLocalToWorldTransform(f)
            pts = []
            for v in attr.Get(f):
                w = m.Transform(v) * mpu
                pts.append([w[0], w[2], -w[1]] if up == "Z" else [w[0], w[1], w[2]])
            row[str(f)] = pts
        # 各ソフトのメッシュは名前で対応付けるので、同じ名前が 2 つあると片方を見落とす（自動点検 1248 No.4）→ 基準を作らずに止める
        if p.GetName() in meshes:
            raise SystemExit("頂点アニメーションのあるメッシュの名前が重なっています（名前で対応付けできない）: %s" % p.GetPath())
        meshes[p.GetName()] = {"n": len(row[str(FRAMES[0])]), "pts": row, "path": str(p.GetPath())}
    if not meshes:
        raise SystemExit("頂点アニメーションのあるメッシュがありません: %s" % usd)
    with open(out, "w", encoding="utf-8") as f:
        json.dump({"frames": list(FRAMES), "meshes": meshes}, f)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
