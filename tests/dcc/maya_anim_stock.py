# -*- coding: utf-8 -*-
"""「動きだけ貼る」のテスト用に、実リグ（Maya）の動きだけのストックを作る（mayapy で流す。ユーザーの Maya は使わない）
  mayapy tests/dcc/maya_anim_stock.py <実リグのストック ID>    → "MADE <動きだけのストック ID>"
テスト用の保存先（SPU_REG_STOCKS）に作る。消すのは実行役（run_regression.py）"""
import os
import sys

import maya.standalone
maya.standalone.initialize(name="python")
from maya import cmds  # noqa: E402
cmds.loadPlugin("mayaUsdPlugin", quiet=True)

__reg_file__ = os.path.abspath(sys.argv[0])
exec(open(os.path.join(os.path.dirname(__reg_file__), "_reg.py"), encoding="utf-8").read())
core, host = reg_load("maya")
cmds.file(new=True, force=True)
cmds.currentUnit(time="film", linear="cm")
roots = core.paste_stock(core.get_stock(sys.argv[1]), quiet=True)
cmds.select([r for r in roots if cmds.objExists(r)], replace=True)
st = core.stock_animation("reg_anim_only")
core.wait_thumbnails()
print("MADE %s" % (st.id if st is not None else ""))
sys.stdout.flush()
if REG_OUT:                              # 実行役は印を見て、終わらなければ止める（mayapy は終了時に固まることがある）
    with open(REG_OUT, "a", encoding="utf-8") as f:
        f.write('{"id": "MADE", "status": "DONE", "detail": "%s"}\n' % (st.id if st is not None else ""))
os._exit(0 if st is not None else 2)
