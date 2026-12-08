# -*- coding: utf-8 -*-
"""3ds Max アダプタ"""
from __future__ import annotations

import os
import re
import time

import pymxs
from pymxs import runtime as rt

from . import core, usdkit

NAME = "max"
MATERIAL_TARGETS = ["auto", "ai_standard_surface", "PhysicalMaterial", "OpenPBR_Material", "VRayMtl"]
# UDIM の読み込み方: single = 1 ノード（ai_image / OSL など） / multitile = タイルごとの Bitmap（ビューポートに表示される）
UDIM_MODES = [("single", "UDIM: 1枚"), ("multitile", "UDIM: タイル別")]

# 共通パラメータ: (値のプロパティ, マップのプロパティ)
_PHYS = {
    "base_weight": ("base_weight", "base_weight_map"), "base_color": ("base_color", "base_color_map"),
    "metalness": ("metalness", "metalness_map"), "diffuse_roughness": ("diff_roughness", "diff_rough_map"),
    "specular_weight": ("reflectivity", "reflectivity_map"), "specular_color": ("refl_color", "refl_color_map"),
    "specular_roughness": ("roughness", "roughness_map"), "specular_ior": ("trans_ior", "trans_ior_map"),
    "transmission_weight": ("transparency", "transparency_map"), "transmission_color": ("trans_color", "trans_color_map"),
    "coat_weight": ("coating", "coat_map"), "coat_color": ("coat_color", "coat_color_map"),
    "coat_roughness": ("coat_roughness", "coat_rough_map"),
    "sheen_weight": ("sheen", "sheen_map"), "sheen_color": ("sheen_color", "sheen_color_map"),
    "sheen_roughness": ("sheen_roughness", "sheen_rough_map"),
    "emission_weight": ("emission", "emission_map"), "emission_color": ("emit_color", "emit_color_map"),
    "opacity": (None, "cutout_map"),
}
_OPBR = {
    "base_weight": ("base_weight", "base_weight_map"), "base_color": ("base_color", "base_color_map"),
    "metalness": ("base_metalness", "base_metalness_map"),
    "diffuse_roughness": ("base_diffuse_roughness", "base_diffuse_roughness_map"),
    "specular_weight": ("specular_weight", "specular_weight_map"), "specular_color": ("specular_color", "specular_color_map"),
    "specular_roughness": ("specular_roughness", "specular_roughness_map"), "specular_ior": ("specular_ior", "specular_ior_map"),
    "transmission_weight": ("transmission_weight", "transmission_weight_map"),
    "transmission_color": ("transmission_color", "transmission_color_map"),
    "coat_weight": ("coat_weight", "coat_weight_map"), "coat_color": ("coat_color", "coat_color_map"),
    "coat_roughness": ("coat_roughness", "coat_roughness_map"),
    "sheen_weight": ("fuzz_weight", "fuzz_weight_map"), "sheen_color": ("fuzz_color", "fuzz_color_map"),
    "sheen_roughness": ("fuzz_roughness", "fuzz_roughness_map"),
    "emission_weight": ("emission_weight", "emission_weight_map"), "emission_color": ("emission_color", "emission_color_map"),
    "opacity": (None, "geometry_opacity_map"),
}
_AISS = {
    "base_weight": ("base", "base_shader"), "base_color": ("base_color", "base_color_shader"),
    "metalness": ("metalness", "metalness_shader"), "specular_weight": ("specular", "specular_shader"),
    "specular_color": ("specular_color", "specular_color_shader"),
    "specular_roughness": ("specular_roughness", "specular_roughness_shader"),
    "specular_ior": ("specular_IOR", "specular_IOR_shader"),
    "transmission_weight": ("transmission", "transmission_shader"),
    "coat_weight": ("coat", "coat_shader"), "coat_roughness": ("coat_roughness", "coat_roughness_shader"),
    "emission_weight": ("emission", "emission_shader"), "emission_color": ("emission_color", "emission_color_shader"),
    "opacity": (None, "opacity_shader"),
}
# V-Ray の VRayMtl（V-Ray for 3ds Max）。光沢は brdf_useRoughness がオンならラフネス、オフならグロス
_VRAY = {
    "base_color": ("diffuse", "texmap_diffuse"), "diffuse_roughness": ("diffuse_roughness", "texmap_roughness"),
    "metalness": ("reflection_metalness", "texmap_metalness"),
    "specular_color": ("reflection", "texmap_reflection"),
    "specular_roughness": ("reflection_glossiness", "texmap_reflectionGlossiness"),
    "specular_ior": ("reflection_ior", "texmap_reflectionIOR"),
    "transmission_color": ("refraction", "texmap_refraction"),
    "coat_weight": ("coat_amount", "texmap_coat_amount"), "coat_color": ("coat_color", "texmap_coat_color"),
    "coat_roughness": ("coat_glossiness", "texmap_coat_glossiness"),
    "sheen_color": ("sheen_color", "texmap_sheen"), "sheen_roughness": ("sheen_glossiness", "texmap_sheen_glossiness"),
    "emission_color": ("selfIllumination", "texmap_self_illumination"),
    "opacity": (None, "texmap_opacity"),
}
TABLES = {"PhysicalMaterial": (_PHYS, "standard_surface"), "OpenPBR_Material": (_OPBR, "openpbr"),
          "ai_standard_surface": (_AISS, "standard_surface"), "VRayMtl": (_VRAY, "standard_surface")}
_LAST_PASTE = []


# ボーンとウェイトを名前で結び付けるので、同じ名前のジョイント（Maya では許される）は別名にして読み込む
UNIQUE_JOINT_NAMES = True


def _get(obj, name, default=None):
    try:
        return getattr(obj, name)
    except Exception:
        return default


def _cls(obj):
    return str(rt.classOf(obj))


# --------------------------------------------------------------------------------------
# 基本情報
# --------------------------------------------------------------------------------------
def label():
    return "3ds Max %d" % (1998 + rt.maxVersion()[0] // 1000)


def scene_name():
    return rt.maxFileName or "untitled"


def texture_search_dirs():
    """見つからないテクスチャを探す場所: シーンのフォルダとその親、プロジェクトフォルダ"""
    out = []
    d = str(rt.maxFilePath or "")
    if d:
        out += [d, os.path.dirname(d.rstrip("\\/")), os.path.join(os.path.dirname(d.rstrip("\\/")), "sceneassets", "images")]
    try:
        p = str(rt.pathConfig.getCurrentProjectFolder())
        out += [p, os.path.join(p, "sceneassets", "images")]
    except Exception:
        pass
    return out


def set_time_range(start, end, tcps):
    """ストックの時間（秒で合わせて読み込まれる）をシーンの再生範囲に入れる"""
    fps = float(rt.frameRate)
    s, e = start / tcps * fps, end / tcps * fps
    cur = rt.animationRange
    lo, hi = float(cur.start.frame), float(cur.end.frame)
    rt.animationRange = rt.interval(min(lo, s), max(hi, e)) if _BEFORE_ANIM[0] else rt.interval(s, e)


_BEFORE_ANIM = [False]


def mx_str(s):
    """pymxs に渡す文字列。pymxs は文字数（コードポイント）の分だけ UTF-16 を読むので、絵文字など BMP の外の文字
    （UTF-16 で 2 単位）があると、その数だけ末尾が切れる（「🍎りんご」→「🍎りん」。3ds Max 2026 で確認）。
    その数だけ末尾に空白を足すと、ちょうど元の文字列になる（読み返して一致することを確認済み）"""
    s = str(s)
    k = sum(1 for c in s if ord(c) > 0xFFFF)
    return s + " " * k if k else s


def up_and_mpu():
    unit = {"inches": 0.0254, "feet": 0.3048, "miles": 1609.344, "millimeters": 0.001, "centimeters": 0.01,
            "meters": 1.0, "kilometers": 1000.0}
    return "Z", float(rt.units.SystemScale) * unit.get(str(rt.units.SystemType).lower(), 0.0254)


def _ocio():
    try:
        return str(rt.colorPipelineMgr.mode).upper().startswith("OCIO")
    except Exception:
        return False


def working_space():
    if _ocio():
        cs = usdkit.norm_cs(str(rt.colorPipelineMgr.RenderingColorSpace))
        return cs if cs in ("acescg", "lin_rec709") else "lin_rec709"
    return "lin_rec709"


def main_window():
    try:
        import qtmax
        return qtmax.GetQMaxMainWindow()
    except Exception:
        return None


def notify(text, error=False, big=False):
    try:
        from . import ui
        ui.toast(text, error)
    except Exception:
        pass


def _descendants(node):
    for c in node.children:
        yield c
        for d in _descendants(c):
            yield d


def _selected_nodes():
    sel = list(rt.selection)
    out, seen = [], set()
    for n in sel:
        for x in [n] + list(_descendants(n)):
            h = rt.getHandleByAnim(x)
            if h not in seen:
                seen.add(h)
                out.append(x)
    return sel, out


def selection_names():
    return [n.name for n in rt.selection]


# --------------------------------------------------------------------------------------
# マテリアルの読み取り（Max → 共通マテリアル）
# --------------------------------------------------------------------------------------
def _color(v):
    c = _cls(v)
    if c == "Color":
        return [v.r / 255.0, v.g / 255.0, v.b / 255.0]
    for names in (("r", "g", "b"), ("x", "y", "z")):
        try:
            return [float(getattr(v, n)) for n in names]
        except Exception:
            pass
    return None


def _trace(tm, depth=0):
    """テクスチャマップをたどって画像ファイルを探す"""
    if tm is None or depth > 6:
        return None
    c = _cls(tm)
    if c == "Bitmaptexture":
        fn = _get(tm, "filename")
        if not fn:
            return None
        full = rt.mapPaths.getFullFilePath(fn)
        T = {"file": (full or fn).replace("\\", "/")}
        try:
            if tm.output.invert:
                T["invert"] = True
        except Exception:
            pass
        try:
            cs = usdkit.norm_cs(str(tm.bitmap.colorSpace))
            if cs:
                T["cs"] = cs
        except Exception:
            pass
        if _get(tm, "monoOutput") == 1:
            T["ch"] = "a"
        co = _get(tm, "coords")
        if co is not None:
            try:
                if (co.U_Tiling, co.V_Tiling) != (1.0, 1.0):
                    T["scale"] = [co.U_Tiling, co.V_Tiling]
                if (co.U_Offset, co.V_Offset) != (0.0, 0.0):
                    T["offset"] = [co.U_Offset, co.V_Offset]
            except Exception:
                pass
        return T
    if c == "MultiTile":
        try:
            if tm.tileCount() > 0:
                T = _trace(tm.getTileTexmap(1), depth + 1)
                if T:
                    T["file"] = re.sub(r"(?<=[._\-])\d{4}(?=\.[^./\\]+$)", "<UDIM>", T["file"])
                return T
        except Exception:
            return None
    if c == "Normal_Bump":
        return _trace(_get(tm, "normal_map"), depth + 1)
    if c == "MultiOutputChannelTexmapToTexmap":
        T = _trace(_get(tm, "sourceMap"), depth + 1)
        ch = {2: "r", 3: "g", 4: "b", 5: "a"}.get(_get(tm, "outputChannelIndex"))
        if T and ch:
            T["ch"] = ch
        return T
    if c.lower() == "output":
        T = _trace(_get(tm, "map1"), depth + 1)
        try:
            if T and tm.output.invert:
                T["invert"] = not T.get("invert")
        except Exception:
            pass
        return T
    if c == "ai_image" and _get(tm, "single_channel") and _get(tm, "start_channel") == 3:
        T = {"file": re.sub(r"<udim>|<UDIM>", "<UDIM>", str(tm.filename)).replace("\\", "/"), "ch": "a"}
        cs = usdkit.norm_cs(str(_get(tm, "color_space") or ""))
        if cs:
            T["cs"] = cs
        return T
    for pn in ("filename", "Filename", "fileName", "HDRIMapName", "tex0_filename"):
        v = _get(tm, pn)
        if isinstance(v, str) and v:
            f = v if "<" in v else (rt.mapPaths.getFullFilePath(v) or v)
            f = re.sub(r"<udim>|<UDIM>|<Udim>|%\(UDIM\)d", "<UDIM>", f)
            T = {"file": f.replace("\\", "/")}
            cs = usdkit.norm_cs(str(_get(tm, "color_space") or _get(tm, "Filename_ColorSpace") or ""))
            if cs:
                T["cs"] = cs
            return T
    try:
        for i in range(1, rt.getNumSubTexmaps(tm) + 1):
            T = _trace(rt.getSubTexmap(tm, i), depth + 1)
            if T:
                return T
    except Exception:
        pass
    return None


def extract_material(m):
    c = _cls(m)
    entry = TABLES.get(c)
    cm = {"name": m.name, "source_type": c}
    if entry is None:
        cm["model"] = "legacy"
        col = _color(_get(m, "diffuse") or _get(m, "base_color") or _get(m, "Diffuse"))
        if col:
            cm["base_color"] = {"value": col}
        for key, pn in (("base_color", "diffuseMap"), ("opacity", "opacityMap")):
            T = _trace(_get(m, pn))
            if T:
                cm.setdefault(key, {})["tex"] = T
        bm = _get(m, "bumpMap")
        if bm is not None:
            _bump(bm, 1.0, cm)
        return cm if len(cm) > 3 or col else None
    table, cm["model"] = entry
    for key, (prop, mprop) in table.items():
        P = {}
        is_color = usdkit.KIND[key] == "c"
        if prop:
            v = _get(m, prop)
            if v is not None:
                if is_color:
                    col = _color(v)
                    if col:
                        P["value"] = col
                else:
                    try:
                        val = float(v)
                        if key == "specular_roughness" and c == "PhysicalMaterial" and _get(m, "roughness_inv"):
                            val = 1.0 - val
                        if key == "emission_weight" and c == "OpenPBR_Material":
                            lum = _get(m, "emission_luminance")
                            val = val * (float(lum) / 1000.0 if lum is not None else 1.0)
                        P["value"] = val
                    except Exception:
                        pass
        tm = _get(m, mprop) if mprop else None
        if tm is not None and _get(m, mprop + "_on", True):
            T = _trace(tm)
            if T:
                if not is_color:
                    T.setdefault("ch", "r")
                P["tex"] = T
        if P:
            cm[key] = P
    if c == "VRayMtl":
        usdkit.vray_read_fix(cm, bool(_get(m, "brdf_useRoughness", False)), bool(_get(m, "reflection_lockIOR", True)),
                             _get(m, "refraction_ior", None), _get(m, "selfIllumination_multiplier", 1.0))
        bm = _get(m, "texmap_bump")
        if bm is not None and _get(m, "texmap_bump_on", True):
            _bump(bm, float(_get(m, "texmap_bump_multiplier", 100.0) or 100.0) / 100.0, cm)
        dm = _get(m, "texmap_displacement")
        if dm is not None and _get(m, "texmap_displacement_on", True):
            T = _trace(dm)
            if T:
                T["ch"], T["cs"] = "r", "raw"
                cm["displacement"] = {"tex": T, "scale": float(_get(m, "texmap_displacement_multiplier", 100.0) or 100.0) / 100.0}
        return cm
    for mprop, amt in (("geometry_normal_map", None), ("bump_map", "bump_map_amt"), ("normal_shader", None)):
        bm = _get(m, mprop)
        if bm is not None and _get(m, mprop + "_on", True):
            _bump(bm, float(_get(m, amt, 1.0)) if amt else 1.0, cm, force_normal=(mprop != "bump_map"))
            break
    dm = _get(m, "displacement_map")
    if dm is not None and _get(m, "displacement_map_on", True):
        T = _trace(dm)
        if T:
            T["ch"], T["cs"] = "r", "raw"
            cm["displacement"] = {"tex": T, "scale": float(_get(m, "displacement_map_amt", 1.0))}
    return cm


def _bump(bm, amount, cm, force_normal=False):
    c = _cls(bm)
    T = _trace(bm)
    if not T:
        return
    T["cs"] = "raw"
    if c == "ai_bump2d":
        amount = float(_get(bm, "bump_height", 1.0) or 1.0)
    if c in ("Normal_Bump", "VRayNormalMap", "ai_normal_map", "RS_Normal_Map") or (force_normal and c != "ai_bump2d"):
        T["ch"] = "rgb"
        st = _get(bm, "mult_spin", None) or _get(bm, "normal_map_multiplier", None) or _get(bm, "strength", 1.0) or 1.0
        cm["normal"] = {"tex": T, "strength": float(st) * amount,
                        "flip_y": bool(_get(bm, "flipgreen", False) or _get(bm, "flip_green", False) or _get(bm, "invert_y", False))}
    else:
        T["ch"] = "r"
        cm["bump"] = {"tex": T, "depth": amount}


def _collect_materials(nodes):
    out = {}

    def add(m):
        if m is None:
            return
        if _cls(m) == "Multimaterial":
            for s in m.materialList:
                add(s)
            return
        if m.name in out:
            return
        try:
            cm = extract_material(m)
        except Exception as e:
            core.log("マテリアルを読み取れません %s: %s" % (m.name, e))
            cm = None
        if cm:
            out[m.name] = cm

    for n in nodes:
        add(_get(n, "material"))
    return out


# --------------------------------------------------------------------------------------
# 書き出し
# --------------------------------------------------------------------------------------
def _is_animated(nodes):
    """選択（とスキンのボーン・親）にアニメーションがあるか"""
    rt.execute('''
fn spIsAnimated nodes = (
  local todo = for n in nodes collect n
  local seen = #()
  local found = false
  while todo.count > 0 and not found do (
    local n = todo[todo.count]; deleteItem todo todo.count
    if findItem seen n == 0 do (
      append seen n
      if n.isAnimated or (n.controller != undefined and n.controller.isAnimated) then found = true
      else (
        if n.parent != undefined do append todo n.parent
        for m in n.modifiers do (
          if classOf m == Skin do (try (for b in (refs.dependsOn m) where isValidNode b do append todo b) catch())
          if classOf m == Morpher do (try (for i = 1 to 100 where WM3_MC_HasData m i and m[i].isAnimated do found = true) catch())
        )
      )
    )
  )
  found
)''')
    try:
        return bool(rt.spIsAnimated(nodes))
    except Exception:
        return True


def _track_nodes(nodes):
    """3D トラッキングで書くもの: カメラ（物理・標準）と、子の無い Point / Dummy（ロケーター）"""
    cams, locs = [], []
    for n in nodes:
        sc = rt.superClassOf(n)
        if sc == rt.camera:
            if str(rt.classOf(n)) == "Targetobject":
                continue
            cams.append(n)
        elif sc == rt.Helper and str(rt.classOf(n)) in ("Point", "Dummy") and n.children.count == 0:
            locs.append(n)
    return cams, locs


def _cam_lens(c, res, pa, mpu):
    """Max のカメラ → USD のレンズ（mm）と near / far（メートル）。横の FOV（.fov は常に横）とフィルムの幅から焦点距離を出す
    （物理カメラはフィルムの幅、標準カメラはレンダリングのアパーチャ幅）"""
    import math
    from . import track
    phys = str(rt.classOf(c)) == "Physical"
    fw = float(c.film_width_mm) if phys else float(rt.getRendApertureWidth())
    focal = fw / 2.0 / math.tan(math.radians(float(c.fov)) / 2.0)
    hs = float(c.horizontal_shift) if phys else 0.0
    vs = float(c.vertical_shift) if phys else 0.0
    f_, hap, vap, hoff, voff = track.film_from_max(focal, fw, hs, vs, res, pa)
    try:
        if phys:
            on, near, far = bool(c.clip_on), float(c.clip_near), float(c.clip_far)
        else:
            on, near, far = bool(c.clipManually), float(c.nearclip), float(c.farclip)
    except Exception:
        on = False
    if not on:
        near, far = 0.01 / mpu, 100000.0 / mpu
    return {"focal": f_, "hap": hap, "vap": vap, "hoff": hoff, "voff": voff, "near": near * mpu, "far": far * mpu}


def _write_track(path, o, nodes, cams, locs):
    """
    3D トラッキング: カメラと Point / Dummy を、毎フレームのワールドの値で USD に書く（Nuke の Camera・Axis、
    ほかのツールのカメラ・ロケーターになる）。Max の USD 書き出しのカメラは使わない（レンズシフトなどが入らないため）
    """
    from . import track
    res = [int(rt.renderWidth), int(rt.renderHeight)]
    pa = float(rt.renderPixelAspect or 1.0)
    from pxr import Usd, UsdGeom
    up, mpu0 = up_and_mpu()
    create, mpu = None, mpu0
    if os.path.isfile(path) and os.path.getsize(path) > 0:
        try:
            st = Usd.Stage.Open(path)
            if UsdGeom.StageHasAuthoredMetersPerUnit(st):
                mpu = UsdGeom.GetStageMetersPerUnit(st)
            del st
        except Exception:
            create = ("Z", mpu0)
    else:
        create = ("Z", mpu0)
    t0, t1 = int(rt.animationRange.start.frame), int(rt.animationRange.end.frame)
    anim = False
    if o.get("animation"):
        anim = _is_animated(cams + locs)
        if not anim:
            with pymxs.attime(t0):
                a = [_cam_lens(c, res, pa, mpu0) for c in cams]
            with pymxs.attime(t1):
                b = [_cam_lens(c, res, pa, mpu0) for c in cams]
            anim = a != b
    frames = list(range(t0, t1 + 1)) if anim else [int(rt.sliderTime.frame)]
    items = []
    for n in cams + locs:
        chain, p = [], n
        while p is not None:
            chain.insert(0, str(p.name))
            p = p.parent
        items.append({"kind": "camera" if rt.superClassOf(n) == rt.camera else "locator", "chain": chain, "order": "XYZ",
                      "samples": [], "res": res, "pa": pa, "node": n})
    for f in frames:
        with pymxs.attime(f):
            for it in items:
                n = it["node"]
                M = n.transform
                rows = [M.row1, M.row2, M.row3, M.row4]
                W_ = [[float(r.x), float(r.y), float(r.z), 0.0] for r in rows]
                W_[3][3] = 1.0
                for j in range(3):
                    W_[3][j] *= mpu0           # Max のシステム単位 → メートル
                smp = {"t": f if anim else None, "world": W_}
                if it["kind"] == "camera":
                    smp.update(_cam_lens(n, res, pa, mpu0))
                it["samples"].append(smp)
    for it in items:
        del it["node"]
    fps = float(rt.frameRate)
    track.write_track(path, items, src_up="Z", frames=frames if anim else None, fps=fps, create=create)
    core.log("3D トラッキング: カメラ %d / ロケーター %d を書きました（%d フレーム）" % (len(cams), len(locs), len(frames)))
    return len(items)


def _remove_bone_shapes(path, bone_names):
    """書き出した USD から、ボーンのメッシュ（とその入れ物）を消す。スケルトン・スキンのメッシュは残す"""
    from pxr import Sdf, Tf, Usd, UsdGeom, UsdSkel
    valid = set(Tf.MakeValidIdentifier(n) for n in bone_names) | set(bone_names)
    layer = Sdf.Layer.FindOrOpen(path)
    stage = Usd.Stage.Open(layer)
    remove = []
    it = iter(Usd.PrimRange(stage.GetPseudoRoot()))
    for prim in it:
        if prim.IsPseudoRoot() or prim.IsA(UsdSkel.Skeleton) or prim.IsA(UsdSkel.Root):
            continue
        if prim.GetName() in valid and (prim.IsA(UsdGeom.Mesh) or prim.IsA(UsdGeom.Xform)):
            if not UsdSkel.BindingAPI(prim).GetJointIndicesPrimvar():   # スキンのメッシュは消さない
                remove.append(prim.GetPath())
                it.PruneChildren()
    for p in remove:
        stage.RemovePrim(p)
    if remove:
        layer.Save()
    return len(remove)


def _fix_skeleton_space(path):
    """Max の USD 書き出しは、ジョイントの行列をワールド基準で書くのに、スケルトンを（動く・置かれた）親の下に置く。
    そのままだと親の移動が 2 回かかる（キャラ全体が 2 倍動く）ので、スケルトンに親の逆行列を付けて打ち消す"""
    from pxr import Gf, Sdf, Usd, UsdGeom, UsdSkel
    layer = Sdf.Layer.FindOrOpen(path)
    stage = Usd.Stage.Open(layer)
    n = 0
    for prim in stage.Traverse():
        if not prim.IsA(UsdSkel.Skeleton):
            continue
        parent = prim.GetParent()
        if not parent or parent.IsPseudoRoot():
            continue
        times = set()
        anc = parent
        while anc and not anc.IsPseudoRoot():
            if anc.IsA(UsdGeom.Xformable):
                for op in UsdGeom.Xformable(anc).GetOrderedXformOps():
                    times.update(op.GetAttr().GetTimeSamples())
            anc = anc.GetParent()
        xf = UsdGeom.Xformable(prim)
        if xf.GetOrderedXformOps():
            continue                  # 既に行列が付いているものは触らない
        tl = sorted(times) or [Usd.TimeCode.Default()]
        mats = [(t, UsdGeom.Xformable(parent).ComputeLocalToWorldTransform(t)) for t in tl]
        if all(Gf.IsClose(m, Gf.Matrix4d(1), 1e-9) for _, m in mats):
            continue
        op = xf.AddTransformOp(UsdGeom.XformOp.PrecisionDouble, "stockPasteWorld")
        for t, m in mats:
            op.Set(m.GetInverse(), t)
        n += 1
    if n:
        layer.Save()
    return n


def _skin_bones(nodes):
    """スキンが使っているボーンのハンドル（USD ではスケルトンのジョイントになるので、形状としては書き出さない）"""
    out = set()
    for n in nodes:
        for m in n.modifiers:
            if str(rt.classOf(m)) == "Skin":
                try:
                    out.update(rt.getHandleByAnim(b) for b in rt.skinOps.GetBoneNodes(m))
                except Exception:
                    pass
    return out


def _uniquify_instances(nodes):
    """書き出すノードのうち、ほかの書き出すノードとインスタンス（オブジェクトの共有）になっているものを個別にする。
    戻り値: [(個別にしたノード, 元のインスタンス相手)]。参照（モディファイヤが別）のものは触らない"""
    out = []
    try:
        get = rt.execute("fn _spGetInst n = (local a = #(); InstanceMgr.GetInstances n &a; a)")
        uniq = rt.execute("fn _spUnique n = (InstanceMgr.MakeObjectsUnique #(n) #individual)")
    except Exception:
        return out
    in_list = set(rt.getHandleByAnim(n) for n in nodes)
    done = set()
    for n in nodes:
        h = rt.getHandleByAnim(n)
        if h in done or rt.superClassOf(n) != rt.GeometryClass:
            continue
        try:
            insts = list(get(n))
        except Exception:
            continue
        if len(insts) < 2:
            continue
        members = [x for x in insts if rt.getHandleByAnim(x) in in_list]
        if len(members) < 2:
            done.update(rt.getHandleByAnim(x) for x in insts)
            continue
        keeper = insts[0]
        for x in members:
            hx = rt.getHandleByAnim(x)
            done.add(hx)
            if hx == rt.getHandleByAnim(keeper):
                continue
            try:
                if not rt.areNodesInstances(x, keeper):
                    continue
                uniq(x)
                out.append((x, keeper))
            except Exception:
                pass
        done.update(rt.getHandleByAnim(x) for x in insts)
    if out:
        core.log("インスタンスを書き出し用に一時的に個別にしました: %d 個（書き出し後に戻します）" % len(out))
    return out


def _restore_instances(pairs):
    bad = 0
    for x, keeper in pairs:
        try:
            m = x.material
            rt.instanceReplace(x, keeper)
            x.material = m
        except Exception:
            bad += 1
    if bad:
        core.log("インスタンスに戻せなかったノードがあります: %d 個" % bad)


def export_usd(path, o):
    sel, nodes = _selected_nodes()
    bone_names = set()
    if o.get("rig"):
        # ボーン（BoneGeometry など）は Max の USD 書き出しでは形状（メッシュ）としても書かれる。
        # ノードから外すとスケルトンが空になるので、書き出したあとで USD から形状だけ消す
        bones = _skin_bones(nodes)
        bone_names = set(n.name for n in nodes if rt.getHandleByAnim(n) in bones
                         or str(rt.classOf(n)) in ("BoneGeometry", "Biped_Object", "CATBone", "HubObject"))
    eo = rt.USDExporter.CreateOptions()
    eo.RootPrimPath = "/"
    eo.UseWorldspaceRoot = True
    eo.FileFormat = rt.name("ascii" if path.endswith(".usda") else "binary")
    eo.Materials = bool(o.get("materials"))
    eo.lights = False
    eo.Skin = bool(o.get("rig"))
    eo.Morpher = bool(o.get("rig"))
    eo.cameras = False
    eo.UseProgressBar = False
    eo.TimeMode = rt.name("animationRange" if o.get("animation") and _is_animated(nodes) else "current")
    # インスタンスのオブジェクトは、書き出す間だけ個別にする（Max の USD 書き出しはインスタンスを
    # 「親ヘルパーとまとめた 2 段の構造」で書き、ノード名やマテリアルの割り当てが失われることがあるため）。
    # 同じ形は、このツールがストック時にまとめ直す
    cams, locs = _track_nodes(nodes)
    only_track = bool(cams or locs) and all(
        rt.getHandleByAnim(n) in set(rt.getHandleByAnim(x) for x in cams + locs) or rt.superClassOf(n) == rt.Helper
        for n in nodes)
    if not only_track:
        with pymxs.undo(False):             # 一時的な変更なので、元に戻す（Ctrl+Z）の履歴に残さない
            restore = _uniquify_instances(nodes)
        try:
            ok = rt.USDExporter.ExportFile(path, exportOptions=eo, contentSource=rt.name("nodeList"), nodeList=nodes)
        finally:
            with pymxs.undo(False):
                _restore_instances(restore)
        if not ok:
            raise RuntimeError("USDExporter.ExportFile が失敗しました")
    if cams or locs:
        try:
            _write_track(path, o, nodes, cams, locs)
        except Exception as e:
            if only_track:
                raise
            core.log("カメラ・ロケーターを書けません: %s" % e)
    if o.get("rig"):
        try:
            _fix_skeleton_space(path)
        except Exception as e:
            core.log("スケルトンの位置を直せませんでした: %s" % e)
    if bone_names:
        try:
            n = _remove_bone_shapes(path, bone_names)
            if n:
                core.log("ボーンの形状を除きました: %d 個（ジョイントはスケルトンに入っています）" % n)
        except Exception as e:
            core.log("ボーンの形状を除けませんでした: %s" % e)
    if not o.get("materials"):
        return {}
    mats = _collect_materials(nodes)
    try:
        _save_native(nodes, mats, os.path.join(os.path.dirname(path), NATIVE_LIB))
    except Exception as e:
        core.log("Max のマテリアルをそのまま保存できません: %s" % e)
    return mats


# --------------------------------------------------------------------------------------
# Max 専用データ: マテリアルをマテリアルライブラリ（.mat）にそのまま保存し、Max に戻したら読み込んで使う
# （マップの階層・プラグインのマテリアル・全パラメーターが元どおり）
# --------------------------------------------------------------------------------------
NATIVE_LIB = "max_materials.mat"


def _bitmap_files(m):
    out = []
    for cls_name, attr in (("BitmapTexture", "filename"), ("ai_image", "filename"), ("OSLMap", "UDIMFilename")):
        cls = getattr(rt, cls_name, None)
        if cls is None:
            continue
        try:
            insts = rt.getClassInstances(cls, target=m)
        except Exception:
            continue
        for b in insts:
            f = _get(b, attr) or (_get(b, "Filename") if cls_name == "OSLMap" else None)
            if f:
                out.append(str(f).replace("\\", "/"))
    return out


def _save_native(nodes, mats, lib_path):
    lib = rt.materialLibrary()
    seen = set()

    def add(m):
        if m is None or m.name in seen:
            return
        seen.add(m.name)
        rt.append(lib, m)
        cm = mats.get(m.name)
        if cm is not None:
            cm["native"] = {"app": "max", "ver": 1, "lib": NATIVE_LIB, "name": m.name, "class": _cls(m),
                            "files": [{"path": f} for f in dict.fromkeys(_bitmap_files(m))]}
        if _cls(m) == "Multimaterial":
            for sub in m.materialList:
                if sub is not None and sub.name in mats:
                    add(sub)

    for n in nodes:
        add(_get(n, "material"))
    if len(seen):
        rt.saveTempMaterialLibrary(lib, lib_path)


_NATIVE_LIBS = {}


def _native_material(cm):
    """ストックの .mat から元のマテリアルを取り出す（画像が元の場所に無ければ、ストックに入れたものへ付け替える）"""
    nat = cm.get("native") or {}
    lib_path = nat.get("lib_abs")
    if nat.get("app") != "max" or not lib_path or not os.path.isfile(lib_path):
        return None
    lib = _NATIVE_LIBS.get(lib_path)
    if lib is None:
        lib = _NATIVE_LIBS[lib_path] = rt.loadTempMaterialLibrary(lib_path)
    if lib is None:
        return None
    m = next((x for x in lib if x.name == nat.get("name")), None)
    if m is None:
        return None
    m = rt.copy(m)
    by_name = {}
    for F in nat.get("files") or []:
        if F.get("resolved"):
            by_name[os.path.basename(F.get("path", "")).lower()] = F["resolved"]
    for cls_name in ("BitmapTexture", "ai_image"):
        cls = getattr(rt, cls_name, None)
        if cls is None:
            continue
        for b in rt.getClassInstances(cls, target=m):
            f = _get(b, "filename")
            if f and not os.path.isfile(str(f)):
                r = by_name.get(os.path.basename(str(f).replace("\\", "/")).lower())
                if r:
                    try:
                        b.filename = usdkit.first_tile(r) if "<UDIM>" in r else r
                    except Exception:
                        pass
    return m


# --------------------------------------------------------------------------------------
# マテリアルの組み立て（共通マテリアル → Max 標準マテリアル + Bitmap）
# --------------------------------------------------------------------------------------
class _Builder(object):
    def __init__(self):
        self.maps = {}
        self.ocio = _ocio()

    def _open(self, path, token, data):
        """カラースペース（旧ガンマモードではガンマ値）を明示して画像を開く"""
        try:
            if self.ocio:
                if token == "srgb_texture" and os.path.splitext(path)[1].lower() in usdkit.LDR_EXT:
                    return None          # Max の既定規則で sRGB になるので、画像を開き直さない（速度のため）
                if token.startswith("ocio:"):
                    name = token[5:]
                else:
                    name = {"srgb_texture": "sRGB", "raw": "Raw", "acescg": "ACEScg",
                            "lin_rec709": str(rt.colorPipelineMgr.LinearSRGBColorSpace)}.get(token, "Raw" if data else "sRGB")
                return rt.openBitmap(path, colorSpace=name)
            return rt.openBitmap(path, gamma=(2.2 if token in ("srgb_texture", "g22_rec709") else 1.0))
        except Exception:
            return None

    def _bitmap(self, path, token, data, T):
        bt = rt.Bitmaptexture()
        # 色空間を指定して開く必要がある画像は、開いた画像をそのまま渡す（ファイル名も入る）。
        # 先にファイル名を入れると、同じ画像を 2 回読み込むことになり、大きなテクスチャが多いと遅い
        bm = self._open(path, token, data)
        ok = False
        if bm is not None:
            try:
                bt.bitmap = bm
                ok = True
            except Exception:
                pass
        if not ok:
            bt.filename = path
        try:
            if T.get("scale"):
                bt.coords.U_Tiling, bt.coords.V_Tiling = T["scale"][0], T["scale"][1]
            if T.get("offset"):
                bt.coords.U_Offset, bt.coords.V_Offset = T["offset"][0], T["offset"][1]
        except Exception:
            pass
        if T.get("ch") == "a":
            bt.monoOutput = 1
        if T.get("invert"):
            try:
                bt.output.invert = True
            except Exception:
                pass
        bt.name = os.path.splitext(os.path.basename(path))[0]
        return bt

    def _finish_arnold(self, m, cm):
        """Arnold Standard Surface の仕上げ: 不透明度・発光・ノーマル / バンプ（Arnold のノードでつなぐ）"""
        op = cm.get("opacity") or {}
        v = op.get("value")
        if v is not None and not op.get("tex"):
            try:
                m.opacity = rt.Color(v * 255.0, v * 255.0, v * 255.0)
            except Exception:
                pass
        if op.get("tex"):
            m.thin_walled = False
        ew = (cm.get("emission_weight") or {}).get("value")
        if ew is not None:
            try:
                m.emission = float(ew)
            except Exception:
                pass
        n, b = cm.get("normal"), cm.get("bump")
        try:
            if n and n.get("tex"):
                nm = rt.ai_normal_map()
                nm.input_shader = self.texmap(dict(n["tex"], cs="raw"), data=True)
                nm.input_connected = True
                nm.strength = float(n.get("strength", 1.0))
                nm.invert_y = bool(n.get("flip_y"))
                m.normal_shader = nm
                m.normal_connected = True
            elif b and b.get("tex"):
                bm = rt.ai_bump2d()
                bm.bump_map_shader = self.texmap(dict(b["tex"], cs="raw"), data=True)
                bm.bump_map_connected = True
                bm.bump_height = float(b.get("depth", 1.0))
                m.normal_shader = bm
                m.normal_connected = True
        except Exception as e:
            core.log("ノーマルを設定できません %s: %s" % (m.name, e))
        try:
            m.showInViewport = True
        except Exception:
            pass

    def _invert(self, tm):
        """反転（1 - x）。どのレンダラーでも効く Output マップで包む"""
        try:
            o = rt.Output()
            o.map1 = tm
            o.output.invert = True
            o.name = tm.name + "_invert"
            return o
        except Exception:
            return tm

    def _cs_name(self, token, data):
        """共通トークン → Max の OCIO 設定にあるカラースペース名"""
        if token.startswith("ocio:"):
            return token[5:]
        lin = "scene-linear Rec.709-sRGB"
        try:
            lin = str(rt.colorPipelineMgr.LinearSRGBColorSpace) or lin
        except Exception:
            pass
        return {"srgb_texture": "sRGB", "raw": "Raw", "acescg": "ACEScg", "lin_rec709": lin}.get(
            token, "Raw" if data else "sRGB")

    def _osl_udim(self, path, cs):
        """OSL の Uber Bitmap（Max 付属）で UDIM を 1 枚のマップとして読む（<UDIM> のまま・UDIM 互換の参照）"""
        osl = os.path.join(rt.getDir(rt.name("maxroot")), "OSL", "UberBitmap2.osl")
        if not os.path.isfile(osl):
            return None
        tm = rt.OSLMap()
        tm.OSLPath = osl
        tm.OSLAutoUpdate = True
        tm.Filename = path
        for prop, val in (("UDIM", 1), ("Filename_ColorSpace", cs)):
            try:
                setattr(tm, prop, val)
            except Exception:
                pass
        return tm

    def _udim_single(self, path, token, data, T):
        """
        UDIM を 1 つのノードで読む（タイルごとの Bitmap を作らない）。レンダラーに合わせて選ぶ:
          Arnold → ai_image / V-Ray → VRayBitmap / Corona → CoronaBitmap / それ以外 → OSL Bitmap（UberBitmap2）
        作れなければ None（呼び出し側が MultiTile に戻す）。
        """
        rend = str(rt.classOf(rt.renderers.current)).lower()
        name = os.path.basename(path).split(".")[0]
        cs = self._cs_name(token, data)
        tm = None
        target = getattr(self, "target", None)
        try:
            if target in ("PhysicalMaterial", "OpenPBR_Material") and "v_ray" not in rend and "corona" not in rend:
                # Max 標準のマテリアルには、レンダラーに依らずビューポートにも出る OSL の Uber Bitmap（<UDIM> のまま 1 枚）
                tm = self._osl_udim(path, cs)
            elif "arnold" in rend and getattr(rt, "ai_image", None) is not None:
                tm = rt.ai_image()
                tm.filename = path.replace("<UDIM>", "<udim>")
                tm.color_space = cs
            elif "v_ray" in rend and getattr(rt, "VRayBitmap", None) is not None:
                tm = rt.VRayBitmap()
                tm.HDRIMapName = path
                try:
                    tm.rgbColorSpace = 0 if token == "srgb_texture" else 2
                except Exception:
                    pass
            elif "corona" in rend and getattr(rt, "CoronaBitmap", None) is not None:
                tm = rt.CoronaBitmap()
                tm.filename = path
                try:
                    tm.gamma = 2.2 if token == "srgb_texture" else 1.0
                except Exception:
                    pass
            else:
                tm = self._osl_udim(path, cs)
        except Exception as e:
            core.log("UDIM マップを作れません（MultiTile を使います）: %s" % e)
            tm = None
        if tm is not None:
            tm.name = name
            if str(rt.classOf(tm)) == "OSLMap":
                tm = self._osl_output(tm, T)
        return tm

    # UberBitmap2 の出力: 1 = Col(RGB), 2 = R, 3 = G, 4 = B, 5 = A, 6 = Luminance, 7 = Average
    _OSL_OUT = {"r": 2, "g": 3, "b": 4, "a": 5}

    def _osl_output(self, tm, T):
        """
        出力が複数ある OSL マップは、スレートの「出力の選択」ノード（MultiOutputChannelTexmapToTexmap）を通してつなぐ。
        OSL マップを直接スロットに入れるとレンダリングはできても、スレート マテリアル エディターで線がつながって見えず、
        どの出力を使っているかも分からない（手作業で組んだときと同じ形にする）
        """
        W = getattr(rt, "MultiOutputChannelTexmapToTexmap", None)
        if W is None:
            return tm
        try:
            w = W()
            w.sourceMap = tm
            w.outputChannelIndex = self._OSL_OUT.get(T.get("ch") or "", 1)
            w.name = tm.name
            return w
        except Exception:
            return tm

    def texmap(self, T, data=False):
        path = (T.get("file") or "").replace("/", "\\")
        token = T.get("cs") or ("raw" if data else "srgb_texture")
        key = (path, token, T.get("ch") == "a", bool(T.get("invert")))
        if key in self.maps:
            return self.maps[key]
        tm = None
        if "<UDIM>" in path and core.opt("max_udim") == "single":
            tm = self._udim_single(path, token, data, T)
        if tm is not None:
            if T.get("ch") == "a" and str(rt.classOf(tm)) == "ai_image":
                tm.single_channel = True
                tm.start_channel = 3
            if T.get("invert"):
                tm = self._invert(tm)
        elif "<UDIM>" in path:
            tm = rt.MultiTile()
            tm.PatternFormat = rt.name("UDIM")
            tm.setPatternedImageFile(usdkit.first_tile(path).replace("/", "\\"))
            for i in range(1, tm.tileCount() + 1):
                sub = tm.getTileTexmap(i)
                fn = _get(sub, "filename")
                if sub is not None and fn:
                    bm = self._open(fn, token, data)
                    if bm is not None:
                        try:
                            sub.bitmap = bm
                        except Exception:
                            pass
                    if T.get("ch") == "a":
                        sub.monoOutput = 1
            tm.name = os.path.basename(path).split(".")[0]
            if T.get("invert"):
                tm = self._invert(tm)
        else:
            tm = self._bitmap(path, token, data, T)
        self.maps[key] = tm
        return tm

    def build(self, cm, target):
        table = TABLES[target][0]
        self.target = target
        if target == "VRayMtl":
            cm = usdkit.vray_prepare(cm)
        m = getattr(rt, target)()
        m.name = mx_str(cm.get("name") or "material")
        if target == "PhysicalMaterial":
            m.roughness_inv = False
        if target == "VRayMtl":
            # GGX（Microfacet GTR）・フレネルあり・光沢はラフネスで入れる。反射の色は既定が黒なので白にしておく
            for prop, v in (("brdf_type", 4), ("brdf_useRoughness", True), ("reflection_fresnel", True),
                            ("reflection_lockIOR", False), ("reflection", rt.Color(255, 255, 255))):
                try:
                    setattr(m, prop, v)
                except Exception:
                    pass
        for key, (prop, mprop) in table.items():
            P = cm.get(key)
            if not P:
                continue
            is_color = usdkit.KIND[key] == "c"
            v = P.get("value")
            if prop and v is not None:
                try:
                    if is_color:
                        cur = _get(m, prop)
                        if _cls(cur) == "Color":
                            setattr(m, prop, rt.Color(v[0] * 255.0, v[1] * 255.0, v[2] * 255.0))
                        else:
                            setattr(m, prop, rt.Point4(v[0], v[1], v[2], 1.0))
                    else:
                        if key == "emission_weight" and target == "OpenPBR_Material":
                            m.emission_luminance = 1000.0
                        setattr(m, prop, float(v))
                except Exception:
                    pass
            T = P.get("tex")
            if T and mprop:
                try:
                    setattr(m, mprop, self.texmap(T, data=not is_color))
                    if target == "ai_standard_surface":
                        setattr(m, mprop.replace("_shader", "_connected"), True)
                except Exception as e:
                    core.log("マップを設定できません %s.%s: %s" % (m.name, mprop, e))
        if target == "ai_standard_surface":
            self._finish_arnold(m, cm)
            return m
        if target == "VRayMtl":
            self._finish_vray(m, cm)
            return m
        n = cm.get("normal")
        if n and n.get("tex"):
            nb = rt.Normal_Bump()
            nb.normal_map = self.texmap(dict(n["tex"], cs="raw"), data=True)
            nb.mult_spin = float(n.get("strength", 1.0))
            nb.flipgreen = bool(n.get("flip_y"))
            m.bump_map = nb
            m.bump_map_amt = 1.0
        elif cm.get("bump") and cm["bump"].get("tex"):
            m.bump_map = self.texmap(dict(cm["bump"]["tex"], cs="raw"), data=True)
            m.bump_map_amt = float(cm["bump"].get("depth", 1.0))
        d = cm.get("displacement")
        if d and d.get("tex"):
            try:
                m.displacement_map = self.texmap(dict(d["tex"], cs="raw"), data=True)
                m.displacement_map_amt = float(d.get("scale", 1.0))
            except Exception:
                pass
        try:
            m.showInViewport = True
        except Exception:
            pass
        return m


def _vray_finish(self, m, cm):
    """VRayMtl だけの設定: 屈折の IOR・ラフネス、バンプ / ノーマル、ディスプレイスメント"""
    def put(prop, v):
        try:
            setattr(m, prop, v)
            return True
        except Exception:
            return False
    ior = (cm.get("specular_ior") or {}).get("value")
    if ior is not None:
        put("refraction_ior", float(ior))
    if float((cm.get("transmission_weight") or {}).get("value", 0.0) or 0.0) > 0:
        # 屈折のラフネスは反射と同じ（standard surface と同じ考え方）
        put("refraction_glossiness", float(_get(m, "reflection_glossiness", 0.0) or 0.0))
        rm = _get(m, "texmap_reflectionGlossiness")
        if rm is not None:
            put("texmap_refractionGlossiness", rm)
    if (cm.get("emission_color") or {}).get("value") or (cm.get("emission_color") or {}).get("tex"):
        put("selfIllumination_multiplier", 1.0)
    n = cm.get("normal")
    b = cm.get("bump")
    if n and n.get("tex"):
        nb = rt.Normal_Bump()
        nb.normal_map = self.texmap(dict(n["tex"], cs="raw"), data=True)
        nb.mult_spin = float(n.get("strength", 1.0))
        nb.flipgreen = bool(n.get("flip_y"))
        put("texmap_bump", nb)
        put("texmap_bump_multiplier", 100.0)
    elif b and b.get("tex"):
        put("texmap_bump", self.texmap(dict(b["tex"], cs="raw"), data=True))
        put("texmap_bump_multiplier", float(b.get("depth", 1.0)) * 100.0)
    d = cm.get("displacement")
    if d and d.get("tex"):
        put("texmap_displacement", self.texmap(dict(d["tex"], cs="raw"), data=True))
        put("texmap_displacement_multiplier", float(d.get("scale", 1.0)) * 100.0)
    put("showInViewport", True)


_Builder._finish_vray = _vray_finish


def _vray_active():
    try:
        return "v_ray" in str(rt.classOf(rt.renderers.current)).lower() and _get(rt, "VRayMtl") is not None
    except Exception:
        return False


def _arnold_active():
    try:
        return "arnold" in str(rt.classOf(rt.renderers.current)).lower() and _get(rt, "ai_standard_surface") is not None
    except Exception:
        return False


def _target_for(cm, pref):
    if pref in TABLES and _get(rt, pref) is not None:
        return pref
    if _arnold_active():
        return "ai_standard_surface"        # レンダラーが Arnold なら Arnold のマテリアルで組む
    if _vray_active():
        return "VRayMtl"                    # レンダラーが V-Ray なら VRayMtl で組む
    if cm.get("source_type") == "VRayMtl" and _get(rt, "VRayMtl") is not None:
        return "VRayMtl"
    if (cm.get("model") == "openpbr" or cm.get("source_type") == "openPBRSurface") and _get(rt, "OpenPBR_Material") is not None:
        return "OpenPBR_Material"
    return "PhysicalMaterial"


def _apply_materials(nodes, mats, pref):
    b = _Builder()
    built = {}

    def conv(m):
        if m is None:
            return None
        if _cls(m) == "Multimaterial":
            for i in range(len(m.materialList)):
                sub = m.materialList[i]
                r = conv(sub)
                if r is not None and r is not sub:
                    m.materialList[i] = r
            return m
        key = usdkit.nkey(m.name)
        if key in built:
            return built[key]
        cm = mats.get(key)
        if not cm:
            return m
        if (cm.get("native") or {}).get("app") == "max" and core.opt("native_materials") is not False:
            # Max から来たマテリアルは、保存しておいた元のマテリアルそのものを使う
            try:
                nm = _native_material(cm)
                if nm is not None:
                    built[key] = nm
                    return nm
            except Exception as e:
                core.log("元のマテリアルを使えません（標準で組みます） %s: %s" % (m.name, e))
        try:
            built[key] = b.build(cm, _target_for(cm, pref))
        except Exception as e:
            core.log("マテリアルを組み立てられません %s: %s" % (m.name, e))
            built[key] = m
        return built[key]

    for n in nodes:
        m = _get(n, "material")
        if m is not None:
            r = conv(m)
            if r is not None and r is not m:
                n.material = r


# --------------------------------------------------------------------------------------
# マテリアルのストックの割り当て（core.assign_material_stock）
# --------------------------------------------------------------------------------------
def material_targets():
    """選択からマテリアルの割り当て先: オブジェクトごと（マルチ／サブオブジェクトはサブマテリアルの枠ごと）"""
    out = []
    for n in list(rt.selection):
        try:
            if str(rt.superClassOf(n)) not in ("GeometryClass", "shape"):
                continue
        except Exception:
            continue
        m = _get(n, "material")
        if m is None:
            out.append({"key": (n, None), "object": str(n.name), "material": []})
        elif _cls(m) == "Multimaterial":
            for i in range(len(m.materialList)):
                sub = m.materialList[i]
                out.append({"key": (n, i), "object": str(n.name), "material": [str(sub.name)] if sub is not None else []})
        else:
            out.append({"key": (n, None), "object": str(n.name), "material": [str(m.name)]})
    return out


def assign_materials(plan, mats, stock):
    """plan [(target, key)] → フィジカルマテリアル（ラフネス モード・Arnold がレンダラーなら Arnold のマテリアル）を作って割り当てる。
    テクスチャはベースカラー・発光が sRGB、ほかは Raw で開く。target が None のものは作るだけ（マテリアルエディタに出す）"""
    b = _Builder()
    built, done = {}, []
    # Painter などのテクスチャは、Max の標準のフィジカルマテリアル（ラフネス モード）で組む
    # （レンダラーが Arnold でもそのまま描ける。一覧の「マテリアル」の設定で Arnold / OpenPBR も選べる）
    # レンダラーが V-Ray なら VRayMtl で組む
    pref = core.opt("material_target")
    if pref not in TABLES:
        pref = "VRayMtl" if _vray_active() else "PhysicalMaterial"
    with pymxs.undo(True, "StockPasteUSD assign"):
        for t, key in plan:
            cm = mats[key]
            if key not in built:
                m = b.build(cm, _target_for(cm, pref))
                built[key] = m
                done.append(str(m.name))
                if t is None:
                    try:
                        slot = len([x for x in done]) - 1
                        if slot < 24:
                            rt.meditMaterials[slot] = m
                    except Exception:
                        pass
            if t is None:
                continue
            node, idx = t["key"]
            if idx is None:
                node.material = built[key]
            else:
                node.material.materialList[idx] = built[key]
            if str(node.name) not in done:
                done.append(str(node.name))
    try:
        rt.redrawViews()
    except Exception:
        pass
    return done


# --------------------------------------------------------------------------------------
# 読み込み
# --------------------------------------------------------------------------------------
_SET_WEIGHTS = None


def _mxs_set_weights():
    global _SET_WEIGHTS
    if _SET_WEIGHTS is None:
        _SET_WEIGHTS = rt.execute("""fn _spSetWeights sk counts ids ws = (
            local o = 0
            for v = 1 to counts.count do (
                local c = counts[v]
                if c > 0 do (
                    local bi = #(); local bw = #()
                    for j = 1 to c do ( append bi ids[o + j]; append bw ws[o + j] )
                    skinOps.ReplaceVertexWeights sk v bi bw
                )
                o += c
            )
            ok
        )""")
    return _SET_WEIGHTS


def _fix_skin_weights(path, new):
    """3ds Max の USD 読み込みは 1 頂点 5 ボーンまでに切り詰め、デュアルクォータニオンを有効にするので、
    Maya と同じ変形にならない。USD のウェイトをそのまま（最大 20 ボーン・リニア）入れ直す。
    Skin のボーンは USD の skel:joints と同じ順に並ぶので、番号で対応付ける。頂点は位置で対応付ける"""
    import re
    from pxr import Usd, UsdGeom, UsdSkel

    stage = Usd.Stage.Open(path)
    skinned = {}
    for prim in stage.Traverse():
        if not prim.IsA(UsdGeom.Mesh):
            continue
        b = UsdSkel.BindingAPI(prim)
        ji, jw = b.GetJointIndicesPrimvar(), b.GetJointWeightsPrimvar()
        if not ji or not jw or not ji.HasAuthoredValue():
            continue
        skinned.setdefault(re.sub(r"\d+$", "", prim.GetName()), []).append(prim)
    if not skinned:
        return 0
    fixed = 0
    for node in new:
        sk = next((m for m in node.modifiers if rt.classOf(m) == rt.Skin), None)
        if sk is None:
            continue
        cands = skinned.get(re.sub(r"\d+$", "", str(node.name)), [])
        if not cands:
            continue
        prim = cands.pop(0)
        b = UsdSkel.BindingAPI(prim)
        ji, jw = b.GetJointIndicesPrimvar(), b.GetJointWeightsPrimvar()
        n = ji.GetElementSize()
        I, W = ji.Get(), jw.Get()
        pts = UsdGeom.Mesh(prim).GetPointsAttr().Get() or []
        if ji.GetInterpolation() == "constant":
            I, W = list(I) * len(pts), list(W) * len(pts)
        xf = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default())
        wpts = [xf.Transform(p) for p in pts]
        # 変形前の形（モディファイアを一時的に切る）
        states = [(m, m.enabled) for m in node.modifiers]
        try:
            for m, _ in states:
                m.enabled = False
            mesh = rt.snapshotAsMesh(node)
        finally:
            for m, en in states:
                m.enabled = en
        nv = rt.getNumVerts(mesh)
        lo = [min(p[i] for p in wpts) for i in range(3)]
        hi = [max(p[i] for p in wpts) for i in range(3)]
        cell = max(max(hi[i] - lo[i] for i in range(3)), 1e-6) * 1e-5
        grid = {}
        for k, p in enumerate(wpts):
            grid.setdefault((round(p[0] / cell), round(p[1] / cell), round(p[2] / cell)), k)
        vmap = []
        for v in range(1, nv + 1):
            q = rt.getVert(mesh, v)
            key = (round(q.x / cell), round(q.y / cell), round(q.z / cell))
            k = grid.get(key, -1)
            if k < 0:
                for d in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
                    k = grid.get((key[0] + d[0], key[1] + d[1], key[2] + d[2]), -1)
                    if k >= 0:
                        break
            vmap.append(k)
        rt.delete(mesh)
        if sum(1 for k in vmap if k < 0) > nv * 0.01:
            core.log("%s: 頂点を対応付けられないのでウェイトは Max の読み込みのままです" % node.name)
            continue
        most = max((sum(1 for j in range(n) if W[k * n + j] > 0) for k in range(len(pts))), default=1)
        # skinOps はモディファイアパネルを開かなくても動く（開くとボーン数に比例して数秒かかる）
        sk.bone_Limit = max(1, min(20, most))
        try:
            sk.enableDQ = False
        except Exception:
            pass
        nb = rt.skinOps.GetNumberBones(sk)
        counts, ids, ws = [], [], []
        for k in vmap:
            c = 0
            if k >= 0:
                for j in range(n):
                    w = W[k * n + j]
                    if w > 0 and I[k * n + j] < nb:
                        ids.append(int(I[k * n + j]) + 1)
                        ws.append(float(w))
                        c += 1
            counts.append(c)
        # 1 頂点ずつ Python から呼ぶと遅いので、MAXScript 側のループでまとめて入れる
        rt.disableSceneRedraw()
        try:
            _mxs_set_weights()(sk, counts, ids, ws)
        finally:
            rt.enableSceneRedraw()
        fixed += 1
    return fixed


def share_instances(new, groups):
    """ストックでまとめた同じ形のメッシュを、Max のインスタンス（オブジェクトの共有）に戻す"""
    t0 = time.time()
    by_path = {}
    for x in new:
        if rt.superClassOf(x) != rt.GeometryClass:
            continue
        names, p = [], x
        while p is not None:
            names.append(p.name)
            p = p.parent
        by_path.setdefault("/" + "/".join(reversed(names)), x)
    done = 0
    for g in groups:
        xs = [by_path[p] for p in g if p in by_path]
        if len(xs) < 2:
            continue
        src = xs[0]
        key = (rt.getNumVerts(src), rt.getNumFaces(src))
        for x in xs[1:]:
            if (rt.getNumVerts(x), rt.getNumFaces(x)) != key:
                continue
            m = x.material
            rt.instanceReplace(x, src)
            x.material = m
            done += 1
    if done:
        core.log("同じ形のメッシュをインスタンスにしました: %d 個（%.2fs）" % (done, time.time() - t0))
    return done


def _multi_materials(path, new):
    """
    Max の USD 読み込みは、面ごとのマテリアル（GeomSubset）の面 ID は付けるが、ノードにはマテリアルを 1 つしか付けない。
    USD の GeomSubset から、面 ID → マテリアルの Multi/Sub-Object を組んで付ける（サブマテリアルは同じ名前の
    読み込まれたマテリアルか仮のもの。あとで _apply_materials がストックのマテリアルに置き換える）
    """
    from pxr import Usd, UsdGeom, UsdShade
    from . import track
    st = Usd.Stage.Open(path)
    by_name = {}
    for prim in st.Traverse():
        if not prim.IsA(UsdGeom.Mesh):
            continue
        subs = []
        for ss in UsdGeom.Subset.GetAllGeomSubsets(UsdGeom.Imageable(prim)):
            if ss.GetElementTypeAttr().Get() != UsdGeom.Tokens.face:
                continue
            tg = UsdShade.MaterialBindingAPI(ss.GetPrim()).GetDirectBindingRel().GetTargets()
            idx = ss.GetIndicesAttr().Get()
            if tg and idx is not None and len(idx):
                subs.append((tg[0].name, [int(i) for i in idx]))
        if len(set(s[0] for s in subs)) > 1:
            by_name.setdefault(prim.GetName(), []).append((prim, subs))
    if not by_name:
        return 0
    scene_mats = {}
    for m in rt.sceneMaterials:
        scene_mats.setdefault(str(m.name), m)
    done = 0
    for n in new:
        if rt.superClassOf(n) != rt.GeometryClass:
            continue
        cands = []
        for k in track._valid_names(str(n.name)) | {usdkit.u_encode(str(n.name))}:
            cands += by_name.get(k, [])
        if not cands:
            continue
        if len(cands) > 1:
            # 同じ名前のメッシュがいくつかあるとき: 親の名前で絞る
            pn = str(n.parent.name) if n.parent is not None else None
            c2 = [c for c in cands if pn and c[0].GetParent() and c[0].GetParent().GetName() in track._valid_names(pn)]
            cands = c2 or cands
        prim, subs = cands[0]
        poly = str(rt.classOf(n)) == "Editable_Poly"
        nf = int(rt.polyop.getNumFaces(n)) if poly else -1
        ids = {}
        for i, (mname, faces) in enumerate(subs):
            mid = None
            if poly and faces[0] < nf:
                mid = int(rt.polyop.getFaceMatID(n, faces[0] + 1))
            if mid is None or mid in ids:
                mid = i + 1
                if poly:
                    rt.polyop.setFaceMatID(n, rt.execute("#{%s}" % ",".join(str(f + 1) for f in faces if f < nf)), mid)
            ids[mid] = mname
        mm = rt.Multimaterial(numsubs=len(ids))
        mm.name = mx_str(usdkit.u_decode(prim.GetName()) + "_multi")
        for k, mid in enumerate(sorted(ids)):
            mm.materialIDList[k] = mid
            nm = ids[mid]
            dec = usdkit.u_decode(nm)
            sub = scene_mats.get(nm) or scene_mats.get(dec)
            if sub is None:
                sub = rt.PhysicalMaterial()
                sub.name = mx_str(dec)
                scene_mats[nm] = sub
            mm.materialList[k] = sub
            try:
                mm.names[k] = mx_str(dec)
            except Exception:
                pass
        n.material = mm
        done += 1
    return done


def import_usd(path, mats, o):
    global _LAST_PASTE
    if o.get("animation"):
        try:
            _BEFORE_ANIM[0] = bool(rt.execute("(for x in objects where x.isAnimated collect x).count") > 0)
        except Exception:
            _BEFORE_ANIM[0] = True
    before = set(rt.getHandleByAnim(x) for x in rt.objects)
    names = set(x.name for x in rt.objects)
    io = rt.USDImporter.CreateOptions()
    io.UseProgressBar = False
    if not rt.USDImporter.ImportFile(path, importOptions=io):
        raise RuntimeError("USDImporter.ImportFile が失敗しました")
    new = [x for x in rt.objects if rt.getHandleByAnim(x) not in before]
    if not core.opt("include_hidden"):
        # Max の USD 読み込みは、読み込み対象から外した（非表示の）プリムも非表示のノードとして作るので消す
        gone = [x for x in new if x.isHidden]
        if gone and len(gone) < len(new):
            rt.delete(gone)
            new = [x for x in rt.objects if rt.getHandleByAnim(x) not in before]
    if core.opt("rig"):
        try:
            _fix_skin_weights(path, new)
        except Exception as e:
            core.log("スキンウェイトの補正をスキップ: %s" % e)
    # マテリアル置き場（Scope）が空のヘルパーとして読み込まれるので消す
    junk = [x for x in new if x.name.lower() in ("mtl", "_materials", "materials", "looks")
            and len(list(x.children)) == 0 and rt.superClassOf(x) == rt.helper]
    if junk:
        hs = set(rt.getHandleByAnim(x) for x in junk)
        new = [x for x in new if rt.getHandleByAnim(x) not in hs]
        rt.delete(junk)
    try:
        n_mm = _multi_materials(path, new)
        if n_mm:
            core.log("面ごとに複数のマテリアルを持つメッシュに Multi/Sub-Object を付けました: %d 個" % n_mm)
    except Exception as e:
        core.log("面ごとのマテリアルを付けられません（1 つのマテリアルのままです）: %s" % e)
    if mats:
        _apply_materials(new, mats, o.get("material_target"))
    if o.get("instance_groups"):
        try:
            share_instances(new, o["instance_groups"])
        except Exception as e:
            core.log("インスタンスにできませんでした: %s" % e)
    layer, prefix = None, ""
    if o.get("namespace"):
        ns = core.sanitize(o["namespace"])
        prefix = ns + "_"
        layer = rt.LayerManager.getLayerFromName(ns) or rt.LayerManager.newLayerFromName(ns)
    for x in new:
        # Unity / Blender 4.x のストックは全角の名前を「__U7ACB」の形で書く。Max では元の文字に戻す
        # （戻さないと、重なったときの uniqueName が末尾の 16 進を数として増やし、別の文字になる）。
        # 絵文字など BMP の外の文字も、mx_str で渡せば切れずに付く
        nm = usdkit.u_decode(x.name) if "__U" in x.name else x.name
        if nm != x.name:
            try:
                x.name = mx_str(nm)
            except Exception:
                pass
    for x in new:
        nm = prefix + x.name
        if nm in names:
            nm = rt.uniqueName(mx_str(nm))
        if nm != x.name:
            x.name = mx_str(nm)
        names.add(nm)
        if layer is not None:
            layer.addNode(x)
    if new:
        rt.select(new)
    _LAST_PASTE = [rt.getHandleByAnim(x) for x in new]
    rt.redrawViews()
    return [x.name for x in new if x.parent is None]


# --------------------------------------------------------------------------------------
# 動きだけ貼る: 動きのストックを、選んだキャラ（ボーン・モーファー・ノード）に名前で付ける
# --------------------------------------------------------------------------------------
def _m3(m):
    return rt.Matrix3(rt.Point3(*m[0][:3]), rt.Point3(*m[1][:3]), rt.Point3(*m[2][:3]), rt.Point3(*m[3][:3]))


def apply_animation(data, o):
    sel, nodes = _selected_nodes()
    base = lambda n: re.sub(r"\.\d{3}$", "", n)
    by_name = {}
    for n in nodes:
        by_name.setdefault(n.name, n)
        by_name.setdefault(usdkit.nkey(n.name), n)
    fps = float(rt.frameRate)
    tcps = float(data.get("tcps") or 24.0)
    frames = [t / tcps * fps for t in data["times"]]
    rep = {"joints": 0, "shapes": 0, "xforms": 0, "missing": []}
    tops = [n for n in sel if n.parent is None or n.parent not in sel]
    _BEFORE_ANIM[0] = True
    with pymxs.undo(True, "Stock Paste USD: 動き"):
        # オブジェクトの動き（キャラ全体の移動など）
        for X in data.get("xforms", []):
            node = by_name.get(X["name"]) or by_name.get(usdkit.nkey(X["name"]))
            if node is None and X.get("is_root") and len(tops) == 1:
                node = tops[0]
            if node is None:
                rep["missing"].append(X["name"])
                continue
            for f, m in zip(frames, X["local"]):
                with pymxs.animate(True), pymxs.attime(f):
                    node.transform = _m3(m) * (node.parent.transform if node.parent is not None else rt.Matrix3(1))
            rep["xforms"] += 1
        for S in data.get("skeletons", []):
            n = len(S["joints"])
            found = {i: by_name.get(nm) for i, nm in enumerate(S["joints"]) if by_name.get(nm) is not None}
            for i, nm in enumerate(S["joints"]):
                if i not in found:
                    rep["missing"].append(nm)
            if not found:
                continue
            roots = [i for i in found if S["parents"][i] < 0 or S["parents"][i] not in found]
            # スケルトンの基準: ルートボーンの親ノード（無ければワールド）。今（動きを付ける前）の姿勢をバインド時とみなす
            ref = found[roots[0]].parent
            R0 = ref.transform if ref is not None else rt.Matrix3(1)
            R0i = rt.inverse(R0)
            bind = [_m3(m) for m in S["bind"]] if len(S["bind"]) == n else None
            corr = {i: (found[i].transform * R0i * rt.inverse(bind[i])) if bind else rt.Matrix3(1) for i in found}
            for k, f in enumerate(frames):
                with pymxs.attime(f):
                    R = ref.transform if ref is not None else rt.Matrix3(1)
                A = [None] * n
                for i in range(n):
                    L = _m3(S["local"][k][i])
                    p = S["parents"][i]
                    A[i] = (L * A[p]) if p >= 0 else L
                with pymxs.animate(True), pymxs.attime(f):
                    for i in sorted(found):              # 親が先
                        found[i].transform = corr[i] * A[i] * R
            rep["joints"] += len(found)
            if S.get("shapes") and S.get("weights"):
                chans = {}
                for node in nodes:
                    for mod in node.modifiers:
                        if str(rt.classOf(mod)) == "Morpher":
                            for ci in range(1, 101):
                                try:
                                    if not rt.WM3_MC_HasData(mod, ci):
                                        continue
                                    chans.setdefault(usdkit.nkey(str(rt.WM3_MC_GetName(mod, ci))), []).append((mod, ci))
                                except Exception:
                                    break
                for si, sname in enumerate(S["shapes"]):
                    hits = chans.get(usdkit.nkey(sname))
                    if not hits:
                        k_ = usdkit.nkey(sname)
                        cand = sorted((t for t in chans if t and k_.endswith(t)), key=len, reverse=True)
                        hits = chans.get(cand[0]) if cand else None
                    if not hits:
                        rep["missing"].append(sname)
                        continue
                    for f, w in zip(frames, S["weights"]):
                        with pymxs.animate(True), pymxs.attime(f):
                            for mod, ci in hits:
                                rt.WM3_MC_SetValue(mod, ci, float(w[si]) * 100.0)
                    rep["shapes"] += 1
    rt.redrawViews()
    return rep


def undo_last_paste():
    """3ds Max の USD 読み込みは Ctrl+Z の対象にならないため、その代わり"""
    global _LAST_PASTE
    nodes = [rt.getAnimByHandle(h) for h in _LAST_PASTE]
    nodes = [n for n in nodes if n is not None and rt.isValidNode(n)]
    if not nodes:
        core.notify("取り消せるペーストがありません")
        return
    with pymxs.undo(True, "Stock Paste USD: 取り消し"):
        rt.delete(nodes)
    _LAST_PASTE = []
    rt.redrawViews()
    core.notify("最後のペースト（%d ノード）を取り消しました" % len(nodes))


# --------------------------------------------------------------------------------------
# 起動
# --------------------------------------------------------------------------------------
def show_window():
    from . import ui
    return ui.show_window()


def startup():
    try:
        rt.callbacks.removeScripts(id=rt.name("stockPasteUSD"))
        rt.callbacks.addScript(rt.name("preSystemShutdown"),
                               'python.Execute "import stock_paste_usd.core as c; c.shutdown()"',
                               id=rt.name("stockPasteUSD"))
    except Exception:
        pass
    core.init(__import__(__name__, fromlist=["x"]))
