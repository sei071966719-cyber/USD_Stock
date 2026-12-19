# -*- coding: utf-8 -*-
"""Maya アダプタ"""
from __future__ import annotations

import math
import os
import re
import shutil
import time

import maya.cmds as cmds

from . import core, rigbake, usdkit
from .matlang import dict_std, schema as matlang

NAME = "maya"
POINT_CACHE = True      # 頂点アニメーションは pxrUsdPointBasedDeformerNode で USD から直接読む（core.prepare_import の point_cache）
MATERIAL_TARGETS = ["auto", "standardSurface", "openPBRSurface", "aiStandardSurface", "VRayMtl"]
USD_LENS_MM = True      # Maya USD の読み込みは、カメラのレンズの値をステージの単位に関係なく mm として読む
ASCII_NAMES_ONLY = True  # ノード名に全角を使えない（「set1」などになる）。全角の名前のマテリアルは「__U」の形にして読む（prepare_import）
MENU = "stockPasteUSDMenu"
RIG_BAKE = True         # コンストレイン・IK で動くリグのジョイントを焼き込める（rigbake。UI に「焼込」の選択を出す）

_STD = {
    "base_weight": "base", "base_color": "baseColor", "metalness": "metalness",
    "diffuse_roughness": "diffuseRoughness", "specular_weight": "specular", "specular_color": "specularColor",
    "specular_roughness": "specularRoughness", "specular_ior": "specularIOR",
    "transmission_weight": "transmission", "transmission_color": "transmissionColor",
    "coat_weight": "coat", "coat_color": "coatColor", "coat_roughness": "coatRoughness",
    "sheen_weight": "sheen", "sheen_color": "sheenColor", "sheen_roughness": "sheenRoughness",
    "emission_weight": "emission", "emission_color": "emissionColor", "opacity": "opacity",
}
_OPBR = {
    "base_weight": "baseWeight", "base_color": "baseColor", "metalness": "baseMetalness",
    "diffuse_roughness": "baseDiffuseRoughness", "specular_weight": "specularWeight",
    "specular_color": "specularColor", "specular_roughness": "specularRoughness", "specular_ior": "specularIOR",
    "transmission_weight": "transmissionWeight", "transmission_color": "transmissionColor",
    "coat_weight": "coatWeight", "coat_color": "coatColor", "coat_roughness": "coatRoughness",
    "sheen_weight": "fuzzWeight", "sheen_color": "fuzzColor", "sheen_roughness": "fuzzRoughness",
    "emission_weight": "emissionLuminance", "emission_color": "emissionColor", "opacity": "geometryOpacity",
}
_PREVIEW = {
    "base_color": "diffuseColor", "metalness": "metallic", "specular_roughness": "roughness",
    "specular_ior": "ior", "coat_weight": "clearcoat", "coat_roughness": "clearcoatRoughness",
    "emission_color": "emissiveColor", "opacity": "opacity",
}
_LEGACY = {"base_weight": "diffuse", "base_color": "color", "emission_color": "incandescence"}
# V-Ray の VRayMtl（V-Ray for Maya）。光沢は「Use Roughness」オンならラフネス、オフならグロス（1 - ラフネス）
_VRAY = {
    "base_weight": "diffuseColorAmount", "base_color": "color", "diffuse_roughness": "roughnessAmount",
    "metalness": "metalness", "specular_weight": "reflectionColorAmount", "specular_color": "reflectionColor",
    "specular_roughness": "reflectionGlossiness", "specular_ior": "fresnelIOR",
    "transmission_weight": "refractionColorAmount", "transmission_color": "refractionColor",
    "coat_weight": "coatColorAmount", "coat_color": "coatColor", "coat_roughness": "coatGlossiness",
    "sheen_weight": "sheenColorAmount", "sheen_color": "sheenColor", "sheen_roughness": "sheenGlossiness",
    "emission_color": "illumColor", "opacity": "opacityMap",
}
_VRAY_SSS = {"base_color": "subsurfaceColor", "specular_color": "reflection", "specular_weight": "reflectionAmount",
             "specular_roughness": "glossiness", "specular_ior": "ior"}
_VRAY_TYPES = ("VRayMtl", "VRayFastSSS2")
TABLES = {
    "standardSurface": (_STD, "standard_surface"), "aiStandardSurface": (_STD, "standard_surface"),
    "openPBRSurface": (_OPBR, "openpbr"), "usdPreviewSurface": (_PREVIEW, "preview"),
    "lambert": (_LEGACY, "legacy"), "blinn": (_LEGACY, "legacy"), "phong": (_LEGACY, "legacy"),
    "phongE": (_LEGACY, "legacy"), "VRayMtl": (_VRAY, "standard_surface"),
    # V-Ray の肌（Fast SSS2）: サブサーフェスの色をベースカラー、反射はそのまま（他のツールでは SSS 無しの近い見え方）
    "VRayFastSSS2": (_VRAY_SSS, "standard_surface"),
    # Arnold の Flat（ライティングなし）と Toon も、ベースカラーなどを引き継ぐ
    "aiFlat": ({"base_color": "color"}, "flat"),
    "aiToon": ({"base_weight": "base", "base_color": "baseColor", "specular_roughness": "specularRoughness",
                "emission_weight": "emission", "emission_color": "emissionColor"}, "standard_surface"),
}
# OpenPBR の emission_luminance(nit) と standard surface の emission の換算（出典は matlang/units.py）
OPBR_EMISSION_SCALE = matlang.units.DISPLAY_NITS_PER_UNIT
# テクスチャまでの途中にあってよいノード: {ノード種別: たどる入力}
_PASS = {
    "aiNormalMap": "input", "bump2d": "bumpValue", "aiBump2d": "bumpMap", "aiColorCorrect": "input",
    "colorCorrect": "inColor", "gammaCorrect": "value", "reverse": "input", "luminance": "value",
    "remapColor": "color", "remapHsv": "color", "aiMultiply": "input1", "multiplyDivide": "input1",
    "aiRange": "input", "aiColorToFloat": "input", "aiFloatToRgb": "r", "colorMath": "colorA",
    "floatMath": "floatA", "aiLayerRgba": "input1", "aiComposite": "A",
}
_INVERTERS = ("reverse", "aiComplement")
# file ノードの「アルファはルミナンス」をオンにするマップ（ノーマルは入れない）
LUMINANCE_KEYS = ("base_color", "metalness", "specular_roughness")

_CH = {"outColor": "rgb", "outColorR": "r", "outColorG": "g", "outColorB": "b", "outTransparency": "a"}


# --------------------------------------------------------------------------------------
# 基本情報
# --------------------------------------------------------------------------------------
def label():
    return "Maya %s" % cmds.about(version=True)


def scene_name():
    try:
        return cmds.file(q=True, sceneName=True, shortName=True) or "untitled"
    except Exception:
        return "untitled"


def texture_search_dirs():
    """見つからないテクスチャを探す場所: プロジェクト（ワークスペース）と sourceimages、シーンのフォルダとその親"""
    out = []
    try:
        ws = cmds.workspace(q=True, rootDirectory=True)
        out += [ws, os.path.join(ws, "sourceimages")]
    except Exception:
        pass
    sn = cmds.file(q=True, sceneName=True) or ""
    if sn:
        d = os.path.dirname(sn)
        out += [d, os.path.dirname(d), os.path.join(os.path.dirname(d), "sourceimages")]
    return out


def up_and_mpu():
    unit = {"mm": 0.001, "cm": 0.01, "m": 1.0, "km": 1000.0, "in": 0.0254, "ft": 0.3048, "yd": 0.9144,
            "mi": 1609.344}
    return cmds.upAxis(q=True, axis=True).upper(), unit.get(cmds.currentUnit(q=True, linear=True), 0.01)


def working_space():
    try:
        if not cmds.colorManagementPrefs(q=True, cmEnabled=True):
            return "lin_rec709"
        cs = usdkit.norm_cs(cmds.colorManagementPrefs(q=True, renderingSpaceName=True))
        return cs if cs in ("acescg", "lin_rec709") else "lin_rec709"
    except Exception:
        return "lin_rec709"


def main_window():
    Q = core.qt()
    try:
        import maya.OpenMayaUI as omui
        try:
            from shiboken6 import wrapInstance
        except Exception:
            from shiboken2 import wrapInstance
        ptr = omui.MQtUtil.mainWindow()
        return wrapInstance(int(ptr), Q[2].QWidget) if (ptr and Q) else None
    except Exception:
        return None


def notify(text, error=False, big=False):
    try:
        cmds.inViewMessage(amg='<span style="color:%s;">Stock USD</span>  %s' % ("#ff6b6b" if error else "#7fe0c4", text),
                           pos="topCenter", fade=True, fadeStayTime=2500 if big else 1500, dragKill=True)
    except Exception:
        pass


def _ensure_usd():
    if not cmds.pluginInfo("mayaUsdPlugin", q=True, loaded=True):
        cmds.loadPlugin("mayaUsdPlugin", quiet=True)


def _call_usd(cmd, kw):
    """
    Maya USD プラグインはバージョンによって使えるオプションが違う。
    「知らないオプション」と言われたら、それを外してやり直す（古い Maya でも動くように）。
    """
    kw = dict(kw)
    for _ in range(len(kw)):
        try:
            return cmd(**kw)
        except TypeError as e:
            # エラー文は Maya の表示言語で変わる（英語 "Invalid flag 'x'" / 日本語「無効なフラグ 'x'」）ので、
            # 文言ではなく引用符の中のオプション名で判断する
            bad = [n for n in re.findall(r"'(\w+)'", str(e)) if n in kw and n != "file"]
            if not bad:
                raise
            core.log("この Maya では使えないオプションを外しました: %s" % bad[0])
            kw.pop(bad[0])
    return cmd(**kw)


def _roots():
    nodes = []
    for n in cmds.ls(sl=True, long=True, objectsOnly=True) or []:
        if cmds.objectType(n, isAType="shape"):
            p = cmds.listRelatives(n, parent=True, fullPath=True)
            n = p[0] if p else None
        if n and cmds.objectType(n, isAType="transform") and n not in nodes:
            nodes.append(n)
    # 選んだものの中で、ほかの選んだものの子孫になっているものは外す（親をたどって集合で調べる。大きな背景でも速い）
    sel = set(nodes)
    out = []
    for n in nodes:
        parts = n.split("|")
        if not any("|".join(parts[:i]) in sel for i in range(2, len(parts))):
            out.append(n)
    return out


def selection_names():
    return [r.split("|")[-1] for r in _roots()]


# --------------------------------------------------------------------------------------
# マテリアルの読み取り（Maya → 共通マテリアル）
# --------------------------------------------------------------------------------------
def _file_tex(node, attr):
    path = None
    for a in ("computedFileTextureNamePattern", "fileTextureName"):
        try:
            path = cmds.getAttr(node + "." + a)
        except Exception:
            path = None
        if path:
            break
    if not path:
        return None
    T = {"file": path.replace("\\", "/")}
    try:
        if cmds.getAttr(node + ".invert"):
            T["invert"] = True
    except Exception:
        pass
    try:
        cs = usdkit.norm_cs(cmds.getAttr(node + ".colorSpace"))
        if cs:
            T["cs"] = cs
    except Exception:
        pass
    if attr == "outAlpha":
        T["ch"] = "lum" if cmds.getAttr(node + ".alphaIsLuminance") else "a"
    else:
        T["ch"] = _CH.get(attr, "rgb")
    p2d = cmds.listConnections(node + ".uvCoord", s=True, d=False, type="place2dTexture") or []
    if p2d:
        rep = cmds.getAttr(p2d[0] + ".repeatUV")[0]
        off = cmds.getAttr(p2d[0] + ".offset")[0]
        rot = cmds.getAttr(p2d[0] + ".rotateUV")
        if tuple(rep) != (1.0, 1.0):
            T["scale"] = [rep[0], rep[1]]
        if tuple(off) != (0.0, 0.0):
            T["offset"] = [off[0], off[1]]
        if rot:
            T["rot"] = rot
    return T


def _trace(plug, depth=0):
    """plug の上流をたどって file テクスチャを探す"""
    src = cmds.listConnections(plug, s=True, d=False, plugs=True) or []
    if not src or depth > 8:
        return None
    node, _, attr = src[0].partition(".")
    nt = cmds.nodeType(node)
    if nt == "file":
        return _file_tex(node, attr)
    if nt == "aiImage":
        f = cmds.getAttr(node + ".filename")
        return {"file": f.replace("\\", "/"), "cs": usdkit.norm_cs(cmds.getAttr(node + ".colorSpace")), "ch": "rgb"} if f else None
    nxt = _PASS.get(nt)
    if nxt and cmds.attributeQuery(nxt, node=node, exists=True):
        T = _trace(node + "." + nxt, depth + 1)
        if T:
            if nt in _INVERTERS:
                T["invert"] = not T.get("invert")
            return T
    for f in cmds.listConnections(node, s=True, d=False, type="file") or []:
        return _file_tex(f, "outColor")
    return None


# --------------------------------------------------------------------------------------
# ノード層（共通言語 v2 の graph）: Maya の加工ノード → 語彙
#   読めないノード・読めない設定は spu:bake にして、ストック時にこの Maya で焼く（convertSolidTx）
# --------------------------------------------------------------------------------------
_LAYER_MODE = {0: "over", 1: "over", 4: "add", 5: "subtract", 6: "multiply", 7: "difference", 8: "lighten", 9: "darken"}
_RAMP_INTERP = {0: "constant", 1: "linear", 4: "smooth"}
_CHILD = {"R": 0, "G": 1, "B": 2, "X": 0, "Y": 1, "Z": 2}


def _g_input(node, attr, depth):
    """入力 1 つ: つながっていればその先のグラフ、つながっていなければ値"""
    plug = node + "." + attr
    if cmds.listConnections(plug, s=True, d=False):
        return _graph(plug, depth + 1)
    v = cmds.getAttr(plug)
    if isinstance(v, (list, tuple)) and v and isinstance(v[0], (list, tuple)):
        v = v[0]
    return [float(x) for x in v][:3] if isinstance(v, (list, tuple)) else float(v)


def _bake_node(src):
    return {"type": "spu:bake", "source": "maya:%s" % cmds.nodeType(src.split(".")[0]), "plug": src}


def _graph(plug, depth=0):
    """plug の上流を語彙の木にする。つながっていなければ None"""
    src = cmds.listConnections(plug, s=True, d=False, plugs=True) or []
    if not src or depth > 12:
        return None
    src = src[0]
    node, _, attr = src.partition(".")
    nt = cmds.nodeType(node)
    base = attr.rstrip("RGBXYZ") if attr[-1:] in _CHILD and len(attr) > 1 else attr
    idx = _CHILD.get(attr[-1:]) if base != attr else None
    out = None
    if nt == "file":
        T = _file_tex(node, attr)
        return {"type": "image", "tex": T} if T else None
    if nt == "ramp" and base == "outColor":
        rt_ = cmds.getAttr(node + ".type")
        interp = _RAMP_INTERP.get(cmds.getAttr(node + ".interpolation"))
        if rt_ in (0, 1) and interp:
            keys = []
            for i in cmds.getAttr(node + ".colorEntryList", multiIndices=True) or []:
                e = "%s.colorEntryList[%d]" % (node, i)
                if cmds.listConnections(e + ".color", s=True, d=False):
                    return _bake_node(src)      # キーの色にテクスチャ: 焼く
                keys.append([float(cmds.getAttr(e + ".position")), [float(x) for x in cmds.getAttr(e + ".color")[0]]])
            out = {"type": "spu:ramp", "in": {"type": "texcoord", "index": 1 if rt_ == 0 else 0},
                   "keys": sorted(keys, key=lambda k: k[0]), "interp": interp}
            p2d = cmds.listConnections(node + ".uvCoord", s=True, d=False, type="place2dTexture") or []
            if p2d and (tuple(cmds.getAttr(p2d[0] + ".repeatUV")[0]) != (1.0, 1.0) or cmds.getAttr(p2d[0] + ".rotateUV")
                        or tuple(cmds.getAttr(p2d[0] + ".offset")[0]) != (0.0, 0.0)):
                return _bake_node(src)
    elif nt == "colorCorrect" and base == "outColor":
        g = _g_input(node, "inColor", depth)
        h, s, v = (cmds.getAttr(node + "." + a) for a in ("hueShift", "satGain", "valGain"))
        if abs(h) > 1e-6 or abs(s - 1) > 1e-6 or abs(v - 1) > 1e-6:
            g = {"type": "hsvadjust", "in": g, "amount": [float(h) / 360.0, float(s), float(v)]}
            if working_space() != "lin_rec709":
                g["space"] = working_space()        # HSV は作業色空間で計算される（実測）
        gain = [float(x) for x in cmds.getAttr(node + ".colGain")[0]]
        off = [float(x) for x in cmds.getAttr(node + ".colOffset")[0]]
        if any(abs(x - 1) > 1e-6 for x in gain):
            g = {"type": "multiply", "in1": g, "in2": gain}
        if any(abs(x) > 1e-6 for x in off):
            g = {"type": "add", "in1": g, "in2": off}
        if cmds.getAttr(node + ".colClamp"):
            g = {"type": "clamp", "in": g, "low": [float(x) for x in cmds.getAttr(node + ".clampMin")[0]],
                 "high": [float(x) for x in cmds.getAttr(node + ".clampMax")[0]]}
        out = g
    elif nt == "layeredTexture" and base == "outColor":
        layers = []
        for i in reversed(cmds.getAttr(node + ".inputs", multiIndices=True) or []):     # Maya は [0] が一番上
            e = "%s.inputs[%d]" % (node, i)
            if not cmds.getAttr(e + ".isVisible"):
                continue
            mode = _LAYER_MODE.get(cmds.getAttr(e + ".blendMode"))
            if mode is None:
                return _bake_node(src)
            alpha = 1.0 if cmds.getAttr(e + ".blendMode") == 0 else _g_input(node, "inputs[%d].alpha" % i, depth)
            layers.append({"in": _g_input(node, "inputs[%d].color" % i, depth), "alpha": alpha, "mode": mode})
        out = {"type": "spu:layer", "layers": layers}
    elif nt == "reverse":
        out = {"type": "invert", "in": _g_input(node, "input", depth)}
    elif nt == "multiplyDivide" and cmds.getAttr(node + ".operation") in (0, 1):
        out = _g_input(node, "input1", depth) if cmds.getAttr(node + ".operation") == 0 else \
            {"type": "multiply", "in1": _g_input(node, "input1", depth), "in2": _g_input(node, "input2", depth)}
    elif nt == "plusMinusAverage" and cmds.getAttr(node + ".operation") in (1, 2) and base == "output3D":
        ins = cmds.getAttr(node + ".input3D", multiIndices=True) or []
        if len(ins) == 2:
            out = {"type": "add" if cmds.getAttr(node + ".operation") == 1 else "subtract",
                   "in1": _g_input(node, "input3D[%d]" % ins[0], depth), "in2": _g_input(node, "input3D[%d]" % ins[1], depth)}
    elif nt == "blendColors":
        out = {"type": "mix", "fg": _g_input(node, "color1", depth), "bg": _g_input(node, "color2", depth),
               "mix": _g_input(node, "blender", depth)}
    elif nt == "clamp":
        out = {"type": "clamp", "in": _g_input(node, "input", depth), "low": _g_input(node, "min", depth),
               "high": _g_input(node, "max", depth)}
    elif nt == "luminance":
        out = {"type": "luminance", "in": _g_input(node, "value", depth)}
    elif nt in ("aiNormalMap", "bump2d", "aiBump2d"):
        return None      # ノーマル・バンプは geometry_normal / bump の枠で扱う
    if out is None:
        return _bake_node(src)
    if idx is not None:
        out = {"type": "extract", "in": out, "index": idx}
    return out


def _needs_graph(g):
    """画像 1 枚（UV 変換・反転・チャンネルは T の中）でなければ、ノード層として持つ"""
    from .matlang import graph as G
    return G.is_node(g) and not G.is_trivial(g)


_BAKE_RES = 1024


def _bake_arnold(src, mesh, path):
    """Arnold の Render to Texture で、src（上流全体）を aiFlat 経由で焼く。色管理が効き、作業色空間のリニア値の EXR になる
    （2026-12-16 実測: sRGB の画像 → ACEScg のリニア値と平均 0.011 の差。_test\\zoo\\bakeprobe）"""
    if not cmds.pluginInfo("mtoa", q=True, loaded=True):
        return False
    import tempfile
    fold = tempfile.mkdtemp(prefix="spu_bake_", dir=os.path.dirname(path)).replace("\\", "/")
    sel = cmds.ls(sl=True, long=True) or []
    fl = None
    try:
        fl = cmds.shadingNode("aiFlat", asShader=True, skipSelect=True, name="spu_bake_flat")
        if cmds.getAttr(src, type=True) in ("float3", "double3"):
            cmds.connectAttr(src, fl + ".color")
        else:
            for c in "RGB":
                cmds.connectAttr(src, fl + ".color" + c)
        cmds.select(mesh, replace=True)
        cmds.arnoldRenderToTexture(folder=fold, shader=fl, resolution=_BAKE_RES, aa_samples=2, extend_edges=True)
        out = [os.path.join(fold, f) for f in os.listdir(fold) if f.lower().endswith(".exr")]
        if out:
            shutil.move(out[0], path)
        return os.path.isfile(path)
    except Exception as e:
        core.log("Arnold で焼けません %s: %s" % (src, e))
        return False
    finally:
        if fl and cmds.objExists(fl):
            cmds.delete(fl)
        cmds.select(sel, replace=True) if sel else cmds.select(clear=True)
        shutil.rmtree(fold, ignore_errors=True)


def _bake_plug(plug, sg, name, has_images=True):
    """shader の plug につながっているもの（上流全体）を、その SG のメッシュの UV で 1 枚に焼く。
    Arnold（MtoA）があれば Arnold で EXR に焼く。無ければ convertSolidTx で PNG
    （convertSolidTx は file ノードの色空間を無視して sRGB の値をそのまま使う（2026-12-16 実測）ので、
     画像を含む加工は色がずれる → そのときは知らせる）"""
    shapes = [m for m in (cmds.sets(sg, q=True) or []) if cmds.nodeType(m.split(".")[0]) in ("mesh", "transform")]
    shapes = [cmds.ls(m, objectsOnly=True, long=True)[0] for m in shapes]
    meshes = []
    for s_ in shapes:
        meshes += [s_] if cmds.nodeType(s_) == "mesh" else (cmds.listRelatives(s_, shapes=True, fullPath=True, noIntermediate=True) or [])
    src = (cmds.listConnections(plug, s=True, d=False, plugs=True) or [None])[0]
    if not meshes or not src:
        return None
    d = os.path.join(core.temp_dir(), "bake")
    os.makedirs(d, exist_ok=True)
    base = os.path.join(d, "%s_%s" % (core.sanitize(name), int(time.time() * 1000) % 100000000)).replace("\\", "/")
    ws = working_space()
    if _bake_arnold(src, meshes[0], base + ".exr"):
        return {"file": base + ".exr", "cs": ws, "ch": "rgb", "baked": True}
    if has_images:
        core.notify("Arnold が無いので、画像を含む加工を色管理なしで焼きました（色がずれます）: %s" % plug, error=True)
    path = base + ".png"
    made = []
    node_ = src.split(".")[0]
    cands = [src] + [node_ + "." + a for a in ("outColor", "output", "outValue")
                     if cmds.attributeQuery(a, node=node_, exists=True)]
    for src_plug in cands:
        try:
            made = cmds.convertSolidTx(src_plug, meshes[0], fileImageName=path, rx=_BAKE_RES, ry=_BAKE_RES, force=True,
                                       fileFormat="png", alpha=False, antiAlias=True, backgroundMode="extend") or []
        except Exception as e:
            core.log("焼けません %s: %s" % (src_plug, e))
        finally:
            try:
                if made:
                    cmds.delete(made)       # convertSolidTx が作った file ノードは消す（ユーザーのシーンに残さない）
            except Exception:
                pass
            made = []
        if os.path.isfile(path):
            break
    if not os.path.isfile(path):
        return None
    return {"file": path, "cs": ws, "ch": "rgb", "baked": True}


def _graph_for(plug, sg, key, is_color, P):
    """パラメータ 1 つ分のノード層: P["node"] と、焼いた画像を P["tex"] に入れる"""
    from .matlang import graph as G
    try:
        g = G.simplify(_graph(plug))
    except Exception as e:
        core.log("ノードを読めません %s: %s" % (plug, e))
        return
    if not _needs_graph(g):
        return
    P["node"] = g
    if sg:
        T = _bake_plug(plug, sg, "%s_%s" % (plug.split(".")[0].split(":")[-1], key),
                       has_images=bool(list(G.iter_images(g))) or G.has_untranslatable(g))
        if T:
            if not is_color:
                T["ch"] = "r"
            P["tex"] = T
            if G.has_untranslatable(g):
                core.log("訳せないノード（%s）を焼きました: %s" % (", ".join(
                    sorted(set(x.get("source", "") for x in G.walk(g) if x["type"] == "spu:bake"))), plug))
        elif G.has_untranslatable(g):
            core.notify("訳せないノードを焼けませんでした（ほかのツールでは近い値になります）: %s" % plug, error=True)


def _extract_normal(shader, attr, cm):
    src = cmds.listConnections(shader + "." + attr, s=True, d=False) or []
    if not src:
        return
    node = src[0]
    nt = cmds.nodeType(node)
    if nt == "aiNormalMap":
        T = _trace(node + ".input")
        if T:
            cm["normal"] = {"tex": T, "strength": cmds.getAttr(node + ".strength"),
                            "flip_y": bool(cmds.getAttr(node + ".invertY"))}
    elif nt == "bump2d":
        T = _trace(node + ".bumpValue")
        if T:
            if cmds.getAttr(node + ".bumpInterp") == 0:
                cm["bump"] = {"tex": T, "depth": cmds.getAttr(node + ".bumpDepth")}
            else:
                cm["normal"] = {"tex": T, "strength": 1.0, "flip_y": False}
    elif nt == "aiBump2d":
        T = _trace(node + ".bumpMap")
        if T:
            cm["bump"] = {"tex": T, "depth": cmds.getAttr(node + ".bumpHeight")}
    else:
        T = _trace(shader + "." + attr)
        if T:
            cm["normal"] = {"tex": T, "strength": 1.0, "flip_y": False}
    for k in ("normal", "bump"):
        if k in cm:
            cm[k]["tex"]["ch"] = "rgb" if k == "normal" else "r"
            cm[k]["tex"]["cs"] = "raw"


def _vray_extract_fix(shader, cm):
    """VRayMtl の値を standard surface の意味にそろえる（共通の処理は usdkit.vray_read_fix）"""
    g = lambda a, d=None: cmds.getAttr(shader + "." + a) if cmds.attributeQuery(a, node=shader, exists=True) else d
    if cmds.nodeType(shader) == "VRayFastSSS2":
        # 色は「サブサーフェス → 拡散 → 全体」のうちテクスチャがつながっているものを使う
        if not (cm.get("base_color") or {}).get("tex"):
            for a in ("diffuseTex", "overallTex"):
                T = _trace(shader + "." + a)
                if T:
                    cm["base_color"] = {"value": [1.0, 1.0, 1.0], "tex": T}
                    break
        usdkit.vray_read_fix(cm, False, False, None)
        return
    usdkit.vray_read_fix(cm, bool(g("useRoughness", False)), bool(g("lockFresnelIORToRefractionIOR", True)),
                         g("refractionIOR", None))


def _vray_extract_bump(shader, cm):
    """VRayMtl の bumpMap（バンプ / 接空間ノーマル）"""
    T = _trace(shader + ".bumpMap") or _trace(shader + ".bumpMapR")     # R / G / B を別々につないだもの
    if not T:
        return
    kind = cmds.getAttr(shader + ".bumpMapType")
    mult = float(cmds.getAttr(shader + ".bumpMult"))
    # 緑だけ反転したつなぎ方（DirectX 形式のノーマル）: bumpMapG の手前に reverse / aiComplement がある
    gsrc = cmds.listConnections(shader + ".bumpMapG", s=True, d=False) or []
    flip = bool(gsrc) and cmds.nodeType(gsrc[0]) in _INVERTERS
    if kind == 0:
        T["ch"], T["cs"] = "r", "raw"
        cm["bump"] = {"tex": T, "depth": mult}
    elif kind == 1:
        T["ch"], T["cs"] = "rgb", "raw"
        cm["normal"] = {"tex": T, "strength": mult, "flip_y": flip}


def _vray_active():
    try:
        return cmds.getAttr("defaultRenderGlobals.currentRenderer") == "vray" and "VRayMtl" in _node_types()
    except Exception:
        return False


# --------------------------------------------------------------------------------------
# 共通言語 v2 の、v1 の 19 項目に無いパラメータ（SSS・薄膜・異方性・透過の深さなど）
#   standardSurface / aiStandardSurface: matlang.dict_std（MaterialX 公式の変換グラフどおり）
#   openPBRSurface: OpenPBR の名前そのまま（Maya の属性は camelCase、*_ior は *IOR）。長さはシーン単位
# --------------------------------------------------------------------------------------
_STD_TYPES = ("standardSurface", "aiStandardSurface")


def _opbr_attr(v2_name):
    a = dict_std.camel(v2_name)
    return a[:-3] + "IOR" if a.endswith("Ior") else a


def _read_plug(shader, attr, kind):
    if not cmds.attributeQuery(attr, node=shader, exists=True):
        return None
    plug = shader + "." + attr
    v = cmds.getAttr(plug)
    if isinstance(v, (list, tuple)) and v and isinstance(v[0], (list, tuple)):
        v = v[0]
    if kind == "c":
        v = [float(x) for x in v][:3] if isinstance(v, (list, tuple)) else [float(v)] * 3
    elif kind == "b":
        v = bool(v)
    else:
        v = float(v[0] if isinstance(v, (list, tuple)) else v)
    T = _trace(plug) if kind != "b" else None
    if T and kind != "c" and T.get("ch") == "rgb":
        T["ch"] = "r"
    return v, T


def _extract_v2_extra(shader, nt):
    mpu = up_and_mpu()[1]
    if nt in _STD_TYPES:
        kinds = {s: matlang.KIND[v2] for v2, s, _ in dict_std.STD_EXTRA}
        return dict_std.read_std(lambda s: _read_plug(shader, dict_std.camel(s), kinds[s]), mpu)
    if nt == "openPBRSurface":
        out = {}
        for v2 in matlang.NAMES:
            if v2 in matlang.V2_RENAME or v2 in matlang.V1_NAMES:
                continue
            r = _read_plug(shader, _opbr_attr(v2), matlang.KIND[v2])
            if r is None:
                continue
            v, T = r
            if v2 in matlang.units.LENGTH_PARAMS:
                v = matlang.units.to_canonical_length(v, mpu)
            out[v2] = dict({"value": v}, **({"tex": T} if T else {}))
        return out
    return {}


def extract_material(shader, sg=None):
    cm = _extract_standard(shader, sg)
    try:
        nat = _dump_network(shader, sg)
        if cm is None:
            # 対応表に無いシェーダー（V-Ray・Redshift など）: 他のツールには色だけ、Maya に戻せば元どおり
            cm = {"name": shader.split(":")[-1], "model": "unknown", "source_type": cmds.nodeType(shader)}
            for a in ("color", "diffuseColor", "baseColor", "Color"):
                if cmds.attributeQuery(a, node=shader, exists=True):
                    try:
                        v = cmds.getAttr(shader + "." + a)[0]
                        cm["base_color"] = {"value": [float(x) for x in v][:3]}
                        T = _trace(shader + "." + a)
                        if T:
                            cm["base_color"]["tex"] = T
                        break
                    except Exception:
                        pass
        cm["native"] = nat
    except Exception as e:
        core.log("Maya のシェーディングネットワークを保存できません %s: %s" % (shader, e))
    return cm


def _extract_standard(shader, sg=None):
    nt = cmds.nodeType(shader)
    entry = TABLES.get(nt)
    if entry is None:
        return None
    table, model = entry
    cm = {"name": shader.split(":")[-1], "model": model, "source_type": nt}
    for key, attr in table.items():
        if not cmds.attributeQuery(attr, node=shader, exists=True):
            continue
        plug = shader + "." + attr
        try:
            v = cmds.getAttr(plug)
        except Exception:
            continue
        if isinstance(v, (list, tuple)) and v and isinstance(v[0], (list, tuple)):
            v = v[0]
        is_color = usdkit.KIND[key] == "c"
        if is_color:
            value = [float(x) for x in v][:3] if isinstance(v, (list, tuple)) else [float(v)] * 3
        else:
            value = float(v[0]) if isinstance(v, (list, tuple)) else float(v)
            if key == "emission_weight" and nt == "openPBRSurface":
                value /= OPBR_EMISSION_SCALE
        P = {"value": value}
        T = _trace(plug)
        if not T and isinstance(v, (list, tuple)) and len(v) == 3:
            # 色の属性に R/G/B を別々につないだもの（白黒テクスチャで不透明度など）は R の接続から読む
            for c in ("R", "X"):
                if cmds.attributeQuery(attr + c, node=shader, exists=True):
                    T = _trace(plug + c)
                    if T:
                        break
        if T:
            if not is_color and T.get("ch") == "rgb":
                T["ch"] = "r"
            P["tex"] = T
        tg = _tagged_graph(plug) if T else None
        if tg:
            P["node"] = tg                              # 組めずに焼いた画像を使っていたもの: 元の木を受け渡す
            T["baked"] = True
        elif cmds.listConnections(plug, s=True, d=False):
            _graph_for(plug, sg, key, is_color, P)      # 加工つき: ノード層＋焼いた画像
        cm[key] = P
    if model == "legacy":
        cm["specular_weight"] = {"value": 0.0 if nt == "lambert" else 1.0}
        cm["specular_roughness"] = {"value": 0.5}
        try:
            tr = cmds.getAttr(shader + ".transparency")[0]
            cm["opacity"] = {"value": 1.0 - float(tr[0])}
        except Exception:
            pass
    try:
        cm.update(_extract_v2_extra(shader, nt))
    except Exception as e:
        core.log("共通言語 v2 の追加パラメータを読めません %s: %s" % (shader, e))
    if nt in _VRAY_TYPES:
        _vray_extract_fix(shader, cm)
    if model in ("legacy", "preview"):
        e = (cm.get("emission_color") or {})
        if e.get("tex") or any(c > 0 for c in (e.get("value") or [0])):
            cm["emission_weight"] = {"value": 1.0}
    nattr = "normal" if nt == "usdPreviewSurface" else "normalCamera"
    if nt in _VRAY_TYPES:
        _vray_extract_bump(shader, cm)
    elif cmds.attributeQuery(nattr, node=shader, exists=True):
        _extract_normal(shader, nattr, cm)
    if sg:
        d = cmds.listConnections(sg + ".displacementShader", s=True, d=False) or []
        if d and cmds.attributeQuery("displacement", node=d[0], exists=True):
            T = _trace(d[0] + ".displacement")
            if T:
                T["ch"], T["cs"] = "r", "raw"
                sc = cmds.getAttr(d[0] + ".scale") if cmds.attributeQuery("scale", node=d[0], exists=True) else 1.0
                cm["displacement"] = {"tex": T, "scale": sc}
    return cm


# --------------------------------------------------------------------------------------
# Maya 専用データ（シェーディングネットワークそのもの）。Maya に戻したときに元のノード・値・接続を完全に復元する
# --------------------------------------------------------------------------------------
_NATIVE_SKIP_TYPES = {"shadingEngine", "materialInfo", "colorManagementGlobals", "time", "nodeGraphEditorInfo",
                      "defaultShaderList", "defaultTextureList", "defaultRenderUtilityList", "renderPartition",
                      "lightLinker", "objectSet", "hyperShadePrimaryNodeEditorSavedTabsInfo", "hyperLayout",
                      "hyperView", "renderGlobals", "aiOptions"}
_NATIVE_SKIP_ATTRS = {"caching", "frozen", "isHistoricallyInteresting", "nodeState", "binMembership", "message",
                      "fileTextureNamePattern", "computedFileTextureNamePattern", "outSize", "outSizeX", "outSizeY",
                      "fileHasAlpha", "infoBits", "objectType", "primitive", "explicitUvTiles", "explicitUvTileName",
                      "colorSpace"}
# レンダー時に内部で計算される入力（接続されていなくても値が揺れる）
_NATIVE_SKIP_PREFIX = ("vertexCamera", "vertexUv", "uvCoord", "uCoord", "vCoord", "uvFilterSize", "pointCamera",
                       "refPointCamera", "pointObj", "pointWorld", "rayDirection", "rayOrigin", "rayDepth", "matrixEyeToWorld",
                       "matrixWorldToEye", "objectId", "lightDataArray", "triangleNormalCamera", "tangentU", "tangentV")
_NATIVE_TYPES = ("bool", "long", "short", "byte", "enum", "char", "float", "double", "doubleLinear", "doubleAngle",
                 "time", "string", "float2", "float3", "double2", "double3", "long2", "long3", "short2", "short3")
_FILE_ATTRS = {"file": "fileTextureName", "aiImage": "filename", "psdFileTex": "fileTextureName",
               "imagePlane": "imageName"}


_ATTR_TYPE_CACHE = {}
_ATTR_DEFAULT_CACHE = {}


def _dump_network(shader, sg=None):
    """shader（と SG の displacement）から上流のノードを、値と接続ごと JSON にする"""
    roots = [shader]
    disp = None
    if sg:
        d = cmds.listConnections(sg + ".displacementShader", s=True, d=False) or []
        if d:
            disp = d[0]
            roots.append(disp)
    nodes = []
    for r in roots:
        for n in cmds.listHistory(r, pruneDagObjects=True) or []:
            if n not in nodes and cmds.nodeType(n) not in _NATIVE_SKIP_TYPES and not cmds.ls(n, dag=True):
                nodes.append(n)
    keep = set(nodes)
    out_nodes, files, conns = [], [], []
    for n in nodes:
        nt = cmds.nodeType(n)
        tcache = _ATTR_TYPE_CACHE.setdefault(nt, {})       # 属性の型と既定値はノードの種類ごとに同じ（何度も聞かない）
        dcache = _ATTR_DEFAULT_CACHE.setdefault(nt, {})
        user = set(cmds.listAttr(n, userDefined=True) or [])  # 追加属性はノードごとに違うことがあるので覚えない
        attrs = {}
        dst_connected = set(p.split(".", 1)[1] for p in (cmds.listConnections(n, s=True, d=False, c=True, p=True) or [])[0::2])
        for a in cmds.listAttr(n, write=True, hasData=True, multi=True) or []:
            if (a in _NATIVE_SKIP_ATTRS or a.split(".")[0] in _NATIVE_SKIP_ATTRS or a in dst_connected
                    or a.startswith(_NATIVE_SKIP_PREFIX)):
                continue
            plug = n + "." + a
            key = re.sub(r"\[\d+\]", "[]", a)
            t = tcache.get(key, False) if a.split(".")[0] not in user else False
            if t is False or "[" in a:
                try:
                    t = cmds.getAttr(plug, type=True)
                except Exception:
                    t = None
                if "[" not in a and a.split(".")[0] not in user:
                    tcache[key] = t
            if t not in _NATIVE_TYPES:
                continue
            try:
                v = cmds.getAttr(plug)
            except Exception:
                continue
            if isinstance(v, list) and v and isinstance(v[0], tuple):
                v = list(v[0])
            if "[" not in a and t != "string":
                try:
                    if a in dcache and a.split(".")[0] not in user:
                        dv = dcache[a]
                    else:
                        try:
                            dv = cmds.attributeQuery(a, node=n, listDefault=True)
                        except Exception:
                            dv = None
                        dcache[a] = dv
                    if dv is not None and len(dv) == (len(v) if isinstance(v, list) else 1):
                        vv = v if isinstance(v, list) else [v]
                        if all(abs(float(x) - float(y)) < 1e-9 for x, y in zip(vv, dv)):
                            continue
                except Exception:
                    pass
            attrs[a] = [t, v]
        fa = _FILE_ATTRS.get(nt)
        if fa and cmds.attributeQuery(fa, node=n, exists=True):
            p = cmds.getAttr(n + "." + fa) or ""
            if p:
                attrs.pop(fa, None)
                if cmds.attributeQuery("uvTilingMode", node=n, exists=True) and cmds.getAttr(n + ".uvTilingMode") == 3:
                    p = re.sub(r"(?<=[._])1\d{3}(?=\.\w+$)", "<UDIM>", p)
                files.append({"node": n, "attr": fa, "path": p.replace("\\", "/")})
        if cmds.attributeQuery("colorSpace", node=n, exists=True):
            try:
                attrs["colorSpace"] = ["string", cmds.getAttr(n + ".colorSpace")]
            except Exception:
                pass
        out_nodes.append({"n": n.split(":")[-1], "t": nt, "a": attrs})
        c = cmds.listConnections(n, s=True, d=False, c=True, p=True) or []
        for dst, src in zip(c[0::2], c[1::2]):
            if src.split(".")[0] in keep:
                conns.append([src.split(":")[-1] if ":" in src.split(".")[0] else src,
                              dst.split(":")[-1] if ":" in dst.split(".")[0] else dst])
    strip = lambda s: s.split(":")[-1]
    conns = [[strip(a.split(".", 1)[0]) + "." + a.split(".", 1)[1], strip(b.split(".", 1)[0]) + "." + b.split(".", 1)[1]]
             for a, b in conns]
    for f in files:
        f["node"] = strip(f["node"])
    return {"app": "maya", "ver": 1, "root": strip(shader), "disp": strip(disp) if disp else None,
            "nodes": out_nodes, "conns": conns, "files": files}


_NODE_TYPES = {"t": 0.0, "set": frozenset()}


def _node_types():
    """使えるノードの種類（プラグインの読み込みで変わるので、数秒だけ覚えておく。マテリアルごとに聞くと遅い）"""
    now = time.time()
    if now - _NODE_TYPES["t"] > 5.0:
        _NODE_TYPES["set"] = frozenset(cmds.allNodeTypes() or [])
        _NODE_TYPES["t"] = now
    return _NODE_TYPES["set"]


def _rebuild_network(nat):
    """_dump_network の内容から、同じノード・値・接続を作り直す。戻り値: (surface シェーダー, displacement) / 作れなければ None"""
    known = _node_types()
    if any(n["t"] not in known for n in nat.get("nodes", [])):
        return None              # 必要なプラグイン（Arnold・V-Ray など）が読み込まれていない
    made = {}
    for n in nat["nodes"]:
        cls = cmds.getClassification(n["t"]) or [""]
        cl = ":".join(cls)
        if "shader/surface" in cl or "shader/displacement" in cl or "shader/volume" in cl:
            kw = {"asShader": True}
        elif "texture" in cl:
            kw = {"asTexture": True}
        elif "light" in cl:
            kw = {"asLight": True}
        else:
            kw = {"asUtility": True}
        if n["t"] == "file":
            kw["isColorManaged"] = True
        made[n["n"]] = cmds.shadingNode(n["t"], name=n["n"], skipSelect=True, **kw)
    # 画像のパスを先に入れる（パスを入れたときに Maya が自動で変える値（色空間・アルファの扱いなど）を、あとで元の値に戻すため）
    for f in nat.get("files", []):
        node = made.get(f["node"])
        if not node:
            continue
        p = f.get("resolved") or f["path"]
        if "<UDIM>" in p:
            p = usdkit.first_tile(p)
        try:
            cmds.setAttr(node + "." + f["attr"], p, type="string")
        except Exception:
            pass
    for n in nat["nodes"]:
        node = made[n["n"]]
        items = sorted(n["a"].items(), key=lambda kv: kv[0] == "colorSpace")     # 色空間は最後に
        for a, (t, v) in items:
            plug = node + "." + a
            try:
                if t == "string":
                    cmds.setAttr(plug, v or "", type="string")
                elif isinstance(v, list):
                    if t in ("float2", "float3", "double2", "double3", "long2", "long3", "short2", "short3"):
                        cmds.setAttr(plug, *v, type=t)
                    else:
                        cmds.setAttr(plug, *v)
                else:
                    cmds.setAttr(plug, v)
            except Exception:
                pass
    for src, dst in nat.get("conns", []):
        s_node, s_attr = src.split(".", 1)
        d_node, d_attr = dst.split(".", 1)
        if s_node in made and d_node in made:
            try:
                cmds.connectAttr(made[s_node] + "." + s_attr, made[d_node] + "." + d_attr, force=True)
            except Exception:
                pass
    return made.get(nat["root"]), made.get(nat.get("disp"))


# --------------------------------------------------------------------------------------
# 書き出し
# --------------------------------------------------------------------------------------
def _skin_roots(roots):
    """選択の中にスキンがあれば、そのジョイントの一番上の親（選択に入っていなければ）を返す"""
    meshes = cmds.listRelatives(roots, allDescendents=True, fullPath=True, type="mesh", noIntermediate=True) or []
    meshes += [r for r in roots if cmds.objectType(r, isAType="mesh")]
    skins = set()
    for m in meshes:
        skins.update(cmds.ls(cmds.listHistory(m, pruneDagObjects=True) or [], type="skinCluster") or [])
    tops = []
    for sc in skins:
        for j in cmds.skinCluster(sc, q=True, influence=True) or []:
            top = cmds.ls(j, long=True)[0].split("|")
            top = "|".join(top[:2])
            if top not in tops:
                tops.append(top)
    return bool(skins), [t for t in tops if not any(t == r or t.startswith(r + "|") for r in roots)]


_DRIVERS = ("animCurveTL", "animCurveTA", "animCurveTU", "animCurveTT", "constraint", "pairBlend", "expression",
            "motionPath", "ikEffector", "character", "clipLibrary")


def _is_animated(roots, extra=()):
    """選択（とスキンのジョイント・ブレンドシェイプ）が動くか。キー・コンストレイント・エクスプレッションなどを見る。
    （keyframe の問い合わせは大きなシーンで 10 秒近くかかるので、つながりだけを 1 回で調べる）
    extra: ほかに調べるノード（カメラのシェイプ: 焦点距離のアニメーションなど）"""
    curves = ("animCurveTL", "animCurveTA", "animCurveTU", "animCurveTT")
    nodes = list(roots) + list(extra) + (cmds.listRelatives(roots, allDescendents=True, fullPath=True, type="transform") or [])
    shapes = cmds.listRelatives(roots, allDescendents=True, fullPath=True, type="mesh", noIntermediate=True) or []
    if shapes:
        hist = cmds.listHistory(shapes, pruneDagObjects=True) or []
        nodes += cmds.ls(hist, type="blendShape") or []
        for sc in cmds.ls(hist, type="skinCluster") or []:
            nodes += cmds.skinCluster(sc, q=True, influence=True) or []
    if not nodes:
        return False
    src = cmds.listConnections(list(set(nodes)), s=True, d=False, skipConversionNodes=True) or []
    if not src:
        return False
    if cmds.ls(src, type=curves):
        return True
    drivers = cmds.ls(src, type=("constraint", "pairBlend", "expression", "motionPath"))
    if drivers and cmds.ls(cmds.listHistory(drivers) or [], type=curves + ("expression",)):
        return True
    return False


def set_time_range(start, end, tcps):
    """ストックの時間（USD のタイムコード）をシーンの再生範囲に入れる"""
    fps = mel_fps()
    s, e = start * fps / tcps, end * fps / tcps
    if _BEFORE_CURVES[0]:
        # ほかにアニメーションがあるシーン: 範囲を広げるだけ
        lo, hi = cmds.playbackOptions(q=True, min=True), cmds.playbackOptions(q=True, max=True)
        s, e = min(lo, s), max(hi, e)
    cmds.playbackOptions(min=s, max=e, animationStartTime=min(cmds.playbackOptions(q=True, ast=True), s),
                         animationEndTime=max(cmds.playbackOptions(q=True, aet=True), e))


_BEFORE_CURVES = [0]


def mel_fps():
    u = cmds.currentUnit(q=True, time=True)
    table = {"game": 15, "film": 24, "pal": 25, "ntsc": 30, "show": 48, "palf": 50, "ntscf": 60}
    if u in table:
        return float(table[u])
    m = re.match(r"([\d.]+)fps", u)
    return float(m.group(1)) if m else 24.0


# --------------------------------------------------------------------------------------
# 3D トラッキング（カメラ・ロケーター）
# --------------------------------------------------------------------------------------
_UNIT_CM = {"mm": 0.1, "cm": 1.0, "m": 100.0, "km": 100000.0, "in": 2.54, "ft": 30.48, "yd": 91.44, "mi": 160934.4}
_FILM_FIT = {0: "fill", 1: "horizontal", 2: "vertical", 3: "overscan"}
_ROT_ORDER = ("XYZ", "YZX", "ZXY", "XZY", "YXZ", "ZYX")      # Maya の rotateOrder の番号順
_CAM_ATTRS = ("focalLength", "horizontalAperture", "verticalAperture", "horizontalApertureOffset",
              "verticalApertureOffset", "clippingRange", "clippingPlanes", "focusDistance", "fStop", "projection",
              "shutter:open", "shutter:close", "stereoRole", "exposure")
# Nuke 側で再現しない Maya のカメラの設定（既定値と違えばログに出す）
_CAM_UNSUPPORTED = {"filmTranslateH": 0.0, "filmTranslateV": 0.0, "preScale": 1.0, "postScale": 1.0,
                    "filmRollValue": 0.0, "cameraScale": 1.0, "filmFitOffset": 0.0}


def _camera_shape(node):
    s = cmds.listRelatives(node, shapes=True, fullPath=True, type="camera", noIntermediate=True) or []
    return s[0] if s else None


def _ancestors(nodes):
    out = []
    for n in nodes:
        parts = n.split("|")
        for i in range(2, len(parts)):
            a = "|".join(parts[:i])
            if a not in out:
                out.append(a)
    return out


def _locators_in(roots):
    """書き出すものの中のロケーター（spaceLocator）。ジョイントの下のもの（リグの補助）は除く"""
    if not roots:
        return []
    shapes = cmds.listRelatives(roots, allDescendents=True, fullPath=True, type="locator") or []
    out = []
    for s in shapes:
        try:
            if cmds.nodeType(s) != "locator" or cmds.getAttr(s + ".intermediateObject"):
                continue
        except Exception:
            continue
        p = (cmds.listRelatives(s, parent=True, fullPath=True) or [None])[0]
        if not p or p in out:
            continue
        if any(cmds.nodeType(a) == "joint" for a in _ancestors([p])):
            continue
        out.append(p)
    return out


def _usd_name(n):
    return re.sub(r"[^0-9A-Za-z_]", "_", n)


def _usd_prims_for(stage, nodes):
    """Maya のノード（ロングネーム）→ 書き出した USD のプリムのパス。名前と親の並びが一番よく合うものを選ぶ"""
    by_name = {}
    for p in stage.TraverseAll():
        by_name.setdefault(p.GetName(), []).append(p)
    out = {}
    for n in nodes:
        parts = [_usd_name(x) for x in n.split("|") if x]
        best, score = None, -1
        for p in by_name.get(parts[-1], []):
            names = str(p.GetPath()).strip("/").split("/")
            s = 0
            for a, b in zip(reversed(names), reversed(parts)):
                if a != b:
                    break
                s += 1
            if s > score:
                best, score = p, s
        if best is not None:
            out[n] = best.GetPath()
    return out


def _sample_world(node, t, cm_to_stage):
    m = cmds.getAttr(node + ".worldMatrix[0]", time=t) if t is not None else cmds.getAttr(node + ".worldMatrix[0]")
    M = [[float(m[i * 4 + j]) for j in range(4)] for i in range(4)]
    for j in range(3):
        M[3][j] *= cm_to_stage            # worldMatrix は内部単位（cm）
    return M


def _write_track(path, cams, locs, frames):
    """
    書き出した USD のカメラ・ロケーターを、Maya の値で書き直す。
      * 移動・回転（・スケール）: ワールド行列から、毎フレーム（動かないものは 1 個）。回転の順番は Maya と同じ
        （Maya USD は m のシーンで、アニメーションする移動を cm のまま書くため、自前で書く）
      * カメラ: 焦点距離・アパーチャ・オフセット（USD の仕様どおり「シーン単位の 1/10」）・クリップ範囲（シーン単位）、
        フィルムフィット・解像度・ピクセル比（stockPaste:* 。Nuke でのフィットの再現用）
      * ロケーター: stockPaste:locator = true
      * 選んでいないカメラ（選んだグループの中のもの）は Xform にする
    """
    from pxr import Gf, Sdf, Usd, UsdGeom
    from . import track

    stage = Usd.Stage.Open(path)
    layer = stage.GetRootLayer()
    mpu = UsdGeom.GetStageMetersPerUnit(stage) or 0.01
    cm_to_stage = 0.01 / mpu
    ui_to_stage = _UNIT_CM.get(cmds.currentUnit(q=True, linear=True), 1.0) * cm_to_stage
    lens = 1.0 / (mpu * 100.0)                     # mm → シーン単位の 1/10
    times = None
    if frames:
        times = [float(f) for f in range(int(math.floor(frames[0])), int(math.ceil(frames[1])) + 1)]
    paths = _usd_prims_for(stage, list(cams) + list(locs))
    keep = set(paths.get(c) for c in cams)
    for p in list(stage.TraverseAll()):
        if p.IsA(UsdGeom.Camera) and p.GetPath() not in keep:
            p.SetTypeName("Xform")
            for a in _CAM_ATTRS:
                if p.HasAttribute(a):
                    p.RemoveProperty(a)
    def old_world(prim, t):
        m = UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(Usd.TimeCode.Default() if t is None else Usd.TimeCode(t))
        return [[float(v) for v in r] for r in m]

    for node in list(cams) + list(locs):
        pp = paths.get(node)
        prim = stage.GetPrimAtPath(pp) if pp else None
        if not prim:
            core.log("USD の中に見つかりません（カメラ / ロケーター）: %s" % node)
            continue
        shp = _camera_shape(node) if node in cams else None
        anim = bool(times) and _is_animated([node], ([shp] if shp else []) + _ancestors([node]))
        ts = times if anim else [None]
        order = _ROT_ORDER[cmds.getAttr(node + ".rotateOrder")]
        # 子がいれば、今の（Maya USD の）ワールドを覚えておき、あとで子の見た目の位置が変わらないように補正する
        kids = [c for c in prim.GetChildren() if c.IsA(UsdGeom.Xformable)]
        olds = {t: old_world(prim, t) for t in ts} if kids else {}
        vals, prev = [], None
        for t in ts:
            M = _sample_world(node, t, cm_to_stage)
            tr, r, s = track.decompose(M, order, prev)
            prev = r
            vals.append((t, tr, r, s, M))
        xf = UsdGeom.Xformable(prim)
        for prop in list(prim.GetPropertyNames()):
            if prop.startswith("xformOp:"):
                prim.RemoveProperty(prop)
        xf.ClearXformOpOrder()
        t_op = xf.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble)
        r_op = getattr(xf, "AddRotate%sOp" % order)(UsdGeom.XformOp.PrecisionDouble)
        s_op = None
        if any(abs(v - 1.0) > 1e-9 for _, _, _, s, _ in vals for v in s):
            s_op = xf.AddScaleOp(UsdGeom.XformOp.PrecisionDouble)
        if not prim.GetParent().IsPseudoRoot():
            xf.SetResetXformStack(True)           # 値はワールド（親の動きも含む）
        for t, tr, r, s, _ in vals:
            T = Usd.TimeCode.Default() if t is None else Usd.TimeCode(t)
            t_op.Set(Gf.Vec3d(*tr), T)
            r_op.Set(Gf.Vec3d(*r), T)
            if s_op:
                s_op.Set(Gf.Vec3d(*s), T)
        fixes = [(t, track.mul(olds[t], track.inverse(M))) for t, _, _, _, M in vals] if kids else []
        # 補正が要るのは、Maya USD の値と本当のワールドがずれるとき（m のシーンの動く親など）。
        # 単精度の丸め（1e-8 程度）は無視する
        tol = lambda i, M: 1e-6 * (1.0 + (abs(M[3][0]) + abs(M[3][1]) + abs(M[3][2]) if i == 3 else 0.0))
        if any(abs(D[i][j] - (1.0 if i == j else 0.0)) > tol(i, M) for (_, D), (_, _, _, _, M) in zip(fixes, vals)
               for i in range(4) for j in range(4)):
            for kid in kids:
                kx = UsdGeom.Xformable(kid)
                if kx.GetResetXformStack():
                    continue
                ops_ = kx.GetOrderedXformOps()
                op = kx.AddTransformOp(UsdGeom.XformOp.PrecisionDouble, "stockPasteParentFix")
                kx.SetXformOpOrder([op] + list(ops_), False)
                for t, D in fixes:
                    op.Set(Gf.Matrix4d(D), Usd.TimeCode.Default() if t is None else Usd.TimeCode(t))
        if shp:
            if prim.GetTypeName() != "Camera":
                prim.SetTypeName("Camera")
            cam = UsdGeom.Camera(prim)
            A = {"f": cam.CreateFocalLengthAttr(), "ha": cam.CreateHorizontalApertureAttr(),
                 "va": cam.CreateVerticalApertureAttr(), "ho": cam.CreateHorizontalApertureOffsetAttr(),
                 "vo": cam.CreateVerticalApertureOffsetAttr(), "cr": cam.CreateClippingRangeAttr()}
            for a in A.values():
                a.Clear()
            ortho = bool(cmds.getAttr(shp + ".orthographic"))
            cam.CreateProjectionAttr().Set(UsdGeom.Tokens.orthographic if ortho else UsdGeom.Tokens.perspective)
            try:
                rw, rh = float(cmds.getAttr("defaultResolution.width")), float(cmds.getAttr("defaultResolution.height"))
                img_aspect = rw * float(cmds.getAttr("defaultResolution.pixelAspect") or 1.0) / rh
            except Exception:
                img_aspect = 16.0 / 9.0
            for t in ts:
                g = (lambda a: cmds.getAttr(shp + "." + a, time=t)) if t is not None else \
                    (lambda a: cmds.getAttr(shp + "." + a))
                T = Usd.TimeCode.Default() if t is None else Usd.TimeCode(t)
                sq = float(g("lensSqueezeRatio") or 1.0)
                A["f"].Set(float(g("focalLength")) * lens, T)
                if ortho:
                    # 正投影: USD の見える幅 = アパーチャ × 0.1 シーン単位（track.write_track のコメント）。
                    # Maya の orthographicWidth は画像の横の幅（シーンの単位）。縦は画像の縦横比から
                    w_ = float(g("orthographicWidth")) * ui_to_stage * 10.0
                    A["ha"].Set(w_, T)
                    A["va"].Set(w_ / img_aspect, T)
                    A["ho"].Set(0.0, T)
                    A["vo"].Set(0.0, T)
                    A["cr"].Set(Gf.Vec2f(float(g("nearClipPlane")) * ui_to_stage, float(g("farClipPlane")) * ui_to_stage), T)
                    continue
                A["ha"].Set(float(g("horizontalFilmAperture")) * 25.4 * sq * lens, T)
                A["va"].Set(float(g("verticalFilmAperture")) * 25.4 * lens, T)
                A["ho"].Set(float(g("horizontalFilmOffset")) * 25.4 * lens, T)
                A["vo"].Set(float(g("verticalFilmOffset")) * 25.4 * lens, T)
                A["cr"].Set(Gf.Vec2f(float(g("nearClipPlane")) * ui_to_stage, float(g("farClipPlane")) * ui_to_stage), T)
            T_ = Sdf.ValueTypeNames
            prim.CreateAttribute(track.FIT_ATTR, T_.Token, custom=True).Set(
                _FILM_FIT.get(cmds.getAttr(shp + ".filmFit"), "fill"))
            try:
                w, h = cmds.getAttr("defaultResolution.width"), cmds.getAttr("defaultResolution.height")
                prim.CreateAttribute(track.RES_ATTR, T_.Int2, custom=True).Set(Gf.Vec2i(int(w), int(h)))
                prim.CreateAttribute(track.PA_ATTR, T_.Float, custom=True).Set(
                    float(cmds.getAttr("defaultResolution.pixelAspect") or 1.0))
            except Exception:
                pass
            odd = []
            for a, dv in _CAM_UNSUPPORTED.items():
                try:
                    v = cmds.getAttr(shp + "." + a)
                    if abs(float(v) - float(dv)) > 1e-6:
                        odd.append("%s=%s" % (a, v))
                except Exception:
                    pass
            if abs(float(cmds.getAttr(shp + ".lensSqueezeRatio") or 1.0) - 1.0) > 1e-6:
                odd.append("lensSqueezeRatio（横のアパーチャに掛けて書き出し）")
            if odd:
                core.log("カメラ %s: Nuke では再現しない設定があります: %s" % (node, ", ".join(odd)))
        else:
            prim.CreateAttribute(track.LOCATOR_ATTR, Sdf.ValueTypeNames.Bool, custom=True).Set(True)
    if times and not (layer.HasStartTimeCode() and layer.HasEndTimeCode()):
        layer.startTimeCode, layer.endTimeCode = times[0], times[-1]
        layer.timeCodesPerSecond = layer.framesPerSecond = mel_fps()
    layer.Save()


def _fix_root_translate(path, roots, frames):
    """
    Maya USD（Maya 2026）は、シーンが cm 以外（m など）のとき、書き出すルートに単位変換の scale（0.01 など）を付けるが、
    ルートの translate のうち、アニメーションしているチャンネルだけを cm のまま書く（静止しているチャンネル・子は正しい）。
    そのため m のシーンで 5 m 動くものが 500 m 動く。ルートの translate のサンプルを、Maya のワールド行列に合うように直す
    （translate は一番外側の op なので、ワールドの位置の差をそのまま足せばよい）
    """
    from pxr import Gf, Sdf, Tf, Usd, UsdGeom
    layer = Sdf.Layer.FindOrOpen(path)
    stage = Usd.Stage.Open(layer)
    mpu = UsdGeom.GetStageMetersPerUnit(stage) or 0.01
    if abs(mpu - 0.01) < 1e-9:
        return 0
    k = 0.01 / mpu                       # Maya の内部の cm → ステージの単位
    tops = []
    for p in stage.GetPseudoRoot().GetChildren():
        tops.append(p)
        if not p.GetAttribute("xformOpOrder").HasAuthoredValue():
            tops += list(p.GetChildren())  # まとめる親（rootPrim）の下
    by_name = {}
    for p in tops:
        by_name.setdefault(p.GetName(), p)
    n = 0
    for r in roots:
        short = r.split("|")[-1]
        prim = None
        for cand in (short, short.split(":")[-1], short.replace(":", "_")):
            prim = by_name.get(Tf.MakeValidIdentifier(cand))
            if prim:
                break
        if prim is None or not prim.IsA(UsdGeom.Xformable):
            continue
        xf = UsdGeom.Xformable(prim)
        ops = xf.GetOrderedXformOps()
        if not ops or ops[0].GetOpName() != "xformOp:translate" or ops[0].GetAttr().GetNumTimeSamples() < 2:
            continue
        top = ops[0]
        changed = False
        for t in top.GetAttr().GetTimeSamples():
            m = cmds.getAttr(r + ".worldMatrix[0]", time=t)
            W = Gf.Vec3d(m[12] * k, m[13] * k, m[14] * k)
            U = xf.ComputeLocalToWorldTransform(Usd.TimeCode(t)).ExtractTranslation()
            d = W - U
            if d.GetLength() > 1e-6 * max(1.0, W.GetLength()):
                top.Set(Gf.Vec3d(top.Get(t)) + d, Usd.TimeCode(t))
                changed = True
        if changed:
            n += 1
    if n:
        layer.Save()
    return n


def export_usd(path, o):
    # アニメーションを書き出すと現在の時間を動かすので、Maya はシーンを「変更あり」にする。
    # ストックはシーンを変えないので、前に変更がなければ元に戻す
    was = cmds.file(q=True, modified=True)
    try:
        return _export_usd(path, o)
    finally:
        if not was:
            try:
                cmds.file(modified=False)
            except Exception:
                pass


def _export_usd(path, o):
    _ensure_usd()
    roots = _roots()
    wrap = None
    bake = None
    if o.get("rig"):
        # コンストレイン・IK などで動き、ジョイントのチェーンが分かれたリグは、ジョイントの動きを焼き込んで
        # 1 つのスケルトンにする（rigbake）。普通のリグは今までどおり Maya USD のスケルトン
        try:
            bake = rigbake.plan(roots, o.get("rig_bake") or core.opt("rig_bake") or "auto")
        except Exception as e:
            core.log("リグの焼き込みの判定に失敗しました（今までどおり書き出します）: %s" % e)
            bake = None
    if bake:
        core.log(bake["reason"])
        if len(roots) > 1 or any(cmds.listRelatives(r, shapes=True, type="mesh") for r in roots):
            wrap = re.sub(r"_+", "_", core.sanitize(o.get("name") or roots[0].split("|")[-1])).strip("_") or "rig"
    elif o.get("rig"):
        skinned, extra = _skin_roots(roots)
        if skinned:
            roots = roots + extra              # メッシュだけ選んでもスケルトンを一緒に書き出す
            if len(roots) > 1 or any(cmds.listRelatives(r, shapes=True, type="mesh") for r in roots):
                # USD はスキンメッシュとスケルトンを共通の親（SkelRoot）の下に置く必要があるので、まとめる親を作る
                wrap = re.sub(r"_+", "_", core.sanitize(o.get("name") or roots[0].split("|")[-1])).strip("_") or "rig"
    kw = dict(
        file=path, exportRoots=roots, worldspace=True,
        defaultUSDFormat="usda" if path.endswith(".usda") else "usdc",
        defaultMeshScheme="none",            # サブディビジョン扱いにしない（他ツールで角が丸まるのを防ぐ）
        excludeExportTypes=["Cameras", "Lights"],
        exportComponentTags=False, exportDisplayColor=False, exportUVs=True, exportColorSets=True,
        exportVisibility=True,
        exportInstances=False,               # Maya のインスタンスは普通のメッシュとして書く（同じ形はこのツールがまとめ直す。
                                             # USD のネイティブインスタンスのままだと、マテリアルの割り当てが他ツールで失われる）
        exportSkels="auto" if o.get("rig") and not bake else "none",
        exportSkin="auto" if o.get("rig") and not bake else "none",
        exportBlendShapes=bool(o.get("rig")) and not bake,
        staticSingleSample=True,
    )
    # 3D トラッキング: 選択にカメラがあれば書き出す（選んでいないカメラは今までどおり入れない）。
    # カメラ・ロケーターの値は、書き出したあとで Maya のワールド行列から書き直す（_write_track）
    cams = [r for r in roots if _camera_shape(r)]
    locs = _locators_in(roots)
    # ライト: メッシュライトのメッシュも書き出す（UsdLux の MeshLightAPI を付けるため）
    light_shapes = []
    try:
        for m in _mesh_lights_sources(roots):
            if m not in roots and not any(m.startswith(r + "|") for r in roots):
                roots = roots + [m]
        light_shapes = [s_ for s_, _ in _light_nodes(roots)]
    except Exception as e:
        core.log("ライトを調べられません: %s" % e)
    if cams:
        kw["excludeExportTypes"] = ["Lights"]
    if wrap:
        kw.update(rootPrim=wrap, rootPrimType="xform")
    frames = None
    track_extra = [_camera_shape(c) for c in cams] + _ancestors(cams + locs) + [s_ for s_ in light_shapes if cmds.nodeType(s_) != "VRayLightMesh"]
    if o.get("animation") and _is_animated(roots, track_extra):
        frames = (cmds.playbackOptions(q=True, min=True), cmds.playbackOptions(q=True, max=True))
        if not bake:
            # 焼き込みのときは Maya USD には静止で書かせる（スキンのメッシュを毎フレームの頂点で書かせないため）。
            # 動きは rigbake が毎フレームのジョイントの行列として書く
            kw.update(frameRange=frames, eulerFilter=True)
    if o.get("materials"):
        kw.update(shadingMode="useRegistry", convertMaterialsTo=["UsdPreviewSurface"])
    else:
        kw.update(shadingMode="none")
    try:
        _call_usd(cmds.mayaUSDExport, kw)
    except RuntimeError as e:
        if not o.get("rig") or "skin" not in str(e).lower():
            raise
        # スキンのあとで形が変わるメッシュ（スムーズや結合など）があると Maya USD は書き出し全体を止める。
        # その場合はリグなし（今の形）で書き出し直して、ストック自体は成功させる
        core.notify("リグを書き出せないメッシュがあるので、リグなし（今の形）でストックします: %s" % str(e).splitlines()[0][:200],
                    error=True)
        kw.update(exportSkels="none", exportSkin="none", exportBlendShapes=False)
        kw.pop("rootPrim", None)
        kw.pop("rootPrimType", None)
        _call_usd(cmds.mayaUSDExport, kw)
    if bake:
        res = rigbake.write(path, bake, frames, keep_nodes=list(cams) + list(locs), usd_prims_for=_usd_prims_for)
        if res and res.get("controls"):
            # コントローラーの形と動かすボーン（貼る側でボーンに形を付ける。core が controls.json に書く）
            o["rig_controls"] = {"version": 1, "controls": res["controls"], "space": res.get("controls_space")}
    if frames and not bake:
        try:
            n_fix = _fix_root_translate(path, roots, frames)
            if n_fix:
                core.log("Maya USD が cm のまま書いた動く移動を直しました: %d 個" % n_fix)
        except Exception as e:
            core.log("動く移動の単位の補正をスキップ: %s" % e)
    if cams or locs:
        _write_track(path, cams, locs, frames)
    if light_shapes:
        # ライトは Maya USD に書かせず（excludeExportTypes）、ストックの仕上げのあとに UsdLux で書く（core → lights.write_lights）
        o["light_specs"] = _collect_lights(roots, frames)
        o["light_fps"] = mel_fps()
    mats = {}
    if o.get("materials"):
        shapes = cmds.listRelatives(roots, allDescendents=True, fullPath=True, type="mesh", noIntermediate=True) or []
        sgs = sorted(set(cmds.listConnections(shapes, type="shadingEngine") or [])) if shapes else []
        for sg in sgs:
            sh = None
            for a in ("aiSurfaceShader", "surfaceShader"):
                if cmds.attributeQuery(a, node=sg, exists=True):
                    c = cmds.listConnections(sg + "." + a, s=True, d=False) or []
                    if c:
                        sh = c[0]
                        break
            if not sh:
                continue
            try:
                cm = extract_material(sh, sg)
            except Exception as e:
                core.log("マテリアルを読み取れません %s: %s" % (sh, e))
                cm = None
            if cm:
                # Maya USD はマテリアルを「シェーダー名 + SG」で書き出すことがあるので、どちらの名前でも引けるようにする
                for k in (sg, sh.split(":")[-1] + "SG", sh.split(":")[-1]):
                    mats.setdefault(k, cm)
    return mats


# --------------------------------------------------------------------------------------
# マテリアルの組み立て（共通マテリアル → Maya 標準ノード）
# --------------------------------------------------------------------------------------
_GRAPH_ATTR = "spuGraph"       # 焼いた画像の file ノードに付ける「元のノード層」（JSON）


def _plug_file(plug):
    """plug（またはその子）につながっている file ノード"""
    src = cmds.listConnections(plug, s=True, d=False) or []
    if not src:
        node, _, attr = plug.partition(".")
        for c in cmds.attributeQuery(attr, node=node, listChildren=True) or []:
            src += cmds.listConnections(node + "." + c, s=True, d=False) or []
    return next((s for s in src if cmds.nodeType(s) == "file"), None)


def _tag_graph(plug, g):
    """組めずに焼いた画像を使う入力: その file ノードに元の木を付けておく（次のストックで受け渡す）"""
    import json
    f = _plug_file(plug)
    if f is None:
        return
    if not cmds.attributeQuery(_GRAPH_ATTR, node=f, exists=True):
        cmds.addAttr(f, longName=_GRAPH_ATTR, dataType="string")
    cmds.setAttr(f + "." + _GRAPH_ATTR, json.dumps(g, ensure_ascii=False), type="string")


def _tagged_graph(plug):
    import json
    try:
        f = _plug_file(plug)
        if f and cmds.attributeQuery(_GRAPH_ATTR, node=f, exists=True):
            s = cmds.getAttr(f + "." + _GRAPH_ATTR)
            return json.loads(s) if s else None
    except Exception:
        pass
    return None


_LAYER_MODE_W = {"over": 1, "add": 4, "subtract": 5, "multiply": 6, "difference": 7, "lighten": 8, "darken": 9}
_RAMP_INTERP_W = {"constant": 0, "linear": 1, "smooth": 4}


class _MayaGraph(object):
    """語彙の木 → Maya のノード。値は (plug, 3 要素か) か定数（数 / [r, g, b]）で受け渡す"""

    def __init__(self, builder):
        self.b = builder

    @staticmethod
    def _is3(plug):
        try:
            return cmds.getAttr(plug, type=True) in ("float3", "double3")
        except Exception:
            return False

    @staticmethod
    def _children(plug):
        node, _, attr = plug.partition(".")
        head, _, leaf = attr.rpartition(".")
        leaf = leaf.split("[")[0]
        try:
            kids = cmds.attributeQuery(leaf, node=node, listChildren=True) or []
        except Exception:
            kids = []
        return ["%s.%s%s" % (node, head + "." if head else "", c) for c in kids]

    @classmethod
    def feed(cls, dst, x):
        """dst に x をつなぐ / 入れる（3 要素と 1 要素の違いは合わせる）"""
        d3 = cls._is3(dst)
        if isinstance(x, tuple):        # (plug, is3)
            src, s3 = x
            if d3 == s3:
                cmds.connectAttr(src, dst, force=True)
            elif d3:
                for c in cls._children(dst) or [dst + s for s in "RGB"]:
                    cmds.connectAttr(src, c, force=True)
            else:
                ch = cls._children(src)
                cmds.connectAttr(ch[0] if ch else src, dst, force=True)
            return
        if x is None:
            return
        v = [float(c) for c in x][:3] if isinstance(x, (list, tuple)) else [float(x)] * 3
        if d3:
            cmds.setAttr(dst, v[0], v[1], v[2], type="double3")
        else:
            cmds.setAttr(dst, v[0] if isinstance(x, (list, tuple)) else float(x))

    def _node(self, t, util=True):
        return cmds.shadingNode(t, asUtility=True) if util else cmds.shadingNode(t, asTexture=True)

    def build(self, g):
        from .matlang import graph as G
        if not G.is_node(g):
            return g
        t = g["type"]
        b = self.build
        sp = g.get("space") or "lin_rec709"
        if sp != working_space() and t == "hsvadjust":
            core.log("色の調整を Maya の作業色空間（%s）で計算します（元は %s。近似）" % (working_space(), sp))
        if t == "constant":
            return g.get("value", 0.0)
        if t == "image":
            T = g["tex"]
            ch = T.get("ch", "rgb")
            f = self.b.file_node(T, data=(T.get("cs") or "") == "raw")
            if ch == "a":
                self.b.alpha_files.add(f)
                return (f + ".outAlpha", False)
            if ch in ("r", "g", "b"):
                return (f + ".outColor" + ch.upper(), False)
            if ch == "lum":
                self.b.lum_files.add(f)
                return (f + ".outAlpha", False)
            return (f + ".outColor", True)
        if t == "texcoord":
            p = self._node("place2dTexture")
            return (p + (".outV" if int(g.get("index", 0)) else ".outU"), False)
        if t in ("multiply", "add", "subtract"):
            if t == "multiply":
                n = self._node("multiplyDivide")
                self.feed(n + ".input1", b(g.get("in1", 0.0)))
                self.feed(n + ".input2", b(g.get("in2", 1.0)))
                return (n + ".output", True)
            n = self._node("plusMinusAverage")
            cmds.setAttr(n + ".operation", 1 if t == "add" else 2)
            self.feed(n + ".input3D[0]", b(g.get("in1", 0.0)))
            self.feed(n + ".input3D[1]", b(g.get("in2", 0.0)))
            return (n + ".output3D", True)
        if t == "mix":
            n = self._node("blendColors")
            self.feed(n + ".color1", b(g.get("fg", 0.0)))
            self.feed(n + ".color2", b(g.get("bg", 0.0)))
            self.feed(n + ".blender", b(g.get("mix", 0.0)))
            return (n + ".output", True)
        if t == "invert":
            amt = g.get("amount", 1.0)
            if not G.is_node(amt) and all(abs(float(a) - 1.0) < 1e-9 for a in (amt if isinstance(amt, (list, tuple)) else [amt])):
                n = self._node("reverse")
                self.feed(n + ".input", b(g.get("in", 0.0)))
                return (n + ".output", True)
            return self.build({"type": "subtract", "in1": amt, "in2": g.get("in", 0.0)})
        if t == "clamp":
            n = self._node("clamp")
            self.feed(n + ".input", b(g.get("in", 0.0)))
            self.feed(n + ".min", b(g.get("low", 0.0)))
            self.feed(n + ".max", b(g.get("high", 1.0)))
            return (n + ".output", True)
        if t == "remap":
            n = self._node("setRange")
            for a, k, d in (("value", "in", 0.0), ("oldMin", "inlow", 0.0), ("oldMax", "inhigh", 1.0),
                            ("min", "outlow", 0.0), ("max", "outhigh", 1.0)):
                self.feed(n + "." + a, b(g.get(k, d)))
            return (n + ".outValue", True)
        if t == "extract":
            x = b(g.get("in", 0.0))
            i = min(int(g.get("index", 0)), 2)
            if isinstance(x, tuple):
                ch = self._children(x[0]) if x[1] else [x[0]] * 3
                return (ch[i], False)
            return x[i] if isinstance(x, (list, tuple)) else x
        if t == "combine3":
            n = self._node("multiplyDivide")
            cmds.setAttr(n + ".input2", 1, 1, 1, type="double3")
            for c, k in zip("XYZ", ("in1", "in2", "in3")):
                self.feed(n + ".input1" + c, b(g.get(k, 0.0)))
            return (n + ".output", True)
        if t == "luminance":
            n = self._node("luminance")
            self.feed(n + ".value", b(g.get("in", 0.0)))
            return (n + ".outValue", False)
        if t == "hsvadjust":
            n = self._node("colorCorrect")
            amt = g.get("amount") or [0.0, 1.0, 1.0]
            cmds.setAttr(n + ".hueShift", float(amt[0]) * 360.0)
            cmds.setAttr(n + ".satGain", float(amt[1]))
            cmds.setAttr(n + ".valGain", float(amt[2]))
            self.feed(n + ".inColor", b(g.get("in", 0.0)))
            return (n + ".outColor", True)
        if t == "ifgreater":
            n = self._node("condition")
            cmds.setAttr(n + ".operation", 2)       # Greater Than
            self.feed(n + ".firstTerm", b(g.get("value1", 0.0)))
            self.feed(n + ".secondTerm", b(g.get("value2", 0.0)))
            self.feed(n + ".colorIfTrue", b(g.get("in1", 0.0)))
            self.feed(n + ".colorIfFalse", b(g.get("in2", 0.0)))
            return (n + ".outColor", True)
        if t == "spu:ramp":
            interp = _RAMP_INTERP_W.get(g.get("interp", "linear"))
            if interp is None:
                raise LookupError("ランプの補間 %s" % g.get("interp"))
            r = self._node("ramp", util=False)
            src = g.get("in")
            p2d = None
            if G.is_node(src) and src.get("type") == "texcoord":
                # UV そのまま: U ランプ（type 1）/ V ランプ（type 0）
                cmds.setAttr(r + ".type", 0 if int(src.get("index", 0)) else 1)
                p2d = self._node("place2dTexture")
                cmds.connectAttr(p2d + ".outUV", r + ".uvCoord", force=True)
            else:
                cmds.setAttr(r + ".type", 0)
                self.feed(r + ".vCoord", b(src if src is not None else 0.0))
            cmds.setAttr(r + ".interpolation", interp)
            for i in cmds.getAttr(r + ".colorEntryList", multiIndices=True) or []:
                cmds.removeMultiInstance("%s.colorEntryList[%d]" % (r, i), b=True)
            for i, (p, c) in enumerate(g.get("keys") or []):
                e = "%s.colorEntryList[%d]" % (r, i)
                cmds.setAttr(e + ".position", float(p))
                self.feed(e + ".color", c)
            return (r + ".outColor", True)
        if t == "spu:layer":
            lt = self._node("layeredTexture", util=False)
            layers = list(g.get("layers") or [])
            for i, L in enumerate(reversed(layers)):       # Maya は [0] が一番上
                mode = _LAYER_MODE_W.get(L.get("mode", "over"))
                if mode is None:
                    raise LookupError("Maya に無い重ね方 %s" % L.get("mode"))
                e = "%s.inputs[%d]" % (lt, i)
                self.feed(e + ".color", b(L.get("in", 0.0)))
                self.feed(e + ".alpha", b(L.get("alpha", 1.0)))
                cmds.setAttr(e + ".blendMode", mode)
            return (lt + ".outColor", True)
        raise LookupError(t)


class _Builder(object):
    def __init__(self):
        self.files = {}
        self.lum_files = set()      # 「アルファはルミナンス」をオンにする file ノード
        self.alpha_files = set()    # 本物のアルファ（不透明度など）に使う file ノード
        self.spaces = cmds.colorManagementPrefs(q=True, inputSpaceNames=True) or []
        self.arnold = cmds.pluginInfo("mtoa", q=True, loaded=True)

    def file_node(self, T, data=False):
        key = (T.get("file"), T.get("cs"), tuple(T.get("scale", ())), tuple(T.get("offset", ())), T.get("rot"),
               bool(T.get("invert")))
        if key in self.files:
            return self.files[key]
        f = cmds.shadingNode("file", asTexture=True, isColorManaged=True)
        p = cmds.shadingNode("place2dTexture", asUtility=True)
        for a in ("coverage", "translateFrame", "rotateFrame", "mirrorU", "mirrorV", "stagger", "wrapU", "wrapV",
                  "repeatUV", "offset", "rotateUV", "noiseUV", "vertexUvOne", "vertexUvTwo", "vertexUvThree",
                  "vertexCameraOne"):
            cmds.connectAttr(p + "." + a, f + "." + a, force=True)
        cmds.connectAttr(p + ".outUV", f + ".uvCoord", force=True)
        cmds.connectAttr(p + ".outUvFilterSize", f + ".uvFilterSize", force=True)
        path = T.get("file") or ""
        cmds.setAttr(f + ".ignoreColorSpaceFileRules", 1)      # ファイル規則で上書きされないように固定
        if "<UDIM>" in path:
            # UDIM は UDIM のまま: UV タイリングモードを UDIM (Mari) にして、パスは <UDIM> トークンで入れる
            cmds.setAttr(f + ".uvTilingMode", 3)
            cmds.setAttr(f + ".fileTextureName", path, type="string")
        else:
            cmds.setAttr(f + ".fileTextureName", path, type="string")
        cs = usdkit.pick_cs(T.get("cs") or ("raw" if data else "srgb_texture"), self.spaces, "Raw" if data else "sRGB")
        try:
            cmds.setAttr(f + ".colorSpace", cs, type="string")
        except Exception:
            pass
        if T.get("scale"):
            cmds.setAttr(p + ".repeatUV", T["scale"][0], T["scale"][1], type="double2")
        if T.get("offset"):
            cmds.setAttr(p + ".offset", T["offset"][0], T["offset"][1], type="double2")
        if T.get("rot"):
            cmds.setAttr(p + ".rotateUV", T["rot"])
        if T.get("invert"):
            cmds.setAttr(f + ".invert", 1)
        self.files[key] = f
        return f

    def build(self, cm, target, sg=None):
        table = TABLES[target][0]
        if target == "VRayMtl":
            cm = usdkit.vray_prepare(cm)
        sh = cmds.shadingNode(target, asShader=True, name=core.sanitize(cm.get("name") or "material"))
        if target == "VRayMtl":
            # GGX・フレネルあり・光沢はラフネスで入れる（standard surface と同じ意味）。反射の色は既定が黒なので白にしておく
            for a, v in (("brdfType", 3), ("useRoughness", 1), ("useFresnel", 1), ("lockFresnelIORToRefractionIOR", 0)):
                try:
                    cmds.setAttr(sh + "." + a, v)
                except Exception:
                    pass
            cmds.setAttr(sh + ".reflectionColor", 1, 1, 1, type="double3")
        for key, attr in table.items():
            P = cm.get(key)
            if not P or not cmds.attributeQuery(attr, node=sh, exists=True):
                continue
            plug = sh + "." + attr
            color_attr = cmds.getAttr(plug, type=True) in ("float3", "double3")
            is_color = usdkit.KIND[key] == "c"
            v = P.get("value")
            if v is not None:
                if key == "emission_weight" and target == "openPBRSurface":
                    v = v * OPBR_EMISSION_SCALE
                try:
                    if color_attr:
                        c = list(v)[:3] if isinstance(v, (list, tuple)) else [v] * 3
                        cmds.setAttr(plug, c[0], c[1], c[2], type="double3")
                    else:
                        cmds.setAttr(plug, float(v[0] if isinstance(v, (list, tuple)) else v))
                except Exception:
                    pass
            T = P.get("tex")
            if not T:
                continue
            f = self.file_node(T, data=not is_color)
            ch = T.get("ch", "rgb" if is_color else "r")
            if key in LUMINANCE_KEYS and not color_attr and ch in ("r", "rgb"):
                # Maya の作法: 白黒のマップ（メタル・ラフネス）は「アルファはルミナンス」をオンにして outAlpha でつなぐ。
                # グレースケールの画像なら R と同じ値で、アルファの無い画像でも outAlpha が真っ白（1）にならない
                ch = "lum"
            if ch == "lum" or (key in LUMINANCE_KEYS and color_attr):
                self.lum_files.add(f)
            elif ch == "a":
                self.alpha_files.add(f)     # 本物のアルファを使うファイル（ルミナンスにしてはいけない）
            one = {"r": "outColorR", "g": "outColorG", "b": "outColorB", "a": "outAlpha", "lum": "outAlpha",
                   "rgb": "outColorR"}[ch]
            if color_attr and (is_color or ch == "rgb"):
                cmds.connectAttr(f + ".outColor", plug, force=True)
            elif color_attr:
                for c in "RGB":
                    cmds.connectAttr(f + "." + one, plug + c, force=True)
            else:
                cmds.connectAttr(f + "." + one, plug, force=True)
        try:
            self._v2_extra(cm, target, sh)
        except Exception as e:
            core.log("共通言語 v2 の追加パラメータを入れられません %s: %s" % (sh, e))
        if target != "VRayMtl":
            self._graphs(cm, table, sh)
        for f in self.lum_files - self.alpha_files:
            if cmds.objExists(f):
                cmds.setAttr(f + ".alphaIsLuminance", 1)
        if target == "VRayMtl":
            self._vray_finish(cm, sh, sg)
            return sh
        n = cm.get("normal")
        if n and n.get("tex") and cmds.attributeQuery("normalCamera", node=sh, exists=True):
            f = self.file_node(dict(n["tex"], cs="raw"), data=True)
            if self.arnold:
                nm = cmds.shadingNode("aiNormalMap", asUtility=True)
                cmds.connectAttr(f + ".outColor", nm + ".input", force=True)
                cmds.setAttr(nm + ".strength", float(n.get("strength", 1.0)))
                cmds.setAttr(nm + ".invertY", bool(n.get("flip_y")))
                cmds.connectAttr(nm + ".outValue", sh + ".normalCamera", force=True)
            else:
                b = cmds.shadingNode("bump2d", asUtility=True)
                cmds.setAttr(b + ".bumpInterp", 1)
                cmds.connectAttr(f + ".outAlpha", b + ".bumpValue", force=True)
                cmds.connectAttr(b + ".outNormal", sh + ".normalCamera", force=True)
        elif cm.get("bump") and cm["bump"].get("tex") and cmds.attributeQuery("normalCamera", node=sh, exists=True):
            f = self.file_node(dict(cm["bump"]["tex"], cs="raw"), data=True)
            cmds.setAttr(f + ".alphaIsLuminance", 1)
            b = cmds.shadingNode("bump2d", asUtility=True)
            cmds.setAttr(b + ".bumpInterp", 0)
            cmds.setAttr(b + ".bumpDepth", float(cm["bump"].get("depth", 1.0)))
            cmds.connectAttr(f + ".outAlpha", b + ".bumpValue", force=True)
            cmds.connectAttr(b + ".outNormal", sh + ".normalCamera", force=True)
        d = cm.get("displacement")
        if sg and d and d.get("tex"):
            f = self.file_node(dict(d["tex"], cs="raw"), data=True)
            cmds.setAttr(f + ".alphaIsLuminance", 1)
            ds = cmds.shadingNode("displacementShader", asShader=True)
            cmds.connectAttr(f + ".outAlpha", ds + ".displacement", force=True)
            try:
                cmds.setAttr(ds + ".scale", float(d.get("scale", 1.0)))
            except Exception:
                pass
            cmds.connectAttr(ds + ".displacement", sg + ".displacementShader", force=True)
        return sh


    def _v2_extra(self, cm, target, sh):
        """v1 の 19 項目に無い v2 のパラメータ（_extract_v2_extra の逆）"""
        ex = matlang.extras(cm)
        if not ex:
            return
        mpu = up_and_mpu()[1]
        items = []          # (属性, 値, テクスチャ, 種類)
        if target in _STD_TYPES:
            kinds = {s: matlang.KIND[v2] for v2, s, _ in dict_std.STD_EXTRA}
            items = [(dict_std.camel(s), v, T, kinds[s]) for s, v, T in dict_std.write_std(ex, mpu)]
        elif target == "openPBRSurface":
            for v2, P in ex.items():
                v = P.get("value")
                if v is not None and v2 in matlang.units.LENGTH_PARAMS:
                    v = matlang.units.from_canonical_length(v, mpu)
                items.append((_opbr_attr(v2), v, P.get("tex"), matlang.KIND[v2]))
        for attr, v, T, kind in items:
            if not cmds.attributeQuery(attr, node=sh, exists=True):
                continue
            plug = sh + "." + attr
            if v is not None:
                try:
                    if kind == "c":
                        c = list(v)[:3] if isinstance(v, (list, tuple)) else [v] * 3
                        cmds.setAttr(plug, c[0], c[1], c[2], type="double3")
                    else:
                        cmds.setAttr(plug, bool(v) if kind == "b" else float(v))
                except Exception:
                    pass
            if T and kind != "b":
                f = self.file_node(T, data=kind != "c")
                if kind == "c":
                    cmds.connectAttr(f + ".outColor", plug, force=True)
                else:
                    ch = T.get("ch", "r")
                    if ch in ("r", "rgb", "lum"):
                        self.lum_files.add(f)
                    elif ch == "a":
                        self.alpha_files.add(f)
                    one = {"r": "outAlpha", "rgb": "outAlpha", "lum": "outAlpha", "g": "outColorG", "b": "outColorB",
                           "a": "outAlpha"}.get(ch, "outAlpha")
                    cmds.connectAttr(f + "." + one, plug, force=True)

    # ---- ノード層（語彙 → Maya のノード）。組めないもの（spu:bake・Maya に無い重ね方など）は焼いた画像のまま ----
    def _graphs(self, cm, table, sh):
        from .matlang import graph as G
        for key, attr in table.items():
            g = (cm.get(key) or {}).get("node")
            if not G.is_node(g) or not cmds.attributeQuery(attr, node=sh, exists=True):
                continue
            plug = sh + "." + attr
            if G.has_untranslatable(g):
                _tag_graph(plug, g)
                continue
            made = set(cmds.ls())
            try:
                out = _MayaGraph(self).build(g)
            except Exception as e:
                extra = set(cmds.ls()) - made
                if extra:
                    cmds.delete(list(extra))
                core.log("ノード層を組めません（焼いた画像を使います）%s.%s: %s" % (sh, key, e))
                _tag_graph(plug, g)
                continue
            old = cmds.listConnections(plug, s=True, d=False) or []
            if not old and cmds.getAttr(plug, type=True) in ("float3", "double3"):
                for c in cmds.attributeQuery(attr, node=sh, listChildren=True) or []:
                    old += cmds.listConnections(sh + "." + c, s=True, d=False) or []
            _MayaGraph.feed(plug, out)
            for n in set(old):        # 焼いた画像の file ノード（ほかで使っていなければ）を片付ける
                users = [c for c in (cmds.listConnections(n, s=False, d=True) or [])
                         if cmds.nodeType(c) not in ("defaultTextureList", "place2dTexture")] if cmds.objExists(n) else [1]
                if cmds.nodeType(n) == "file" and not users:
                    p2d = cmds.listConnections(n + ".uvCoord", s=True, d=False) or []
                    cmds.delete([n] + p2d)
                    self.files = {k: v for k, v in self.files.items() if v != n}
                    self.lum_files.discard(n)
                    self.alpha_files.discard(n)

    def _vray_finish(self, cm, sh, sg):
        """VRayMtl だけの設定: 屈折の IOR・ラフネス、バンプ / ノーマル（bumpMap）、ディスプレイスメント"""
        ior = (cm.get("specular_ior") or {}).get("value")
        if ior is not None:
            cmds.setAttr(sh + ".refractionIOR", float(ior))
        tw = float((cm.get("transmission_weight") or {}).get("value", 0.0) or 0.0)
        if tw > 0:
            # 屈折のラフネスは反射と同じ（standard surface と同じ考え方）。色が無ければ白
            if not (cm.get("transmission_color") or {}).get("value") and not (cm.get("transmission_color") or {}).get("tex"):
                cmds.setAttr(sh + ".refractionColor", 1, 1, 1, type="double3")
            src = cmds.listConnections(sh + ".reflectionGlossiness", s=True, d=False, plugs=True) or []
            if src:
                cmds.connectAttr(src[0], sh + ".refractionGlossiness", force=True)
            else:
                cmds.setAttr(sh + ".refractionGlossiness", cmds.getAttr(sh + ".reflectionGlossiness"))
        if _needs_cutout(cm) and (cm.get("opacity") or {}).get("tex"):
            try:
                cmds.setAttr(sh + ".opacityMode", 1)      # 切り抜きのテクスチャはクリップ（ノイズが出ない）
            except Exception:
                pass
        n = cm.get("normal")
        b = cm.get("bump")
        if n and n.get("tex"):
            f = self.file_node(dict(n["tex"], cs="raw"), data=True)
            cmds.setAttr(sh + ".bumpMapType", 1)
            cmds.setAttr(sh + ".bumpMult", float(n.get("strength", 1.0)))
            if n.get("flip_y"):
                # DirectX 形式: 緑だけ反転してつなぐ
                r = cmds.shadingNode("reverse", asUtility=True)
                cmds.connectAttr(f + ".outColor", r + ".input", force=True)
                cmds.connectAttr(f + ".outColorR", sh + ".bumpMapR", force=True)
                cmds.connectAttr(r + ".outputY", sh + ".bumpMapG", force=True)
                cmds.connectAttr(f + ".outColorB", sh + ".bumpMapB", force=True)
            else:
                cmds.connectAttr(f + ".outColor", sh + ".bumpMap", force=True)
        elif b and b.get("tex"):
            f = self.file_node(dict(b["tex"], cs="raw"), data=True)
            cmds.setAttr(sh + ".bumpMapType", 0)
            cmds.setAttr(sh + ".bumpMult", float(b.get("depth", 1.0)))
            cmds.connectAttr(f + ".outColor", sh + ".bumpMap", force=True)
        d = cm.get("displacement")
        if sg and d and d.get("tex"):
            f = self.file_node(dict(d["tex"], cs="raw"), data=True)
            cmds.setAttr(f + ".alphaIsLuminance", 1)
            ds = cmds.shadingNode("displacementShader", asShader=True)
            cmds.connectAttr(f + ".outAlpha", ds + ".displacement", force=True)
            try:
                cmds.setAttr(ds + ".scale", float(d.get("scale", 1.0)))
            except Exception:
                pass
            cmds.connectAttr(ds + ".displacement", sg + ".displacementShader", force=True)


# ストックで選んだ書き出し先（Painter の「書き出し先」）→ Maya で組むマテリアル
_RENDER_TARGET = {"arnold": "aiStandardSurface", "vray": "VRayMtl", "standard": "standardSurface"}
_RT_WARNED = set()


def _target_for(cm, pref):
    exists = lambda t: t in _node_types()
    if pref and pref != "auto" and pref in TABLES and exists(pref):
        return pref
    rt_ = cm.get("render_target")
    if rt_ in _RENDER_TARGET:
        t = _RENDER_TARGET[rt_]
        if exists(t):
            return t
        if rt_ not in _RT_WARNED:
            _RT_WARNED.add(rt_)
            core.log("書き出し先は %s ですが、この Maya では %s が使えません（プラグインが読み込まれていない）。"
                     "いつもの組み方にします" % ({"arnold": "Arnold", "vray": "V-Ray"}.get(rt_, rt_), t))
    # レンダラーが V-Ray なら VRayMtl で組む（V-Ray から来たマテリアルも、V-Ray が読み込まれていれば VRayMtl に戻す）
    if _vray_active():
        return "VRayMtl"
    src = cm.get("source_type")
    if src in ("standardSurface", "openPBRSurface", "aiStandardSurface", "aiFlat", "aiToon") and exists(src):
        return src
    if src in ("VRayMtl", "VRayMtl_vray") and exists("VRayMtl"):
        return "VRayMtl"
    if cm.get("model") == "openpbr" and exists("openPBRSurface"):
        return "openPBRSurface"
    # Maya の現場の標準は Arnold の aiStandardSurface（MtoA が読み込まれていれば）。無ければ Maya 標準の standardSurface
    if exists("aiStandardSurface") and cmds.pluginInfo("mtoa", q=True, loaded=True):
        return "aiStandardSurface"
    return "standardSurface"


def _needs_cutout(cm):
    """不透明度（切り抜き）を使うマテリアルか。Arnold では形状側の Opaque を切らないと不透明度が効かない"""
    op = cm.get("opacity") or {}
    v = op.get("value")
    return bool(op.get("tex")) or (v is not None and float(v[0] if isinstance(v, (list, tuple)) else v) < 0.999)


def _set_not_opaque(nodes):
    for n in nodes:
        shapes = [n] if cmds.nodeType(n) == "mesh" else (cmds.listRelatives(n, shapes=True, fullPath=True, noIntermediate=True) or [])
        for sh in shapes:
            if cmds.attributeQuery("aiOpaque", node=sh, exists=True):
                try:
                    cmds.setAttr(sh + ".aiOpaque", 0)
                except Exception:
                    pass


# --------------------------------------------------------------------------------------
# マテリアルのストックの割り当て（core.assign_material_stock）
# --------------------------------------------------------------------------------------
def material_targets():
    """選択からマテリアルの割り当て先: メッシュ × 今付いているシェーディンググループごと（選んだフェースはそのフェース）"""
    sel = cmds.ls(sl=True, long=True) or []
    out, seen = [], set()
    faces = {}
    shapes = []
    for s_ in sel:
        if "." in s_.split("|")[-1]:
            if ".f[" in s_:
                obj = cmds.ls(s_, objectsOnly=True, long=True) or []
                if obj:
                    faces.setdefault(obj[0], []).append(s_)
            continue
        if cmds.nodeType(s_) == "mesh":
            shapes.append(s_)
        else:
            shapes += cmds.listRelatives(s_, allDescendents=True, type="mesh", fullPath=True, noIntermediate=True) or []
    for sh in shapes:
        if sh in seen or cmds.getAttr(sh + ".intermediateObject"):
            continue
        seen.add(sh)
        tr = (cmds.listRelatives(sh, parent=True, fullPath=True) or [sh])[0]
        sgs = sorted(set(cmds.listConnections(sh, type="shadingEngine") or []))
        if not sgs:
            out.append({"key": (sh, None), "object": tr, "objects": [tr, sh], "material": []})
        for sg in sgs:
            shader = (cmds.listConnections(sg + ".surfaceShader") or [""])[0]
            out.append({"key": (sh, sg), "object": tr, "objects": [tr, sh], "material": [n for n in (shader, sg) if n]})
    for obj, fs in faces.items():
        tr = obj if cmds.nodeType(obj) != "mesh" else (cmds.listRelatives(obj, parent=True, fullPath=True) or [obj])[0]
        out.append({"key": (fs, None), "object": tr, "objects": [tr, obj], "material": []})
    return out


def _members_of(sg, shape):
    """シェーディンググループの中で、このメッシュ（とそのフェース）に当たるもの"""
    mem = cmds.sets(sg, q=True) or []
    if not mem:
        return []
    tr = (cmds.listRelatives(shape, parent=True, fullPath=True) or [""])[0]
    out = []
    for m in mem:
        o = cmds.ls(m, objectsOnly=True, long=True) or []
        if o and o[0] in (shape, tr):
            out.append(m)
    return out


def assign_materials(plan, mats, stock):
    """plan [(target, key)] → そのストックのマテリアルを aiStandardSurface（Arnold が無ければ standardSurface）で作って割り当てる。
    同じストックの同じマテリアルが前に作ってあれば、それを使う。target が None のものは作るだけ"""
    b = _Builder()
    built, done = {}, []
    tag = "spuStock"
    existing = {}
    for sh in set(cmds.ls("::*." + tag, objectsOnly=True) or []):
        try:
            existing[cmds.getAttr(sh + "." + tag)] = sh
        except Exception:
            pass
    cmds.undoInfo(openChunk=True, chunkName="StockPasteUSD_assign")
    try:
        for t, key in plan:
            cm = mats[key]
            ident = "%s/%s" % (stock.id, key)
            if key not in built:
                sh = existing.get(ident)
                if sh and cmds.objExists(sh):
                    sg = (cmds.listConnections(sh + ".outColor", type="shadingEngine") or [None])[0]
                else:
                    sh, sg = None, None
                if not sg:
                    nm = core.sanitize(cm.get("name") or "material")
                    if cmds.objExists(nm):          # 同じ名前（貼る前のマテリアルなど）があると末尾の番号が変わって紛らわしい
                        cm = dict(cm, name="%s_%s" % (nm, (stock.meta.get("source") or {}).get("app") or "stock"))
                    sh = b.build(cm, _target_for(cm, core.opt("material_target")))
                    sg = cmds.sets(renderable=True, noSurfaceShader=True, empty=True, name=sh + "SG")
                    cmds.connectAttr(sh + ".outColor", sg + ".surfaceShader", force=True)
                    if not cmds.attributeQuery(tag, node=sh, exists=True):
                        cmds.addAttr(sh, longName=tag, dataType="string")
                    cmds.setAttr(sh + "." + tag, ident, type="string")
                    done.append(sh)
                built[key] = sg
            if t is None:
                continue
            target, old_sg = t["key"]
            if isinstance(target, list):                  # 選んだフェース
                members = target
            elif old_sg:
                members = _members_of(old_sg, target) or [target]
            else:
                members = [target]
            cmds.sets(members, e=True, forceElement=built[key])
            if _needs_cutout(cm):
                _set_not_opaque(t["objects"][1:] or [t["object"]])
            if t["object"] not in done:
                done.append(t["object"])
    finally:
        cmds.undoInfo(closeChunk=True)
    return done


# --------------------------------------------------------------------------------------
# 読み込み
# --------------------------------------------------------------------------------------
def import_usd(path, mats, o):
    _ensure_usd()
    _BEFORE_CURVES[0] = len(cmds.ls(type=("animCurveTL", "animCurveTA", "animCurveTU", "animCurveTT")) or [])
    before = set(cmds.ls(assemblies=True, long=True) or [])
    cmds.undoInfo(openChunk=True, chunkName="StockPasteUSD")
    new = []
    try:
        try:
            if clean_tmp_namespaces():
                core.log("前のペーストを Undo したときの残りを片付けました")
        except Exception:
            pass
        # 一時名前空間に読み込む: 名前の衝突が起きないので USD のマテリアル名と確実に対応が取れる
        tmp, i = "SPUSD_TMP", 0
        while cmds.namespace(exists=":" + tmp):
            i += 1
            tmp = "SPUSD_TMP%d" % i
        prev = cmds.namespaceInfo(currentNamespace=True, absoluteName=True)
        cmds.namespace(add=tmp, parent=":")
        try:
            _import_into(tmp, prev, path, mats, o)
        finally:
            # 途中で失敗しても一時名前空間には残さない（残すと、次のペーストの片付け（clean_tmp_namespaces）で
            # 読み込んだもの・ユーザーがその後に手を加えたものごと消えてしまう）
            _release_tmp_namespace(tmp, o.get("namespace"))
        new = [n for n in (cmds.ls(assemblies=True, long=True) or []) if n not in before]
        if new:
            cmds.select(new, replace=True)
    finally:
        cmds.undoInfo(closeChunk=True)
    return [n.split("|")[-1] for n in new]


def _release_tmp_namespace(tmp, want):
    """一時名前空間を、指定の名前空間に変える（want があるとき）か、ルートにまとめる"""
    if not cmds.namespace(exists=":" + tmp):
        return
    try:
        if want:
            ns, base, i = core.sanitize(want), core.sanitize(want), 1
            while cmds.namespace(exists=":" + ns):
                ns = "%s%d" % (base, i)
                i += 1
            cmds.namespace(rename=(":" + tmp, ns), parent=":")
            return
    except Exception as e:
        core.log("名前空間を付けられません（名前空間なしで貼ります）: %s" % e)
    cmds.namespace(removeNamespace=":" + tmp, mergeNamespaceWithRoot=True)


def _import_into(tmp, prev, path, mats, o):
    cmds.namespace(set=":" + tmp)
    try:
        _call_usd(cmds.mayaUSDImport, dict(file=path, primPath="/", readAnimData=bool(o.get("animation")),
                                           shadingMode=[["useRegistry", "UsdPreviewSurface"]],
                                           preferredMaterial="none"))
        if mats:
            b = _Builder()
            for sg in cmds.ls(tmp + ":*", type="shadingEngine") or []:
                cm = mats.get(usdkit.nkey(sg.split(":")[-1]))
                if not cm:
                    continue
                old = cmds.listConnections(sg + ".surfaceShader", s=True, d=False) or []
                try:
                    sh = disp = None
                    nat = cm.get("native") or {}
                    if nat.get("app") == "maya" and o.get("native_materials", True):
                        # Maya から来たマテリアルは、元のシェーディングネットワークをそのまま作り直す
                        try:
                            r = _rebuild_network(nat)
                            if r:
                                sh, disp = r
                        except Exception as e:
                            core.log("元のシェーディングネットワークを作り直せません（標準ノードで組みます） %s: %s" % (sg, e))
                            sh = None
                    if sh is None:
                        sh = b.build(cm, _target_for(cm, o.get("material_target")), sg)
                    out = "outColor" if cmds.attributeQuery("outColor", node=sh, exists=True) else "message"
                    cmds.connectAttr(sh + "." + out, sg + ".surfaceShader", force=True)
                    if disp:
                        da = "displacement" if cmds.attributeQuery("displacement", node=disp, exists=True) else "outColor"
                        cmds.connectAttr(disp + "." + da, sg + ".displacementShader", force=True)
                    if old:
                        cmds.delete(old)
                    if _needs_cutout(cm):
                        _set_not_opaque(cmds.ls(cmds.sets(sg, q=True) or [], objectsOnly=True, long=True) or [])
                    _fix_names(sg, sh, cm, nat if sh and nat.get("app") == "maya" else None, tmp)
                except Exception as e:
                    core.log("マテリアルを組み立てられません %s: %s" % (sg, e))
        if o.get("instance_groups"):
            try:
                share_instances(o["instance_groups"], tmp)
            except Exception as e:
                core.log("同じ形のメッシュをインスタンスにできません（そのまま貼ります）: %s" % e)
        pcs = _point_cache_info(path)
        if pcs:
            t_pc = time.time()
            try:
                n_pc = _attach_point_cache(pcs, tmp)
            except Exception as e:      # pxrUsdStageNode が無い Maya USD など
                n_pc = 0
                core.notify("頂点アニメーションを付けられません（最初の形のまま貼ります）: %s" % e, error=True)
            core.log("頂点アニメーションを USD から直接読むデフォーマーで付けました: %d 個（%.2fs）" % (n_pc, time.time() - t_pc))
        _drop_material_scopes(path, tmp)
        try:
            _finish_track(path, tmp)
        except Exception as e:
            core.log("カメラ・ロケーターの仕上げをスキップ: %s" % e)
        if o.get("lights"):
            try:
                create_lights(o["lights"], o, tmp, lambda p_: _node_of_path(p_, tmp))
            except Exception as e:
                import traceback
                core.log("ライトを作れません: %s\n%s" % (e, traceback.format_exc()))
    finally:
        try:
            cmds.namespace(set=prev)
        except Exception:
            cmds.namespace(set=":")


def _node_of_path(usd_path, ns):
    """USD のプリムのパス → 読み込んだ Maya のノード（一時名前空間の中。単位の変換用のグループの下でも、パスの末尾で探す）"""
    if not usd_path:
        return None
    segs = [s for s in str(usd_path).strip("/").split("/") if s]
    if not segs:
        return None
    tail = "|" + "|".join("%s:%s" % (ns, s) for s in segs)
    for n in cmds.ls("%s:%s" % (ns, segs[-1]), long=True) or []:
        if n == tail or n.endswith(tail):
            return n
    return None


def _finish_track(path, ns):
    """3D トラッキング: ロケーター（stockPaste:locator）に locator のシェイプを付ける（Maya USD は空のトランスフォームとして読む）。
    カメラはフィルムフィット（stockPaste:filmFit）を戻し、解像度がシーンと違えば知らせる"""
    from pxr import Usd, UsdGeom
    from . import track
    st = Usd.Stage.Open(path, Usd.Stage.LoadNone)
    n_loc, warn = 0, []
    fits = {v: k for k, v in _FILM_FIT.items()}

    def node_of(prim):
        # m などのシーンでは Maya USD が単位の変換用のグループ（…_converted）の下に読み込むので、パスの末尾で探す
        tail = "|" + "|".join("%s:%s" % (ns, s) for s in str(prim.GetPath()).strip("/").split("/"))
        for n in cmds.ls("%s:%s" % (ns, prim.GetName()), long=True, type="transform") or []:
            if n == tail or n.endswith(tail):
                return n
        return None

    for prim in st.Traverse():
        if prim.IsA(UsdGeom.Camera):
            n = node_of(prim)
            shp = _camera_shape(n) if n else None
            if not shp:
                continue
            a = prim.GetAttribute(track.FIT_ATTR)
            if a and a.HasAuthoredValue() and str(a.Get()) in fits:
                cmds.setAttr(shp + ".filmFit", fits[str(a.Get())])
            r = prim.GetAttribute(track.RES_ATTR)
            if r and r.HasAuthoredValue():
                w, h = (int(v) for v in r.Get())
                pa_ = prim.GetAttribute(track.PA_ATTR)
                pa = float(pa_.Get()) if pa_ and pa_.HasAuthoredValue() else 1.0
                sw, sh = cmds.getAttr("defaultResolution.width"), cmds.getAttr("defaultResolution.height")
                spa = float(cmds.getAttr("defaultResolution.pixelAspect") or 1.0)
                if abs(w * pa / float(h) - sw * spa / float(sh)) > 1e-3:
                    warn.append("%s（%dx%d・ピクセル比 %g）" % (prim.GetName(), w, h, pa))
            continue
        a = prim.GetAttribute(track.LOCATOR_ATTR)
        if not (a and a.HasAuthoredValue() and a.Get()):
            continue
        n = node_of(prim)
        if not n or cmds.listRelatives(n, shapes=True):
            continue
        cmds.createNode("locator", parent=n, name=n.split("|")[-1].split(":")[-1] + "Shape")
        n_loc += 1
    if n_loc:
        core.log("ロケーターを %d 個作りました" % n_loc)
    if warn:
        core.notify("カメラの画像の縦横比がシーンのレンダリング解像度と違います（同じ画にするには解像度を合わせてください）: %s"
                    % ", ".join(warn[:5]), error=True)


def _drop_material_scopes(path, ns):
    """マテリアルだけを入れる USD の Scope（/mtl など）は Maya USD が空のトランスフォームとして読むので消す"""
    try:
        from pxr import Usd
        st = Usd.Stage.Open(path, Usd.Stage.LoadNone)
        for n in cmds.ls(ns + ":*", assemblies=True, long=True) or []:
            if cmds.listRelatives(n, allDescendents=True):
                continue
            prim = st.GetPrimAtPath("/" + n.split("|")[-1].split(":")[-1])
            if prim and prim.GetTypeName() == "Scope":
                cmds.delete(n)
    except Exception as e:
        core.log("マテリアルの入れ物を片付けられません: %s" % e)


def _fix_names(sg, sh, cm, nat, ns):
    """
    Maya USD はシェーディンググループを USD のマテリアル名で作るので、同じ名前でシェーダーを作ると
    Maya が末尾の番号をずらす（aiStandardSurface1 → aiStandardSurface2、Material #150 → #157 など）。
    シェーディンググループを「名前 + SG」にして、シェーダーを元の名前に戻す
    （名前がずれると、Painter のテクスチャセット名との対応も取れなくなる）
    """
    want = (nat.get("root") or "").split(":")[-1] if nat else None
    if not want:
        want = core.sanitize(cm.get("name") or sg.split(":")[-1])
        # Maya の書き出しは USD のマテリアル名を SG の名前（xxxSG）にする。他のツールを通って戻ってくると
        # それがシェーダー名になり、貼るたびに SG が増えていた（xxxSG → xxxSGSG。v4 で修正）
        if len(want) > 2 and want.lower().endswith("sg"):
            want = want[:-2]
    leaf = sg.split(":")[-1]
    try:
        if leaf == want or not leaf.lower().endswith("sg"):
            sg = cmds.rename(sg, "%s:%sSG" % (ns, leaf))
        if sh and sh.split(":")[-1] != want and cmds.nodeType(sh) != "shadingEngine":
            cmds.rename(sh, "%s:%s" % (ns, want))
    except Exception as e:
        core.log("マテリアルの名前を直せません %s: %s" % (sg, e))


# --------------------------------------------------------------------------------------
# ライト（ストック: Maya / Arnold / V-Ray のライト → 共通の形。ペースト: 共通の形 → 今のレンダラーのライト）
# --------------------------------------------------------------------------------------
_ARNOLD_LIGHTS = ("aiAreaLight", "aiSkyDomeLight", "aiPhotometricLight", "aiMeshLight")
_MAYA_LIGHTS = ("pointLight", "spotLight", "directionalLight", "areaLight")
_VRAY_LIGHTS = ("VRayLightRectShape", "VRayLightSphereShape", "VRayLightDomeShape", "VRayLightIESShape", "VRaySunShape")
_LIGHT_TYPES = _MAYA_LIGHTS + _ARNOLD_LIGHTS + _VRAY_LIGHTS
_CM = 0.01                      # Maya の内部単位（cm）→ m
# Maya の IES ライト（aiPhotometricLight・VRayLightIESShape）は、配光の真下（0 度）がローカルの -Y（実測: calib_maya2）。
# UsdLux は -Z。ノードの行列 = _IES_PRE · USD の行列（ノードの Y = USD の Z、ノードの Z = USD の -Y）
_IES_NODES = ("aiPhotometricLight", "VRayLightIESShape")
_IES_PRE = [[1.0, 0.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, -1.0, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]]
_IES_PRE_INV = [[1.0, 0.0, 0.0, 0.0], [0.0, 0.0, -1.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]]


def track_mul(a, b):
    from . import track
    return track.mul(a, b)


def _ga(node, attr, default=None, t=None):
    try:
        if not cmds.attributeQuery(attr.split(".")[0], node=node, exists=True):
            return default
        v = cmds.getAttr(node + "." + attr, time=t) if t is not None else cmds.getAttr(node + "." + attr)
        if isinstance(v, list) and v and isinstance(v[0], tuple):
            v = list(v[0])
        return v
    except Exception:
        return default


def _sa(node, attr, *v, **kw):
    """属性があれば入れる（無いもの・ロックされたものは黙って飛ばす）"""
    try:
        if not cmds.attributeQuery(attr.split(".")[0], node=node, exists=True):
            return False
        cmds.setAttr(node + "." + attr, *v, **kw)
        return True
    except Exception:
        return False


def _chain_of(node):
    return [x for x in node.split("|") if x]


def _world_m(node, t=None):
    """worldMatrix（行ベクトル形式）→ (行列 メートル・スケールなし, スケール[3])"""
    m = cmds.getAttr(node + ".worldMatrix[0]", time=t) if t is not None else cmds.getAttr(node + ".worldMatrix[0]")
    M = [[float(m[i * 4 + j]) for j in range(4)] for i in range(4)]
    s = [math.sqrt(sum(M[i][j] ** 2 for j in range(3))) for i in range(3)]
    for i in range(3):
        for j in range(3):
            M[i][j] /= (s[i] or 1.0)
    for j in range(3):
        M[3][j] *= _CM
    return M, s


def _light_nodes(roots):
    """書き出すものの中のライト: [(シェイプ, トランスフォーム)]。メッシュライト（aiMeshLight / V-Ray）も"""
    out = []
    shapes = cmds.listRelatives(roots, allDescendents=True, fullPath=True) or []
    shapes += cmds.listRelatives(roots, shapes=True, fullPath=True) or []
    for s in sorted(set(shapes)):
        try:
            if cmds.nodeType(s) in _LIGHT_TYPES and not _ga(s, "intermediateObject", False):
                out.append((s, cmds.listRelatives(s, parent=True, fullPath=True)[0]))
        except Exception:
            pass
    # V-Ray のメッシュライト（VRayLightMesh はセット: メンバーのメッシュが光る）
    if "VRayLightMesh" in _node_types():
        under = set(cmds.ls(cmds.listRelatives(roots, allDescendents=True, fullPath=True, type="mesh") or [], long=True))
        under |= set(cmds.ls(roots, long=True))
        for vl in cmds.ls(type="VRayLightMesh") or []:
            for m in cmds.ls(cmds.sets(vl, q=True) or [], long=True) or []:
                shp = m if cmds.nodeType(m) == "mesh" else (cmds.listRelatives(m, shapes=True, fullPath=True, type="mesh") or [None])[0]
                if shp and (shp in under or any(shp.startswith(r + "|") for r in roots)):
                    out.append((vl, shp))
    return out


def _mesh_lights_sources(roots):
    """aiMeshLight / VRayLightMesh が使っているメッシュのトランスフォーム（書き出しに足す）"""
    extra = []
    for s, x in _light_nodes(roots):
        nt = cmds.nodeType(s)
        if nt == "aiMeshLight":
            src = cmds.listConnections(s + ".inMesh", s=True, d=False, shapes=True) or []
            if src:
                p = cmds.listRelatives(src[0], parent=True, fullPath=True)
                if p:
                    extra.append(p[0])
    return extra


def _area_world_m2(mesh):
    try:
        return float(cmds.polyEvaluate(mesh, worldArea=True)) * _CM * _CM
    except Exception:
        return 1.0


def _file_upstream(node, attr):
    """属性につながった file ノードの画像のパス"""
    src = cmds.listConnections(node + "." + attr, s=True, d=False) or []
    for n in src:
        if cmds.nodeType(n) == "file":
            return (cmds.getAttr(n + ".fileTextureName") or "").replace("\\", "/") or None
        if cmds.nodeType(n) == "aiImage":
            return (cmds.getAttr(n + ".filename") or "").replace("\\", "/") or None
    return None


def _dump_light(shape):
    """元のノードの全設定（既定値と違うもの）と、つながったテクスチャ（Dome の HDRI など）"""
    nt = cmds.nodeType(shape)
    attrs = {}
    dst_connected = set(p.split(".", 1)[1] for p in (cmds.listConnections(shape, s=True, d=False, c=True, p=True) or [])[0::2])
    for a in cmds.listAttr(shape, write=True, hasData=True) or []:
        if a in _NATIVE_SKIP_ATTRS or a in dst_connected or a.startswith(_NATIVE_SKIP_PREFIX) or "." in a:
            continue
        if a in ("visibility", "intermediateObject", "template", "lodVisibility", "instObjGroups", "renderInfo",
                 "ghosting", "useObjectColor", "objectColor", "wireColorRGB", "hiddenInOutliner"):
            continue
        try:
            t = cmds.getAttr(shape + "." + a, type=True)
        except Exception:
            continue
        if t not in _NATIVE_TYPES:
            continue
        try:
            v = cmds.getAttr(shape + "." + a)
        except Exception:
            continue
        if isinstance(v, list) and v and isinstance(v[0], tuple):
            v = list(v[0])
        if t != "string":
            # 既定値と同じものは書かない（JSON を小さく）
            try:
                dv = cmds.attributeQuery(a, node=shape, listDefault=True)
                vv = v if isinstance(v, list) else [v]
                if dv is not None and len(dv) == len(vv) and all(abs(float(x) - float(y)) < 1e-9 for x, y in zip(vv, dv)):
                    continue
            except Exception:
                pass
        elif not v:
            continue
        attrs[a] = [t, v]
    net, files = None, []
    for a in ("color", "domeTex", "rectTex", "filterColor"):
        src = cmds.listConnections(shape + "." + a, s=True, d=False) if cmds.attributeQuery(a, node=shape, exists=True) else None
        if src:
            try:
                net = {"attr": a, "net": _dump_network(src[0])}
                for f in net["net"].get("files") or []:
                    files.append({"node": f["node"], "attr": f["attr"], "path": f["path"]})
            except Exception:
                net = None
            break
    for a in ("aiFilename", "iesFile"):
        p = _ga(shape, a)
        if p:
            files.append({"node": None, "attr": a, "path": str(p).replace("\\", "/")})
            attrs.pop(a, None)
    # キーのある属性（強さ・色など）: キーをそのまま保存
    keys = {}
    c =cmds.listConnections(shape, s=True, d=False, c=True, p=False) or []
    for dst, src in zip(c[0::2], c[1::2]):
        if cmds.objectType(src, isAType="animCurve"):
            a = dst.split(".", 1)[1]
            tv = cmds.keyframe(src, q=True, timeChange=True, valueChange=True) or []
            keys[a] = [[tv[i], tv[i + 1]] for i in range(0, len(tv), 2)]
    return {"app": "maya", "type": nt, "attrs": attrs, "net": net, "files": files, "keys": keys}


def _light_spec(shape, xf, frames):
    """Maya のライト 1 つ → lights.new_spec"""
    from . import lights
    nt = cmds.nodeType(shape)
    if nt == "VRayLightMesh":
        mesh = xf                      # メッシュのシェイプ
        mxf = cmds.listRelatives(mesh, parent=True, fullPath=True)[0]
        chain, name, node_for_xf = _chain_of(mxf) + ["light"], mxf.split("|")[-1].split(":")[-1], mxf
    else:
        chain, name, node_for_xf = _chain_of(xf), xf.split("|")[-1].split(":")[-1], xf
    anim = bool(frames) and _is_animated([node_for_xf], [shape] + _ancestors([node_for_xf]))
    ts = [float(f) for f in range(int(math.floor(frames[0])), int(math.ceil(frames[1])) + 1)] if anim else [None]
    sp = lights.new_spec(name, chain, "rect", source=nt)
    samples = []
    for t in ts:
        M, s = _world_m(node_for_xf, t)
        g = lambda a, d=None: _ga(shape, a, d, t)
        q, col = 1.0, list(g("color", [1.0, 1.0, 1.0]) or [1.0, 1.0, 1.0])
        if nt in ("pointLight", "spotLight"):
            r = float(g("aiRadius", 0.0) or 0.0) * _CM * (s[0] + s[1] + s[2]) / 3.0
            sp.update(type="sphere", point=r <= 0.0, radius=r)
            q = lights.arnold_to_q("point" if r <= 0 else "sphere", g("intensity", 1.0), g("aiExposure", 0.0),
                                   bool(g("aiNormalize", True)), _CM, radius_m=r)
            if nt == "spotLight":
                sp["spot"] = lights.spot_from_maya(float(g("coneAngle", 40.0)), float(g("penumbraAngle", 0.0)))
            sp["exposure"] = float(g("aiExposure", 0.0))
        elif nt == "directionalLight":
            sp.update(type="distant", angle=float(g("aiAngle", 0.0) or 0.0))
            q = float(g("intensity", 1.0)) * 2.0 ** float(g("aiExposure", 0.0))
            sp["exposure"] = float(g("aiExposure", 0.0))
        elif nt in ("areaLight", "aiAreaLight"):
            tr = g("aiTranslator", "quad") if nt == "aiAreaLight" else "quad"
            ex = float(g("exposure" if nt == "aiAreaLight" else "aiExposure", 0.0) or 0.0)
            norm = bool(g("normalize" if nt == "aiAreaLight" else "aiNormalize", True))
            if tr == "disk":
                r = (s[0] + s[1]) / 2.0 * _CM
                sp.update(type="disk", radius=r)
                a = math.pi * r * r
                q = lights.arnold_to_q("disk", g("intensity", 1.0), ex, norm, _CM, size_area_m2=a)
            elif tr == "cylinder":
                r, ln = (s[0] + s[2]) / 2.0 * _CM, 2.0 * s[1] * _CM
                sp.update(type="cylinder", radius=r, length=ln)
                # Arnold の円柱はローカルの Y が軸、UsdLux は X: ローカルの軸を入れ替える（X' = Y, Y' = -X）
                M = [M[1][:], [-v for v in M[0]], M[2][:], M[3][:]]
                M[1][3] = 0.0
                q = lights.arnold_to_q("cylinder", g("intensity", 1.0), ex, norm, _CM, size_area_m2=2 * math.pi * r * ln)
            else:
                w, h = 2.0 * s[0] * _CM, 2.0 * s[1] * _CM
                sp.update(type="rect", width=w, height=h)
                q = lights.arnold_to_q("rect", g("intensity", 1.0), ex, norm, _CM, size_area_m2=w * h)
            sp["exposure"] = ex
            sp["camera"] = float(g("aiCamera", 0.0) or 0.0) > 0.0
        elif nt == "aiSkyDomeLight":
            sp.update(type="dome", texture=_file_upstream(shape, "color"))
            q = float(g("intensity", 1.0)) * 2.0 ** float(g("aiExposure", 0.0))
            sp["exposure"] = float(g("aiExposure", 0.0))
            sp["camera"] = float(g("camera", 1.0) or 0.0) > 0.0
            if sp["texture"]:
                col = [1.0, 1.0, 1.0]
            if int(g("format", 2) or 2) != 2:
                core.log("Dome %s: latlong 以外の形式は latlong として渡します" % name)
        elif nt == "aiPhotometricLight":
            f = g("aiFilename", "") or ""
            r = float(g("aiRadius", 0.0) or 0.0) * _CM
            sp.update(type="sphere", point=True, radius=0.0, ies={"file": f, "radius": r})
            pk = lights.ies_peak(f)
            q = lights.arnold_to_q("ies", g("intensity", 1.0), g("exposure", 0.0), True, _CM, ies_peak_cd=pk)
            sp["exposure"] = float(g("exposure", 0.0) or 0.0)
        elif nt == "aiMeshLight":
            src = cmds.listConnections(shape + ".inMesh", s=True, d=False, shapes=True) or []
            mesh = cmds.ls(src[0], long=True)[0] if src else None
            mxf = cmds.listRelatives(mesh, parent=True, fullPath=True)[0] if mesh else xf
            sp.update(type="mesh", mesh_chain=_chain_of(mxf), mesh_visible=bool(g("showOriginalMesh", False)))
            a = _area_world_m2(mesh) if mesh else 1.0
            q = lights.arnold_to_q("mesh", g("intensity", 1.0), g("aiExposure", 0.0), bool(g("aiNormalize", True)), _CM,
                                   size_area_m2=a)
            sp["exposure"] = float(g("aiExposure", 0.0) or 0.0)
            sp["camera"] = bool(g("lightVisible", False))
        elif nt == "VRayLightRectShape":
            u, v = float(g("uSize", 1.0)) * s[0] * _CM, float(g("vSize", 1.0)) * s[1] * _CM
            if int(g("shapeType", 0) or 0) == 1:
                sp.update(type="disk", radius=u)
                a = math.pi * u * u
            else:
                sp.update(type="rect", width=2 * u, height=2 * v)
                a = 4 * u * v
            sp["two_sided"] = bool(g("doubleSided", False))
            q = lights.vray_to_q(g("units", 0), g("intensityMult", 1.0), a, sp["two_sided"])
            sp["camera"] = not bool(g("invisible", False))
            tex = _file_upstream(shape, "rectTex") if g("useRectTex", False) else None
            if tex:
                sp["texture"] = tex
        elif nt == "VRayLightSphereShape":
            r = float(g("radius", 1.0)) * (s[0] + s[1] + s[2]) / 3.0 * _CM
            sp.update(type="sphere", radius=r, point=r <= 0)
            q = lights.vray_to_q(g("units", 0), g("intensityMult", 1.0), 4 * math.pi * r * r)
            sp["camera"] = not bool(g("invisible", False))
        elif nt == "VRayLightDomeShape":
            sp.update(type="dome", texture=_file_upstream(shape, "domeTex") if g("useDomeTex", False) else None)
            q = float(g("intensityMult", 1.0))
            sp["camera"] = not bool(g("invisible", False))
            if sp["texture"]:
                col = [1.0, 1.0, 1.0]
        elif nt == "VRayLightIESShape":
            f = _ga(shape, "iesFile", "") or ""
            sp.update(type="sphere", point=True, radius=0.0, ies={"file": f})
            pk = lights.ies_peak(f) or lights.K_LM
            q = float(g("intensityMult", 1.0)) * pk / lights.K_LM
        elif nt == "VRaySunShape":
            sp.update(type="distant", sun=True, angle=0.53 * float(g("sizeMultiplier", 1.0) or 1.0))
            q = float(g("intensityMult", 1.0)) * lights.SUN_E
            sp["camera"] = not bool(g("invisible", False))
        elif nt == "VRayLightMesh":
            sp.update(type="mesh", mesh_chain=_chain_of(cmds.listRelatives(xf, parent=True, fullPath=True)[0]))
            sp["two_sided"] = bool(g("doubleSided", False))
            q = lights.vray_to_q(g("units", 0), g("intensityMult", 1.0), _area_world_m2(xf), sp["two_sided"])
            sp["camera"] = not bool(g("invisible", False))
        # 色温度
        if nt.startswith("VRay"):
            if int(g("colorMode", 0) or 0) == 1:
                sp["temperature"] = float(g("temperature", 6500.0))
        elif bool(g("aiUseColorTemperature", False)):
            sp["temperature"] = float(g("aiColorTemperature", 6500.0))
            q *= lights.arnold_temp_factor(sp["temperature"])      # Arnold（最大 = 1）→ UsdLux（輝度 = 1）
        if nt in _IES_NODES:
            M = track_mul(_IES_PRE_INV, M)
        samples.append({"t": t, "world": M, "q": float(q), "color": [float(c) for c in col[:3]]})
    g = lambda a, d=None: _ga(shape, a, d)
    if nt.startswith("VRay"):
        sp["shadow"] = bool(g("shadows", True))
        sp["diffuse"] = 1.0 if g("affectDiffuse", True) else 0.0
        sp["specular"] = 1.0 if g("affectSpecular", True) else 0.0
    else:
        sp["shadow"] = bool(g("aiCastShadows", True))
        sp["diffuse"] = float(g("aiDiffuse", 1.0)) * (1.0 if g("emitDiffuse", True) else 0.0)
        sp["specular"] = float(g("aiSpecular", 1.0)) * (1.0 if g("emitSpecular", True) else 0.0)
    if sp["type"] in ("sphere", "distant") and "camera" not in ("aiCamera",):
        if nt in _MAYA_LIGHTS or nt in ("aiPhotometricLight", "VRayLightIESShape"):
            sp["camera"] = False
    sp["samples"] = samples
    sp["q"], sp["color"] = samples[0]["q"], samples[0]["color"]
    if nt != "VRayLightMesh":
        try:
            sp["native"] = _dump_light(shape)
        except Exception as e:
            core.log("ライトの元の設定を保存できません %s: %s" % (shape, e))
    if sp.get("ies") and not os.path.isfile(sp["ies"]["file"] or ""):
        core.log("IES ファイルが見つかりません %s: %s" % (name, sp["ies"]["file"]))
    return sp


def _collect_lights(roots, frames):
    specs = []
    for shape, xf in _light_nodes(roots):
        try:
            specs.append(_light_spec(shape, xf, frames))
        except Exception as e:
            import traceback
            core.log("ライトを読み取れません %s: %s\n%s" % (shape, e, traceback.format_exc()))
    return specs


# ---- 貼り付け ----
def _light_target():
    """今のレンダラーに合わせたライトの種類: 'vray' / 'arnold' / 'maya'"""
    r = (cmds.getAttr("defaultRenderGlobals.currentRenderer") or "").lower()
    types = _node_types()
    if r == "vray" and "VRayLightRectShape" in types:
        return "vray"
    if "aiAreaLight" not in types:
        try:
            cmds.loadPlugin("mtoa", quiet=True)
            types = frozenset(cmds.allNodeTypes() or [])
            _NODE_TYPES["t"] = 0.0
        except Exception:
            pass
    if r in ("arnold", "") or "aiAreaLight" in types:
        return "arnold" if "aiAreaLight" in types else "maya"
    return "maya"


def _new_light(node_type, name, parent):
    """ライトを作る → (トランスフォーム, シェイプ)"""
    if node_type == "aiMeshLight":
        raise ValueError("mesh")
    n = cmds.shadingNode(node_type, asLight=True, name=name)
    if cmds.objectType(n, isAType="shape"):
        x = cmds.listRelatives(n, parent=True, fullPath=True)[0]
        s = cmds.ls(n, long=True)[0]
    else:
        x = cmds.ls(n, long=True)[0]
        s = (cmds.listRelatives(x, shapes=True, fullPath=True) or [x])[0]
    if x != s:
        x = cmds.ls(cmds.rename(x, name), long=True)[0]
        s = (cmds.listRelatives(x, shapes=True, fullPath=True) or [x])[0]
        try:
            s = cmds.ls(cmds.rename(s, name.split(":")[-1] + "Shape"), long=True)[0]
        except Exception:
            pass
    if parent:
        x = cmds.parent(x, parent, relative=True)[0]
        x = cmds.ls(x, long=True)[0]
        s = (cmds.listRelatives(x, shapes=True, fullPath=True) or [x])[0]
    return x, s


def _adopt_existing(x, l, node_of):
    """子を持つライト（USD では Xform として読み込まれた）: 読み込んだトランスフォームにライトのシェイプを移す"""
    ex = node_of(l["path"]) if l.get("path") else None
    if not ex or ex == x or cmds.nodeType(ex) != "transform":
        return x
    shapes = cmds.listRelatives(x, shapes=True, fullPath=True) or []
    for s in shapes:
        cmds.parent(s, ex, shape=True, relative=True)
    # キー（移動・回転）は読み込んだトランスフォームが持っているので、作った方は消す
    cmds.delete(x)
    return ex


def _file_node(path, ns_name):
    f = cmds.shadingNode("file", asTexture=True, isColorManaged=True, name=ns_name)
    cmds.setAttr(f + ".fileTextureName", path, type="string")
    if path.lower().endswith((".exr", ".hdr", ".tx")):
        for cs in ("scene-linear Rec.709-sRGB", "scene-linear Rec 709/sRGB", "Linear Rec.709 (sRGB)", "Raw"):
            try:
                cmds.setAttr(f + ".colorSpace", cs, type="string")
                if cmds.getAttr(f + ".colorSpace") == cs:
                    break
            except Exception:
                pass
    return f


def _set_xform(x, l, size_scale=(1.0, 1.0, 1.0), use_local=True, pre=None):
    """USD のワールド行列（ステージの単位）をトランスフォームに。動くものはキー。
    親（読み込んだノード）の今のワールド行列から、ローカルの値を求める（Maya USD は単位を合わせるために
    「…_converted」の親を作って倍率を掛けることがあるので、USD のローカルの値はそのまま使えない）"""
    from . import track
    smps = l["world"]
    k = float(l.get("mpu") or 0.01) / _CM            # ステージの単位 → cm（内部単位）
    ui = _CM / up_and_mpu()[1]                       # cm → シーンの単位
    par = cmds.listRelatives(x, parent=True, fullPath=True)
    prev = None
    anim = len(smps) > 1
    cmds.setAttr(x + ".rotateOrder", 0)
    for t, W in smps:
        if pre:
            W = track.mul(pre, W)
        W = [list(r) for r in W]
        W[3] = [W[3][0] * k, W[3][1] * k, W[3][2] * k, 1.0]
        if par:
            pm = cmds.getAttr(par[0] + ".worldMatrix[0]", time=t) if (anim and t is not None) else cmds.getAttr(par[0] + ".worldMatrix[0]")
            P = [[float(pm[i * 4 + j]) for j in range(4)] for i in range(4)]
            W = track.mul(W, track.inverse(P))
        tr, r, sc = track.decompose(W, "XYZ", prev)
        prev = r
        tr = [v * ui for v in tr]
        if anim:
            for i, ax in enumerate("XYZ"):
                cmds.setKeyframe(x, attribute="translate" + ax, time=t, value=tr[i])
                cmds.setKeyframe(x, attribute="rotate" + ax, time=t, value=r[i])
        else:
            cmds.setAttr(x + ".translate", *tr)
            cmds.setAttr(x + ".rotate", *r)
    cmds.setAttr(x + ".scale", *[a * b for a, b in zip(size_scale, sc)])


def _key_values(node, attr, l, fn):
    """強さ・色のアニメーション: q のサンプルごとに fn(q) をキーにする"""
    if not l.get("q_samples"):
        return
    for t, q in l["q_samples"]:
        try:
            cmds.setKeyframe(node, attribute=attr, time=t, value=fn(q))
        except Exception:
            pass


def _key_color(node, attr, l):
    if not l.get("color_samples"):
        return
    for t, c in l["color_samples"]:
        for i, ch in enumerate("RGB"):
            try:
                cmds.setKeyframe(node, attribute=attr + ch, time=t, value=c[i])
            except Exception:
                pass


def _restore_native_light(l, name, parent):
    nat = l["native"]
    if nat.get("type") not in _node_types():
        return None
    x, s = _new_light(nat["type"], name, parent)
    # V-Ray は単位（units）を変えると強さを換算し直すので、単位を先に入れる
    for a, (t, v) in sorted(nat.get("attrs", {}).items(), key=lambda kv: (kv[0] != "units", kv[0])):
        try:
            if t == "string":
                cmds.setAttr(s + "." + a, v or "", type="string")
            elif isinstance(v, list):
                if t in ("float2", "float3", "double2", "double3", "long2", "long3", "short2", "short3"):
                    cmds.setAttr(s + "." + a, *v, type=t)
                else:
                    cmds.setAttr(s + "." + a, *v)
            else:
                cmds.setAttr(s + "." + a, v)
        except Exception:
            pass
    for a, kv in sorted((nat.get("keys") or {}).items()):
        for t, v in kv:
            try:
                cmds.setKeyframe(s, attribute=a, time=t, value=v)
            except Exception:
                pass
    for f in nat.get("files") or []:
        if f.get("node") is None and f.get("attr"):
            _sa(s, f["attr"], f.get("resolved") or f.get("path") or "", type="string")
    net = nat.get("net")
    if net and net.get("net"):
        nn = dict(net["net"])
        res = {f["node"]: f.get("resolved") for f in nat.get("files") or [] if f.get("node")}
        for f in nn.get("files") or []:
            if res.get(f["node"]):
                f["resolved"] = res[f["node"]]
        try:
            r = _rebuild_network(nn)
            if r and r[0]:
                out = "outColor" if cmds.attributeQuery("outColor", node=r[0], exists=True) else "outAlpha"
                cmds.connectAttr(r[0] + "." + out, s + "." + net["attr"], force=True)
        except Exception as e:
            core.log("ライトのテクスチャを作り直せません %s: %s" % (name, e))
    return x, s


def create_lights(ls, o, ns, node_of):
    """read_lights の結果 → Maya のライト。戻り値: 作ったトランスフォーム"""
    target = _light_target()
    made, skipped = [], []
    up, mpu = up_and_mpu()
    for l in ls:
        name = core.sanitize(l["name"])
        parent = node_of(l["parent"]) if l.get("parent") else None
        try:
            if l["type"] == "mesh":
                x = _mesh_light(l, target, node_of)
                if x:
                    made.append(x)
                else:
                    skipped.append(l["name"])
                continue
            nat = l.get("native") or {}
            res = None
            if nat.get("app") == "maya" and o.get("native_materials", True):
                try:
                    res = _restore_native_light(l, name, parent)
                except Exception as e:
                    core.log("元のライトを作り直せません（共通の値で作ります） %s: %s" % (name, e))
                    res = None
            if res:
                x, s = res
                nt = cmds.nodeType(s)
                size = (1.0, 1.0, 1.0)
                if nt in ("areaLight", "aiAreaLight"):
                    if l["type"] == "rect":
                        size = (l["width"] / _CM / 2.0, l["height"] / _CM / 2.0, 1.0)
                    elif l["type"] in ("disk",):
                        size = (l["radius"] / _CM, l["radius"] / _CM, 1.0)
                    elif l["type"] == "cylinder":
                        size = (l["radius"] / _CM, l["length"] / _CM / 2.0, l["radius"] / _CM)
                pre = [[0.0, -1.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]] \
                    if (nt == "aiAreaLight" and l["type"] == "cylinder") else (_IES_PRE if nt in _IES_NODES else None)
                if nt == "VRayLightRectShape":
                    if l["type"] == "rect":
                        _sa(s, "uSize", l["width"] / _CM / 2.0); _sa(s, "vSize", l["height"] / _CM / 2.0)
                    elif l["type"] == "disk":
                        _sa(s, "uSize", l["radius"] / _CM); _sa(s, "vSize", l["radius"] / _CM)
                elif nt == "VRayLightSphereShape" and l["radius"] > 0:
                    _sa(s, "radius", l["radius"] / _CM)
                _set_xform(x, l, size, use_local=parent is not None, pre=pre)
                made.append(_adopt_existing(x, l, node_of))
                continue
            x = _build_light(l, target, name, parent, mpu)
            if x:
                made.append(_adopt_existing(x, l, node_of))
            else:
                skipped.append(l["name"])
        except Exception as e:
            import traceback
            core.log("ライトを作れません %s: %s\n%s" % (l.get("name"), e, traceback.format_exc()))
            skipped.append(l.get("name"))
    if made:
        core.log("ライトを作りました（%s）: %d 個" % (target, len(made)))
    if skipped:
        core.notify("作れなかったライトがあります: %s" % ", ".join(str(s) for s in skipped[:5]), error=True)
    return made


def _common_attrs(s, l, target, nt):
    from . import lights
    col = list(l["color"])
    if target == "vray" and nt.startswith("VRay"):
        _sa(s, "color", *col, type="double3") or _sa(s, "lightColor", *col, type="double3")
        if l.get("temperature"):
            _sa(s, "colorMode", 1)
            _sa(s, "temperature", float(l["temperature"]))
        _sa(s, "shadows", bool(l.get("shadow", True)))
        _sa(s, "affectDiffuse", l.get("diffuse", 1.0) > 0)
        _sa(s, "affectSpecular", l.get("specular", 1.0) > 0)
        if nt in ("VRayLightRectShape", "VRayLightSphereShape", "VRayLightDomeShape", "VRaySunShape"):
            _sa(s, "invisible", not l.get("camera", True))
        _key_color(s, "color", l)
        return
    _sa(s, "color", *col, type="float3") or _sa(s, "color", *col, type="double3")
    if l.get("temperature"):
        _sa(s, "aiUseColorTemperature", True)
        _sa(s, "aiColorTemperature", float(l["temperature"]))
        # UsdLux（輝度 = 1）→ Arnold（最大 = 1）: 強さを割る（キーも）
        f = lights.arnold_temp_factor(l["temperature"])
        for a in ("intensity",):
            if cmds.attributeQuery(a, node=s, exists=True):
                keys = cmds.keyframe(s, attribute=a, q=True, timeChange=True, valueChange=True) or []
                if keys:
                    for i in range(0, len(keys), 2):
                        cmds.setKeyframe(s, attribute=a, time=keys[i], value=keys[i + 1] / f)
                else:
                    cmds.setAttr(s + "." + a, cmds.getAttr(s + "." + a) / f)
    _sa(s, "aiCastShadows", bool(l.get("shadow", True)))
    _sa(s, "aiDiffuse", float(l.get("diffuse", 1.0)))
    _sa(s, "aiSpecular", float(l.get("specular", 1.0)))
    _key_color(s, "color", l)


def _build_light(l, target, name, parent, mpu):
    from . import lights
    t = l["type"]
    pre = None
    size = (1.0, 1.0, 1.0)
    use_local = parent is not None
    if t == "dome":
        if target == "vray":
            x, s = _new_light("VRayLightDomeShape", name, parent)
            _sa(s, "intensityMult", l["q"])
            _key_values(s, "intensityMult", l, lambda q: q)
            if l.get("texture"):
                f = _file_node(l["texture"], name + "_hdri")
                cmds.connectAttr(f + ".outColor", s + ".domeTex", force=True)
                _sa(s, "useDomeTex", True)
        elif target == "arnold":
            x, s = _new_light("aiSkyDomeLight", name, parent)
            v = lights.arnold_values(l, _CM)
            _sa(s, "intensity", v["intensity"]); _sa(s, "aiExposure", v["exposure"])
            _key_values(s, "intensity", l, lambda q: lights.arnold_values(l, _CM, q)["intensity"])
            _sa(s, "format", 2)
            _sa(s, "camera", 1.0 if l.get("camera", True) else 0.0)
            if l.get("texture"):
                f = _file_node(l["texture"], name + "_hdri")
                cmds.connectAttr(f + ".outColor", s + ".color", force=True)
        else:
            return None
        _common_attrs(s, l, target, cmds.nodeType(s))
        if l.get("texture"):
            pass
        _set_xform(x, l, size, use_local)
        return x
    if t == "distant":
        if target == "vray" and l.get("sun") and "VRaySunShape" in _node_types():
            x, s = _new_light("VRaySunShape", name, parent)
            _sa(s, "intensityMult", l["q"] / lights.SUN_E)
            _sa(s, "sizeMultiplier", max(0.01, l.get("angle", 0.53) / 0.53))
            _key_values(s, "intensityMult", l, lambda q: q / lights.SUN_E)
        else:
            x, s = _new_light("directionalLight", name, parent)
            v = lights.arnold_values(l, _CM)
            _sa(s, "intensity", v["intensity"]); _sa(s, "aiExposure", v["exposure"])
            _sa(s, "aiAngle", float(l.get("angle") or 0.0))
            _key_values(s, "intensity", l, lambda q: lights.arnold_values(l, _CM, q)["intensity"])
        _common_attrs(s, l, target, cmds.nodeType(s))
        _set_xform(x, l, size, use_local)
        return x
    if t == "sphere" and l.get("ies"):
        f = l["ies"]["file"]
        if target == "vray" and "VRayLightIESShape" in _node_types():
            x, s = _new_light("VRayLightIESShape", name, parent)
            pk = l["ies"].get("peak") or lights.K_LM
            _sa(s, "iesFile", f, type="string")
            _sa(s, "intensityMult", lights.j_of(l) * lights.K_LM / pk)
            _key_values(s, "intensityMult", l, lambda q: lights.j_of(l, q) * lights.K_LM / pk)
        elif target == "arnold":
            x, s = _new_light("aiPhotometricLight", name, parent)
            v = lights.arnold_values(l, _CM)
            _sa(s, "aiFilename", f, type="string")
            _sa(s, "intensity", v["intensity"]); _sa(s, "exposure", v["exposure"])
            _sa(s, "aiRadius", float(l["ies"].get("radius") or 0.0) / _CM)
            _key_values(s, "intensity", l, lambda q: lights.arnold_values(l, _CM, q)["intensity"])
        else:
            x, s = _new_light("pointLight", name, parent)
            _sa(s, "intensity", lights.j_of(l) / (_CM * _CM)); _sa(s, "decayRate", 2)
        _common_attrs(s, l, target, cmds.nodeType(s))
        _set_xform(x, l, size, use_local, pre=_IES_PRE if cmds.nodeType(s) in _IES_NODES else None)
        return x
    if t == "sphere":
        if target == "vray" and not l.get("point") and not l.get("spot"):
            x, s = _new_light("VRayLightSphereShape", name, parent)
            _sa(s, "radius", l["radius"] / _CM); _sa(s, "units", 0); _sa(s, "intensityMult", l["q"])
            _key_values(s, "intensityMult", l, lambda q: q)
        else:
            x, s = _new_light("spotLight" if l.get("spot") else "pointLight", name, parent)
            v = lights.arnold_values(l, _CM)
            _sa(s, "intensity", v["intensity"]); _sa(s, "aiExposure", v["exposure"]); _sa(s, "aiNormalize", True)
            _sa(s, "aiRadius", l["radius"] / _CM)
            _sa(s, "decayRate", 2)
            _key_values(s, "intensity", l, lambda q: lights.arnold_values(l, _CM, q)["intensity"])
            if l.get("spot"):
                sm = lights.spot_to_maya(l["spot"])
                _sa(s, "coneAngle", sm["coneAngle"]); _sa(s, "penumbraAngle", sm["penumbraAngle"])
        _common_attrs(s, l, target, cmds.nodeType(s))
        _set_xform(x, l, size, use_local)
        return x
    # 面光源
    if target == "vray":
        x, s = _new_light("VRayLightRectShape", name, parent)
        if t == "disk":
            _sa(s, "shapeType", 1); _sa(s, "uSize", l["radius"] / _CM); _sa(s, "vSize", l["radius"] / _CM)
        else:
            if t == "cylinder":
                core.log("V-Ray: 円柱のライト %s は同じ面積の四角形にします" % name)
                w, h = l["length"], math.pi * l["radius"]
            else:
                w, h = l["width"], l["height"]
            _sa(s, "uSize", w / _CM / 2.0); _sa(s, "vSize", h / _CM / 2.0)
        _sa(s, "units", 0); _sa(s, "intensityMult", l["q"])
        _sa(s, "doubleSided", bool(l.get("two_sided")))
        _key_values(s, "intensityMult", l, lambda q: q)
        if l.get("texture"):
            f = _file_node(l["texture"], name + "_tex")
            cmds.connectAttr(f + ".outColor", s + ".rectTex", force=True)
            _sa(s, "useRectTex", True)
    else:
        nt = "aiAreaLight" if target == "arnold" else "areaLight"
        x, s = _new_light(nt, name, parent)
        v = lights.arnold_values(l, _CM)
        if nt == "aiAreaLight":
            _sa(s, "normalize", False); _sa(s, "exposure", v["exposure"])
            _sa(s, "aiCamera", 1.0 if l.get("camera", True) else 0.0)
            if t in ("disk", "cylinder"):
                _sa(s, "aiTranslator", "disk" if t == "disk" else "cylinder", type="string")
        else:
            _sa(s, "aiNormalize", False); _sa(s, "aiExposure", v["exposure"])
            if t != "rect":
                core.log("Maya の areaLight: %s（%s）は同じ面積の四角形にします" % (name, t))
        _sa(s, "intensity", v["intensity"])
        _key_values(s, "intensity", l, lambda q: lights.arnold_values(l, _CM, q)["intensity"])
        if t == "disk":
            size = (l["radius"] / _CM, l["radius"] / _CM, 1.0) if nt == "aiAreaLight" else \
                (l["radius"] * math.sqrt(math.pi) / 2.0 / _CM,) * 2 + (1.0,)
        elif t == "cylinder":
            if nt == "aiAreaLight":
                size = (l["radius"] / _CM, l["length"] / _CM / 2.0, l["radius"] / _CM)
                pre = [[0.0, -1.0, 0.0, 0.0], [1.0, 0.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]
            else:
                size = (l["length"] / _CM / 2.0, math.pi * l["radius"] / _CM / 2.0, 1.0)
        else:
            size = (l["width"] / _CM / 2.0, l["height"] / _CM / 2.0, 1.0)
    _common_attrs(s, l, target, cmds.nodeType(s))
    _set_xform(x, l, size, use_local, pre=pre)
    return x


def _mesh_light(l, target, node_of):
    """メッシュライト: 読み込んだメッシュを光らせる"""
    from . import lights
    mx = node_of(l["mesh"])
    if not mx:
        return None
    shp = (cmds.listRelatives(mx, shapes=True, fullPath=True, type="mesh", noIntermediate=True) or [None])[0]
    if shp is None and cmds.nodeType(mx) == "mesh":
        shp, mx = mx, cmds.listRelatives(mx, parent=True, fullPath=True)[0]
    if shp is None:
        return None
    if target == "vray" and "VRayLightMesh" in _node_types():
        vl = cmds.shadingNode("VRayLightMesh", asLight=True, name=l["name"] + "_meshLight")
        cmds.sets(mx, add=vl)
        _sa(vl, "units", 0); _sa(vl, "intensityMult", l["q"])
        _sa(vl, "doubleSided", bool(l.get("two_sided")))
        _sa(vl, "invisible", not l.get("mesh_visible", True))
        _common_attrs(vl, l, "vray", "VRayLightMesh")
        return vl
    if target != "arnold":
        return None
    # MtoA の「Create Mesh Light」と同じ形: メッシュのトランスフォームの子に light_<名前> のトランスフォームを作り、その下に aiMeshLight。
    # （メッシュのトランスフォームの下に直接置くとシェイプが 2 つになり、もう一度ストックしたとき USD の階層が 1 段増える）
    base = mx.split("|")[-1].split(":")[-1]
    lx = cmds.createNode("transform", parent=mx, name="light_" + base)
    ml = cmds.createNode("aiMeshLight", parent=lx, name="light_" + base + "Shape")
    cmds.connectAttr(shp + ".outMesh", ml + ".inMesh", force=True)
    try:
        cmds.connectAttr("%s.instObjGroups[0]" % ml, "defaultLightSet.dagSetMembers", nextAvailable=True)
    except Exception:
        pass
    v = lights.arnold_values(l, _CM)
    _sa(ml, "intensity", v["intensity"]); _sa(ml, "aiExposure", v["exposure"]); _sa(ml, "aiNormalize", False)
    _sa(ml, "lightVisible", bool(l.get("camera", True)))
    _sa(ml, "showOriginalMesh", bool(l.get("mesh_visible", True)))
    try:
        cmds.connectAttr(ml + ".showOriginalMesh", shp + ".visibility", force=True)
    except Exception:
        if not l.get("mesh_visible", True):
            _sa(shp, "visibility", False)
    _key_values(ml, "intensity", l, lambda q: lights.arnold_values(l, _CM, q)["intensity"])
    _common_attrs(ml, l, "arnold", "aiMeshLight")
    return mx


# --------------------------------------------------------------------------------------
# 頂点アニメーション（毎フレームの頂点位置）
# --------------------------------------------------------------------------------------
def _point_cache_info(path):
    try:
        from pxr import Sdf
        layer = Sdf.Layer.FindOrOpen(path)
        info = dict(layer.customLayerData).get("stockPaste:pointCache") if layer else None
        return dict(info) if info else None
    except Exception:
        return None


def _attach_point_cache(info, ns):
    """
    Maya の USD 読み込みは頂点アニメーションをフレームごとのメッシュ（ブレンドシェイプのターゲット）にするため、
    フレーム数 × メッシュ数のノードができて非常に重い。最初の形だけを読み込んだメッシュに、
    USD から毎フレームの頂点を読む pxrUsdPointBasedDeformerNode を付ける（Maya USD に含まれる標準のノード）。
    """
    prims = info.get("prims") or []
    if isinstance(prims, str):
        prims = [x for x in prims.split("\n") if x]
    if not prims:
        return 0
    sn = cmds.createNode("pxrUsdStageNode", name="stockPastePointCache")
    cmds.setAttr(sn + ".filePath", info["file"], type="string")
    n = 0
    for p in prims:
        comps = [c for c in str(p).split("/") if c]
        dag = "|" + "|".join("%s:%s" % (ns, c) for c in comps)
        if not cmds.objExists(dag):
            cand = cmds.ls("%s:%s" % (ns, comps[-1]), long=True) or []
            dag = cand[0] if len(cand) == 1 else None
        if not dag:
            core.log("頂点アニメーションの付け先が見つかりません: %s" % p)
            continue
        shapes = [dag] if cmds.nodeType(dag) == "mesh" else (
            cmds.listRelatives(dag, shapes=True, noIntermediate=True, fullPath=True, type="mesh") or [])
        if not shapes:
            continue
        try:
            d = cmds.deformer(shapes[0], type="pxrUsdPointBasedDeformerNode", name="pointCache_" + comps[-1])[0]
            cmds.connectAttr(sn + ".outUsdStage", d + ".inUsdStage")
            cmds.setAttr(d + ".primPath", p, type="string")
            cmds.connectAttr("time1.outTime", d + ".time")
        except Exception as e:
            core.log("頂点アニメーションを付けられません %s: %s" % (p, e))
            continue
        try:
            cmds.polyNormalPerVertex(shapes[0], unFreezeNormal=True)   # 動きに合わせて法線を計算し直す
        except Exception:
            pass
        n += 1
    return n


# --------------------------------------------------------------------------------------
# 同じ形のメッシュをインスタンスに（ストックでまとめた組を、Maya のシェイプのインスタンスに戻す）
# --------------------------------------------------------------------------------------
def share_instances(groups, ns):
    """groups: [[USD のプリムのパス, ...], ...]。各組の先頭のシェイプを、残りのトランスフォームでも共有する。
    マテリアルの割り当て（面ごとのものも）は先頭と同じにする。戻り値: インスタンスにした数"""
    import maya.api.OpenMaya as om2
    t0 = time.time()

    def dag(usd_path):
        return "|" + "|".join("%s:%s" % (ns, e) for e in usd_path.strip("/").split("/"))

    def shape_of(t):
        for sh in cmds.listRelatives(t, shapes=True, fullPath=True, noIntermediate=True) or []:
            if cmds.nodeType(sh) == "mesh":
                return sh
        return None

    def counts(sh):
        fn = om2.MFnMesh(om2.MSelectionList().add(sh).getDagPath(0))
        return fn.numVertices, fn.numPolygons, fn.numFaceVertices, fn.numUVs()

    done = 0
    pending = []
    for g in groups:
        ts = [t for t in (dag(p) for p in g) if cmds.objExists(t)]
        if len(ts) < 2:
            continue
        src_t = ts[0]
        src_s = shape_of(src_t)
        if not src_s or cmds.listRelatives(src_s, allParents=True) and len(cmds.listRelatives(src_s, allParents=True)) > 1:
            continue
        key = counts(src_s)
        sname = src_s.split("|")[-1]
        # 先頭の割り当て: (SG, 面の指定 or None)
        assign = []
        for sg in cmds.listSets(object=src_s, type=1) or []:
            for m in cmds.ls(cmds.sets(sg, q=True) or [], long=True):
                base, _, comp = m.partition(".")
                if base in (src_s, src_t):
                    assign.append((sg, comp or None))
        targets = []
        for t in ts[1:]:
            sh = shape_of(t)
            if sh and counts(sh) == key:
                targets.append(t)
        if not targets:
            continue
        cmds.delete([x for t in targets for x in cmds.listRelatives(t, shapes=True, fullPath=True) or []])
        for t in targets:
            cmds.parent(src_s, t, add=True, shape=True)
            pending.append((t + "|" + sname, assign))
        done += len(targets)
    # マテリアルの割り当ては、SG ごとにまとめて 1 回で（1 つずつより速い）
    per_sg = {}
    for inst, assign in pending:
        for sg, comp in assign:
            per_sg.setdefault(sg, []).append(inst + ("." + comp if comp else ""))
    for sg, members in per_sg.items():
        try:
            cmds.sets(members, e=True, forceElement=sg)
        except Exception as e:
            core.log("インスタンスにマテリアルを付けられません %s: %s" % (sg, e))
    if done:
        core.log("同じ形のメッシュをインスタンスにしました: %d 個（%.2fs）" % (done, time.time() - t0))
    return done


# --------------------------------------------------------------------------------------
# 動きだけ貼る: 動きのストックを、選んだキャラのジョイント・ブレンドシェイプ・ノードに名前で付ける
# --------------------------------------------------------------------------------------
def _short(n):
    return n.split("|")[-1].split(":")[-1]


def apply_controls(data, new, o):
    """焼き込んだリグのコントローラー: カーブの形をジョイントの下のシェイプとして付ける
    （カーブをクリックするとジョイントが選ばれ、回してキーを直せる。ジョイントの動きは変えない）"""
    import maya.api.OpenMaya as om2
    from . import controls as ctl
    tops = []
    for n in new:
        tops += [x for x in (cmds.ls(n, long=True) or []) if x not in tops]      # 同じ名前のジョイントがあっても全部
    joints = []
    for t in tops:
        for j in ([t] if cmds.nodeType(t) == "joint" else []) + \
                (cmds.listRelatives(t, allDescendents=True, fullPath=True, type="joint") or []):
            if j not in joints:
                joints.append(j)
    if not joints:
        return 0
    # バインドの姿勢のワールド行列: スキンの bindPreMatrix の逆（無ければ今のワールド行列）
    bindw = {}
    for sc in set(cmds.listConnections(joints, type="skinCluster", s=False, d=True) or []):
        for i in cmds.getAttr(sc + ".matrix", multiIndices=True) or []:
            src = cmds.listConnections("%s.matrix[%d]" % (sc, i), s=True, d=False)
            if not src:
                continue
            j = cmds.ls(src[0], long=True)[0]
            bindw.setdefault(j, om2.MMatrix(cmds.getAttr("%s.bindPreMatrix[%d]" % (sc, i))).inverse())
    for j in joints:
        bindw.setdefault(j, om2.MMatrix(cmds.getAttr(j + ".worldMatrix[0]")))
    rest = {j.split("|")[-1]: (bindw[j][12], bindw[j][13], bindw[j][14]) for j in joints}
    m = ctl.space_map(data, rest)
    if m is None:
        core.log("コントローラー: ジョイントの対応が取れません")
        return 0
    f, err, npts = m
    core.log("コントローラー: ストック → Maya の空間（ジョイント %d 本で合わせた誤差 %.4g）" % (npts, err))
    by_leaf = {j.split("|")[-1]: j for j in joints}
    n_done = 0
    for c in data["controls"]:
        leaf = ctl.bone_for(c, list(by_leaf))
        if leaf is None:
            continue
        j = by_leaf[leaf]
        inv = bindw[j].inverse()
        for k, crv in enumerate(c["curves"]):
            pts = [om2.MPoint(*f(p)) * inv for p in crv["cvs"]]
            deg = int(crv.get("degree") or 1)
            knots = crv.get("knots") or []
            try:
                kw = dict(degree=deg, point=[(p.x, p.y, p.z) for p in pts])
                if crv.get("periodic"):
                    kw["periodic"] = True
                if knots and len(knots) == len(pts) + deg - 1:
                    kw["knot"] = knots
                x = cmds.curve(**kw)
            except Exception:
                poly = [om2.MPoint(*f(p)) * inv for p in crv["poly"]]
                x = cmds.curve(degree=1, point=[(p.x, p.y, p.z) for p in poly])
            shp = cmds.listRelatives(x, shapes=True, fullPath=True)[0]
            shp = cmds.parent(shp, j, relative=True, shape=True)[0]
            cmds.delete(x)
            shp = cmds.rename(shp, "%sCtrlShape%s" % (leaf.split(":")[-1], k or ""))
            col = ctl.color(c, default=None) if c.get("color") else None
            if col:
                cmds.setAttr(shp + ".overrideEnabled", 1)
                cmds.setAttr(shp + ".overrideRGBColors", 1)
                cmds.setAttr(shp + ".overrideColorRGB", *col)
        n_done += 1
    return n_done


def apply_animation(data, o):
    import maya.api.OpenMaya as om2
    import maya.api.OpenMayaAnim as oma2

    roots = _roots()
    nodes = []
    for r in roots:
        nodes.append(r)
        nodes += cmds.listRelatives(r, allDescendents=True, fullPath=True, type="transform") or []
    by_name = {}
    for n in nodes:
        by_name.setdefault(_short(n), n)
        by_name.setdefault(usdkit.nkey(_short(n)), n)
    fps = mel_fps()
    tcps = float(data.get("tcps") or 24.0)
    frames = [t / tcps * fps for t in data["times"]]
    mtimes = om2.MTimeArray([om2.MTime(f, om2.MTime.uiUnit()) for f in frames])
    rep = {"joints": 0, "shapes": 0, "xforms": 0, "missing": []}
    G = lambda m: om2.MMatrix([x for row in m for x in row])

    def key(node, attr, values):
        plug = om2.MSelectionList().add(node + "." + attr).getPlug(0)
        if plug.isLocked:
            return
        for c in cmds.listConnections(node + "." + attr, s=True, d=False, type="animCurve") or []:
            cmds.delete(c)
        fn = oma2.MFnAnimCurve()
        fn.create(plug, oma2.MFnAnimCurve.kAnimCurveTA if attr.startswith("rotate") else oma2.MFnAnimCurve.kAnimCurveTL
                  if attr.startswith("translate") else oma2.MFnAnimCurve.kAnimCurveTU)
        fn.addKeys(mtimes, om2.MDoubleArray(values), oma2.MFnAnimCurve.kTangentLinear, oma2.MFnAnimCurve.kTangentLinear)

    def apply_mats(node, mats, joint=False):
        """ローカル行列の列 → translate / rotate / scale のキー（ジョイントは jointOrient・rotateAxis を考慮）"""
        ro = cmds.getAttr(node + ".rotateOrder")
        jo = om2.MQuaternion()
        if joint:
            jo = om2.MEulerRotation([math.radians(v) for v in cmds.getAttr(node + ".jointOrient")[0]]).asQuaternion()
        ra = om2.MEulerRotation([math.radians(v) for v in cmds.getAttr(node + ".rotateAxis")[0]]).asQuaternion()
        tx, ty, tz, rx, ry, rz, sx, sy, sz = [], [], [], [], [], [], [], [], []
        prev = None
        for m in mats:
            tm = om2.MTransformationMatrix(m)
            t = tm.translation(om2.MSpace.kTransform)
            s = tm.scale(om2.MSpace.kTransform)
            q = tm.rotation(asQuaternion=True)
            r = ra.inverse() * q * jo.inverse()          # Maya: M = S * RA * R * JO * T
            e = r.asEulerRotation()
            e.reorderIt(ro)
            if prev is not None:
                e.setToClosestSolution(prev)
            prev = e
            tx.append(t.x); ty.append(t.y); tz.append(t.z)
            rx.append(e.x); ry.append(e.y); rz.append(e.z)
            sx.append(s[0]); sy.append(s[1]); sz.append(s[2])
        for a, v in (("translateX", tx), ("translateY", ty), ("translateZ", tz), ("rotateX", rx), ("rotateY", ry),
                     ("rotateZ", rz), ("scaleX", sx), ("scaleY", sy), ("scaleZ", sz)):
            key(node, a, v)

    def parent_world(node, f):
        p = cmds.listRelatives(node, parent=True, fullPath=True)
        if not p:
            return om2.MMatrix()
        return om2.MMatrix(cmds.getAttr(p[0] + ".worldMatrix", time=f))

    cmds.undoInfo(openChunk=True, chunkName="StockPasteUSD 動き")
    try:
        # オブジェクトの動き（キャラ全体の移動など）を先に付ける（ルートジョイントのワールド位置の計算で使う）
        for X in data.get("xforms", []):
            node = by_name.get(X["name"]) or by_name.get(usdkit.nkey(X["name"]))
            if node is None and X.get("is_root") and len(roots) == 1:
                node = roots[0]                          # 一番上のノード: 名前が違っても選んだノードに付ける
            if node is None or cmds.nodeType(node) == "joint":
                if node is None:
                    rep["missing"].append(X["name"])
                continue
            apply_mats(node, [G(m) for m in X["local"]])
            rep["xforms"] += 1
        for S in data.get("skeletons", []):
            # ジョイントは階層のパス（ルートジョイントからの名前の並び）で対応付ける。
            # Maya は親が違えば同じ名前のジョイントを作れるので、名前だけだと取り違える
            by_path, by_name_j, count = {}, {}, {}
            for r in roots:
                for j in cmds.listRelatives(r, allDescendents=True, fullPath=True, type="joint") or []:
                    parts, cur = [], j
                    while cur and cmds.nodeType(cur) == "joint":
                        parts.insert(0, _short(cur))
                        par = cmds.listRelatives(cur, parent=True, fullPath=True)
                        cur = par[0] if par else None
                    by_path.setdefault("/".join(parts), j)
                    by_name_j.setdefault(_short(j), j)
                    count[_short(j)] = count.get(_short(j), 0) + 1
            found = {}
            for i, name in enumerate(S["joints"]):
                j = by_path.get(S["paths"][i])
                if j is None and count.get(name) == 1:
                    j = by_name_j[name]
                if j is not None:
                    found[i] = j
            for i, name in enumerate(S["joints"]):
                j = found.get(i)
                if j is None:
                    rep["missing"].append(name)
                    continue
                if S["parents"][i] < 0 or S["parents"][i] not in found:
                    # ルート（親のジョイントが無い）: スケルトンのワールド行列を通して、実際の親ノードからの相対に直す
                    mats = []
                    for k, f in enumerate(frames):
                        w = G(S["local"][k][i]) * G(S["world"][k])
                        mats.append(w * parent_world(j, f).inverse())
                else:
                    mats = [G(S["local"][k][i]) for k in range(len(frames))]
                apply_mats(j, mats, joint=True)
                rep["joints"] += 1
            if S.get("shapes") and S.get("weights"):
                bss = set()
                for r in roots:
                    for m in cmds.listRelatives(r, allDescendents=True, fullPath=True, type="mesh") or []:
                        bss.update(cmds.ls(cmds.listHistory(m) or [], type="blendShape") or [])
                targets = {}
                for b in bss:
                    for a in cmds.listAttr(b + ".w", multi=True) or []:
                        targets.setdefault(usdkit.nkey(a), []).append(b + "." + a)
                for si, sname in enumerate(S["shapes"]):
                    plugs = targets.get(usdkit.nkey(sname))
                    if not plugs:
                        # Maya USD はブレンドシェイプを「デフォーマー名_ターゲット名」で書くことがある: 後ろが一致するもの（最長）
                        k_ = usdkit.nkey(sname)
                        hits = sorted((t for t in targets if t and k_.endswith(t)), key=len, reverse=True)
                        plugs = targets.get(hits[0]) if hits else None
                    if not plugs:
                        rep["missing"].append(sname)
                        continue
                    vals = [w[si] for w in S["weights"]]
                    for pl in plugs:
                        node, attr = pl.split(".", 1)
                        key(node, attr, vals)
                    rep["shapes"] += 1
    finally:
        cmds.undoInfo(closeChunk=True)
    return rep


# --------------------------------------------------------------------------------------
# 起動 / 終了（プラグインから呼ばれる）
# --------------------------------------------------------------------------------------
def show_window():
    from . import ui
    return ui.show_window()


def clean_tmp_namespaces():
    """
    ペーストを Undo すると、ペースト中に消した仮のノード（マテリアルの仮置きなど）が一時名前空間（SPUSD_TMP）ごと戻ってきて残ることがある
    （Maya USD の読み込みの Undo はそれを消さない）。次のペーストの最初に片付ける（Undo の直後に消すと Redo で Maya が落ちるため）
    """
    left = [ns for ns in (cmds.namespaceInfo(":", listOnlyNamespaces=True) or []) if re.match(r"^SPUSD_TMP\d*$", ns)]
    if not left:
        return 0
    n = 0
    for ns in left:
        nodes = cmds.ls(ns + ":*", long=True) or []
        # メッシュ・ジョイントがあるのは Undo の残りではない（古い版で失敗したペーストの結果など、ユーザーが使っているもの）。
        # 消さずに名前空間だけ外す
        if nodes and not cmds.ls(nodes, type=("mesh", "joint", "nurbsCurve", "nurbsSurface")):
            try:
                cmds.lockNode(nodes, lock=False)
            except Exception:
                pass
            dag = [x for x in nodes if x.startswith("|")]
            roots = [x for x in dag if not any(x.startswith(y + "|") for y in dag if y != x)]
            rest = [x for x in nodes if not x.startswith("|")]
            for grp in (roots, rest):
                for x in grp:
                    if cmds.objExists(x):
                        try:
                            cmds.delete(x)
                            n += 1
                        except Exception:
                            pass
        try:
            cmds.namespace(removeNamespace=":" + ns, mergeNamespaceWithRoot=True)
        except Exception:
            pass
    return n


def startup():
    if cmds.about(batch=True):
        return
    if cmds.menu(MENU, exists=True):
        cmds.deleteUI(MENU)
    cmds.menu(MENU, label="Stock USD", parent="MayaWindow", tearOff=True)
    cmds.menuItem(label="選択をストック", command="import maya.mel; maya.mel.eval('stockUsdCopy')")
    cmds.menuItem(label="最新のストックをペースト", command="import maya.mel; maya.mel.eval('stockUsdPaste')")
    cmds.menuItem(divider=True)
    cmds.menuItem(label="Stock Paste USD ウィンドウ...", command="import maya.mel; maya.mel.eval('stockUsdPasteUI')")
    core.init(__import__(__name__, fromlist=["x"]))


def shutdown():
    core.shutdown()
    try:
        if cmds.menu(MENU, exists=True):
            cmds.deleteUI(MENU)
    except Exception:
        pass
