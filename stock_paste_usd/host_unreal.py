# -*- coding: utf-8 -*-
"""
Unreal Engine アダプタ（UE 5.x。プロジェクトで「USD Importer」と「Python Editor Script Plugin」を有効にする）

  ペースト: USD を /Game/StockPasteUSD/<名前> にインポートしてレベルに配置。
            マテリアルは通常の Material アセット（Texture Sample ノード）として組み直す。
  ストック: 選択したアクターを USD に書き出す。
  UI      : メインメニュー「Stock USD」。
"""
from __future__ import annotations

import math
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


# 一覧ウィンドウ（ui_tk。Unreal の Python には PySide が無いので tkinter）で出さない項目:
# Unreal からのストックは今のポーズだけ・スケルタルメッシュは常にスケルトンごと書き出す（README の既知の制限）
UI_HIDE = ("animation_only", "animation", "rig")


def ui_pump(fn):
    """fn を毎フレーム呼ぶ（tkinter のウィンドウを Unreal の画面の更新に合わせて動かす）。戻り値: 止める関数"""
    h = unreal.register_slate_post_tick_callback(lambda dt: fn())

    def stop():
        unreal.unregister_slate_post_tick_callback(h)
    return stop


def owner_hwnd():
    """Unreal のメインウィンドウ（この処理の、見えていて最も大きいトップレベルのウィンドウ）の HWND。無ければ None"""
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes
    u = ctypes.windll.user32
    pid, best = os.getpid(), [None, 0]

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _lp):
        p = wintypes.DWORD()
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
        if p.value == pid and u.IsWindowVisible(hwnd) and not u.GetWindow(hwnd, 4):     # 4 = GW_OWNER（持ち主の無いもの）
            r = wintypes.RECT()
            u.GetWindowRect(hwnd, ctypes.byref(r))
            area = (r.right - r.left) * (r.bottom - r.top)
            if area > best[1]:
                best[:] = [hwnd, area]
        return True
    u.EnumWindows(each, 0)
    return best[0]


def show_window():
    if not ensure_usd_importer("window"):      # 無効なら有効にして再起動（開き直したらこの画面を開く）
        return None
    from . import ui_tk
    return ui_tk.show_window()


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
def _editor_only(c):
    """エディターだけに見えるコンポーネント（カメラの本体の形 CameraProxyMeshComponent など）。書き出さない"""
    try:
        return bool(c.get_editor_property("is_editor_only"))
    except Exception:
        return False


def _mesh_components():
    """選択アクターのメッシュ: (アクター, コンポーネント, アセット, スケルタルか)"""
    out = []
    for a in _selected_actors():
        for c in a.get_components_by_class(unreal.StaticMeshComponent):
            if _editor_only(c):
                continue
            m = c.get_editor_property("static_mesh")
            if m is not None:
                out.append((a, c, m, False))
        for c in a.get_components_by_class(unreal.SkeletalMeshComponent):
            if _editor_only(c):
                continue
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
    if not ensure_usd_importer("window"):
        raise RuntimeError("USD Importer が使えるのはエディタの再起動のあとです")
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
        # 子の名前はアクター名（重複なし）。全部「geo」だと、メッシュ名でマテリアルを結ぶ読み込み側（materials.json の bindings。
        # Unity など）で、全部のメッシュが同じマテリアルになる（2026-12-17 実測で発見）
        geo = stage.DefinePrim(xf.GetPath().AppendChild(name))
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


def _tex_cs(tex):
    """テクスチャのアセット → 共通マテリアルの色空間（"cs"）。元の色空間（ACEScg など）を付けたものはそれを返す"""
    try:
        cs = str(tex.get_editor_property("source_color_settings").get_editor_property("color_space")).split(".")[-1].split(":")[0]
        for token, (space, _enc) in _SOURCE_SPACE.items():
            if space == cs:
                return token
    except Exception:
        pass
    return "srgb_texture" if bool(tex.get_editor_property("srgb")) else "raw"


def _extract_master(mi, folder, cm):
    """このツールの共通の親（M_StockPasteUSD_*）のマテリアルインスタンスを、パラメーター名で読む（build_material の逆）。
    親のグラフは Lerp / Multiply を通るので、ふつうの読み取り（つながったノードをたどる）では値が取れない"""
    mel = unreal.MaterialEditingLibrary

    def sc(n):
        try:
            return float(mel.get_material_instance_scalar_parameter_value(mi, n))
        except Exception:
            return 0.0

    def vec(n):
        v = mel.get_material_instance_vector_parameter_value(mi, n)
        return [float(v.r), float(v.g), float(v.b), float(v.a)]

    def tex(n):
        if sc(n + "UseTex") < 0.5:
            return None
        t = mel.get_material_instance_texture_parameter_value(mi, n + "Tex")
        f = _texture_file(t, folder) if t else None
        return {"file": f, "cs": _tex_cs(t)} if f else None

    T = tex("BaseColor")
    cm["base_color"] = {"tex": dict(T, ch="rgb")} if T else {"value": vec("BaseColor")[:3]}
    T, e = tex("Emissive"), vec("Emissive")[:3]
    m_ = max(max(e), 0.0)
    if T:
        cm["emission_color"] = {"tex": dict(T, ch="rgb")}
        cm["emission_weight"] = {"value": m_ / EMISSIVE_NITS}
    elif m_ > 0:
        cm["emission_color"] = {"value": [c / m_ for c in e]}
        cm["emission_weight"] = {"value": m_ / EMISSIVE_NITS}
    for key, pname, _dv in _SCALAR_KEYS:
        T = tex(pname)
        if T:
            ch = vec(pname + "Channel")
            T = dict(T, cs="raw", ch="rgba"[max(range(4), key=lambda i: ch[i])])
            if sc(pname + "Invert") > 0.5:
                T["invert"] = True
            cm[key] = {"tex": T}
        elif key != "opacity":
            cm[key] = {"value": sc(pname)}
    # Specular（0.5 = IOR 1.5 の反射率 4%）→ specular_weight（_ue_specular の逆。IOR 1.5・白のとき）
    cm["specular_weight"] = {"value": sc("Specular") / 0.5}
    if sc("NormalUseTex") > 0.5:
        t = mel.get_material_instance_texture_parameter_value(mi, "NormalTex")
        f = _texture_file(t, folder) if t else None
        if f:
            cm["normal"] = {"tex": {"file": f, "cs": "raw", "ch": "rgb"}, "strength": 1.0,
                            "flip_y": not bool(t.get_editor_property("flip_green_channel"))}
    return cm


def _is_master_instance(mi):
    p = mi
    for _ in range(8):
        if not isinstance(p, unreal.MaterialInstance):
            return False
        p = p.get_editor_property("parent")
        # 今の版の親だけ（古い版の親 _v2 以前は Emissive の尺度が違う = nit ではない）
        if p is not None and p.get_path_name().split(".")[0] in (MASTER, MASTER_CHAR):
            return True
    return False


def extract_material(mi, folder):
    mel = unreal.MaterialEditingLibrary
    base = mi.get_base_material() if hasattr(mi, "get_base_material") else mi
    inst = mi if isinstance(mi, unreal.MaterialInstance) else None
    cm = {"name": mi.get_name(), "model": "unreal", "source_type": "UnrealMaterial"}
    MP = unreal.MaterialProperty
    if inst is not None and _is_master_instance(inst):
        _extract_master(inst, folder, cm)
        try:
            cm["native"] = {"app": "unreal", "ver": 1, "asset": mi.get_path_name(),
                            "project": unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path())}
        except Exception:
            pass
        return cm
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
        # Unreal の Emissive は nit。共通マテリアルの画像の値へ（1 = EMISSIVE_NITS nit）。色はそのまま、強さで割る
        P = cm["emission_color"]
        if P.get("value") is not None and not P.get("tex"):
            v = P["value"]
            m_ = max(max(v), 0.0)
            P["value"] = [c / m_ for c in v] if m_ > 0 else v
            cm["emission_weight"] = {"value": m_ / EMISSIVE_NITS}
        else:
            cm["emission_weight"] = {"value": 1.0 / EMISSIVE_NITS}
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


# 色の画像の色空間（共通マテリアルの "cs"）→ UE のテクスチャの「元の色空間」。UE が作業色空間（sRGB / Rec.709）へ変換する。
# ノード層の焼いた画像は、焼いたツールの作業色空間のリニア EXR（Maya = ACEScg）なので、これが無いと色相がずれる
_SOURCE_SPACE = {"acescg": ("TCS_ACESAP1", "TSE_LINEAR"), "aces2065-1": ("TCS_ACESAP0", "TSE_LINEAR"),
                 "lin_rec2020": ("TCS_REC2020", "TSE_LINEAR"), "lin_p3d65": ("TCS_P3D65", "TSE_LINEAR")}


def _set_source_space(tex, token):
    sp = _SOURCE_SPACE.get(str(token or "").lower())
    if sp is None:
        return
    try:
        s = tex.get_editor_property("source_color_settings")
        s.set_editor_property("color_space", getattr(unreal.TextureColorSpace, sp[0]))
        s.set_editor_property("encoding_override", getattr(unreal.TextureSourceEncoding, sp[1]))
        tex.set_editor_property("source_color_settings", s)
    except Exception as e:
        core.log("テクスチャの色空間（%s）を設定できません: %s" % (token, e))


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
                else:
                    _set_source_space(tex, token)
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


# v3（v4.0.0）: 発光の画像にも Emissive（ベクトル）を掛けるようにした（発光の強さを画像にも効かせるため）。
# 組み方が変わったので名前を変える（v2 の親を使っている既存のマテリアルはそのまま動く）
MASTER = ROOT + "/Master/M_StockPasteUSD_v3"
# キャラクター（スケルタルメッシュ）用: 光の当たらない側も少し明るくする（Subsurface の回り込み光）。
# 横や上からの光だと、正面を向いた白目や顔の凹んだところが極端に暗くなり、元のツールで見た印象と違ってしまうため
MASTER_CHAR = ROOT + "/Master/M_StockPasteUSD_Character_v3"

# 発光: 共通マテリアルの「画像の値」1 を何 nit で入れるか。Unreal の発光（Emissive）は nit、ライトは lux / cd なので、
# ストックのライト（lights.py: 画像の値 1 = 683 nit）と同じ尺度にしないと、元のツールとライトとの明るさの比が変わる。
# 実測（2026-12-17 UE 5.7.4、_test\matrix\units_emission_sss.md）: 平行光源 1 lux の白い拡散面 = 0.3181（= 1/π）、
# Emissive 1.0 = 1.000（シーンカラー HDR、露出の掛かる前）→ Emissive は nit、ライトと同じ尺度
EMISSIVE_NITS = 683.0     # = lights.K_LM
# RectLight の cd: UE の RectLight は同じ cd の値で、正面の明るさが物理（ランバート面の正面の光度 I）の 2 倍になる。
# 実測（2026-12-17 UE 5.7.4、_test\matrix\lights_unreal.md）: Blender の面光源 300 W・1 m 角・高さ 2 m の真下の床
#   Blender Cycles 1.681 / UE（cd = P·683/π をそのまま）3.386 → 比 2.01。点光源・スポットは同じ換算で比 1.04〜1.10。
# UE のドキュメントは「RectLight の Intensity は面積で平均した値」とだけ書いていて、係数は書いていない
#   https://dev.epicgames.com/documentation/en-us/unreal-engine/using-physical-lighting-units-in-unreal-engine
RECT_CD_SCALE = 0.5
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
        if key == "emission_color":
            # 発光の画像 × Emissive（強さ × 683 nit）。画像が無ければ Emissive そのもの
            tv = node(E.MaterialExpressionMultiply, -400)
            link(t, "RGB", tv, "A")
            link(v, "", tv, "B")
            res = lerp(v, "", tv, "", u)
        else:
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
    if master is None or _sss(cm) is not None or not _instance_ok(cm, dest, cache):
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
    if w > 0:
        if P.get("tex") and tex_param("Emissive", P["tex"], False, False):
            vec("Emissive", [w * EMISSIVE_NITS] * 3)          # 親で画像に掛かる
        elif P.get("value") is not None:
            vec("Emissive", [c * w * EMISSIVE_NITS for c in P["value"]])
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


def _sss(cm):
    """SSS（共通言語 v2 の subsurface_*。v1 の写しでは "_v2_only"）が効いていれば (重み, 色, MFP の色, MFP の距離 cm)"""
    from .matlang import schema
    ex = cm.get("_v2_only") or cm

    def val(name):
        # 省いた値は共通言語の既定値。0 も値として使う（`or` で既定に戻さない。外部レビュー 2026-12-17 No.7 で再現）
        v = (ex.get(name) or {}).get("value")
        return schema.DEFAULT[name] if v is None else v
    w = float(val("subsurface_weight"))
    if w <= 1e-3:
        return None
    col = val("subsurface_color")
    col = list(col) if isinstance(col, (list, tuple)) else [float(col)] * 3
    r = float(val("subsurface_radius"))         # cm（matlang.units.LENGTH_PARAMS）
    sc = val("subsurface_radius_scale")
    if not isinstance(sc, (list, tuple)):
        sc = [float(sc)] * 3
    m = max(max(sc), 1e-6)
    return min(w, 1.0), [float(c) for c in col[:3]], [float(c) / m for c in sc[:3]], r * m


def _sss_profile(cm, dest, name):
    """Subsurface Profile を作る。OpenPBR の MFP（subsurface_radius cm × subsurface_radius_scale）を
    Unreal の Mean Free Path（色 × 距離）に、subsurface_color を Surface Albedo に入れる。
    出典: FSubsurfaceProfileStruct「MeanFreePathDistance: in world/unreal units (cm)」
      https://dev.epicgames.com/documentation/unreal-engine/API/Runtime/Engine/FSubsurfaceProfileStruct
      「MeanFreePathColor: ... It is scaled by Mean Free path distance」（Python API）
    World Unit Scale は「Control the scale of world/unreal units (cm)」→ Unreal の 1 単位 = 1 cm なので 1.0 にする
    （既定は 0.1。実測 2026-12-17 UE 5.7.4: 0.1 では影側への回り込みがほぼ 0、1.0 で増えて Arnold に近づく。
     Arnold よりは弱い = 画面空間の SSS の方式の差。_test\\matrix\\units_emission_sss.md）
    影側へ抜ける光は、ライトの Transmission（create_lights で Movable・オン）と Extinction Scale（SSS_EXTINCTION）で足す
    （_test\\matrix\\sss_match.md）"""
    s = _sss(cm)
    if s is None:
        return None
    w, col, mfp_col, mfp_cm = s
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    path = dest + "/Materials"
    pname = "SSP_" + name
    a = "%s/%s" % (path, pname)
    if unreal.EditorAssetLibrary.does_asset_exist(a):
        prof = unreal.load_asset(a)
    else:
        prof = tools.create_asset(pname, path, unreal.SubsurfaceProfile, unreal.SubsurfaceProfileFactory())
    st = prof.get_editor_property("settings")
    clamp = lambda v: max(0.0, min(1.0, v))
    st.set_editor_property("enable_burley", True)
    st.set_editor_property("enable_mean_free_path", True)
    st.set_editor_property("surface_albedo", unreal.LinearColor(clamp(col[0]), clamp(col[1]), clamp(col[2]), 1.0))
    st.set_editor_property("mean_free_path_color", unreal.LinearColor(mfp_col[0], mfp_col[1], mfp_col[2], 1.0))
    st.set_editor_property("mean_free_path_distance", max(0.1, min(50.0, mfp_cm)))     # 文書の範囲 0.1〜50
    st.set_editor_property("world_unit_scale", 1.0)
    st.set_editor_property("extinction_scale", SSS_EXTINCTION)
    prof.set_editor_property("settings", st)
    return prof


# 透過（影側へ抜ける光）の Extinction Scale（既定 1.0）。実測（_test\matrix\sss_match.md、UE 5.7.4、Movable の平行光源・透過あり）:
# 半径 5 cm の球で Arnold（randomwalk）の影側の明るさとの誤差が MFP ×0.5 / ×1 / ×2 で 1.0 → 0.046 / 0.053 / 0.131、
# 0.1 → 0.029 / 0.021 / 0.109。これより小さくしてもほぼ変わらない（0.02 で 0.033 / 0.020 / 0.105）
SSS_EXTINCTION = 0.1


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
    sss = _sss(cm)
    if sss is not None:
        try:
            prof = _sss_profile(cm, dest, name[2:] if name.startswith("M_") else name)
            mat.set_editor_property("shading_model", unreal.MaterialShadingModel.MSM_SUBSURFACE_PROFILE)
            mat.set_editor_property("subsurface_profile", prof)
            if not (cm.get("opacity") or {}).get("tex"):
                # Subsurface Profile では Opacity が SSS の効く割合（マスク）
                n = mel.create_material_expression(mat, unreal.MaterialExpressionConstant, -300, -200)
                n.set_editor_property("r", float(sss[0]))
                mel.connect_material_property(n, "", _MP.MP_OPACITY)
        except Exception as e:
            core.log("SSS（Subsurface Profile）を作れません（SSS なしで組みます）: %s" % e)
            sss = None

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
        if key == "emission_color":
            ew = float((cm.get("emission_weight") or {}).get("value", 0.0) or 0.0)
            if ew <= 0:
                continue
        if T:
            n = sample(T, data=not is_color)
            if n is not None:
                ch = T.get("ch", "rgb")
                out = "RGB" if is_color else {"g": "G", "b": "B", "a": "A"}.get(ch, "R")
                if key == "emission_color":
                    # 発光の画像 × 強さ × 683 nit（EMISSIVE_NITS）
                    k = mel.create_material_expression(mat, unreal.MaterialExpressionConstant, -400, y[0])
                    k.set_editor_property("r", ew * EMISSIVE_NITS)
                    mul = mel.create_material_expression(mat, unreal.MaterialExpressionMultiply, -250, y[0] - 200)
                    mel.connect_material_expressions(n, out, mul, "A")
                    mel.connect_material_expressions(k, "", mul, "B")
                    mel.connect_material_property(mul, "", prop)
                    continue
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
        if key == "base_color" and sss is not None:
            # OpenPBR: subsurface_weight の分だけ拡散が SSS に置き換わり、その色は subsurface_color
            v = [b * (1.0 - sss[0]) + s * sss[0] for b, s in zip(v, sss[1])]
        if key == "emission_color":
            w = float((cm.get("emission_weight") or {}).get("value", 0.0) or 0.0)
            if w <= 0:
                continue
            v = [c * w * EMISSIVE_NITS for c in v]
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
        ensure_usd_importer("window")
        raise RuntimeError("USD Importer が使えるのはエディタの再起動のあとです。開き直してからもう一度ペーストしてください")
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
        # 同じ形のメッシュはアセットを共有する（share_assets_for_identical_prims）。マテリアルが違うものは、USD Importer が
        # コンポーネントの「上書きマテリアル」に仮のマテリアルを入れている。これも差し替える（しないと下で仮のものが消され、
        # 共有したメッシュのマテリアル = 別のオブジェクトのマテリアルで表示される。2026-12-17 UE 5.7.4 で確認）
        for a_ in actor_sub.get_all_level_actors():
            if a_.get_path_name() in before:
                continue
            for comp in a_.get_components_by_class(unreal.MeshComponent):
                try:
                    over = list(comp.get_editor_property("override_materials"))
                except Exception:
                    continue
                if not any(over):
                    continue
                mesh = comp.get_editor_property("static_mesh") if isinstance(comp, unreal.StaticMeshComponent) else None
                names = [s.get_editor_property("material_slot_name") for s in mesh.get_editor_property("static_materials")] \
                    if mesh is not None else []
                for i, mi_ in enumerate(over):
                    if mi_ is None:
                        continue
                    m = material_for(names[i] if i < len(names) else mi_.get_name(), mi_,
                                     character=isinstance(comp, unreal.SkeletalMeshComponent))
                    if m is not None:
                        comp.set_material(i, m)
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
    anims = [a for a in loaded if isinstance(a, unreal.AnimSequence)]
    if anims and o.get("anim_lossless", True):
        _set_lossless_bone_compression(anims)
    # アニメーション（キャラ全体の移動・ボーン・モーフ）はレベルシーケンスに入る。開いて再生できるようにレベルに置く
    seqs = [a for a in loaded if isinstance(a, unreal.LevelSequence)]
    # USD Importer はレイヤーごとにシーケンスを作り、ルートのレイヤーのシーケンス（LS_<読み込んだファイル名>）が
    # サブレイヤーのもの（LS_stock など）をサブシーケンスとして持つ。両方置くと同じアクターを 2 つのシーケンスが動かすので、
    # ルートのものだけ置く（2026-12-17 Maya のストックで確認）
    stem = "LS_" + os.path.splitext(os.path.basename(path))[0]
    top = [s_ for s_ in seqs if s_.get_name() == stem]
    if top:
        seqs = top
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
    try:
        _fix_ortho_cameras([path], new)
    except Exception as e:
        core.log("正投影のカメラを直せません: %s" % e)
    if new:
        actor_sub.set_selected_level_actors(new)
    tm.append(("actors", time.time()))
    core.log("読み込みの内訳: " + " / ".join("%s %.2fs" % (tm[i][0], tm[i][1] - tm[i - 1][1]) for i in range(1, len(tm))))
    return [a.get_actor_label() for a in new] or [os.path.basename(p) for p in paths]


LOSSLESS_BONE = ROOT + "/Master/SPU_BoneCompression_Lossless"


def _lossless_bone_compression():
    """劣化しない骨の圧縮設定（AnimCompress_BitwiseCompressOnly を既定値のまま 1 つだけ持つ設定。既定値は回転 Float96NoW・
    移動と拡大縮小は圧縮なし）。プロジェクトの既定（UE 5.7 は ACL）は非可逆で、貼った実リグの骨が元の USD から
    最大 0.018 cm・0.19° ずれ、変形した点が 0.97 cm ずれた（2026-12-19 実測。圧縮前のキーは 0.0001 cm 以内で一致。
    D:\\StockPasteUSD\\_test\\ue57_accuracy\\ue57_accuracy.md の「結果」）。エンジンの DefaultRecorderBoneCompression でも
    0.017 cm 残ったので、自分で作る"""
    if unreal.EditorAssetLibrary.does_asset_exist(LOSSLESS_BONE):
        a = unreal.load_asset(LOSSLESS_BONE)
        if isinstance(a, unreal.AnimBoneCompressionSettings):
            return a
    folder, name = LOSSLESS_BONE.rsplit("/", 1)
    s = unreal.AssetToolsHelpers.get_asset_tools().create_asset(name, folder, unreal.AnimBoneCompressionSettings,
                                                                unreal.AnimBoneCompressionSettingsFactory())
    cls = unreal.load_class(None, "/Script/Engine.AnimCompress_BitwiseCompressOnly")
    s.set_editor_property("codecs", [unreal.new_object(cls, outer=s)])
    return s


def _set_lossless_bone_compression(anims):
    """貼ったアニメーションを劣化しない圧縮にする（set_editor_property は変更の通知＝再圧縮まで行う。
    AnimationLibrary.set_bone_compression_settings は値を替えるだけで、再生は前の圧縮データのままだった）"""
    try:
        s = _lossless_bone_compression()
    except Exception as e:
        core.log("アニメーションの圧縮を劣化なしにできません（プロジェクトの既定のまま）: %s" % e)
        return
    for a in anims:
        try:
            a.set_editor_property("bone_compression_settings", s)
        except Exception as e:
            core.log("アニメーションの圧縮を劣化なしにできません %s: %s" % (a.get_name(), e))
    core.log("アニメーションの骨の圧縮: 劣化なし（%s）%d 個" % (s.get_name(), len(anims)))


# --------------------------------------------------------------------------------------
# ライト（lights.read_lights の結果 → UE のライトのアクター）
#   位置・向き: 貼り付け用の USD は Z-up・cm（up_and_mpu）。UE は Y が逆の左手系 → (x, -y, z)。
#   UE のライトはアクターの +X を照らす（UsdLux は -Z）。面光源の幅はアクターの Y、高さは Z
#   強さ（lights.unreal_values）: 点・スポット・面光源 = cd（Candelas）、平行光源 = lux、SkyLight = 倍率
#   色: UE の light_color は「フィルター」（強さ × 色）。色温度は色に焼き込む（UE の色温度の正規化は UsdLux と違うため）
# --------------------------------------------------------------------------------------
def _ortho_width_track(new, comp, samples):
    """貼ったレベルシーケンスに、カメラの OrthoWidth の float トラックを足す（USD Importer は正投影の幅を動かさない。
    以前は最初の値だけで、Maya の 1200 → 600 cm が終わりで 600 cm ずれていた。2026-12-19 ue57_accuracy の測定）。
    キーはストックの時刻（USD の時刻 = シーケンスのフレーム。USD Importer の LevelSequence と同じ対応）に線形で打つ
    （USD の時刻の間は線形補間）。足したキーの数を返す。シーケンスが無ければ 0"""
    seqs = [a.get_sequence() for a in new if isinstance(a, unreal.LevelSequenceActor) and a.get_sequence() is not None]
    if not seqs:
        return 0
    seq = seqs[0]
    b = seq.add_possessable(comp)
    tr = b.add_track(unreal.MovieSceneFloatTrack)
    tr.set_property_name_and_path("OrthoWidth", "OrthoWidth")
    sec = tr.add_section()
    ts = [float(s["t"]) for s in samples]
    sec.set_range(int(math.floor(min(ts))), int(math.floor(max(ts))) + 1)
    ch = sec.get_all_channels()[0]
    for s in samples:
        t = float(s["t"])
        f = int(math.floor(t))
        ch.add_key(unreal.FrameNumber(f), float(s["hap"]) / 10.0, t - f, unreal.MovieSceneTimeUnit.DISPLAY_RATE,
                   unreal.MovieSceneKeyInterpolation.LINEAR)
    return len(samples)


def _fix_ortho_cameras(paths, new):
    """USD Importer は正投影のカメラも CineCamera（透視）にする。USD の projection = orthographic のカメラを
    正投影（ProjectionMode ORTHOGRAPHIC、OrthoWidth = 見える幅 cm）に直す。幅はストックの値（track.read_track の hap = ワールドの mm）"""
    from . import track
    cams = {}
    for p in paths:
        try:
            for C in track.read_track(p, include_plain_xforms=False)["cameras"]:
                if C.get("ortho"):
                    cams[C["name"]] = C
        except Exception:
            continue
    if not cams:
        return
    done = []
    for a in new:
        if not isinstance(a, unreal.CameraActor):
            continue
        C = cams.get(a.get_actor_label()) or cams.get(re.sub(r"\d+$", "", a.get_actor_label()))
        if C is None:
            continue
        comp = a.get_component_by_class(unreal.CameraComponent)
        comp.set_editor_property("projection_mode", unreal.CameraProjectionMode.ORTHOGRAPHIC)
        s0 = C["samples"][0]
        comp.set_editor_property("ortho_width", float(s0["hap"]) / 10.0)          # mm → cm
        if len(set(round(s["hap"], 6) for s in C["samples"])) > 1:
            n = 0
            try:
                n = _ortho_width_track(new, comp, C["samples"])
            except Exception as e:
                core.log("カメラ %s: 正投影の幅のアニメーションを付けられません: %s" % (C["name"], e))
            if n:
                core.log("カメラ %s: 正投影の幅のアニメーション（キー %d 個）" % (C["name"], n))
            else:
                core.log("カメラ %s: 正投影の幅のアニメーションは Unreal では最初の値だけにします" % C["name"])
        done.append(C["name"])
    if done:
        core.log("正投影のカメラ: %s" % ", ".join(done))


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
                _set(comp, "intensity", inten * RECT_CD_SCALE)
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
                # Movable・透過あり: Subsurface Profile のマテリアルを光が抜ける（影側が明るくなる）のは、
                # Transmission をオンにした Movable のライトだけ（UE の Light の Transmission「Requires light to be movable」。
                # 実測: Stationary では透過なしと同じ。_test\matrix\sss_match.md）
                try:
                    comp.set_mobility(unreal.ComponentMobility.MOVABLE)
                except Exception:
                    pass
                _set(comp, "transmission", True)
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


# コントローラーの形 → Control Rig のシェイプライブラリ（既定の DefaultGizmoLibraryNormalized）。平らな形は XY 面・半径 50、
# 箱は 100 の立方体（2026-12-17 Unreal 5.7.4 でメッシュのバウンディングボックスを測った）
_CR_SHAPES = {"circle": "Circle_Thick", "square": "Square_Thick", "box": "Box_Thick"}
_CR_SHAPE_HALF = 50.0


def _cr_keys_text(kind, names):
    return "(" + ",".join('(Type=%s,Name="%s")' % (kind, n) for n in names) + ")"


def _cr_build_graph(bp, pairs):
    """フォワード（コントロール → ボーン）とバックワード（ボーン → コントロール）を、配列のノード 1 組ずつで作る
    （ボーンごとにノードを作ると数百個になり遅い）。pairs は親から順。バックワードがあるので、
    Sequencer の「Control Rig にベイク」で今の動きをコントロールのキーにできる"""
    ctrlr = bp.get_controller_by_name("RigVMModel")
    V2 = unreal.Vector2D
    bones = _cr_keys_text("Bone", [b for b, _ in pairs])
    ctrls = _cr_keys_text("Control", [c for _, c in pairs])
    ctrlr.add_unit_node_from_struct_path("/Script/ControlRig.RigUnit_BeginExecution", "Execute", V2(0, 0), "Forward")
    ctrlr.add_unit_node_from_struct_path("/Script/ControlRig.RigUnit_InverseExecution", "Execute", V2(0, 400), "Backward")
    for event, tag, y0, src, dst in (("Forward", "F", 0, ctrls, bones), ("Backward", "B", 400, bones, ctrls)):
        gn, sn = tag + "_Get", tag + "_Set"
        ctrlr.add_unit_node_from_struct_path("/Script/ControlRig.RigUnit_GetTransformItemArray", "Execute", V2(250, y0 + 150), gn)
        ctrlr.add_unit_node_from_struct_path("/Script/ControlRig.RigUnit_SetTransformItemArray", "Execute", V2(600, y0), sn)
        ctrlr.set_pin_default_value(gn + ".Items", src, True)
        ctrlr.set_pin_default_value(sn + ".Items", dst, True)
        # グローバルで渡す。コントロールはボーンと同じ親子（親 = 親のボーンのコントロール）なので、
        # コントロールのグローバルはボーンの今の姿勢に左右されず、配列でまとめて読んでよい
        ctrlr.add_link(gn + ".Transforms", sn + ".Transforms")
        ctrlr.add_link(event + ".ExecutePin", sn + ".ExecutePin")


def apply_controls(data, new, o):
    """焼き込んだリグのコントローラー: スケルタルメッシュから Control Rig を作り、Maya のコントローラーの形に近い
    シェイプ（円・四角・箱。大きさ・向き・位置を合わせる）のコントロールを、それが動かすボーンに付ける（FK）。
    Maya のコントローラーが無いボーンにも、形を隠したコントロールを付ける（Control Rig のトラックは全ボーンを
    初期の姿勢から作り直すので、付けないボーンは動きを失う。2026-12-17 実リグのスカートで確認）。
    アニメーションがあれば、レベルシーケンスで Control Rig にベイクする（コントロールのキーで直せる）。
    Control Rig のシェイプは決まった形から選ぶので、カーブの形そのものではない"""
    from . import controls as ctl
    labels = set(new or [])
    es = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    actors = [a for a in es.get_all_level_actors() if a.get_actor_label() in labels]
    comps = [(a, c) for a in actors for c in a.get_components_by_class(unreal.SkeletalMeshComponent)
             if c.get_editor_property("skeletal_mesh")]
    if not comps:
        core.log("コントローラー: スケルタルメッシュがありません")
        return 0
    n_done = 0
    for actor, comp in comps:
        sk = comp.get_editor_property("skeletal_mesh")
        bp = unreal.ControlRigBlueprintFactory.create_control_rig_from_skeletal_mesh_or_skeleton(sk)
        if bp is None:
            core.log("コントローラー: Control Rig を作れません（%s）" % sk.get_name())
            continue
        h, hc = bp.hierarchy, bp.get_hierarchy_controller()
        bones = list(h.get_bones(True))
        rest = {}
        for k in bones:
            t = h.get_global_transform(k, True)
            rest[str(k.name)] = (t.translation.x, t.translation.y, t.translation.z)
        m = ctl.space_map(data, rest, mirror=True)        # Unreal は左手系
        if m is None:
            core.log("コントローラー: ボーンの対応が取れません")
            continue
        f, err, npts = m
        core.log("コントローラー: ストック → Unreal の空間（ボーン %d 本で合わせた誤差 %.4g）" % (npts, err))
        names = list(rest)
        by_bone = {}
        for c in data["controls"]:
            bn = ctl.bone_for(c, names)
            if bn is not None:
                by_bone.setdefault(bn, []).append(c)
        pairs, used, n_shape, ctrl_of = [], set(names), 0, {}
        for k in bones:                                    # 親から順（フォワードで親のボーンを先に動かす）
            bn = str(k.name)
            cs = by_bone.get(bn)
            if cs:
                # 1 本のボーンに複数（FK の円と IK の箱など）: 決まった形 1 つで近似するので、直接つながったものを優先して 1 つの形にする
                cs = sorted(cs, key=lambda c_: c_.get("how") != "link")
            shp = ctl.fit_shape([f(p) for crv in cs[0]["curves"] for p in crv["poly"]]) if cs else None
            st = unreal.RigControlSettings()
            st.control_type = unreal.RigControlType.EULER_TRANSFORM
            st.animation_type = unreal.RigControlAnimationType.ANIMATION_CONTROL
            if shp is not None:
                st.shape_name = _CR_SHAPES[shp["kind"]]
                col = ctl.color(cs[0])
                st.shape_color = unreal.LinearColor(col[0], col[1], col[2], 1.0)
                name = cs[0]["name"] + "_ctrl"
            else:
                st.shape_visible = False                   # Maya にコントローラーが無いボーン: 動きを持つだけ
                name = bn + "_fk"
            while name in used:
                name += "_"
            used.add(name)
            # 親 = 親のボーンのコントロール（ボーンと同じ親子にする）
            pk = h.get_first_parent(k)
            parent = ctrl_of.get(str(pk.name), unreal.RigElementKey()) if pk is not None else unreal.RigElementKey()
            ck = hc.add_control(name, parent, st, unreal.RigControlValue(), False)
            ctrl_of[bn] = ck
            # オフセット = ボーンの初期のローカル（値が 0 のとき、コントロールはボーンと同じ場所）
            loc = h.get_local_transform(k, True)
            h.set_control_offset_transform(ck, loc, True)
            h.set_control_offset_transform(ck, loc, False)
            if shp is not None:
                g = h.get_global_transform(k, True)
                cen = g.inverse_transform_location(unreal.Vector(*shp["center"]))
                xa = g.inverse_transform_direction(unreal.Vector(*shp["x"])).normal()
                ya = g.inverse_transform_direction(unreal.Vector(*shp["y"])).normal()
                hx, hy, hz = shp["half"]
                sc = unreal.Vector(max(hx, 1e-3) / _CR_SHAPE_HALF, max(hy, 1e-3) / _CR_SHAPE_HALF,
                                   max(hz, 0.5) / _CR_SHAPE_HALF if shp["kind"] == "box" else 1.0)
                tf = unreal.Transform(cen, unreal.MathLibrary.make_rot_from_xy(xa, ya), sc)
                h.set_control_shape_transform(ck, tf, True)
                h.set_control_shape_transform(ck, tf, False)
                n_done += len(cs)
                n_shape += 1
            pairs.append((bn, str(ck.name)))
        if not n_shape:
            continue
        _cr_build_graph(bp, pairs)
        unreal.BlueprintEditorLibrary.compile_blueprint(bp)
        unreal.EditorAssetLibrary.save_loaded_asset(bp)
        core.log("Control Rig: %s（形のあるコントロール %d 個・ボーン %d 本）" % (bp.get_name(), n_shape, len(pairs)))
        _bake_controls(bp, actor, comp)
    return n_done


def _bake_controls(bp, actor, comp):
    """貼ったレベルシーケンスの中で、このスケルタルメッシュの動きを Control Rig にベイクする"""
    es = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    seqs = []
    for a in es.get_all_level_actors():
        if isinstance(a, unreal.LevelSequenceActor) and a.get_sequence() is not None:
            seqs.append(a.get_sequence())
    for seq in seqs:
        for b in seq.get_bindings():
            if not any(isinstance(t, unreal.MovieSceneSkeletalAnimationTrack) for t in b.get_tracks()):
                continue
            # 同じアクターのバインディングか（親のバインディングの表示名 = アクターのラベル）
            par = b.get_parent()
            if str(b.get_display_name()) != actor.get_actor_label() and \
                    (par is None or str(par.get_display_name()) != actor.get_actor_label()):
                continue
            try:
                unreal.LevelSequenceEditorBlueprintLibrary.open_level_sequence(seq)
                world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
                ok = unreal.ControlRigSequencerLibrary.bake_to_control_rig(
                    world, seq, bp.generated_class(), unreal.AnimSeqExportOption(), False, 0.001, b)
                core.log("Control Rig にベイクしました（%s）" % seq.get_name() if ok else
                         "Control Rig にベイクできません（Sequencer でスケルタルメッシュのトラックを右クリック → ベイク）")
            except Exception as e:
                core.log("Control Rig にベイクできません: %s" % e)
            return
    core.log("アニメーションが無いので、Control Rig はアセットだけ作りました（Sequencer で Control Rig トラックとして追加できます）")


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
        if o.get("anim_lossless", True):
            _set_lossless_bone_compression([seq])          # 貼り付けと同じく劣化しない圧縮に（プロジェクト既定の ACL では骨がずれる）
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


def _dialog(title, msg, kind):
    return unreal.EditorDialog.show_message(title, msg, kind)


def _enable_in_uproject():
    """プロジェクトの .uproject で USD Importer（と Python）を有効にする（元のファイルは .bak_stockpaste に残す）。
    戻り値: 書き換えたら True（もう有効と書いてあれば False）"""
    import json
    path = unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path())
    with open(path, encoding="utf-8-sig") as f:
        data = json.load(f)
    plugins = data.setdefault("Plugins", [])
    changed = False
    for name in ("USDImporter", "PythonScriptPlugin"):
        e = next((p for p in plugins if p.get("Name") == name), None)
        if e is None:
            plugins.append({"Name": name, "Enabled": True})
            changed = True
        elif not e.get("Enabled"):
            e["Enabled"] = True
            changed = True
    if not changed:
        return False
    bak = path + ".bak_stockpaste"
    if not os.path.exists(bak):
        import shutil
        shutil.copy2(path, bak)
    # 一時ファイルに書いて読み直してから置き換える（途中で失敗しても .uproject を壊さない。
    # 2026-12-19 自動レビュー No.3: 書き込み中の失敗で途中までの JSON が残ることを再現）
    tmp = path + ".spu_tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent="\t", ensure_ascii=False)
        with open(tmp, encoding="utf-8") as f:
            json.load(f)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    core.log("USD Importer を有効にしました（%s。元のファイルは .bak_stockpaste）" % path)
    return True


def ensure_usd_importer(resume="window"):
    """USD Importer が使えれば True。使えなければ、.uproject で有効にして（聞かない）、再起動するかだけ聞く。
    プラグインはエディタの起動時にしか読み込めない（Python からその場で読み込む方法は無い。UE 5.7.4 で
    PluginBlueprintLibrary を確認）ので、再起動は避けられない。再起動は restart_editor が自動で行う"""
    if usd_importer_enabled():
        return True
    try:
        _enable_in_uproject()
    except Exception as e:
        _dialog(
            "Stock Paste USD",
            "USD Importer を有効にできませんでした: %s\n「編集 > プラグイン」で「USD Importer」をオンにして、エディタを再起動してください。" % e,
            unreal.AppMsgType.OK)
        return False
    r = _dialog(
        "Stock Paste USD",
        "Stock Paste USD に必要な「USD Importer」プラグインを、このプロジェクトで有効にしました。\n"
        "使えるようになるのはエディタの再起動のあとです。今すぐ再起動しますか？\n\n"
        "（保存していない変更は、先に保存するか確認します。開き直したら、続きの画面を自動で開きます）",
        unreal.AppMsgType.YES_NO)
    if r == unreal.AppReturnType.YES:
        restart_editor(resume)
    else:
        core.log("USD Importer は次にエディタを開いたときから使えます")
    return False


def enable_usd_importer(ask=True):
    """互換用（前の版のメニュー）"""
    return ensure_usd_importer()


def ready():
    """core._host_ready から: ストック・ペーストの前に USD Importer を確かめる（無ければ有効にして再起動を勧める）"""
    return ensure_usd_importer("window")


_RESUME_FILE = "StockPasteUSD_restart.json"


def _resume_path():
    return os.path.join(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir()), _RESUME_FILE)


def restart_editor(resume=None):
    """保存の確認 → エディタを閉じる → 同じプロジェクトを開き直す。
    閉じるのを待って開き直すのは、別に起動した PowerShell（画面なし）。エディタが 10 分以内に閉じなければ何もしない。
    閉じるのをキャンセルしたら、目印のファイルを消して開き直さない"""
    import json
    import subprocess
    import sys
    if not unreal.EditorLoadingAndSavingUtils.save_dirty_packages_with_dialog(True, True):
        core.log("再起動をやめました（保存がキャンセルされました）")
        return False
    exe = sys.executable
    if not os.path.basename(exe).lower().startswith("unrealeditor"):
        exe = os.path.join(unreal.Paths.convert_relative_path_to_full(unreal.Paths.engine_dir()), "Binaries", "Win64", "UnrealEditor.exe")
    proj = unreal.Paths.convert_relative_path_to_full(unreal.Paths.get_project_file_path())
    flag = _resume_path()
    os.makedirs(os.path.dirname(flag), exist_ok=True)
    with open(flag, "w", encoding="utf-8") as f:
        json.dump({"resume": resume, "pid": os.getpid(), "time": time.time()}, f)
    import base64
    q = lambda s: "'" + str(s).replace("'", "''") + "'"
    wait = ("$p = Get-Process -Id %d -ErrorAction SilentlyContinue; if ($p) { [void]$p.WaitForExit(600000) }; "
            "if ((Test-Path -LiteralPath %s) -and -not (Get-Process -Id %d -ErrorAction SilentlyContinue)) "
            "{ Start-Process -FilePath %s -ArgumentList ('\"' + %s + '\"') }") % (os.getpid(), q(flag), os.getpid(), q(exe), q(proj))
    enc = base64.b64encode(wait.encode("utf-16-le")).decode("ascii")
    # 待つ側は WMI（Win32_Process.Create）で起動する。エディタから普通に起動した子プロセスは、エディタが閉じるときに
    # 一緒に終わる（2026-12-17 UE 5.7.4 で確認: 待つ PowerShell が残らず、開き直さなかった）
    launch = ("Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{CommandLine="
              "'powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -EncodedCommand %s'} | Out-Null") % enc
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", launch],
                       creationflags=0x08000000, timeout=60)      # CREATE_NO_WINDOW
    if r.returncode != 0:
        try:
            os.remove(flag)
        except OSError:
            pass
        _dialog("Stock Paste USD", "自動で再起動できませんでした。エディタを閉じて、もう一度開いてください。", unreal.AppMsgType.OK)
        return False
    # 閉じるのがキャンセルされた（60 秒たってもまだ動いている）ら、目印を消す → あとで閉じても開き直さない
    t0 = time.time()
    state = {}

    def watch(dt):
        if time.time() - t0 > 60:
            try:
                os.remove(flag)
            except OSError:
                pass
            unreal.unregister_slate_post_tick_callback(state["h"])
    state["h"] = unreal.register_slate_post_tick_callback(watch)
    core.log("エディタを再起動します")
    unreal.SystemLibrary.quit_editor()
    return True


def _resume_after_restart():
    """restart_editor で開き直したとき: 目印を消し、続きの画面（ストックウィンドウ）を開く"""
    import json
    p = _resume_path()
    if not os.path.isfile(p):
        return
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        data = {}
    try:
        os.remove(p)
    except OSError:
        pass
    if not usd_importer_enabled():
        return
    core.log("USD Importer を有効にして再起動しました")
    if data.get("resume") != "window":
        return
    t0 = time.time()
    state = {}

    def later(dt):
        if time.time() - t0 < 2.0:          # エディタの画面ができてから開く
            return
        unreal.unregister_slate_post_tick_callback(state["h"])
        try:
            show_window()
        except Exception as e:
            core.log("ストックウィンドウを開けません: %s" % e)
    state["h"] = unreal.register_slate_post_tick_callback(later)


# --------------------------------------------------------------------------------------
# 起動（メインメニューに「Stock USD」を追加）
# --------------------------------------------------------------------------------------
def startup():
    try:
        menus = unreal.ToolMenus.get()
        main = menus.find_menu("LevelEditor.MainMenu")
        sub = main.add_sub_menu("StockPasteUSD", "", "StockUSD", "Stock USD")
        items = [("Library…", "import stock_paste_usd.host_unreal as h; h.show_window()"),
                 ("Stock Selection", "import stock_paste_usd.core as c; c.stock_copy()"),
                 ("Paste Latest", "import stock_paste_usd.core as c; c.paste_latest()")]
        if not usd_importer_enabled():
            items.append(("Enable USD Importer (Auto Restart)", "import stock_paste_usd.host_unreal as h; h.ensure_usd_importer()"))
        for i, (lab, code) in enumerate(items):
            e = unreal.ToolMenuEntry(name="StockUSD_%d" % i, type=unreal.MultiBlockType.MENU_ENTRY)
            e.set_label(lab)
            e.set_string_command(unreal.ToolMenuStringCommandType.PYTHON, "", code)
            sub.add_menu_entry("StockUSD", e)
        menus.refresh_all_widgets()
    except Exception as e:
        unreal.log_warning("[StockPasteUSD] メニューを作れません: %s" % e)
    core.init(__import__(__name__, fromlist=["x"]))
    try:
        _resume_after_restart()
    except Exception as e:
        unreal.log_warning("[StockPasteUSD] 再起動のあとの処理に失敗: %s" % e)
