# -*- coding: utf-8 -*-
"""
USD の処理を、USD の Python（pxr）を持つ別のプロセスで行うためのワーカー。
Substance 3D Painter のように、Python に pxr が入っていないツールから usdproxy 経由で使う。

  起動: <pxr を持つ python> usdworker.py
  入力（stdin、1 行 1 件の JSON）:  {"fn": "prepare_import", "args": [...], "kw": {...}, "temp_dir": "..."}
  出力（stdout、1 行 1 件の JSON）: {"ok": true, "result": ...} / {"ok": false, "error": "..."}
"""
import io
import json
import os
import sys
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _conv(o):
    if isinstance(o, (set, tuple, frozenset)):
        return list(o)
    return str(o)


def main():
    out = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", line_buffering=True)
    inp = io.TextIOWrapper(sys.stdin.buffer, encoding="utf-8")
    sys.stdout = sys.stderr                    # usdkit の print が応答に混ざらないように
    from stock_paste_usd import usdkit
    out.write(json.dumps({"ok": True, "result": "ready"}) + "\n")
    for line in inp:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
            if req.get("fn") == "_quit":
                break
            if req.get("temp_dir"):
                usdkit.TEMP_DIR = req["temp_dir"]
            fn = getattr(usdkit, req["fn"])
            res = fn(*req.get("args", []), **req.get("kw", {}))
            out.write(json.dumps({"ok": True, "result": res}, default=_conv, ensure_ascii=False) + "\n")
        except Exception:
            out.write(json.dumps({"ok": False, "error": traceback.format_exc()}, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
