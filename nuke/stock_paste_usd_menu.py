# -*- coding: utf-8 -*-
# Stock Paste USD - Nuke の入口（~/.nuke/menu.py から読み込まれる）
import os
import sys

_spu_home = None
for _p in (os.environ.get("STOCK_PASTE_USD_HOME"),
           os.path.join(os.environ.get("PROGRAMDATA", ""), "StockPasteUSD"),
           os.path.join(os.environ.get("LOCALAPPDATA", ""), "StockPasteUSD")):
    if _p and os.path.isdir(os.path.join(_p, "stock_paste_usd")):
        _spu_home = _p
        break
if _spu_home and _spu_home not in sys.path:
    sys.path.insert(0, _spu_home)
try:
    import stock_paste_usd.host_nuke as _spu_host
    _spu_host.startup()
except Exception as _e:
    print("[StockPasteUSD] 起動に失敗: %s" % _e)
