-- Stock Paste USD : 3ds Max 起動スクリプト（<userScripts>\startup に置く）
-- 下の本体のフォルダのパスは、インストーラーが書き換えます
python.Execute "import sys\n_d = r'@INSTALL_DIR@'\nif _d not in sys.path: sys.path.insert(0, _d)\nimport stock_paste_usd.host_max as _h\n_h.startup()"

macroScript StockUSD_Copy category:"Stock Paste USD" buttonText:"選択をストック" tooltip:"Stock Paste USD: 選択をストック"
( python.Execute "import stock_paste_usd.core as c; c.stock_copy()" )

macroScript StockUSD_Paste category:"Stock Paste USD" buttonText:"最新のストックをペースト" tooltip:"Stock Paste USD: 最新のストックをペースト"
( python.Execute "import stock_paste_usd.core as c; c.paste_latest()" )

macroScript StockUSD_UI category:"Stock Paste USD" buttonText:"Stock Paste USD ウィンドウ..." tooltip:"Stock Paste USD ウィンドウ"
( python.Execute "import stock_paste_usd.host_max as h; h.show_window()" )

macroScript StockUSD_UndoPaste category:"Stock Paste USD" buttonText:"最後のペーストを取り消す" tooltip:"Stock Paste USD: 最後のペーストを取り消す"
( python.Execute "import stock_paste_usd.host_max as h; h.undo_last_paste()" )

fn stockPasteUSD_registerMenu =
(
    local menuMgr = callbacks.notificationParam()
    local sub = menuMgr.mainMenuBar.CreateSubMenu "6c1f8f7e-2d0b-4b1e-9a55-5e0c3b7d1a01" "Stock USD"
    sub.CreateAction "6c1f8f7e-2d0b-4b1e-9a55-5e0c3b7d1a02" 647394 "StockUSD_Copy`Stock Paste USD"
    sub.CreateAction "6c1f8f7e-2d0b-4b1e-9a55-5e0c3b7d1a03" 647394 "StockUSD_Paste`Stock Paste USD"
    sub.CreateAction "6c1f8f7e-2d0b-4b1e-9a55-5e0c3b7d1a04" 647394 "StockUSD_UndoPaste`Stock Paste USD"
    sub.CreateSeparator "6c1f8f7e-2d0b-4b1e-9a55-5e0c3b7d1a05"
    sub.CreateAction "6c1f8f7e-2d0b-4b1e-9a55-5e0c3b7d1a06" 647394 "StockUSD_UI`Stock Paste USD"
)
callbacks.removeScripts id:#stockPasteUSDMenu
callbacks.addScript #cuiRegisterMenus stockPasteUSD_registerMenu id:#stockPasteUSDMenu
