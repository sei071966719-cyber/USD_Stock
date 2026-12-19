# -*- coding: utf-8 -*-
"""3ds Max アダプタ"""
from __future__ import annotations

import contextlib
import json
import os
import re
import time
import traceback as _traceback

import pymxs
from pymxs import runtime as rt

from . import core, usdkit
from .matlang import dict_std, schema as matlang

NAME = "max"
MATERIAL_TARGETS = ["auto", "ai_standard_surface", "PhysicalMaterial", "OpenPBR_Material", "VRayMtl"]
# UDIM の読み込み方: single = 1 ノード（ai_image / OSL など） / multitile = タイルごとの Bitmap（ビューポートに表示される）
UDIM_MODES = [("single", "UDIM: Single Map"), ("multitile", "UDIM: Per Tile")]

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
    # v4 で追加（v3.x では落ちていた。Maya の aiStandardSurface と同じ項目にそろえる）
    "diffuse_roughness": ("diffuse_roughness", "diffuse_roughness_shader"),
    "transmission_color": ("transmission_color", "transmission_color_shader"),
    "coat_color": ("coat_color", "coat_color_shader"),
    "sheen_weight": ("sheen", "sheen_shader"), "sheen_color": ("sheen_color", "sheen_color_shader"),
    "sheen_roughness": ("sheen_roughness", "sheen_roughness_shader"),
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

_CTRL_MS = r'''
fn spuCtrlSpline nm pts closed col = (
  local s = splineShape name:nm
  addNewSpline s
  for p in pts do addKnot s 1 #corner #line p
  if closed then close s 1
  updateShape s
  s.wirecolor = col
  s.render_renderable = false
  s
)
-- ボーンの動きをシェイプに移し、ボーンをその子にする（シェイプを回すとボーンが回る。ボーンのワールドの動きは同じ）
fn spuCtrlTakeOver s b = (
  with animate off (
    s.parent = b.parent
    s.transform = b.transform
    s.controller = copy b.controller
    b.parent = s
    -- 新しいコントローラーを割り当てても Max はキーを引き継ぐので、キーを消してから原点に置く
    deleteKeys b.controller #allKeys
    b.transform = s.transform
  )
  ok
)
'''


def apply_controls(data, new, o):
    """焼き込んだリグのコントローラー: Maya のカーブの形をスプラインにして、ボーンを動かすコントローラーにする。
    ボーンのキー（Transform のコントローラー）をスプラインへ移し、ボーンはスプラインの子（ローカルは原点）にする
    （スプラインを選んで回せばボーンが回る。ボーン・スキンのワールドの動きは変わらない）"""
    from . import controls as ctl
    rt.execute(_CTRL_MS)
    roots = [rt.getNodeByName(n) for n in new]
    nodes = []

    def walk(n):
        nodes.append(n)
        for c in n.children:
            walk(c)

    for r in roots:
        if r is not None:
            walk(r)
    skinned = [n for n in nodes if any(str(rt.classOf(m)) == "Skin" for m in n.modifiers)]
    bones = [n for n in nodes if str(rt.superClassOf(n)) == "helper" or str(rt.classOf(n)) == "BoneGeometry"]
    bind = {}
    for b in bones:
        for m in skinned:
            try:
                tm = rt.skinUtils.GetBoneBindTM(m, b)
            except Exception:
                tm = None
            if tm is not None:
                bind[b.name] = (b, tm)
                break
    # 対応を求めるのはスキンのバインドが取れたボーンだけ（ほかは今の姿勢で、バインドとは違う）
    rest = {n: (tm.row4.x, tm.row4.y, tm.row4.z) for n, (b, tm) in bind.items()}
    for b in bones:
        if b.name not in bind:
            # スキンに使われないボーン: 親のバインド × 今の親からの相対（キーの無いボーンはバインドと同じ）
            p = b.parent
            if p is not None and p.name in bind:
                bind[b.name] = (b, b.transform * rt.inverse(p.transform) * bind[p.name][1])
            else:
                bind[b.name] = (b, b.transform)
    m = ctl.space_map(data, rest)
    if m is None:
        core.log("コントローラー: ボーンの対応が取れません")
        return 0
    f, err, npts = m
    core.log("コントローラー: ストック → 3ds Max の空間（ボーン %d 本で合わせた誤差 %.4g）" % (npts, err))
    n_done = 0
    # 1 本のボーンを複数のコントローラーが動かす（IK と FK の手首など）ときは、1 つのスプラインにまとめる
    by_bone = {}
    for c in data["controls"]:
        bn = ctl.bone_for(c, list(bind))
        if bn is not None:
            by_bone.setdefault(bn, []).append(c)
    for bn, cs in by_bone.items():
        b, tm = bind[bn]
        inv = rt.inverse(tm)
        made = []
        for c in cs:
            col = tuple(int(round(v * 255)) for v in ctl.color(c))
            for crv in c["curves"]:
                pts = [rt.Point3(*f(p)) * inv for p in crv["poly"]]
                closed = bool(crv.get("periodic"))
                if closed and len(pts) > 1 and rt.distance(pts[0], pts[-1]) < 1e-6:
                    pts = pts[:-1]
                made.append(rt.spuCtrlSpline(mx_str(cs[0]["name"]), pts, closed, rt.color(*col)))
        if not made:
            continue
        s = made[0]
        for extra in made[1:]:               # カーブが複数: 1 つのスプラインにまとめる
            rt.addAndWeld(s, extra, -1.0)
        # スプラインの点はボーンのバインドの空間 → スプラインを置いてからボーンの動きを移す
        rt.spuCtrlTakeOver(s, b)
        n_done += len(cs)
    return n_done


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
                if abs(float(co.W_Angle)) > 1e-6:
                    T["rot"] = float(co.W_Angle)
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


# --------------------------------------------------------------------------------------
# ノード層（共通言語 v2 graph）: Max のマップ ↔ 語彙
#   辞書: RGB_Multiply = multiply / Mix = mix / Output（反転だけ）= invert / CompositeTexturemap = spu:layer
#   それ以外（Color Correction・Gradient Ramp・Noise など）は spu:bake にして、ストック時に renderMap で焼く
#   （renderMap は作業色空間のリニア値の EXR を書く。2026-12-16 実測: sRGB の画像 → ACEScg のリニア値と平均 0.010 の差）
# --------------------------------------------------------------------------------------
# Composite の blendMode の番号（2026-12-16 実測: 下 (0.6,0.4,0.2)・上 (0.5,0.25,0.8) を重ねた結果。
#   _test\matrix\material_v2_graph.md）。25 以上は Max が落ちる（範囲外）
_COMP_MODE = {0: "over", 2: "add", 3: "subtract", 4: "darken", 5: "multiply", 8: "lighten", 9: "screen", 19: "difference"}
_COMP_MODE_W = {v: k for k, v in _COMP_MODE.items()}
_IMAGE_CLASSES = ("Bitmaptexture", "MultiTile", "ai_image", "MultiOutputChannelTexmapToTexmap", "OSLMap", "VRayBitmap",
                  "CoronaBitmap")


def _out_plain(tm):
    """Output 系の設定が「そのまま」か（反転だけは許す）"""
    o = _get(tm, "output")
    if o is None:
        return True
    try:
        return (abs(float(o.RGB_Level) - 1.0) < 1e-6 and abs(float(o.RGB_Offset)) < 1e-6
                and abs(float(o.Output_Amount) - 1.0) < 1e-6 and not bool(_get(o, "useRGBcurve", False)))
    except Exception:
        return True


def _max_color_or_map(tm, mp, en, col):
    m = _get(tm, mp)
    if m is not None and _get(tm, en, True):
        return _max_graph(m)
    c = _color(_get(tm, col))
    return c if c is not None else 0.0


def _max_graph(tm, depth=0):
    """マップ → 語彙の木"""
    if tm is None:
        return None
    if depth > 16:
        return {"type": "spu:bake", "source": "max:深すぎる"}
    c = _cls(tm)
    if c in _IMAGE_CLASSES:
        T = _trace(tm)
        return {"type": "image", "tex": T} if T else {"type": "spu:bake", "source": "max:" + c}
    if c == "Output":
        if not _out_plain(tm):
            return {"type": "spu:bake", "source": "max:Output"}
        g = _max_graph(_get(tm, "map1"), depth + 1)
        try:
            if tm.output.invert:
                g = {"type": "invert", "in": g}
        except Exception:
            pass
        return g
    if c == "RGB_Multiply" and _out_plain(tm):
        return {"type": "multiply", "in1": _max_color_or_map(tm, "map1", "map1Enabled", "color1"),
                "in2": _max_color_or_map(tm, "map2", "map2Enabled", "color2")}
    if c == "Mix" and _out_plain(tm) and not _get(tm, "useCurve", False):
        mk = _get(tm, "Mask")
        mix = _max_graph(mk, depth + 1) if (mk is not None and _get(tm, "maskEnabled", True)) else \
            float(_get(tm, "mixAmount", 0.0)) / 100.0
        return {"type": "mix", "bg": _max_color_or_map(tm, "map1", "map1Enabled", "color1"),
                "fg": _max_color_or_map(tm, "map2", "map2Enabled", "color2"), "mix": mix}
    if c == "CompositeTexturemap":
        maps = list(_get(tm, "mapList") or [])
        modes = list(_get(tm, "blendMode") or [])
        ops = list(_get(tm, "opacity") or [])
        masks = list(_get(tm, "Mask") or [])
        ens = list(_get(tm, "mapEnabled") or [])
        mens = list(_get(tm, "maskEnabled") or [])
        layers = []
        for i, mp in enumerate(maps):
            if mp is None or (i < len(ens) and not ens[i]):
                continue
            mode = _COMP_MODE.get(int(modes[i]) if i < len(modes) else 0)
            if mode is None:
                return {"type": "spu:bake", "source": "max:Composite(%s)" % (modes[i] if i < len(modes) else "?")}
            a = float(ops[i]) / 100.0 if i < len(ops) else 1.0
            mk = masks[i] if i < len(masks) else None
            if mk is not None and (i >= len(mens) or mens[i]):
                mg = _max_graph(mk, depth + 1)
                a = mg if a == 1.0 else {"type": "multiply", "in1": mg, "in2": a}
            layers.append({"in": _max_graph(mp, depth + 1), "alpha": a, "mode": mode})
        return {"type": "spu:layer", "layers": layers}
    return {"type": "spu:bake", "source": "max:" + c}


def _bake_map(tm, name):
    """マップを UV 空間で 1 枚に焼く（renderMap → EXR。作業色空間のリニア値）"""
    d = os.path.join(core.temp_dir(), "bake")
    os.makedirs(d, exist_ok=True)
    path = os.path.join(d, "%s_%d.exr" % (core.sanitize(name), int(time.time() * 1000) % 100000000))
    try:
        bm = rt.renderMap(tm, size=rt.point2(1024, 1024), fileName=path, filter=True, display=False)
        rt.save(bm)
        rt.close(bm)
    except Exception as e:
        core.log("焼けません %s: %s" % (name, e))
        return None
    return {"file": path.replace("\\", "/"), "cs": working_space(), "ch": "rgb", "baked": True} \
        if os.path.isfile(path) else None


def _graph_for(m, tm, key, is_color, P):
    from .matlang import graph as G
    try:
        g = G.simplify(_max_graph(tm))
    except Exception as e:
        core.log("マップを読めません %s.%s: %s" % (m.name, key, e))
        return
    if not G.is_node(g) or G.is_trivial(g):
        return
    P["node"] = g
    T = _bake_map(tm, "%s_%s" % (m.name, key))
    if T:
        if not is_color:
            T["ch"] = "r"
        P["tex"] = T
        if G.has_untranslatable(g):
            core.log("訳せないマップ（%s）を焼きました: %s.%s" % (", ".join(sorted(set(
                x.get("source", "") for x in G.walk(g) if x["type"] == "spu:bake"))), m.name, key))
    elif G.has_untranslatable(g):
        core.notify("訳せないマップを焼けませんでした（ほかのツールでは近い値になります）: %s.%s" % (m.name, key), error=True)


_GRAPH_APPDATA = 7319       # 焼いた画像のマップに付ける「元のノード層」（JSON）の AppData 番号


def _tag_graph(tm, g):
    try:
        rt.setAppData(tm, _GRAPH_APPDATA, json.dumps(g, ensure_ascii=False))
    except Exception:
        pass


def _tagged_graph(tm):
    try:
        s = rt.getAppData(tm, _GRAPH_APPDATA)
        return json.loads(s) if s else None
    except Exception:
        return None


def _graph_untranslatable(g):
    from .matlang import graph as G
    return G.has_untranslatable(g)


class _MaxGraph(object):
    """語彙の木 → Max のマップ。組めないものは LookupError（焼いた画像のまま）"""

    def __init__(self, builder):
        self.b = builder

    @staticmethod
    def _col(v):
        v = [float(x) for x in v][:3] if isinstance(v, (list, tuple)) else [float(v)] * 3
        return rt.Color(v[0] * 255.0, v[1] * 255.0, v[2] * 255.0)

    def _slot(self, tm, mp, col, x):
        y = self.build(x)
        if isinstance(y, (int, float, list, tuple)):
            setattr(tm, col, self._col(y))
        elif y is not None:
            setattr(tm, mp, y)

    def build(self, g):
        from .matlang import graph as G
        if not G.is_node(g):
            return g
        if g.get("space") and g["space"] != working_space():
            raise LookupError("色空間 %s" % g["space"])
        t = g["type"]
        if t == "constant":
            return g.get("value", 0.0)
        if t == "image":
            T = g["tex"]
            if (T.get("ch") or "rgb") not in ("rgb", "a"):
                raise LookupError("チャンネル %s" % T.get("ch"))
            return self.b.texmap(T, data=(T.get("cs") or "") == "raw")
        if t == "invert":
            x = self.build(g.get("in", 0.0))
            if isinstance(x, (int, float, list, tuple)) or g.get("amount", 1.0) != 1.0:
                raise LookupError("invert")
            return self.b._invert(x)
        if t == "multiply":
            tm = rt.RGB_Multiply()
            self._slot(tm, "map1", "color1", g.get("in1", 0.0))
            self._slot(tm, "map2", "color2", g.get("in2", 1.0))
            return tm
        if t == "mix":
            tm = rt.Mix()
            self._slot(tm, "map1", "color1", g.get("bg", 0.0))
            self._slot(tm, "map2", "color2", g.get("fg", 0.0))
            mx = self.build(g.get("mix", 0.0))
            if isinstance(mx, (int, float)):
                tm.mixAmount = float(mx) * 100.0
            elif isinstance(mx, (list, tuple)):
                tm.mixAmount = float(mx[0]) * 100.0
            else:
                tm.Mask = mx
            return tm
        if t == "spu:layer":
            maps, modes, ops, masks = [], [], [], []
            for L in g.get("layers") or []:
                mode = _COMP_MODE_W.get(L.get("mode", "over"))
                if mode is None:
                    raise LookupError("重ね方 %s" % L.get("mode"))
                x = self.build(L.get("in", 0.0))
                if isinstance(x, (int, float, list, tuple)):
                    c = rt.RGB_Multiply()
                    c.color1, c.color2 = self._col(x), rt.Color(255, 255, 255)
                    x = c
                a = self.build(L.get("alpha", 1.0))
                maps.append(x)
                modes.append(mode)
                if isinstance(a, (int, float, list, tuple)):
                    ops.append(float(a[0] if isinstance(a, (list, tuple)) else a) * 100.0)
                    masks.append(None)
                else:
                    ops.append(100.0)
                    masks.append(a)
            tm = rt.CompositeTexturemap()
            tm.mapList = maps
            tm.blendMode = modes
            tm.opacity = ops
            if any(k is not None for k in masks):
                tm.Mask = masks
            return tm
        raise LookupError(t)


# --------------------------------------------------------------------------------------
# 共通言語 v2 の、v1 の 19 項目に無いパラメータ
#   OpenPBR_Material（Max 2026）: v2 と同じ名前、マップは <名前>_map。長さはシーン単位、薄膜は µm（OpenPBR）
#   ai_standard_surface: Standard Surface の名前（matlang.dict_std。IOR は小文字 coat_ior / thin_film_ior）、マップは <名前>_shader
#   PhysicalMaterial: 定義（sss_depth など）が違うため v4.0 では扱わない（OpenPBR_Material で組むようにする: _target_for）
# --------------------------------------------------------------------------------------
def _opbr_nits_per_unit():
    """OpenPBR_Material の emission_luminance で「画素値 1.0」になる nits。
    Arnold では 477.7（実測 2026-12-16、matlang.units.MAX_OPENPBR_ARNOLD_NITS_PER_UNIT）。
    ほかのレンダラーは未測定なので OpenPBR の基準（1000）のまま"""
    try:
        if "arnold" in str(rt.classOf(rt.renderers.current)).lower():
            return matlang.units.MAX_OPENPBR_ARNOLD_NITS_PER_UNIT
    except Exception:
        pass
    return matlang.units.DISPLAY_NITS_PER_UNIT


def _v2_only_names():
    return [n for n in matlang.NAMES if n not in matlang.V2_RENAME and n not in matlang.V1_NAMES]


def _aiss_prop(std_name):
    return std_name.lower()


def _read_prop(m, prop, kind, mprop):
    v = _get(m, prop)
    if v is None:
        return None
    if kind == "c":
        v = _color(v)
        if v is None:
            return None
    elif kind == "b":
        v = bool(v)
    else:
        try:
            v = float(v)
        except Exception:
            return None
    T = None
    tm = _get(m, mprop) if mprop else None
    if tm is not None and kind != "b":
        T = _trace(tm)
        if T and kind != "c":
            T.setdefault("ch", "r")
    return v, T


def _extract_v2_extra(m, c):
    mpu = up_and_mpu()[1]
    if c == "OpenPBR_Material":
        out = {}
        for n in _v2_only_names():
            r = _read_prop(m, n, matlang.KIND[n], n + "_map")
            if r is None:
                continue
            v, T = r
            if n in matlang.units.LENGTH_PARAMS:
                v = matlang.units.to_canonical_length(v, mpu)
            out[n] = dict({"value": v}, **({"tex": T} if T else {}))
        return out
    if c == "ai_standard_surface":
        kinds = {s: matlang.KIND[v2] for v2, s, _ in dict_std.STD_EXTRA}
        return dict_std.read_std(lambda s: _read_prop(m, _aiss_prop(s), kinds[s], _aiss_prop(s) + "_shader"), mpu)
    return {}


def _uses_v2_only(cm):
    """v1 の 19 項目に無いローブ（SSS・薄膜・異方性・透過の深さ）を使っているか"""
    ex = matlang.extras(cm)
    for w in ("subsurface_weight", "thin_film_weight", "specular_roughness_anisotropy", "transmission_depth",
              "coat_roughness_anisotropy"):
        P = ex.get(w) or {}
        if P.get("tex") or float(P.get("value") or 0.0) > 0:
            return True
    return False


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
                            val = val * (float(lum) / _opbr_nits_per_unit() if lum is not None else 1.0)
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
            if _cls(tm) not in _IMAGE_CLASSES:
                _graph_for(m, tm, key, is_color, P)        # 加工つき: ノード層＋焼いた画像
            elif T and _tagged_graph(tm):
                P["node"] = _tagged_graph(tm)               # 組めずに焼いた画像を使っていたもの: 元の木を受け渡す
                T["baked"] = True
        if P:
            cm[key] = P
    try:
        cm.update(_extract_v2_extra(m, c))
    except Exception as e:
        core.log("共通言語 v2 の追加パラメータを読めません %s: %s" % (m.name, e))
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
    # 0 も値として使う（`or` で 1 に戻すと、強さ 0 で切ったバンプ・法線が復活する。外部レビュー 2026-12-17 No.8 で再現）
    if c == "ai_bump2d":
        v = _get(bm, "bump_height", None)
        amount = 1.0 if v is None else float(v)
    if c in ("Normal_Bump", "VRayNormalMap", "ai_normal_map", "RS_Normal_Map") or (force_normal and c != "ai_bump2d"):
        T["ch"] = "rgb"
        st = next((v for v in (_get(bm, "mult_spin", None), _get(bm, "normal_map_multiplier", None),
                               _get(bm, "strength", None)) if v is not None), 1.0)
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
    out = {"focal": f_, "hap": hap, "vap": vap, "hoff": hoff, "voff": voff, "near": near * mpu, "far": far * mpu}
    if _is_ortho(c):
        # 正投影（標準カメラ）: 見える幅 = 2 × ターゲット距離 × tan(FOV/2)（システム単位）→ ワールドの mm（track の約束）
        # Free カメラはノードの targetDistance が undefined（実測 Max 2026）。baseObject なら Free / Target 両方で読める
        w_m = 2.0 * float(c.baseObject.targetDistance) * math.tan(math.radians(float(c.fov)) / 2.0) * mpu
        aspect = res[0] * pa / float(res[1] or 1)
        out.update(hap=w_m * 1000.0, vap=w_m / aspect * 1000.0, hoff=0.0, voff=0.0)
    return out


def _is_ortho(c):
    try:
        return str(rt.classOf(c)) != "Physical" and bool(c.orthoProjection)
    except Exception:
        return False


def _write_track(path, o, nodes, cams, locs):
    """
    3D トラッキング: カメラと Point / Dummy を、毎フレームのワールドの値で USD に書く（Nuke の Camera・Axis、
    ほかのツールのカメラ・ロケーターになる）。Max の USD 書き出しのカメラは使わない（レンズシフトなどが入らないため）
    """
    from . import track
    res = [int(rt.renderWidth), int(rt.renderHeight)]
    pa = float(rt.renderPixelAspect or 1.0)
    from pxr import Usd
    # 値は Max のシステム単位 → メートル（mpu0）で渡す。Max の USD 書き出しは単位を変換してジオメトリを書くので、
    # ステージの単位に合わせる変換は track.write_track がする
    up, mpu0 = up_and_mpu()
    create = None
    if os.path.isfile(path) and os.path.getsize(path) > 0:
        try:
            Usd.Stage.Open(path)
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
                      "samples": [], "res": res, "pa": pa, "node": n,
                      "ortho": rt.superClassOf(n) == rt.camera and _is_ortho(n)})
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


def _uniquify_instances(nodes, out=None, failed=None):
    """書き出すノードのうち、ほかの書き出すノードとインスタンス（オブジェクトの共有）になっているものを個別にする。
    out: [(個別にしたノード, 元のインスタンス相手)] に、個別にしたその場で足す（途中で止まっても、戻すべきものが残る）。
    failed: 個別にできなかったノードの名前を足す。参照（モディファイヤが別）のものは触らない"""
    out = [] if out is None else out
    failed = [] if failed is None else failed
    try:
        get = rt.execute("fn _spGetInst n = (local a = #(); InstanceMgr.GetInstances n &a; a)")
        uniq = rt.execute("fn _spUnique n = (InstanceMgr.MakeObjectsUnique #(n) #individual)")
    except Exception as e:
        core.log("インスタンスを調べられません: %s" % e)
        failed.append("（インスタンスを調べられない）")
        return out
    in_list = set(rt.getHandleByAnim(n) for n in nodes)
    done = set()
    for n in nodes:
        h = rt.getHandleByAnim(n)
        if h in done or rt.superClassOf(n) != rt.GeometryClass:
            continue
        try:
            insts = list(get(n))
        except Exception as e:
            # 調べられないものも、ストックの警告に出す（2026-12-19 自動レビュー 2153 No.3: 黙って飛ばしていた）
            core.log("インスタンスを調べられません %s: %s" % (n.name, e))
            failed.append("%s（インスタンスを調べられない）" % n.name)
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
            except Exception as e:
                core.log("インスタンスを個別にできません %s: %s" % (x.name, e))
                failed.append(str(x.name))
        done.update(rt.getHandleByAnim(x) for x in insts)
    if out:
        core.log("インスタンスを書き出し用に一時的に個別にしました: %d 個（書き出し後に戻します）" % len(out))
    return out


def _restore_instances(pairs):
    """個別にしたノードをインスタンスに戻す。戻せなかったノードの名前の一覧を返す（シーンの中で個別のまま残る）"""
    bad = []
    for x, keeper in pairs:
        try:
            m = x.material
            rt.instanceReplace(x, keeper)
            x.material = m
        except Exception as e:
            try:
                nm = str(x.name)
            except Exception:
                nm = "?"
            core.log("インスタンスに戻せません %s: %s" % (nm, e))
            bad.append(nm)
    return bad


def _names_short(names, n=6):
    names = list(names)
    return ", ".join(names[:n]) + (" ほか %d 個" % (len(names) - n) if len(names) > n else "")


# --------------------------------------------------------------------------------------
# ライト（ストック: Arnold_Light・測光ライト・Sun Positioner・V-Ray のライト → 共通の形。ペースト: その逆）
# MAXtoA の実測（_test/lights/calib_max*.py。cm と m のシーン、白い床の画素 = E/π）:
#   Arnold_Light の shapeType: 0 点 / 1 平行 / 2 スポット / 3 クアッド / 4 円 / 5 円柱 / 6 Skydome / 7 IES / 8 メッシュ
#   クアッドの一辺 = quadX / 2（quadX=200 の光が 1 m 四方と同じ明るさ。円の半径は lightRadius どおり）
#   強さは Maya の Arnold と同じ（長さはシステム単位）。Skydome はノードの軸がそのまま UsdLux の Dome の軸
#   測光ライト: intensity はいつも cd。点・スポット・球・円 J = cd / 478（W/sr 相当・m）、四角 J = cd / (478π)、
#   配光（Web）J(最大) = cd × ファイルの最大 cd / (478 × 683)。単位（cm / m）に関係しない
# --------------------------------------------------------------------------------------
MAX_LM = 478.0               # MAXtoA が測光の cd を Arnold の値に直す係数（実測。物理の 683 lm/W とは違う）
_AI_SHAPE = {0: "point", 1: "distant", 2: "spot", 3: "quad", 4: "disk", 5: "cylinder", 6: "dome", 7: "ies", 8: "mesh"}
_CYL_PRE = [[0.0, -1.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]


def _is_light_node(n):
    try:
        return rt.superClassOf(n) == rt.light and str(rt.classOf(n)) not in ("Targetobject",)
    except Exception:
        return False


def _m_rows(M):
    rows = [M.row1, M.row2, M.row3, M.row4]
    W = [[float(r.x), float(r.y), float(r.z), 0.0] for r in rows]
    W[3][3] = 1.0
    return W


def _ortho(W, mpu):
    import math
    s = [math.sqrt(sum(W[i][j] ** 2 for j in range(3))) for i in range(3)]
    out = [list(r) for r in W]
    for i in range(3):
        for j in range(3):
            out[i][j] /= (s[i] or 1.0)
    for j in range(3):
        out[3][j] *= mpu
    return out, s


def _col(c):
    try:
        return [float(c.r) / 255.0, float(c.g) / 255.0, float(c.b) / 255.0]
    except Exception:
        return [1.0, 1.0, 1.0]


def _chain_of(n):
    chain, p = [], n
    while p is not None:
        chain.insert(0, str(p.name))
        p = p.parent
    return chain


def _jsonable(v):
    if isinstance(v, (bool, int, float, str)):
        return v
    try:
        if rt.classOf(v) == rt.Color:
            return {"color": [float(v.r), float(v.g), float(v.b)]}
        if rt.classOf(v) == rt.Point3:
            return {"p3": [float(v.x), float(v.y), float(v.z)]}
        if rt.classOf(v) == rt.Name:
            return {"name": str(v)}
    except Exception:
        pass
    return None


def _dump_light_props(n):
    props, files = {}, []
    for p in rt.getPropNames(n):
        k = str(p)
        try:
            v = rt.getProperty(n, p)
        except Exception:
            continue
        if k in ("texmap", "projectorMap", "shadowProjectorMap") and v is not None:
            f = _get(v, "filename") or _get(v, "fileName")
            if f:
                files.append({"node": None, "attr": k, "path": str(f).replace("\\", "/")})
            continue
        if k in ("webFile", "filename", "ies_file") and v:
            files.append({"node": None, "attr": k, "path": str(v).replace("\\", "/")})
            continue
        j = _jsonable(v)
        if j is not None:
            props[k] = j
    return props, files


def _light_anim(n):
    try:
        f = rt.execute("fn _spObjAnim n = (local r = n.isAnimated; for i = 1 to n.baseObject.numSubs do "
                       "(try (if n.baseObject[i].isAnimated do r = true) catch()); r)")
        return bool(f(n))
    except Exception:
        return False


def _sun_dir_rows(n):
    """Sun Positioner: 太陽の方向（方位角は北から東回り、北は +Y を north_direction_deg 回したもの）→ 行列の行（ローカル Z = 太陽の方向）"""
    import math
    az, al = math.radians(float(n.azimuth_deg)), math.radians(float(n.altitude_deg))
    nd = math.radians(float(_get(n, "north_direction_deg", 0.0) or 0.0))
    v = [math.sin(az) * math.cos(al), math.cos(az) * math.cos(al), math.sin(al)]
    c, s = math.cos(nd), math.sin(nd)
    v = [v[0] * c - v[1] * s, v[0] * s + v[1] * c, v[2]]
    z = v
    up = [0.0, 0.0, 1.0] if abs(z[2]) < 0.99 else [0.0, 1.0, 0.0]
    x = [up[1] * z[2] - up[2] * z[1], up[2] * z[0] - up[0] * z[2], up[0] * z[1] - up[1] * z[0]]
    k = math.sqrt(sum(a * a for a in x))
    x = [a / k for a in x]
    y = [z[1] * x[2] - z[2] * x[1], z[2] * x[0] - z[0] * x[2], z[0] * x[1] - z[1] * x[0]]
    return [x + [0.0], y + [0.0], z + [0.0], [0.0, 0.0, 0.0, 1.0]]


def _light_spec(n, frames, mpu):
    import math
    from . import lights
    cls = str(rt.classOf(n))
    name = str(n.name)
    sp = lights.new_spec(name, _chain_of(n), "sphere", source=cls)
    anim = bool(frames) and (_is_animated([n]) or _light_anim(n))
    ts = list(range(int(frames[0]), int(frames[1]) + 1)) if anim else [None]
    for t in ts:
        with pymxs.attime(t if t is not None else rt.sliderTime):
            W, s = _ortho(_m_rows(n.transform), mpu)
            g = lambda k, d=None: _get(n, k, d)
            photo = (cls.startswith("Free_") or cls.startswith("Target_")) and cls != "Targetobject"
            col = _col(g("rgbFilter")) if photo else _col(g("color") if cls != "Directionallight" and cls != "TargetDirectionallight" else g("rgb"))
            q = 1.0
            avg = (s[0] + s[1] + s[2]) / 3.0
            if cls == "Arnold_Light":
                st = _AI_SHAPE.get(int(g("shapeType", 3)), "quad")
                I, e, norm = float(g("intensity", 1.0)), float(g("exposure", 0.0)), bool(g("normalize", False))
                sp["exposure"] = e
                r = float(g("lightRadius", 0.0) or 0.0) * avg * mpu
                if st in ("point", "spot"):
                    sp.update(type="sphere", point=r <= 0, radius=r)
                    q = lights.arnold_to_q("point" if r <= 0 else "sphere", I, e, norm, mpu, radius_m=r)
                    if st == "spot":
                        ca = float(g("Cone_Angle", 60.0)) / 2.0
                        pa = float(g("penumbra_angle", 0.0))
                        sp["spot"] = {"angle": ca, "softness": max(0.0, min(1.0, pa / ca)) if ca > 0 else 0.0}
                elif st == "distant":
                    sp.update(type="distant", angle=float(g("angle", 0.5)))
                    q = I * 2.0 ** e
                elif st == "quad":
                    w, h = float(g("quadX", 24.0)) / 2.0 * s[0] * mpu, float(g("quadY", 24.0)) / 2.0 * s[1] * mpu
                    sp.update(type="rect", width=w, height=h)
                    q = lights.arnold_to_q("rect", I, e, norm, mpu, size_area_m2=w * h)
                elif st == "disk":
                    sp.update(type="disk", radius=r)
                    q = lights.arnold_to_q("disk", I, e, norm, mpu, size_area_m2=math.pi * r * r)
                elif st == "cylinder":
                    ln = float(g("height", 48.0)) * s[1] * mpu
                    sp.update(type="cylinder", radius=r, length=ln)
                    W = [W[1][:], [-v for v in W[0]], W[2][:], W[3][:]]
                    q = lights.arnold_to_q("cylinder", I, e, norm, mpu, size_area_m2=2 * math.pi * r * ln)
                elif st == "dome":
                    tm = g("texmap") if g("useTexmap", False) else None
                    f = (_get(tm, "filename") or _get(tm, "fileName")) if tm is not None else None
                    sp.update(type="dome", texture=str(f).replace("\\", "/") if f else None)
                    q = I * 2.0 ** e
                    if f:
                        col = [1.0, 1.0, 1.0]
                elif st == "ies":
                    f = str(g("filename", "") or "")
                    sp.update(type="sphere", point=True, radius=0.0,
                              ies={"file": f, "radius": float(g("photometricRadius", 0.0) or 0.0) * mpu})
                    q = lights.arnold_to_q("ies", I, e, True, mpu, ies_peak_cd=lights.ies_peak(f))
                elif st == "mesh":
                    mn = g("lightMesh")
                    a = 1.0
                    if mn is not None:
                        sp["mesh_chain"] = _chain_of(mn)
                        try:
                            a = float(rt.execute("fn _spArea n = (local m = snapshotAsMesh n; local a = 0.0; "
                                                 "for i = 1 to m.numfaces do a += meshop.getFaceArea m i; delete m; a)")(mn)) * mpu * mpu
                        except Exception:
                            a = 1.0
                    sp.update(type="mesh")
                    q = lights.arnold_to_q("mesh", I, e, norm, mpu, size_area_m2=a)
                sp["camera"] = float(g("camera", 1.0) or 0.0) > 0 and st in ("quad", "disk", "cylinder", "dome", "mesh")
                sp["shadow"] = bool(g("cast_shadows", True))
                sp["diffuse"], sp["specular"] = float(g("Diffuse", 1.0)), float(g("Specular", 1.0))
                # MAXtoA の色: useColor がオンなら color（Kelvin は無視される）、オフで useKelvin なら色温度。
                # 色温度は輝度 = 1 にそろえた色（UsdLux と同じ。実測 3000K = ACEScg で (1.36, 0.91, 0.35)）。filter は常に掛かる
                if g("useKelvin", False) and not g("useColor", True):
                    sp["temperature"] = float(g("kelvin", 6500.0))
                if not g("useColor", True):
                    col = [1.0, 1.0, 1.0]
                fc = _col(g("filter")) if g("filter") is not None else [1.0, 1.0, 1.0]
                col = [a * b for a, b in zip(col, fc)]
            elif cls in ("Directionallight", "TargetDirectionallight"):
                # 標準の平行光源（このツールが「測光」の貼り先で作るもの）: 倍率 = 照度 E
                sp.update(type="distant", angle=0.0)
                q = float(g("multiplier", 1.0))
                sp["camera"] = False
            elif photo:
                tp = str(g("type", "Free_Point")).replace("Target_", "Free_")
                cd = float(g("intensity", 1500.0))
                if g("useMultiplier", False):
                    cd *= float(g("multiplier", 100.0)) / 100.0
                dist = int(g("distribution", 0) or 0)
                J = cd / MAX_LM
                if tp == "Free_Rectangle":
                    w, h = float(g("light_length", 48.0)) * s[0] * mpu, float(g("light_Width", 24.0)) * s[1] * mpu
                    sp.update(type="rect", width=w, height=h)
                    q = cd / (MAX_LM * math.pi) / (w * h)
                elif tp == "Free_Disc":
                    r = float(g("light_Radius", 5.5)) * avg * mpu
                    sp.update(type="disk", radius=r)
                    q = J / (math.pi * r * r)
                elif tp == "Free_Sphere":
                    r = float(g("light_Radius", 5.5)) * avg * mpu
                    sp.update(type="sphere", radius=r, point=False)
                    q = J / (math.pi * r * r)
                elif tp in ("Free_Line", "Free_Cylinder"):
                    ln = float(g("light_length", 48.0)) * s[0] * mpu
                    r = float(g("light_Radius", 0.5) or 0.5) * avg * mpu if tp == "Free_Cylinder" else 0.005
                    sp.update(type="cylinder", radius=r, length=ln)
                    # 測光の線光源はローカル X が軸（UsdLux の円柱と同じ）
                    q = J / (2.0 * r * ln)
                else:
                    sp.update(type="sphere", point=True, radius=0.0)
                    q = J
                if dist == 3 and g("webFile"):
                    f = str(g("webFile"))
                    pk = lights.ies_peak(f) or lights.K_LM
                    sp.update(type="sphere", point=True, radius=0.0, ies={"file": f})
                    q = cd * pk / (MAX_LM * lights.K_LM)
                elif dist == 2:
                    sp["spot"] = lights.spot_from_maya(float(g("hotspot", 30.0)), (float(g("falloff", 60.0)) - float(g("hotspot", 30.0))) / 2.0)
                if g("useKelvin", False):
                    sp["temperature"] = float(g("kelvin", 3600.0))
                sp["shadow"] = bool(g("castShadows", True))
                sp["diffuse"] = 1.0 if g("affectDiffuse", True) else 0.0
                sp["specular"] = 1.0 if g("affectSpecular", True) else 0.0
                sp["camera"] = False
            elif cls in ("SunPositioner", "Sun_Positioner"):
                W = _sun_dir_rows(n)
                sp.update(type="distant", sun=True, angle=0.53)
                q = lights.SUN_E
                env = rt.environmentMap
                try:
                    if env is not None and "physical" in str(rt.classOf(env)).lower():
                        q *= float(_get(env, "global_intensity", 1.0)) * float(_get(env, "sun_intensity", 1.0))
                except Exception:
                    pass
                col = [1.0, 1.0, 1.0]
                sp["camera"] = False
            elif cls == "VRayLight":
                tp = int(g("type", 0))
                u = int(g("normalizeColor", 0) or 0)
                mult = float(g("multiplier", 30.0))
                two = bool(g("doubleSided", False))
                sp["two_sided"] = two
                if tp == 1:
                    tm = g("texmap") if g("texmap_on", False) else None
                    f = (_get(tm, "filename") or _get(tm, "fileName")) if tm is not None else None
                    sp.update(type="dome", texture=str(f).replace("\\", "/") if f else None)
                    q = mult
                elif tp == 2:
                    r = float(g("size0", 10.0)) * avg * mpu
                    sp.update(type="sphere", radius=r, point=False)
                    q = lights.vray_to_q(u, mult, 4 * math.pi * r * r)
                elif tp == 4:
                    r = float(g("size0", 10.0)) * s[0] * mpu
                    sp.update(type="disk", radius=r)
                    q = lights.vray_to_q(u, mult, math.pi * r * r, two)
                else:
                    w, h = 2 * float(g("size0", 10.0)) * s[0] * mpu, 2 * float(g("size1", 10.0)) * s[1] * mpu
                    sp.update(type="rect", width=w, height=h)
                    q = lights.vray_to_q(u, mult, w * h, two)
                sp["camera"] = not bool(g("invisible", False))
            elif cls == "VRaySun":
                sp.update(type="distant", sun=True, angle=0.53 * float(g("size_multiplier", 1.0) or 1.0))
                q = float(g("intensity_multiplier", 1.0)) * lights.SUN_E
                col = [1.0, 1.0, 1.0]
                sp["camera"] = not bool(g("invisible", False))
            elif cls == "VRayIES":
                f = str(g("ies_file", "") or "")
                pk = lights.ies_peak(f) or lights.K_LM
                sp.update(type="sphere", point=True, radius=0.0, ies={"file": f})
                q = float(g("multiplier", 1.0) or 1.0) * pk / lights.K_LM
            else:
                return None
            sp["samples"].append({"t": t, "world": W, "q": float(q), "color": col})
    sp["q"], sp["color"] = sp["samples"][0]["q"], sp["samples"][0]["color"]
    try:
        props, files = _dump_light_props(n)
        sp["native"] = {"app": "max", "type": cls, "props": props, "files": files}
    except Exception as e:
        core.log("ライトの元の設定を保存できません %s: %s" % (name, e))
    return sp


def _collect_lights(nodes, o):
    up, mpu = up_and_mpu()
    frames = None
    if o.get("animation"):
        frames = (int(rt.animationRange.start.frame), int(rt.animationRange.end.frame))
    out = []
    for n in nodes:
        if not _is_light_node(n):
            continue
        try:
            sp = _light_spec(n, frames, mpu)
            if sp:
                out.append(sp)
            else:
                core.log("このライトは渡せません: %s（%s）" % (n.name, rt.classOf(n)))
        except Exception as e:
            import traceback
            core.log("ライトを読み取れません %s: %s\n%s" % (n.name, e, traceback.format_exc()))
    return out


# ---- 貼り付け ----
def _light_target():
    if _vray_active() and _get(rt, "VRayLight") is not None:
        return "vray"
    if _arnold_active() and _get(rt, "Arnold_Light") is not None:
        return "arnold"
    return "photometric"


def _mat3(W):
    return rt.matrix3(rt.point3(*W[0][:3]), rt.point3(*W[1][:3]), rt.point3(*W[2][:3]), rt.point3(*W[3][:3]))


def _place(n, l, pre=None, scale=None):
    """USD のワールド行列（ステージ = システム単位）→ ノードの transform（ワールド）。動くものはキー"""
    from . import track
    smps = l["world"]
    anim = len(smps) > 1

    def M_of(W):
        if pre:
            W = track.mul(pre, W)
        if scale:
            W = [[W[i][j] * (scale[i] if i < 3 and j < 3 else 1.0) for j in range(4)] for i in range(4)]
        return _mat3(W)
    if anim:
        with pymxs.animate(True):
            for t, W in smps:
                with pymxs.attime(t):
                    n.transform = M_of(W)
    else:
        n.transform = M_of(smps[0][1])


def _key(n, prop, l, fn):
    if not l.get("q_samples"):
        return
    with pymxs.animate(True):
        for t, q in l["q_samples"]:
            with pymxs.attime(t):
                try:
                    rt.setProperty(n, prop, fn(q))
                except Exception:
                    pass


def _rgb(c):
    return rt.color(*[max(0.0, float(x)) * 255.0 for x in c[:3]])


def _setp(n, k, v):
    try:
        rt.setProperty(n, k, v)
        return True
    except Exception:
        return False


def _restore_light(l, name):
    nat = l["native"]
    c = _get(rt, nat.get("type") or "")
    if c is None:
        return None
    n = c(name=name)
    props = nat.get("props", {})

    def val(v):
        if isinstance(v, dict):
            if "color" in v:
                return rt.color(*v["color"])
            if "p3" in v:
                return rt.point3(*v["p3"])
            if "name" in v:
                return rt.name(v["name"])
        return v
    # 種類（shapeType / type / distribution）を先に入れる（変えると強さなどが初期値に戻ることがある）。全体は 2 回入れる
    for k in ("shapeType", "type", "distribution", "intensityType"):
        if k in props:
            _setp(n, k, val(props[k]))
    # ファイル（配光ファイルを入れると強さがファイルの値に変わる）→ 値（光束などの連動する値は入れない）→ 強さを最後に
    for f in nat.get("files") or []:
        p = f.get("resolved") or f.get("path") or ""
        if f["attr"] == "texmap":
            _setp(n, "texmap", _hdr_map(p) if p.lower().endswith((".hdr", ".exr")) else rt.Bitmaptexture(filename=p))
        else:
            _setp(n, f["attr"], p)
    linked = ("targeted", "target", "flux", "originalIntensity", "originalFlux")
    last = ("intensity", "multiplier", "intensity_multiplier", "exposure", "normalize")
    for _ in range(2):
        for k, v in props.items():
            if k in linked or k in last:
                continue
            _setp(n, k, val(v))
    for k in last:
        if k in props:
            _setp(n, k, val(props[k]))
    return n


def create_lights(ls, o, new, node_of):
    target = _light_target()
    up, mpu = up_and_mpu()
    made, skipped = [], []
    for l in ls:
        name = mx_str(l["name"])
        try:
            nat = l.get("native") or {}
            n = None
            pre = None
            if nat.get("app") == "max" and o.get("native_materials", True):
                n = _restore_light(l, name)
                if n is not None:
                    cls = str(rt.classOf(n))
                    if cls == "Arnold_Light" and int(_get(n, "shapeType", 3)) == 5:
                        pre = _CYL_PRE
                    if cls == "Arnold_Light" and int(_get(n, "shapeType", 3)) == 8:
                        mn = node_of(l.get("mesh"))
                        if mn is not None:
                            n.lightMesh = mn
                    if cls in ("SunPositioner", "Sun_Positioner"):
                        n.transform = rt.matrix3(1)     # 太陽の向きは日時・場所の設定で決まる（元の設定に戻した）
                        made.append(n)
                        continue
                    if l.get("q_samples"):
                        # 強さのキー: 元の値に q の比を掛ける
                        prop = {"Arnold_Light": "intensity", "Free_Light": "intensity", "Target_Light": "intensity",
                                "VRayLight": "multiplier", "VRaySun": "intensity_multiplier", "VRayIES": "multiplier"}.get(cls)
                        if prop:
                            v0 = float(_get(n, prop, 1.0))
                            q0 = l["q"] or 1.0
                            _key(n, prop, l, lambda q: v0 * q / q0)
            if n is None:
                if l["type"] == "mesh":
                    n, pre = _mesh_light(l, target, node_of, mx_str(l["name"] + "_light"), mpu)
                else:
                    n, pre = _build(l, target, name, mpu)
            if n is None:
                if not (l["type"] == "dome" and target == "photometric"):     # 環境マップにしたものは失敗ではない
                    skipped.append(l["name"])
                continue
            # 親を先に付ける（キーはワールドの行列で入れるので、親が動いても合う）
            par = node_of(l.get("parent")) if l.get("parent") else None
            if par is not None and l["type"] != "mesh":
                n.parent = par
            _place(n, l, pre)
            made.append(n)
        except Exception as e:
            import traceback
            core.log("ライトを作れません %s: %s\n%s" % (l.get("name"), e, traceback.format_exc()))
            skipped.append(l.get("name"))
    if made:
        core.log("ライトを作りました（%s）: %d 個" % (target, len(made)))
    if skipped:
        core.notify("作れなかったライトがあります: %s" % ", ".join(str(s) for s in skipped[:5]), error=True)
    return made


def _hdr_map(path):
    """HDRI のテクスチャ。Arnold の ai_image は色空間を拡張子で決める（.hdr / .exr は線形）。
    Bitmaptexture は OCIO の既定で .hdr を sRGB として読むことがある（実測で 0.46 倍の暗さになった）"""
    c = _get(rt, "ai_image")
    if c is not None:
        try:
            m = c()
            m.filename = path
            return m
        except Exception:
            pass
    return rt.Bitmaptexture(filename=path)


def _ai_common(n, l):
    # MAXtoA は useColor がオンだと Kelvin を無視する。色温度があるときは useColor をオフにして色は filter（常に掛かる）に入れる
    if l.get("temperature"):
        _setp(n, "useColor", False)
        _setp(n, "useKelvin", True)
        _setp(n, "kelvin", float(l["temperature"]))
        _setp(n, "filter", _rgb(l["color"]))
    else:
        _setp(n, "useColor", True)
        _setp(n, "useKelvin", False)
        _setp(n, "color", _rgb(l["color"]))
    _setp(n, "cast_shadows", bool(l.get("shadow", True)))
    _setp(n, "Diffuse", float(l.get("diffuse", 1.0)))
    _setp(n, "Specular", float(l.get("specular", 1.0)))
    if l.get("color_samples"):
        with pymxs.animate(True):
            for t, c in l["color_samples"]:
                with pymxs.attime(t):
                    _setp(n, "filter" if l.get("temperature") else "color", _rgb(c))


def _build(l, target, name, mpu):
    import math
    from . import lights
    t = l["type"]
    pre = None
    if target == "arnold":
        n = rt.Arnold_Light(name=name)
        v = lights.arnold_values(l, mpu)
        shp = {"rect": 3, "disk": 4, "cylinder": 5, "distant": 1, "dome": 6}.get(t)
        if t == "sphere":
            shp = 7 if l.get("ies") else (2 if l.get("spot") else 0)
        n.shapeType = shp                 # 種類を先に（変えると露出・ノーマライズなどが初期値に戻る）
        _setp(n, "exposure", v["exposure"])
        _setp(n, "normalize", bool(v["normalize"]))
        if t == "rect":
            _setp(n, "quadX", 2.0 * l["width"] / mpu)
            _setp(n, "quadY", 2.0 * l["height"] / mpu)
        elif t == "disk":
            _setp(n, "lightRadius", l["radius"] / mpu)
        elif t == "cylinder":
            _setp(n, "lightRadius", l["radius"] / mpu)
            _setp(n, "height", l["length"] / mpu)
            pre = _CYL_PRE
        elif t == "sphere":
            if l.get("ies"):
                _setp(n, "filename", l["ies"]["file"])
                _setp(n, "photometricRadius", float(l["ies"].get("radius") or 0.0) / mpu)
            else:
                _setp(n, "lightRadius", l["radius"] / mpu)
            if l.get("spot"):
                _setp(n, "Cone_Angle", 2.0 * float(l["spot"]["angle"]))
                _setp(n, "penumbra_angle", float(l["spot"]["angle"]) * float(l["spot"].get("softness") or 0.0))
        elif t == "distant":
            _setp(n, "angle", float(l.get("angle") or 0.0))
        elif t == "dome":
            if l.get("texture"):
                _setp(n, "texmap", _hdr_map(l["texture"]))
                _setp(n, "useTexmap", True)
            _setp(n, "format", 2)
        # MAXtoA の色温度は輝度 = 1（UsdLux と同じ）なので、Maya の Arnold のような補正は要らない
        _setp(n, "intensity", v["intensity"])
        _key(n, "intensity", l, lambda q: lights.arnold_values(l, mpu, q)["intensity"])
        if t in ("rect", "disk", "cylinder", "dome"):
            _setp(n, "camera", 1.0 if l.get("camera", True) else 0.0)
        _ai_common(n, l)
        if t == "dome" and l.get("camera", True) and l.get("texture"):
            _dome_background(l)
        return n, pre
    if target == "vray":
        if t == "distant" and l.get("sun") and _get(rt, "VRaySun") is not None:
            n = rt.VRaySun(name=name)
            _setp(n, "intensity_multiplier", l["q"] / lights.SUN_E)
            _key(n, "intensity_multiplier", l, lambda q: q / lights.SUN_E)
            return n, None
        if t == "sphere" and l.get("ies") and _get(rt, "VRayIES") is not None:
            n = rt.VRayIES(name=name)
            pk = l["ies"].get("peak") or lights.K_LM
            _setp(n, "ies_file", l["ies"]["file"])
            _setp(n, "multiplier", lights.j_of(l) * lights.K_LM / pk)
            return n, None
        if t in ("rect", "disk", "sphere", "dome", "cylinder") and not (t == "sphere" and (l.get("point") or l.get("spot"))):
            n = rt.VRayLight(name=name)
            _setp(n, "normalizeColor", 0)
            if t == "dome":
                n.type = 1
                if l.get("texture"):
                    _setp(n, "texmap", rt.Bitmaptexture(filename=l["texture"]))
                    _setp(n, "texmap_on", True)
            elif t == "sphere":
                n.type = 2
                _setp(n, "size0", l["radius"] / mpu)
            elif t == "disk":
                n.type = 4
                _setp(n, "size0", l["radius"] / mpu)
            else:
                n.type = 0
                w, h = (l["length"], math.pi * l["radius"]) if t == "cylinder" else (l["width"], l["height"])
                _setp(n, "size0", w / 2.0 / mpu)
                _setp(n, "size1", h / 2.0 / mpu)
            _setp(n, "multiplier", l["q"])
            _setp(n, "color", _rgb(lights.final_color(l)))
            _setp(n, "invisible", not l.get("camera", True))
            _setp(n, "doubleSided", bool(l.get("two_sided")))
            _key(n, "multiplier", l, lambda q: q)
            return n, None
        # 点・スポット・平行光源は測光ライトで（V-Ray でもそのまま描ける）
    return _build_photometric(l, name, mpu)


def _env_bitmap(l):
    """Dome の HDRI → 環境マップ用の Bitmaptexture（球の環境マッピング・強さ = q・向きを Skydome に合わせる）。
    ai_image を環境マップにすると画面の座標で貼られる（実測）ので Bitmaptexture を使う"""
    import math
    im = rt.Bitmaptexture(filename=l["texture"])
    try:
        im.coords.mappingType = 1       # 環境
        im.coords.mapping = 0           # 球
    except Exception:
        pass
    try:
        im.output.output_amount = float(l["q"])
    except Exception:
        pass
    # 実測: 立てた Skydome（ローカル Y = ワールド Z）の Z まわりの角度 a に対し U のずらし = 0.5 + a/360 で同じ向き
    try:
        W = l["world"][0][1]
        ang = math.degrees(math.atan2(W[0][1], W[0][0]))
        im.coords.U_Offset = 0.5 + ang / 360.0
    except Exception:
        pass
    return im


def _dome_background(l):
    """MAXtoA の Skydome はカメラに映らない（背景は 3ds Max の環境マップから取る。実測）。
    カメラに見える Dome は、同じ HDRI を環境マップ（背景）にも入れ、環境マップの照明（env_ibl_enable）は切る
    （照明は Skydome だけ。二重にならない）。向き: Skydome の上の軸まわりの回転を U のずらしで合わせる"""
    try:
        im = _env_bitmap(l)
        rt.environmentMap = im
        rt.useEnvironmentMap = True
        r = rt.renderers.current
        if _get(r, "env_ibl_enable") is not None:
            r.env_ibl_enable = False
        core.log("3ds Max: Dome をカメラに見せるため、同じ HDRI を環境マップ（背景）にし、環境マップの照明はオフにしました")
    except Exception as e:
        core.log("3ds Max: Dome の背景を設定できません: %s" % e)


def _build_photometric(l, name, mpu):
    import math
    from . import lights
    t = l["type"]
    if t == "distant":
        n = rt.Directionallight(name=name)
        n.multiplier = float(l["q"])
        n.rgb = _rgb(lights.final_color(l))
        _key(n, "multiplier", l, lambda q: q)
        core.log("3ds Max: 平行光源 %s は標準の Directional ライトにします（測光ライトに平行光源が無いため）" % name)
        return n, None
    if t == "dome":
        if l.get("texture"):
            rt.environmentMap = _env_bitmap(l)
            rt.useEnvironmentMap = True
            core.log("3ds Max: Dome %s をレンダリングの環境マップにしました" % name)
        return None, None
    n = rt.Free_Light(name=name)
    n.intensityType = 1
    if t == "sphere" and l.get("ies"):
        pk = l["ies"].get("peak") or lights.K_LM
        n.type = rt.name("Free_Point")
        n.distribution = 3
        n.webFile = l["ies"]["file"]
        fn = lambda q: lights.j_of(l, q) * MAX_LM * lights.K_LM / pk
    elif t == "sphere" and (l.get("point") or not l.get("radius")):
        n.type = rt.name("Free_Point")
        fn = lambda q: lights.j_of(l, q) * MAX_LM
    elif t == "sphere":
        n.type = rt.name("Free_Sphere")
        n.light_Radius = l["radius"] / mpu
        fn = lambda q: lights.j_of(l, q) * MAX_LM
    elif t == "disk":
        n.type = rt.name("Free_Disc")
        n.light_Radius = l["radius"] / mpu
        fn = lambda q: q * math.pi * l["radius"] ** 2 * MAX_LM
    elif t == "cylinder":
        n.type = rt.name("Free_Cylinder")
        n.light_length = l["length"] / mpu
        n.light_Radius = l["radius"] / mpu
        fn = lambda q: q * 2.0 * l["radius"] * l["length"] * MAX_LM
    else:
        n.type = rt.name("Free_Rectangle")
        n.light_length = l["width"] / mpu
        n.light_Width = l["height"] / mpu
        fn = lambda q: q * l["width"] * l["height"] * MAX_LM * math.pi
    if l.get("spot"):
        inner, outer = lights.spot_inner_outer(l["spot"])
        n.distribution = 2
        n.hotspot = 2.0 * inner
        n.falloff = max(2.0 * outer, 2.0 * inner + 0.5)
    n.intensity = fn(l["q"])
    _key(n, "intensity", l, fn)
    if l.get("temperature"):
        n.useKelvin = True
        n.kelvin = float(l["temperature"])
        n.rgbFilter = _rgb(l["color"])
    else:
        n.rgbFilter = _rgb(lights.final_color(l))
    _setp(n, "castShadows", bool(l.get("shadow", True)))
    return n, None


def _mesh_light(l, target, node_of, name, mpu):
    from . import lights
    mn = node_of(l.get("mesh"))
    if mn is None:
        return None, None
    if target == "arnold" or (target != "vray" and _get(rt, "Arnold_Light") is not None):
        n = rt.Arnold_Light(name=name)
        n.shapeType = 8
        n.lightMesh = mn
        _setp(n, "exposure", 0.0)
        v = lights.arnold_values(l, mpu)
        _setp(n, "normalize", False)
        _setp(n, "exposure", v["exposure"])
        _setp(n, "intensity", v["intensity"])
        _setp(n, "camera", 1.0 if l.get("camera", True) else 0.0)
        _key(n, "intensity", l, lambda q: lights.arnold_values(l, mpu, q)["intensity"])
        _ai_common(n, l)
        if not l.get("mesh_visible", True):
            # 元のメッシュを見せない（Maya の Show Original Mesh オフ）: カメラ・反射・影のどれにも出さない
            for k_ in ("primaryVisibility", "secondaryVisibility", "castShadows"):
                try:
                    setattr(mn, k_, False)
                except Exception:
                    pass
        return n, None
    if target == "vray" and _get(rt, "VRayLight") is not None:
        n = rt.VRayLight(name=name)
        n.type = 3
        _setp(n, "mesh_source", mn)
        _setp(n, "normalizeColor", 0)
        _setp(n, "multiplier", l["q"])
        return n, None
    core.log("3ds Max: メッシュライト %s は Arnold か V-Ray のときだけ作れます" % name)
    return None, None


def export_usd(path, o):
    sel, nodes = _selected_nodes()
    # メッシュライト（Arnold_Light のメッシュ）の形も書き出す
    try:
        hs = set(rt.getHandleByAnim(x) for x in nodes)
        for n in list(nodes):
            if _is_light_node(n) and str(rt.classOf(n)) == "Arnold_Light" and int(_get(n, "shapeType", 3)) == 8:
                mn = _get(n, "lightMesh")
                if mn is not None and rt.getHandleByAnim(mn) not in hs:
                    nodes.append(mn)
                    hs.add(rt.getHandleByAnim(mn))
    except Exception as e:
        core.log("メッシュライトの形を調べられません: %s" % e)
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
        # 一時的な変更なので、元に戻す（Ctrl+Z）の履歴に残さない。個別にしたものは、その場で restore に記録する
        # （途中で止まっても必ず戻す。pymxs.undo は中の例外を握りつぶすので _undo_raise で外に出す）
        restore, failed, exported = [], [], False
        try:
            with _undo_raise(None, on=False, what="インスタンスを個別にする途中で止まりました"):
                _uniquify_instances(nodes, restore, failed)
            ok = rt.USDExporter.ExportFile(path, exportOptions=eo, contentSource=rt.name("nodeList"), nodeList=nodes)
            exported = bool(ok)
        finally:
            with _undo_raise(None, on=False, what="インスタンスに戻す途中で止まりました"):
                bad = _restore_instances(restore)
            if bad:
                msg = ("インスタンスに戻せなかったノードがあります（シーンの中で個別のままです。必要なら手でインスタンスに戻してください）: %s"
                       % _names_short(bad))
                if exported:
                    o.setdefault("warnings", []).append(msg)
                else:
                    core.notify(msg, error=True)     # ストックが失敗するときも、シーンが変わったことは知らせる
        if failed:
            o.setdefault("warnings", []).append(
                "インスタンスを個別にできなかったノードがあります（ノード名・マテリアルの割り当てが失われることがあります）: %s"
                % _names_short(failed))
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
    try:
        specs = _collect_lights(nodes, o)
        if specs:
            # ライトは Max の USD 書き出しに任せず（eo.lights = False）、ストックの仕上げのあとに UsdLux で書く
            o["light_specs"] = specs
            o["light_src_up"] = "Z"
            o["light_fps"] = float(rt.frameRate)
    except Exception as e:
        import traceback
        core.log("ライトを読み取れません: %s\n%s" % (e, traceback.format_exc()))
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
            if T.get("rot"):
                bt.coords.W_Angle = float(T["rot"])     # 度。Maya の rotateUV / Blender の Mapping と同じく角度だけ渡す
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
        if op.get("tex") and "geometry_thin_walled" not in matlang.extras(cm):
            m.thin_walled = False           # 元の指定が無いときだけ（v2 で thin_walled が来ていればそれを使う）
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
        # UV 変換もキーに入れる（同じ画像を変換なしで使う別のマテリアルのマップを使い回さないように。v4 で修正）
        key = (path, token, T.get("ch") == "a", bool(T.get("invert")), tuple(T.get("scale") or (1, 1)),
               tuple(T.get("offset") or (0, 0)), float(T.get("rot") or 0))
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

    def _v2_extra(self, m, cm, target):
        """_extract_v2_extra の逆"""
        ex = matlang.extras(cm)
        if not ex:
            return
        mpu = up_and_mpu()[1]
        items = []          # (プロパティ, マップのプロパティ, 値, テクスチャ, 種類)
        if target == "OpenPBR_Material":
            for n, P in ex.items():
                v = P.get("value")
                if v is not None and n in matlang.units.LENGTH_PARAMS:
                    v = matlang.units.from_canonical_length(v, mpu)
                items.append((n, n + "_map", v, P.get("tex"), matlang.KIND[n]))
        elif target == "ai_standard_surface":
            kinds = {s: matlang.KIND[v2] for v2, s, _ in dict_std.STD_EXTRA}
            for s, v, T in dict_std.write_std(ex, mpu):
                p = _aiss_prop(s)
                items.append((p, p + "_shader", v, T, kinds[s]))
        else:
            if _uses_v2_only(cm):
                core.log("%s には SSS・薄膜・異方性などを入れていません（%s）。OpenPBR を選ぶと入ります" % (target, m.name))
            return
        for prop, mprop, v, T, kind in items:
            if _get(m, prop) is None:
                continue
            if v is not None:
                try:
                    if kind == "c":
                        cur = _get(m, prop)
                        if _cls(cur) == "Color":
                            setattr(m, prop, rt.Color(v[0] * 255.0, v[1] * 255.0, v[2] * 255.0))
                        else:
                            setattr(m, prop, rt.Point4(v[0], v[1], v[2], 1.0))
                    else:
                        setattr(m, prop, bool(v) if kind == "b" else float(v))
                except Exception:
                    pass
            if T and kind != "b":
                try:
                    setattr(m, mprop, self.texmap(T, data=kind != "c"))
                    if target == "ai_standard_surface":
                        setattr(m, mprop.replace("_shader", "_connected"), True)
                except Exception as e:
                    core.log("マップを設定できません %s.%s: %s" % (m.name, mprop, e))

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
                            m.emission_luminance = _opbr_nits_per_unit()     # weight 1.0 が画素値 1.0 になる明るさ
                        setattr(m, prop, float(v))
                except Exception:
                    pass
            T = P.get("tex")
            if T and mprop:
                try:
                    tm = self.texmap(T, data=not is_color)
                    g = P.get("node")
                    if isinstance(g, dict):
                        built = None
                        if not _graph_untranslatable(g):
                            try:
                                built = _MaxGraph(self).build(g)       # ノード層を組み直せれば、焼いた画像の代わりに使う
                            except Exception as e:
                                core.log("ノード層を組めません（焼いた画像を使います）%s.%s: %s" % (m.name, key, e))
                        if built is not None and not isinstance(built, (int, float, list, tuple)):
                            tm = built
                        else:
                            _tag_graph(tm, g)       # 焼いた画像に元の木を付けておく（次のストックで受け渡す）
                    setattr(m, mprop, tm)
                    if target == "ai_standard_surface":
                        setattr(m, mprop.replace("_shader", "_connected"), True)
                except Exception as e:
                    core.log("マップを設定できません %s.%s: %s" % (m.name, mprop, e))
        try:
            self._v2_extra(m, cm, target)
        except Exception as e:
            core.log("共通言語 v2 の追加パラメータを入れられません %s: %s" % (m.name, e))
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


# ストックで選んだ書き出し先（Painter の「書き出し先」）→ 3ds Max で組むマテリアル
_RENDER_TARGET = {"arnold": "ai_standard_surface", "vray": "VRayMtl", "standard": "PhysicalMaterial"}
_RT_WARNED = set()


def _target_for(cm, pref):
    if pref in TABLES and _get(rt, pref) is not None:
        return pref
    rt_ = cm.get("render_target")
    if rt_ in _RENDER_TARGET:
        t = _RENDER_TARGET[rt_]
        if _get(rt, t) is not None:
            return t
        if rt_ not in _RT_WARNED:
            _RT_WARNED.add(rt_)
            core.log("書き出し先は %s ですが、この 3ds Max では %s が使えません（入っていない）。いつもの組み方にします"
                     % ({"arnold": "Arnold", "vray": "V-Ray"}.get(rt_, rt_), t))
    if _arnold_active():
        return "ai_standard_surface"        # レンダラーが Arnold なら Arnold のマテリアルで組む
    if _vray_active():
        return "VRayMtl"                    # レンダラーが V-Ray なら VRayMtl で組む
    if cm.get("source_type") == "VRayMtl" and _get(rt, "VRayMtl") is not None:
        return "VRayMtl"
    if (cm.get("model") == "openpbr" or cm.get("source_type") == "openPBRSurface") and _get(rt, "OpenPBR_Material") is not None:
        return "OpenPBR_Material"
    if _uses_v2_only(cm) and _get(rt, "OpenPBR_Material") is not None:
        # v4: Physical Material に無い（定義が違う）SSS・薄膜・異方性を使うマテリアルは OpenPBR で組む（意味を落とさない）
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
    if core.opt("material_target") not in TABLES and any((cm or {}).get("render_target") for cm in (mats or {}).values()):
        pref = None         # 書き出し先が選ばれたストック（Painter）は、その選択で組む（_target_for）
    # 1 つ失敗しても残りは割り当て、失敗したものは最後に一覧で知らせる（前は pymxs.undo が例外を握りつぶし、
    # 失敗したところで残りも割り当てられず、知らせも無かった。2026-12-19 X10 で再現）
    failed, bad_keys = [], {}

    def what(t, key):
        if t is None:
            return str((mats.get(key) or {}).get("name") or key)
        node, idx = t["key"]
        return "%s%s" % (t.get("object") or node.name, "" if idx is None else "[%d]" % (idx + 1))

    with _undo_raise("StockPasteUSD assign", what="マテリアルを割り当てる途中で止まりました"):
        for t, key in plan:
            cm = mats[key]
            if key in bad_keys:
                failed.append("%s（%s）" % (what(t, key), bad_keys[key]))
                continue
            if key not in built:
                try:
                    m = b.build(cm, _target_for(cm, pref))
                except Exception as e:
                    core.log("マテリアルを組み立てられません %s: %s" % (cm.get("name") or key, _traceback.format_exc()))
                    bad_keys[key] = "「%s」を組み立てられない: %s" % (cm.get("name") or key, e)
                    failed.append("%s（%s）" % (what(t, key), bad_keys[key]))
                    continue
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
            try:
                if idx is None:
                    node.material = built[key]
                else:
                    node.material.materialList[idx] = built[key]
            except Exception as e:
                core.log("マテリアルを割り当てられません %s: %s" % (what(t, key), e))
                failed.append("%s（割り当てられない: %s）" % (what(t, key), e))
                continue
            if str(node.name) not in done:
                done.append(str(node.name))
    try:
        rt.redrawViews()
    except Exception:
        pass
    if failed:
        core.notify("マテリアルを割り当てられなかったものがあります（%d 個。ほかは割り当てました）: %s"
                    % (len(failed), _names_short(failed, 8)), error=True)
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
    if o.get("lights"):
        # Max の USD 読み込みが UsdLux から作ったライト（このツールが作り直すので要らない）を消す
        try:
            dup = [x for x in new if _is_light_node(x)]
            # 無効にしたライトのプリム（Scope）も、空のヘルパーとして作られる
            bp = _nodes_by_path(new)
            for l in o["lights"]:
                if l["type"] == "mesh":
                    continue
                x = bp.get(l["path"])
                if x is not None and len(list(x.children)) == 0 and rt.superClassOf(x) == rt.helper:
                    dup.append(x)
            if dup:
                hs = set(rt.getHandleByAnim(x) for x in dup)
                new = [x for x in new if rt.getHandleByAnim(x) not in hs]
                rt.delete(dup)
        except Exception:
            pass
        try:
            by_path = _nodes_by_path(new)
            made = create_lights(o["lights"], o, new, lambda p_: _node_by_usd_path(by_path, p_))
            new = new + [x for x in made if x is not None]
        except Exception as e:
            import traceback
            core.log("ライトを作れません: %s\n%s" % (e, traceback.format_exc()))
    try:
        new = _fix_ortho_cameras(path, new)
    except Exception as e:
        core.log("正投影のカメラを直せません: %s" % e)
    if o.get("animation") and core.opt("point_cache") is not False:
        try:
            _attach_point_caches(path, new, o)
        except Exception as e:
            core.log("頂点アニメーションを付けられません: %s" % e)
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


def _fix_ortho_cameras(path, new):
    """Max の USD 読み込みは正投影のカメラを物理カメラ（透視、FOV 178° など壊れた値）にする。
    USD の projection = orthographic のカメラを、同じ動き（コントローラー）の Free カメラの正投影に置き換える。
    幅（track の hap = ワールドの mm）= 2 × ターゲット距離 × tan(FOV/2)（Max の FOV は横）なので、FOV 45° でターゲット距離を決める。
    戻り値: 置き換え後のノードのリスト"""
    import math
    from . import track
    tr = track.read_track(path, include_plain_xforms=False)
    cams = {C["name"]: C for C in tr["cameras"] if C.get("ortho")}
    if not cams:
        return new
    # Max の USD 読み込みは時間を秒で合わせる（24fps の 10 → 30fps の 12.5。実測）ので、幅のキーも同じにする
    fr = float(rt.frameRate) / float(tr.get("tcps") or 24.0)
    mpu = up_and_mpu()[1] or 0.0254
    fov = 45.0
    k = 2.0 * math.tan(math.radians(fov) / 2.0)
    out, done = list(new), []
    for x in list(new):
        if rt.superClassOf(x) != rt.camera or str(x.name) not in cams:
            continue
        C = cams[str(x.name)]
        c = rt.Freecamera()
        c.name = x.name
        c.parent = x.parent
        c.controller = rt.copy(x.controller)            # 位置・回転の動き（キー）をそのまま
        for ch in list(x.children):
            ch.parent = c
        c.orthoProjection = True
        c.fov = fov
        smps = C["samples"]
        tds = [float(s["hap"]) / 1000.0 / mpu / k for s in smps]
        if len(smps) > 1 and max(tds) - min(tds) > 1e-9 * max(tds):
            with pymxs.animate(True):
                for s, td in zip(smps, tds):
                    with pymxs.attime(float(s["t"]) * fr):
                        c.baseObject.targetDistance = td
        else:
            c.baseObject.targetDistance = tds[0]
        h = rt.getHandleByAnim(x)
        out = [y for y in out if rt.getHandleByAnim(y) != h] + [c]
        rt.delete(x)
        done.append(str(c.name))
    if done:
        core.log("正投影のカメラ（Free カメラ）: %s" % ", ".join(done))
    return out


PC2_MAX_VALUES = 30000000      # 頂点数 × フレーム数の上限（Unity の頂点キャッシュと同じ。PC2 は 12 バイト × この数）


def _write_pc2(fn, frames, start, rate):
    """PC2（Point Cache 2）: ヘッダ "POINTCACHE2\\0"・版 1・頂点数・開始フレーム・間隔・サンプル数、続けて float32 の xyz"""
    import struct
    n = len(frames[0])
    tmp = fn + ".tmp"
    with open(tmp, "wb") as f:
        f.write(struct.pack("<12siiffi", b"POINTCACHE2\0", 1, n, float(start), float(rate), len(frames)))
        for P in frames:
            try:
                import numpy as np
                f.write(np.asarray(P, dtype="<f4").reshape(-1).tobytes())
            except ImportError:
                f.write(struct.pack("<%df" % (3 * n), *[c for p in P for c in p]))
    os.replace(tmp, fn)


def _attach_point_caches(path, new, o):
    """頂点アニメーション（毎フレームの points）: Max の USD 読み込みは頂点アニメーションを読まない
    （Autodesk のヘルプ「Import USD data」: Vertex animation ... aren't supported）。
    USD の points を PC2 に書き、Point Cache 修飾子で付ける。PC2 はストックの隣（貼る先の軸・単位・fps ごと）に置く。
    読み込まれたメッシュの頂点（オブジェクト空間）が USD の最初のサンプルと一致するものだけに付ける（順番が違えば壊れるため）"""
    import uuid
    from pxr import Usd, UsdGeom
    stage = Usd.Stage.Open(path)
    tcps = stage.GetTimeCodesPerSecond() or 24.0
    fr = float(rt.frameRate) / float(tcps)     # Max の USD 読み込みは時間を秒で合わせる（_fix_ortho_cameras と同じ）
    pcs = [p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh) and UsdGeom.Mesh(p).GetPointsAttr().GetNumTimeSamples() > 1]
    if not pcs:
        return 0
    stock = o.get("stock")
    up, mpu = up_and_mpu()
    out_dir = stock.path if stock is not None else core.temp_dir()
    by_path = _nodes_by_path(new)
    geo = [x for x in new if rt.superClassOf(x) == rt.GeometryClass and rt.canConvertTo(x, rt.TriMeshGeometry)]
    used, done, skipped = set(), [], []

    def obj_verts(x):
        m = rt.snapshotAsMesh(x)
        inv = rt.inverse(x.objectTransform)
        return [rt.getVert(m, i) * inv for i in range(1, m.numverts + 1)]

    def matches(x, P0):
        try:
            V = obj_verts(x)
        except Exception:
            return False
        if len(V) != len(P0):
            return False
        sc = max(1e-6, max(abs(c) for p in P0 for c in p))
        tol = 1e-4 * sc
        step = max(1, len(V) // 200)
        return all(abs(V[i].x - P0[i][0]) <= tol and abs(V[i].y - P0[i][1]) <= tol and abs(V[i].z - P0[i][2]) <= tol
                   for i in range(0, len(V), step))

    for prim in pcs:
        attr = UsdGeom.Mesh(prim).GetPointsAttr()
        ts = sorted(attr.GetTimeSamples())
        P0 = attr.Get(ts[0])
        cand = _node_by_usd_path(by_path, str(prim.GetPath()))
        cands = ([cand] if cand is not None else []) + [x for x in geo if x is not cand]
        node = None
        with pymxs.attime(ts[0] * fr):
            for x in cands:
                h = rt.getHandleByAnim(x)
                if h not in used and matches(x, P0):
                    node = x
                    used.add(h)
                    break
        if node is None:
            skipped.append(prim.GetName())
            continue
        # Max のフレームの整数ごとに書く（開始・間隔が小数だと Point Cache の再生が少しずつずれる:
        # 24fps のストックを 30fps に貼り、開始 1.25・間隔 1.25 で 30 フレーム目に 0.088 のずれ。整数なら全フレーム 0。実測 2026-12-17）
        import math
        f0, f1 = int(math.floor(ts[0] * fr + 1e-6)), int(math.ceil(ts[-1] * fr - 1e-6))
        n = f1 - f0 + 1
        if n * len(P0) > PC2_MAX_VALUES:
            core.log("頂点アニメーションが大きすぎるので付けません: %s（%d 頂点 × %d フレーム）" % (prim.GetName(), len(P0), n))
            continue
        frames = [attr.Get((f0 + k) / fr) for k in range(n)]
        key = re.sub(r"[^0-9A-Za-z_]", "_", str(prim.GetPath()).strip("/")) or "mesh"
        fn = os.path.join(out_dir, "pointcache_%s_%sup_%g_%gfps.pc2" % (key, up, mpu, float(rt.frameRate)))
        try:
            _write_pc2(fn, frames, f0, 1.0)
        except OSError:
            fn = os.path.join(core.temp_dir(), "pointcache_%s_%s.pc2" % (key, uuid.uuid4().hex[:8]))
            _write_pc2(fn, frames, f0, 1.0)
            core.log("ストックのフォルダに書けないため、頂点アニメーションを一時フォルダに置きました（1 日で消えます）: %s" % fn)
        mod = rt.Point_Cache()
        rt.addModifier(node, mod)
        mod.filename = fn
        done.append(str(node.name))
    if done:
        core.log("頂点アニメーション（Point Cache）を付けました: %s" % ", ".join(done))
    if skipped:
        core.log("頂点アニメーションを付けられませんでした（読み込んだ頂点の並びが USD と違う）: %s" % ", ".join(skipped))
    return len(done)


def _nodes_by_path(new):
    """読み込んだノード: USD のパス（名前の並び）→ ノード"""
    out = {}
    for x in new:
        names, p = [], x
        while p is not None:
            names.append(str(p.name))
            p = p.parent
        out["/" + "/".join(reversed(names))] = x
    return out


def _node_by_usd_path(by_path, usd_path):
    if not usd_path:
        return None
    usd_path = str(usd_path)
    if usd_path in by_path:
        return by_path[usd_path]
    # Max の読み込みは「Xform > メッシュ 1 つ」を 1 つのノードにすることがある: 親のパスでも探す
    par = usd_path.rsplit("/", 1)[0]
    if par and par in by_path:
        return by_path[par]
    tail = usd_path.rsplit("/", 1)[-1]
    hits = [x for k, x in by_path.items() if k.rsplit("/", 1)[-1] == tail]
    return hits[0] if len(hits) == 1 else None


# --------------------------------------------------------------------------------------
# 動きだけ貼る: 動きのストックを、選んだキャラ（ボーン・モーファー・ノード）に名前で付ける
# --------------------------------------------------------------------------------------
def _m3(m):
    return rt.Matrix3(rt.Point3(*m[0][:3]), rt.Point3(*m[1][:3]), rt.Point3(*m[2][:3]), rt.Point3(*m[3][:3]))


# 選んだメッシュを先に、そのあとシーンの残りの Skin を見て、ボーンごとのバインド時の行列（今のメッシュの位置に合わせたもの）を返す。
# 計算は全部 MAXScript の中で行い、Python へは「ハンドル・行列」の組だけを返す（pymxs で MAXScript の値を何度も行き来させると、
# 3dsmaxbatch で同じプロセスの 2 回目の貼り付けに「Error multiplying MAXScript values」になった。2026-12-19 点検 1606 で再現）
_SKIN_BIND_MXS = r"""
fn _spuSkinBindTMs first = (
    local out = #()
    local bad = #()
    local seen = #()
    local todo = for n in first collect n
    for o in objects where (findItem todo o) == 0 do append todo o
    for n in todo where isValidNode n do (
        local skins = for m in n.modifiers where classOf m == Skin collect m
        if skins.count > 0 do (
            local mb = try (skinUtils.GetMeshBindTM n) catch (undefined)
            local moved = if classOf mb == Matrix3 then (inverse mb) * n.transform else undefined
            for m in skins do (
                local nb = try (skinOps.GetNumberBones m) catch (-1)
                if nb < 0 do append bad #(0, n.name, "skinOps.GetNumberBones")
                for i in 1 to nb do (
                    local b = try (skinOps.GetBoneNode m i) catch (undefined)
                    if b == undefined then append bad #(0, n.name, "skinOps.GetBoneNode " + (i as string)) else (
                        local h = getHandleByAnim b
                        if (findItem seen h) == 0 do (
                            local tm = try (skinUtils.GetBoneBindTM n b) catch (undefined)
                            if classOf tm == Matrix3 and moved != undefined then (
                                append seen h
                                append out #(h, tm * moved)
                            ) else (
                                append bad #(h, n.name, if moved == undefined then "skinUtils.GetMeshBindTM" else "skinUtils.GetBoneBindTM")
                            )
                        )
                    )
                )
            )
        )
    )
    #(out, bad)
)
"""


def _skin_bind_tms(nodes, bones):
    """Skin 修飾子が覚えているボーンのバインド時の行列を、今のメッシュの位置に合わせたもの {ボーンのハンドル: Matrix3}。
    バインド時のボーン（GetBoneBindTM）× バインド時のメッシュの逆（GetMeshBindTM）× 今のメッシュ:
    バインドのあとでキャラ全体（親）を動かしても、メッシュと一緒に動いた位置になる（自動点検 1606 No.2: 親を 1 m 動かすと骨が 1 m ずれた）。
    Skin はシーン全体から探す（骨だけ選んだとき、選んでいないメッシュの Skin も使う。1606 No.3）。選んだメッシュの Skin を優先する。
    Skin に使われているのにバインド時の行列を読めないボーンがあれば、キーを書く前にエラーにする（前は今の姿勢で黙って代わりにし、
    途中の姿勢のキャラで何 m もずれた。Codex 通し点検 1219 No.3）。Skin に使われていないボーンは {} に入らない（呼び出し側が今の姿勢を使う）"""
    want = set(int(rt.getHandleByAnim(b)) for b in bones)
    fn = rt.execute(_SKIN_BIND_MXS)
    res = fn(list(nodes))
    out = {}
    for pair in res[0]:
        h = int(pair[0])
        if h in want:
            out[h] = pair[1]
    bad = []
    picked = set(str(n.name) for n in nodes)
    unread = []          # 選んでいないメッシュで、どのボーンを使うか読めなかった Skin
    for h, mesh, api in ((int(x[0]), str(x[1]), str(x[2])) for x in res[1]):
        if h == 0 and mesh not in picked:
            unread.append("%s の %s" % (mesh, api))
            continue
        if h == 0 or (h in want and h not in out):
            bn = rt.getAnimByHandle(h) if h else None
            bad.append("%s（%s の %s）" % (bn.name if bn is not None else "?", mesh, api))
    if unread:
        # 読めなかった Skin が、行列の取れなかったボーンを使っているかは分からない。全部のボーンの行列が取れていれば無関係として続け、
        # 取れていないボーンがあれば今の姿勢で代わりにせず止める（2026-12-19 自動レビュー 2153 No.2）
        rest = sorted(h for h in want if h not in out)
        if rest:
            names = [getattr(rt.getAnimByHandle(h), "name", "?") for h in rest]
            bad.append("%s（Skin を読めないメッシュ: %s）" % (_names_short(names), _names_short(unread)))
        else:
            core.log("Skin を読めません（選んでいないメッシュ。選んだボーンの行列は全部ほかの Skin から取れたので続けます）: %s"
                     % _names_short(unread))
    if bad:
        raise RuntimeError("Skin のバインド時の姿勢を読めないボーンがあります（今の姿勢で代わりにすると位置がずれるので、貼りません）: %s"
                           % _names_short(sorted(set(bad))))
    return out


# 動きの貼り付け: 1 フレーム分のボーンの行列を MAXScript の中で組んで書く（apply_animation が使う）。
# _spuSkelCtx = #(ノード, 補正 corr, 親の番号（1 から・0 = 無し）, 書く順（親が先）, 基準のノード)
_SKEL_FRAME_MXS = r"""
global _spuSkelCtx
fn _spuSkelSet nodes corr par order refNode = (
    _spuSkelCtx = #(nodes, corr, par, order, refNode)
    ok
)
fn _spuSkelFrame flat f = (
    local nodes = _spuSkelCtx[1], corr = _spuSkelCtx[2], par = _spuSkelCtx[3], order = _spuSkelCtx[4], refNode = _spuSkelCtx[5]
    local n = par.count
    local R = if refNode != undefined then (at time f refNode.transform) else (matrix3 1)
    local A = #()
    if n > 0 do A[n] = undefined
    for i = 1 to n do (
        local o = (i - 1) * 12
        local L = matrix3 [flat[o+1], flat[o+2], flat[o+3]] [flat[o+4], flat[o+5], flat[o+6]] [flat[o+7], flat[o+8], flat[o+9]] [flat[o+10], flat[o+11], flat[o+12]]
        local p = par[i]
        A[i] = if p > 0 then L * A[p] else L
    )
    with animate on (
        at time f (
            for i in order do nodes[i].transform = corr[i] * A[i] * R
        )
    )
    ok
)
"""
def _skel_frame_fns():
    rt.execute(_SKEL_FRAME_MXS)          # 毎回定義し直す（ほかのスクリプトが同じ名前を使っても、ここでは自分の関数を使う）
    return rt.execute("_spuSkelSet"), rt.execute("_spuSkelFrame")


@contextlib.contextmanager
def _undo_raise(name, on=True, what="動きを付ける途中で止まりました"):
    """pymxs.undo は中で出た例外を握りつぶす（3ds Max 2026 で実測。動きの貼り付けが途中で止まっても「ボーン 0」と出るだけだった）。
    元に戻す（Ctrl+Z）の記録は pymxs.undo のまま（on=False は記録しない）、例外は外へ出す"""
    box = []
    with (pymxs.undo(True, name) if on else pymxs.undo(False)):
        try:
            yield
        except Exception as e:
            box.append((e, _traceback.format_exc()))
    if box:
        core.log("%s:\n%s" % (what, box[0][1]))
        raise box[0][0]


# 「動きだけ貼る」が途中で止まったときの戻し（ユーザー指示 2026-12-20）。
# 1) 貼る前に、触るかもしれないもの（選んだノードの transform のコントローラー・Morpher のチャンネル）の写しと「指紋」を取る
# 2) 止まったら theHold.Cancel（3ds Max の元に戻す）→ 指紋が貼る前と違うものだけ、写したコントローラー・値で戻す
#    （theHold が記録しない状況でも戻るように。コントローラーを入れ替えるとインスタンスの共有が切れるので、Cancel で戻ったものには触らない）
_ANIM_SIG_MXS = r"""
fn _spuLeafVals c out = (
    if c != undefined do (
        local v = try (c.value) catch (undefined)
        if v != undefined and (findItem #(Float, Integer, Point3, Quat, Point4) (classOf v)) > 0 do append out #(c, v)
        for i = 1 to c.numSubs do (
            local s = c[i]
            if s != undefined and s.controller != undefined do _spuLeafVals s.controller out
        )
    )
    out
)
fn _spuAnimSave o = _spuLeafVals o.controller #()
fn _spuAnimClear o saved = (
    -- 書いたキーを消し、コントローラーの値（親から順）を貼る前の値に。ノードの transform のコントローラーごと入れ替えると
    -- 凍結した変換などで 4.1 単位ずれ、末端だけ入れ替えても回転がずれた（X13 で実測）。値を入れ直すと単精度の丸め（1e-6 以下）は残る
    for p in saved do (try (deleteKeys p[1] #allKeys) catch ())
    with animate off (at time 0 (for p in saved do (try (if p[1].value != p[2] do p[1].value = p[2]) catch ())))
    ok
)
fn _spuAnimSig nodes frames = (
    local ss = stringStream ""
    for o in nodes do (
        if isValidNode o then (
            local nk = 0
            for c in #(o.pos.controller, o.rotation.controller, o.scale.controller) where c != undefined do nk += (try (numKeys c) catch (0))
            format "%|" nk to:ss
            for f in frames do (at time f (local m = o.transform; format "%,%,%,%;" m.row1 m.row2 m.row3 m.row4 to:ss))
        ) else format "x" to:ss
        format "\n" to:ss
    )
    ss as string
)
"""


def _morph_channels(nodes):
    out = []
    for node in nodes:
        for mod in node.modifiers:
            if str(rt.classOf(mod)) == "Morpher":
                for ci in range(1, 101):
                    try:
                        if not rt.WM3_MC_HasData(mod, ci):
                            continue
                        sa = rt.getSubAnim(mod, ci)
                        out.append((mod, ci, sa, sa.controller, float(rt.WM3_MC_GetValue(mod, ci))))
                    except Exception:
                        break
    return out


class _AnimRollback(object):
    def __init__(self, nodes, frames):
        self.nodes = list(nodes)
        fr = sorted(set([0.0] + [float(f) for f in frames]))
        self.frames = fr if len(fr) <= 12 else [fr[int(i * (len(fr) - 1) / 11.0)] for i in range(12)]
        rt.execute(_ANIM_SIG_MXS)
        self.sig = rt.execute("_spuAnimSig")
        self.clear = rt.execute("_spuAnimClear")
        self.before = str(self.sig(self.nodes, self.frames)).split("\n")
        self.ctrls = [(n, rt.copy(n.controller)) for n in self.nodes]
        save = rt.execute("_spuAnimSave")
        # キーの無かったノードは、コントローラーの値をこの値に戻す（キーのあったノードは写したコントローラーで戻すので取らない）
        self.tms = [save(n) if b.split("|")[0] == "0" else None for n, b in zip(self.nodes, self.before)]
        self.depth = []
        for n in self.nodes:
            d, p = 0, n.parent
            while p is not None and d < 1000:
                d, p = d + 1, p.parent
            self.depth.append(d)
        self.morph = [(mod, ci, sa, (rt.copy(c) if c is not None else None), v) for mod, ci, sa, c, v in _morph_channels(self.nodes)]
        self.morph_sig = [self._morph_sig(m) for m in self.morph]

    @staticmethod
    def _morph_sig(m):
        mod, ci, sa = m[0], m[1], m[2]
        c = sa.controller
        try:
            nk = int(rt.numKeys(c)) if c is not None else 0
        except Exception:
            nk = -1
        return (nk, round(float(rt.WM3_MC_GetValue(mod, ci)), 6))

    def restore(self):
        """止まったあとに呼ぶ。戻せなかったものの名前のリスト（空なら全部戻った）"""
        after = str(self.sig(self.nodes, self.frames)).split("\n")
        fixed, left = 0, []
        # 親から順に。キーの無かったノード: 書いたキーを消して貼る前の姿勢に（コントローラーを入れ替えると、凍結した変換などで
        # 姿勢が戻らなかった。X13 で実測 4.1 単位）。キーのあったノード: 写したコントローラーに入れ替える
        for i in sorted(range(len(self.ctrls)), key=lambda k: self.depth[k]):
            n, saved = self.ctrls[i]
            if i < len(after) and after[i] == self.before[i]:
                continue
            try:
                if self.before[i].split("|")[0] == "0":
                    # pymxs の n.pos は値（Point3）なので、コントローラーは MAXScript で扱う
                    self.clear(n, self.tms[i])
                else:
                    n.controller = rt.copy(saved)
                fixed += 1
            except Exception as e:
                left.append("%s（%s）" % (n.name, e))
        for k, m in enumerate(self.morph):
            if self._morph_sig(m) == self.morph_sig[k]:
                continue
            mod, ci, sa, saved, v = m
            try:
                if saved is not None:
                    sa.controller = rt.copy(saved)
                else:
                    rt.deleteKeys(sa.controller, rt.Name("allKeys"))
                    rt.WM3_MC_SetValue(mod, ci, v)
                fixed += 1
            except Exception as e:
                left.append("Morpher %d（%s）" % (ci, e))
        again = str(self.sig(self.nodes, self.frames)).split("\n")
        left += [self.nodes[i].name for i in range(len(self.nodes)) if i < len(again) and again[i] != self.before[i]
                 and not any(x.startswith(str(self.nodes[i].name) + "（") for x in left)]
        if fixed:
            core.log("動きだけ貼る: 元に戻す（Cancel）で戻らなかった %d 個を、貼る前の写しで戻しました" % fixed)
        return left


def apply_animation(data, o):
    sel, nodes = _selected_nodes()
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
    rb = _AnimRollback(nodes, frames)
    try:
        rep = _apply_animation_body(data, nodes, by_name, frames, rep, tops)
    except Exception as e:
        # 途中で止まった: 貼る前の状態に戻してから知らせる（書きかけのキーを残さない）
        try:
            left = rb.restore()
        except Exception as e2:
            left = ["（戻す処理が止まりました: %s）" % e2]
        rt.redrawViews()
        if left:
            raise RuntimeError("動きを付ける途中で止まりました。貼る前に戻せなかったものがあります: %s（元: %s）"
                               % (_names_short(left), e))
        raise RuntimeError("動きを付ける途中で止まったので、貼る前の状態に戻しました（元: %s）" % e)
    rt.redrawViews()
    return rep


def _apply_animation_body(data, nodes, by_name, frames, rep, tops):
    """apply_animation の書き込み（失敗したら例外。戻すのは呼び出し側）。theHold で囲み、失敗なら Cancel（元に戻す）"""
    hold = False
    try:
        # ほかの hold が開いたまま（3dsmaxbatch の読み込みの後など）だと、Cancel が貼る前の操作（名前の付け直しなど）まで戻してしまった
        # （X13 で実測: ノードの名前が変わった）。開いていないときだけ使い、開いているときは写しで戻す
        if not rt.theHold.Holding():
            rt.theHold.Begin()
            hold = True
        else:
            core.log("動きだけ貼る: ほかの元に戻すの記録が開いているので、止まったときは貼る前の写しで戻します")
    except Exception:
        pass
    ok = False
    try:
        _apply_animation_write(data, nodes, by_name, frames, rep, tops)
        ok = True
    finally:
        if hold:
            try:
                if ok:
                    rt.theHold.Accept("Stock Paste USD: 動き")
                else:
                    rt.theHold.Cancel()
            except Exception as e:
                core.log("theHold を閉じられません: %s" % e)
    return rep


def _apply_animation_write(data, nodes, by_name, frames, rep, tops):
    if True:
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
            # ボーンも、オブジェクトの動きと同じく「そのままの名前 → 記号を落とした名前（nkey）」の順で探す
            look = lambda nm: by_name.get(nm) or by_name.get(usdkit.nkey(nm))
            found = {i: look(nm) for i, nm in enumerate(S["joints"]) if look(nm) is not None}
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
            # ボーンの向きの違い（Max で作ったボーンと USD のジョイント）の補正。ボーンのバインド時の姿勢は Skin が覚えているので
            # それを使う（今の姿勢をバインドとみなすと、動きの付いたキャラ・途中の姿勢のキャラで何 m もずれた。2026-12-19 X08 で再現）。
            # Skin に使われていないボーンだけ今の姿勢を使う
            skin_bind = _skin_bind_tms(nodes, list(found.values()))
            corr = {i: ((skin_bind.get(int(rt.getHandleByAnim(found[i]))) or found[i].transform) * R0i * rt.inverse(bind[i]))
                    if bind else rt.Matrix3(1) for i in found}
            # フレームごとの計算と書き込みは MAXScript の中で行う（中身は前と同じ: A = ローカル × 親の A、骨 = corr × A × 基準）。
            # Python から骨 1 本ずつ書くと、284 本 × 120 フレームで 8 秒かかった（pymxs の行き来。2026-12-19 実測）
            set_ctx, do_frame = _skel_frame_fns()
            set_ctx([found.get(i) for i in range(n)], [corr.get(i) for i in range(n)],
                    [(p + 1) if p >= 0 else 0 for p in S["parents"]], [i + 1 for i in sorted(found)], ref)   # 親が先
            try:
                for k, f in enumerate(frames):
                    Lk = S["local"][k]
                    do_frame([float(v) for i in range(n) for r in Lk[i][:4] for v in r[:3]], float(f))
            finally:
                set_ctx([], [], [], [], None)     # 途中で止まっても、MAXScript のグローバルにノードを残さない（Codex 通し点検 1219 No.7）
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
