# -*- coding: utf-8 -*-
"""
Houdini アダプタ（オブジェクトレベル /obj で使う）

  ペースト: /obj に Geometry を作り、USD Import SOP でポリゴンとして展開。
            マテリアルは /mat に MaterialX Standard Surface（mtlxstandard_surface + mtlximage）で作る。
  ストック: 選択した /obj ノードを Scene Import LOP → USD ROP で書き出す。
            ※ Houdini Apprentice は .usd を書き出せない（.usdnc になる）ため、ストックは Indie / Core / FX が必要。
"""
from __future__ import annotations

import os
import re

import hou

from . import core, usdkit

NAME = "houdini"
MATERIAL_TARGETS = []
_LAST_PASTE = []

# 共通パラメータ → mtlxstandard_surface のパラメータ / 入力名
_STD = {
    "base_weight": "base", "base_color": "base_color", "metalness": "metalness",
    "diffuse_roughness": "diffuse_roughness", "specular_weight": "specular", "specular_color": "specular_color",
    "specular_roughness": "specular_roughness", "specular_ior": "specular_IOR",
    "transmission_weight": "transmission", "transmission_color": "transmission_color",
    "coat_weight": "coat", "coat_color": "coat_color", "coat_roughness": "coat_roughness",
    "sheen_weight": "sheen", "sheen_color": "sheen_color", "sheen_roughness": "sheen_roughness",
    "emission_weight": "emission", "emission_color": "emission_color", "opacity": "opacity",
}
# Principled Shader（旧来のマテリアル）: (値, テクスチャ有効, テクスチャ)
_PRINCIPLED = {
    "base_color": ("basecolor", "basecolor_useTexture", "basecolor_texture"),
    "specular_roughness": ("rough", "rough_useTexture", "rough_texture"),
    "metalness": ("metallic", "metallic_useTexture", "metallic_texture"),
    "specular_ior": ("ior", None, None),
    "emission_color": ("emitcolor", "emitcolor_useTexture", "emitcolor_texture"),
    "emission_weight": ("emitint", None, None),
    "opacity": ("opac", None, None),
}


def label():
    return "Houdini %d.%d" % hou.applicationVersion()[:2]


def scene_name():
    return os.path.basename(hou.hipFile.name()) or "untitled"


def up_and_mpu():
    try:
        return "Y", 1.0 / hou.scaleFromMKS("m1")
    except Exception:
        return "Y", 1.0


def working_space():
    try:
        cs = usdkit.norm_cs(hou.Color.ocio_spaces and hou.Color.ocio_defaultRole("scene_linear") or "")
    except Exception:
        cs = None
    return cs if cs in ("acescg", "lin_rec709") else "acescg"


def main_window():
    try:
        return hou.qt.mainWindow()
    except Exception:
        return None


def notify(text, error=False, big=False):
    try:
        if hou.isUIAvailable():
            hou.ui.setStatusMessage("Stock USD: " + text,
                                    severity=hou.severityType.Error if error else hou.severityType.Message)
            from . import ui
            ui.toast(text, error)
    except Exception:
        pass


def _selected():
    return [n for n in hou.selectedNodes() if n.type().category() == hou.objNodeTypeCategory()]


def selection_names():
    return [n.name() for n in _selected()]


# --------------------------------------------------------------------------------------
# 書き出し
# --------------------------------------------------------------------------------------
def _parm(node, name, default=None):
    p = node.parm(name)
    return p.eval() if p is not None else default


def _color(node, name):
    t = node.parmTuple(name)
    return [float(x) for x in t.eval()[:3]] if t is not None and len(t) >= 3 else None


def _mtlx_tex(inp_node):
    """mtlxstandard_surface の入力につながった mtlximage（途中の mtlxnormalmap などは通過）"""
    n, depth = inp_node, 0
    while n is not None and depth < 6:
        if n.type().name().startswith("mtlximage") or n.type().name().startswith("mtlxtiledimage"):
            f = n.parm("file").unexpandedString() if n.parm("file") else ""
            if not f:
                return None
            T = {"file": hou.text.expandString(f).replace("\\", "/")}
            cs = usdkit.norm_cs(_parm(n, "filecolorspace", ""))
            if cs:
                T["cs"] = cs
            return T
        ins = [i for i in n.inputs() if i is not None]
        n, depth = (ins[0] if ins else None), depth + 1
    return None


def extract_material(node):
    tn = node.type().name()
    cm = {"name": node.name(), "source_type": tn}
    if tn.startswith("mtlxstandard_surface"):
        cm["model"] = "standard_surface"
        names = list(node.inputNames())
        for key, pn in _STD.items():
            is_color = usdkit.KIND[key] == "c"
            v = _color(node, pn) if is_color else _parm(node, pn)
            if v is None and pn == "opacity":
                c = _color(node, pn)
                v = c[0] if c else None
            P = {}
            if v is not None:
                P["value"] = v if is_color else float(v)
            if pn in names:
                src = node.inputs()[names.index(pn)] if names.index(pn) < len(node.inputs()) else None
                T = _mtlx_tex(src) if src is not None else None
                if T:
                    T["ch"] = "rgb" if is_color else "r"
                    P["tex"] = T
            if P:
                cm[key] = P
        if "normal" in names and names.index("normal") < len(node.inputs()):
            src = node.inputs()[names.index("normal")]
            T = _mtlx_tex(src) if src is not None else None
            if T:
                T["cs"], T["ch"] = "raw", "rgb"
                cm["normal"] = {"tex": T, "strength": 1.0, "flip_y": False}
        return cm
    if tn.startswith("principledshader"):
        cm["model"] = "principled"
        for key, (pv, use, tex) in _PRINCIPLED.items():
            is_color = usdkit.KIND[key] == "c"
            v = _color(node, pv) if is_color else _parm(node, pv)
            P = {}
            if v is not None:
                P["value"] = v if is_color else float(v)
            if use and _parm(node, use) and _parm(node, tex):
                P["tex"] = {"file": _parm(node, tex).replace("\\", "/"), "ch": "rgb" if is_color else "r"}
            if P:
                cm[key] = P
        if _parm(node, "baseBumpAndNormal_enable") and _parm(node, "baseNormal_texture"):
            cm["normal"] = {"tex": {"file": _parm(node, "baseNormal_texture").replace("\\", "/"), "cs": "raw", "ch": "rgb"},
                            "strength": float(_parm(node, "baseNormal_scale", 1.0)), "flip_y": False}
        return cm
    return None


def _materials_of(nodes):
    paths = set()
    for n in nodes:
        p = _parm(n, "shop_materialpath", "")
        if p:
            paths.add(p)
        try:
            geo = n.displayNode().geometry() if n.displayNode() else None
            a = geo.findPrimAttrib("shop_materialpath") if geo else None
            if a:
                paths.update(s for s in a.strings() if s)
        except Exception:
            pass
    out = {}
    for p in paths:
        m = hou.node(p) or (nodes[0].node(p) if nodes else None)
        if m is None:
            continue
        if m.type().name() not in ("mtlxstandard_surface",) and not m.type().name().startswith("principledshader"):
            kids = [c for c in m.allSubChildren() if c.type().name().startswith("mtlxstandard_surface")]
            src = kids[0] if kids else None
        else:
            src = m
        if src is not None:
            cm = extract_material(src)
            if cm:
                cm["name"] = m.name()
                out[m.name()] = cm
    return out


def export_usd(path, o):
    nodes = _selected()
    net = hou.node("/obj").createNode("lopnet", "stockPasteUSD_export_tmp")
    try:
        si = net.createNode("sceneimport")
        si.parm("objects").set(" ".join(n.path() for n in nodes))
        rop = net.createNode("usd_rop")
        rop.setInput(0, si)
        rop.parm("lopoutput").set(path.replace("\\", "/"))
        if o.get("animation"):
            rop.parm("trange").set(1)
        rop.parm("execute").pressButton()
    finally:
        net.destroy()
    if not os.path.isfile(path):
        nc = os.path.splitext(path)[0] + ".usdnc"
        if os.path.isfile(nc):
            os.remove(nc)
            raise RuntimeError("Houdini Apprentice / Education は .usd を書き出せません（.usdnc になります）。"
                               "ストックには Indie / Core / FX ライセンスが必要です。ペーストは使えます。")
    return _materials_of(nodes) if o.get("materials") else {}


# --------------------------------------------------------------------------------------
# マテリアルの組み立て（共通マテリアル → MaterialX Standard Surface）
# --------------------------------------------------------------------------------------
_CS = {"srgb_texture": ["srgb_texture", "sRGB - Texture", "sRGB"], "raw": ["Raw", "raw", "Utility - Raw"],
       "acescg": ["ACEScg"], "lin_rec709": ["lin_rec709", "Linear Rec.709 (sRGB)"]}


def _set_menu(parm, candidates):
    if parm is None:
        return
    try:
        items = list(parm.menuItems())
    except Exception:
        items = []
    for c in candidates:
        if not items or c in items:
            try:
                parm.set(c)
                return
            except Exception:
                continue


def build_material(matnet, cm, cache):
    surf = matnet.createNode("mtlxstandard_surface", core.sanitize(cm.get("name") or "material"))
    names = list(surf.inputNames())

    def image(T, sig, data):
        key = (T.get("file"), T.get("cs"), sig)
        if key in cache:
            return cache[key]
        n = matnet.createNode("mtlximage", re.sub(r"\W", "_", os.path.basename(T.get("file", "tex")).split(".")[0]))
        _set_menu(n.parm("signature"), [sig])
        n.parm("file").set(T.get("file", ""))
        token = T.get("cs") or ("raw" if data else "srgb_texture")
        _set_menu(n.parm("filecolorspace"), _CS.get(token, [token[5:] if token.startswith("ocio:") else token]))
        cache[key] = n
        return n

    for key, pn in _STD.items():
        P = cm.get(key)
        if not P:
            continue
        is_color = usdkit.KIND[key] == "c"
        v = P.get("value")
        if v is not None:
            try:
                t = surf.parmTuple(pn)
                if t is not None and len(t) >= 3:
                    c = list(v)[:3] if is_color else [float(v)] * 3
                    t.set(c + [1.0] * (len(t) - 3))
                elif surf.parm(pn) is not None:
                    surf.parm(pn).set(float(v[0] if is_color else v))
            except Exception:
                pass
        T = P.get("tex")
        if T and pn in names:
            color_in = surf.parmTuple(pn) is not None and len(surf.parmTuple(pn)) >= 3
            img = image(T, "color3" if color_in else "float", not is_color)
            surf.setInput(names.index(pn), img, 0)
    n = cm.get("normal")
    if n and n.get("tex") and "normal" in names:
        img = image(dict(n["tex"], cs="raw"), "vector3", True)
        nm = matnet.createNode("mtlxnormalmap")
        nm.setInput(0, img, 0)
        if nm.parm("scale") is not None:
            nm.parm("scale").set(float(n.get("strength", 1.0)))
        surf.setInput(names.index("normal"), nm, 0)
    try:
        surf.setMaterialFlag(True)
    except Exception:
        pass
    return surf


# --------------------------------------------------------------------------------------
# 読み込み
# --------------------------------------------------------------------------------------
def import_usd(path, mats, o):
    global _LAST_PASTE
    stock = o.get("stock")
    base = core.sanitize(stock.name if stock else "stock")
    obj = hou.node("/obj")
    created = []
    with hou.undos.group("Stock Paste USD"):
        geo = obj.createNode("geo", base)
        created.append(geo)
        for c in geo.children():
            c.destroy()
        imp = geo.createNode("usdimport", "usd_import")
        imp.parm("filepath1").set(path.replace("\\", "/"))
        imp.parm("input_unpack").set(1)
        imp.parm("unpack_geomtype").set(1)
        if not o.get("animation"):
            # 一時ファイルを消しても形状が残るよう、読み込んだ結果を固定する
            last = geo.createNode("stash", "geometry")
            last.setInput(0, imp)
        else:
            last = imp
        if mats:
            matnet = geo.createNode("matnet", "materials")
            cache, built = {}, {}
            g = imp.geometry()
            a = g.findPrimAttrib("usdmaterialpath") if g else None
            for mp in (a.strings() if a else []):
                cm = mats.get(usdkit.nkey(mp.rsplit("/", 1)[-1]))
                if cm and mp not in built:
                    try:
                        built[mp] = build_material(matnet, cm, cache).path()
                    except Exception as e:
                        core.log("マテリアルを組み立てられません %s: %s" % (mp, e))
            matnet.layoutChildren()
            if built:
                w = geo.createNode("attribwrangle", "assign_materials")
                w.setInput(0, last)
                w.parm("class").set(1)
                code = "".join('if (s@usdmaterialpath == "%s") s@shop_materialpath = "%s";\n' % (k, v)
                               for k, v in built.items())
                w.parm("snippet").set(code)
                last = w
        if last.type().name() == "stash" or (last.inputs() and last.inputs()[0].type().name() == "stash"):
            st = last if last.type().name() == "stash" else last.inputs()[0]
            try:
                st.parm("stashinput").pressButton()
                st.setInput(0, None)
                imp.destroy()
            except Exception:
                pass
        out = geo.createNode("output", "OUT")
        out.setInput(0, last)
        out.setDisplayFlag(True)
        out.setRenderFlag(True)
        geo.layoutChildren()
        geo.moveToGoodPosition()
        if o.get("lights"):
            try:
                created += create_lights(o["lights"], o)
            except Exception as e:
                core.log("ライトを作れません: %s" % e)
        geo.setSelected(True, clear_all_selected=True)
    _LAST_PASTE = [n.path() for n in created]
    return [n.name() for n in created]


# --------------------------------------------------------------------------------------
# ライト（/obj の hlight / envlight）。※ ライセンスが無く動作を確かめていない
#   hlight は -Z を照らす（UsdLux と同じ）。強さは UsdLux（Karma）と同じ意味で入れる:
#   面光源・球 = 放射輝度（normalizearea オフ）、点・スポット = 放射強度（シーン単位）、平行光源 = 照度、envlight = 倍率
# --------------------------------------------------------------------------------------
def _try_set(node, names, value):
    for n in names:
        p = node.parmTuple(n) if isinstance(value, (list, tuple)) else node.parm(n)
        if p is not None:
            try:
                p.set(value)
                return True
            except Exception:
                pass
    return False


def create_lights(ls, o):
    from . import lights
    obj = hou.node("/obj")
    up, mpu = up_and_mpu()
    made, skipped = [], []
    for l in ls:
        try:
            t = l["type"]
            name = core.sanitize(l["name"]) or "light"
            if t == "mesh":
                skipped.append(name)
                continue
            if t == "dome":
                n = obj.createNode("envlight", name)
                if l.get("texture"):
                    _try_set(n, ("env_map",), l["texture"].replace("\\", "/"))
                _try_set(n, ("light_intensity",), float(l["q"]))
                _try_set(n, ("light_color",), lights.final_color(l))
                _try_set(n, ("light_contribprimary", "contribprimary"), 1 if l.get("camera", True) else 0)
            else:
                n = obj.createNode("hlight::2.0", name) if hou.nodeType(hou.objNodeTypeCategory(), "hlight::2.0") else obj.createNode("hlight", name)
                v = lights.arnold_values(l, mpu)          # Arnold と同じ式（intensity·2^exposure、点はシーン単位の放射強度）
                if t == "distant":
                    _try_set(n, ("light_type",), "distant")
                elif t == "rect":
                    _try_set(n, ("light_type",), "grid")
                    _try_set(n, ("areasize",), [l["width"] / mpu, l["height"] / mpu])
                elif t == "disk":
                    _try_set(n, ("light_type",), "disk")
                    _try_set(n, ("areasize",), [2 * l["radius"] / mpu, 2 * l["radius"] / mpu])
                elif t == "cylinder":
                    _try_set(n, ("light_type",), "tube")
                    _try_set(n, ("areasize",), [l["length"] / mpu, 2 * l["radius"] / mpu])
                elif l.get("point") or not l.get("radius"):
                    _try_set(n, ("light_type",), "point")
                else:
                    _try_set(n, ("light_type",), "sphere")
                    _try_set(n, ("areasize",), [2 * l["radius"] / mpu, 2 * l["radius"] / mpu])
                    v = {"intensity": l["q"] / 2.0 ** float(l.get("exposure") or 0.0), "exposure": l.get("exposure") or 0.0}
                _try_set(n, ("normalizearea",), 0)
                _try_set(n, ("light_intensity",), float(v["intensity"]))
                _try_set(n, ("light_exposure",), float(v["exposure"]))
                _try_set(n, ("light_color",), lights.final_color(l))
                if l.get("spot"):
                    inner, outer = lights.spot_inner_outer(l["spot"])
                    _try_set(n, ("coneenable",), 1)
                    _try_set(n, ("coneangle",), 2.0 * outer)
                    _try_set(n, ("conedelta",), outer - inner)
                if l.get("ies"):
                    _try_set(n, ("areamap", "light_iesfile", "ies_file"), l["ies"]["file"].replace("\\", "/"))
                _try_set(n, ("shadow_type",), "raytrace" if l.get("shadow", True) else "off")
                _try_set(n, ("light_contribprimary", "contribprimary"), 1 if l.get("camera", True) else 0)
            W = l["world"][0][1]
            n.setWorldTransform(hou.Matrix4([[float(x) for x in r] for r in W]))
            if len(l["world"]) > 1:
                core.log("Houdini: ライト %s の動きは最初のフレームだけです" % name)
            made.append(n)
        except Exception as e:
            core.log("ライトを作れません %s: %s" % (l.get("name"), e))
            skipped.append(l.get("name"))
    if made:
        core.log("ライトを作りました: %d 個（Houdini は未確認）" % len(made))
    if skipped:
        core.notify("作れなかったライト（メッシュライトなど）: %s" % ", ".join(str(s) for s in skipped[:5]), error=True)
    return made


# --------------------------------------------------------------------------------------
# 起動
# --------------------------------------------------------------------------------------
def show_window():
    from . import ui
    return ui.show_window()


def startup():
    core.init(__import__(__name__, fromlist=["x"]))
