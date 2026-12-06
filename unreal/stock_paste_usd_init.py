# -*- coding: utf-8 -*-
# Stock Paste USD - Unreal Engine の入口（install_project.bat がプロジェクトの init_unreal.py から読み込むよう設定します）
# 必要なプラグイン: Python Editor Script Plugin / USD Importer
import os
import sys

_spu_home = None
# 呼び出し側（プロジェクトの init_unreal.py / UE_PYTHONPATH の init_unreal.py）が渡したインストール先を最優先
for _p in (globals().get("_SPU_HOME"), os.environ.get("STOCK_PASTE_USD_HOME"),
           os.path.join(os.environ.get("PROGRAMDATA", ""), "StockPasteUSD"),
           os.path.join(os.environ.get("LOCALAPPDATA", ""), "StockPasteUSD")):
    if _p and os.path.isdir(os.path.join(_p, "stock_paste_usd")):
        _spu_home = _p
        break
if _spu_home and _spu_home not in sys.path:
    sys.path.insert(0, _spu_home)
# プロジェクトの init_unreal.py と UE_PYTHONPATH の両方から呼ばれても 1 回だけ起動する
if not getattr(sys, "_stock_paste_usd_started", False):
    sys._stock_paste_usd_started = True
    try:
        import stock_paste_usd.host_unreal as _spu_host
        _spu_host.startup()
    except Exception as _e:
        print("[StockPasteUSD] 起動に失敗: %s" % _e)
