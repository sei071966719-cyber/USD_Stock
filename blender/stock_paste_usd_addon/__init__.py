# -*- coding: utf-8 -*-
# Stock Paste USD - Blender アドオン（本体は @INSTALL_DIR@/stock_paste_usd）
bl_info = {
    "name": "Stock Paste USD",
    "author": "Stock Paste USD authors",
    "version": (3, 0, 0),
    "blender": (4, 0, 0),
    "location": "3D Viewport > Sidebar (N) > Stock USD",
    "description": "Copy & paste models between DCC tools through USD",
    "category": "Import-Export",
}
import os
import sys

_INSTALL_DIR = "@INSTALL_DIR@"
if "@" in _INSTALL_DIR:      # インストーラーを使わずに置いた場合: このファイルの 2 つ上を本体の場所とみなす
    _INSTALL_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _INSTALL_DIR not in sys.path:
    sys.path.insert(0, _INSTALL_DIR)


def register():
    import stock_paste_usd.host_blender as h
    h.register()


def unregister():
    import stock_paste_usd.host_blender as h
    h.unregister()
