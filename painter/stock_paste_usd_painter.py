# -*- coding: utf-8 -*-
# Stock Paste USD - Substance 3D Painter の入口
# （インストーラーが「ドキュメント\Adobe\Adobe Substance 3D Painter\python\startup」に置く。Painter の起動時に読み込まれる）
import os
import sys

_SPU_DIR = r"@INSTALL_DIR@"


def _home():
    for p in (os.environ.get("STOCK_PASTE_USD_HOME"), _SPU_DIR,
              os.path.join(os.environ.get("PROGRAMDATA", ""), "StockPasteUSD"),
              os.path.join(os.environ.get("LOCALAPPDATA", ""), "StockPasteUSD")):
        if p and "@" not in p and os.path.isdir(os.path.join(p, "stock_paste_usd")):
            return p
    return None


def start_plugin():
    h = _home()
    if h is None:
        print("[StockPasteUSD] インストール先が見つかりません")
        return
    if h not in sys.path:
        sys.path.insert(0, h)
    try:
        import stock_paste_usd.host_painter as host
        host.startup()
    except Exception:
        import traceback
        print("[StockPasteUSD] 起動に失敗:\n" + traceback.format_exc())


def close_plugin():
    try:
        import stock_paste_usd.host_painter as host
        host.shutdown()
    except Exception:
        pass
