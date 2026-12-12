# -*- coding: utf-8 -*-
"""
Blender アダプタ（Qt が無いので UI は Blender のサイドバー: 3D ビュー > N パネル > "Stock USD"）
"""
import math
import os
import re
import time

import bpy

from . import core, usdkit

NAME = "blender"
MATERIAL_TARGETS = []
_MSG = {"text": "", "error": False}
_LAST_PASTE = []
_EXPORTED = []
_PREVIEWS = {"pcoll": None}

# 共通パラメータ → Principled BSDF の入力名（新旧の名前を順に試す）
_PRINCIPLED = {
    "base_color": ["Base Color"], "metalness": ["Metallic"], "specular_roughness": ["Roughness"],
    "specular_ior": ["IOR"], "opacity": ["Alpha"],
    "specular_weight": ["Specular IOR Level", "Specular"],
    "transmission_weight": ["Transmission Weight", "Transmission"],
    "coat_weight": ["Coat Weight", "Clearcoat"], "coat_roughness": ["Coat Roughness", "Clearcoat Roughness"],
    "sheen_weight": ["Sheen Weight", "Sheen"], "sheen_roughness": ["Sheen Roughness"],
    "emission_color": ["Emission Color", "Emission"], "emission_weight": ["Emission Strength"],
}
_HALF = ("specular_weight",)       # Blender の Specular は 0.5 が標準（= weight 1.0）


# ボーンとウェイトを名前で結び付けるので、同じ名前のジョイント（Maya では許される）は別名にして読み込む
UNIQUE_JOINT_NAMES = True


def label():
    return "Blender %d.%d" % bpy.app.version[:2]


def scene_name():
    return os.path.basename(bpy.data.filepath) or "untitled"


def texture_search_dirs():
    """見つからないテクスチャを探す場所: .blend のフォルダとその親"""
    d = os.path.dirname(bpy.data.filepath) if bpy.data.filepath else ""
    return [d, os.path.dirname(d)] if d else []


def set_time_range(start, end, tcps):
    """ストックの時間をシーンの再生範囲に入れる（USD のタイムコードはそのままフレーム番号として読み込まれる）。
    ほかにアニメーションが無いシーンなら範囲をそのまま合わせ、あれば広げるだけにする"""
    sc = bpy.context.scene
    k = scene_fps() / tcps                              # 読み込み時にこの倍率で時間を合わせている（prepare_import）
    s, e = int(round(start * k)), int(round(end * k))
    if _BEFORE_ACTIONS:
        sc.frame_start, sc.frame_end = min(sc.frame_start, s), max(sc.frame_end, e)
    else:
        sc.frame_start, sc.frame_end = s, e


_BEFORE_ACTIONS = set()

# Blender の USD 読み込みはタイムコードをそのままフレーム番号にするので、fps が違えば読み込み前に時間を伸縮する
TIME_IS_FRAME = True
POINT_CACHE = "retarget"   # 頂点アニメーションは Blender のメッシュシーケンスキャッシュのまま、読む先を残るファイルに付け替える


def scene_fps():
    r = bpy.context.scene.render
    return float(r.fps) / float(r.fps_base or 1.0)


def up_and_mpu():
    try:
        s = bpy.context.scene.unit_settings
        return "Z", float(s.scale_length) if s.system != "NONE" else 1.0
    except Exception:
        return "Z", 1.0


def working_space():
    return "lin_rec709"


def main_window():
    return None


def notify(text, error=False, big=False):
    _MSG["text"], _MSG["error"] = text, error
    _redraw()


def _redraw():
    try:
        for w in bpy.context.window_manager.windows:
            for a in w.screen.areas:
                if a.type == "VIEW_3D":
                    a.tag_redraw()
    except Exception:
        pass


def start_timer(fn, sec):
    def tick():
        try:
            fn()
        except Exception:
            pass
        return sec
    start_timer._fn = tick
    bpy.app.timers.register(tick, first_interval=sec, persistent=True)


def stop_timer():
    fn = getattr(start_timer, "_fn", None)
    try:
        if fn and bpy.app.timers.is_registered(fn):
            bpy.app.timers.unregister(fn)
    except Exception:
        pass


def selection_names():
    sel = set(bpy.context.selected_objects)
    return [o.name for o in sel if o.parent not in sel]


def _op_kwargs(op, **kw):
    """Blender のバージョンごとに引数が違うので、存在する引数だけ渡す"""
    props = op.get_rna_type().properties.keys()
    return {k: v for k, v in kw.items() if k in props}


# --------------------------------------------------------------------------------------
# マテリアルの読み取り（Blender → 共通マテリアル）
# --------------------------------------------------------------------------------------
def _image_path(img):
    """
    画像ファイルのパス。.blend に「パック」された画像（元のファイルがディスクに無いことが多い）は、
    中身を一時フォルダに書き出してそのパスを返す（ストックにテクスチャとしてコピーされる）
    """
    path = bpy.path.abspath(img.filepath_raw or img.filepath or "", library=img.library)
    pf = img.packed_file
    if pf is not None and img.source == "FILE" and not (path and os.path.isfile(path)):
        try:
            import hashlib
            data = bytes(pf.data)
            ext = os.path.splitext(path or img.name)[1] or "." + (img.file_format or "png").lower().replace("jpeg", "jpg")
            base = core.sanitize(os.path.splitext(os.path.basename(path) or img.name)[0]) or "image"
            d = os.path.join(core.temp_dir(), "blender_packed")
            os.makedirs(d, exist_ok=True)
            out = os.path.join(d, "%s_%s%s" % (base, hashlib.md5(data).hexdigest()[:8], ext))
            if not os.path.isfile(out):
                with open(out, "wb") as fh:
                    fh.write(data)
            return out
        except Exception as e:
            core.log("パックされた画像を書き出せません %s: %s" % (img.name, e))
    return path


def _image_tex(node, sock_name):
    img = node.image
    if img is None:
        return None
    path = _image_path(img)
    if not path:
        return None
    T = {"file": path.replace("\\", "/")}
    cs = usdkit.norm_cs(img.colorspace_settings.name)
    if cs:
        T["cs"] = cs
    T["ch"] = "a" if sock_name == "Alpha" else "rgb"
    return T


def _trace(sock, depth=0):
    if not sock.is_linked or depth > 8:
        return None
    link = sock.links[0]
    n, out = link.from_node, link.from_socket.name
    if n.type == "TEX_IMAGE":
        return _image_tex(n, out)
    if n.type == "INVERT":
        T = _trace(n.inputs["Color"], depth + 1)
        if T:
            T["invert"] = not T.get("invert")
        return T
    if n.type in ("SEPARATE_COLOR", "SEPRGB", "SEPARATE_RGB"):
        T = _trace(n.inputs[0], depth + 1)
        if T:
            T["ch"] = {"Red": "r", "Green": "g", "Blue": "b", "R": "r", "G": "g", "B": "b"}.get(out, "r")
        return T
    for name in ("Color", "Height", "Image", "Fac", "Value", "A", "Color1"):
        s = n.inputs.get(name)
        if s is not None and s.is_linked:
            return _trace(s, depth + 1)
    for s in n.inputs:
        if s.is_linked:
            return _trace(s, depth + 1)
    return None


# --------------------------------------------------------------------------------------
# Blender 専用データ（ノードツリーそのもの）。Blender に戻したときに元のノード・値・接続を完全に復元する
# --------------------------------------------------------------------------------------
_BL_SKIP_PROPS = {"rna_type", "name", "label", "location", "width", "width_hidden", "height", "dimensions", "type",
                  "bl_idname", "bl_label", "bl_description", "bl_icon", "bl_static_type", "bl_width_default",
                  "bl_width_min", "bl_width_max", "bl_height_default", "bl_height_min", "bl_height_max", "inputs",
                  "outputs", "internal_links", "parent", "select", "show_options", "show_preview", "hide", "mute",
                  "show_texture", "use_custom_color", "color", "is_active_output", "warning_propagation",
                  "color_tag", "location_absolute"}


def _rna_value(v):
    if isinstance(v, (bool, int, float, str)):
        return v
    try:
        return [float(x) for x in v]
    except Exception:
        return None


def _dump_tree(nt, files, groups):
    nodes = []
    for n in nt.nodes:
        d = {"n": n.name, "t": n.bl_idname, "loc": [n.location[0], n.location[1]], "label": n.label,
             "w": n.width, "p": {}, "in": {}}
        if n.parent:
            d["parent"] = n.parent.name
        for prop in n.bl_rna.properties:
            k = prop.identifier
            if k in _BL_SKIP_PROPS or prop.is_readonly and prop.type != "POINTER":
                continue
            try:
                v = getattr(n, k)
            except Exception:
                continue
            if prop.type == "POINTER":
                if k == "image" and v is not None:
                    img = v
                    path = _image_path(img)
                    if img.source == "TILED":
                        path = re.sub(r"(?<=[._])1\d{3}(?=\.\w+$)", "<UDIM>", path)
                    F = {"node": n.name, "path": path.replace("\\", "/"), "cs": img.colorspace_settings.name,
                         "alpha": img.alpha_mode, "source": img.source, "name": img.name}
                    files.append(F)
                elif k == "node_tree" and v is not None:
                    if v.name not in groups:
                        groups[v.name] = None
                        groups[v.name] = {"tree": _dump_tree(v, files, groups),
                                          "iface": [{"name": it.name, "io": it.in_out, "type": it.socket_type,
                                                     "id": it.identifier}
                                                    for it in v.interface.items_tree if it.item_type == "SOCKET"]}
                    d["p"][k] = {"group": v.name}
                elif k == "color_ramp" and v is not None:
                    d["p"][k] = {"interp": v.interpolation, "mode": v.color_mode, "hue": v.hue_interpolation,
                                 "el": [[e.position, list(e.color)] for e in v.elements]}
                elif k == "mapping" and v is not None and hasattr(v, "curves"):
                    d["p"][k] = {"curves": [[[p.location[0], p.location[1], p.handle_type] for p in c.points]
                                            for c in v.curves]}
                continue
            if prop.type == "COLLECTION":
                continue
            val = _rna_value(v)
            if val is not None:
                d["p"][k] = val
        for i, s in enumerate(n.inputs):
            if s.is_linked or not hasattr(s, "default_value"):
                continue
            val = _rna_value(s.default_value)
            if val is not None:
                d["in"]["%d:%s" % (i, s.identifier)] = val
        nodes.append(d)
    links = []
    for l in nt.links:
        fi = list(l.from_node.outputs).index(l.from_socket)
        ti = list(l.to_node.inputs).index(l.to_socket)
        links.append([l.from_node.name, fi, l.from_socket.identifier, l.to_node.name, ti, l.to_socket.identifier])
    return {"nodes": nodes, "links": links}


def _dump_material(mat):
    files, groups = [], {}
    nat = {"app": "blender", "ver": 1, "tree": _dump_tree(mat.node_tree, files, groups), "groups": groups,
           "files": files, "settings": {}}
    for k in ("blend_method", "surface_render_method", "use_backface_culling", "alpha_threshold",
              "use_transparency_overlap", "displacement_method", "use_screen_refraction", "pass_index"):
        if hasattr(mat, k):
            v = _rna_value(getattr(mat, k))
            if v is not None:
                nat["settings"][k] = v
    return nat


def _restore_tree(nt, data, images, groups_made, groups):
    nt.nodes.clear()
    made = {}
    for d in data["nodes"]:
        try:
            n = nt.nodes.new(d["t"])
        except Exception:
            return False               # 別のバージョンに無いノード
        n.name, n.label = d["n"], d.get("label", "")
        n.location = d.get("loc", (0, 0))
        try:
            n.width = d.get("w", n.width)
        except Exception:
            pass
        made[d["n"]] = n
    for d in data["nodes"]:
        n = made[d["n"]]
        if d.get("parent") in made:
            n.parent = made[d["parent"]]
        for k, v in d["p"].items():
            try:
                if isinstance(v, dict) and "group" in v:
                    n.node_tree = _restore_group(v["group"], groups, groups_made, images)
                elif k == "color_ramp" and isinstance(v, dict):
                    cr = n.color_ramp
                    cr.interpolation, cr.color_mode, cr.hue_interpolation = v["interp"], v["mode"], v["hue"]
                    while len(cr.elements) > 1:
                        cr.elements.remove(cr.elements[-1])
                    cr.elements[0].position, cr.elements[0].color = v["el"][0][0], v["el"][0][1]
                    for pos, col in v["el"][1:]:
                        e = cr.elements.new(pos)
                        e.color = col
                elif k == "mapping" and isinstance(v, dict):
                    for c, pts in zip(n.mapping.curves, v["curves"]):
                        while len(c.points) > len(pts):
                            c.points.remove(c.points[-1])
                        while len(c.points) < len(pts):
                            c.points.new(0, 0)
                        for p, (x, y, h) in zip(c.points, pts):
                            p.location = (x, y)
                            p.handle_type = h
                    n.mapping.update()
                else:
                    setattr(n, k, v)
            except Exception:
                pass
        if d["n"] in images:
            n.image = images[d["n"]]
        for key, v in d["in"].items():
            i, ident = key.split(":", 1)
            i = int(i)
            s = n.inputs[i] if i < len(n.inputs) and n.inputs[i].identifier == ident else \
                next((x for x in n.inputs if x.identifier == ident), None)
            if s is not None and hasattr(s, "default_value"):
                try:
                    s.default_value = v
                except Exception:
                    pass
    for fn, fi, fid, tn, ti, tid in data["links"]:
        a, b = made.get(fn), made.get(tn)
        if not a or not b:
            continue
        o = a.outputs[fi] if fi < len(a.outputs) and a.outputs[fi].identifier == fid else \
            next((x for x in a.outputs if x.identifier == fid), a.outputs[fi] if fi < len(a.outputs) else None)
        i = b.inputs[ti] if ti < len(b.inputs) and b.inputs[ti].identifier == tid else \
            next((x for x in b.inputs if x.identifier == tid), b.inputs[ti] if ti < len(b.inputs) else None)
        if o is not None and i is not None:
            nt.links.new(o, i)
    return True


def _restore_group(name, groups, groups_made, images):
    if name in groups_made:
        return groups_made[name]
    g = groups.get(name)
    if not g:
        return bpy.data.node_groups.get(name)
    ng = bpy.data.node_groups.new(name, "ShaderNodeTree")
    groups_made[name] = ng
    def order(it):
        # 作った順に Socket_0, Socket_1 … と名前（識別子）が付くので、元と同じ順に作る
        m = re.match(r"Socket_(\d+)$", it.get("id") or "")
        return int(m.group(1)) if m else 1 << 20
    for it in sorted(g.get("iface", []), key=order):
        try:
            ng.interface.new_socket(it["name"], in_out=it["io"], socket_type=it["type"])
        except Exception:
            pass
    _restore_tree(ng, g["tree"], images, groups_made, groups)
    return ng


def restore_material(mat, nat, cache):
    """_dump_material の内容から、ノードツリーと設定を作り直す。できなければ False（標準で組む）"""
    images = {}
    for F in nat.get("files", []):
        p = F.get("resolved") or F.get("path") or ""
        key = (p, F.get("cs"), F.get("alpha"))
        img = cache.get(key)
        if img is None and p:
            first = usdkit.first_tile(p) if "<UDIM>" in p else p
            try:
                img = bpy.data.images.load(first, check_existing=True)
                if F.get("source") == "TILED" or "<UDIM>" in p:
                    img.source = "TILED"
                try:
                    img.colorspace_settings.name = F.get("cs") or img.colorspace_settings.name
                except Exception:
                    pass
                try:
                    img.alpha_mode = F.get("alpha") or img.alpha_mode
                except Exception:
                    pass
            except Exception:
                img = None
            cache[key] = img
        if img is not None:
            images[F["node"]] = img
    mat.use_nodes = True
    groups_made = {}
    if not _restore_tree(mat.node_tree, nat["tree"], images, groups_made, nat.get("groups") or {}):
        return False
    for k, v in (nat.get("settings") or {}).items():
        try:
            setattr(mat, k, v)
        except Exception:
            pass
    return True


def extract_material(mat):
    cm = _extract_standard(mat)
    if mat.use_nodes and mat.node_tree is not None:
        try:
            nat = _dump_material(mat)
            if cm is None:
                # プリンシプル BSDF が無いマテリアル（トゥーン・発光だけなど）: 他のツールには色だけ、Blender に戻せば元どおり
                c = mat.diffuse_color
                cm = {"name": mat.name, "model": "unknown", "base_color": {"value": [c[0], c[1], c[2]]}}
            cm["native"] = nat
        except Exception as e:
            core.log("Blender のノードツリーを保存できません %s: %s" % (mat.name, e))
    return cm


def _extract_standard(mat):
    if not mat.use_nodes or mat.node_tree is None:
        c = mat.diffuse_color
        return {"name": mat.name, "model": "legacy", "base_color": {"value": [c[0], c[1], c[2]]},
                "metalness": {"value": mat.metallic}, "specular_roughness": {"value": mat.roughness}}
    bsdf = next((n for n in mat.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if bsdf is None:
        return None
    cm = {"name": mat.name, "model": "principled", "source_type": "principled"}
    for key, names in _PRINCIPLED.items():
        s = next((bsdf.inputs.get(n) for n in names if bsdf.inputs.get(n) is not None), None)
        if s is None:
            continue
        is_color = usdkit.KIND[key] == "c"
        v = s.default_value
        P = {"value": [v[0], v[1], v[2]]} if is_color else {"value": float(v) * (2.0 if key in _HALF else 1.0)}
        T = _trace(s)
        if T:
            if not is_color and T.get("ch") == "rgb":
                T["ch"] = "r"
            P["tex"] = T
        cm[key] = P
    s = bsdf.inputs.get("Normal")
    if s is not None and s.is_linked:
        n = s.links[0].from_node
        T = _trace(s)
        if T:
            T["cs"] = "raw"
            if n.type == "BUMP":
                T["ch"] = "r"
                cm["bump"] = {"tex": T, "depth": float(n.inputs["Strength"].default_value)}
            else:
                T["ch"] = "rgb"
                st = n.inputs["Strength"].default_value if n.type == "NORMAL_MAP" else 1.0
                flip = False
                c = n.inputs.get("Color") if n.type == "NORMAL_MAP" else None
                if c is not None and c.is_linked and c.links[0].from_node.type in ("COMBINE_COLOR", "COMBRGB"):
                    g = c.links[0].from_node.inputs[1]
                    flip = g.is_linked and g.links[0].from_node.type in ("MATH", "INVERT")    # 緑の反転 = DirectX 形式
                cm["normal"] = {"tex": T, "strength": float(st), "flip_y": bool(flip)}
    return cm


# --------------------------------------------------------------------------------------
# 書き出し / 読み込み
# --------------------------------------------------------------------------------------
def export_usd(path, o):
    # 選択の子階層も一緒に書き出す（書き出し後に選択を元へ戻す）
    orig = list(bpy.context.selected_objects)
    objs = set(orig)
    for ob in orig:
        objs.update(ob.children_recursive)
    if o.get("rig"):
        # メッシュだけ選んでも、動かしているアーマチュアを一緒に書き出す（選ばれていないと USD にスケルトンが入らず、
        # スキンもモーションも無いただのメッシュになる）
        for ob in list(objs):
            for md in getattr(ob, "modifiers", []):
                if md.type == "ARMATURE" and md.object is not None and md.object.type == "ARMATURE" and md.show_render:
                    objs.add(md.object)
            if ob.parent is not None and ob.parent.type == "ARMATURE":
                objs.add(ob.parent)
    for ob in objs:
        try:
            ob.select_set(True)
        except Exception:
            pass
    _EXPORTED[:] = [ob.name for ob in objs]
    try:
        return _export(path, o, objs)
    finally:
        for ob in objs:
            if ob not in orig:
                try:
                    ob.select_set(False)
                except Exception:
                    pass


def _is_animated(objs):
    """選択（と、使っているアーマチュア・シェイプキー・親）がアニメーションしているか"""
    seen = set()

    def anim(idb):
        ad = getattr(idb, "animation_data", None)
        return bool(ad and (ad.action or len(ad.drivers) or any(t.strips for t in ad.nla_tracks)))

    stack = list(objs)
    while stack:
        ob = stack.pop()
        if ob is None or ob.name in seen:
            continue
        seen.add(ob.name)
        if anim(ob) or (ob.type == "MESH" and ob.data.shape_keys and anim(ob.data.shape_keys)):
            return True
        if ob.parent:
            stack.append(ob.parent)
        for md in getattr(ob, "modifiers", []):
            if md.type == "ARMATURE" and md.object:
                stack.append(md.object)
        for c in getattr(ob, "constraints", []):
            if getattr(c, "target", None):
                stack.append(c.target)
    return False


def _skel_root(o, objs):
    """
    スキンメッシュとアーマチュアの共通の親（USD の SkelRoot）にするルート。Blender ではメッシュを空のオブジェクトなどの
    下に置いたままアーマチュア モディファイアで動かせるが、USD ではスキンメッシュとスケルトンが同じ SkelRoot の下に
    無いとスキンにならない（Maya に貼ると動かない）。そういうときは全体を 1 つのルートの下にまとめて書き出す
    """
    if not o.get("rig") or not any(ob.type == "ARMATURE" for ob in objs):
        return ""
    name = re.sub(r"[^A-Za-z0-9_]", "_", core.sanitize(o.get("name") or "rig")).strip("_") or "rig"
    if name[0].isdigit():
        name = "_" + name
    return "/" + name


_TOPO_KEEP = ("ARMATURE",)


def _needs_bake(ob):
    """スキンメッシュで、アーマチュア以外のモディファイア（ミラーなど）が付いているもの。
    Blender の USD 書き出しはスキンメッシュをモディファイア無しの元の形で書くので、ミラーなどが消えて半分になる"""
    if ob.type != "MESH":
        return False
    mods = [md for md in ob.modifiers if md.show_render]
    return any(md.type == "ARMATURE" and md.object is not None and md.object.type == "ARMATURE" for md in mods) and \
        any(md.type not in _TOPO_KEEP for md in mods)


class _BakedSkinMeshes(object):
    """
    書き出しのあいだだけ、ミラーなどを適用した（ウェイトはそのまま）スキンメッシュの複製を元の名前で置く。
    元のオブジェクトは一時的に名前を変えて選択から外し、終わったら必ず元に戻す（シーンには何も残さない）
    """

    def __init__(self, objs):
        self.objs = objs
        self.swaps = []

    def __enter__(self):
        targets = [ob for ob in self.objs if _needs_bake(ob)]
        if not targets:
            return self.objs
        arm_vis = []
        try:
            # アーマチュア モディファイアだけ止めて評価 → ミラーなどだけが適用された形（頂点グループは残る）
            for ob in targets:
                for md in ob.modifiers:
                    if md.type == "ARMATURE":
                        arm_vis.append((md, md.show_viewport))
                        md.show_viewport = False
            dg = bpy.context.evaluated_depsgraph_get()
            dg.update()
            baked, keys = {}, {}
            for ob in targets:
                sk = ob.data.shape_keys
                saved = None
                if sk:
                    # シェイプキーは 0 にして基本の形を作り、そのあと 1 つずつ 1 にして（ミラー適用後の）形を取る
                    saved = [(kb, kb.value, kb.mute) for kb in sk.key_blocks]
                    saved_act = None
                    if sk.animation_data and sk.animation_data.action:
                        # アニメーションがあると値を変えても上書きされるので、取るあいだだけ外す（あとで戻す）
                        ad = sk.animation_data
                        saved_act = (ad.action, getattr(ad, "action_slot", None))
                        ad.action = None
                    for kb in sk.key_blocks:
                        kb.value = 0.0
                    dg.update()
                try:
                    me = bpy.data.meshes.new_from_object(ob.evaluated_get(dg), preserve_all_data_layers=True, depsgraph=dg)
                    baked[ob] = me
                    if sk:
                        ks = []
                        for kb in sk.key_blocks[1:]:
                            for kb2 in sk.key_blocks:
                                kb2.value = 0.0
                            kb.value = 1.0
                            kb.mute = False
                            dg.update()
                            tmp = ob.evaluated_get(dg).to_mesh()
                            co = [0.0] * (len(tmp.vertices) * 3)
                            tmp.vertices.foreach_get("co", co)
                            ob.evaluated_get(dg).to_mesh_clear()
                            ks.append((kb.name, kb.relative_key.name, kb.slider_min, kb.slider_max, kb.vertex_group, co))
                        keys[ob] = ks
                finally:
                    if saved:
                        for kb, v, mu in saved:
                            kb.value, kb.mute = v, mu
                        if saved_act:
                            sk.animation_data.action = saved_act[0]
                            if saved_act[1] is not None:
                                try:
                                    sk.animation_data.action_slot = saved_act[1]
                                except Exception:
                                    pass
                        dg.update()
        finally:
            for md, v in arm_vis:
                md.show_viewport = v
        try:
            return self._swap(baked, keys)
        except Exception:
            # 途中で失敗したら（リンクされたオブジェクトで名前を変えられないなど）、入れ替えた分を元に戻す。
            # with の __enter__ で例外が出ると __exit__ は呼ばれないので、ここで戻さないと元のオブジェクトの名前が変わったまま残る
            self.__exit__(None, None, None)
            for me in baked.values():
                try:
                    if me.users == 0:
                        bpy.data.meshes.remove(me)
                except Exception:
                    pass
            raise

    def _swap(self, baked, keys):
        out = set(self.objs)
        for ob, me in baked.items():
            name = ob.name
            ob.name = name + "__spu_orig"
            try:
                nob = bpy.data.objects.new(name, me)
            except Exception:
                ob.name = name
                raise
            self.swaps.append((ob, nob, name))
            for c in ob.users_collection:
                c.objects.link(nob)
            nob.parent = ob.parent
            nob.parent_type = ob.parent_type
            nob.parent_bone = ob.parent_bone
            nob.matrix_parent_inverse = ob.matrix_parent_inverse.copy()
            nob.matrix_basis = ob.matrix_basis.copy()
            for vg in ob.vertex_groups:
                nob.vertex_groups.new(name=vg.name)
            # アーマチュアのボーンに無い頂点グループ（別のリグ用など）は消す。Blender の USD 書き出しはそれを 1 つずつ
            # primvar として書くため、Maya の読み込みが極端に遅くなる（1 メッシュ 10 秒近く）。スキンには使われない
            bones = set()
            for md in ob.modifiers:
                if md.type == "ARMATURE" and md.object is not None and md.object.type == "ARMATURE":
                    bones.update(b.name for b in md.object.data.bones)
            if bones:
                for vg in [vg for vg in nob.vertex_groups if vg.name not in bones]:
                    nob.vertex_groups.remove(vg)
            if keys.get(ob):
                nob.shape_key_add(name=ob.data.shape_keys.key_blocks[0].name, from_mix=False)
                for kname, rel, smin, smax, vgn, co in keys[ob]:
                    kb = nob.shape_key_add(name=kname, from_mix=False)
                    if len(co) == len(kb.data) * 3:
                        kb.data.foreach_set("co", co)
                    kb.slider_min, kb.slider_max, kb.vertex_group = smin, smax, vgn
                src, dst = ob.data.shape_keys, nob.data.shape_keys
                for kb in src.key_blocks:
                    if kb.name in dst.key_blocks:
                        dst.key_blocks[kb.name].value = kb.value
                        dst.key_blocks[kb.name].mute = kb.mute
                        if kb.relative_key.name in dst.key_blocks:
                            dst.key_blocks[kb.name].relative_key = dst.key_blocks[kb.relative_key.name]
                if src.animation_data and src.animation_data.action:
                    ad = dst.animation_data_create()
                    ad.action = src.animation_data.action
                    try:
                        ad.action_slot = src.animation_data.action_slot
                    except Exception:
                        pass
            for i, slot in enumerate(ob.material_slots):
                if i < len(nob.material_slots) and slot.link == "OBJECT":
                    nob.material_slots[i].link = "OBJECT"
                    nob.material_slots[i].material = slot.material
            for md in ob.modifiers:
                if md.type == "ARMATURE" and md.object is not None and md.object.type == "ARMATURE" and md.show_render:
                    nm = nob.modifiers.new(md.name, "ARMATURE")
                    nm.object = md.object
                    nm.use_vertex_groups = md.use_vertex_groups
                    nm.use_bone_envelopes = md.use_bone_envelopes
                    nm.use_deform_preserve_volume = md.use_deform_preserve_volume
            try:
                ob.select_set(False)
                nob.select_set(True)
            except Exception:
                pass
            out.discard(ob)
            out.add(nob)
        core.log("ミラーなどのモディファイアを適用して書き出すスキンメッシュ: %s" % ", ".join(n for _o, _n, n in self.swaps))
        return out

    def __exit__(self, *exc):
        for ob, nob, name in reversed(self.swaps):
            me = nob.data
            try:
                bpy.data.objects.remove(nob, do_unlink=True)
                bpy.data.meshes.remove(me)
            except Exception:
                pass
            ob.name = name
            try:
                ob.select_set(True)
            except Exception:
                pass
        return False


def _drop_vertex_group_primvars(path, objs):
    """
    Blender の USD 書き出しは、スキンメッシュの頂点グループ（ボーンに無いもの＝別のリグ用・ミラー用など）を 1 つずつ
    頂点の float primvar として書く。スキンには使われず、Maya の読み込みが極端に遅くなる（数十個あると 1 メッシュ 10 秒近く）ので消す
    """
    try:
        from pxr import Sdf, Tf, Usd, UsdGeom, UsdSkel
        names = set()
        for ob in objs:
            if ob.type == "MESH":
                names.update(Tf.MakeValidIdentifier(vg.name) for vg in ob.vertex_groups)
                # Blender 4.x で書き出しのあいだだけ「__U」の形にした名前（_AsciiNames）
                names.update(Tf.MakeValidIdentifier(_AsciiNames._fit(usdkit.u_encode(vg.name), vg.name))
                             for vg in ob.vertex_groups)
        if not names:
            return 0
        stage = Usd.Stage.Open(path)
        n = 0
        for prim in stage.Traverse():
            if not prim.IsA(UsdGeom.Mesh) or not UsdSkel.BindingAPI(prim).GetJointIndicesPrimvar():
                continue
            for pv in UsdGeom.PrimvarsAPI(prim).GetPrimvars():
                if pv.GetPrimvarName() in names and pv.GetInterpolation() == UsdGeom.Tokens.vertex \
                        and pv.GetTypeName() == Sdf.ValueTypeNames.FloatArray:
                    prim.RemoveProperty(pv.GetAttr().GetName())
                    n += 1
        if n:
            stage.GetRootLayer().Save()
            core.log("スキンに使わない頂点グループの primvar を %d 個省きました" % n)
        return n
    except Exception as e:
        core.log("頂点グループの primvar を整理できません（そのまま使います）: %s" % e)
        return 0


class _AsciiNames(object):
    """
    Blender 5.0 より前の USD 書き出しは、全角の名前（日本語など）を「___」にする（どの名前だったか分からなくなり、
    マテリアルを名前で割り当てられない）。書き出しのあいだだけ、オブジェクト・そのデータ（メッシュなど）・マテリアルの
    名前を「__U7ACB」の形（Unity 版と同じ。読み込み側が元に戻す）に置き換え、終わったら必ず元に戻す（シーンには何も残さない）
    """
    LIMIT = 63          # Blender の名前の長さの上限（バイト。置き換えた名前は半角だけ）

    def __init__(self, objs):
        self.objs = objs
        self.done = []
        self.renamed = {}       # 元の名前 → USD に書いた名前を元に戻したもの（長すぎて切ったときだけ元の名前と違う）

    @staticmethod
    def needed():
        return True

    @staticmethod
    def must(name):
        """置き換える名前か。5.0 より前は半角以外を含む名前すべて、5.0 以降は絵文字など BMP の外の文字を含む名前だけ
        （5.2 の書き出しも絵文字は「_」にする。日本語はそのまま書ける）"""
        if tuple(bpy.app.version[:2]) < (5, 0):
            return not all(ord(c) < 128 for c in name)
        return any(ord(c) > 0xFFFF for c in name)

    @classmethod
    def _fit(cls, enc, name):
        if len(enc) <= cls.LIMIT:
            return enc
        # 長すぎる名前は「__UXXXX」の途中で切れないように切り、元の名前の短いハッシュを付ける（前半が同じ別の名前、
        # 例えば同じ前半のオブジェクトとマテリアルが同じ名前にならないように。Maya はそれを「…1」に改名して照合できなくなる）。
        # 重なったときに Blender が付ける .001 の分も空ける
        import zlib
        tail = "_%04x" % (zlib.crc32(name.encode("utf-8")) & 0xFFFF)
        out = ""
        for p in re.findall(r"__U[0-9A-F]{4}|.", enc, re.S):
            if len(out) + len(p) > cls.LIMIT - 4 - len(tail):
                break
            out += p
        return out + tail

    def __enter__(self):
        if not self.needed():
            return self
        ids, seen = [], set()
        for ob in self.objs:
            cands = [ob, getattr(ob, "data", None)] + [s.material for s in getattr(ob, "material_slots", [])]
            for idb in cands:
                if idb is None or idb.as_pointer() in seen:
                    continue
                seen.add(idb.as_pointer())
                ids.append(idb)
        try:
            for idb in ids:
                name = idb.name
                if not self.must(name) or getattr(idb, "library", None) is not None:
                    continue
                idb.name = self._fit(usdkit.u_encode(name), name)
                self.done.append((idb, name))
                self.renamed[name] = usdkit.u_decode(idb.name)
            self._rename_parts()
        except Exception:
            self.__exit__(None, None, None)
            raise
        if self.done or self.parts:
            core.log("全角の名前 %d 個を、書き出しのあいだだけ「__U」の形にしました（Blender %d.%d の USD 書き出しの制限）"
                     % ((len(self.done) + len(self.parts),) + tuple(bpy.app.version[:2])))
        return self

    parts = ()

    def _rename_parts(self):
        """
        ボーン・頂点グループ・シェイプキー・UV マップの名前。戻すときは逆の順番で、今の名前で探して戻す。
          * ボーンを先に変える（Blender はボーンの名前を変えると、そのアーマチュアを使うメッシュの頂点グループ・
            アクションの F カーブのパス・コンストレイントの対象も一緒に変える）。残った頂点グループだけ自分で変える
          * シェイプキーも、名前を変えると Blender が F カーブのパス（key_blocks["…"]）を一緒に変える
          * UV マップは、マテリアルのノード（UV マップ・ノーマルマップ）の参照も一緒に変える
        """
        self.parts = []
        enc = lambda n: self._fit(usdkit.u_encode(n), n)
        ascii_ = lambda n: not self.must(n)
        arms = []
        for ob in self.objs:
            if ob.type == "ARMATURE" and ob.data not in arms and getattr(ob.data, "library", None) is None:
                arms.append(ob.data)
        for arm in arms:
            for b in list(arm.bones):
                if ascii_(b.name):
                    continue
                old = b.name
                b.name = enc(old)
                self.parts.append((arm.bones, b.name, old))
        for ob in self.objs:
            if ob.type != "MESH" or getattr(ob.data, "library", None) is not None:
                continue
            for vg in list(ob.vertex_groups):
                if not ascii_(vg.name):
                    old = vg.name
                    vg.name = enc(old)
                    self.parts.append((ob.vertex_groups, vg.name, old))
            sk = ob.data.shape_keys
            if sk is not None:
                for kb in list(sk.key_blocks):
                    if not ascii_(kb.name):
                        old = kb.name
                        kb.name = enc(old)
                        self.parts.append((sk.key_blocks, kb.name, old))
            for uv in list(ob.data.uv_layers):
                if ascii_(uv.name):
                    continue
                old = uv.name
                uv.name = enc(old)
                self.parts.append((ob.data.uv_layers, uv.name, old))
                for s in ob.material_slots:
                    m = s.material
                    if m is None or not m.node_tree or getattr(m, "library", None) is not None:
                        continue
                    for nd in m.node_tree.nodes:
                        if getattr(nd, "uv_map", None) == old:
                            nd.uv_map = uv.name
                            self.parts.append((nd, None, old))

    def __exit__(self, *exc):
        for coll, new, old in reversed(list(self.parts)):
            try:
                if new is None:
                    coll.uv_map = old          # マテリアルのノード
                else:
                    item = coll.get(new)
                    if item is not None:
                        item.name = old
            except Exception as e:
                core.log("名前を元に戻せません %s: %s" % (old, e))
        self.parts = []
        for idb, name in reversed(self.done):
            try:
                idb.name = name
            except Exception as e:
                core.log("名前を元に戻せません %s: %s" % (name, e))
        self.done = []
        return False


def _export(path, o, objs):
    if o.get("rig"):
        with _BakedSkinMeshes(objs) as objs2:
            return _export2(path, o, objs2)
    return _export2(path, o, objs)


def _export2(path, o, objs):
    op = bpy.ops.wm.usd_export
    kw = _op_kwargs(op, filepath=path, selected_objects_only=True,
                    export_animation=bool(o.get("animation")) and _is_animated(objs),
                    export_materials=bool(o.get("materials")), generate_preview_surface=True,
                    export_textures=False, export_textures_mode="KEEP", export_uvmaps=True, export_normals=True,
                    export_hair=False, export_armatures=bool(o.get("rig")), export_shapekeys=bool(o.get("rig")),
                    use_instancing=False, evaluation_mode="RENDER", root_prim_path=_skel_root(o, objs),
                    export_subdivision="IGNORE", export_lights=False, export_cameras=False, relative_paths=False)
    names = _AsciiNames(objs)
    with names:
        op(**kw)
    if o.get("rig"):
        _drop_vertex_group_primvars(path, objs)
    try:
        _write_track(path, o, objs)
    except Exception as e:
        core.log("カメラ・ロケーターを書けません: %s" % e)
    try:
        # ライトは Blender の USD 書き出しに任せず（export_lights=False）、ストックの仕上げのあとに UsdLux で書く
        specs = _collect_lights(list(objs), o)
        if specs:
            o["light_specs"] = specs
            o["light_src_up"] = "Z"
            o["light_fps"] = scene_fps()
    except Exception as e:
        import traceback
        core.log("ライトを読み取れません: %s\n%s" % (e, traceback.format_exc()))
    mats = {}
    if o.get("materials"):
        for ob in objs:
            for slot in ob.material_slots:
                m = slot.material
                # 長すぎて切った名前で USD に書いたマテリアルは、その名前で照合する（中身の "name" は元の名前のまま）
                key = names.renamed.get(m.name, m.name) if m is not None else None
                if m is None or key in mats:
                    continue
                try:
                    cm = extract_material(m)
                except Exception as e:
                    core.log("マテリアルを読み取れません %s: %s" % (m.name, e))
                    cm = None
                if cm:
                    mats[key] = cm
    return mats


# --------------------------------------------------------------------------------------
# ライト（ストック: Blender のライト・World の環境テクスチャ・発光だけのメッシュ → 共通の形。ペースト: その逆）
# --------------------------------------------------------------------------------------
# Blender の World の正距円筒（Environment Texture）と UsdLux の Dome の向きの違い:
#   Blender: 画像の中央（u=0.5）が +X、u=0.25 が +Y、上が +Z（実測: _test/lights/dome_blender）
#   UsdLux:  Dome のローカルで u=0.5 が +Z、u=0.25 が +X、上が +Y（Arnold の実測も同じ: dome_arnold）
# → Blender の World = ローカルの X → ワールドの Y、Y → Z、Z → X に回した Dome（行ベクトル形式の行列 _WORLD_B）
_WORLD_B = [[0.0, 1.0, 0.0], [0.0, 0.0, 1.0], [1.0, 0.0, 0.0]]
_LIGHT_PROPS = ("type", "energy", "color", "shadow_soft_size", "spot_size", "spot_blend", "show_cone", "shape", "size",
                "size_y", "angle", "use_shadow", "diffuse_factor", "specular_factor", "volume_factor",
                "transmission_factor", "exposure", "normalize", "use_temperature", "temperature", "spread",
                "use_soft_falloff", "use_nodes", "cycles.max_bounces", "cycles.cast_shadow", "cycles.use_multiple_importance_sampling",
                "cycles.is_caustics_light", "shadow_jitter_overblur", "use_shadow_jitter")
_OBJ_VIS = ("visible_camera", "visible_diffuse", "visible_glossy", "visible_transmission", "visible_volume_scatter",
            "visible_shadow")


def _rowmat(M, mpu=1.0, ortho=True):
    """Blender の行列（列ベクトル形式）→ 行ベクトル形式の 4x4（移動は × mpu、スケールは外す）。戻り値: (行列, スケール[3])"""
    W = [[float(M[j][i]) for j in range(4)] for i in range(4)]
    s = [math.sqrt(sum(W[i][j] ** 2 for j in range(3))) for i in range(3)]
    if ortho:
        for i in range(3):
            for j in range(3):
                W[i][j] /= (s[i] or 1.0)
    for j in range(3):
        W[3][j] *= mpu
    return W, s


def _chain(ob):
    c, p = [], ob
    while p is not None:
        c.insert(0, p.name)
        p = p.parent
    return c


def _rna_dump(idb, props):
    out = {}
    for k in props:
        tgt, kk = idb, k
        if "." in k:
            a, kk = k.split(".", 1)
            tgt = getattr(idb, a, None)
        if tgt is None or not hasattr(tgt, kk):
            continue
        v = _rna_value(getattr(tgt, kk))
        if v is not None:
            out[k] = v
    return out


def _rna_load(idb, d):
    for k, v in d.items():
        tgt, kk = idb, k
        if "." in k:
            a, kk = k.split(".", 1)
            tgt = getattr(idb, a, None)
        try:
            if tgt is not None and hasattr(tgt, kk):
                setattr(tgt, kk, v)
        except Exception:
            pass


def _light_tree_ies(ld):
    """ライトのノードの IES テクスチャ: (ファイル, IES ノードの Strength, ノード) / なければ None"""
    nt = getattr(ld, "node_tree", None)
    if not getattr(ld, "use_nodes", False) or nt is None:
        return None
    for n in nt.nodes:
        if n.type == "TEX_IES" and any(o.is_linked for o in n.outputs):
            f = bpy.path.abspath(n.filepath) if n.mode == "EXTERNAL" else ""
            if not f and n.ies is not None:
                f = ""                         # テキストブロックの IES は書き出しで一時ファイルにする
                try:
                    d = os.path.join(core.temp_dir(), "blender_ies")
                    os.makedirs(d, exist_ok=True)
                    f = os.path.join(d, core.sanitize(n.ies.name) + ".ies")
                    with open(f, "w") as fh:
                        fh.write(n.ies.as_string())
                except Exception:
                    f = ""
            st = n.inputs.get("Strength")
            return (f.replace("\\", "/"), float(st.default_value) if st is not None and not st.is_linked else 1.0, n)
    return None


def _emission_of(mat):
    """発光だけのマテリアル（出力の Surface に Emission がつながっている）: (色, 強さ) / ちがえば None"""
    if mat is None or not mat.use_nodes or mat.node_tree is None:
        return None
    out = next((n for n in mat.node_tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None) or \
        next((n for n in mat.node_tree.nodes if n.type == "OUTPUT_MATERIAL"), None)
    if out is None or not out.inputs["Surface"].is_linked:
        return None
    p = _emission_parts(out.inputs["Surface"].links[0].from_node)
    if p is None:
        return None
    n = p["em"]
    c, s = n.inputs["Color"], n.inputs["Strength"]
    return ([float(x) for x in c.default_value[:3]] if not c.is_linked else [1.0, 1.0, 1.0],
            float(s.default_value) if not s.is_linked else 1.0)


def _emission_parts(n):
    """このツールが作る発光の形をたどる（_emission_material）:
      カメラに見せない: Mix(Light Path の Is Camera Ray, 光, カメラ用)
      片面:             Mix(Geometry の Backfacing, 表, 裏)
      元のメッシュを見せない: Add(Emission, Transparent)
    戻り値: {'em','cam_hidden','one_sided','mesh_hidden'} / 発光でなければ None"""
    r = {"em": None, "cam_hidden": False, "one_sided": False, "mesh_hidden": False}

    def fac_from(m, ntype, sock):
        return m.type == "MIX_SHADER" and m.inputs[0].is_linked and m.inputs[0].links[0].from_node.type == ntype \
            and m.inputs[0].links[0].from_socket.name == sock and m.inputs[1].is_linked
    if fac_from(n, "LIGHT_PATH", "Is Camera Ray"):
        r["cam_hidden"] = True
        n = n.inputs[1].links[0].from_node
    if fac_from(n, "NEW_GEOMETRY", "Backfacing"):
        r["one_sided"] = True
        n = n.inputs[1].links[0].from_node
    if n.type == "ADD_SHADER":
        a = [i.links[0].from_node for i in n.inputs if i.is_linked]
        ems = [x for x in a if x.type == "EMISSION"]
        if len(a) == 2 and len(ems) == 1 and any(x.type == "BSDF_TRANSPARENT" for x in a):
            r["mesh_hidden"] = True
            n = ems[0]
    if n.type != "EMISSION":
        return None
    r["em"] = n
    return r


def _world_env(world):
    """World の環境テクスチャ: {'texture','strength','color','rot'(3x3 列ベクトル形式),'bg','env','map'} / なければ None"""
    if world is None or not world.use_nodes or world.node_tree is None:
        return None
    nt = world.node_tree
    out = next((n for n in nt.nodes if n.type == "OUTPUT_WORLD" and n.is_active_output), None) or \
        next((n for n in nt.nodes if n.type == "OUTPUT_WORLD"), None)
    if out is None or not out.inputs["Surface"].is_linked:
        return None
    bg = out.inputs["Surface"].links[0].from_node
    if bg.type != "BACKGROUND":
        return None
    col = bg.inputs["Color"]
    env, mp = None, None
    if col.is_linked and col.links[0].from_node.type == "TEX_ENVIRONMENT":
        env = col.links[0].from_node
        v = env.inputs["Vector"]
        if v.is_linked and v.links[0].from_node.type == "MAPPING":
            mp = v.links[0].from_node
    if env is None or env.image is None:
        return None
    from mathutils import Euler
    rot = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    if mp is not None and getattr(mp, "vector_type", "POINT") in ("POINT", "TEXTURE"):
        r = mp.inputs["Rotation"].default_value
        R = Euler((r[0], r[1], r[2]), "XYZ").to_matrix()
        if mp.vector_type == "TEXTURE":
            R = R.inverted()
        rot = [[float(R[i][j]) for j in range(3)] for i in range(3)]
    st = bg.inputs["Strength"]
    return {"texture": _image_path(env.image).replace("\\", "/"), "strength": float(st.default_value),
            "color": [1.0, 1.0, 1.0], "rot": rot, "bg": bg, "env": env, "map": mp}


def _dome_world_matrix(rot):
    """環境テクスチャの回転（列ベクトル形式の R）→ Dome のワールドの行列（行ベクトル形式）: W = B · R"""
    B = _WORLD_B
    W3 = [[sum(B[i][k] * rot[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
    return [W3[0] + [0.0], W3[1] + [0.0], W3[2] + [0.0], [0.0, 0.0, 0.0, 1.0]]


def _collect_lights(objs, o):
    """選んだもの → lights.new_spec のリスト"""
    from . import lights
    sc = bpy.context.scene
    mpu = up_and_mpu()[1]
    lts = [ob for ob in objs if ob.type == "LIGHT"]
    emit = []
    for ob in objs:
        if ob.type == "MESH" and ob.material_slots:
            em = [_emission_of(s.material) for s in ob.material_slots]
            if em and all(e is not None for e in em):
                emit.append((ob, em[0]))
    env = _world_env(sc.world) if lts else None      # World は、ライトを選んでいるときだけ一緒にストックする
    if not lts and not emit and not env:
        return []

    def anim_of(idb):
        ad = getattr(idb, "animation_data", None)
        return bool(ad and (ad.action or len(ad.drivers)))
    anim = bool(o.get("animation")) and (
        _is_animated(lts + [e[0] for e in emit]) or any(anim_of(ob.data) for ob in lts)
        or (env is not None and anim_of(sc.world.node_tree)))
    frames = list(range(sc.frame_start, sc.frame_end + 1)) if anim else [sc.frame_current]
    ie = lights.cycles_ies_factor()
    specs = {}
    cur = sc.frame_current
    try:
        for f in frames:
            if anim:
                sc.frame_set(f)
            for ob in lts:
                ld = ob.data
                W, s = _rowmat(ob.matrix_world, mpu)
                ex = float(getattr(ld, "exposure", 0.0) or 0.0)
                P = float(ld.energy) * 2.0 ** ex
                sp = specs.get(ob.name)
                if sp is None:
                    sp = specs[ob.name] = lights.new_spec(ob.name, _chain(ob), "sphere", source="blender_" + ld.type.lower())
                    sp["exposure"] = ex
                    sp["shadow"] = bool(getattr(ld, "use_shadow", True))
                    sp["diffuse"] = float(getattr(ld, "diffuse_factor", 1.0))
                    sp["specular"] = float(getattr(ld, "specular_factor", 1.0))
                    sp["camera"] = bool(getattr(ob, "visible_camera", False)) if ld.type == "AREA" else False
                    if getattr(ld, "use_temperature", False):
                        sp["temperature"] = float(ld.temperature)
                    nat = {"app": "blender", "kind": "light", "props": _rna_dump(ld, _LIGHT_PROPS),
                           "obj": _rna_dump(ob, _OBJ_VIS), "files": []}
                    if getattr(ld, "use_nodes", False) and ld.node_tree is not None:
                        gr = {}
                        nat["tree"] = _dump_tree(ld.node_tree, nat["files"], gr)
                        nat["groups"] = gr
                        if _light_tree_ies(ld):
                            nat["ies_k"] = ie        # Blender の版で IES の明るさが違う（貼るときに合わせる）
                        for n in ld.node_tree.nodes:
                            if n.type == "TEX_IES" and n.mode == "EXTERNAL" and n.filepath:
                                nat["files"].append({"node": n.name, "path": bpy.path.abspath(n.filepath).replace("\\", "/"),
                                                     "ies": True})
                    sp["native"] = nat
                q = P
                norm = bool(getattr(ld, "normalize", True))
                if ld.type in ("POINT", "SPOT"):
                    r = float(ld.shadow_soft_size) * (s[0] + s[1] + s[2]) / 3.0
                    ies = _light_tree_ies(ld)
                    if ies and ies[0]:
                        pk = lights.ies_peak(ies[0]) or lights.K_LM
                        sp.update(point=True, radius=0.0, ies={"file": ies[0], "radius": r})
                        q = lights.cycles_to_q("ies", P * ies[1], ies_peak_cd=pk)
                    elif r > 0:
                        sp.update(point=False, radius=r)
                        q = lights.cycles_to_q("sphere", P, radius_m=r)
                    else:
                        sp.update(point=True, radius=0.0)
                        q = lights.cycles_to_q("point", P)
                    if ld.type == "SPOT":
                        sp["spot"] = lights.spot_from_blender(ld.spot_size, ld.spot_blend)
                elif ld.type == "SUN":
                    sp.update(type="distant", angle=math.degrees(float(ld.angle)))
                    q = P
                else:
                    shp = ld.shape
                    if shp in ("DISK", "ELLIPSE"):
                        rx, ry = float(ld.size) * s[0] / 2.0, float(ld.size_y if shp == "ELLIPSE" else ld.size) * s[1] / 2.0
                        r = math.sqrt(rx * ry)
                        sp.update(type="disk", radius=r)
                        a = math.pi * r * r
                    else:
                        w = float(ld.size) * s[0]
                        h = float(ld.size_y if shp == "RECTANGLE" else ld.size) * s[1]
                        sp.update(type="rect", width=w, height=h)
                        a = w * h
                    q = lights.cycles_to_q("rect", P, area_m2_=a if norm else 1.0)
                    # 面光源の「広がり」（spread）は UsdLux に無いので、元のノードの設定でだけ戻る
                sp["samples"].append({"t": f if anim else None, "world": W, "q": q,
                                      "color": [float(x) for x in ld.color[:3]]})
            for ob, em in emit:
                key = "emit:" + ob.name
                sp = specs.get(key)
                if sp is None:
                    sp = specs[key] = lights.new_spec(ob.name + "_light", _chain(ob) + ["light"], "mesh",
                                                      mesh_chain=_chain(ob), source="blender_emission")
                    m0 = ob.material_slots[0].material
                    o0 = next((n for n in m0.node_tree.nodes if n.type == "OUTPUT_MATERIAL"), None) if m0 and m0.node_tree else None
                    parts = _emission_parts(o0.inputs["Surface"].links[0].from_node) \
                        if o0 is not None and o0.inputs["Surface"].is_linked else None
                    parts = parts or {"cam_hidden": False, "one_sided": False, "mesh_hidden": False}
                    sp["camera"] = bool(getattr(ob, "visible_camera", True)) and not parts["cam_hidden"]
                    sp["mesh_visible"] = not parts["mesh_hidden"]
                    # Cycles の発光は両面から出る（このツールが片面にしたものを除く）
                    sp["two_sided"] = not parts["one_sided"]
                e2 = _emission_of(ob.material_slots[0].material) if anim else em
                W, _s = _rowmat(ob.matrix_world, mpu)
                sp["samples"].append({"t": f if anim else None, "world": W, "q": e2[1], "color": e2[0]})
            if env:
                sp = specs.get("world")
                if sp is None:
                    nat = {"app": "blender", "kind": "world", "files": []}
                    gr = {}
                    nat["tree"] = _dump_tree(sc.world.node_tree, nat["files"], gr)
                    nat["groups"] = gr
                    nat["props"] = {"cycles_visibility.camera": bool(getattr(getattr(sc.world, "cycles_visibility", None), "camera", True))}
                    sp = specs["world"] = lights.new_spec(core.sanitize(sc.world.name) or "World", [core.sanitize(sc.world.name) or "World"],
                                                          "dome", texture=env["texture"], source="blender_world", native=nat)
                    sp["camera"] = nat["props"]["cycles_visibility.camera"]
                e2 = _world_env(sc.world) if anim else env
                sp["samples"].append({"t": f if anim else None, "world": _dome_world_matrix(e2["rot"]),
                                      "q": e2["strength"], "color": [1.0, 1.0, 1.0]})
    finally:
        if anim:
            sc.frame_set(cur)
    out = []
    for sp in specs.values():
        sp["q"], sp["color"] = sp["samples"][0]["q"], sp["samples"][0]["color"]
        out.append(sp)
    return out


# ---- 貼り付け ----
def _obj_by_path(new):
    """読み込んだオブジェクト: USD のパス → オブジェクト（「Xform > メッシュ 1 つ」は 1 つのオブジェクト）"""
    out = {}
    for ob in new:
        names, p = [], ob
        while p is not None:
            names.append(_DUP_SUFFIX.sub("", p.name))
            p = p.parent
        out["/" + "/".join(reversed(names))] = ob
    return out


def _set_world_keys(ob, l, mpu_scene, frames_fn=None):
    """USD のワールド行列（ステージ = シーンの単位）→ matrix_world。動くものは毎サンプルのキー"""
    from mathutils import Matrix
    sc = bpy.context.scene
    smps = l["world"]
    anim = len(smps) > 1
    ob.rotation_mode = "XYZ"
    cur = sc.frame_current
    try:
        for t, W in smps:
            M = Matrix([[W[c][r] for c in range(4)] for r in range(4)])
            if anim:
                fr = int(math.floor(t))
                sc.frame_set(fr, subframe=float(t) - fr)
            ob.matrix_world = M
            if anim:
                ob.keyframe_insert("location", frame=t)
                ob.keyframe_insert("rotation_euler", frame=t)
    finally:
        if anim:
            sc.frame_set(cur)


def _key_prop(idb, attr, l, fn, owner=None):
    """強さ（q のサンプル）のアニメーション → キー"""
    if not l.get("q_samples"):
        return
    for t, q in l["q_samples"]:
        try:
            setattr(idb, attr, fn(q))
            (owner or idb).keyframe_insert(attr if owner is None else attr, frame=t)
        except Exception:
            pass


def _restore_light_tree(ld, nat):
    images = {}
    for F in nat.get("files") or []:
        if F.get("ies"):
            continue
        p = F.get("resolved") or F.get("path")
        try:
            images[F["node"]] = bpy.data.images.load(p, check_existing=True)
        except Exception:
            pass
    ld.use_nodes = True
    ok = _restore_tree(ld.node_tree, nat["tree"], images, {}, nat.get("groups") or {})
    for F in nat.get("files") or []:
        if F.get("ies"):
            n = ld.node_tree.nodes.get(F["node"])
            if n is not None:
                n.mode = "EXTERNAL"
                n.filepath = F.get("resolved") or F.get("path") or ""
    return ok


def create_lights(ls, o, new):
    """read_lights の結果 → Blender のライト・World・発光マテリアル。作ったオブジェクトを new に足す"""
    from . import lights
    sc = bpy.context.scene
    by_path = _obj_by_path(new)
    col = sc.collection
    native = o.get("native_materials", True)
    ie = lights.cycles_ies_factor()
    made, skipped = 0, []
    for l in ls:
        try:
            nat = l.get("native") or {}
            nat_ok = native and nat.get("app") == "blender"
            t = l["type"]
            if t == "dome":
                _make_world(l, nat if nat_ok and nat.get("kind") == "world" else None)
                made += 1
                continue
            if t == "mesh":
                ob = by_path.get(l["mesh"]) or by_path.get(l["mesh"].rsplit("/", 1)[0])
                if ob is None or ob.type != "MESH":
                    skipped.append(l["name"])
                    continue
                if nat_ok or l.get("source") == "blender_emission" and native:
                    made += 1           # Blender の発光マテリアルは、マテリアルの方で元どおりに戻っている
                    continue
                _emission_material(ob, l)
                made += 1
                continue
            name = l["name"]
            if t == "distant":
                ld = bpy.data.lights.new(name, "SUN")
            elif t == "sphere":
                ld = bpy.data.lights.new(name, "SPOT" if l.get("spot") else "POINT")
            else:
                ld = bpy.data.lights.new(name, "AREA")
            ob = bpy.data.objects.new(name, ld)
            col.objects.link(ob)
            par = by_path.get(l["parent"]) if l.get("parent") else None
            if par is not None:
                ob.parent = par
            if nat_ok and nat.get("kind") == "light":
                if nat["props"].get("type") and nat["props"]["type"] != ld.type:
                    ld.type = nat["props"]["type"]
                _rna_load(ld, nat["props"])
                _rna_load(ob, nat.get("obj") or {})
                if nat.get("tree"):
                    _restore_light_tree(ld, nat)
                    if nat.get("ies_k") and abs(float(nat["ies_k"]) - ie) > 1e-9:
                        ld.energy = float(ld.energy) * float(nat["ies_k"]) / ie
                # 新しい版の設定（色温度・露出・ノーマライズ）が、貼る側の版に無いとき: 色と強さに入れる
                pr = nat["props"]
                if pr.get("use_temperature") and not hasattr(ld, "use_temperature"):
                    ld.color = lights.final_color({"color": pr.get("color") or [1, 1, 1], "temperature": pr.get("temperature")})
                if pr.get("exposure") and not hasattr(ld, "exposure"):
                    ld.energy = float(ld.energy) * 2.0 ** float(pr["exposure"])
                if pr.get("normalize") is False and not hasattr(ld, "normalize") and ld.type == "AREA":
                    m_ = up_and_mpu()[1] or 1.0
                    ld.energy = float(ld.energy) * lights.area_m2(l) / (m_ * m_)
                _set_world_keys(ob, l, None)
                if l.get("q_samples"):
                    ex = 2.0 ** float(getattr(ld, "exposure", 0.0) or 0.0)
                    e0 = float(ld.energy)          # 版の違いを合わせた後の値
                    q0 = l["q"] or 1.0
                    for tt, q in l["q_samples"]:
                        ld.energy = e0 * q / q0
                        ld.keyframe_insert("energy", frame=tt)
                if l.get("color_samples"):
                    for tt, c in l["color_samples"]:
                        ld.color = c
                        ld.keyframe_insert("color", frame=tt)
                new.append(ob)
                made += 1
                continue
            _fill_light(ld, ob, l, ie)
            _set_world_keys(ob, l, None)
            new.append(ob)
            made += 1
        except Exception as e:
            import traceback
            core.log("ライトを作れません %s: %s\n%s" % (l.get("name"), e, traceback.format_exc()))
            skipped.append(l.get("name"))
    if made:
        core.log("ライトを作りました: %d 個" % made)
    if skipped:
        core.notify("作れなかったライトがあります: %s" % ", ".join(str(s) for s in skipped[:5]), error=True)
    return made


def _fill_light(ld, ob, l, ie):
    from . import lights
    t = l["type"]
    e = float(l.get("exposure") or 0.0)
    has_ex = hasattr(ld, "exposure")
    k = 2.0 ** e if has_ex else 1.0
    if has_ex:
        ld.exposure = e
    if l.get("temperature") and hasattr(ld, "use_temperature"):
        ld.use_temperature = True
        ld.temperature = float(l["temperature"])
        ld.color = l["color"]
    else:
        ld.color = lights.final_color(l)
    ld.use_shadow = bool(l.get("shadow", True))
    for a, v in (("diffuse_factor", l.get("diffuse", 1.0)), ("specular_factor", l.get("specular", 1.0))):
        if hasattr(ld, a):
            setattr(ld, a, float(v))
    if t == "distant":
        ld.angle = math.radians(float(l.get("angle") or 0.0))
    elif t == "sphere":
        ld.shadow_soft_size = float(l.get("radius") or 0.0) / (up_and_mpu()[1] or 1.0)
        if l.get("spot"):
            ld.spot_size, ld.spot_blend = lights.spot_to_blender(l["spot"])
        if l.get("ies"):
            ld.use_nodes = True
            nt = ld.node_tree
            em = next((n for n in nt.nodes if n.type == "EMISSION"), None)
            if em is not None:
                ies = nt.nodes.new("ShaderNodeTexIES")
                ies.mode = "EXTERNAL"
                ies.filepath = l["ies"]["file"]
                ies.location = (em.location[0] - 250, em.location[1] - 150)
                nt.links.new(ies.outputs[0], em.inputs["Strength"])
    else:
        m = up_and_mpu()[1] or 1.0
        if t == "disk":
            ld.shape = "DISK"
            ld.size = 2.0 * float(l["radius"]) / m
        elif t == "cylinder":
            ld.shape = "RECTANGLE"
            ld.size, ld.size_y = float(l["length"]) / m, math.pi * float(l["radius"]) / m
            core.log("Blender: 円柱のライト %s は同じ面積の四角形にします" % l["name"])
        else:
            ld.shape = "RECTANGLE"
            ld.size, ld.size_y = float(l["width"]) / m, float(l["height"]) / m
        if hasattr(ld, "normalize"):
            ld.normalize = True
        if hasattr(ob, "visible_camera"):
            ob.visible_camera = bool(l.get("camera", True))
    ld.energy = lights.cycles_values(l)["energy"] / k
    if l.get("q_samples"):
        for tt, q in l["q_samples"]:
            ld.energy = lights.cycles_values(l, q)["energy"] / k
            ld.keyframe_insert("energy", frame=tt)
    if l.get("color_samples"):
        for tt, c in l["color_samples"]:
            ld.color = c if (l.get("temperature") and hasattr(ld, "use_temperature")) else lights.final_color(l, c)
            ld.keyframe_insert("color", frame=tt)


def _emission_material(ob, l):
    """メッシュライト → 発光のマテリアル。カメラに光を見せないライト（Arnold の Light Visible オフなど）は、
    カメラの光線では元のマテリアル（元のメッシュを見せないなら透明）、それ以外の光線では発光にする"""
    from . import lights
    hide_light = not l.get("camera", True)
    show_mesh = l.get("mesh_visible", True)
    olds = [s.material for s in ob.material_slots] or [None]
    made = {}
    for i, old in enumerate(olds):
        key = old.name if old is not None else None
        if key in made:
            m = made[key]
        else:
            m = bpy.data.materials.new(((old.name if old else ob.name) + "_light")[:60])
            m.use_nodes = True
            nt = m.node_tree
            nt.nodes.clear()
            out = nt.nodes.new("ShaderNodeOutputMaterial")
            em = nt.nodes.new("ShaderNodeEmission")
            em.location = (-450, 200)
            em.inputs["Color"].default_value = list(lights.final_color(l)) + [1.0]
            em.inputs["Strength"].default_value = float(l["q"])
            for tt, q in l.get("q_samples") or []:
                em.inputs["Strength"].default_value = float(q)
                em.inputs["Strength"].keyframe_insert("default_value", frame=tt)
            light_out = em.outputs[0]
            if not show_mesh:
                # 元のメッシュを見せない（Arnold の Show Original Mesh オフ）: 光は出すが、ほかの光は通す
                add = nt.nodes.new("ShaderNodeAddShader")
                add.location = (-300, 300)
                tr0 = nt.nodes.new("ShaderNodeBsdfTransparent")
                tr0.location = (-650, 350)
                nt.links.new(em.outputs[0], add.inputs[0])
                nt.links.new(tr0.outputs[0], add.inputs[1])
                light_out = add.outputs[0]
            if not l.get("two_sided"):
                # Cycles の発光は両面から出る。Arnold などのメッシュライトは法線の側だけなので、裏は光らせない
                geo = nt.nodes.new("ShaderNodeNewGeometry")
                geo.location = (-650, 650)
                ms = nt.nodes.new("ShaderNodeMixShader")
                ms.location = (-150, 300)
                nt.links.new(geo.outputs["Backfacing"], ms.inputs[0])
                nt.links.new(light_out, ms.inputs[1])
                if show_mesh:
                    bk = nt.nodes.new("ShaderNodeBsdfDiffuse")
                    bk.inputs["Color"].default_value = (0.0, 0.0, 0.0, 1.0)
                else:
                    bk = nt.nodes.new("ShaderNodeBsdfTransparent")
                bk.location = (-650, 0)
                nt.links.new(bk.outputs[0], ms.inputs[2])
                light_out = ms.outputs[0]
                for owner in (m, getattr(m, "cycles", None)):
                    if owner is not None and hasattr(owner, "emission_sampling"):
                        try:
                            owner.emission_sampling = "FRONT"
                        except Exception:
                            pass
            if hide_light:
                lp = nt.nodes.new("ShaderNodeLightPath")
                lp.location = (-450, 450)
                mix = nt.nodes.new("ShaderNodeMixShader")
                mix.location = (-200, 0)
                nt.links.new(lp.outputs["Is Camera Ray"], mix.inputs[0])
                nt.links.new(light_out, mix.inputs[1])
                if show_mesh and old is not None and old.use_nodes and old.node_tree is not None:
                    # 元のマテリアルのノードを複製して、カメラの光線ではそれを見せる
                    src_out = next((n for n in old.node_tree.nodes if n.type == "OUTPUT_MATERIAL" and n.is_active_output), None)
                    try:
                        cam_sh = None
                        if src_out is not None and src_out.inputs["Surface"].is_linked:
                            # 元のツリーのノードを、このマテリアルにそのまま写す
                            mapping = {}
                            for n0 in old.node_tree.nodes:
                                if n0.type == "OUTPUT_MATERIAL":
                                    continue
                                n1 = nt.nodes.new(n0.bl_idname)
                                for prop in ("image", "blend_type", "data_type", "operation", "interpolation", "projection",
                                             "extension", "space", "uv_map", "distribution", "subsurface_method"):
                                    if hasattr(n0, prop):
                                        try:
                                            setattr(n1, prop, getattr(n0, prop))
                                        except Exception:
                                            pass
                                for a, b in zip(n0.inputs, n1.inputs):
                                    if hasattr(a, "default_value") and not a.is_linked:
                                        try:
                                            b.default_value = a.default_value
                                        except Exception:
                                            pass
                                n1.location = (n0.location[0] - 700, n0.location[1] - 400)
                                mapping[n0.name] = n1
                            for lk in old.node_tree.links:
                                if lk.to_node.type == "OUTPUT_MATERIAL":
                                    continue
                                a, b = mapping.get(lk.from_node.name), mapping.get(lk.to_node.name)
                                if a and b:
                                    fo = next((x for x in a.outputs if x.identifier == lk.from_socket.identifier), None)
                                    ti = next((x for x in b.inputs if x.identifier == lk.to_socket.identifier), None)
                                    if fo and ti:
                                        nt.links.new(fo, ti)
                            lk0 = src_out.inputs["Surface"].links[0]
                            n_src = mapping.get(lk0.from_node.name)
                            if n_src is not None:
                                cam_sh = next((x for x in n_src.outputs if x.identifier == lk0.from_socket.identifier), None)
                        if cam_sh is not None:
                            nt.links.new(cam_sh, mix.inputs[2])
                    except Exception as e:
                        core.log("メッシュライトの元のマテリアルを写せません %s: %s" % (ob.name, e))
                    if not mix.inputs[2].is_linked:
                        g = nt.nodes.new("ShaderNodeBsdfDiffuse")
                        g.location = (-450, -200)
                        nt.links.new(g.outputs[0], mix.inputs[2])
                elif show_mesh:
                    g = nt.nodes.new("ShaderNodeBsdfDiffuse")
                    g.location = (-450, -200)
                    nt.links.new(g.outputs[0], mix.inputs[2])
                else:
                    tr = nt.nodes.new("ShaderNodeBsdfTransparent")
                    tr.location = (-450, -200)
                    nt.links.new(tr.outputs[0], mix.inputs[2])
                nt.links.new(mix.outputs[0], out.inputs["Surface"])
            else:
                nt.links.new(light_out, out.inputs["Surface"])
            made[key] = m
        if not ob.material_slots:
            ob.data.materials.append(m)
        else:
            ob.material_slots[i].material = m
    if not show_mesh and not hide_light and hasattr(ob, "visible_camera"):
        pass        # 光としてカメラに見せる（Arnold の Light Visible オン）


def _make_world(l, nat):
    """Dome → 新しい World（今の World は消さずに残し、シーンの World を新しい方にする）"""
    from . import lights
    from mathutils import Matrix
    sc = bpy.context.scene
    w = bpy.data.worlds.new(l["name"] or "Dome")
    w.use_nodes = True
    nt = w.node_tree
    if nat and nat.get("tree"):
        images = {}
        for F in nat.get("files") or []:
            p = F.get("resolved") or F.get("path")
            try:
                img = bpy.data.images.load(p, check_existing=True)
                try:
                    img.colorspace_settings.name = F.get("cs") or img.colorspace_settings.name
                except Exception:
                    pass
                images[F["node"]] = img
            except Exception:
                pass
        if _restore_tree(nt, nat["tree"], images, {}, nat.get("groups") or {}):
            vis = (nat.get("props") or {}).get("cycles_visibility.camera")
            if vis is not None and hasattr(w, "cycles_visibility"):
                w.cycles_visibility.camera = bool(vis)
            env = _world_env(w)
            if env is not None and l.get("q_samples"):
                for tt, q in l["q_samples"]:
                    env["bg"].inputs["Strength"].default_value = float(q)
                    env["bg"].inputs["Strength"].keyframe_insert("default_value", frame=tt)
            sc.world = w
            return w
        nt = w.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.location = (-250, 0)
    nt.links.new(bg.outputs[0], out.inputs["Surface"])
    bg.inputs["Strength"].default_value = float(l["q"])
    bg.inputs["Color"].default_value = list(lights.final_color(l)) + [1.0]
    for tt, q in l.get("q_samples") or []:
        bg.inputs["Strength"].default_value = float(q)
        bg.inputs["Strength"].keyframe_insert("default_value", frame=tt)
    if l.get("texture"):
        env = nt.nodes.new("ShaderNodeTexEnvironment")
        env.location = (-550, 0)
        try:
            env.image = bpy.data.images.load(l["texture"], check_existing=True)
        except Exception as e:
            core.log("Dome の HDRI を読めません %s: %s" % (l["texture"], e))
        nt.links.new(env.outputs["Color"], bg.inputs["Color"])
        tc = nt.nodes.new("ShaderNodeTexCoord")
        tc.location = (-1050, 0)
        mp = nt.nodes.new("ShaderNodeMapping")
        mp.location = (-800, 0)
        mp.vector_type = "POINT"
        nt.links.new(tc.outputs["Generated"], mp.inputs["Vector"])
        nt.links.new(mp.outputs["Vector"], env.inputs["Vector"])
        # 回転: R = B^T · W（W = B · R）。色の倍率は Background の色に
        tint = lights.final_color(l)
        bg.inputs["Color"].default_value = list(tint) + [1.0]
        if max(abs(c - 1.0) for c in tint) > 1e-6:
            mix = nt.nodes.new("ShaderNodeMix")
            mix.data_type = "RGBA"
            mix.blend_type = "MULTIPLY"
            mix.inputs[0].default_value = 1.0
            mix.location = (-300, -200)
            nt.links.new(env.outputs["Color"], mix.inputs[6])
            mix.inputs[7].default_value = list(tint) + [1.0]
            nt.links.new(mix.outputs[2], bg.inputs["Color"])
        smps = l["world"]
        for t, W in smps:
            R = [[sum(_WORLD_B[k][i] * W[k][j] for k in range(3)) for j in range(3)] for i in range(3)]
            e = Matrix(R).to_euler("XYZ")
            mp.inputs["Rotation"].default_value = e
            if len(smps) > 1:
                mp.inputs["Rotation"].keyframe_insert("default_value", frame=t)
    if hasattr(w, "cycles_visibility"):
        w.cycles_visibility.camera = bool(l.get("camera", True))
    sc.world = w
    core.log("Dome を新しい World「%s」にしました（前の World は残しています）" % w.name)
    return w


def _write_track(path, o, objs):
    """
    3D トラッキング: 選択のカメラ（透視）と、子の無いエンプティ（ロケーター）を、毎フレームのワールドの値で USD に書く
    （Nuke の Camera・Axis、ほかのツールのカメラ・ロケーターになる）。レンズは横のアパーチャ＝画像の幅に直す
    （sensor_fit・シフトを含めて Blender の画と同じになる）。値の単位は書き出したステージの単位に合わせる
    """
    from . import track
    cams = [ob for ob in objs if ob.type == "CAMERA" and ob.data.type == "PERSP"]
    locs = [ob for ob in objs if ob.type == "EMPTY" and not ob.children and ob.instance_type == "NONE"]
    skipped = [ob.name for ob in objs if ob.type == "CAMERA" and ob.data.type != "PERSP"]
    if skipped:
        core.log("透視でないカメラは書きません: %s" % ", ".join(skipped[:5]))
    if not cams and not locs:
        return 0
    sc = bpy.context.scene
    r = sc.render
    res = [int(r.resolution_x * r.resolution_percentage / 100), int(r.resolution_y * r.resolution_percentage / 100)]
    pa = float(r.pixel_aspect_x) / float(r.pixel_aspect_y or 1.0)
    from pxr import Usd, UsdGeom
    create = None
    if os.path.isfile(path):
        try:
            st = Usd.Stage.Open(path)
            mpu = UsdGeom.GetStageMetersPerUnit(st) if UsdGeom.StageHasAuthoredMetersPerUnit(st) else up_and_mpu()[1]
            del st
        except Exception:
            create, mpu = ("Z", up_and_mpu()[1]), up_and_mpu()[1]
    else:
        create, mpu = ("Z", up_and_mpu()[1]), up_and_mpu()[1]
    anim = bool(o.get("animation")) and (_is_animated(cams + locs) or any(
        ob.data.animation_data and ob.data.animation_data.action for ob in cams))
    frames = list(range(sc.frame_start, sc.frame_end + 1)) if anim else [sc.frame_current]
    items = {}
    for ob in cams + locs:
        chain, p = [], ob
        while p is not None:
            chain.insert(0, p.name)
            p = p.parent
        order = ob.rotation_mode if ob.rotation_mode in _EULERS else "XYZ"
        items[ob.name] = {"kind": "camera" if ob.type == "CAMERA" else "locator", "chain": chain, "order": order,
                          "samples": [], "res": res, "pa": pa}
    cur = sc.frame_current
    try:
        for f in frames:
            sc.frame_set(f)
            for ob in cams + locs:
                M = ob.matrix_world
                # 行ベクトル形式（転置）・メートル
                W_ = [[M[j][i] for j in range(4)] for i in range(4)]
                for j in range(3):
                    W_[3][j] *= mpu
                smp = {"t": f if anim else None, "world": W_}
                if ob.type == "CAMERA":
                    cd = ob.data
                    smp["focal"], smp["hap"], smp["vap"], smp["hoff"], smp["voff"] = track.film_from_blender(
                        cd.lens, cd.sensor_width, cd.sensor_height, cd.sensor_fit, cd.shift_x, cd.shift_y, res, pa)
                    smp["near"], smp["far"] = cd.clip_start * mpu, cd.clip_end * mpu
                items[ob.name]["samples"].append(smp)
    finally:
        sc.frame_set(cur)
    fps = scene_fps()
    track.write_track(path, list(items.values()), src_up="Z", frames=frames if anim else None, fps=fps, create=create)
    core.log("3D トラッキング: カメラ %d / ロケーター %d を書きました（%d フレーム）" % (len(cams), len(locs), len(frames)))
    return len(items)


def _set_colorspace(img, token, data):
    names = usdkit.CS_CANDIDATES.get(token, []) if not token.startswith("ocio:") else [token[5:]]
    for n in list(names) + (["Non-Color"] if data else ["sRGB"]):
        try:
            img.colorspace_settings.name = n
            return
        except Exception:
            continue


def _load_image(T, data, cache):
    path = T.get("file") or ""
    token = T.get("cs") or ("raw" if data else "srgb_texture")
    key = (path, token)
    if key in cache:
        return cache[key]
    # 同じファイル・同じ色空間の画像が既にあれば使い回す（何度ペーストしても画像が増えないように）
    want = os.path.normcase(os.path.abspath(path)) if path else ""
    for im in bpy.data.images:
        try:
            same = os.path.normcase(os.path.abspath(bpy.path.abspath(im.filepath))) == want
        except Exception:
            same = False
        if same and im.users:
            probe = bpy.data.images.new("_sp_probe", 1, 1)
            _set_colorspace(probe, token, data)
            ok = im.colorspace_settings.name == probe.colorspace_settings.name
            bpy.data.images.remove(probe)
            if ok:
                cache[key] = im
                return im
    first = usdkit.first_tile(path)
    try:
        img = bpy.data.images.load(first, check_existing=False)
    except Exception:
        return None
    if "<UDIM>" in path:
        img.source = "TILED"
        img.filepath = path
        for f in usdkit.udim_files(path):
            m = re.search(r"(\d{4})\.[^.]+$", f)
            if m and int(m.group(1)) != 1001:
                try:
                    img.tiles.new(tile_number=int(m.group(1)))
                except Exception:
                    pass
        try:
            img.reload()
        except Exception:
            pass
    _set_colorspace(img, token, data)
    cache[key] = img
    return img


def build_material(mat, cm, cache):
    mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (400, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    y = [300]

    def tex(T, data):
        img = _load_image(T, data, cache)
        if img is None:
            return None
        n = nt.nodes.new("ShaderNodeTexImage")
        n.image = img
        n.location = (-700, y[0])
        y[0] -= 280
        return n

    for key, names in _PRINCIPLED.items():
        P = cm.get(key)
        s = next((bsdf.inputs.get(n) for n in names if bsdf.inputs.get(n) is not None), None)
        if not P or s is None:
            continue
        is_color = usdkit.KIND[key] == "c"
        v = P.get("value")
        if v is not None:
            try:
                s.default_value = (max(0.0, v[0]), max(0.0, v[1]), max(0.0, v[2]), 1.0) if is_color else float(v) * (0.5 if key in _HALF else 1.0)
            except Exception:
                pass
        T = P.get("tex")
        if not T:
            continue
        n = tex(T, not is_color)
        if n is None:
            continue
        if T.get("invert"):
            inv = nt.nodes.new("ShaderNodeInvert")
            inv.location = (-420, n.location[1])
            nt.links.new(n.outputs["Color"], inv.inputs["Color"])
            s_orig = s
            ch = T.get("ch", "rgb")
            if ch == "a":
                nt.links.new(n.outputs["Alpha"], inv.inputs["Color"])
            nt.links.new(inv.outputs["Color"], s_orig)
            continue
        ch = T.get("ch", "rgb")
        if is_color:
            nt.links.new(n.outputs["Color"], s)
        elif ch == "a":
            nt.links.new(n.outputs["Alpha"], s)
        elif ch in ("r", "g", "b"):     # 使うチャンネルだけ取り出す（R/G/B に別々の情報を詰めたテクスチャでも正しい）
            sep = nt.nodes.new("ShaderNodeSeparateColor")
            sep.location = (-380, n.location[1])
            nt.links.new(n.outputs["Color"], sep.inputs[0])
            nt.links.new(sep.outputs[{"r": 0, "g": 1, "b": 2}[ch]], s)
        else:
            nt.links.new(n.outputs["Color"], s)
    # 半透明: 不透明度テクスチャが無く、ベースカラーの画像にアルファがあれば、そのアルファを使う（髪・まつ毛など）
    op = cm.get("opacity") or {}
    alpha_from_base = False
    if not op.get("tex"):
        bc_link = bsdf.inputs["Base Color"].links[0].from_node if bsdf.inputs["Base Color"].is_linked else None
        img = getattr(bc_link, "image", None) if bc_link is not None else None
        if img is not None and _has_alpha(img) and not bsdf.inputs["Alpha"].is_linked:
            nt.links.new(bc_link.outputs["Alpha"], bsdf.inputs["Alpha"])
            alpha_from_base = True
    if op.get("tex") or alpha_from_base or (op.get("value", 1.0) if op.get("value") is not None else 1.0) < 1.0:
        for attr, val in (("blend_method", "HASHED"), ("surface_render_method", "DITHERED"),
                          ("shadow_method", "HASHED"), ("use_transparent_shadow", True)):
            try:
                setattr(mat, attr, val)
            except Exception:
                pass
    # 発光: 色とテクスチャの両方があるときは掛け合わせる（Unity の発光マスク × 発光色など）
    ec = cm.get("emission_color") or {}
    es = bsdf.inputs.get("Emission Color") or bsdf.inputs.get("Emission")
    if ec.get("tex") and ec.get("value") is not None and es is not None and es.is_linked:
        v = ec["value"]
        if any(abs(c - 1.0) > 1e-3 for c in v[:3]):
            src = es.links[0].from_socket
            try:
                mix = nt.nodes.new("ShaderNodeMix")
                mix.data_type = "RGBA"
                mix.blend_type = "MULTIPLY"
                mix.inputs[0].default_value = 1.0
                nt.links.new(src, mix.inputs[6])
                mix.inputs[7].default_value = (max(0.0, v[0]), max(0.0, v[1]), max(0.0, v[2]), 1.0)
                nt.links.new(mix.outputs[2], es)
            except Exception:
                mix = nt.nodes.new("ShaderNodeMixRGB")
                mix.blend_type = "MULTIPLY"
                mix.inputs[0].default_value = 1.0
                nt.links.new(src, mix.inputs[1])
                mix.inputs[2].default_value = (max(0.0, v[0]), max(0.0, v[1]), max(0.0, v[2]), 1.0)
                nt.links.new(mix.outputs[0], es)
    if (cm.get("emission_weight") or {}).get("value") and not (bsdf.inputs.get("Emission Strength") is None):
        if ec.get("tex") or any(c > 0 for c in (ec.get("value") or [0])):
            bsdf.inputs["Emission Strength"].default_value = max(bsdf.inputs["Emission Strength"].default_value, 1.0)
    nrm, bmp = cm.get("normal"), cm.get("bump")
    if nrm and nrm.get("tex"):
        n = tex(dict(nrm["tex"], cs="raw"), True)
        if n is not None:
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nm.location = (-380, n.location[1])
            nm.inputs["Strength"].default_value = float(nrm.get("strength", 1.0))
            src = n.outputs["Color"]
            if nrm.get("flip_y"):
                # DirectX 形式（Y 下向き）→ Blender は OpenGL 形式なので緑チャンネルだけ反転してからつなぐ
                sep = nt.nodes.new("ShaderNodeSeparateColor")
                inv = nt.nodes.new("ShaderNodeMath")
                inv.operation = "SUBTRACT"
                inv.inputs[0].default_value = 1.0
                comb = nt.nodes.new("ShaderNodeCombineColor")
                sep.location, inv.location, comb.location = (-560, n.location[1] - 140), (-480, n.location[1] - 140), (-400, n.location[1] - 140)
                nt.links.new(src, sep.inputs[0])
                nt.links.new(sep.outputs[0], comb.inputs[0])
                nt.links.new(sep.outputs[1], inv.inputs[1])
                nt.links.new(inv.outputs[0], comb.inputs[1])
                nt.links.new(sep.outputs[2], comb.inputs[2])
                src = comb.outputs[0]
            nt.links.new(src, nm.inputs["Color"])
            nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    elif bmp and bmp.get("tex"):
        n = tex(dict(bmp["tex"], cs="raw"), True)
        if n is not None:
            b = nt.nodes.new("ShaderNodeBump")
            b.location = (-380, n.location[1])
            b.inputs["Strength"].default_value = float(bmp.get("depth", 1.0))
            nt.links.new(n.outputs["Color"], b.inputs["Height"])
            nt.links.new(b.outputs["Normal"], bsdf.inputs["Normal"])
    d = cm.get("displacement")
    if d and d.get("tex"):
        n = tex(dict(d["tex"], cs="raw"), True)
        if n is not None:
            dn = nt.nodes.new("ShaderNodeDisplacement")
            dn.inputs["Scale"].default_value = float(d.get("scale", 1.0))
            nt.links.new(n.outputs["Color"], dn.inputs["Height"])
            nt.links.new(dn.outputs["Displacement"], out.inputs["Displacement"])


def _has_alpha(img):
    """画像にアルファがあるか（PNG / TGA はファイルの先頭だけ読んで判定。画素を読み込まないので速い）"""
    path = bpy.path.abspath(img.filepath).replace("<UDIM>", "1001")
    if "<UDIM>" in img.filepath:
        path = usdkit.first_tile(bpy.path.abspath(img.filepath))
    try:
        with open(path, "rb") as f:
            head = f.read(64 * 1024)
        if head[:8] == b"\x89PNG\r\n\x1a\n":
            return head[25] in (4, 6) or b"tRNS" in head
        if path.lower().endswith(".tga") and len(head) > 17:
            return (head[17] & 0x0F) > 0 or head[16] == 32
    except OSError:
        pass
    return getattr(img, "depth", 24) in (32, 64, 128)


def _is_packed(T):
    """ORM のようなパックテクスチャかどうか（ファイル名からの推定）"""
    return bool(re.search(r"(orm|arm|rma|packed|mask)", os.path.basename(T.get("file", "")).lower()))


_DUP_SUFFIX = re.compile(r"\.\d{3,}$")


def material_targets():
    """選択からマテリアルの割り当て先: オブジェクト × マテリアルスロット（スロットが無ければオブジェクト）"""
    out = []
    for ob in bpy.context.selected_objects:
        if ob.type not in ("MESH", "CURVE", "SURFACE", "META", "FONT") or getattr(ob, "data", None) is None:
            continue
        names = [ob.name, ob.data.name]
        if not ob.material_slots:
            out.append({"key": (ob.name, None), "object": ob.name, "objects": names, "material": []})
        for i, slot in enumerate(ob.material_slots):
            out.append({"key": (ob.name, i), "object": ob.name, "objects": names,
                        "material": [slot.material.name] if slot.material else []})
    return out


def assign_materials(plan, mats, stock):
    """plan [(target, key)] → プリンシプル BSDF のマテリアルを作って割り当てる
    （ベースカラー・発光の画像は sRGB、ほかは Non-Color）。同じストックの同じマテリアルは作り直さない"""
    built, done, cache = {}, [], {}
    existing = {m.get("spu_stock"): m for m in bpy.data.materials if m.get("spu_stock")}
    for t, key in plan:
        cm = mats[key]
        ident = "%s/%s" % (stock.id, key)
        if key not in built:
            m = existing.get(ident)
            if m is None:
                m = bpy.data.materials.new(cm.get("name") or "material")
                build_material(m, cm, cache)
                m["spu_stock"] = ident
                done.append(m.name)
            built[key] = m
        if t is None:
            continue
        ob = bpy.data.objects.get(t["key"][0])
        if ob is None:
            continue
        idx = t["key"][1]
        if idx is None:
            ob.data.materials.append(built[key])
        else:
            ob.material_slots[idx].material = built[key]
        if ob.name not in done:
            done.append(ob.name)
    return done


def _fix_uv_refs(new, before_mat):
    """
    元のノードツリーで作り直したマテリアルの UV マップ・ノーマルマップのノードは元の UV の名前を指すが、
    USD の書き出し（Blender 4.x など）は UV を「st」などに変えるので、貼ったメッシュに無い名前になる（UV が (0, 0) になる）。
    今回作ったマテリアルで、使っているメッシュのどれにも無い UV の名前は、空（アクティブな UV）にする
    """
    uv_names = {}
    for ob in new:
        if ob.type != "MESH":
            continue
        for s in ob.material_slots:
            if s.material is not None and s.material not in before_mat:
                uv_names.setdefault(s.material.name, []).append(set(u.name for u in ob.data.uv_layers))
    n = 0
    for mname, sets in uv_names.items():
        m = bpy.data.materials.get(mname)
        if m is None or not m.node_tree:
            continue
        for nd in m.node_tree.nodes:
            uv = getattr(nd, "uv_map", None)
            if uv and all(uv not in s for s in sets):
                nd.uv_map = ""
                n += 1
    if n:
        core.log("マテリアルの UV マップの参照 %d 個を、アクティブな UV にしました（書き出しで UV の名前が変わっていたため）" % n)
    return n


def _retarget_point_cache(path, stock=None):
    """
    頂点アニメーション（毎フレームの頂点位置）は、Blender が読み込んだファイルから再生のたびに読む（メッシュシーケンスキャッシュ）。
    読み込んだのは貼り付け用の一時ファイル（貼り付け後に消える）なので、読む先をストック（軸・単位を変換したときは
    ストックの隣のキャッシュ用レイヤー）に付け替える。付け替えないと、ファイルを開き直したときに動きが消える
    """
    try:
        from pxr import Sdf
        layer = Sdf.Layer.FindOrOpen(path)
        info = dict(layer.customLayerData).get("stockPaste:pointCache") if layer else None
    except Exception:
        info = None
    if not info or not info.get("file"):
        return 0
    tmp = os.path.normcase(os.path.abspath(path))
    n = 0
    for cf in bpy.data.cache_files:
        try:
            if os.path.normcase(os.path.abspath(bpy.path.abspath(cf.filepath))) != tmp:
                continue
            cf.filepath = info["file"]
            if stock is not None:
                cf.name = "%s_pointcache" % core.sanitize(getattr(stock, "name", "stock"))[:40]
            n += 1
        except Exception as e:
            core.log("頂点アニメーションの読み先を付け替えられません: %s" % e)
    if n:
        core.log("頂点アニメーションの読み先をストックに付け替えました: %s" % info["file"])
    return n


_EULERS = ("XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX")


def _bake_transform_caches(path, new):
    """
    Blender の USD 読み込みは、動くオブジェクト（カメラ・エンプティなど）に、読み込んだファイルを毎回読む
    「Transform Cache」コンストレイントを付ける。読み込んだのは貼り付け用の一時ファイル（貼り付け後に消える）なので、
    そのままだとファイルを開き直したときに動きが消える。毎フレームのキー（位置・回転・スケール）に置き換える。
    回転の順番は USD の xformOp（rotateZXY など）に合わせる
    """
    tmp = os.path.normcase(os.path.abspath(path))

    def is_tmp(c):
        try:
            return c.type == "TRANSFORM_CACHE" and c.cache_file is not None and \
                os.path.normcase(os.path.abspath(bpy.path.abspath(c.cache_file.filepath))) == tmp
        except Exception:
            return False

    targets = [ob for ob in new if any(is_tmp(c) for c in ob.constraints)]
    if not targets:
        return 0
    from pxr import Usd
    from . import track
    st = Usd.Stage.Open(path, Usd.Stage.LoadNone)
    orders = {}
    try:
        from pxr import UsdGeom
        for ob in targets:
            for c in ob.constraints:
                if is_tmp(c) and c.object_path:
                    prim = st.GetPrimAtPath(c.object_path)
                    if prim and prim.IsA(UsdGeom.Xformable):
                        o_ = track._rot_order_of(UsdGeom.Xformable(prim))
                        if o_:
                            orders[ob.name] = o_
    except Exception:
        pass
    sc = bpy.context.scene
    cur = sc.frame_current
    t0, t1 = st.GetStartTimeCode(), st.GetEndTimeCode()
    frames = list(range(int(math.floor(t0)), int(math.ceil(t1)) + 1)) if st.HasAuthoredTimeCodeRange() and t1 > t0 else [cur]
    del st
    # 親が先になるように並べる
    depth = lambda ob: 0 if ob.parent is None else 1 + depth(ob.parent)
    targets.sort(key=depth)
    worlds = {ob.name: [] for ob in targets}
    for f in frames:
        sc.frame_set(f)
        for ob in targets:
            worlds[ob.name].append(ob.matrix_world.copy())
    caches = set()
    for ob in targets:
        for c in [c for c in ob.constraints if is_tmp(c)]:
            caches.add(c.cache_file)
            ob.constraints.remove(c)
    anim = len(frames) > 1
    tset = set(ob.name for ob in targets)
    prev = {}
    for i, f in enumerate(frames):
        sc.frame_set(f)
        for ob in targets:
            Mw = worlds[ob.name][i]
            if ob.parent is not None:
                pw = worlds[ob.parent.name][i] if ob.parent.name in tset else ob.parent.matrix_world
                Mb = (pw @ ob.matrix_parent_inverse).inverted() @ Mw
            else:
                Mb = Mw
            order = orders.get(ob.name) or (ob.rotation_mode if ob.rotation_mode in _EULERS else "XYZ")
            ob.rotation_mode = order
            loc, rot, scl = Mb.decompose()
            e = rot.to_euler(order, prev[ob.name]) if ob.name in prev else rot.to_euler(order)
            prev[ob.name] = e
            ob.location, ob.rotation_euler, ob.scale = loc, e, scl
            if anim:
                for dp in ("location", "rotation_euler", "scale"):
                    ob.keyframe_insert(dp, frame=f)
    sc.frame_set(cur)
    for cf in caches:
        try:
            if cf is not None and cf.users == 0:
                bpy.data.cache_files.remove(cf)
        except Exception:
            pass
    core.log("動き（Transform Cache）を毎フレームのキーにしました: %d 個・%d フレーム" % (len(targets), len(frames)))
    return len(targets)


def _apply_usd_cameras(path, new):
    """
    カメラのレンズを USD の値で入れ直す（Blender 4.x の読み込みは焦点距離などのアニメーションを読まない。
    フィット・シフトの解釈も版によって違う）。センサーは横に合わせ（HORIZONTAL）、横のアパーチャ = センサーの幅、
    シフト = オフセット ÷ 横のアパーチャ。動くものは毎フレームのキー。解像度がシーンと違えば知らせる
    """
    from . import track
    tr = track.read_track(path, include_plain_xforms=False)
    if not tr["cameras"]:
        return 0
    cams = {}
    for ob in new:
        if ob.type == "CAMERA":
            cams.setdefault(_DUP_SUFFIX.sub("", ob.name), []).append(ob)
    sc = bpy.context.scene
    done, warn = 0, []
    for C in tr["cameras"]:
        obs = cams.get(C["name"]) or []
        if len(obs) != 1:
            continue
        cd = obs[0].data
        if cd.animation_data and cd.animation_data.action:
            cd.animation_data.action = None
        cd.type = "PERSP"
        cd.sensor_fit = "HORIZONTAL"
        keys = ("focal", "hap", "vap", "hoff", "voff", "near", "far")
        s0 = C["samples"][0]
        anim = any(abs(s[k] - s0[k]) > 1e-9 * max(1.0, abs(s0[k])) for s in C["samples"][1:] for k in keys)
        for smp in (C["samples"] if anim else C["samples"][:1]):
            lens, sw, sh, sx, sy = track.blender_film(smp["focal"], smp["hap"], smp["vap"], smp["hoff"], smp["voff"],
                                                      C.get("res") or (1920, 1080), C.get("pa", 1.0))
            cd.lens, cd.sensor_width, cd.sensor_height, cd.shift_x, cd.shift_y = lens, sw, sh, sx, sy
            cd.clip_start, cd.clip_end = max(1e-6, smp["near"]), max(smp["far"], smp["near"] * 1.001)
            if anim:
                for dp in ("lens", "sensor_width", "sensor_height", "shift_x", "shift_y", "clip_start", "clip_end"):
                    cd.keyframe_insert(dp, frame=smp["t"])
        if C.get("res"):
            w, h = C["res"]
            r = sc.render
            if abs(w * float(C.get("pa") or 1.0) / h - r.resolution_x * r.pixel_aspect_x / (r.resolution_y * r.pixel_aspect_y)) > 1e-3:
                warn.append("%s（%dx%d・ピクセル比 %g）" % (C["name"], w, h, C.get("pa") or 1.0))
        done += 1
    if warn:
        core.notify("カメラの画像の縦横比がシーンの解像度と違います（同じ画にするには解像度を合わせてください）: %s"
                    % ", ".join(warn[:5]), error=True)
    return done


def share_instances(new, groups):
    """ストックでまとめた同じ形のメッシュを、1 つのメッシュデータの共有（リンク複製と同じ）に戻す。
    new: 今回読み込んだオブジェクト。USD の名前に「.」は使えないので、末尾の .001 などを外せば USD のパスに戻せる"""
    t0 = time.time()
    by_path = {}
    for ob in new:
        if ob.type != "MESH":
            continue
        names, p = [], ob
        while p is not None:
            names.append(_DUP_SUFFIX.sub("", p.name))
            p = p.parent
        by_path["/" + "/".join(reversed(names))] = ob
    done = 0
    for g in groups:
        obs = [by_path[p] for p in g if p in by_path]
        if len(obs) < 2:
            continue
        src = obs[0].data
        key = (len(src.vertices), len(src.polygons), len(src.loops))
        for ob in obs[1:]:
            old = ob.data
            if old is src or (len(old.vertices), len(old.polygons), len(old.loops)) != key:
                continue
            ob.data = src
            if old.users == 0:
                bpy.data.meshes.remove(old)
            done += 1
    if done:
        core.log("同じ形のメッシュを共有にしました: %d 個（%.2fs）" % (done, time.time() - t0))
    return done


def _merged_xform_names(path):
    """
    「Xform > メッシュ 1 つ」は Blender の読み込みで 1 つのオブジェクトにまとめられるが、名前がメッシュ側（Cube_001 など）になり、
    元のオブジェクト名（Xform 側）が消える。あとで元の名前に戻すための対応表を作る
    戻り値: [(メッシュのパス, メッシュ名, Xform 名, 頂点数, ワールドの中心)]
    """
    try:
        from pxr import Usd, UsdGeom
        st = Usd.Stage.Open(path)
        cache = UsdGeom.XformCache(Usd.TimeCode.EarliestTime())
        out = []
        for prim in st.Traverse():
            if not prim.IsA(UsdGeom.Mesh):
                continue
            par = prim.GetParent()
            if not par or par.IsPseudoRoot() or par.GetTypeName() != "Xform" or len(par.GetChildren()) != 1:
                continue
            if par.GetName() == prim.GetName():
                continue
            pts = UsdGeom.Mesh(prim).GetPointsAttr().Get(Usd.TimeCode.EarliestTime()) or []
            c = None
            if len(pts):
                m = cache.GetLocalToWorldTransform(prim)
                xs = [m.Transform(p) for p in (pts[0], pts[len(pts) // 2], pts[-1])]
                c = tuple(sum(v[i] for v in xs) / 3.0 for i in range(3))
            out.append((prim.GetPath().pathString, prim.GetName(), par.GetName(), len(pts), c))
        return out
    except Exception as e:
        core.log("オブジェクト名の対応を取れません（メッシュ名のままになります）: %s" % e)
        return []


def _restore_xform_names(new, pairs):
    if not pairs:
        return
    by_path = {p[0]: p for p in pairs}
    by_xpath = {p[0].rsplit("/", 1)[0]: p for p in pairs}
    by_name = {}
    for p in pairs:
        by_name.setdefault(p[1], []).append(p)
    used = set()
    for ob in new:
        if ob.type != "MESH":
            continue
        hit = None
        # 動くものはキャッシュの参照先（プリムのパス）で確実に分かる
        for c in list(ob.constraints) + list(ob.modifiers):
            op_ = getattr(c, "object_path", "") or ""
            hit = by_path.get(op_) or by_xpath.get(op_)
            if hit:
                break
        if hit is None:
            base = re.sub(r"\.\d{3}$", "", ob.name)
            cands = [p for p in by_name.get(base, []) if p[0] not in used and p[3] == len(ob.data.vertices)]
            if len(cands) > 1:
                # 同じ名前のメッシュが複数: 一番近い位置のもの（3 点の平均）
                vs = ob.data.vertices
                if len(vs):
                    w = [ob.matrix_world @ vs[i].co for i in (0, len(vs) // 2, len(vs) - 1)]
                    cc = [sum(v[i] for v in w) / 3.0 for i in range(3)]
                    cands.sort(key=lambda p: sum((p[4][i] - cc[i]) ** 2 for i in range(3)) if p[4] else 1e30)
            hit = cands[0] if cands else None
        if hit and hit[0] not in used:
            used.add(hit[0])
            ob.name = hit[2]
            ob["_spu_prim"] = hit[0]
    # SkelRoot（エンプティ）> Skeleton（アーマチュア「Armature」）の 2 段も、元の 1 つのアーマチュアに戻す
    for e in [ob for ob in new if ob.type == "EMPTY"]:
        kids = list(e.children)
        if len(kids) != 1 or kids[0].type != "ARMATURE" or e.animation_data or e.constraints:
            continue
        a = kids[0]
        mw = a.matrix_world.copy()
        a.parent = e.parent
        a.matrix_world = mw
        name = e.name
        bpy.data.objects.remove(e, do_unlink=True)
        new.remove(e)
        a.name = name


def _fix_skinned_world(path, new):
    """
    Blender 4.2 の USD 読み込みは、スキンのメッシュの上にある Xform の移動を一部落とす（「Xform > Xform > メッシュ」で、
    スケルトンの外に置かれたもの）。アーマチュアの変形と合わせて位置が二重にずれる（キャラの頭が 10 m 飛ぶなど）。
    スキンのメッシュのワールド行列を USD の値（読み込み時と同じ時刻）に合わせる。合っていれば何もしない（新しい版）
    """
    skinned = [ob for ob in new if ob.type == "MESH" and ob.get("_spu_prim")
               and any(m.type == "ARMATURE" for m in ob.modifiers)]
    fixed = 0
    try:
        if not skinned:
            return 0
        from mathutils import Matrix
        from pxr import Usd, UsdGeom
        st = Usd.Stage.Open(path)
        cache = UsdGeom.XformCache(Usd.TimeCode.EarliestTime())
        for ob in skinned:
            prim = st.GetPrimAtPath(ob["_spu_prim"])
            if not prim:
                continue
            m = cache.GetLocalToWorldTransform(prim)
            want = Matrix([[m[c][r] for c in range(4)] for r in range(4)])     # USD は行ベクトル、Blender は列ベクトル
            cur = ob.matrix_world
            if max(abs(cur[r][c] - want[r][c]) for r in range(4) for c in range(4)) > 1e-4 * max(1.0, abs(want[0][3]) + abs(want[1][3]) + abs(want[2][3])):
                ob.matrix_world = want
                fixed += 1
    except Exception as e:
        core.log("スキンのメッシュの位置を確かめられません: %s" % e)
    finally:
        for ob in new:
            try:
                if "_spu_prim" in ob:
                    del ob["_spu_prim"]
            except Exception:
                pass
    if fixed:
        core.log("スキンのメッシュの位置を USD に合わせました: %d 個（Blender %d.%d の読み込みのずれ）" % ((fixed,) + tuple(bpy.app.version[:2])))
    return fixed


def import_usd(path, mats, o):
    global _LAST_PASTE, _BEFORE_ACTIONS
    _BEFORE_ACTIONS = set(a.name for a in bpy.data.actions if a.users)
    before_obj = set(bpy.data.objects)
    before_mat = set(bpy.data.materials)
    op = bpy.ops.wm.usd_import
    kw = _op_kwargs(op, filepath=path, import_materials=True, import_usd_preview=True, scale=1.0,
                    import_skeletons=True, import_blendshapes=True,
                    read_mesh_uvs=True, import_subdiv=False, set_frame_range=False, create_collection=False,
                    import_textures_mode="IMPORT_NONE", mtl_name_collision_mode="MAKE_UNIQUE",
                    import_visible_only=not core.opt("include_hidden"))
    pairs = _merged_xform_names(path)
    op(**kw)
    new = [ob for ob in bpy.data.objects if ob not in before_obj]
    _restore_xform_names(new, pairs)
    _fix_skinned_world(path, new)
    # Unity / Blender 4.x のストックは全角の名前を「__U7ACB」の形で書く（古い USD の制限）。Blender では元の文字に戻す
    # （マテリアルの照合は usdkit.nkey がどちらの形でも同じキーにする）
    new_ids = [m for m in bpy.data.materials if m not in before_mat]
    for ob in new:
        new_ids += [ob, getattr(ob, "data", None)]
    for idb in new_ids:
        if idb is not None and "__U" in idb.name:
            try:
                idb.name = usdkit.u_decode(idb.name)
            except Exception:
                pass
    # ボーン（先に。頂点グループ・アクションのパスも Blender が一緒に変える）・頂点グループ・シェイプキー・UV マップ
    parts = []
    for ob in new:
        if ob.type == "ARMATURE":
            parts += list(ob.data.bones)
    for ob in new:
        if ob.type == "MESH":
            parts += list(ob.vertex_groups)
            if ob.data.shape_keys is not None:
                parts += list(ob.data.shape_keys.key_blocks)
            parts += list(ob.data.uv_layers)
    for it in parts:
        if "__U" in it.name:
            try:
                it.name = usdkit.u_decode(it.name)
            except Exception:
                pass
    # マテリアル置き場（Scope）が空のエンプティとして読み込まれるので消す
    for ob in [ob for ob in new if ob.type == "EMPTY" and not ob.children
               and ob.name.split(".")[0].lower() in ("_materials", "mtl", "materials", "looks")]:
        new.remove(ob)
        bpy.data.objects.remove(ob)
    if mats:
        cache = {}
        for m in [m for m in bpy.data.materials if m not in before_mat]:
            cm = mats.get(usdkit.nkey(m.name))
            if cm:
                try:
                    nat = cm.get("native") or {}
                    done = False
                    if nat.get("app") == "blender" and o.get("native_materials", True):
                        # Blender から来たマテリアルは、元のノードツリーをそのまま作り直す
                        try:
                            done = restore_material(m, nat, cache)
                        except Exception as e:
                            core.log("元のノードツリーを作り直せません（標準で組みます） %s: %s" % (m.name, e))
                    if not done:
                        build_material(m, cm, cache)
                except Exception as e:
                    core.log("マテリアルを組み立てられません %s: %s" % (m.name, e))
        try:
            _fix_uv_refs(new, before_mat)
        except Exception as e:
            core.log("マテリアルの UV マップの参照を直せません: %s" % e)
    if o.get("instance_groups"):
        try:
            share_instances(new, o["instance_groups"])
        except Exception as e:
            core.log("同じ形のメッシュをインスタンスにできません（そのまま貼ります）: %s" % e)
    _retarget_point_cache(path, o.get("stock"))
    try:
        _bake_transform_caches(path, new)
    except Exception as e:
        core.log("動きをキーにできません（Transform Cache のままです）: %s" % e)
    try:
        _apply_usd_cameras(path, new)
    except Exception as e:
        core.log("カメラのレンズを USD の値に合わせられません: %s" % e)
    if o.get("lights"):
        try:
            create_lights(o["lights"], o, new)
        except Exception as e:
            import traceback
            core.log("ライトを作れません: %s\n%s" % (e, traceback.format_exc()))
    if o.get("namespace"):
        ns = core.sanitize(o["namespace"])
        col = bpy.data.collections.get(ns) or bpy.data.collections.new(ns)
        if col.name not in bpy.context.scene.collection.children:
            bpy.context.scene.collection.children.link(col)
        for ob in new:
            for c in list(ob.users_collection):
                c.objects.unlink(ob)
            col.objects.link(ob)
            ob.name = "%s_%s" % (ns, ob.name)
    try:
        for ob in bpy.context.selected_objects:
            ob.select_set(False)
        for ob in new:
            ob.select_set(True)
        bpy.ops.ed.undo_push(message="Stock Paste USD")
    except Exception:
        pass
    _LAST_PASTE = [ob.name for ob in new]
    return [ob.name for ob in new if ob.parent is None]


# --------------------------------------------------------------------------------------
# 動きだけ貼る: 動きのストックを、選んだキャラ（アーマチュア・シェイプキー・オブジェクト）に名前で付ける
# --------------------------------------------------------------------------------------
def _fcurves_of(idb, name):
    """idb のアクションの F カーブ集（Blender 4.4 以降のスロット付きアクションにも対応）"""
    ad = idb.animation_data or idb.animation_data_create()
    act = ad.action
    if act is None:
        act = bpy.data.actions.new(name)
        ad.action = act
    if hasattr(act, "fcurves"):
        return act.fcurves
    from bpy_extras import anim_utils
    if ad.action_slot is None:
        slot = act.slots.new(id_type=idb.id_type, name=idb.name)
        ad.action_slot = slot
    return anim_utils.action_ensure_channelbag_for_slot(act, ad.action_slot).fcurves


def _set_curve(fcs, path, index, frames, values, group=None):
    fc = fcs.find(path, index=index)
    if fc is None:
        try:
            fc = fcs.new(path, index=index, group_name=group or "")
        except TypeError:
            fc = fcs.new(path, index=index)
    fc.keyframe_points.clear()
    fc.keyframe_points.add(len(frames))
    co = []
    for f, v in zip(frames, values):
        co += [f, v]
    fc.keyframe_points.foreach_set("co", co)
    for kp in fc.keyframe_points:
        kp.interpolation = "LINEAR"
    fc.update()


def apply_animation(data, o):
    from mathutils import Matrix

    sel = list(bpy.context.selected_objects)
    objs = []
    for ob in sel:
        for x in [ob] + list(ob.children_recursive):
            if x not in objs:
                objs.append(x)
    base = lambda n: re.sub(r"\.\d{3}$", "", n)
    by_name = {}
    for ob in objs:
        by_name.setdefault(base(ob.name), ob)
        by_name.setdefault(usdkit.nkey(base(ob.name)), ob)
    fps = scene_fps()
    tcps = float(data.get("tcps") or 24.0)
    frames = [t / tcps * fps for t in data["times"]]
    G = lambda m: Matrix(m).transposed()      # USD（行ベクトル）→ mathutils（列ベクトル）
    rep = {"joints": 0, "shapes": 0, "xforms": 0, "missing": []}
    tops = [ob for ob in sel if ob.parent not in sel]

    def key_object(ob, mats):
        fcs = _fcurves_of(ob, ob.name + "_StockPasteUSD")
        loc, rot, scl, prev = [[], [], []], [[], [], [], []], [[], [], []], None
        for m in mats:
            l, q, s = m.decompose()
            if prev is not None and prev.dot(q) < 0:
                q.negate()
            prev = q
            for i in range(3):
                loc[i].append(l[i]); scl[i].append(s[i])
            for i in range(4):
                rot[i].append(q[i])
        ob.rotation_mode = "QUATERNION"
        for i in range(3):
            _set_curve(fcs, "location", i, frames, loc[i], "Object Transforms")
            _set_curve(fcs, "scale", i, frames, scl[i], "Object Transforms")
        for i in range(4):
            _set_curve(fcs, "rotation_quaternion", i, frames, rot[i], "Object Transforms")

    for X in data.get("xforms", []):
        ob = by_name.get(X["name"]) or by_name.get(usdkit.nkey(X["name"]))
        if ob is None and X.get("is_root") and len(tops) == 1:
            ob = tops[0]
        if ob is None or ob.type == "ARMATURE":
            if ob is None:
                rep["missing"].append(X["name"])
            continue
        key_object(ob, [G(m) for m in X["local"]])
        rep["xforms"] += 1

    arms = [ob for ob in objs if ob.type == "ARMATURE"]
    for S in data.get("skeletons", []):
        arm = next((a for a in arms if base(a.name) in (S["name"], S["path"].split("/")[-2] if S["path"].count("/") > 1 else "")), None) \
            or (arms[0] if arms else None)
        if arm is None:
            rep["missing"].append(S["name"])
            continue
        bones = arm.data.bones
        n = len(S["joints"])
        bind = [G(m) for m in S["bind"]] if len(S["bind"]) == n else None
        # 関節（USD の関節の向き）→ ボーン（Blender のボーンの向き）の補正: バインド時の関係から求める
        corr, bone_of = {}, {}
        for i, name in enumerate(S["joints"]):
            b = bones.get(name)
            if b is None:
                rep["missing"].append(name)
                continue
            bone_of[i] = b
            corr[i] = (bind[i].inverted() @ b.matrix_local) if bind else Matrix.Identity(4)
        fcs = _fcurves_of(arm, arm.name + "_StockPasteUSD")
        curves = {i: ([[], [], []], [[], [], [], []], [[], [], []]) for i in bone_of}
        idx_of_bone = {b.name: i for i, b in bone_of.items()}
        rel_rest = {i: (b.parent.matrix_local.inverted() @ b.matrix_local) if b.parent else None for i, b in bone_of.items()}
        inv_rest = {i: b.matrix_local.inverted() for i, b in bone_of.items()}
        prevq = {}
        for k in range(len(frames)):
            A = [None] * n
            for i in range(n):                      # 親が先に並んでいる（UsdSkel の関節の順）
                L = G(S["local"][k][i])
                p = S["parents"][i]
                A[i] = (A[p] @ L) if p >= 0 else L
            P = {i: A[i] @ corr[i] for i in bone_of}
            for i, b in bone_of.items():
                if b.parent is not None:
                    pi = idx_of_bone.get(b.parent.name)
                    Pp = P[pi] if pi is not None else b.parent.matrix_local
                    basis = rel_rest[i].inverted() @ Pp.inverted() @ P[i]
                else:
                    basis = inv_rest[i] @ P[i]
                l, q, s = basis.decompose()
                if i in prevq and prevq[i].dot(q) < 0:
                    q.negate()
                prevq[i] = q
                c = curves[i]
                for j in range(3):
                    c[0][j].append(l[j]); c[2][j].append(s[j])
                for j in range(4):
                    c[1][j].append(q[j])
        for i, b in bone_of.items():
            pb = arm.pose.bones[b.name]
            pb.rotation_mode = "QUATERNION"
            dp = 'pose.bones["%s"]' % b.name.replace('"', '\\"')
            c = curves[i]
            for j in range(3):
                _set_curve(fcs, dp + ".location", j, frames, c[0][j], b.name)
                _set_curve(fcs, dp + ".scale", j, frames, c[2][j], b.name)
            for j in range(4):
                _set_curve(fcs, dp + ".rotation_quaternion", j, frames, c[1][j], b.name)
            rep["joints"] += 1
        if S.get("shapes") and S.get("weights"):
            keys = {}
            for ob in objs:
                if ob.type == "MESH" and ob.data.shape_keys:
                    for kb in ob.data.shape_keys.key_blocks[1:]:
                        keys.setdefault(usdkit.nkey(kb.name), []).append((ob.data.shape_keys, kb.name))
            for si, sname in enumerate(S["shapes"]):
                hits = keys.get(usdkit.nkey(sname))
                if not hits:
                    k_ = usdkit.nkey(sname)
                    cand = sorted((t for t in keys if t and k_.endswith(t)), key=len, reverse=True)
                    hits = keys.get(cand[0]) if cand else None
                if not hits:
                    rep["missing"].append(sname)
                    continue
                vals = [w[si] for w in S["weights"]]
                for sk, kname in hits:
                    _set_curve(_fcurves_of(sk, sk.name + "_StockPasteUSD"), 'key_blocks["%s"].value' % kname, 0, frames, vals)
                rep["shapes"] += 1
    try:
        bpy.context.view_layer.update()
        bpy.ops.ed.undo_push(message="Stock Paste USD 動き")
    except Exception:
        pass
    return rep


# --------------------------------------------------------------------------------------
# サムネイル（GPU のオフスクリーン描画。Blender には Qt が無いため自前で描く）
# --------------------------------------------------------------------------------------
def render_thumbnail(usd_path, png_path, size=256):
    if bpy.app.background:
        return False
    import gpu
    import numpy as np
    from gpu_extras.batch import batch_for_shader
    from mathutils import Matrix
    import math

    dg = bpy.context.evaluated_depsgraph_get()
    view = Matrix.Rotation(math.radians(28.0 - 90.0), 4, "X") @ Matrix.Rotation(math.radians(35.0), 4, "Z")
    light = np.array([0.33, 0.52, 0.79], dtype=np.float32)
    P, C = [], []
    for name in _EXPORTED:
        ob = bpy.data.objects.get(name)
        if ob is None or ob.type != "MESH":
            continue
        ev = ob.evaluated_get(dg)
        me = ev.to_mesh()
        try:
            me.calc_loop_triangles()
            nt = len(me.loop_triangles)
            if nt == 0:
                continue
            co = np.empty(len(me.vertices) * 3, dtype=np.float32)
            me.vertices.foreach_get("co", co)
            tri = np.empty(nt * 3, dtype=np.int32)
            me.loop_triangles.foreach_get("vertices", tri)
            nrm = np.empty(nt * 3, dtype=np.float32)
            me.loop_triangles.foreach_get("normal", nrm)
            m = np.array(view @ ev.matrix_world, dtype=np.float32)
            pts = co.reshape(-1, 3) @ m[:3, :3].T + m[:3, 3]
            n = nrm.reshape(-1, 3) @ m[:3, :3].T
            n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-9)
            k = 0.3 + 0.7 * np.abs(n @ light)
            col = (0.62, 0.62, 0.62)
            mat = ob.active_material
            if mat is not None:
                col = tuple(mat.diffuse_color[:3])
                if mat.use_nodes and mat.node_tree:
                    b = next((x for x in mat.node_tree.nodes if x.type == "BSDF_PRINCIPLED"), None)
                    if b is not None and not b.inputs["Base Color"].is_linked:
                        col = tuple(b.inputs["Base Color"].default_value[:3])
            c = np.repeat(k[:, None] * np.array(col, dtype=np.float32)[None, :] ** (1 / 2.2), 3, axis=0)
            P.append(pts[tri])
            C.append(np.concatenate([c, np.ones((len(c), 1), dtype=np.float32)], axis=1))
        finally:
            ev.to_mesh_clear()
    if not P:
        return False
    P = np.concatenate(P)
    C = np.concatenate(C)
    lo, hi = P.min(axis=0), P.max(axis=0)
    s = 1.68 / max(hi[0] - lo[0], hi[1] - lo[1], 1e-9)
    P[:, 0] = (P[:, 0] - (lo[0] + hi[0]) * 0.5) * s
    P[:, 1] = (P[:, 1] - (lo[1] + hi[1]) * 0.5) * s
    P[:, 2] = -((P[:, 2] - lo[2]) / max(hi[2] - lo[2], 1e-9) * 1.8 - 0.9)
    off = gpu.types.GPUOffScreen(size, size)
    try:
        with off.bind():
            fb = gpu.state.active_framebuffer_get()
            fb.clear(color=(0.0, 0.0, 0.0, 0.0), depth=1.0)
            gpu.state.depth_test_set("LESS_EQUAL")
            gpu.state.depth_mask_set(True)
            with gpu.matrix.push_pop():
                gpu.matrix.load_matrix(Matrix.Identity(4))
                gpu.matrix.load_projection_matrix(Matrix.Identity(4))
                sh = gpu.shader.from_builtin("SMOOTH_COLOR")
                batch = batch_for_shader(sh, "TRIS", {"pos": P.astype(np.float32), "color": C.astype(np.float32)})
                batch.draw(sh)
            gpu.state.depth_test_set("NONE")
            buf = fb.read_color(0, 0, size, size, 4, 0, "UBYTE")
    finally:
        off.free()
    px = np.array(buf, dtype=np.float32).reshape(-1) / 255.0
    img = bpy.data.images.new("stockPasteUSD_thumb", size, size, alpha=True)
    try:
        img.pixels.foreach_set(px)
        img.filepath_raw = png_path
        img.file_format = "PNG"
        img.save()
    finally:
        bpy.data.images.remove(img)
    return os.path.isfile(png_path)


# --------------------------------------------------------------------------------------
# UI
# --------------------------------------------------------------------------------------
def _stock_items(self, context):
    """ストック一覧（サムネイル付き）。サムネイルが無いものは 3D ファイルのアイコン"""
    import bpy.utils.previews
    pc = _PREVIEWS["pcoll"]
    if pc is None:
        pc = _PREVIEWS["pcoll"] = bpy.utils.previews.new()
    items = []
    for i, s in enumerate(core.list_stocks()[:200]):
        icon = {"animation": "ARMATURE_DATA", "material": "MATERIAL"}.get(s.meta.get("kind"), "FILE_3D")
        if s.thumb:
            try:
                icon = (pc[s.id] if s.id in pc else pc.load(s.id, s.thumb, "IMAGE")).icon_id
            except Exception:
                pass
        items.append((s.id, "%s%s  [%s]" % (s.name, {"animation": "（動き）", "material": "（マテリアル）"}.get(s.meta.get("kind"), ""),
                                           (s.meta.get("source") or {}).get("label", "?")), s.tooltip(), icon, i))
    _stock_items._keep = items or [("NONE", "（ストックがありません）", "", "FILE_3D", 0)]
    return _stock_items._keep


def _session_items(self, context):
    items = [(s["id"], core.session_display(s), "") for s in core.list_sessions()]
    _session_items._keep = items or [("NONE", "（起動中の他のアプリがありません）", "")]
    return _session_items._keep


class SPU_Props(bpy.types.PropertyGroup):
    name: bpy.props.StringProperty(name="ストック名", description="空欄なら自動")
    stock: bpy.props.EnumProperty(name="ストック", items=_stock_items)
    target: bpy.props.EnumProperty(name="送信先", items=_session_items)
    materials: bpy.props.BoolProperty(name="マテリアル", default=True)
    animation: bpy.props.BoolProperty(name="モーション", default=False)
    rig: bpy.props.BoolProperty(name="リグ", default=True, description="アーマチュア・ウェイト・シェイプキーも書き出す")
    namespace: bpy.props.BoolProperty(name="名前空間", default=False)
    include_hidden: bpy.props.BoolProperty(name="非表示", default=False,
                                           description="オフなら非表示のオブジェクトは読み込まない（大きな背景で速い）")
    paste_instances: bpy.props.BoolProperty(name="インスタンス", default=True,
                                            description="ストックでまとめた同じ形のメッシュを、メッシュデータを共有して貼る（オフ: それぞれ別のメッシュ）")
    native_materials: bpy.props.BoolProperty(name="元マテリアル", default=True,
                                             description="Blender で作ったストックを貼るときは、元のノードツリーと全設定をそのまま再現する")
    show_count: bpy.props.IntProperty(name="表示数", default=8, min=2, max=200)
    partial_stock: bpy.props.StringProperty()


class SPU_OT_stock(bpy.types.Operator):
    bl_idname = "stock_usd.stock"
    bl_label = "選択をストック"

    def execute(self, context):
        p = context.window_manager.stock_usd
        s = core.stock_copy(p.name, materials=p.materials, animation=p.animation, rig=p.rig)
        if s:
            p.name = ""
        return {"FINISHED"}


class SPU_OT_stock_animation(bpy.types.Operator):
    """選んだキャラの動き（ボーン・シェイプキー・全体の移動）だけをストック。ペーストすると選んでいるキャラに付きます"""
    bl_idname = "stock_usd.stock_animation"
    bl_label = "モーションをストック"

    def execute(self, context):
        p = context.window_manager.stock_usd
        if core.stock_animation(p.name or None):
            p.name = ""
        return {"FINISHED"}


class SPU_OT_paste(bpy.types.Operator):
    bl_idname = "stock_usd.paste"
    bl_label = "ペースト"
    bl_options = {"REGISTER", "UNDO"}
    latest: bpy.props.BoolProperty(default=False)

    def execute(self, context):
        p = context.window_manager.stock_usd
        s = core.latest_stock() if (self.latest or p.stock in ("", "NONE")) else core.get_stock(p.stock)
        core.set_opt("include_hidden", bool(p.include_hidden))
        core.set_opt("native_materials", bool(p.native_materials))
        core.set_opt("paste_instances", bool(p.paste_instances))
        core.paste_stock(s, bool(p.namespace))
        return {"FINISHED"}


class SPU_PrimItem(bpy.types.PropertyGroup):
    path: bpy.props.StringProperty()
    label: bpy.props.StringProperty()
    depth: bpy.props.IntProperty()
    meshes: bpy.props.IntProperty()
    use: bpy.props.BoolProperty(name="", default=False)


class SPU_UL_prims(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.separator(factor=1.5 * item.depth)
        row.prop(item, "use", text="")
        row.label(text=item.label)
        row.label(text="%d" % item.meshes)

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        flt = [self.bitflag_filter_item] * len(items)
        if self.filter_name:
            f = self.filter_name.lower()
            flt = [self.bitflag_filter_item if f in it.label.lower() else 0 for it in items]
        return flt, []


class SPU_OT_partial_paste(bpy.types.Operator):
    """ストックの中から選んだものだけを貼る"""
    bl_idname = "stock_usd.partial_paste"
    bl_label = "一部だけ貼る"
    bl_options = {"REGISTER", "UNDO"}
    index: bpy.props.IntProperty()

    def invoke(self, context, event):
        p = context.window_manager.stock_usd
        s = core.get_stock(p.stock) if p.stock not in ("", "NONE") else core.latest_stock()
        if s is None:
            core.notify("ストックがありません", error=True)
            return {"CANCELLED"}
        p.partial_stock = s.id
        p.prims.clear()
        for path, typ, depth, n, hidden in usdkit.list_prims(s.usd_file):
            it = p.prims.add()
            it.path, it.depth, it.meshes = path, depth, n
            it.label = path.rsplit("/", 1)[1] + ("（非表示）" if hidden else "")
        return context.window_manager.invoke_props_dialog(self, width=520)

    def draw(self, context):
        p = context.window_manager.stock_usd
        self.layout.label(text="貼り付けるものにチェック（親を選ぶと中身もすべて入ります）")
        self.layout.template_list("SPU_UL_prims", "", p, "prims", self, "index", rows=16)

    def execute(self, context):
        p = context.window_manager.stock_usd
        chosen = [it.path for it in p.prims if it.use]
        # 親が選ばれていれば子は書かなくてよい
        chosen = [c for c in chosen if not any(c != o and c.startswith(o + "/") for o in chosen)]
        if not chosen:
            core.notify("貼り付けるものが選ばれていません", error=True)
            return {"CANCELLED"}
        core.set_opt("include_hidden", bool(p.include_hidden))
        core.set_opt("native_materials", bool(p.native_materials))
        core.set_opt("paste_instances", bool(p.paste_instances))
        core.paste_stock(core.get_stock(p.partial_stock), bool(p.namespace), include=chosen)
        return {"FINISHED"}


class SPU_OT_send(bpy.types.Operator):
    bl_idname = "stock_usd.send"
    bl_label = "送信"

    def execute(self, context):
        p = context.window_manager.stock_usd
        s = core.get_stock(p.stock) or core.latest_stock()
        if s and p.target not in ("", "NONE"):
            core.send_stock(s, p.target, bool(p.namespace))
            core.notify("送信しました")
        else:
            core.notify("送信先またはストックがありません", error=True)
        return {"FINISHED"}


class SPU_OT_select(bpy.types.Operator):
    bl_idname = "stock_usd.select"
    bl_label = "このストックを選ぶ"
    bl_description = "クリックで選択（もう一度ペーストボタンで貼り付け）"
    stock_id: bpy.props.StringProperty()

    def execute(self, context):
        try:
            context.window_manager.stock_usd.stock = self.stock_id
        except Exception:
            pass
        return {"FINISHED"}


class SPU_OT_delete(bpy.types.Operator):
    bl_idname = "stock_usd.delete"
    bl_label = "選択中のストックを削除"

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        s = core.get_stock(context.window_manager.stock_usd.stock)
        if s:
            core.delete_stock(s)
        return {"FINISHED"}


class SPU_PT_panel(bpy.types.Panel):
    bl_label = "Stock Paste USD"
    bl_idname = "SPU_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Stock USD"

    def draw(self, context):
        p = context.window_manager.stock_usd
        col = self.layout.column(align=True)
        col.prop(p, "name", text="")
        row = col.row(align=True)
        row.prop(p, "materials")
        row.prop(p, "animation")
        row.prop(p, "rig")
        col.operator("stock_usd.stock", icon="COPYDOWN")
        col.operator("stock_usd.stock_animation", icon="ARMATURE_DATA")
        self.layout.separator()
        col = self.layout.column(align=True)
        # ストックをサムネイル付きで並べて表示（クリックで選択）
        items = [it for it in _stock_items(p, context) if it[0] != "NONE"]
        if not items:
            col.label(text="（ストックがありません）", icon="INFO")
        grid = self.layout.grid_flow(row_major=True, columns=2, even_columns=True, even_rows=True, align=True)
        for it in items[:p.show_count]:
            box = grid.box()
            if isinstance(it[3], int) and it[3]:
                box.template_icon(icon_value=it[3], scale=5.0)
            else:
                box.label(text="", icon="FILE_3D")
            op = box.operator("stock_usd.select", text=it[1].split("  [")[0][:18], depress=(p.stock == it[0]))
            op.stock_id = it[0]
        if len(items) > p.show_count:
            self.layout.prop(p, "show_count", text="表示数（全 %d 件）" % len(items))
        col = self.layout.column(align=True)
        col.prop(p, "stock", text="")
        col.prop(p, "include_hidden")       # 名前空間・元マテリアル・インスタンスは既定値のまま（ウィンドウに出さない）
        row = col.row(align=True)
        row.operator("stock_usd.paste", icon="PASTEDOWN").latest = False
        row.operator("stock_usd.paste", text="最新をペースト").latest = True
        col.operator("stock_usd.partial_paste", icon="RESTRICT_SELECT_OFF")
        col.operator("stock_usd.delete", icon="TRASH")
        self.layout.separator()
        col = self.layout.column(align=True)
        col.prop(p, "target", text="")
        col.operator("stock_usd.send", icon="EXPORT")
        if _MSG["text"]:
            self.layout.label(text=_MSG["text"], icon="ERROR" if _MSG["error"] else "INFO")
        self.layout.label(text="保存先: %s" % core.stock_root())


_CLASSES = (SPU_PrimItem, SPU_Props, SPU_UL_prims, SPU_OT_partial_paste, SPU_OT_stock, SPU_OT_stock_animation, SPU_OT_paste, SPU_OT_send, SPU_OT_select, SPU_OT_delete, SPU_PT_panel)


def register():
    SPU_Props.__annotations__["prims"] = bpy.props.CollectionProperty(type=SPU_PrimItem)
    for c in _CLASSES:
        bpy.utils.register_class(c)
    bpy.types.WindowManager.stock_usd = bpy.props.PointerProperty(type=SPU_Props)
    core.set_ui_refresh(lambda force=False: _redraw() if force else None)
    core.init(__import__(__name__, fromlist=["x"]))


def unregister():
    core.stop_polling()
    core.remove_heartbeat()
    if _PREVIEWS["pcoll"] is not None:
        try:
            import bpy.utils.previews
            bpy.utils.previews.remove(_PREVIEWS["pcoll"])
        except Exception:
            pass
        _PREVIEWS["pcoll"] = None
    try:
        del bpy.types.WindowManager.stock_usd
    except Exception:
        pass
    for c in reversed(_CLASSES):
        try:
            bpy.utils.unregister_class(c)
        except Exception:
            pass
