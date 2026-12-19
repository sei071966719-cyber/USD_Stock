# -*- coding: utf-8 -*-
"""Unreal の回帰テスト（tests/dcc/run_regression.py が dcc-mcp の Unreal ブリッジで流す）。
テスト用プロジェクト（__reg_testroot__ = D:\\StockPasteUSD\\_test の中）でなければ何もしない。
レベルは /Game/Reg に新しく作る（保存しない。作れなければそのテストは失敗にして、今のレベルには貼らない）
一覧は tests/REGRESSION.md"""
import os
import time
import unreal

_root = os.path.normcase(os.path.abspath(globals().get("__reg_testroot__") or r"D:\StockPasteUSD\_test"))
_proj = os.path.normcase(os.path.abspath(unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path())))
if not _proj.startswith(_root + os.sep):
    print("SKIP unreal テスト用プロジェクト（%s の中）ではない: %s" % (_root, _proj))
else:
    exec(open(os.path.join(os.path.dirname(__reg_file__), "_reg.py"), encoding="utf-8").read())  # noqa: F821
    core, host = reg_load("unreal")
    R = Reg("unreal")
    _rig = {}
    exec(open(os.path.join(os.path.dirname(__reg_file__), "unreal_rig.py"), encoding="utf-8").read(), _rig)  # noqa: F821
    _created = set()             # このテストの貼り付けが作ったアセットのフォルダ（最後にこれだけ消す）
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    eas = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    LOGS = []
    _log = core.log
    core.log = lambda m: (LOGS.append(str(m)), _log(m))

    def fresh(tag):
        lv = "/Game/Reg/L_%s_%d" % (tag, int(time.time() * 1000) % 100000000)
        ok = les.new_level(lv)
        assert ok and unreal.EditorLevelLibrary.get_editor_world().get_path_name().startswith(lv), \
            "新しいレベルを作れない（今のレベルには貼らない）"

    def paste(sid):
        st = core.get_stock(sid)
        assert st is not None, "テスト用ストックがありません: %s" % sid
        return _rig["paste_tracked"](core, st, _created)

    # E01 / P7-5: Maya のストックでレベルシーケンスが 2 つ置かれた
    def e01():
        fresh("seq")
        paste("20261219_110515_8ef0f0")
        seqs = [a for a in eas.get_all_level_actors() if isinstance(a, unreal.LevelSequenceActor)]
        assert len(seqs) == 1, "シーケンス %d 個" % len(seqs)
    R.run("E01_single_level_sequence", e01)

    # E02 / P6-2: 正投影の幅が既定値（1536 cm）になった → ストックの幅（Maya 1200 cm）
    def e02():
        fresh("ortho")
        paste("20261217_075418_051239")
        cams = [a for a in eas.get_all_level_actors() if isinstance(a, unreal.CameraActor)]
        assert cams, "カメラが無い"
        cc = cams[0].get_component_by_class(unreal.CameraComponent)
        mode = cc.get_editor_property("projection_mode")
        w = cc.get_editor_property("ortho_width")
        assert mode == unreal.CameraProjectionMode.ORTHOGRAPHIC and abs(w - 1200.0) < 0.01, (mode, w)
        return "幅 %.2f" % w
    R.run("E02_ortho_width", e02)

    # E03 / P5: 同じ形のメッシュを共有するアクターに、別のアクターのマテリアルが付いた（override_materials）
    def e03():
        fresh("inst")
        paste("20261216_231909_bd584d")      # 動物園（同じ球に別々の材質）
        comps = [c for a in eas.get_all_level_actors() for c in a.get_components_by_class(unreal.StaticMeshComponent)
                 if c.static_mesh]
        by_mesh = {}
        for c in comps:
            by_mesh.setdefault(c.static_mesh.get_name(), []).append(tuple(m.get_name() if m else None for m in c.get_materials()))
        # 同じメッシュを共有する部品どうしで材質が全部同じなら取り違え（19 個の球に 19 種類の材質のはず）
        worst = max(by_mesh.values(), key=len)
        n_mat = len(set(worst))
        assert len(comps) == 19 and n_mat == 19, "部品 %d・共有メッシュの材質 %d 種" % (len(comps), n_mat)
        return "部品 %d・共有メッシュ %d 個に材質 %d 種" % (len(comps), len(worst), n_mat)
    R.run("E03_shared_mesh_materials", e03)

    # E04 / 12-17 rig_controls: Control Rig のトラックがコントローラーの無いボーンの動きを消した → 全ボーンにコントロール
    def e04():
        fresh("rig")
        del LOGS[:]
        paste("20261217_152852_273585")
        cr = [m for m in LOGS if m.startswith("Control Rig:")]
        att = [m for m in LOGS if "コントローラーをボーンに付けました" in m]
        assert cr and att, "Control Rig を作っていない: %s" % LOGS[-5:]
        import re
        bones = int(re.search(r"ボーン (\d+) 本", cr[0]).group(1))
        got, total = map(int, re.search(r"(\d+) / (\d+)", att[0]).groups())
        assert bones >= 280 and got == total, (cr[0], att[0])
        return "%s / %s" % (cr[0], att[0])
    R.run("E04_control_rig_all_bones", e04)

    # E07 / 12-19 ue57_accuracy: 貼ったアニメーションがプロジェクト既定の ACL（非可逆）で圧縮され、骨が 0.018 cm・0.19°、
    # 変形した点が 0.97 cm ずれた → 劣化しない圧縮設定（SPU_BoneCompression_Lossless・BitwiseCompressOnly だけ）にする
    def e07():
        fresh("anim")
        ar = unreal.AssetRegistryHelpers.get_asset_registry()
        before = set(_created)
        paste("20261214_215153_7c92e7")
        seqs = [a.get_asset() for f in sorted(_created - before) for a in ar.get_assets_by_path(f, True)
                if str(a.asset_class_path.asset_name) == "AnimSequence"]
        assert seqs, "AnimSequence が無い"
        bad = []
        for s in seqs:
            cs = s.get_editor_property("bone_compression_settings")
            codecs = [c.get_class().get_name() for c in cs.get_editor_property("codecs")] if cs else []
            if cs is None or not cs.get_name().startswith("SPU_BoneCompression_Lossless") or codecs != ["AnimCompress_BitwiseCompressOnly"]:
                bad.append("%s: %s %s" % (s.get_name(), cs.get_path_name() if cs else None, codecs))
        assert not bad, bad
        return "%d 個 → %s" % (len(seqs), seqs[0].get_editor_property("bone_compression_settings").get_name())
    R.run("E07_anim_lossless_compression", e07)

    # E08 / 12-19 ue57_accuracy: 正投影の幅のアニメーション（Maya 1200 → 600 cm）が最初の値だけで、終わりで 600 cm ずれた
    # → レベルシーケンスに OrthoWidth の float トラック（USD の時刻ごとのキー）
    def e08():
        fresh("orthoanim")
        paste("20261217_075447_b6955d")
        seqs = [a.get_sequence() for a in eas.get_all_level_actors() if isinstance(a, unreal.LevelSequenceActor)]
        assert len(seqs) == 1, "シーケンス %d 個" % len(seqs)
        tracks = [t for b in seqs[0].get_bindings() for t in b.get_tracks()
                  if isinstance(t, unreal.MovieSceneFloatTrack) and str(t.get_property_name()) == "OrthoWidth"]
        assert len(tracks) == 1, "OrthoWidth のトラック %d 本" % len(tracks)
        keys = tracks[0].get_sections()[0].get_all_channels()[0].get_keys()
        vals = [(k.get_time().frame_number.value, k.get_value()) for k in keys]
        assert len(vals) == 10 and abs(vals[0][1] - 1200.0) < 0.01 and abs(vals[-1][1] - 600.0) < 0.01, vals
        return "キー %d 個 f%d %.1f → f%d %.1f cm" % (len(vals), vals[0][0], vals[0][1], vals[-1][0], vals[-1][1])
    R.run("E08_ortho_width_animation", e08)

    # このテストの貼り付けで増えたアセットを消す（消さないと --full を重ねるうちにメモリが足りなくなる）
    if _rig["to_empty_level"]():
        _rig["cleanup_pastes"](_created)
    else:
        print("空のレベルに移れないので、貼ったアセットを消さない")
    R.finish(core)
