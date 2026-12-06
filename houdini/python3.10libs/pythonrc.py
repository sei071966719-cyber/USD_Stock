# Stock Paste USD: 本体の場所を Python の検索パスに足す（Houdini 起動時に実行される）
import os
import sys

_home = os.environ.get("STOCK_PASTE_USD_HOME", "")
if _home and _home not in sys.path:
    sys.path.insert(0, _home)
