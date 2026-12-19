# -*- coding: utf-8 -*-
"""Blender の回帰テスト（画面なしの Blender で流す。ユーザーの Blender は使わない）
  blender -b --factory-startup --python tests/dcc/blender_regression.py
一覧は tests/REGRESSION.md（ID は同じ）"""
import os
import bpy

__reg_file__ = os.path.abspath(__file__) if "__file__" in dir() else os.environ.get("SPU_REG_FILE", "")
exec(open(os.path.join(os.path.dirname(__reg_file__), "_reg.py"), encoding="utf-8").read())
core, host = reg_load("blender")
R = Reg("blender")
_opt = core.opt
OVR = {"native_materials": False}         # Blender → Blender でも共通言語を通す（元のノードの複製にしない）
core.opt = lambda k: OVR[k] if k in OVR else _opt(k)


def fresh(fps=24):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.fps, sc.render.fps_base = fps, 1.0
    return sc


def paste(sid):
    st = core.get_stock(sid)
    assert st is not None, "テスト用ストックがありません: %s" % sid
    return core.paste_stock(st, quiet=True)


def cams():
    return [o for o in bpy.data.objects if o.type == "CAMERA"]


# B01 / P7-2: 頂点キャッシュとカメラが同じストックだと、カメラがキーにならず 100 倍動いた
def b01():
    fresh()
    paste("20261217_084209_19d88d")
    c = cams()
    assert c, "カメラが無い"
    sc = bpy.context.scene
    far = 0.0
    for f in (1, 12, 24):
        sc.frame_set(f)
        far = max(far, max(abs(v) for v in c[0].matrix_world.translation))
    assert far < 50.0, "カメラが遠くへ飛んだ: %.1f m" % far
    ad = c[0].animation_data
    assert ad and ad.action, "カメラにキーが無い"
    mods = [m.type for o in bpy.data.objects if o.type == "MESH" for m in o.modifiers]
    assert "MESH_SEQUENCE_CACHE" in mods, "頂点キャッシュが無い: %s" % mods
    return "camera max %.2f m" % far
R.run("B01_vertexcache_and_camera", b01)


# B02 / P6-1 の基準: Blender のカメラとボーンの動き（rig_cam）。期待値は _test/matrix/camera_skin_p6.md
def b02():
    fresh()
    paste("20261217_074710_656750")
    sc = bpy.context.scene
    cam = cams()[0]
    want_cam = {1: (-2.0, -8.0, 1.5), 12: (-0.130, -8.0, 1.5), 18: (1.325, -8.0, 1.5)}
    want_tip = {1: (0.0, 0.15, 2.0), 12: (-0.5, -0.866, 1.15), 18: (-0.156, -0.581, 1.813)}
    mesh = [o for o in bpy.data.objects if o.type == "MESH"][0]
    for f in (1, 12, 18):
        sc.frame_set(f)
        p = tuple(cam.matrix_world.translation)
        assert near(p, want_cam[f], 0.01), "カメラ f%d %s" % (f, p)
        dg = bpy.context.evaluated_depsgraph_get()
        ev = mesh.evaluated_get(dg)
        me = ev.to_mesh()
        tip = max((ev.matrix_world @ v.co for v in me.vertices), key=lambda v: (v - ev.matrix_world.translation).length)
        ev.to_mesh_clear()
        assert near(tuple(tip), want_tip[f], 0.02), "先端 f%d %s" % (f, tuple(tip))
R.run("B02_camera_and_skin_rigcam", b02)


# B03 / P6-2: 正投影カメラを透視で貼っていた。Maya 1200 cm → ORTHO 12.0、幅のアニメ 12 → 6
def b03():
    fresh()
    paste("20261217_075418_051239")
    c = cams()[0].data
    assert c.type == "ORTHO" and near(c.ortho_scale, 12.0, 0.001), (c.type, c.ortho_scale)
    fresh()
    paste("20261217_075447_b6955d")
    c = cams()[0].data
    sc = bpy.context.scene
    sc.frame_set(1)
    a = c.ortho_scale
    sc.frame_set(10)
    b = c.ortho_scale
    assert c.type == "ORTHO" and near((a, b), (12.0, 6.0), 0.001), (c.type, a, b)
R.run("B03_ortho_camera", b03)


def _mat_roundtrip(build, name):
    fresh()
    bpy.ops.mesh.primitive_cube_add()
    o = bpy.context.active_object
    o.name = name + "_obj"
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    build(m)
    o.data.materials.append(m)
    bpy.ops.object.select_all(action="DESELECT")
    o.select_set(True)
    bpy.context.view_layer.objects.active = o
    st = core.stock_copy("reg_" + name, materials=True, animation=False)
    assert st is not None, "ストックできない"
    R.made.append(st.id)
    fresh()
    paste(st.id)
    mats = [s.material for ob in bpy.data.objects if ob.type == "MESH" for s in ob.material_slots if s.material]
    assert mats, "材質が無い"
    return mats[0]


# B04 / P1: 弱い発光（Emission Strength < 1）が 1.0 になっていた
def b04():
    def build(m):
        b = m.node_tree.nodes["Principled BSDF"]
        b.inputs["Emission Color"].default_value = (1, 0.5, 0.2, 1)
        b.inputs["Emission Strength"].default_value = 0.25
    mt = _mat_roundtrip(build, "reg_emit")
    b = next(n for n in mt.node_tree.nodes if n.type == "BSDF_PRINCIPLED")
    s = b.inputs["Emission Strength"].default_value
    assert near(s, 0.25, 0.005), "Emission Strength %.3f" % s
R.run("B04_weak_emission", b04)


# B05 / P1: UV の変換（repeat）を読み書きしていなかった
def b05():
    tex = os.path.join(os.path.dirname(REG_STOCKS), "zoo", "tex")
    png = sorted(f for f in os.listdir(tex) if f.endswith(".png"))[0]

    def build(m):
        nt = m.node_tree
        img = nt.nodes.new("ShaderNodeTexImage")
        img.image = bpy.data.images.load(os.path.join(tex, png))
        mp = nt.nodes.new("ShaderNodeMapping")
        mp.inputs["Scale"].default_value = (2.0, 2.0, 1.0)
        tc = nt.nodes.new("ShaderNodeTexCoord")
        nt.links.new(tc.outputs["UV"], mp.inputs["Vector"])
        nt.links.new(mp.outputs["Vector"], img.inputs["Vector"])
        nt.links.new(img.outputs["Color"], nt.nodes["Principled BSDF"].inputs["Base Color"])
    mt = _mat_roundtrip(build, "reg_uv")
    maps = [n for n in mt.node_tree.nodes if n.type == "MAPPING"]
    assert maps, "Mapping が無い（UV の変換が落ちた）"
    sc = tuple(maps[0].inputs["Scale"].default_value)[:2]
    assert near(sc, (2.0, 2.0), 0.001), "Scale %s" % (sc,)
R.run("B05_uv_transform", b05)


# B06 / v4.1.0: 動きの fps の貼り方（scene = シーンを 12 fps に、12 フレーム）
def b06():
    OVR["paste_fps"] = "scene"
    try:
        sc = fresh(24)
        paste("20261217_221613_032a6f")
        fps = sc.render.fps / sc.render.fps_base
        assert near(fps, 12.0, 1e-6) and (sc.frame_start, sc.frame_end) == (1, 12), (fps, sc.frame_start, sc.frame_end)
        OVR["paste_fps"] = "time"
        sc = fresh(24)
        paste("20261217_221613_032a6f")
        assert (sc.frame_start, sc.frame_end) == (2, 24), (sc.frame_start, sc.frame_end)
    finally:
        OVR.pop("paste_fps", None)
R.run("B06_paste_fps_modes", b06)

# B07: 実リグ（Maya・280 本・212 フレーム）を貼り、選んだ骨のワールド位置を書き出す（比べるのは実行役。基準は元の USD）
def b07():
    import json
    ref = json.load(open(os.environ["SPU_REG_RIGREF"], encoding="utf-8"))
    sc = fresh(24)
    paste(os.environ.get("SPU_REG_RIGSTOCK", "20261214_215153_7c92e7"))
    arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
    assert arms, "アーマチュアが無い"
    got = {}
    for f in ref["frames"]:
        sc.frame_set(f)
        row = got.setdefault(str(f), {})
        for J in ref["joints"].values():
            n = J["name"]
            for a in arms:
                pb = next((b for b in a.pose.bones if b.name == n or b.name.endswith(":" + n)), None)
                if pb is not None:
                    p = a.matrix_world @ pb.head
                    row[n] = [p.x, p.y, p.z]
                    break
    json.dump(got, open(os.environ["SPU_REG_RIGOUT"], "w", encoding="utf-8"))
    return "書き出し %d フレーム" % len(got)
if os.environ.get("SPU_REG_RIGREF"):
    R.run("B07_rig_motion_dump", b07)


# B08: 頂点キャッシュ（Blender の波 441 頂点・24 フレーム）を貼り、フレームごとの頂点のワールド位置を書き出す
#      （比べるのは実行役の pc_compare。基準は元の USD）
def b08():
    import json
    ref = json.load(open(os.environ["SPU_REG_PCREF"], encoding="utf-8"))
    sc = fresh(24)
    paste(os.environ["SPU_REG_PCSTOCK"])
    got = {}
    for n in ref["meshes"]:
        obs = [o for o in bpy.data.objects if o.type == "MESH" and (o.name == n or o.name.startswith(n + ".") or o.name.endswith(":" + n))]
        assert obs, "メッシュが無い: %s" % n
        ob = obs[0]
        row = got.setdefault(n, {})
        for f in ref["frames"]:
            sc.frame_set(f)
            dg = bpy.context.evaluated_depsgraph_get()
            ev = ob.evaluated_get(dg)
            me = ev.to_mesh()
            try:
                mw = ev.matrix_world
                row[str(f)] = [list(mw @ v.co) for v in me.vertices]
            finally:
                ev.to_mesh_clear()
    json.dump(got, open(os.environ["SPU_REG_PCOUT"], "w", encoding="utf-8"))
    return "書き出し %d メッシュ" % len(got)
if os.environ.get("SPU_REG_PCREF"):
    R.run("B08_point_cache_dump", b08)


# B09: 動きだけ貼る。実リグを貼って動きを消し、姿勢を休みに戻してから、Maya で作った動きだけのストック（SPU_REG_ANIMSTOCK）を
#      貼り、選んだ骨のワールド位置を書き出す（基準は元の実リグの USD。B07 と同じ値になるはず）
def b09():
    import json
    ref = json.load(open(os.environ["SPU_REG_RIGREF"], encoding="utf-8"))
    sc = fresh(24)
    paste(os.environ.get("SPU_REG_RIGSTOCK", "20261214_215153_7c92e7"))
    arms = [o for o in bpy.data.objects if o.type == "ARMATURE"]
    assert arms, "アーマチュアが無い"
    for o in bpy.data.objects:
        if o.animation_data:
            o.animation_data_clear()
    for a in arms:
        for pb in a.pose.bones:
            pb.matrix_basis.identity()
    bpy.ops.object.select_all(action="DESELECT")
    for a in arms:
        a.select_set(True)
    bpy.context.view_layer.objects.active = arms[0]
    rep = core.paste_animation(core.get_stock(os.environ["SPU_REG_ANIMSTOCK"]), quiet=True)
    assert rep and rep.get("joints"), "動きが付かない: %s" % rep
    got = {}
    for f in ref["frames"]:
        sc.frame_set(f)
        row = got.setdefault(str(f), {})
        for J in ref["joints"].values():
            n = J["name"]
            for a in arms:
                pb = next((b for b in a.pose.bones if b.name == n or b.name.endswith(":" + n)), None)
                if pb is not None:
                    p = a.matrix_world @ pb.head
                    row[n] = [p.x, p.y, p.z]
                    break
    json.dump(got, open(os.environ["SPU_REG_ANIMOUT"], "w", encoding="utf-8"))
    return "ボーン %d・見つからない名前 %d" % (rep.get("joints", 0), len(rep.get("missing", [])))
if os.environ.get("SPU_REG_ANIMSTOCK"):
    R.run("B09_paste_animation_dump", b09)

R.finish(core)
