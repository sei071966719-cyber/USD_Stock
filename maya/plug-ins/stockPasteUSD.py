# -*- coding: utf-8 -*-
"""Stock Paste USD - Maya プラグイン（本体は ../../stock_paste_usd パッケージ）
MEL: stockUsdCopy; / stockUsdPaste; / stockUsdPasteUI;"""
import os
import sys

import maya.api.OpenMaya as om
import maya.cmds as cmds


def maya_useNewAPI():
    pass


def _host():
    import stock_paste_usd.host_maya as h
    return h


def _copy():
    import stock_paste_usd.core as c
    c.stock_copy()


def _paste():
    import stock_paste_usd.core as c
    c.paste_latest()


def _ui():
    _host().show_window()


def _make(fn):
    class _Cmd(om.MPxCommand):
        def doIt(self, args):
            fn()
    return _Cmd


COMMANDS = {"stockUsdCopy": _make(_copy), "stockUsdPaste": _make(_paste), "stockUsdPasteUI": _make(_ui)}


def initializePlugin(obj):
    plugin = om.MFnPlugin(obj, "StockPasteUSD", "3.0.0", "Any")
    root = os.path.dirname(os.path.dirname(os.path.normpath(plugin.loadPath())))
    if root not in sys.path:
        sys.path.insert(0, root)
    for name, cls in COMMANDS.items():
        plugin.registerCommand(name, (lambda c=cls: c()))
    cmds.evalDeferred(lambda: _host().startup())


def uninitializePlugin(obj):
    plugin = om.MFnPlugin(obj)
    try:
        _host().shutdown()
    except Exception:
        pass
    for name in COMMANDS:
        try:
            plugin.deregisterCommand(name)
        except Exception:
            pass
