# -*- coding: utf-8 -*-
"""Maya の回帰テスト（mayapy で流す。ユーザーの Maya は使わない）
  mayapy tests/dcc/maya_regression.py
一覧は tests/REGRESSION.md"""
import os
import sys

import maya.standalone
maya.standalone.initialize(name="python")
from maya import cmds  # noqa: E402
cmds.loadPlugin("mayaUsdPlugin", quiet=True)

__reg_file__ = os.path.abspath(sys.argv[0] if sys.argv and sys.argv[0].endswith(".py") else __file__)
exec(open(os.path.join(os.path.dirname(__reg_file__), "_reg.py"), encoding="utf-8").read())
core, host = reg_load("maya")
R = Reg("maya")
_opt = core.opt
OVR = {"native_materials": False}
core.opt = lambda k: OVR[k] if k in OVR else _opt(k)


def fresh():
    cmds.file(new=True, force=True)


def paste(sid):
    st = core.get_stock(sid)
    assert st is not None, "テスト用ストックがありません: %s" % sid
    return core.paste_stock(st, quiet=True)


# M01 / P1: 他のツールを通って戻ると SG が増えた（xxxSG → xxxSGSG）
def m01():
    fresh()
    sp = cmds.polySphere(n="reg_sphere")[0]
    mat = cmds.shadingNode("standardSurface", asShader=True, n="regmat")
    sg0 = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name="regmatSG")   # hyperShade は画面なしで効かない
    cmds.connectAttr(mat + ".outColor", sg0 + ".surfaceShader")
    cmds.sets(sp, e=True, forceElement=sg0)
    cmds.select(sp)
    st = core.stock_copy("reg_sg", materials=True, animation=False)
    assert st is not None
    R.made.append(st.id)
    for _ in range(2):
        fresh()
        paste(st.id)
    sgs = [s for s in cmds.ls(type="shadingEngine") if s not in ("initialShadingGroup", "initialParticleSE")]
    shaders = [s for sg in sgs for s in (cmds.listConnections(sg + ".surfaceShader") or [])]
    bad = [n for n in sgs + shaders if "SGSG" in n or n.lower().endswith("sgsg")]
    assert not bad, "SG が増えた: %s" % bad
    assert any(s.startswith("regmat") and "SG" not in s for s in shaders), "シェーダー名: %s" % shaders
    return "shaders %s" % shaders
R.run("M01_sg_name_growth", m01)


# M02 / P6-2: カメラだけをストックすると正投影でも perspective で書いていた（_write_track）
def m02():
    from pxr import Usd, UsdGeom
    fresh()
    cam, shape = cmds.camera(n="reg_ortho")
    cmds.setAttr(shape + ".orthographic", 1)
    cmds.setAttr(shape + ".orthographicWidth", 1200)
    cmds.select(cam)
    st = core.stock_copy("reg_ortho", materials=False, animation=False)
    assert st is not None
    R.made.append(st.id)
    stage = Usd.Stage.Open(st.usd_file)
    cs = [UsdGeom.Camera(p) for p in stage.Traverse() if p.IsA(UsdGeom.Camera)]
    assert cs, "カメラが書かれていない"
    proj = cs[0].GetProjectionAttr().Get()
    ha = cs[0].GetHorizontalApertureAttr().Get()
    assert proj == "orthographic", "projection = %s" % proj
    assert near(ha * 0.1, 1200.0, 0.01), "幅 %s" % (ha * 0.1)
R.run("M02_ortho_camera_export", m02)


# M03 / P6-2: Blender の正投影（ortho_scale 7）→ Maya で orthographic・幅 700 cm
def m03():
    fresh()
    paste("20261217_075302_055480")
    shapes = [c for c in cmds.ls(type="camera") if not cmds.camera(cmds.listRelatives(c, p=True)[0], q=True, startupCamera=True)]
    assert shapes, "カメラが無い"
    s = shapes[0]
    assert cmds.getAttr(s + ".orthographic") and near(cmds.getAttr(s + ".orthographicWidth"), 700.0, 0.01), \
        (cmds.getAttr(s + ".orthographic"), cmds.getAttr(s + ".orthographicWidth"))
R.run("M03_ortho_camera_paste", m03)


# M04 / v4.1.1: 12 fps の動き（Blender）を 24 fps の Maya に貼ると 2〜24、12 フレーム目で x = 500 cm（Blender の 5 m）
def m04():
    fresh()
    cmds.currentUnit(time="film")
    paste("20261217_221613_032a6f")
    tr = [n for n in cmds.ls(type="transform") if "fps12" in n]
    assert tr, "貼れていない"
    x = cmds.getAttr(tr[0] + ".translateX", time=12)
    assert near(x, 500.0, 0.5), "x@12 = %s" % x
    assert (cmds.playbackOptions(q=True, min=True), cmds.playbackOptions(q=True, max=True)) == (2.0, 24.0)
R.run("M04_fps12_into_24", m04)

# M05: 実リグ（280 本・212 フレーム）を貼り、選んだ骨のワールド位置を書き出す（比べるのは実行役。基準は元の USD）
def m05():
    import json
    ref = json.load(open(os.environ["SPU_REG_RIGREF"], encoding="utf-8"))
    fresh()
    cmds.currentUnit(time="film", linear="cm")
    paste(os.environ.get("SPU_REG_RIGSTOCK", "20261214_215153_7c92e7"))
    joints = cmds.ls(type="joint", long=True) or []
    assert joints, "ジョイントが無い"
    pick = {}
    for J in ref["joints"].values():
        n = J["name"]
        hit = [j for j in joints if j.split("|")[-1].split(":")[-1] == n]
        if hit:
            pick[n] = hit[0]
    got = {}
    for f in ref["frames"]:
        cmds.currentTime(f, edit=True)
        got[str(f)] = {n: cmds.xform(j, q=True, ws=True, t=True) for n, j in pick.items()}
    json.dump(got, open(os.environ["SPU_REG_RIGOUT"], "w", encoding="utf-8"))
    return "書き出し %d 本" % len(pick)
if os.environ.get("SPU_REG_RIGREF"):
    R.run("M05_rig_motion_dump", m05)


# M06: 頂点キャッシュ（Blender の波 441 頂点・24 フレーム）を貼り、フレームごとの頂点のワールド位置（cm）を書き出す
#      Maya は pxrUsdPointBasedDeformerNode で USD から直接読む（比べるのは実行役の pc_compare）
def m06():
    import json
    ref = json.load(open(os.environ["SPU_REG_PCREF"], encoding="utf-8"))
    fresh()
    cmds.currentUnit(time="film", linear="cm")
    paste(os.environ["SPU_REG_PCSTOCK"])
    got = {}
    for n in ref["meshes"]:
        shapes = [s for s in (cmds.ls(type="mesh", long=True, noIntermediate=True) or [])
                  if s.split("|")[-2].split(":")[-1] == n]
        assert shapes, "メッシュが無い: %s" % n
        row = got.setdefault(n, {})
        for f in ref["frames"]:
            cmds.currentTime(f, edit=True)
            flat = cmds.xform(shapes[0] + ".vtx[*]", q=True, ws=True, t=True)
            row[str(f)] = [flat[i:i + 3] for i in range(0, len(flat), 3)]
    json.dump(got, open(os.environ["SPU_REG_PCOUT"], "w", encoding="utf-8"))
    return "書き出し %d メッシュ" % len(got)
if os.environ.get("SPU_REG_PCREF"):
    R.run("M06_point_cache_dump", m06)


# M07: 動きだけ貼る。実リグを貼ってアニメーションカーブを消してから、動きだけのストック（SPU_REG_ANIMSTOCK）を貼り、
#      選んだ骨のワールド位置（cm）を書き出す（基準は元の実リグの USD）
def m07():
    import json
    ref = json.load(open(os.environ["SPU_REG_RIGREF"], encoding="utf-8"))
    fresh()
    cmds.currentUnit(time="film", linear="cm")
    roots = paste(os.environ.get("SPU_REG_RIGSTOCK", "20261214_215153_7c92e7"))
    curves = cmds.ls(type=("animCurveTL", "animCurveTA", "animCurveTU")) or []
    if curves:
        cmds.delete(curves)
    cmds.currentTime(100, edit=True)
    cmds.select([r for r in roots if cmds.objExists(r)], replace=True)
    rep = core.paste_animation(core.get_stock(os.environ["SPU_REG_ANIMSTOCK"]), quiet=True)
    assert rep and rep.get("joints"), "動きが付かない: %s" % rep
    joints = cmds.ls(type="joint", long=True) or []
    pick = {}
    for J in ref["joints"].values():
        hit = [j for j in joints if j.split("|")[-1].split(":")[-1] == J["name"]]
        if hit:
            pick[J["name"]] = hit[0]
    got = {}
    for f in ref["frames"]:
        cmds.currentTime(f, edit=True)
        got[str(f)] = {n: cmds.xform(j, q=True, ws=True, t=True) for n, j in pick.items()}
    json.dump(got, open(os.environ["SPU_REG_ANIMOUT"], "w", encoding="utf-8"))
    return "ボーン %d・消したカーブ %d・見つからない名前 %d" % (rep.get("joints", 0), len(curves), len(rep.get("missing", [])))
if os.environ.get("SPU_REG_ANIMSTOCK"):
    R.run("M07_paste_animation_dump", m07)

R.finish(core)
maya.standalone.uninitialize()
