# -*- coding: utf-8 -*-
"""ストックとペーストの速度を、段階ごとに測る（各 DCC の中で流す。tests/dcc/run_speed.py が起動する）。
- 開発版の core / host を読む（_reg.py の reg_load。保存先はテスト用）
- 段階: core が呼ぶ usdkit / lights / host の関数を時間を測る包みに差し替える（いちばん外側の呼び出しだけ数える）
- 詳細: cProfile の累積時間の上位を <出力>.prof.txt に
- 結果: 1 行 1 件の JSON を SPU_SPEED_OUT に足す {"host","stock","op","total","stages":{名前: 秒}}
環境変数: SPU_SPEED_OUT（必須）・SPU_SPEED_STOCKS（ストックの ID をカンマ区切り）・SPU_SPEED_OPS（paste,stock）・SPU_SPEED_TAG
"""
import cProfile
import io
import json
import os
import pstats
import sys
import time

HOST = globals().get("__speed_host__") or os.environ.get("SPU_SPEED_HOST")
OUT = globals().get("__speed_out__") or os.environ.get("SPU_SPEED_OUT")
STOCK_IDS = [s for s in (globals().get("__speed_stocks__") or os.environ.get("SPU_SPEED_STOCKS") or "").split(",") if s]
OPS = (globals().get("__speed_ops__") or os.environ.get("SPU_SPEED_OPS") or "paste,stock").split(",")
TAG = globals().get("__speed_tag__") or os.environ.get("SPU_SPEED_TAG") or "before"
HERE = os.path.dirname(os.path.abspath(globals().get("__speed_file__") or os.environ.get("SPU_SPEED_FILE") or __file__))
if HOST == "maya":
    import maya.standalone
    try:
        maya.standalone.initialize(name="python")
    except Exception:
        pass
    from maya import cmds as _cmds
    _cmds.loadPlugin("mayaUsdPlugin", quiet=True)

__reg_file__ = os.path.join(HERE, "_reg.py")
exec(open(__reg_file__, encoding="utf-8").read())
core, host = reg_load(HOST)
from stock_paste_usd import usdkit, lights  # noqa: E402

STAGES = {}
_depth = [0]


def _wrap(mod, name, label):
    f = getattr(mod, name, None)
    if f is None or getattr(f, "_spu_timed", False):
        return

    def g(*a, **k):
        _depth[0] += 1
        t = time.perf_counter()
        try:
            return f(*a, **k)
        finally:
            _depth[0] -= 1
            if _depth[0] == 0:
                STAGES[label] = STAGES.get(label, 0.0) + time.perf_counter() - t
    g._spu_timed = True
    setattr(mod, name, g)


for n in ("prepare_import", "read_materials", "finalize_stock", "write_mesh_extras", "write_visible_layer",
          "stage_info", "instance_groups", "remove_temp", "strip_to_animation"):
    _wrap(usdkit, n, "usdkit." + n)
for n in ("read_lights", "strip_file", "write_lights", "lights_json"):
    _wrap(lights, n, "lights." + n)
for n in ("selection_names", "export_usd", "import_usd", "apply_controls", "render_thumbnail", "set_time_range",
          "up_and_mpu", "working_space", "texture_search_dirs", "scene_name"):
    _wrap(host, n, "host." + n)
for n in ("_thumbnail_async", "_materials_json", "_write_json", "_refresh_ui", "notify"):
    _wrap(core, n, "core." + n)
core.notify = lambda *a, **k: None
LOGS = []
_log0 = core.log
core.log = lambda m: (LOGS.append(str(m)[:300]), _log0(m))


# ---------------- ソフトごとの「新しい空のシーン」と「貼った物を選ぶ」 ----------------
def fresh():
    if HOST == "blender":
        import bpy
        bpy.ops.wm.read_factory_settings(use_empty=True)
    elif HOST == "maya":
        from maya import cmds
        cmds.file(new=True, force=True)
    elif HOST == "max":
        from pymxs import runtime as rt
        rt.resetMaxFile(rt.Name("noPrompt"))
    elif HOST == "unreal":
        import unreal
        # テスト用のプロジェクト（D:\StockPasteUSD\_test の中）だけ。区切りまで見る・assert にしない（-O で消える。自動レビュー 1833 No.1）
        root = os.path.normcase(os.path.abspath(os.environ.get("SPU_REG_TESTROOT") or r"D:\StockPasteUSD\_test")) + os.sep
        proj = os.path.normcase(unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path()))
        if not proj.startswith(root):
            raise RuntimeError("テスト用のプロジェクトではない: %s" % proj)
        lv = "/Game/Speed/L_%d" % (int(time.time() * 1000) % 100000000)
        if not unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).new_level(lv):
            raise RuntimeError("新しいレベルを作れない")


def select_pasted(new):
    if HOST == "blender":
        import bpy
        vl = bpy.context.view_layer
        objs = [o for o in vl.objects]
        for o in objs:
            try:
                o.select_set(True)
            except RuntimeError:
                pass
        if objs:
            vl.objects.active = objs[0]
    elif HOST == "maya":
        from maya import cmds
        tops = cmds.ls(assemblies=True, long=True)
        cams = set(cmds.listRelatives(cmds.ls(type="camera"), parent=True, fullPath=True) or [])
        startup = set("|" + c for c in ("persp", "top", "front", "side"))
        cmds.select([t for t in tops if t not in startup], replace=True)
    elif HOST == "max":
        from pymxs import runtime as rt
        rt.select(rt.objects)
    elif HOST == "unreal":
        import unreal
        eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
        eas.set_selected_level_actors([a for a in eas.get_all_level_actors()
                                       if not isinstance(a, (unreal.WorldSettings,)) and "Brush" not in a.get_class().get_name()])


def profiled(fn):
    STAGES.clear()
    del LOGS[:]
    pr = cProfile.Profile()
    t = time.perf_counter()
    pr.enable()
    try:
        r = fn()
    finally:
        pr.disable()
    total = time.perf_counter() - t
    s = io.StringIO()
    st = pstats.Stats(pr, stream=s)
    st.sort_stats("cumulative").print_stats(45)
    s.write("\n---- tottime ----\n")
    st.sort_stats("tottime").print_stats(30)
    return r, total, dict(STAGES), s.getvalue()


def emit(sid, op, total, stages, prof, extra=None):
    row = {"host": HOST, "tag": TAG, "stock": sid, "op": op, "total": round(total, 3),
           "stages": {k: round(v, 3) for k, v in sorted(stages.items(), key=lambda x: -x[1])},
           "log": [l for l in LOGS if "時間" in l or "s /" in l or "秒" in l][-8:]}
    row.update(extra or {})
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    with open("%s.%s.%s.%s.%s.prof.txt" % (OUT, HOST, TAG, sid, op), "w", encoding="utf-8") as f:
        f.write(prof)
    print("SPEED %s %s %s %.2fs %s" % (HOST, sid, op, total, row["stages"]))


made = []
try:
    # 1 回目だけ掛かるもの（プラグインの読み込み・pxr の初期化）を測る対象から外す: 小さいストックを 1 回貼っておく
    fresh()
    warm = core.get_stock("20261219_110515_8ef0f0")
    if warm is not None:
        core.paste_stock(warm, quiet=True)
    for sid in STOCK_IDS:
        st = core.get_stock(sid)
        if st is None:
            emit(sid, "paste", 0.0, {}, "", {"error": "ストックがない"})
            continue
        fresh()
        new, total, stages, prof = profiled(lambda: core.paste_stock(st, quiet=True))
        emit(sid, "paste", total, stages, prof, {"n_new": len(new or [])})
        if "stock" in OPS:
            select_pasted(new)
            ns, total, stages, prof = profiled(lambda: core.stock_copy("speed_" + sid))
            if ns is not None:
                made.append(ns.id)
            core.wait_thumbnails(120)
            emit(sid, "stock", total, stages, prof, {"made": getattr(ns, "id", None)})
finally:
    for mid in made:
        s_ = core.get_stock(mid)
        if s_ is not None:
            core.delete_stock(s_)
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(json.dumps({"host": HOST, "op": "__done__", "status": "DONE"}) + "\n")
