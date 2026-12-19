# -*- coding: utf-8 -*-
"""Unreal 5.7 の貼り付け精度の測定（Unreal の中で動く側）。tests/dcc/ue_accuracy.py（pxr の Python）が dcc-mcp で呼ぶ。
テスト用プロジェクト（D:\\StockPasteUSD\\_test の中）でだけ動く。レベルは /Game/Reg に新しく作り（保存しない）、
貼ったアセットは最後に消す（unreal_rig.py の paste_tracked / cleanup_pastes）。結果は JSON のファイルに書く（出力の長さ制限を避ける）。
読むだけ: 値を取り出すだけで、アセット・レベルを保存しない。"""
import json
import os
import time

import unreal

_A = globals().get("_A") or {}      # 読み直しても、前の片付けの済んでいない記録を消さない（自動レビュー 2340 No.3）
_LSE = unreal.LevelSequenceEditorBlueprintLibrary


def _eas():
    return unreal.get_editor_subsystem(unreal.EditorActorSubsystem)


def acc_setup(sid, reg_file, rig_file, test_root):
    """新しいレベルに sid を貼る。戻り値: "OK ..." / "SKIP ..." / "ERROR ..." """
    rig = {}
    exec(open(rig_file, encoding="utf-8").read(), rig)
    ok, proj = rig["is_test_project"](test_root)
    if not ok:
        return "SKIP テスト用プロジェクト（%s の中）ではない: %s" % (test_root, proj)
    if _A.get("created"):
        # 前の貼り付けの片付けが済んでいない（前の手順が途中で止まった）: 先に片付ける
        print(acc_close())
        if _A.get("created"):
            return "ERROR 前の貼り付けを片付けられない（空のレベルに移れない）"
    g = {"__reg_file__": reg_file}
    exec(open(reg_file, encoding="utf-8").read(), g)
    core, _host = g["reg_load"]("unreal")
    les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
    lv = "/Game/Reg/L_acc_%d" % (int(time.time() * 1000) % 100000000)
    if not les.new_level(lv) or not unreal.EditorLevelLibrary.get_editor_world().get_path_name().startswith(lv):
        return "ERROR 新しいレベルを作れない（今のレベルには貼らない）"
    st = core.get_stock(sid)
    if st is None:
        return "ERROR テスト用ストックがありません: %s" % sid
    _A.clear()
    _A.update(rig=rig, core=core, created=set(), logs=[])
    _log = core.log
    core.log = lambda m: (_A["logs"].append(str(m)), _log(m))
    t0 = time.time()
    try:
        rig["paste_tracked"](core, st, _A["created"])
    finally:
        core.log = _log
    return "OK %.1fs アクター %d" % (time.time() - t0, len(_eas().get_all_level_actors()))


def _mat(m):
    return [[m.x_plane.x, m.x_plane.y, m.x_plane.z, m.x_plane.w], [m.y_plane.x, m.y_plane.y, m.y_plane.z, m.y_plane.w],
            [m.z_plane.x, m.z_plane.y, m.z_plane.z, m.z_plane.w], [m.w_plane.x, m.w_plane.y, m.w_plane.z, m.w_plane.w]]


def _mesh_desc(md):
    """LOD0 の頂点（ローカル cm）と三角形（頂点番号 3 つ・UV0 3 つ・ポリゴングループ）"""
    nv = md.get_vertex_count()
    vid = {}
    pts = []
    tris = set()
    i = 0
    seen = 0
    while seen < nv and i < nv * 4 + 16:
        V = unreal.VertexID(i)
        if md.is_vertex_valid(V):
            p = md.get_vertex_position(V)
            vid[i] = len(pts)
            pts.append([p.x, p.y, p.z])
            for t in md.get_vertex_connected_triangles(V):
                tris.add(t.id_value)
            seen += 1
        i += 1
    out = []
    for t in sorted(tris):
        T = unreal.TriangleID(t)
        vis = md.get_triangle_vertex_instances(T)
        vs = [vid[md.get_vertex_instance_vertex(v).id_value] for v in vis]
        uvs = []
        for v in vis:
            uv = md.get_vertex_instance_uv(v, 0)
            uvs.append([uv.x, uv.y])
        out.append([vs, uvs, md.get_triangle_polygon_group(T).id_value])
    return pts, out


def _render_sections(sm):
    """描画用データ（ビルド後の LOD0）の頂点・法線・UV（法線は MeshDescription から Python で読めないのでこちらで測る）"""
    out = []
    n = sm.get_num_sections(0)
    for s in range(n):
        v, t, nr, uv, _tan = unreal.ProceduralMeshLibrary.get_section_from_static_mesh(sm, 0, s)
        out.append({"pos": [[p.x, p.y, p.z] for p in v], "nrm": [[p.x, p.y, p.z] for p in nr], "uv": [[p.x, p.y] for p in uv]})
    return out


def _build_info(sm, high_precision):
    """LOD0 のビルド設定。high_precision=True なら法線を 16 bit で持たせて作り直す（このテストが貼った一時アセットだけ。
    既定の 8 bit では法線の量子化で約 0.3° ずれるので、取り込みの法線そのものを測るときに使う）"""
    ses = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
    bs = ses.get_lod_build_settings(sm, 0)
    info = {"recompute_normals": bs.get_editor_property("recompute_normals"),
            "recompute_tangents": bs.get_editor_property("recompute_tangents"),
            "high_precision": bs.get_editor_property("use_high_precision_tangent_basis")}
    if high_precision and not info["high_precision"]:
        bs.set_editor_property("use_high_precision_tangent_basis", True)
        ses.set_lod_build_settings(sm, 0, bs)
        info["high_precision_set"] = True
    return info


def acc_static(out_path, high_precision=False):
    """置かれた StaticMeshComponent ごと: 名前・ワールド行列（行ベクトル、UE の Matrix）・メッシュの頂点と三角形・スロットの材質名。
    カメラのアクターの表示用メッシュ（CameraProxyMesh 等。エディターだけのもの）は除く"""
    cache = {}
    comps = []
    for a in _eas().get_all_level_actors():
        if isinstance(a, unreal.CameraActor):
            continue
        for c in a.get_components_by_class(unreal.StaticMeshComponent):
            sm = c.static_mesh
            if sm is None:
                continue
            key = sm.get_path_name()
            if key not in cache:
                # 設定を変えてよいのは、このテストが貼ったフォルダの中のアセットだけ（自動レビュー 2340 No.1: 前はレベルの全部を変えた）
                ours = any(key.startswith(f.rstrip("/") + "/") for f in (_A.get("created") or ()))
                b = _build_info(sm, high_precision and ours)
                if high_precision and not ours:
                    b["not_ours"] = True
                cache[key] = _mesh_desc(sm.get_static_mesh_description(0)) + (_render_sections(sm), b)
            comps.append({"actor": a.get_actor_label(), "name": c.get_name(), "mesh": key,
                          "world": _mat(c.get_world_transform().to_matrix()),
                          "materials": [(c.get_material(i).get_name() if c.get_material(i) else None) for i in range(c.get_num_materials())],
                          "slots": [str(s.material_slot_name) for s in sm.get_editor_property("static_materials")]})
    data = {"components": comps, "meshes": {k: {"points": v[0], "tris": v[1], "render": v[2], "build": v[3]} for k, v in cache.items()}}
    json.dump(data, open(out_path, "w", encoding="utf-8"))
    return "%d 部品・%d メッシュ" % (len(comps), len(cache))


def _skm():
    return [c for a in _eas().get_all_level_actors() for c in a.get_components_by_class(unreal.SkeletalMeshComponent)]


def acc_seq_open(disable_anim=False):
    """レベルのシーケンスを開く。disable_anim=True なら元のアニメーションのトラックを止める（Control Rig だけで測る）"""
    seqa = [a for a in _eas().get_all_level_actors() if isinstance(a, unreal.LevelSequenceActor)]
    if len(seqa) != 1:
        return "ERROR シーケンス %d 個" % len(seqa)
    seq = seqa[0].get_sequence()
    tracks = [t for b in seq.get_bindings() for t in b.get_tracks()]
    cr = [t for t in tracks if isinstance(t, unreal.MovieSceneControlRigParameterTrack)]
    anim = [t for t in tracks if isinstance(t, unreal.MovieSceneSkeletalAnimationTrack)]
    if disable_anim:
        if not cr:
            return "ERROR Control Rig のトラックが無い"
        for t in anim:
            for s in t.get_sections():
                s.set_is_active(False)
    else:
        for t in cr:                     # 元のアニメーションだけで測る（Control Rig のトラックは後から上書きするので止める）
            for s in t.get_sections():
                s.set_is_active(False)
        if cr:
            for t in anim:               # ベイク（bake_to_control_rig）は元のアニメーションのトラックを止めるので戻す
                for s in t.get_sections():
                    s.set_is_active(True)
    _LSE.open_level_sequence(seq)
    fr = seq.get_display_rate()
    return "OK Control Rig %d・アニメ %d・%d/%d fps・%d〜%d" % (len(cr), len(anim), fr.numerator, fr.denominator,
                                                          seq.get_playback_start(), seq.get_playback_end())


def acc_anim_info(set_settings=None):
    """貼ったアニメーション（AnimSequence）の骨の圧縮設定。set_settings を渡すとそれに替える（原因の切り分け用。一時アセットだけ）"""
    ar = unreal.AssetRegistryHelpers.get_asset_registry()
    out = []
    for folder in sorted(_A.get("created", ())):
        for a in ar.get_assets_by_path(folder, True):
            if str(a.asset_class_path.asset_name) != "AnimSequence":
                continue
            seq = a.get_asset()
            if set_settings:
                # set_editor_property は変更の通知（作り直し＝再圧縮）まで行う。AnimationLibrary.set_bone_compression_settings は
                # 値を替えるだけで、Sequencer の評価は前の圧縮データのままだった（2026-12-19 実測: 骨の値が 1 桁も変わらない）
                seq.set_editor_property("bone_compression_settings", unreal.load_asset(set_settings))
            cs = unreal.AnimationLibrary.get_bone_compression_settings(seq)
            out.append("%s: %s" % (seq.get_name(), cs.get_path_name() if cs else None))
    return "; ".join(out) or "AnimSequence なし"


def acc_anim_raw(out_path, keys):
    """AnimSequence の圧縮前のキー（get_raw_track_data）から、指定したキー番号の骨のワールド行列を親をたどって合成する。
    トラックの無い骨は参照ポーズ。圧縮・Sequencer の評価を通さない値（取り込みそのものの精度の切り分け用）"""
    ar = unreal.AssetRegistryHelpers.get_asset_registry()
    seqs = [a.get_asset() for folder in sorted(_A.get("created", ())) for a in ar.get_assets_by_path(folder, True)
            if str(a.asset_class_path.asset_name) == "AnimSequence"]
    c = _skm()[0]
    names = [str(c.get_bone_name(i)) for i in range(c.get_num_bones())]
    seq = seqs[0]
    tracks = set(str(n) for n in unreal.AnimationLibrary.get_animation_track_names(seq))
    raw = {}
    for n in names:
        if n in tracks:
            p, r, s = unreal.AnimationLibrary.get_raw_track_data(seq, n)
            raw[n] = (p, r, s)
    out = {"tracks": len(tracks), "keys": {}}
    for k in keys:
        world = {}
        for n in names:
            if n in raw:
                p, r, s = raw[n]
                i = min(k, len(p) - 1)
                t = unreal.Transform()
                t.translation = unreal.Vector(p[i].x, p[i].y, p[i].z)
                t.rotation = unreal.Quat(r[min(k, len(r) - 1)].x, r[min(k, len(r) - 1)].y, r[min(k, len(r) - 1)].z, r[min(k, len(r) - 1)].w)
                sc = s[min(k, len(s) - 1)]
                t.scale3d = unreal.Vector(sc.x, sc.y, sc.z)
                loc = _mat(t.to_matrix())
            else:
                loc = _mat(c.get_ref_pose_transform(c.get_bone_index(n)).to_matrix())
            par = str(c.get_parent_bone(n))
            if par in world:
                P = world[par]
                loc = [[sum(loc[i][m] * P[m][j] for m in range(4)) for j in range(4)] for i in range(4)]
            world[n] = loc
        out["keys"][str(k)] = world
    json.dump(out, open(out_path, "w", encoding="utf-8"))
    return "トラック %d・キー %s" % (len(tracks), list(keys))


def acc_set(frame):
    _LSE.set_current_time(int(frame))
    return _LSE.get_current_time()


def acc_bones(out_path, frame):
    """全部の骨のワールド行列（UE の行ベクトル・cm）。frame はいま評価されている時刻の確認用"""
    comps = _skm()
    data = {"time": _LSE.get_current_time(), "frame": frame, "skel": []}
    for c in comps:
        bones = {}
        for i in range(c.get_num_bones()):
            n = str(c.get_bone_name(i))
            bones[n] = _mat(c.get_socket_transform(n, unreal.RelativeTransformSpace.RTS_WORLD).to_matrix())
        data["skel"].append({"name": c.get_name(), "actor": c.get_owner().get_actor_label(), "bones": bones,
                             "parents": {str(c.get_bone_name(i)): str(c.get_parent_bone(c.get_bone_name(i))) for i in range(c.get_num_bones())}})
    json.dump(data, open(out_path, "w", encoding="utf-8"))
    return "%d スケルタル・時刻 %s" % (len(comps), data["time"])


def acc_refpose(out_path):
    """参照ポーズ（バインド）の骨のワールド行列（親をたどって合成。UE の行ベクトル）・部品のワールド行列・モーフ数・頂点数"""
    data = {"skel": []}
    for c in _skm():
        names = [str(c.get_bone_name(i)) for i in range(c.get_num_bones())]
        world = {}
        for n in names:                       # 骨の番号は親が先（UE の参照スケルトンの決まり）
            loc = c.get_ref_pose_transform(c.get_bone_index(n)).to_matrix()
            p = str(c.get_parent_bone(n))
            L = _mat(loc)
            if p in world:
                P = world[p]
                L = [[sum(L[i][k] * P[k][j] for k in range(4)) for j in range(4)] for i in range(4)]
            world[n] = L
        sk = c.get_skinned_asset()
        nv = None
        try:
            mod = unreal.SkinWeightModifier()
            if mod.set_skeletal_mesh(sk):
                nv = mod.get_num_vertices()
        except Exception:
            pass
        data["skel"].append({"name": c.get_name(), "comp_world": _mat(c.get_world_transform().to_matrix()), "ref_world": world,
                             "morphs": len(sk.get_all_morph_target_names()), "vertices": nv})
    json.dump(data, open(out_path, "w", encoding="utf-8"))
    return "%d スケルタル" % len(data["skel"])


def acc_controls(out_path):
    """Control Rig: コントロールの数・形のあるもの（ログの「Control Rig:」の行も）"""
    logs = [m for m in _A.get("logs", []) if "Control Rig" in m]
    seqa = [a for a in _eas().get_all_level_actors() if isinstance(a, unreal.LevelSequenceActor)]
    info = {"logs": logs, "tracks": []}
    if seqa:
        seq = seqa[0].get_sequence()
        for b in seq.get_bindings():
            for t in b.get_tracks():
                if isinstance(t, unreal.MovieSceneControlRigParameterTrack):
                    try:
                        cr = t.get_editor_property("control_rig")
                    except Exception:
                        cr = None
                    try:
                        hier = cr.get_hierarchy() if cr else None
                    except Exception:
                        hier = None
                    ctrls = [k for k in hier.get_all_keys() if k.type == unreal.RigElementType.CONTROL] if hier else []
                    shown = 0
                    for k in ctrls:
                        try:
                            s = hier.get_control_settings(k)
                            shown += 1 if s.shape_visible else 0
                        except Exception:
                            pass
                    info["tracks"].append({"controls": len(ctrls), "shape_visible": shown,
                                           "sections": len(t.get_sections())})
    json.dump(info, open(out_path, "w", encoding="utf-8"))
    return str({k: (v if k != "logs" else len(v)) for k, v in info.items()})


def acc_cam_now(out_path):
    """いまの時刻のカメラ（評価は次の tick なので、呼ぶ側が時刻と動きを確かめて待つ）"""
    rows = []
    for a in _eas().get_all_level_actors():
        for c in a.get_components_by_class(unreal.CameraComponent):
            r = {"actor": a.get_actor_label(), "name": c.get_name(), "world": _mat(c.get_world_transform().to_matrix()),
                 "projection": str(c.get_editor_property("projection_mode")), "ortho_width": c.get_editor_property("ortho_width"),
                 "fov": c.get_editor_property("field_of_view")}
            for k in ("ortho_near_clip_plane", "ortho_far_clip_plane", "custom_near_clipping_plane", "override_custom_near_clipping_plane"):
                try:
                    r[k] = c.get_editor_property(k)
                except Exception:
                    pass
            if isinstance(c, unreal.CineCameraComponent):
                fb = c.get_editor_property("filmback")
                r.update(focal=c.get_editor_property("current_focal_length"), sensor=[fb.sensor_width, fb.sensor_height])
            rows.append(r)
    json.dump({"time": _LSE.get_current_time(), "cams": rows}, open(out_path, "w", encoding="utf-8"))
    return "%d カメラ" % len(rows)


def acc_cameras(out_path, frames):
    """カメラ（CineCamera・Camera）: 各フレームのワールド行列・焦点・センサー・投影・正投影の幅・クリップ"""
    out = {"frames": {}}
    for f in frames:
        _LSE.set_current_time(int(f))
        rows = []
        for a in _eas().get_all_level_actors():
            for c in a.get_components_by_class(unreal.CameraComponent):
                r = {"actor": a.get_actor_label(), "name": c.get_name(), "world": _mat(c.get_world_transform().to_matrix()),
                     "projection": str(c.get_editor_property("projection_mode")), "ortho_width": c.get_editor_property("ortho_width"),
                     "fov": c.get_editor_property("field_of_view"), "aspect": c.get_editor_property("aspect_ratio")}
                try:
                    r["ortho_near"] = c.get_editor_property("ortho_near_clip_plane")
                    r["ortho_far"] = c.get_editor_property("ortho_far_clip_plane")
                except Exception:
                    pass
                if isinstance(c, unreal.CineCameraComponent):
                    fb = c.get_editor_property("filmback")
                    r.update(focal=c.get_editor_property("current_focal_length"), sensor=[fb.sensor_width, fb.sensor_height])
                    try:
                        r["custom_near"] = c.get_editor_property("custom_near_clipping_plane")
                        r["override_near"] = c.get_editor_property("override_custom_near_clipping_plane")
                    except Exception:
                        pass
                rows.append(r)
        out["frames"][str(f)] = {"time": _LSE.get_current_time(), "cams": rows}
    json.dump(out, open(out_path, "w", encoding="utf-8"))
    return "%d フレーム" % len(frames)


def acc_lights(out_path):
    """ライト: 種類・ワールド行列・強さと単位・色・温度・円錐・大きさ・減衰"""
    rows = []
    for a in _eas().get_all_level_actors():
        for c in a.get_components_by_class(unreal.LightComponent):
            r = {"actor": a.get_actor_label(), "class": c.get_class().get_name(), "world": _mat(c.get_world_transform().to_matrix()),
                 "intensity": c.get_editor_property("intensity"), "color": [c.get_editor_property("light_color").r,
                                                                            c.get_editor_property("light_color").g,
                                                                            c.get_editor_property("light_color").b],
                 "use_temperature": c.get_editor_property("use_temperature"), "temperature": c.get_editor_property("temperature")}
            for k in ("intensity_units", "attenuation_radius", "source_radius", "soft_source_radius", "source_length",
                      "inner_cone_angle", "outer_cone_angle", "source_width", "source_height", "barn_door_angle", "light_source_angle",
                      "use_inverse_squared_falloff"):
                try:
                    v = c.get_editor_property(k)
                    r[k] = str(v) if not isinstance(v, (int, float, bool)) else v
                except Exception:
                    pass
            rows.append(r)
    json.dump({"lights": rows}, open(out_path, "w", encoding="utf-8"))
    return "%d ライト" % len(rows)


def _param_values(mi):
    mel = unreal.MaterialEditingLibrary
    out = {"parent": mi.get_editor_property("parent").get_name() if mi.get_editor_property("parent") else None,
           "scalar": {}, "vector": {}, "texture": {}}
    for n in mel.get_scalar_parameter_names(mi):
        out["scalar"][str(n)] = mel.get_material_instance_scalar_parameter_value(mi, n)
    for n in mel.get_vector_parameter_names(mi):
        v = mel.get_material_instance_vector_parameter_value(mi, n)
        out["vector"][str(n)] = [v.r, v.g, v.b, v.a]
    for n in mel.get_texture_parameter_names(mi):
        t = mel.get_material_instance_texture_parameter_value(mi, n)
        if t is None:
            out["texture"][str(n)] = None
            continue
        r = {"name": t.get_name(), "srgb": t.get_editor_property("srgb"),
             "compression": str(t.get_editor_property("compression_settings"))}
        try:
            r["flip_green"] = t.get_editor_property("flip_green_channel")
        except Exception:
            pass
        try:
            r["size"] = [t.blueprint_get_size_x(), t.blueprint_get_size_y()]
        except Exception:
            pass
        try:
            r["source"] = t.get_editor_property("asset_import_data").get_first_filename()
        except Exception:
            pass
        out["texture"][str(n)] = r
    sp = None
    try:
        sp = mi.get_editor_property("subsurface_profile")
    except Exception:
        pass
    if sp is not None:
        s = sp.get_editor_property("settings")
        d = {}
        for k in ("mean_free_path_color", "mean_free_path_distance", "surface_albedo", "world_unit_scale", "subsurface_color",
                  "falloff_color", "scatter_radius", "extinction_scale"):
            try:
                v = s.get_editor_property(k)
                d[k] = [v.r, v.g, v.b, v.a] if hasattr(v, "r") else v
            except Exception:
                pass
        out["subsurface_profile"] = {"name": sp.get_name(), "settings": d}
    return out


def acc_materials(out_path):
    """置かれたメッシュの材質（マテリアルインスタンス）の値・画像の設定"""
    seen = {}
    for a in _eas().get_all_level_actors():
        for c in a.get_components_by_class(unreal.MeshComponent):
            for i in range(c.get_num_materials()):
                m = c.get_material(i)
                if m is None or m.get_name() in seen:
                    continue
                if isinstance(m, unreal.MaterialInstance):
                    seen[m.get_name()] = _param_values(m)
                else:
                    seen[m.get_name()] = {"parent": None, "class": m.get_class().get_name()}
    json.dump({"materials": seen}, open(out_path, "w", encoding="utf-8"))
    return "%d 材質" % len(seen)


def acc_geocache(out_path):
    """Geometry Cache: フレーム数・長さ・開始（頂点は Python から読めない）"""
    rows = []
    for a in _eas().get_all_level_actors():
        for c in a.get_components_by_class(unreal.GeometryCacheComponent):
            gc = c.get_editor_property("geometry_cache")
            r = {"actor": a.get_actor_label(), "name": c.get_name(), "frames": c.get_number_of_frames(), "duration": c.get_duration(),
                 "world": _mat(c.get_world_transform().to_matrix())}
            if gc is not None:
                r.update(start_frame=gc.get_editor_property("start_frame"), end_frame=gc.get_editor_property("end_frame"),
                         cache=gc.get_path_name())
            rows.append(r)
    json.dump({"caches": rows}, open(out_path, "w", encoding="utf-8"))
    return "%d 個" % len(rows)


def acc_close():
    try:
        _LSE.close_level_sequence()
    except Exception:
        pass
    n = 0
    if _A.get("created"):
        rig = _A["rig"]
        if not rig["to_empty_level"]():
            return "ERROR 空のレベルに移れないので、貼ったアセットを消さない"
        n = rig["cleanup_pastes"](_A["created"])
    _A.clear()
    return "closed（消したフォルダ %d）" % n
