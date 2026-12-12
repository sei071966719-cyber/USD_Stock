# -*- coding: utf-8 -*-
"""
Unreal Engine アダプタ（UE 5.x。プロジェクトで「USD Importer」と「Python Editor Script Plugin」を有効にする）

  ペースト: USD を /Game/StockPasteUSD/<名前> にインポートしてレベルに配置。
            マテリアルは通常の Material アセット（Texture Sample ノード）として組み直す。
  ストック: 選択したアクターを USD に書き出す。
  UI      : メインメニュー「Stock USD」。
"""
from __future__ import annotations

import os
import re
import time

import unreal

from . import core, usdkit

NAME = "unreal"
MATERIAL_TARGETS = []
ROOT = "/Game/StockPasteUSD"
_TICK = {"handle": None, "fn": None, "sec": 1.0, "last": 0.0}


# ボーンとウェイトを名前で結び付けるので、同じ名前のジョイント（Maya では許される）は別名にして読み込む
UNIQUE_JOINT_NAMES = True


def label():
    v = unreal.SystemLibrary.get_engine_version()
    return "Unreal %s" % ".".join(v.split("-")[0].split(".")[:2])


def scene_name():
    try:
        w = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        return w.get_name() if w else "untitled"
    except Exception:
        return "untitled"


def up_and_mpu():
    return "Z", 0.01


def working_space():
    return "lin_rec709"


def main_window():
    return None


def notify(text, error=False, big=False):
    (unreal.log_error if error else unreal.log)("[StockPasteUSD] " + text)


def start_timer(fn, sec):
    stop_timer()
    _TICK.update(fn=fn, sec=sec, last=time.time())

    def tick(dt):
        now = time.time()
        if now - _TICK["last"] >= _TICK["sec"]:
            _TICK["last"] = now
            try:
                _TICK["fn"]()
            except Exception:
                pass
    _TICK["handle"] = unreal.register_slate_post_tick_callback(tick)


def stop_timer():
    if _TICK["handle"] is not None:
        try:
            unreal.unregister_slate_post_tick_callback(_TICK["handle"])
        except Exception:
            pass
        _TICK["handle"] = None


def _selected_actors():
    return list(unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_selected_level_actors())


def selection_names():
    return list(dict.fromkeys(c[0].get_actor_label() for c in _mesh_components()))


# --------------------------------------------------------------------------------------
# 書き出し
# --------------------------------------------------------------------------------------
def _mesh_components():
    """選択アクターのメッシュ: (アクター, コンポーネント, アセット, スケルタルか)"""
    out = []
    for a in _selected_actors():
        for c in a.get_components_by_class(unreal.StaticMeshComponent):
            m = c.get_editor_property("static_mesh")
            if m is not None:
                out.append((a, c, m, False))
        for c in a.get_components_by_class(unreal.SkeletalMeshComponent):
            m = None
            for prop in ("skeletal_mesh_asset", "skeletal_mesh", "skinned_asset"):
                try:
                    m = c.get_editor_property(prop)
                    if m is not None:
                        break
                except Exception:
                    pass
            if m is not None:
                out.append((a, c, m, True))
    return out


def export_usd(path, o):
    """
    選択アクターのスタティックメッシュを 1 つずつ USD に書き出し、配置（トランスフォーム）を付けて 1 つのステージにまとめる。
    UE は左手系なので、行列は Y を反転して右手系（USD）に直す。
    """
    from pxr import Gf, Usd, UsdGeom

    comps = _mesh_components()
    if not comps:
        raise RuntimeError("メッシュ（スタティック / スケルタル）を持つアクターを選択してください")
    d = os.path.dirname(path)
    os.makedirs(os.path.join(d, "meshes"), exist_ok=True)
    stage = Usd.Stage.CreateNew(path)
    UsdGeom.SetStageUpAxis(stage, "Z")
    UsdGeom.SetStageMetersPerUnit(stage, 0.01)
    exported, used, mats = {}, set(), {}
    s = (1.0, -1.0, 1.0, 1.0)
    for actor, comp, mesh, skeletal in comps:
        key = mesh.get_path_name()
        if key not in exported:
            fn = "meshes/%s.usd" % core.sanitize(mesh.get_name())
            task = unreal.AssetExportTask()
            task.object = mesh
            task.filename = os.path.join(d, fn).replace("\\", "/")
            task.automated = True
            task.prompt = False
            task.replace_identical = True
            if skeletal:
                # キャラクター: スケルトン・ウェイト・モーフターゲットごと書き出す（UsdSkel）
                task.exporter = unreal.SkeletalMeshExporterUsd()
                task.options = unreal.SkeletalMeshExporterUSDOptions()
            else:
                task.exporter = unreal.StaticMeshExporterUsd()
                task.options = unreal.StaticMeshExporterUSDOptions()
            if not unreal.Exporter.run_asset_export_task(task) or not os.path.isfile(task.filename):
                raise RuntimeError("メッシュを書き出せません: %s" % mesh.get_name())
            exported[key] = "./" + fn
        name, base, i = core.sanitize(actor.get_actor_label()), core.sanitize(actor.get_actor_label()), 1
        while name in used:
            name = "%s_%d" % (base, i)
            i += 1
        used.add(name)
        m = comp.get_world_transform().to_matrix()
        rows = [m.x_plane, m.y_plane, m.z_plane, m.w_plane]
        vals = [[s[r] * v * s[c] for c, v in enumerate((row.x, row.y, row.z, row.w))] for r, row in enumerate(rows)]
        xf = UsdGeom.Xform.Define(stage, "/" + name)
        xf.AddTransformOp().Set(Gf.Matrix4d(*[v for row in vals for v in row]))
        # 参照先の既定 prim は Mesh 型なので、型を付けない子 prim で受ける（Xform に直接参照すると型が上書きされる）
        geo = stage.DefinePrim(xf.GetPath().AppendChild("geo"))
        geo.GetReferences().AddReference(exported[key])
        if o.get("materials"):
            _bind_materials(stage, geo, comp, mats)
    stage.GetRootLayer().Save()
    return mats


# --------------------------------------------------------------------------------------
# マテリアルの読み取り（UE → 共通マテリアル）
# --------------------------------------------------------------------------------------
_READ = [("base_color", "MP_BASE_COLOR"), ("metalness", "MP_METALLIC"), ("specular_roughness", "MP_ROUGHNESS"),
         ("emission_color", "MP_EMISSIVE_COLOR"), ("opacity", "MP_OPACITY"), ("normal", "MP_NORMAL")]


def _param_value(mi, expr, kind):
    """マテリアルインスタンスで上書きされたパラメーターの値（無ければ親の既定値）"""
    mel = unreal.MaterialEditingLibrary
    try:
        name = expr.get_editor_property("parameter_name")
    except Exception:
        return None
    if mi is None:
        return None
    try:
        if kind == "tex":
            return mel.get_material_instance_texture_parameter_value(mi, name)
        if kind == "vec":
            return mel.get_material_instance_vector_parameter_value(mi, name)
        return mel.get_material_instance_scalar_parameter_value(mi, name)
    except Exception:
        return None


def _texture_file(tex, folder):
    """テクスチャの元ファイル。見つからなければ PNG / TGA に書き出す。UDIM（複数タイル）は <UDIM> 表記にする"""
    try:
        files = list(tex.get_editor_property("asset_import_data").extract_filenames())
    except Exception:
        files = []
    files = [f for f in files if os.path.isfile(f)]
    if files:
        f = files[0].replace("\\", "/")
        if len(files) > 1:
            f = re.sub(r"(?<=[._\-])\d{4}(?=\.[^./]+$)", "<UDIM>", f)
        return f
    os.makedirs(folder, exist_ok=True)
    out = os.path.join(folder, core.sanitize(tex.get_name()) + ".tga").replace("\\", "/")
    task = unreal.AssetExportTask()
    task.object = tex
    task.filename = out
    task.automated = True
    task.prompt = False
    task.replace_identical = True
    try:
        unreal.Exporter.run_asset_export_task(task)
    except Exception:
        pass
    return out if os.path.isfile(out) else None


def extract_material(mi, folder):
    mel = unreal.MaterialEditingLibrary
    base = mi.get_base_material() if hasattr(mi, "get_base_material") else mi
    inst = mi if isinstance(mi, unreal.MaterialInstance) else None
    cm = {"name": mi.get_name(), "model": "unreal", "source_type": "UnrealMaterial"}
    MP = unreal.MaterialProperty
    for key, mp in _READ:
        try:
            expr = mel.get_material_property_input_node(base, getattr(MP, mp))
        except Exception:
            expr = None
        if expr is None:
            continue
        try:
            out = mel.get_material_property_input_node_output_name(base, getattr(MP, mp)) or ""
        except Exception:
            out = ""
        invert = False
        if isinstance(expr, unreal.MaterialExpressionOneMinus):
            invert = True
            try:
                om = expr
                expr = mel.get_inputs_for_material_expression(base, om)[0]
                out = mel.get_input_node_output_name_for_material_expression(om, expr) or ""
            except Exception:
                expr = None
            if expr is None:
                continue
        P = {}
        if isinstance(expr, unreal.MaterialExpressionTextureBase):
            tex = _param_value(inst, expr, "tex") if isinstance(expr, unreal.MaterialExpressionTextureSampleParameter) else None
            tex = tex or expr.get_editor_property("texture")
            f = _texture_file(tex, folder) if tex else None
            if f:
                srgb = bool(tex.get_editor_property("srgb"))
                ch = {"R": "r", "G": "g", "B": "b", "A": "a"}.get(out.upper(), "rgb")
                T = {"file": f, "cs": "srgb_texture" if srgb else "raw", "ch": ch}
                if invert:
                    T["invert"] = True
                if key == "normal":
                    # UE のノーマルは DirectX 形式。取り込み時に緑を反転していれば元ファイルは OpenGL 形式
                    flip = not bool(tex.get_editor_property("flip_green_channel"))
                    cm["normal"] = {"tex": dict(T, cs="raw", ch="rgb"), "strength": 1.0, "flip_y": flip}
                    continue
                if usdkit.KIND.get(key) != "c" and ch == "rgb":
                    T["ch"] = "r"
                P["tex"] = T
        elif isinstance(expr, (unreal.MaterialExpressionConstant3Vector, unreal.MaterialExpressionVectorParameter,
                               unreal.MaterialExpressionConstant4Vector)):
            v = _param_value(inst, expr, "vec") if isinstance(expr, unreal.MaterialExpressionVectorParameter) else None
            if v is None:
                v = expr.get_editor_property("default_value" if isinstance(expr, unreal.MaterialExpressionVectorParameter)
                                             else "constant")
            P["value"] = [v.r, v.g, v.b] if usdkit.KIND.get(key) == "c" else float(v.r)
        elif isinstance(expr, (unreal.MaterialExpressionConstant, unreal.MaterialExpressionScalarParameter)):
            v = _param_value(inst, expr, "scalar") if isinstance(expr, unreal.MaterialExpressionScalarParameter) else None
            if v is None:
                v = expr.get_editor_property("default_value" if isinstance(expr, unreal.MaterialExpressionScalarParameter)
                                             else "r")
            v = float(v)
            if invert:
                v = 1.0 - v
            P["value"] = [v, v, v] if usdkit.KIND.get(key) == "c" else v
        if P and key != "normal":
            cm[key] = P
    if "emission_color" in cm:
        cm["emission_weight"] = {"value": 1.0}
    # Unreal 専用データ: 元のマテリアルアセットの場所。同じプロジェクトに貼るときは、それをそのまま使う
    try:
        cm["native"] = {"app": "unreal", "ver": 1, "asset": mi.get_path_name(),
                        "project": unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path())}
    except Exception:
        pass
    return cm


def _bind_materials(stage, geo, comp, mats):
    """書き出したメッシュに /Looks/<名前> のマテリアルを割り当てる（スロット順 = GeomSubset 順）"""
    from pxr import UsdGeom, UsdShade

    folder = os.path.join(os.path.dirname(stage.GetRootLayer().realPath), "textures")
    slots = []
    for i in range(comp.get_num_materials()):
        mi = comp.get_material(i)
        if mi is None:
            slots.append(None)
            continue
        name = core.sanitize(mi.get_name())
        if name not in mats:
            try:
                mats[name] = extract_material(mi, folder)
                mats[name]["name"] = name
            except Exception as e:
                core.log("マテリアルを読み取れません %s: %s" % (mi.get_name(), e))
                mats[name] = None
        if mats.get(name) is not None:
            UsdShade.Material.Define(stage, "/Looks/" + name)
        slots.append(name if mats.get(name) is not None else None)
    from pxr import Usd
    # スケルタルメッシュは SkelRoot の下に Mesh がある。Mesh が 1 つならそれの GeomSubset に割り当てる
    meshes = [p for p in Usd.PrimRange(geo) if p.IsA(UsdGeom.Mesh)]
    host_prim = meshes[0] if len(meshes) == 1 else geo
    subsets = [c for c in host_prim.GetChildren() if c.IsA(UsdGeom.Subset)]
    targets = subsets if (subsets and len(subsets) == len(slots)) else [host_prim]
    for prim, name in zip(targets, slots):
        if name:
            UsdShade.MaterialBindingAPI.Apply(prim).Bind(UsdShade.Material(stage.GetPrimAtPath("/Looks/" + name)))


# --------------------------------------------------------------------------------------
# マテリアルの組み立て（共通マテリアル → Material アセット）
# --------------------------------------------------------------------------------------
_MP = unreal.MaterialProperty
_SLOTS = {"base_color": _MP.MP_BASE_COLOR, "metalness": _MP.MP_METALLIC, "specular_roughness": _MP.MP_ROUGHNESS,
          "emission_color": _MP.MP_EMISSIVE_COLOR, "opacity": _MP.MP_OPACITY_MASK}


def _import_texture(T, dest, data, normal, cache, sub="/Textures", dx=False):
    """
    画像をテクスチャのアセットにする。UE はノーマルマップの緑の反転をテクスチャのアセットの設定（flip_green_channel）で持つので、
    テクスチャのキャッシュ（中身が同じ画像は 1 つ）を DirectX 形式（dx）と OpenGL 形式の両方が使うときは、別のアセットにする
    （DirectX 形式のほうを「_dx」の名前にする）
    """
    path = usdkit.first_tile(T.get("file") or "")
    key = (path, data, normal, bool(dx) if normal else None)
    if key in cache:
        return cache[key]
    if not os.path.isfile(path):
        return None
    task = unreal.AssetImportTask()
    task.filename = path
    if normal and dx:
        try:
            task.destination_name = os.path.splitext(os.path.basename(path))[0] + "_dx"
        except Exception:
            pass
    task.destination_path = dest + sub
    task.automated = True
    task.replace_existing = True
    task.save = False
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    tex = None
    for p in task.imported_object_paths:
        a = unreal.load_asset(p)
        if isinstance(a, unreal.Texture):
            tex = a
            break
    if tex is not None:
        token = T.get("cs") or ("raw" if data else "srgb_texture")
        try:
            if normal:
                tex.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_NORMALMAP)
                tex.set_editor_property("srgb", False)
                # USD / Maya / Blender のノーマルマップは OpenGL 形式（Y+）。UE は DirectX 形式なので緑を反転
                tex.set_editor_property("flip_green_channel", not bool(dx))
            else:
                tex.set_editor_property("srgb", token == "srgb_texture")
                if data:
                    tex.set_editor_property("compression_settings", unreal.TextureCompressionSettings.TC_MASKS)
        except Exception:
            pass
    cache[key] = tex
    return tex


def _sampler(tex, data, normal):
    S = unreal.MaterialSamplerType
    vt = False
    try:
        vt = bool(tex.get_editor_property("virtual_texture_streaming"))
    except Exception:
        pass
    if normal:
        return S.SAMPLERTYPE_VIRTUAL_NORMAL if vt else S.SAMPLERTYPE_NORMAL
    if data:
        return S.SAMPLERTYPE_VIRTUAL_MASKS if vt else S.SAMPLERTYPE_MASKS
    return S.SAMPLERTYPE_VIRTUAL_COLOR if vt else S.SAMPLERTYPE_COLOR


MASTER = ROOT + "/Master/M_StockPasteUSD_v2"
# キャラクター（スケルタルメッシュ）用: 光の当たらない側も少し明るくする（Subsurface の回り込み光）。
# 横や上からの光だと、正面を向いた白目や顔の凹んだところが極端に暗くなり、元のツールで見た印象と違ってしまうため
MASTER_CHAR = ROOT + "/Master/M_StockPasteUSD_Character_v2"
CHAR_WRAP = 0.25
_SCALAR_KEYS = (("metalness", "Metal", 0.0), ("specular_roughness", "Rough", 0.5), ("opacity", "Opacity", 1.0))


def _ue_specular(cm):
    """スペキュラーの強さ（specular_weight・specular_color・IOR）→ UE の Specular（0.5 = IOR 1.5 の反射率 4%）。
    元が specular_weight 0（つや無し）のマテリアルが、UE の既定 0.5 でテカテカにならないようにする"""
    def val(k, d):
        P = cm.get(k) or {}
        v = P.get("value", d)
        if P.get("tex") and k == "specular_weight":
            v = max(float(v[0] if isinstance(v, (list, tuple)) else v), 1.0)
        return v
    w = val("specular_weight", 1.0)
    w = float(w[0] if isinstance(w, (list, tuple)) else w)
    c = val("specular_color", [1.0, 1.0, 1.0])
    c = (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]) if isinstance(c, (list, tuple)) else float(c)
    ior = val("specular_ior", 1.5)
    ior = float(ior[0] if isinstance(ior, (list, tuple)) else ior) or 1.5
    f0 = ((ior - 1.0) / (ior + 1.0)) ** 2
    return max(0.0, min(1.0, w * c * f0 / 0.08))


def _png(path, rgba):
    """1 色だけの小さな PNG（共通マテリアルの既定テクスチャ用）"""
    import struct
    import zlib
    w = h = 4
    raw = b"".join(b"\x00" + bytes(rgba) * w for _ in range(h))

    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
                + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def _master_material(character=False):
    """全マテリアル共通の親マテリアル（パラメーターで値・テクスチャを切り替える）。
    マテリアルごとに Material を作るとシェーダーのコンパイルがマテリアルの数だけ走るが、
    共通の親 + マテリアルインスタンスにすれば 1 回で済む（大きな背景ほど効く）"""
    asset = MASTER_CHAR if character else MASTER
    if unreal.EditorAssetLibrary.does_asset_exist(asset):
        m = unreal.load_asset(asset)
        if m is not None:
            return m
    mel = unreal.MaterialEditingLibrary
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    folder = MASTER.rsplit("/", 1)[0]
    tmp = os.path.join(core.temp_dir(), "spu_master_tex")
    os.makedirs(tmp, exist_ok=True)
    defaults, cache = {}, {}
    for key, rgba, data, normal in (("color", (255, 255, 255, 255), False, False), ("mask", (255, 255, 255, 255), True, False),
                                    ("normal", (128, 128, 255, 255), True, True)):
        f = os.path.join(tmp, "T_StockPasteUSD_Default_%s.png" % key)
        a_ = "%s/T_StockPasteUSD_Default_%s" % (folder, key)
        if unreal.EditorAssetLibrary.does_asset_exist(a_):
            defaults[key] = unreal.load_asset(a_)
            continue
        _png(f, rgba)
        defaults[key] = _import_texture({"file": f, "cs": "raw" if data else "srgb_texture"}, folder, data, normal, cache,
                                        sub="")
    mat = tools.create_asset(asset.rsplit("/", 1)[1], folder, unreal.Material, unreal.MaterialFactoryNew())
    for k in ("used_with_skeletal_mesh", "used_with_morph_targets", "used_with_instanced_static_meshes"):
        try:
            mat.set_editor_property(k, True)
        except Exception:
            pass
    E = unreal
    y = [0]

    def node(cls, x, **props):
        n = mel.create_material_expression(mat, cls, x, y[0])
        for k, v in props.items():
            n.set_editor_property(k, v)
        return n

    def link(a, ao, b, bi):
        if not mel.connect_material_expressions(a, ao, b, bi):
            raise RuntimeError("接続できません: %s.%s -> %s" % (ao, bi, b.get_name()))

    def tex(name, sampler, default):
        return node(E.MaterialExpressionTextureSampleParameter2D, -900, parameter_name=name, sampler_type=sampler,
                    texture=default)

    def scalar(name, v, x=-600):
        return node(E.MaterialExpressionScalarParameter, x, parameter_name=name, default_value=v)

    def lerp(a, ao, b, bo, alpha, x=-200):
        n = node(E.MaterialExpressionLinearInterpolate, x)
        link(a, ao, n, "A")
        link(b, bo, n, "B")
        link(alpha, "", n, "Alpha")
        return n
    S = E.MaterialSamplerType
    # ベースカラー / 放射: 値とテクスチャ（RGB）を UseTex で切り替える
    for key, pname, prop in (("base_color", "BaseColor", _MP.MP_BASE_COLOR), ("emission_color", "Emissive", _MP.MP_EMISSIVE_COLOR)):
        t = tex(pname + "Tex", S.SAMPLERTYPE_COLOR, defaults["color"])
        v = node(E.MaterialExpressionVectorParameter, -600, parameter_name=pname,
                 default_value=unreal.LinearColor(0, 0, 0, 1))
        u = scalar(pname + "UseTex", 0.0)
        res = lerp(v, "", t, "RGB", u)
        mel.connect_material_property(res, "", prop)
        if character and key == "base_color":
            mat.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_SUBSURFACE)
            wrap = node(E.MaterialExpressionMultiply, 0)
            link(res, "", wrap, "A")
            link(scalar("WrapLight", CHAR_WRAP, -200), "", wrap, "B")
            mel.connect_material_property(wrap, "", _MP.MP_SUBSURFACE_COLOR)
            mel.connect_material_property(scalar("SubsurfaceOpacity", 0.0, -200), "", _MP.MP_OPACITY)
        y[0] += 400
    # メタル / ラフネス / 不透明度: テクスチャのどのチャンネルを使うかをベクトル（重み）で選び、反転もパラメーターにする
    for key, pname, dv in _SCALAR_KEYS:
        t = tex(pname + "Tex", S.SAMPLERTYPE_MASKS, defaults["mask"])
        ch = node(E.MaterialExpressionVectorParameter, -900, parameter_name=pname + "Channel",
                  default_value=unreal.LinearColor(1, 0, 0, 0))
        y[0] += 200
        d3 = node(E.MaterialExpressionDotProduct, -700)
        link(t, "RGB", d3, "A")
        link(ch, "", d3, "B")
        ma = node(E.MaterialExpressionMultiply, -700)
        y[0] += 100
        link(t, "A", ma, "A")
        link(ch, "A", ma, "B")
        add = node(E.MaterialExpressionAdd, -550)
        link(d3, "", add, "A")
        link(ma, "", add, "B")
        inv = node(E.MaterialExpressionOneMinus, -450)
        link(add, "", inv, "")
        x = lerp(add, "", inv, "", scalar(pname + "Invert", 0.0, -450), -350)
        out = lerp(scalar(pname, dv), "", x, "", scalar(pname + "UseTex", 0.0), -200)
        mel.connect_material_property(out, "", {"metalness": _MP.MP_METALLIC, "specular_roughness": _MP.MP_ROUGHNESS,
                                                "opacity": _MP.MP_OPACITY_MASK}[key])
        y[0] += 300
    mel.connect_material_property(scalar("Specular", 0.5, -200), "", _MP.MP_SPECULAR)
    y[0] += 150
    t = tex("NormalTex", S.SAMPLERTYPE_NORMAL, defaults["normal"])
    flat = node(E.MaterialExpressionConstant3Vector, -600, constant=unreal.LinearColor(0, 0, 1, 1))
    mel.connect_material_property(lerp(flat, "", t, "RGB", scalar("NormalUseTex", 0.0)), "", _MP.MP_NORMAL)
    mel.recompile_material(mat)
    return mat


def _instance_ok(cm, dest, cache):
    """共通の親で表せるか（色のテクスチャが sRGB でない・仮想テクスチャなど、サンプラーの種類が合わないものは個別に作る）"""
    for key in ("base_color", "emission_color"):
        T = (cm.get(key) or {}).get("tex")
        if T:
            tx = _import_texture(T, dest, False, False, cache)
            if tx is not None and (not tx.get_editor_property("srgb") or _is_vt(tx)):
                return False
    for key, _, _ in _SCALAR_KEYS:
        T = (cm.get(key) or {}).get("tex")
        if T:
            tx = _import_texture(T, dest, True, False, cache)
            if tx is not None and _is_vt(tx):
                return False
    T = (cm.get("normal") or {}).get("tex")
    if T:
        tx = _import_texture(dict(T, cs="raw"), dest, True, True, cache, dx=bool(cm["normal"].get("flip_y")))
        if tx is not None and _is_vt(tx):
            return False
    return True


def _is_vt(tex):
    try:
        return bool(tex.get_editor_property("virtual_texture_streaming"))
    except Exception:
        return False


def build_material(cm, dest, cache, character=False):
    """共通マテリアル → マテリアルインスタンス（共通の親）。表せないものだけ個別の Material を組む"""
    try:
        ck = "__master_char__" if character else "__master__"
        master = cache.get(ck) or _master_material(character)
        cache[ck] = master
    except Exception as e:
        core.log("共通マテリアルを作れません（個別に作ります）: %s" % e)
        master = None
    if master is None or not _instance_ok(cm, dest, cache):
        return _build_material_graph(cm, dest, cache)
    mel = unreal.MaterialEditingLibrary
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    name = core.sanitize(cm.get("name") or "material")
    if not name.startswith("MI_"):
        name = "MI_" + name
    path = dest + "/Materials"
    base_name, i = name, 1
    while unreal.EditorAssetLibrary.does_asset_exist("%s/%s" % (path, name)):
        i += 1
        name = "%s_%d" % (base_name, i)
    mi = tools.create_asset(name, path, unreal.MaterialInstanceConstant, unreal.MaterialInstanceConstantFactoryNew())
    mel.set_material_instance_parent(mi, master)

    def vec(n, v):
        mel.set_material_instance_vector_parameter_value(mi, n, unreal.LinearColor(max(0.0, v[0]), max(0.0, v[1]), max(0.0, v[2]), 1.0))

    def tex_param(n, T, data, normal, dx=False):
        tx = _import_texture(T, dest, data, normal, cache, dx=dx)
        if tx is None:
            return False
        mel.set_material_instance_texture_parameter_value(mi, n + "Tex", tx)
        mel.set_material_instance_scalar_parameter_value(mi, n + "UseTex", 1.0)
        return True

    P = cm.get("base_color") or {}
    if not (P.get("tex") and tex_param("BaseColor", P["tex"], False, False)) and P.get("value") is not None:
        vec("BaseColor", P["value"])
    P = cm.get("emission_color") or {}
    w = float((cm.get("emission_weight") or {}).get("value", 0.0) or 0.0)
    if not (P.get("tex") and tex_param("Emissive", P["tex"], False, False)) and P.get("value") is not None and w > 0:
        vec("Emissive", [c * w for c in P["value"]])
    masked = False
    for key, pname, _ in _SCALAR_KEYS:
        P = cm.get(key) or {}
        T = P.get("tex")
        if T and tex_param(pname, T, True, False):
            ch = T.get("ch", "r")
            wv = {"g": (0, 1, 0, 0), "b": (0, 0, 1, 0), "a": (0, 0, 0, 1)}.get(ch, (1, 0, 0, 0))
            mel.set_material_instance_vector_parameter_value(mi, pname + "Channel", unreal.LinearColor(*wv))
            if T.get("invert"):
                mel.set_material_instance_scalar_parameter_value(mi, pname + "Invert", 1.0)
            masked = masked or key == "opacity"
        elif P.get("value") is not None and key != "opacity":
            v = P["value"]
            mel.set_material_instance_scalar_parameter_value(mi, pname, float(v[0] if isinstance(v, (list, tuple)) else v))
    sp = _ue_specular(cm)
    if abs(sp - 0.5) > 1e-4:
        mel.set_material_instance_scalar_parameter_value(mi, "Specular", sp)
    nrm = cm.get("normal")
    if nrm and nrm.get("tex"):
        tex_param("Normal", dict(nrm["tex"], cs="raw"), True, True, dx=bool(nrm.get("flip_y")))
    if masked:
        ov = mi.get_editor_property("base_property_overrides")
        ov.set_editor_property("override_blend_mode", True)
        ov.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED)
        mi.set_editor_property("base_property_overrides", ov)
    mel.update_material_instance(mi)
    return mi


def _build_material_graph(cm, dest, cache):
    mel = unreal.MaterialEditingLibrary
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    name = core.sanitize(cm.get("name") or "material")
    if not name.startswith("M_"):
        name = "M_" + name
    path = dest + "/Materials"
    base_name, i = name, 1
    while unreal.EditorAssetLibrary.does_asset_exist("%s/%s" % (path, name)):
        i += 1
        name = "%s_%d" % (base_name, i)
    mat = tools.create_asset(name, path, unreal.Material, unreal.MaterialFactoryNew())
    y = [0]

    def sample(T, data=False, normal=False, dx=False):
        tex = _import_texture(T, dest, data, normal, cache, dx=dx)
        if tex is None:
            return None
        n = mel.create_material_expression(mat, unreal.MaterialExpressionTextureSample, -500, y[0])
        y[0] += 260
        n.set_editor_property("texture", tex)
        n.set_editor_property("sampler_type", _sampler(tex, data, normal))
        return n

    for key, prop in _SLOTS.items():
        P = cm.get(key)
        if not P:
            continue
        is_color = usdkit.KIND[key] == "c"
        T = P.get("tex")
        if T:
            n = sample(T, data=not is_color)
            if n is not None:
                ch = T.get("ch", "rgb")
                out = "RGB" if is_color else {"g": "G", "b": "B", "a": "A"}.get(ch, "R")
                if T.get("invert"):
                    inv = mel.create_material_expression(mat, unreal.MaterialExpressionOneMinus, -250, y[0] - 200)
                    mel.connect_material_expressions(n, out, inv, "")
                    mel.connect_material_property(inv, "", prop)
                else:
                    mel.connect_material_property(n, out, prop)
                if key == "opacity":
                    mat.set_editor_property("blend_mode", unreal.BlendMode.BLEND_MASKED)
                continue
        v = P.get("value")
        if v is None or key == "opacity":
            continue
        if key == "emission_color":
            w = float((cm.get("emission_weight") or {}).get("value", 0.0) or 0.0)
            if w <= 0:
                continue
            v = [c * w for c in v]
        if is_color:
            n = mel.create_material_expression(mat, unreal.MaterialExpressionConstant3Vector, -300, y[0])
            n.set_editor_property("constant", unreal.LinearColor(max(0.0, v[0]), max(0.0, v[1]), max(0.0, v[2]), 1.0))
        else:
            n = mel.create_material_expression(mat, unreal.MaterialExpressionConstant, -300, y[0])
            n.set_editor_property("r", float(v))
        y[0] += 120
        mel.connect_material_property(n, "", prop)
    sp = _ue_specular(cm)
    if abs(sp - 0.5) > 1e-4:
        n = mel.create_material_expression(mat, unreal.MaterialExpressionConstant, -300, y[0])
        n.set_editor_property("r", sp)
        y[0] += 120
        mel.connect_material_property(n, "", _MP.MP_SPECULAR)
    nrm = cm.get("normal")
    if nrm and nrm.get("tex"):
        n = sample(dict(nrm["tex"], cs="raw"), data=True, normal=True, dx=bool(nrm.get("flip_y")))
        if n is not None:
            mel.connect_material_property(n, "RGB", _MP.MP_NORMAL)
    mel.recompile_material(mat)
    return mat


# --------------------------------------------------------------------------------------
# 読み込み
# --------------------------------------------------------------------------------------
def _unique_stubs(path):
    """マテリアルのスタブ（中身を外した Material）に、名前ごとに違う仮のシェーダーを付ける。
    中身が同じだと USD Importer が 1 つのマテリアルにまとめてしまい、スロットとマテリアル名の対応が取れなくなるため
    （スケルタルメッシュのスロット名は 0, 1, 2 … の番号になるので、名前でしか対応付けられない）"""
    from pxr import Gf, Sdf, Usd, UsdShade
    stage = Usd.Stage.Open(path)
    n, keys = 0, set()
    for prim in stage.Traverse():
        if not prim.IsA(UsdShade.Material):
            continue
        mat = UsdShade.Material(prim)
        src = mat.GetSurfaceOutput()
        if src and src.HasConnectedSource() and any(c.IsActive() for c in prim.GetAllChildren()):
            continue                      # 組み直さないマテリアル（USD のまま読む）
        n += 1
        keys.add(usdkit.nkey(prim.GetName()))
        sh = UsdShade.Shader.Define(stage, prim.GetPath().AppendChild("spuStub"))
        sh.CreateIdAttr("UsdPreviewSurface")
        sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(0.5, 0.5, (n % 997) / 997.0))
        mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")
    if n:
        stage.GetRootLayer().Save()
    return keys


def _source_prim_name(asset):
    """USD Importer が作ったアセットの元のプリム名（UsdAssetUserData.prim_paths）。無ければ None"""
    try:
        cls = getattr(unreal, "UsdAssetUserData", None)
        ud = asset.get_asset_user_data_of_class(cls) if cls else None
        paths = list(ud.get_editor_property("prim_paths")) if ud else []
        return str(paths[0]).rsplit("/", 1)[-1] if paths else None
    except Exception:
        return None


def _mat_key(name):
    """UE が付けた名前（MI_hair_mSG_0_TwoSided など）から元のマテリアル名のキーを取り出す"""
    n = re.sub(r"^(MI|M|MAT)_", "", str(name))
    n = re.sub(r"(_(TwoSided|Translucent|Masked|VT|Unlit))+$", "", n)
    n = re.sub(r"_\d+$", "", n)
    return usdkit.nkey(n)


def import_usd(path, mats, o):
    stock = o.get("stock")
    stubs = set()
    if mats:
        try:
            stubs = _unique_stubs(path)
        except Exception as e:
            core.log("マテリアルの仮割り当てをスキップ: %s" % e)
    name = core.sanitize(stock.name if stock else "stock")
    # 貼り付けのたびに新しいフォルダにする（同じ名前のアセットがあると「上書きしますか」の確認で止まるため）
    dest, i = "%s/%s" % (ROOT, name), 1
    while unreal.EditorAssetLibrary.does_directory_exist(dest) and unreal.EditorAssetLibrary.list_assets(dest, recursive=True):
        i += 1
        dest = "%s/%s_%d" % (ROOT, name, i)
    task = unreal.AssetImportTask()
    task.filename = path.replace("\\", "/")
    task.destination_path = dest
    task.automated = True
    task.replace_existing = True
    task.save = False
    try:
        opts = unreal.UsdStageImportOptions()
        anim = bool(o.get("animation"))
        for k, v in (("import_actors", True), ("import_geometry", True), ("import_materials", True),
                     ("import_skeletal_animations", anim), ("import_level_sequences", anim),
                     ("prim_path_folder_structure", False),
                     # 階層を 1 つのメッシュにまとめない（Maya のルートは kind=component なので、既定では背景全体が
                     # 1 つのスタティックメッシュになり、個別に選べない）。同じ形はアセットを共有する
                     ("kinds_to_collapse", 0), ("share_assets_for_identical_prims", True)):
            try:
                opts.set_editor_property(k, v)
            except Exception:
                pass
        task.options = opts
    except Exception:
        if enable_usd_importer(ask=True):
            raise RuntimeError("USD Importer を有効にしました。エディタを再起動してからもう一度ペーストしてください")
        raise RuntimeError("USD Importer プラグインが有効になっていません（Edit > Plugins > USD Importer）")
    actor_sub = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    before = set(a.get_path_name() for a in actor_sub.get_all_level_actors())
    tm = [("start", time.time())]
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    tm.append(("import", time.time()))
    paths = list(task.imported_object_paths)
    assets = unreal.EditorAssetLibrary.list_assets(dest, recursive=True)
    loaded = [unreal.load_asset(p) for p in assets]
    meshes = [a for a in loaded if isinstance(a, unreal.StaticMesh)]
    skels = [a for a in loaded if isinstance(a, unreal.SkeletalMesh)]
    tm.append(("load", time.time()))
    if mats:
        cache, built = {}, {}

        def material_for(slot_name, mi, character=False):
            keys = [usdkit.nkey(str(slot_name))]
            if mi is not None:
                keys[:0] = [_mat_key(mi.get_name()), usdkit.nkey(mi.get_name())]
                src = _source_prim_name(mi)
                if src:
                    # USD Importer が記録した元のプリム（UE は名前の末尾の数字を変えることがあるので、これを最優先）
                    keys.insert(0, usdkit.nkey(src))
            cm = next((mats[k] for k in keys if k in mats), None)
            if cm is None and mi is not None:
                # 名前の一部に元のマテリアル名が入っていれば、いちばん長く一致するものを使う
                full = usdkit.nkey(mi.get_name())
                hits = sorted((k for k in mats if k and k in full), key=len, reverse=True)
                cm = mats[hits[0]] if hits else None
            if cm is None and len(mats) == 1:
                cm = list(mats.values())[0]
            if cm is None and (mi is None or "displaycolor" in usdkit.nkey(mi.get_name()) or _mat_key(mi.get_name()) in stubs
                               or usdkit.nkey(_source_prim_name(mi) or "") in stubs):
                # 元のマテリアルが読めなかった面（Maya のシェーダーが無いなど）は既定の灰色にする
                cm = {"name": "default", "base_color": {"value": [0.5, 0.5, 0.5]}, "specular_roughness": {"value": 0.5}}
            if cm is None:
                return None
            k = (usdkit.nkey(cm.get("name", "")), character)
            nat = cm.get("native") or {}
            if k not in built and nat.get("app") == "unreal" and o.get("native_materials", True) and nat.get("asset"):
                # Unreal から来たマテリアル: 同じプロジェクトに元のアセットがあれば、それをそのまま使う
                try:
                    if unreal.EditorAssetLibrary.does_asset_exist(nat["asset"].split(".")[0]):
                        orig = unreal.load_asset(nat["asset"])
                        if isinstance(orig, unreal.MaterialInterface):
                            built[k] = orig
                except Exception:
                    pass
            if k not in built:
                try:
                    built[k] = build_material(cm, dest, cache, character)
                except Exception as e:
                    core.log("マテリアルを組み立てられません %s: %s" % (cm.get("name"), e))
                    built[k] = None
            return built[k]

        # スロットをまとめて書き戻す（set_material は 1 回ごとにメッシュを作り直すので、大きなメッシュでは遅い）
        for mesh in meshes:
            slots = list(mesh.get_editor_property("static_materials"))
            changed = False
            for sm in slots:
                m = material_for(sm.get_editor_property("material_slot_name"), sm.get_editor_property("material_interface"))
                if m is not None:
                    sm.set_editor_property("material_interface", m)
                    changed = True
            if changed:
                mesh.set_editor_property("static_materials", slots)
        # スケルタルメッシュ（キャラクター）: スロットごとに差し替えて書き戻す
        for mesh in skels:
            slots = list(mesh.get_editor_property("materials"))
            changed = False
            for sm in slots:
                m = material_for(sm.get_editor_property("material_slot_name"), sm.get_editor_property("material_interface"), character=True)
                if m is not None:
                    sm.set_editor_property("material_interface", m)
                    changed = True
            if changed:
                mesh.set_editor_property("materials", slots)
        tm.append(("assign", time.time()))
        # USD Importer が仮に作ったマテリアルインスタンス（スタブ由来）は、差し替えたあと使われないので消す。
        # 1 つずつ delete_asset すると毎回参照の検索とガベージコレクションが走って非常に遅い（59 個で 26 秒）ので、まとめて消す
        removed = []
        ours = set(m.get_path_name() for m in built.values() if m is not None)
        for p_ in assets:
            a_ = unreal.load_asset(p_)
            if a_ is None or a_.get_path_name() in ours:
                continue
            src_ = usdkit.nkey(_source_prim_name(a_) or "")
            if isinstance(a_, unreal.MaterialInstanceConstant) and (_mat_key(a_.get_name()) in stubs or _mat_key(a_.get_name()) in mats
                                                                    or src_ in stubs or src_ in mats):
                try:
                    if not unreal.EditorAssetLibrary.find_package_referencers_for_asset(p_, False):
                        removed.append(a_)
                except Exception:
                    pass
        if removed:
            try:
                unreal.EditorAssetLibrary.delete_loaded_assets(removed)
            except Exception:
                for a_ in removed:
                    try:
                        unreal.EditorAssetLibrary.delete_loaded_asset(a_)
                    except Exception:
                        pass
        tm.append(("cleanup", time.time()))
    if skels:
        core.log("スケルタルメッシュ: %s" % ", ".join("%s（モーフ %d）" % (m.get_name(), _morph_count(m)) for m in skels))
    # アニメーション（キャラ全体の移動・ボーン・モーフ）はレベルシーケンスに入る。開いて再生できるようにレベルに置く
    seqs = [a for a in loaded if isinstance(a, unreal.LevelSequence)]
    for seq in seqs:
        try:
            sa = actor_sub.spawn_actor_from_class(unreal.LevelSequenceActor, unreal.Vector(0, 0, 0))
            sa.set_sequence(seq)
            sa.set_actor_label(name + "_Sequence")
            core.log("アニメーション: %s（%d〜%d フレーム, %s fps）。Sequencer で開くと再生できます" % (
                seq.get_name(), seq.get_playback_start(), seq.get_playback_end(), seq.get_display_rate().numerator))
        except Exception as e:
            core.log("レベルシーケンスを置けません: %s" % e)
    if o.get("lights"):
        try:
            create_lights(o["lights"], o, dest, name)
        except Exception as e:
            import traceback
            core.log("ライトを作れません: %s\n%s" % (e, traceback.format_exc()))
        tm.append(("lights", time.time()))
    new = [a for a in actor_sub.get_all_level_actors() if a.get_path_name() not in before]
    for a in new:
        if a.get_actor_label().startswith("stockPasteUSD_"):
            a.set_actor_label(name)
    if new:
        actor_sub.set_selected_level_actors(new)
    tm.append(("actors", time.time()))
    core.log("読み込みの内訳: " + " / ".join("%s %.2fs" % (tm[i][0], tm[i][1] - tm[i - 1][1]) for i in range(1, len(tm))))
    return [a.get_actor_label() for a in new] or [os.path.basename(p) for p in paths]


# --------------------------------------------------------------------------------------
# ライト（lights.read_lights の結果 → UE のライトのアクター）
#   位置・向き: 貼り付け用の USD は Z-up・cm（up_and_mpu）。UE は Y が逆の左手系 → (x, -y, z)。
#   UE のライトはアクターの +X を照らす（UsdLux は -Z）。面光源の幅はアクターの Y、高さは Z
#   強さ（lights.unreal_values）: 点・スポット・面光源 = cd（Candelas）、平行光源 = lux、SkyLight = 倍率
#   色: UE の light_color は「フィルター」（強さ × 色）。色温度は色に焼き込む（UE の色温度の正規化は UsdLux と違うため）
# --------------------------------------------------------------------------------------
def _ue_vec(v):
    return unreal.Vector(float(v[0]), -float(v[1]), float(v[2]))


def _light_rot(W):
    fwd = _ue_vec([-W[2][0], -W[2][1], -W[2][2]])
    up = _ue_vec(W[1][:3])
    return unreal.MathLibrary.make_rot_from_xz(fwd, up)


def _import_light_file(path, dest, sub):
    if not path or not os.path.isfile(path):
        return None
    task = unreal.AssetImportTask()
    task.filename = path.replace("\\", "/")
    task.destination_path = dest + sub
    task.automated = True
    task.replace_existing = True
    task.save = False
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    for p in task.imported_object_paths:
        a = unreal.load_asset(p)
        if a is not None:
            return a
    return None


def _ue_color(comp, c):
    """線形の色 → ライトの色（UE の light_color は sRGB の FColor。set_light_color が変換する）"""
    try:
        comp.set_light_color(c, True)
    except Exception:
        try:
            comp.set_light_color(c)
        except Exception:
            pass


def _set(comp, k, v):
    try:
        comp.set_editor_property(k, v)
        return True
    except Exception:
        return False


def create_lights(ls, o, dest, folder):
    import math
    from . import lights
    actor_sub = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    made, skipped = [], []
    for l in ls:
        try:
            t = l["type"]
            W = l["world"][0][1]
            pos = _ue_vec(W[3][:3])
            rot = _light_rot(W)
            v = lights.unreal_values(l)
            col = lights.final_color(l)
            m = max(col) or 1.0
            col_n = unreal.LinearColor(col[0] / m, col[1] / m, col[2] / m, 1.0)
            inten = float(v["intensity"]) * m
            comp = None
            if t == "mesh":
                skipped.append(l["name"] + "（メッシュライトは未対応）")
                continue
            if t == "dome":
                a = actor_sub.spawn_actor_from_class(unreal.SkyLight, unreal.Vector(0, 0, 0))
                comp = a.get_component_by_class(unreal.SkyLightComponent)
                cube = _import_light_file(l.get("texture"), dest, "/Lights")
                if isinstance(cube, unreal.TextureCube):
                    _set(comp, "source_type", unreal.SkyLightSourceType.SLS_SPECIFIED_CUBEMAP)
                    _set(comp, "cubemap", cube)
                    # Dome の上の軸まわりの回転（UE の Y 反転で向きが逆になる）
                    yaw = math.degrees(math.atan2(W[0][1], W[0][0]))
                    _set(comp, "source_cubemap_angle", (-yaw) % 360.0)
                else:
                    core.log("Unreal: HDRI を TextureCube にできません: %s" % l.get("texture"))
                _set(comp, "intensity", float(l["q"]))
                _ue_color(comp, col_n)
                comp.recapture_sky()
            elif t == "distant":
                a = actor_sub.spawn_actor_from_class(unreal.DirectionalLight, pos, rot)
                comp = a.get_component_by_class(unreal.DirectionalLightComponent)
                _set(comp, "intensity", inten)
                _set(comp, "light_source_angle", float(l.get("angle") or 0.0))
            elif t in ("rect", "disk", "cylinder"):
                a = actor_sub.spawn_actor_from_class(unreal.RectLight, pos, rot)
                comp = a.get_component_by_class(unreal.RectLightComponent)
                if t == "rect":
                    w, h = l["width"], l["height"]
                else:
                    # UE の RectLight は四角だけ: 同じ面積の正方形にする（強さ cd は面積で決まるので同じ）
                    w = h = math.sqrt(lights.area_m2(l))
                _set(comp, "source_width", w * 100.0)
                _set(comp, "source_height", h * 100.0)
                _set(comp, "intensity_units", unreal.LightUnits.CANDELAS)
                _set(comp, "intensity", inten)
                if t != "rect":
                    core.log("Unreal: %s（%s）は同じ面積の四角形のライトにします" % (l["name"], t))
            else:
                cls_ = unreal.SpotLight if l.get("spot") else unreal.PointLight
                a = actor_sub.spawn_actor_from_class(cls_, pos, rot)
                comp = a.get_component_by_class(unreal.SpotLightComponent if l.get("spot") else unreal.PointLightComponent)
                _set(comp, "intensity_units", unreal.LightUnits.CANDELAS)
                _set(comp, "intensity", inten)
                _set(comp, "source_radius", float(l.get("radius") or 0.0) * 100.0)
                # 距離による減衰の打ち切り（既定 1000cm では遠くが急に暗くなる）は物理どおり（逆二乗）に近くなるよう広げる
                _set(comp, "attenuation_radius", max(float(comp.get_editor_property("attenuation_radius")), 100000.0))
                if l.get("spot"):
                    inner, outer = lights.spot_inner_outer(l["spot"])
                    _set(comp, "outer_cone_angle", float(outer))
                    _set(comp, "inner_cone_angle", float(inner))
                if l.get("ies"):
                    prof = _import_light_file(l["ies"]["file"], dest, "/Lights")
                    if prof is not None:
                        _set(comp, "ies_texture", prof)
                        _set(comp, "use_ies_brightness", False)     # 強さは cd（ファイルの最大 = 1 に直した形に掛ける）
            if comp is None:
                continue
            if t != "dome":
                _ue_color(comp, col_n)
                _set(comp, "cast_shadows", bool(l.get("shadow", True)))
                _set(comp, "diffuse_scale", float(l.get("diffuse", 1.0)))
                _set(comp, "specular_scale", float(l.get("specular", 1.0)))
                if t != "distant":
                    _set(comp, "attenuation_radius", max(float(comp.get_editor_property("attenuation_radius")), 100000.0))
            a.set_actor_label(l["name"])
            try:
                a.set_folder_path(folder)
            except Exception:
                pass
            made.append(a)
        except Exception as e:
            import traceback
            core.log("ライトを作れません %s: %s\n%s" % (l.get("name"), e, traceback.format_exc()))
            skipped.append(l.get("name"))
    if made:
        core.log("ライトを作りました: %d 個" % len(made))
    if skipped:
        core.notify("作れなかったライト: %s" % ", ".join(str(s) for s in skipped[:5]), error=True)
    return made


# --------------------------------------------------------------------------------------
# 動きだけ貼る: 動きのストックから AnimSequence を作り、選んでいるキャラ（スケルタルメッシュ）に付ける
# --------------------------------------------------------------------------------------
_FLIP_Y = None


def _ue_local(m):
    """USD（Z-up・右手系・行ベクトル）のローカル行列 → UE の (位置, 回転 Quat, スケール)。UE は Y 軸が逆の左手系"""
    import math
    # C @ m @ C（C = diag(1, -1, 1)）
    a = [[m[i][j] * (-1.0 if (i == 1) != (j == 1) else 1.0) for j in range(4)] for i in range(4)]
    sx = math.sqrt(sum(a[0][k] ** 2 for k in range(3))) or 1.0
    sy = math.sqrt(sum(a[1][k] ** 2 for k in range(3))) or 1.0
    sz = math.sqrt(sum(a[2][k] ** 2 for k in range(3))) or 1.0
    # 行ベクトルの回転行列 → 列ベクトル形式（転置）
    r = [[a[j][i] / (sx, sy, sz)[j] for j in range(3)] for i in range(3)]
    t = r[0][0] + r[1][1] + r[2][2]
    if t > 0:
        k = math.sqrt(t + 1.0) * 2
        q = ((r[2][1] - r[1][2]) / k, (r[0][2] - r[2][0]) / k, (r[1][0] - r[0][1]) / k, 0.25 * k)
    elif r[0][0] > r[1][1] and r[0][0] > r[2][2]:
        k = math.sqrt(1.0 + r[0][0] - r[1][1] - r[2][2]) * 2
        q = (0.25 * k, (r[0][1] + r[1][0]) / k, (r[0][2] + r[2][0]) / k, (r[2][1] - r[1][2]) / k)
    elif r[1][1] > r[2][2]:
        k = math.sqrt(1.0 + r[1][1] - r[0][0] - r[2][2]) * 2
        q = ((r[0][1] + r[1][0]) / k, 0.25 * k, (r[1][2] + r[2][1]) / k, (r[0][2] - r[2][0]) / k)
    else:
        k = math.sqrt(1.0 + r[2][2] - r[0][0] - r[1][1]) * 2
        q = ((r[0][2] + r[2][0]) / k, (r[1][2] + r[2][1]) / k, 0.25 * k, (r[1][0] - r[0][1]) / k)
    return (unreal.Vector(a[3][0], a[3][1], a[3][2]), unreal.Quat(q[0], q[1], q[2], q[3]), unreal.Vector(sx, sy, sz))


def _mm(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


def _inv(m):
    """4x4 の逆行列（numpy が無いプロジェクトでも動くように、ガウス・ジョルダン法で）"""
    a = [list(map(float, r)) + [1.0 if i == j else 0.0 for j in range(4)] for i, r in enumerate(m)]
    for c in range(4):
        p = max(range(c, 4), key=lambda r: abs(a[r][c]))
        a[c], a[p] = a[p], a[c]
        d = a[c][c] or 1e-30
        a[c] = [x / d for x in a[c]]
        for r in range(4):
            if r != c and a[r][c]:
                f = a[r][c]
                a[r] = [x - f * y for x, y in zip(a[r], a[c])]
    return [r[4:] for r in a]


def apply_animation(data, o):
    """選んでいるアクターのスケルタルメッシュに、ボーン名・モーフ名で動きを付ける"""
    rep = {"joints": 0, "shapes": 0, "xforms": 0, "missing": []}
    comps = [cp for a in _selected_actors() for cp in a.get_components_by_class(unreal.SkeletalMeshComponent)]
    if not comps:
        raise RuntimeError("スケルタルメッシュのアクターを選んでください")
    stock = o.get("stock")
    tcps = float(data.get("tcps") or 24.0)
    times = data["times"]
    n = len(times)
    at = unreal.AssetToolsHelpers.get_asset_tools()
    name = core.sanitize(stock.name if stock else "motion")
    folder, i = "%s/%s_anim" % (ROOT, name), 1
    while unreal.EditorAssetLibrary.does_directory_exist(folder) and unreal.EditorAssetLibrary.list_assets(folder):
        i += 1
        folder = "%s/%s_anim_%d" % (ROOT, name, i)
    roots = [X for X in data.get("xforms", []) if X.get("is_root")]
    seqs = []
    for cp in comps:
        sm = cp.get_editor_property("skeletal_mesh_asset") if hasattr(cp, "skeletal_mesh_asset") else cp.skeletal_mesh
        if sm is None:
            continue
        skeleton = sm.get_editor_property("skeleton")
        ref = unreal.AnimPoseExtensions.get_reference_pose(skeleton)
        bones = set(str(b) for b in unreal.AnimPoseExtensions.get_bone_names(ref))
        morphs = []
        try:
            morphs = [str(x) for x in sm.get_all_morph_target_names()]
        except Exception:
            pass
        # いちばん関節の一致が多いスケルトンを使う
        S = max(data["skeletons"], key=lambda s: sum(1 for j in s["joints"] if j in bones), default=None)
        if S is None:
            continue
        fac = unreal.AnimSequenceFactory()
        fac.set_editor_property("target_skeleton", skeleton)
        # 新しいアニメーションはプロジェクトの既定のフレームレート（30 fps など）で作られ、あとから 24 fps などの
        # 倍数・約数でないレートには変えられないので、作る間だけ既定をストックのレートにする
        aset = unreal.get_default_object(unreal.AnimationSettings)
        fr = aset.get_editor_property("default_frame_rate")
        fr0 = (int(fr.numerator), int(fr.denominator))
        try:
            aset.set_editor_property("default_frame_rate", unreal.FrameRate(int(round(tcps)), 1))
            seq = at.create_asset("A_%s_%s" % (name, sm.get_name()), folder, unreal.AnimSequence, fac)
        finally:
            aset.set_editor_property("default_frame_rate", unreal.FrameRate(*fr0))
        ctrl = seq.controller
        ctrl.open_bracket(unreal.Text("Stock Paste USD"), False)
        try:
            ctrl.set_frame_rate(unreal.FrameRate(int(round(tcps)), 1), False)
            ctrl.set_number_of_frames(unreal.FrameNumber(max(1, n - 1)), False)
            # キャラ全体の移動（スケルトンより上の動き）は、最初のフレームからの差としてルートボーンに入れる
            # （S["world"] はスケルトンのワールド行列で、上の階層の動きも含む）
            w0inv = _inv(S["world"][0])
            if roots:
                rep["xforms"] += 1
            for j, jn in enumerate(S["joints"]):
                if jn not in bones:
                    rep["missing"].append(jn)
                    continue
                pos, rot, scl = [], [], []
                for k in range(n):
                    m = S["local"][k][j]
                    if S["parents"][j] < 0:
                        m = _mm(_mm(m, S["world"][k]), w0inv)
                    p_, q_, s_ = _ue_local(m)
                    pos.append(p_)
                    rot.append(q_)
                    scl.append(s_)
                ctrl.add_bone_curve(jn, False)
                ctrl.set_bone_track_keys(jn, pos, rot, scl, False)
                rep["joints"] += 1
            # ブレンドシェイプ → モーフターゲットのカーブ（名前が一致、または後ろが一致するもの）
            for si, sname in enumerate(S.get("shapes") or []):
                cand = [m for m in morphs if m == sname or sname.endswith("_" + m) or m.endswith("_" + sname)]
                if not cand:
                    rep["missing"].append(sname)
                    continue
                mname = max(cand, key=len)
                cid = unreal.AnimationCurveIdentifierExtensions.set_curve_identifier(
                    unreal.AnimationCurveIdentifier(), mname, unreal.RawCurveTrackTypes.RCT_FLOAT)
                ctrl.add_curve(cid, 0, False)
                keys = [unreal.RichCurveKey(time=(times[k] - times[0]) / tcps, value=float(S["weights"][k][si]))
                        for k in range(n)]
                ctrl.set_curve_keys(cid, keys, False)
                rep["shapes"] += 1
        except Exception:
            ctrl.close_bracket(False)
            # 途中で失敗したら、作りかけのアニメーションを残さない
            try:
                unreal.EditorAssetLibrary.delete_loaded_asset(seq)
            except Exception:
                pass
            raise
        else:
            ctrl.close_bracket(False)
        # エディタのビューポートでもすぐ動くように、コンポーネントに割り当てて再生する
        try:
            cp.modify()
            cp.set_animation_mode(unreal.AnimationMode.ANIMATION_SINGLE_NODE)
            cp.set_animation(seq)
            ad = cp.get_editor_property("animation_data")      # レベルを保存しても残るように
            ad.set_editor_property("anim_to_play", seq)
            cp.set_editor_property("animation_data", ad)
            cp.set_update_animation_in_editor(True)
            cp.play(True)
        except Exception as e:
            core.log("コンポーネントに割り当てられません: %s" % e)
        seqs.append(seq)
    if not seqs:
        raise RuntimeError("動きを付けられるスケルタルメッシュがありません")
    core.log("アニメーションを作りました: %s" % ", ".join(s.get_path_name() for s in seqs))
    return rep


def _morph_count(mesh):
    for fn in ("get_all_morph_target_names",):
        try:
            return len(getattr(mesh, fn)())
        except Exception:
            pass
    try:
        return len(mesh.get_editor_property("morph_targets") or [])
    except Exception:
        return -1


# --------------------------------------------------------------------------------------
# プラグイン（USD Importer）が無効なプロジェクトでは、.uproject で有効にする（再起動が必要）
# --------------------------------------------------------------------------------------
def usd_importer_enabled():
    try:
        return "USDImporter" in [str(n) for n in unreal.PluginBlueprintLibrary.get_enabled_plugin_names()]
    except Exception:
        return hasattr(unreal, "UsdStageImportOptions")


def enable_usd_importer(ask=True):
    """プロジェクトの .uproject に USD Importer を足す（元のファイルは .bak_stockpaste に残す）。戻り値: 書き換えたら True"""
    import json
    path = unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path())
    if ask:
        r = unreal.EditorDialog.show_message(
            "Stock Paste USD",
            "このプロジェクトでは「USD Importer」プラグインが無効です。\n有効にしますか？（.uproject に追加します。エディタの再起動が必要です）",
            unreal.AppMsgType.YES_NO)
        if r != unreal.AppReturnType.YES:
            return False
    with open(path, encoding="utf-8-sig") as f:
        data = json.load(f)
    plugins = data.setdefault("Plugins", [])
    for name in ("USDImporter", "PythonScriptPlugin"):
        e = next((p for p in plugins if p.get("Name") == name), None)
        if e is None:
            plugins.append({"Name": name, "Enabled": True})
        else:
            e["Enabled"] = True
    bak = path + ".bak_stockpaste"
    if not os.path.exists(bak):
        import shutil
        shutil.copy2(path, bak)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent="\t", ensure_ascii=False)
    unreal.EditorDialog.show_message("Stock Paste USD", "USD Importer を有効にしました。エディタを再起動してください。", unreal.AppMsgType.OK)
    return True


# --------------------------------------------------------------------------------------
# 起動（メインメニューに「Stock USD」を追加）
# --------------------------------------------------------------------------------------
def startup():
    try:
        menus = unreal.ToolMenus.get()
        main = menus.find_menu("LevelEditor.MainMenu")
        sub = main.add_sub_menu("StockPasteUSD", "", "StockUSD", "Stock USD")
        items = [("選択をストック", "import stock_paste_usd.core as c; c.stock_copy()"),
                 ("最新のストックをペースト", "import stock_paste_usd.core as c; c.paste_latest()")]
        if not usd_importer_enabled():
            items.append(("USD Importer を有効にする（要再起動）", "import stock_paste_usd.host_unreal as h; h.enable_usd_importer(ask=False)"))
        for i, (lab, code) in enumerate(items):
            e = unreal.ToolMenuEntry(name="StockUSD_%d" % i, type=unreal.MultiBlockType.MENU_ENTRY)
            e.set_label(lab)
            e.set_string_command(unreal.ToolMenuStringCommandType.PYTHON, "", code)
            sub.add_menu_entry("StockUSD", e)
        menus.refresh_all_widgets()
    except Exception as e:
        unreal.log_warning("[StockPasteUSD] メニューを作れません: %s" % e)
    core.init(__import__(__name__, fromlist=["x"]))
