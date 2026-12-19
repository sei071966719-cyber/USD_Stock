# -*- coding: utf-8 -*-
"""回帰テストの実行役。一覧は tests/REGRESSION.md

  python tests/dcc/run_regression.py            普段（速い）: tests/test_*.py とインストーラのテストだけ（DCC を起動しない。数十秒）
  python tests/dcc/run_regression.py --full     リリース前: 上 + 各 DCC（Blender 画面なし・mayapy・3dsmaxbatch を
                                                 新しく起動。Unity / Unreal は起動中のテスト用プロジェクトにだけ流す）
  --only blender,maya,max,unity,unreal          DCC を選ぶ

ユーザーのシーン・プロジェクトは使わない:
- Blender / Maya / 3ds Max はテストのために別のプロセスを新しく起動する（起動中のものには触らない）
- Unity / Unreal は dcc-mcp のブリッジで流すが、開いているプロジェクトのパスに \\_test\\ が無ければ何もしない
- 保存先は D:\\StockPasteUSD\\_test\\stocks（SPU_REG_STOCKS）。ユーザーの設定ファイルには書かない
実行するプログラムの場所は環境変数で変えられる: SPU_PXR_PYTHON / SPU_BLENDER / SPU_MAYAPY / SPU_MAXBATCH / DCC_MCP_SRC
"""
import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
TESTS = os.path.join(REPO, "tests")
EXE = {
    "pxr": os.environ.get("SPU_PXR_PYTHON") or r"C:\Program Files\Blender Foundation\Blender 5.2\5.2\python\bin\python.exe",
    "blender": os.environ.get("SPU_BLENDER") or r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe",
    "mayapy": os.environ.get("SPU_MAYAPY") or r"C:\Program Files\Autodesk\Maya2026\bin\mayapy.exe",
    "maxbatch": os.environ.get("SPU_MAXBATCH") or r"C:\Program Files\Autodesk\3ds Max 2026\3dsmaxbatch.exe",
}
DCC_MCP_SRC = os.environ.get("DCC_MCP_SRC") or r"C:\tools\dcc-mcp\src"
STOCKS = os.environ.get("SPU_REG_STOCKS") or r"D:\StockPasteUSD\_test\stocks"
# Unity / Unreal は、開いているプロジェクトがこのフォルダの中のときだけ流す
# （自動点検 1209 No.5・1232 No.1: パスの途中に \_test\ があるだけの別のプロジェクトを、テスト用と見なさない）
TEST_ROOT = os.path.normcase(os.path.abspath(os.environ.get("SPU_REG_TESTROOT") or r"D:\StockPasteUSD\_test"))


def is_test_project(path):
    """path（プロジェクトのフォルダか .uproject）が TEST_ROOT の中か"""
    p = os.path.normcase(os.path.abspath(path or ""))
    return p.startswith(TEST_ROOT + os.sep)

_BAD_ENV = re.compile(r"^(PXR_|MAYA_|PYTHON|XBMLANGPATH|USD|OCIO)")   # Maya などから受け継ぐと Blender の USD が壊れる（CLAUDE.md）


def clean_env(**extra):
    env = {k: v for k, v in os.environ.items() if not _BAD_ENV.match(k) and not k.startswith("SPU_")}
    env.update({k: v for k, v in extra.items() if v is not None})
    env["SPU_REG_STOCKS"] = STOCKS
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUNBUFFERED"] = "1"      # 終了で固まったプロセスを止めても、印字（MADE など）が失われない
    return env


ROWS = []


def add(host, rid, status, detail=""):
    ROWS.append({"host": host, "id": rid, "status": status, "detail": str(detail)[:300]})
    print("%-5s %-8s %-40s %s" % (status, host, rid, str(detail)[:120]))


def run_fast():
    for f in sorted(glob.glob(os.path.join(TESTS, "test_*.py"))):
        name = os.path.basename(f)
        t0 = time.time()
        p = subprocess.run([EXE["pxr"], "-I", f], cwd=REPO, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", env=clean_env())
        last = (p.stdout.strip().splitlines() or [""])[-1]
        add("python", name, "PASS" if p.returncode == 0 else "FAIL",
            "%s (%.1fs)" % (last if p.returncode == 0 else (p.stderr.strip().splitlines() or [""])[-1], time.time() - t0))
    ps = os.path.join(TESTS, "test_install_files.ps1")
    if os.path.isfile(ps):
        p = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", ps], capture_output=True,
                           text=True, encoding="utf-8", errors="replace")
        add("ps", "test_install_files.ps1", "PASS" if p.returncode == 0 else "FAIL", (p.stdout.strip().splitlines() or [""])[-1])


def _collect(host, out):
    """結果のファイルを読む。(件数, 最後まで流れた印があるか)"""
    got, done = 0, False
    if os.path.isfile(out):
        with open(out, encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                if r.get("status") == "DONE":
                    done = True
                    continue
                add(host, r["id"], r["status"], r["detail"])
                got += 1
    return got, done


def _file_size(path):
    try:
        return os.path.getsize(path) if path else 0
    except OSError:
        return 0


def _has_done(out, start=0):
    """start バイト目より後ろ（今回の実行が足した分）に「最後まで流れた」印があるか。
    前の実行の印を拾わない（2026-12-19 自動レビュー 1833 No.3: 同じ結果ファイルに足していく速度測定で、残った印で 30 秒後に止めていた）"""
    try:
        with open(out, "rb") as f:
            f.seek(start)
            return b'"status": "DONE"' in f.read()
    except OSError:
        return False


def run_until_done(cmd, env, timeout, grace=30):
    """cmd を流し、終わるか、結果のファイル（SPU_REG_OUT）に「最後まで流れた」印が出るまで待つ。
    印が出たあと grace 秒たっても終わらなければ止める（mayapy は終了時に固まることがある。2026-12-19 の --full で 600 秒止まった）。
    戻り値: (標準出力＋標準エラー, 時間切れか)"""
    out = env.get("SPU_REG_OUT")
    start = _file_size(out)              # 起動する前の大きさ。これより後ろだけを見る
    logf = tempfile.TemporaryFile()
    p = subprocess.Popen(cmd, stdout=logf, stderr=subprocess.STDOUT, env=env)
    t0, t_done, timed_out = time.time(), None, False
    while p.poll() is None:
        time.sleep(1)
        if t_done is None and out and _has_done(out, start):
            t_done = time.time()
        if (t_done is not None and time.time() - t_done > grace) or time.time() - t0 > timeout:
            timed_out = t_done is None
            p.kill()
            p.wait()
            break
    logf.seek(0)
    text = logf.read().decode("utf-8", errors="replace")
    logf.close()
    return text, timed_out


def _proc(host, cmd, env, timeout):
    out = env["SPU_REG_OUT"]
    t0 = time.time()
    text, timed_out = run_until_done(cmd, env, timeout)
    tail = text.strip().splitlines()[-3:] + (["timeout %ds" % timeout] if timed_out else [])
    got, done = _collect(host, out)
    if not done:
        # 途中で落ちた・時間切れ: 残りのテストが流れていないので失敗にする（自動点検 1209 No.4。
        # mayapy の終了時の 0xC0000409 は、最後まで流れて印を書いたあとなので、ここには来ない）
        add(host, "(途中で止まった)", "ERROR", "%d 件で止まった: %s" % (got, " / ".join(tail)))
    print("      %s: %.0fs" % (host, time.time() - t0))


def _rig_env(work, host):
    """実リグの動きのテスト用の環境変数（基準値の JSON・書き出し先・使うストック）。基準が作れなければ {}（そのリグのテストだけ ERROR）"""
    try:
        rig_reference(work, RIG_STOCK)
    except Exception as e:
        add(host, "(リグの基準)", "ERROR", e)
        return {}
    return {"SPU_REG_RIGREF": os.path.join(work, "rigref_%s.json" % RIG_STOCK),
            "SPU_REG_RIGOUT": os.path.join(work, "rig_%s.json" % host), "SPU_REG_RIGSTOCK": RIG_STOCK}


ANIM = {}           # 「動きだけ貼る」のテスト用に Maya で作った動きだけのストック（{"id": ...}。最後に消す）


def make_anim_stock(work):
    """実リグ（Maya）を mayapy で貼り、動きだけのストックを作る（maya_anim_stock.py）。作れなければ ERROR を記録して None"""
    if "id" in ANIM:
        return ANIM["id"]
    ANIM["id"] = None
    try:
        # mayapy はときどき途中で止まる（2026-12-19 の --full で 2 回。単独で流すと毎回作れる）。作れなければ 1 回だけ流し直す（流し直したことは表示する）
        for attempt in range(2):
            text, _to = run_until_done([EXE["mayapy"], os.path.join(HERE, "maya_anim_stock.py"), RIG_STOCK],
                                       clean_env(SPU_REG_OUT=os.path.join(work, "anim_stock%d.jsonl" % attempt)), 900)
            m = re.search(r"MADE (\d{8}_\d{6}_\w+)", text)    # mayapy は終了時に落ちることがある（MADE を書いたあと）
            if m:
                break
            print("（動きだけのストック: mayapy で作れなかったので流し直します）")
        if m and os.path.isfile(os.path.join(STOCKS, "stocks", m.group(1), "stock.usdc")):
            ANIM["id"] = m.group(1)
        else:
            # mayapy の「Context data not found」の警告が大量に出て、原因の行が見えなくなるので除いて末尾を残す
            keep = [l for l in text.splitlines() if "Context data not found" not in l and l.strip()]
            add("maya", "(動きだけのストック)", "ERROR", "\n".join(keep[-12:])[-1500:])
    except Exception as e:
        add("maya", "(動きだけのストック)", "ERROR", repr(e))
    return ANIM["id"]


def _anim_env(work, host):
    sid = make_anim_stock(work)
    if not sid:
        return {}
    try:
        rig_reference(work, RIG_STOCK)
    except Exception:
        return {}                                        # _rig_env が ERROR を記録する
    return {"SPU_REG_ANIMSTOCK": sid, "SPU_REG_ANIMOUT": os.path.join(work, "anim_%s.json" % host)}


def _anim_check(work, host, rid, env, to_ref):
    out = env.get("SPU_REG_ANIMOUT")
    if not out:
        return
    if not os.path.isfile(out):
        return add(host, rid, "ERROR", "骨の位置が書き出されていない（*_paste_animation_dump の結果を参照）")
    with open(out, encoding="utf-8") as f:
        got = json.load(f)
    rig_compare(host, rid, rig_reference(work, RIG_STOCK), got, to_ref)


def _rig_check(work, host, rid, env, to_ref):
    out = env.get("SPU_REG_RIGOUT")
    if not out:
        return                                           # 基準が作れなかった（_rig_env が ERROR を記録済み）
    if not os.path.isfile(out):
        return add(host, rid, "ERROR", "骨の位置が書き出されていない（*_rig_motion_dump の結果を参照）")
    with open(out, encoding="utf-8") as f:
        got = json.load(f)
    rig_compare(host, rid, rig_reference(work, RIG_STOCK), got, to_ref)


def run_blender(work):
    f = os.path.join(HERE, "blender_regression.py")
    env = clean_env(SPU_REG_OUT=os.path.join(work, "blender.jsonl"),
                    **dict(_rig_env(work, "blender"), **_pc_env(work, "blender"), **_anim_env(work, "blender")))
    _proc("blender", [EXE["blender"], "-b", "--factory-startup", "--python", f], env, 900)
    _rig_check(work, "blender", "B07_rig_motion", env, lambda p: [p[0], p[2], -p[1]])      # Z-up・m → Y-up
    _pc_check(work, "blender", "B08_point_cache", env, lambda p: [p[0], p[2], -p[1]])
    _anim_check(work, "blender", "B09_paste_animation", env, lambda p: [p[0], p[2], -p[1]])


def run_maya(work):
    f = os.path.join(HERE, "maya_regression.py")
    env = clean_env(SPU_REG_OUT=os.path.join(work, "maya.jsonl"),
                    **dict(_rig_env(work, "maya"), **_pc_env(work, "maya"), **_anim_env(work, "maya")))
    _proc("maya", [EXE["mayapy"], f], env, 900)        # mayapy は終了時に 0xC0000409 で落ちることがある（結果は書き終えている）
    _rig_check(work, "maya", "M05_rig_motion", env, lambda p: [v / 100.0 for v in p])     # Y-up・cm
    _pc_check(work, "maya", "M06_point_cache", env, lambda p: [v / 100.0 for v in p])
    _anim_check(work, "maya", "M07_paste_animation", env, lambda p: [v / 100.0 for v in p])


def run_max(work):
    f = os.path.join(HERE, "max_regression.py")
    env = clean_env(SPU_REG_OUT=os.path.join(work, "max.jsonl"), SPU_REG_FILE=f,
                    **dict(_rig_env(work, "max"), **_pc_env(work, "max"), **_anim_env(work, "max")))
    _proc("max", [EXE["maxbatch"], f], env, 1200)
    _rig_check(work, "max", "X06_rig_motion", env, lambda p: [p[0], p[2], -p[1]])          # Z-up・m（x06 で m に直してある）
    _pc_check(work, "max", "X07_point_cache", env, lambda p: [p[0], p[2], -p[1]])
    _anim_check(work, "max", "X08_paste_animation", env, lambda p: [p[0], p[2], -p[1]])


def _client():
    if DCC_MCP_SRC not in sys.path:
        sys.path.insert(0, DCC_MCP_SRC)
    from dcc_mcp import client
    return client


def _result_text(resp):
    if not isinstance(resp, dict):
        return str(resp)
    for k in ("result", "value", "stdout", "output"):
        if resp.get(k):
            return str(resp.get(k)) + "\n" + str(resp.get("stdout") or "")
    return json.dumps(resp, ensure_ascii=False)


def _parse(host, text):
    n = 0
    for line in text.replace("\\n", "\n").splitlines():
        m = re.match(r"\s*'?RESULT (PASS|FAIL|ERROR) (\S+) ?(.*)", line)
        if m:
            add(host, m.group(2), m.group(1), m.group(3))
            n += 1
        elif "SKIP " in line:
            add(host, "(全体)", "SKIP", line.strip()[line.find("SKIP") + 5:])
            n += 1
    return n


def unity_test_project(c, host="unity"):
    """起動中の Unity のプロジェクトが TEST_ROOT の中ならそのフォルダ、違えば SKIP を記録して None。
    Unity に何かを送る前に毎回確かめる（自動点検 1209 No.1）"""
    if not c.ping("unity"):
        add(host, "(全体)", "SKIP", "Unity が起動していない")
        return None
    r = c.execute("unity", "return Application.dataPath;", timeout=300)
    data = _result_text(r).strip().splitlines()[0].strip("'\" ")
    proj = os.path.normpath(os.path.join(data, ".."))
    if not is_test_project(proj):
        add(host, "(全体)", "SKIP", "テスト用プロジェクト（%s の中）ではない: %s" % (TEST_ROOT, proj))
        return None
    return proj


def run_unity(work):
    try:
        c = _client()
        proj = unity_test_project(c)
        if proj is None:
            return
        dst = os.path.join(proj, "Assets", "Editor", "StockPasteUSD")
        if os.path.isdir(dst):        # 開発版の C# を入れる（テスト用プロジェクトだけ）
            for f in glob.glob(os.path.join(REPO, "unity", "*")):
                if os.path.isfile(f):
                    shutil.copy2(f, os.path.join(dst, os.path.basename(f)))
        rigref = _rig_env(work, "unity").get("SPU_REG_RIGREF", "")
        pce = _pc_env(work, "unity")
        code = (open(os.path.join(HERE, "unity_regression.cs.txt"), encoding="utf-8").read().replace("__STOCKS__", STOCKS)
                .replace("__REPO__", REPO).replace("__RIGSTOCK__", RIG_STOCK).replace("__RIGREF__", rigref).replace("__TESTROOT__", TEST_ROOT)
                .replace("__PCREF__", pce.get("SPU_REG_PCREF", "")).replace("__PCOUT__", pce.get("SPU_REG_PCOUT", ""))
                .replace("__PCSTOCK__", PC_STOCK))
        r = c.execute("unity", "AssetDatabase.Refresh();\n" + code, timeout=900)
        if not _parse("unity", _result_text(r)):
            add("unity", "(全体)", "ERROR", _result_text(r)[:300])
        m = re.search(r"RIGDUMP (\{.*?\}\})\s*(?:\\n|$)", _result_text(r).replace("\\n", "\n"), re.M)
        if m and rigref:
            # Unity は左手系 Y-up・m: USD の (x, y, z) = Unity の (−x, y, z)
            rig_compare("unity", "U10_rig_motion", rig_reference(work, RIG_STOCK), json.loads(m.group(1)), lambda p: [-p[0], p[1], p[2]])
        elif rigref:
            add("unity", "U10_rig_motion", "ERROR", "骨の位置が返ってこない")
        # Unity は左手系 Y-up・m: USD の (x, y, z) = Unity の (−x, y, z)
        _pc_check(work, "unity", "U11_point_cache", pce, lambda p: [-p[0], p[1], p[2]])
    except Exception as e:
        add("unity", "(全体)", "ERROR", repr(e))


_UNITY_PASTE_EXPORT = r'''
var F = System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Public;
var core = System.AppDomain.CurrentDomain.GetAssemblies().Select(a => a.GetType("StockPasteUsd.Core")).First(t => t != null);
var exT = System.AppDomain.CurrentDomain.GetAssemblies().Select(a => a.GetType("StockPasteUsd.Exporter")).First(t => t != null);
var old = SessionState.GetString("StockPasteUSD.RootOverride", "");
SessionState.SetString("StockPasteUSD.RootOverride", @"__STOCKS__");
try {
  System.Collections.IList list = (System.Collections.IList)core.GetMethod("List", F).Invoke(null, null);
  object meta = null; foreach (var m in list) if ((string)m.GetType().GetField("id").GetValue(m) == "__ID__") meta = m;
  if (meta == null) return "ERR no stock";
  var go = (GameObject)core.GetMethod("Paste", F).Invoke(null, new[] { meta });
  Selection.objects = new UnityEngine.Object[] { go };
  exT.GetField("NextName", F).SetValue(null, "__NAME__");
  exT.GetMethod("StockSelection", F).Invoke(null, null);
  var newest = System.IO.Directory.GetDirectories(System.IO.Path.Combine(@"__STOCKS__", "stocks")).OrderByDescending(d => d)
      .First(d => System.IO.File.Exists(System.IO.Path.Combine(d, "meta.json")) && System.IO.File.ReadAllText(System.IO.Path.Combine(d, "meta.json")).Contains("__NAME__"));
  UnityEngine.Object.DestroyImmediate(go);
  return "NEW " + System.IO.Path.GetFileName(newest);
} finally { SessionState.SetString("StockPasteUSD.RootOverride", old); }
'''


def run_maya_unity_maya(work):
    """共通言語の通し確認: Maya の SSS・コートの材質 → Unity に貼って書き出す → Maya で元のシェーダーに戻るか"""
    try:
        c = _client()
        if unity_test_project(c, "maya>unity>maya") is None:      # 貼る前に毎回確かめる（自動点検 1209 No.1）
            return
        f = os.path.join(HERE, "maya_unity_maya.py")
        env = clean_env(SPU_REG_OUT=os.path.join(work, "mum.jsonl"))
        text, _to = run_until_done([EXE["mayapy"], f, "make"], env, 600)
        m = re.search(r"MADE (\S+)", text)
        if not m:
            return add("maya>unity>maya", "MUM1_make_maya_stock", "ERROR", text[-300:])
        sid = m.group(1)
        name = "reg_from_unity_%d" % int(time.time())
        r = c.execute("unity", _UNITY_PASTE_EXPORT.replace("__STOCKS__", STOCKS).replace("__ID__", sid).replace("__NAME__", name), timeout=600)
        m2 = re.search(r"NEW (\S+)", _result_text(r))
        if not m2:
            return add("maya>unity>maya", "MUM2_unity_paste_export", "ERROR", _result_text(r)[:300])
        add("maya>unity>maya", "MUM2_unity_paste_export", "PASS", m2.group(1))
        _collect("maya>unity>maya", env["SPU_REG_OUT"])            # MUM1
        env2 = dict(env, SPU_REG_OUT=os.path.join(work, "mum_check.jsonl"))       # 確認は別のファイル（1209 No.4）
        text3, _to = run_until_done([EXE["mayapy"], f, "check", m2.group(1)], env2, 600)
        got, done = _collect("maya>unity>maya", env2["SPU_REG_OUT"])
        if not got or not done:
            add("maya>unity>maya", "MUM3_back_in_maya", "ERROR", "確認が最後まで流れていない: %s" % text3[-300:])
        shutil.rmtree(os.path.join(STOCKS, "stocks", sid), ignore_errors=True)       # テストで作った Maya のストック
    except Exception as e:
        add("maya>unity>maya", "(全体)", "ERROR", repr(e))


RIG_STOCK = "20261214_215153_7c92e7"            # Maya の実リグ（280 本・212 フレーム・24 fps。Blender / Maya / Max / Unity）
RIG_STOCK_CTRL = "20261217_152852_273585"       # 同じキャラ＋コントローラー（Unreal は Control Rig にベイクした結果を見る）
RIG_TOL_M = 0.001                               # 骨の位置の許容差 1 mm（元の USD との差）


def rig_reference(work, sid):
    """ストックの USD から、選んだ骨のワールド位置（m・Y-up）を pxr で計算する（rig_reference.py）"""
    """基準が作れない（ストックが無い・pxr が失敗・予定の骨やフレームが欠ける）ときは RuntimeError（自動点検 1232 No.3・No.5）"""
    out = os.path.join(work, "rigref_%s.json" % sid)
    if not os.path.isfile(out):
        usd = os.path.join(STOCKS, "stocks", sid, "stock.usdc")
        if not os.path.isfile(usd):
            raise RuntimeError("リグの基準のストックがありません: %s" % usd)
        p = subprocess.run([EXE["pxr"], "-I", os.path.join(HERE, "rig_reference.py"), usd, out], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", env=clean_env(), timeout=300)
        if p.returncode != 0 or not os.path.isfile(out):
            raise RuntimeError("リグの基準を計算できません: %s" % (p.stderr or p.stdout)[-300:])
    with open(out, encoding="utf-8") as f:
        ref = json.load(f)
    sys.path.insert(0, HERE)
    import rig_reference as _rr
    want = [label for label, _rx in _rr.PICK]
    lack = [l for l in want if l not in ref.get("joints", {})]
    lack += ["%s f%s" % (l, f) for l, J in ref.get("joints", {}).items() for f in _rr.FRAMES if str(f) not in J.get("pos", {})]
    if lack or list(ref.get("frames", [])) != list(_rr.FRAMES):
        raise RuntimeError("リグの基準に予定の骨・フレームが欠けています: %s" % lack)
    return ref


def _finite3(v):
    import math
    return isinstance(v, (list, tuple)) and len(v) == 3 and all(isinstance(x, (int, float)) and math.isfinite(x) for x in v)


def rig_compare(host, rid, ref, got, to_ref):
    """got[フレーム][骨の名前] = そのソフトの座標。to_ref で m・Y-up・右手系に直して比べる。
    骨が欠ける・座標が 3 つの有限の数でない（NaN など）は失敗（自動点検 1232 No.3・No.4）"""
    worst, where, missing, broken = 0.0, "", [], []
    if not ref.get("joints") or not ref.get("frames"):
        return add(host, rid, "ERROR", "基準に骨・フレームが無い")
    for label, J in ref["joints"].items():
        for f in ref["frames"]:
            want = J["pos"].get(str(f))
            g = (got.get(str(f)) or {}).get(J["name"])
            if g is None:
                missing.append(J["name"])
                continue
            if not _finite3(want) or not _finite3(g):
                broken.append("%s f%s %r" % (J["name"], f, g))
                continue
            p = to_ref(g)
            d = sum((a - b) ** 2 for a, b in zip(p, want)) ** 0.5
            if d > worst:
                worst, where = d, "%s f%s 期待 %s 実際 %s" % (label, f, [round(x, 4) for x in want], [round(x, 4) for x in p])
    n = len(ref["joints"]) * len(ref["frames"])
    if missing:
        return add(host, rid, "FAIL", "骨が見つからない: %s" % sorted(set(missing)))
    if broken:
        return add(host, rid, "FAIL", "座標が壊れている: %s" % broken[:3])
    detail = "%d 本 × %d フレーム、最大のずれ %.2f mm" % (len(ref["joints"]), len(ref["frames"]), worst * 1000)
    add(host, rid, "PASS" if worst <= RIG_TOL_M else "FAIL", detail + ("" if worst <= RIG_TOL_M else "（%s）" % where))
    return n


PC_STOCK = "20261217_072624_3ce27b"             # 頂点キャッシュ（Blender の波 441 頂点・24 フレーム・Z-up m）
PC_TOL_M = 0.0005                               # 頂点の位置の許容差 0.5 mm（float32 の PC2・ブレンドシェイプの差を見込む）


def pc_reference(work, sid=PC_STOCK):
    """ストックの USD から、頂点キャッシュのあるメッシュの頂点のワールド位置（m・Y-up）を pxr で計算する（pc_reference.py）"""
    out = os.path.join(work, "pcref_%s.json" % sid)
    if not os.path.isfile(out):
        usd = os.path.join(STOCKS, "stocks", sid, "stock.usdc")
        if not os.path.isfile(usd):
            raise RuntimeError("頂点キャッシュの基準のストックがありません: %s" % usd)
        p = subprocess.run([EXE["pxr"], "-I", os.path.join(HERE, "pc_reference.py"), usd, out], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", env=clean_env(), timeout=300)
        if p.returncode != 0 or not os.path.isfile(out):
            raise RuntimeError("頂点キャッシュの基準を計算できません: %s" % (p.stderr or p.stdout)[-300:])
    with open(out, encoding="utf-8") as f:
        return json.load(f)


def _pc_env(work, host):
    try:
        pc_reference(work)
    except Exception as e:
        add(host, "(頂点キャッシュの基準)", "ERROR", e)
        return {}
    return {"SPU_REG_PCREF": os.path.join(work, "pcref_%s.json" % PC_STOCK),
            "SPU_REG_PCOUT": os.path.join(work, "pc_%s.json" % host), "SPU_REG_PCSTOCK": PC_STOCK}


def _pc_check(work, host, rid, env, to_ref):
    out = env.get("SPU_REG_PCOUT")
    if not out:
        return
    if not os.path.isfile(out):
        return add(host, rid, "ERROR", "頂点の位置が書き出されていない（*_point_cache_dump の結果を参照）")
    with open(out, encoding="utf-8") as f:
        got = json.load(f)
    pc_compare(host, rid, pc_reference(work), got, to_ref)


def pc_compare(host, rid, ref, got, to_ref):
    """got[メッシュ名][フレーム] = そのソフトの頂点の位置の一覧。ソフトによって頂点を分ける（Unity は UV の継ぎ目で増える）ので、
    最初のフレームでいちばん近い基準の頂点に対応付け、各フレームでその頂点との距離を見る。
    基準の頂点が全部どれかに対応すること・座標が有限であることも確かめる"""
    worst, where = 0.0, ""
    for n, M in ref["meshes"].items():
        G = got.get(n)
        if not G:
            return add(host, rid, "FAIL", "メッシュが無い: %s" % n)
        f0 = str(ref["frames"][0])
        for f in ref["frames"]:
            g = G.get(str(f))
            if not g or len(g) != len(G.get(f0) or []):
                return add(host, rid, "FAIL", "%s f%s の頂点が無い・数が変わる" % (n, f))
            if not all(_finite3(p) for p in g):
                return add(host, rid, "FAIL", "%s f%s の座標が壊れている" % (n, f))
        R0 = M["pts"][f0]
        pairs = []
        for i, p in enumerate(G[f0]):
            q = to_ref(p)
            j = min(range(len(R0)), key=lambda k: (R0[k][0] - q[0]) ** 2 + (R0[k][1] - q[1]) ** 2 + (R0[k][2] - q[2]) ** 2)
            pairs.append((i, j))
        lack = len(R0) - len(set(j for _, j in pairs))
        if lack:
            return add(host, rid, "FAIL", "%s: 基準の頂点 %d / %d 個に対応する頂点が無い" % (n, lack, len(R0)))
        for f in ref["frames"]:
            Rf, Gf = M["pts"][str(f)], G[str(f)]
            for i, j in pairs:
                q = to_ref(Gf[i])
                d = sum((a - b) ** 2 for a, b in zip(q, Rf[j])) ** 0.5
                if d > worst:
                    worst, where = d, "%s 頂点 %d f%s 期待 %s 実際 %s" % (n, j, f, [round(x, 4) for x in Rf[j]], [round(x, 4) for x in q])
    detail = "%d メッシュ × %d フレーム、最大のずれ %.3f mm" % (len(ref["meshes"]), len(ref["frames"]), worst * 1000)
    add(host, rid, "PASS" if worst <= PC_TOL_M else "FAIL", detail + ("" if worst <= PC_TOL_M else "（%s）" % where))


def run_unreal_rig(work, sid=RIG_STOCK_CTRL, rid="E05_rig_motion_control_rig", control_rig=True):
    """Unreal: 実リグを貼って Control Rig にベイクした結果を、Sequencer でフレームごとに読んで元の USD と比べる。
    Sequencer の評価は Unreal が前面のときしか進まないので、測る間だけ前面に出し、終わったら元のウィンドウに戻す"""
    try:
        import ctypes
        c = _client()
        if not c.ping("unreal"):
            return add("unreal", rid, "SKIP", "Unreal のテスト用プロジェクトが起動していない")
        if UE_SKIP:
            return add("unreal", rid, "SKIP", "テスト用 Unreal のメモリが多い（再起動してから流す）")
        ref = rig_reference(work, sid)
        names = [J["name"] for J in ref["joints"].values()]
        r = c.execute("unreal", "exec(open(%r, encoding='utf-8').read())\nrig_setup(%r, %r, %r, %r)" % (
            os.path.join(HERE, "unreal_rig.py"), sid, os.path.join(HERE, "_reg.py"), TEST_ROOT, control_rig), timeout=900, undo=False)
        txt = _result_text(r)
        if "OK" not in txt:
            if "SKIP" not in txt:
                c.execute("unreal", "rig_close()", timeout=600, undo=False)      # 貼ったアセットを消す
            st = "SKIP" if "SKIP" in txt else "FAIL" if "FAIL" in txt else "ERROR"
            return add("unreal", rid, st, txt[:300])
        from dcc_mcp import winutil
        wins = [w for w in winutil.list_windows("Unreal Editor")]
        from ctypes import wintypes
        user32 = ctypes.WinDLL("user32", use_last_error=True)       # 型を決めた自分用（64 bit のウィンドウハンドルを int で渡すと変換できない）
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        prev = user32.GetForegroundWindow()
        got = {}
        try:
            if wins:
                winutil._bring_to_front(wins[0]["hwnd"])
            for k, f in enumerate(ref["frames"]):
                prev_pos = got.get(str(ref["frames"][k - 1])) if k else None
                # 基準で前のフレームから 1 mm 以上動く骨（その骨が動くまで待つ。動かない区間なら待たない）
                movers = [J["name"] for J in ref["joints"].values() if k and
                          sum((a - b) ** 2 for a, b in zip(J["pos"][str(f)], J["pos"][str(ref["frames"][k - 1])])) ** 0.5 > 0.001]
                c.execute("unreal", "rig_set(%d)" % f, timeout=60, undo=False)
                out = os.path.join(work, "ue_rig_%d.json" % f)
                for n_try in range(60):                     # 評価は次の tick。時刻が合って、動くはずの骨が前のフレームから動くまで待つ
                    time.sleep(0.25)
                    c.execute("unreal", "import json\njson.dump(rig_read(%r), open(%r, 'w'))" % (names, out), timeout=60, undo=False)
                    d = json.load(open(out, encoding="utf-8"))
                    if int(d["time"]) == f and (prev_pos is None or not movers or any(d["pos"].get(n) != prev_pos.get(n) for n in movers)):
                        break
                    if n_try % 8 == 7:                     # 評価が止まっている（前面でなくなった等）: 前面に出し直して時刻を設定し直す
                        if wins:
                            winutil._bring_to_front(wins[0]["hwnd"])
                        c.execute("unreal", "rig_set(%d)" % f, timeout=60, undo=False)
                else:
                    # 待ち切れなかった: 別のフレームの座標を、このフレームの結果にしない（自動点検 1625 No.2）
                    stuck = [n for n in movers if prev_pos and d["pos"].get(n) == prev_pos.get(n)]
                    return add("unreal", rid, "ERROR", "f%d に進まない（読めた時刻 %s・動かない骨 %s）" % (f, d["time"], stuck[:3]))
                got[str(f)] = d["pos"]
        finally:
            c.execute("unreal", "rig_close()", timeout=600, undo=False)
            if prev:
                user32.SetForegroundWindow(prev)
        # UE は cm・Z-up・左手系: USD（Y-up・右手系）の (x, y, z) m = UE (x, z, y) / 100（実測 2026-12-19: 腰 (−2.64, 366.92, 12.2) ⇔ (−0.026, 0.122, 3.669)）
        rig_compare("unreal", rid, ref, got, lambda p: [p[0] / 100.0, p[2] / 100.0, p[1] / 100.0])
    except Exception as e:
        import traceback
        add("unreal", rid, "ERROR", repr(e) + traceback.format_exc()[-300:])


UE_ACC_STEPS = ["model", "skin", "camera", "light", "material", "geocache"]   # Control Rig は位置が基準外で原因調査中（要確認）なので入れない


def run_ue_accuracy(work):
    """Unreal 5.7 の貼り付け精度（tests/dcc/ue_accuracy.py。ue57_accuracy.md の合格案）。手順ごとに 1 行:
    全部の項目が「合格」か「仕様の制限」なら PASS、「不合格」が 1 つでもあれば FAIL。
    Python から読めない項目（Geometry Cache の頂点など、備考に「API が無い」）は数えない"""
    try:
        if not _client().ping("unreal"):
            return add("unreal", "E09_accuracy", "SKIP", "Unreal のテスト用プロジェクトが起動していない")
        if UE_SKIP:
            return add("unreal", "E09_accuracy", "SKIP", "テスト用 Unreal のメモリが多い（再起動してから流す）")
        out = os.path.join(work, "ue_accuracy")
        p = subprocess.run([EXE["pxr"], "-I", "-X", "utf8", os.path.join(HERE, "ue_accuracy.py")] + UE_ACC_STEPS + ["--out", out],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=clean_env(), timeout=3600)
        path = os.path.join(out, "results.json")
        if not os.path.isfile(path):
            return add("unreal", "E09_accuracy", "ERROR", (p.stderr or p.stdout)[-400:])
        rows = json.load(open(path, encoding="utf-8"))
        by = {}
        for r in rows:
            if r["合否"] == "欠測" and "API が無い" in r["備考"]:
                continue
            by.setdefault(r["機能"], []).append(r)
        for feat, rs in by.items():
            bad = [r for r in rs if r["合否"] not in ("合格", "仕様の制限")]
            spec = [r for r in rs if r["合否"] == "仕様の制限"]
            st = "PASS" if not bad else ("ERROR" if any(r["合否"] == "欠測" for r in bad) else "FAIL")
            detail = "%d 項目%s" % (len(rs), "（仕様の制限 %d）" % len(spec) if spec else "")
            if bad:
                detail += "・基準外: " + " / ".join("%s %s" % (r["項目"], r["差"]) for r in bad[:3])
            add("unreal", "E09_accuracy_%s" % feat, st, detail)
    except Exception as e:
        import traceback
        add("unreal", "E09_accuracy", "ERROR", repr(e) + traceback.format_exc()[-300:])


UE_SKIP = []
UE_MEM_LIMIT_MB = 20000    # テスト用 Unreal のメモリがこれを超えていたら流さない（貼ったアセットを消しても 1 回の --full で約 3 GB 残る。
                            # 2026-12-19 に 30 GB を超えて PC のメモリが足りなくなり、実行が止められた）


def unreal_mem_mb():
    """テスト用プロジェクト（TEST_ROOT の中の .uproject）を開いている UnrealEditor のメモリ（MB）。
    ほかのプロジェクトの Unreal は数えない（自動点検 1625 No.3）"""
    root = TEST_ROOT.replace("'", "''")
    p = subprocess.run(["powershell", "-NoProfile", "-Command",
                        ("$r = '__ROOT__'; $ids = Get-CimInstance Win32_Process -Filter \"Name='UnrealEditor.exe'\" | "
                         "? { $_.CommandLine -and $_.CommandLine.ToLower().Contains($r.ToLower()) } | ForEach-Object { $_.ProcessId }; "
                         "if ($ids) { (Get-Process -Id $ids | Measure-Object PrivateMemorySize64 -Sum).Sum } else { 0 }").replace("__ROOT__", root)],
                       capture_output=True, text=True)
    try:
        return int(p.stdout.strip() or 0) / 1048576.0
    except ValueError:
        return 0.0


def run_unreal(work):
    try:
        c = _client()
        if not c.ping("unreal"):
            return add("unreal", "(全体)", "SKIP", "Unreal のテスト用プロジェクトが起動していない")
        mb = unreal_mem_mb()
        if mb > UE_MEM_LIMIT_MB:
            UE_SKIP.append(mb)
            return add("unreal", "(全体)", "SKIP", "テスト用 Unreal のメモリが %.0f MB（%d MB 超え）。Unreal を再起動してから流す" % (mb, UE_MEM_LIMIT_MB))
        out = os.path.join(work, "unreal.jsonl")
        f = os.path.join(HERE, "unreal_regression.py")
        code = ("__reg_file__ = %r\n__reg_out__ = %r\n__reg_testroot__ = %r\nexec(open(__reg_file__, encoding='utf-8').read())"
                % (f, out, TEST_ROOT))
        r = c.execute("unreal", code, timeout=1200, undo=False)
        got, done = _collect("unreal", out)
        if not done and not _parse("unreal", _result_text(r)):
            add("unreal", "(途中で止まった)", "ERROR", "%d 件で止まった: %s" % (got, _result_text(r)[:300]))
    except Exception as e:
        add("unreal", "(全体)", "ERROR", repr(e))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--only", default="")
    ap.add_argument("--strict", action="store_true",
                    help="リリース前の確認用: SKIP（DCC が起動していない・メモリが多いなど）が 1 件でもあれば未完了（終了コード 3）")
    a = ap.parse_args()
    # 書き間違えた DCC 名は、流さずに成功扱いにしない（Codex 通し点検 1219 No.8: --only mayaa が終了コード 0 だった）
    hosts = {"blender", "maya", "max", "unity", "unreal"}
    bad = sorted(set(x for x in a.only.split(",") if x) - hosts)
    if bad:
        print("--only に知らない名前があります: %s（使える名前: %s）" % (", ".join(bad), ", ".join(sorted(hosts))))
        sys.exit(2)
    if a.only and not a.full:
        print("--only は --full と一緒に使ってください（DCC のテストは --full のときだけ流れます）")
        sys.exit(2)
    t0 = time.time()
    work = tempfile.mkdtemp(prefix="spu_regression_")
    run_fast()
    if a.full:
        only = set(x for x in a.only.split(",") if x) or hosts
        if "blender" in only:
            run_blender(work)
        if "maya" in only:
            run_maya(work)
        if "max" in only:
            run_max(work)
        if "unity" in only:
            run_unity(work)
            if "maya" in only:
                run_maya_unity_maya(work)
        if "unreal" in only:
            run_unreal(work)
            run_unreal_rig(work)
            run_unreal_rig(work, RIG_STOCK, "E06_rig_motion_anim_only", control_rig=False)
            run_ue_accuracy(work)
        if ANIM.get("id"):                                   # テストで作った動きだけのストック
            shutil.rmtree(os.path.join(STOCKS, "stocks", ANIM["id"]), ignore_errors=True)
    n = {s: sum(1 for r in ROWS if r["status"] == s) for s in ("PASS", "FAIL", "ERROR", "SKIP")}
    print("\n合計 %d 件: PASS %d / FAIL %d / ERROR %d / SKIP %d  (%.0f 秒)" % (len(ROWS), n["PASS"], n["FAIL"], n["ERROR"], n["SKIP"], time.time() - t0))
    with open(os.path.join(work, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(ROWS, f, ensure_ascii=False, indent=1)
    print("結果: %s" % os.path.join(work, "summary.json"))
    shutil.rmtree(work, ignore_errors=True) if not (n["FAIL"] or n["ERROR"]) and not a.full else None
    if n["FAIL"] or n["ERROR"]:
        sys.exit(1)
    if a.strict and n["SKIP"]:
        print("未完了: SKIP が %d 件あります（--strict）" % n["SKIP"])
        sys.exit(3)
    sys.exit(0)


if __name__ == "__main__":
    main()
