# -*- coding: utf-8 -*-
# Stock Paste USD - Unreal Engine のどのプロジェクトでも読み込むための入口。
# install.bat がユーザー環境変数 UE_PYTHONPATH にこのフォルダを足します。Unreal は UE_PYTHONPATH の中の
# init_unreal.py を起動時に実行するので、プロジェクトごとの設定なしで「Stock USD」メニューが出ます
# （プロジェクトで Python Editor Script Plugin が有効になっている必要があります）。
import os

try:
    _SPU_HOME = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # このファイルの 3 つ上 = インストール先
except NameError:
    _SPU_HOME = None
for _spu_p in (_SPU_HOME, os.environ.get("STOCK_PASTE_USD_HOME"),
               os.path.join(os.environ.get("PROGRAMDATA", ""), "StockPasteUSD"),
               os.path.join(os.environ.get("LOCALAPPDATA", ""), "StockPasteUSD")):
    _spu_f = os.path.join(_spu_p or "", "unreal", "stock_paste_usd_init.py")
    if _spu_p and os.path.isfile(_spu_f):
        exec(open(_spu_f, encoding="utf-8").read())
        break
