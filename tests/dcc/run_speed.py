# -*- coding: utf-8 -*-
"""ストックとペーストの速度を測る実行役（結果は _test\\matrix\\speed_<tag>.jsonl と .prof.txt）。
  python tests/dcc/run_speed.py [--tag before] [--only blender,maya,max,unreal,unity] [--stocks id,id]
Blender（画面なし）・mayapy・3dsmaxbatch は新しく起動する。Unreal / Unity は起動中のテスト用プロジェクトに流す（run_regression と同じ確認）。
テスト用のストックだけを使い、測るために作ったストックは最後に消す。"""
import argparse
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import run_regression as rr  # noqa: E402

# 代表のストック（すべて _test\stocks の中）
STOCKS = {
    "rig": "20261217_152559_15829d",      # ctrl_real_materials（Maya の実リグ: 骨 280・212 フレーム・材質 16・画像 22）
    "zoo": "20261216_234752_f09b52",      # zoo_maya_p2（マテリアル動物園: 材質 19・画像 10）
    "pc": "20261217_072624_3ce27b",       # pc_wave（Blender の頂点キャッシュ 441 頂点）
    "final": "20261217_084209_19d88d",    # final_blender（ライト 3・カメラ 1・材質 20・頂点キャッシュ・腕のリグ）
}
MATRIX = r"D:\StockPasteUSD\_test\matrix"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="before")
    ap.add_argument("--only", default="blender,maya,max,unreal,unity")
    ap.add_argument("--stocks", default=",".join(STOCKS.values()))
    ap.add_argument("--ops", default="paste,stock")
    a = ap.parse_args()
    out = os.path.join(MATRIX, "speed_%s.jsonl" % a.tag)
    probe = os.path.join(HERE, "speed_probe.py")
    only = a.only.split(",")
    base = dict(SPU_SPEED_OUT=out, SPU_SPEED_STOCKS=a.stocks, SPU_SPEED_OPS=a.ops, SPU_SPEED_TAG=a.tag, SPU_SPEED_FILE=probe,
                SPU_REG_OUT=out)
    for h in only:
        t = time.time()
        if h == "blender":
            text, to = rr.run_until_done([rr.EXE["blender"], "-b", "--factory-startup", "--python", probe],
                                         rr.clean_env(SPU_SPEED_HOST="blender", **base), 3600)
        elif h == "maya":
            text, to = rr.run_until_done([rr.EXE["mayapy"], probe], rr.clean_env(SPU_SPEED_HOST="maya", **base), 3600)
        elif h == "max":
            text, to = rr.run_until_done([rr.EXE["maxbatch"], probe], rr.clean_env(SPU_SPEED_HOST="max", **base), 3600)
        elif h == "unreal":
            c = rr._client()
            if not c.ping("unreal"):
                print("SKIP unreal（起動していない）")
                continue
            code = ("__speed_host__='unreal'\n__speed_out__=%r\n__speed_stocks__=%r\n__speed_ops__=%r\n__speed_tag__=%r\n"
                    "__speed_file__=%r\nimport os, unreal\n"
                    "_p = os.path.normcase(unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path()))\n"
                    # テスト用フォルダの中だけ（区切りまで見る: _test_backup などを通さない。assert は -O で消えるので if で止める）
                    "if not _p.startswith(os.path.normcase(%r) + os.sep):\n"
                    "    raise RuntimeError('テスト用のプロジェクトではない: ' + _p)\n"
                    "exec(open(__speed_file__, encoding='utf-8').read())" % (out, a.stocks, a.ops, a.tag, probe, rr.TEST_ROOT))
            r = c.execute("unreal", code, timeout=3600, undo=False)
            text, to = rr._result_text(r), False
        elif h == "unity":
            text, to = run_unity(a, out), False
        else:
            continue
        print("== %s %.0fs%s" % (h, time.time() - t, " 時間切れ" if to else ""))
        for line in text.splitlines():
            if line.startswith("SPEED") or "Error" in line or "Traceback" in line:
                print(line[:400])


def run_unity(a, out):
    c = rr._client()
    if not c.ping("unity"):
        return "SKIP unity（起動していない）"
    tmpl = open(os.path.join(HERE, "unity_speed.cs.txt"), encoding="utf-8").read()
    code = (tmpl.replace("__STOCKS__", rr.STOCKS).replace("__IDS__", a.stocks).replace("__OUT__", out)
            .replace("__TAG__", a.tag).replace("__TESTROOT__", rr.TEST_ROOT).replace("__OPS__", a.ops)
            .replace("__CLEARWANT__", os.environ.get("SPU_SPEED_CLEARWANT", "1")))
    r = c.execute("unity", code, timeout=3600)
    return rr._result_text(r)


if __name__ == "__main__":
    main()
