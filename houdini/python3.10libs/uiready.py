# Stock Paste USD: 画面の準備ができたら起動する（メニュー・一覧の更新）
try:
    import stock_paste_usd.host_houdini as _spu_host
    _spu_host.startup()
except Exception as _e:
    print("[StockPasteUSD] 起動に失敗: %s" % _e)
