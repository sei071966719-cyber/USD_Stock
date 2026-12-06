# -*- coding: utf-8 -*-
# Stock Paste USD: Maya 起動時にプラグインを自動で読み込む（モジュールの scripts フォルダに置く）
import maya.cmds as _spu_cmds


def _stock_paste_usd_autoload():
    import os
    cmds = _spu_cmds
    plug = None
    try:
        root = cmds.moduleInfo(moduleName="StockPasteUSD", path=True)
        plug = os.path.join(root, "plug-ins", "stockPasteUSD.py").replace("\\", "/")
    except Exception:
        for d in os.environ.get("MAYA_PLUG_IN_PATH", "").split(os.pathsep):
            if os.path.isfile(os.path.join(d, "stockPasteUSD.py")) and \
                    os.path.isdir(os.path.join(os.path.dirname(os.path.dirname(d)), "stock_paste_usd")):
                plug = os.path.join(d, "stockPasteUSD.py").replace("\\", "/")
                break
    if not plug or not os.path.isfile(plug):
        return
    try:
        if cmds.pluginInfo("stockPasteUSD", q=True, loaded=True):
            cur = (cmds.pluginInfo("stockPasteUSD", q=True, path=True) or "").replace("\\", "/")
            if os.path.normcase(cur) == os.path.normcase(plug):
                return
            cmds.unloadPlugin("stockPasteUSD", force=True)      # 古い v1 が読み込まれていたら入れ替える
        cmds.loadPlugin(plug, quiet=True)
    except Exception as e:
        print("[StockPasteUSD] 自動読み込みに失敗: %s" % e)


if not _spu_cmds.about(batch=True):
    _spu_cmds.evalDeferred(_stock_paste_usd_autoload, lowestPriority=True)
