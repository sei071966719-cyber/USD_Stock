# -*- coding: utf-8 -*-
"""Unreal の実リグの動きのテスト（run_regression.py --full が dcc-mcp で呼ぶ関数を定義するだけ）。
Sequencer の評価は Unreal のウィンドウが前面のときしか進まないので、実行役が前面に出してから
rig_set(フレーム) → （次の呼び出しで）rig_read() と 2 回に分けて読む。テスト用プロジェクトでだけ動く。"""
import os
import time

import unreal

_LSE = unreal.LevelSequenceEditorBlueprintLibrary
_RIG = {}


def is_test_project(test_root):
    """開いているプロジェクトが test_root（D:\\StockPasteUSD\\_test）の中か（自動点検 1209 No.5・1232 No.1）"""
    proj = os.path.normcase(os.path.abspath(unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path())))
    return proj.startswith(os.path.normcase(os.path.abspath(test_root)) + os.sep), proj


_PASTE_ROOT = "/Game/StockPasteUSD"


def paste_folders():
    """貼り付けが作るアセットのフォルダの一覧（/Game/StockPasteUSD の直下）"""
    ar = unreal.AssetRegistryHelpers.get_asset_registry()
    return set(str(p) for p in ar.get_sub_paths(_PASTE_ROOT, False))


def paste_tracked(core, st, created):
    """st を貼り、その貼り付けの間に増えたフォルダを created に足す（片付けはこれだけを消す。自動点検 1606 No.5）"""
    before = paste_folders()
    try:
        return core.paste_stock(st, quiet=True)
    finally:
        created.update(paste_folders() - before)


def to_empty_level():
    """空の新しいレベルに移る。移れたら True（移れないまま片付けると、開いているレベルが使うアセットを消してしまう。1606 No.4）"""
    lv = "/Game/Reg/L_empty_%d" % (int(time.time() * 1000) % 100000000)
    ok = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).new_level(lv)
    return bool(ok) and unreal.EditorLevelLibrary.get_editor_world().get_path_name().startswith(lv)


def cleanup_pastes(created):
    """テストの貼り付けが作ったアセットのフォルダ（paste_tracked が記録したもの）を消す。保存したもの（ディスクにある）は残す。
    消さないと、実リグを何度も貼るうちにエディターのメモリが 30 GB を超えた（2026-12-19 の --full がメモリ不足で止まった）"""
    content = unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_content_dir())
    n = 0
    for p in sorted(created):
        if os.path.isdir(os.path.join(content, p[len("/Game/"):].replace("/", os.sep))):
            continue                                    # ディスクにあるもの（保存したもの）は残す
        if unreal.EditorAssetLibrary.delete_directory(p):
            n += 1
    unreal.SystemLibrary.collect_garbage()
    return n


def rig_setup(sid, reg_file, test_root, control_rig):
    """新しいレベルに sid を貼り、Sequencer で開く。
    control_rig=True: Control Rig のトラックがあることを確かめ、元のアニメーションのトラックを止める（Control Rig だけで動くか測る。
    止めないと、ベイクに失敗しても元のアニメーションで骨が合ってしまう。自動点検 1232 No.2 で再現）"""
    ok, proj = is_test_project(test_root)
    if not ok:
        return "SKIP テスト用プロジェクト（%s の中）ではない: %s" % (test_root, proj)
    g = {"__reg_file__": reg_file}
    exec(open(reg_file, encoding="utf-8").read(), g)
    core, _host = g["reg_load"]("unreal")
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    _RIG.clear()
    _RIG["created"] = set()
    lv ="/Game/Reg/L_rig_%d" % (int(time.time() * 1000) % 100000000)
    if not les.new_level(lv) or not unreal.EditorLevelLibrary.get_editor_world().get_path_name().startswith(lv):
        return "ERROR 新しいレベルを作れない（今のレベルには貼らない）"
    st = core.get_stock(sid)
    if st is None:
        return "ERROR テスト用ストックがありません: %s" % sid
    t0 = time.time()
    paste_tracked(core, st, _RIG["created"])
    acts = eas.get_all_level_actors()
    seqa = [a for a in acts if isinstance(a, unreal.LevelSequenceActor)]
    skm = [c for a in acts for c in a.get_components_by_class(unreal.SkeletalMeshComponent)]
    if len(seqa) != 1 or not skm:
        return "ERROR シーケンス %d 個・スケルタルメッシュ %d 個" % (len(seqa), len(skm))
    seq = seqa[0].get_sequence()
    tracks = [t for b in seq.get_bindings() for t in b.get_tracks()]
    cr = [t for t in tracks if isinstance(t, unreal.MovieSceneControlRigParameterTrack)]
    anim = [t for t in tracks if isinstance(t, unreal.MovieSceneSkeletalAnimationTrack)]
    note = "Control Rig %d・アニメ %d" % (len(cr), len(anim))
    if control_rig:
        if not cr or not any(t.get_sections() for t in cr):
            return "FAIL Control Rig のトラック（ベイクしたキー）が無い（%s）" % note
        for t in anim:
            for s in t.get_sections():
                s.set_is_active(False)                 # 元のアニメーションを止める（テスト用のレベルのシーケンスだけ）
    elif not anim and not cr:
        return "FAIL アニメーションのトラックが無い"
    _LSE.open_level_sequence(seq)
    _RIG.update(comp=skm[0],names=[str(skm[0].get_bone_name(i)) for i in range(skm[0].get_num_bones())])
    return "OK %.1fs %s" % (time.time() - t0, note)


def rig_set(frame):
    _LSE.set_current_time(int(frame))
    return _LSE.get_current_time()


def rig_read(leaf_names):
    """骨の名前（USD の名前の最後の要素）→ ワールド位置（cm, UE の座標）"""
    c = _RIG["comp"]
    out = {}
    for n in leaf_names:
        hit = [b for b in _RIG["names"] if b == n or b.endswith(":" + n)]
        if not hit:
            out[n] = None
            continue
        p = c.get_socket_location(hit[0])
        out[n] = [p.x, p.y, p.z]
    return {"time": _LSE.get_current_time(), "pos": out}


def rig_close():
    """Sequencer を閉じ、空のレベルに移ってから、このテストの貼り付けのアセットを消す"""
    try:
        _LSE.close_level_sequence()
    except Exception:
        pass
    n = 0
    if _RIG.get("created"):
        if not to_empty_level():
            _RIG.clear()
            return "ERROR 空のレベルに移れないので、貼ったアセットを消さない"
        n = cleanup_pastes(_RIG["created"])
    _RIG.clear()
    return "closed（消したフォルダ %d）" % n
