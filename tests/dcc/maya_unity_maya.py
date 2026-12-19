# -*- coding: utf-8 -*-
"""Maya → Unity → Maya で元のマテリアルに戻るか（共通言語の統一の通し確認。run_regression.py --full が流す）
  mayapy maya_unity_maya.py make            Maya で SSS・コートの aiStandardSurface をストック → 標準出力に MADE <id>
  mayapy maya_unity_maya.py check <id>      Unity が書き出したストックを Maya に貼って、元のシェーダーに戻ったか
"""
import os
import sys

import maya.standalone
maya.standalone.initialize(name="python")
from maya import cmds  # noqa: E402
cmds.loadPlugin("mayaUsdPlugin", quiet=True)
cmds.loadPlugin("mtoa", quiet=True)

__reg_file__ = os.path.abspath(sys.argv[0])
exec(open(os.path.join(os.path.dirname(__reg_file__), "_reg.py"), encoding="utf-8").read())
core, host = reg_load("maya")
R = Reg("maya")
WANT = {"subsurface": 1.0, "subsurfaceScale": 0.7, "coat": 0.5, "coatRoughness": 0.05, "specularRoughness": 0.45}
WANT3 = {"subsurfaceColor": (0.9, 0.5, 0.4), "subsurfaceRadius": (1.0, 0.35, 0.2), "baseColor": (0.8, 0.55, 0.45)}

mode = sys.argv[1] if len(sys.argv) > 1 else "make"
if mode == "make":
    def make():
        cmds.file(new=True, force=True)
        sp = cmds.polySphere(n="e2e_skin")[0]
        sh = cmds.shadingNode("aiStandardSurface", asShader=True, n="e2eSkinSSS")
        for k, v in WANT.items():
            cmds.setAttr(sh + "." + k, v)
        for k, v in WANT3.items():
            cmds.setAttr(sh + "." + k, *v, type="double3")
        sg = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name="e2eSkinSSSSG")
        cmds.connectAttr(sh + ".outColor", sg + ".surfaceShader")
        cmds.sets(sp, e=True, forceElement=sg)
        cmds.select(sp)
        st = core.stock_copy("e2e_maya_skin", materials=True, animation=False)
        assert st is not None
        print("MADE %s" % st.id, flush=True)
        return st.id
    R.run("MUM1_make_maya_stock", make)
else:
    sid = sys.argv[2]

    def check():
        cmds.file(new=True, force=True)
        st = core.get_stock(sid)
        assert st is not None, sid
        R.made.append(sid)
        core.paste_stock(st, quiet=True)
        shs = [s for s in cmds.ls(type="aiStandardSurface") if "e2eSkinSSS" in s]
        assert shs, "元の aiStandardSurface に戻っていない: %s" % cmds.ls(materials=True)
        sh = shs[0]
        bad = []
        for k, v in WANT.items():
            if abs(cmds.getAttr(sh + "." + k) - v) > 1e-4:
                bad.append((k, cmds.getAttr(sh + "." + k)))
        for k, v in WANT3.items():
            g = cmds.getAttr(sh + "." + k)[0]
            if max(abs(a - b) for a, b in zip(g, v)) > 1e-4:
                bad.append((k, g))
        assert not bad, bad
        return "%s に戻った" % sh
    R.run("MUM3_back_in_maya", check)
R.finish(core)
os._exit(0)
