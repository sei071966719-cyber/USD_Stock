# -*- coding: utf-8 -*-
"""DCC の中で流す回帰テストの共通部品（tests/dcc/*_regression.py が exec で読む）。
- このファイルがあるリポジトリの stock_paste_usd を読む（インストール版・ユーザーの設定ファイルは使わない）
- 保存先はテスト用（環境変数 SPU_REG_STOCKS、既定 D:\\StockPasteUSD\\_test\\stocks）。テストで作ったストックは最後に消す
- 結果は 1 行 1 件の JSON を SPU_REG_OUT のファイルに足す（無ければ標準出力だけ）
"""
import importlib
import json
import os
import sys
import time
import traceback

REG_REPO = os.environ.get("SPU_REG_REPO") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(
    globals().get("__reg_file__") or __file__))))
REG_STOCKS = os.environ.get("SPU_REG_STOCKS") or r"D:\StockPasteUSD\_test\stocks"
REG_OUT = globals().get("__reg_out__") or os.environ.get("SPU_REG_OUT")


def reg_load(host_name):
    """開発版（このリポジトリ）の core と host を読み込み、保存先をテスト用にする"""
    for n in [n for n in sys.modules if n == "stock_paste_usd" or n.startswith("stock_paste_usd.")]:
        old = sys.modules.get("stock_paste_usd.core")
        if old is not None:
            try:
                old.stop_polling()
            except Exception:
                pass
        del sys.modules[n]
    while REG_REPO in sys.path:
        sys.path.remove(REG_REPO)
    sys.path.insert(0, REG_REPO)
    core = importlib.import_module("stock_paste_usd.core")
    host = importlib.import_module("stock_paste_usd.host_" + host_name)
    core.host = host
    core.stock_root = lambda: REG_STOCKS
    core._source_sig = lambda: None          # 自動の再読み込みを止める（止めないと実際の保存先に戻る）
    core.set_opt = lambda k, v: None         # ユーザーの設定ファイルに書かない
    return core, host


class Reg(object):
    def __init__(self, host):
        self.host = host
        self.rows = []
        self.made = []          # テストで作ったストック（最後に消す）

    def _emit(self, rid, status, detail):
        row = {"host": self.host, "id": rid, "status": status, "detail": str(detail)[:400], "t": time.time()}
        self.rows.append(row)
        line = "RESULT %s %s %s" % (status, rid, row["detail"])
        try:
            print(line)
        except Exception:
            pass
        if REG_OUT:
            with open(REG_OUT, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def run(self, rid, fn):
        """fn() が例外なく終われば PASS。AssertionError は FAIL、それ以外の例外は ERROR"""
        try:
            d = fn()
            self._emit(rid, "PASS", d or "")
        except AssertionError as e:
            self._emit(rid, "FAIL", e)
        except Exception:
            self._emit(rid, "ERROR", traceback.format_exc(limit=3))

    def finish(self, core=None):
        if core is not None:
            try:
                core.wait_thumbnails()          # 裏のサムネイルのスレッドが残ったまま終わると、終了で固まることがある
            except Exception:
                pass
            for sid in self.made:
                st = core.get_stock(sid)
                if st is not None:
                    try:
                        core.delete_stock(st)
                    except Exception:
                        pass
        n = {s: sum(1 for r in self.rows if r["status"] == s) for s in ("PASS", "FAIL", "ERROR")}
        print("SUMMARY %s PASS %d FAIL %d ERROR %d" % (self.host, n["PASS"], n["FAIL"], n["ERROR"]))
        # 最後まで流れた印（実行役はこれが無ければ「途中で止まった」とする。自動点検 1209 No.4）
        if REG_OUT:
            with open(REG_OUT, "a", encoding="utf-8") as f:
                f.write(json.dumps({"host": self.host, "id": "__done__", "status": "DONE", "detail": len(self.rows)}) + "\n")
        return n


def near(a, b, tol):
    a = a if isinstance(a, (list, tuple)) else [a]
    b = b if isinstance(b, (list, tuple)) else [b]
    return len(a) == len(b) and all(abs(float(x) - float(y)) <= tol for x, y in zip(a, b))
