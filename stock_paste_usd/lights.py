# -*- coding: utf-8 -*-
"""
ライトの受け渡し（DCC に依存しない部分）。

ストックの USD には UsdLux で書く（USD を直接読むツールにも分かるように）:
  * 面光源（RectLight / DiskLight / CylinderLight）・球（SphereLight の半径あり）・メッシュ（MeshLightAPI）・Dome:
      normalize = false、intensity * 2^exposure = 放射輝度 L（表面の明るさ。レンダラーの画像の値と同じ単位）
  * 点・スポット・IES（SphereLight treatAsPoint・半径 0）:
      normalize = true（UsdLux の仕様: 表面積 4πr² で割る → 放射強度 J = intensity * 2^exposure / 4、ステージの単位）
  * 平行光源（DistantLight）: normalize = true、intensity * 2^exposure = 照度 E（光に垂直な面の）
  * スポット: ShapingAPI の cone:angle（半角・度）・cone:softness（0〜1）
  * IES: ShapingAPI の ies:file。強さは「ファイルの最大のカンデラ = 1」に直した形に掛ける（stockPaste:iesPeak に最大値）
  * UsdLux に無いもの: stockPaste:cameraVisible / twoSided / sun / meshVisible、元のノードの全設定 stockPaste:native（JSON）

この中の物理量（ツールの間の共通の単位）:
  L  放射輝度（画像の値。1 = 白い面が 1 の明るさに見える）
  J  放射強度（L × 面積 m²。点光源から d m の照度 E = J / d²）
  E  照度（画像の値 × π。白い拡散面の画素値 = E / π）
測光の単位（cd / lm / lux / nit）とは 683 lm/W で換算する（V-Ray の「Luminance」・Arnold の IES と同じ考え方）。

各レンダラーの定義（_test/lights の実測とドキュメント。README の表と同じ）:
  Arnold:  面光源 normalize オフ L = I·2^e、オン L = I·2^e / 面積（シーン単位²）。点・スポット（normalize オン）J = I·2^e（シーン単位）。
           平行光源 E = I·2^e。skydome L = I·2^e。IES（photometric_light）J = I·2^e · 最大cd / 683（シーン単位）
  Cycles:  点・スポット J = P / 4π（W・m）。面光源 L = P / (π·面積 m²)。Sun E = 強さ。World・発光 L = 強さ
  V-Ray:   Default(image) = L。Luminance = L × 683。Radiance(W/m²/sr) = L。Radiant power(W) = L·π·面積（両面は ×2）。
           Luminous power(lm) = その × 683。VRaySun: E ≈ 1000 W/m² × 強さの倍率（ドキュメントの「太陽の照度は約 1000 W/m²」）
"""
from __future__ import annotations

import json
import math
import os
import re

K_LM = 683.0                    # lm / W（555 nm）
SUN_E = 1000.0                  # V-Ray Sun / 3ds Max Sun Positioner の倍率 1 の照度（画像の値 × π）

NATIVE_ATTR = "stockPaste:native"
CAMERA_ATTR = "stockPaste:cameraVisible"
TWO_SIDED_ATTR = "stockPaste:twoSided"
SUN_ATTR = "stockPaste:sun"
KIND_ATTR = "stockPaste:lightKind"
IES_PEAK_ATTR = "stockPaste:iesPeak"
MESH_VISIBLE_ATTR = "stockPaste:meshVisible"
SOURCE_ATTR = "stockPaste:lightSource"

TYPES = ("rect", "disk", "sphere", "cylinder", "distant", "dome", "mesh")
_USD_TYPE = {"rect": "RectLight", "disk": "DiskLight", "sphere": "SphereLight", "cylinder": "CylinderLight",
             "distant": "DistantLight", "dome": "DomeLight"}
_FROM_USD = {v: k for k, v in _USD_TYPE.items()}


def new_spec(name, chain, type_, **kw):
    """ホストが作るライトの共通の形（ストックの側）。長さはメートル、行列は行ベクトル形式・メートル・ツールのワールドの軸"""
    s = {"name": name, "chain": list(chain), "type": type_, "point": False, "spot": None, "ies": None, "sun": False,
         "width": 1.0, "height": 1.0, "radius": 0.5, "length": 1.0, "angle": 0.53,
         "color": [1.0, 1.0, 1.0], "temperature": None, "exposure": 0.0, "q": 1.0,
         "shadow": True, "camera": True, "two_sided": False, "diffuse": 1.0, "specular": 1.0,
         "texture": None, "mesh_chain": None, "mesh_visible": True,
         "samples": [], "native": None, "source": ""}
    s.update(kw)
    return s


def quantity_name(spec):
    """そのライトの強さが何の量か: 'L' / 'J' / 'E'"""
    if spec["type"] == "distant":
        return "E"
    if spec["type"] == "sphere" and (spec.get("point") or not spec.get("radius")):
        return "J"
    return "L"


# --------------------------------------------------------------------------------------
# 形・面積
# --------------------------------------------------------------------------------------
def area_m2(l):
    """面積（m²）。l は read_lights の結果か new_spec（長さはメートル）"""
    t = l["type"]
    if t == "rect":
        return float(l["width"]) * float(l["height"])
    if t == "disk":
        return math.pi * float(l["radius"]) ** 2
    if t == "sphere":
        return 4.0 * math.pi * float(l["radius"]) ** 2
    if t == "cylinder":
        return 2.0 * math.pi * float(l["radius"]) * float(l["length"])
    return 0.0


def j_of(l, q=None):
    """点光源として見たときの放射強度 J（W/sr 相当・メートル）。球は L·πr²"""
    q = l["q"] if q is None else q
    if quantity_name(l) == "J":
        return q
    if l["type"] == "sphere":
        return q * math.pi * float(l["radius"]) ** 2
    return q * area_m2(l)


# --------------------------------------------------------------------------------------
# IES
# --------------------------------------------------------------------------------------
_IES_CACHE = {}


def ies_peak(path):
    """IES ファイルの最大のカンデラ（倍率込み）。読めなければ None"""
    if not path or not os.path.isfile(path):
        return None
    key = (os.path.normcase(os.path.abspath(path)), os.path.getmtime(path))
    if key in _IES_CACHE:
        return _IES_CACHE[key]
    try:
        with open(path, "r", encoding="latin-1", errors="ignore") as f:
            text = f.read()
        i = text.upper().find("TILT=")
        if i < 0:
            return None
        rest = text[i:].split("\n", 1)
        tilt, body = rest[0], rest[1] if len(rest) > 1 else ""
        nums = [float(x) for x in re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", body)]
        if tilt.strip().upper().endswith("INCLUDE"):
            # TILT の表: 幾何 1 個、数 n、角度 n、倍率 n
            n = int(nums[1])
            nums = nums[2 + 2 * n:]
        mult = nums[2]
        nv, nh = int(nums[3]), int(nums[4])
        ballast = nums[10] if len(nums) > 10 else 1.0
        vals = nums[13 + nv + nh: 13 + nv + nh + nv * nh]
        peak = max(vals) * mult * (ballast or 1.0) if vals else None
    except Exception:
        peak = None
    _IES_CACHE[key] = peak
    return peak


# --------------------------------------------------------------------------------------
# 色温度
# --------------------------------------------------------------------------------------
def blackbody_rgb(kelvin):
    """色温度 → 線形 Rec.709 の RGB（明るさ 1 に正規化）。pxr があれば UsdLux と同じ値"""
    try:
        from pxr import UsdLux
        v = UsdLux.BlackbodyTemperatureAsRgb(float(kelvin))
        return [float(v[0]), float(v[1]), float(v[2])]
    except Exception:
        pass
    # 予備: プランクの式を CIE 1931 の近似（Wyman ほか）で積分
    t = max(1000.0, min(40000.0, float(kelvin)))
    X = Y = Z = 0.0
    for nm in range(380, 781, 5):
        lam = nm * 1e-9
        b = 1.0 / (lam ** 5 * (math.exp(1.4388e-2 / (lam * t)) - 1.0))
        x_ = (1.056 * _g(nm, 599.8, 37.9, 31.0) + 0.362 * _g(nm, 442.0, 16.0, 26.7) - 0.065 * _g(nm, 501.1, 20.4, 26.2))
        y_ = 0.821 * _g(nm, 568.8, 46.9, 40.5) + 0.286 * _g(nm, 530.9, 16.3, 31.1)
        z_ = 1.217 * _g(nm, 437.0, 11.8, 36.0) + 0.681 * _g(nm, 459.0, 26.0, 13.8)
        X += b * x_; Y += b * y_; Z += b * z_
    r = 3.2406 * X - 1.5372 * Y - 0.4986 * Z
    g = -0.9689 * X + 1.8758 * Y + 0.0415 * Z
    bl = 0.0557 * X - 0.2040 * Y + 1.0570 * Z
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * bl
    return [max(0.0, c / lum) for c in (r, g, bl)] if lum > 0 else [1.0, 1.0, 1.0]


def _g(x, mu, s1, s2):
    return math.exp(-0.5 * ((x - mu) / (s1 if x < mu else s2)) ** 2)


def arnold_temp_factor(kelvin):
    """Arnold の色温度は「一番大きいチャンネル = 1」にそろえた色（実測: 5500K → (1, 0.852, 0.755)）、UsdLux（と Blender）は
    「輝度 = 1」にそろえた色。Arnold の強さ × この値 = UsdLux の強さ（色温度を使うライトだけ）"""
    if not kelvin:
        return 1.0
    b = blackbody_rgb(kelvin)
    m = max(b)
    return 1.0 / m if m > 0 else 1.0


def final_color(l, color=None):
    """色 × 色温度（色温度を持たない読み込み側用）"""
    c = list(color or l["color"])
    if l.get("temperature"):
        b = blackbody_rgb(l["temperature"])
        c = [c[i] * b[i] for i in range(3)]
    return c


# --------------------------------------------------------------------------------------
# スポット: 各ツールの角度 ↔ UsdLux（cone:angle = 外側の半角、softness = ぼかしの割合）
# --------------------------------------------------------------------------------------
def spot_from_maya(cone_angle, penumbra):
    """Maya: coneAngle（全角）・penumbraAngle（度。+ は外へ、- は内へ広がる）"""
    half = cone_angle / 2.0
    outer = half + max(0.0, penumbra)
    inner = half + min(0.0, penumbra)
    return {"angle": outer, "softness": max(0.0, min(1.0, (outer - inner) / outer)) if outer > 0 else 0.0}


def spot_to_maya(spot):
    outer = float(spot["angle"])
    inner = outer * (1.0 - float(spot.get("softness") or 0.0))
    return {"coneAngle": 2.0 * inner, "penumbraAngle": outer - inner}


def spot_inner_outer(spot):
    """(内側の半角, 外側の半角)（度）"""
    outer = float(spot["angle"])
    return outer * (1.0 - float(spot.get("softness") or 0.0)), outer


def spot_to_blender(spot):
    """Blender: spot_size（全角・ラジアン）と spot_blend。Cycles の blend は cos の空間の割合
    （cosθ が cos(外) から cos(外) + (1 - cos(外))·blend まで smoothstep で上がる。intern/cycles/kernel/light/spot.h）"""
    inner, outer = spot_inner_outer(spot)
    co, ci = math.cos(math.radians(outer)), math.cos(math.radians(inner))
    blend = (ci - co) / (1.0 - co) if co < 1.0 else 0.0
    return math.radians(2.0 * outer), max(0.0, min(1.0, blend))


def spot_from_blender(spot_size, spot_blend):
    outer = math.degrees(float(spot_size)) / 2.0
    co = math.cos(math.radians(outer))
    ci = min(1.0, co + (1.0 - co) * float(spot_blend))
    inner = math.degrees(math.acos(ci))
    return {"angle": outer, "softness": max(0.0, min(1.0, (outer - inner) / outer)) if outer > 0 else 0.0}


# --------------------------------------------------------------------------------------
# レンダラーごとの値（貼る側）。l は read_lights の結果（長さ・面積はメートル）
# --------------------------------------------------------------------------------------
def _ex(l):
    return 2.0 ** float(l.get("exposure") or 0.0)


def arnold_values(l, mpu, q=None):
    """Arnold のライト（Maya の aiAreaLight など・3ds Max の Arnold_Light）: {'intensity','exposure','normalize'}
    mpu: Arnold が使う長さの単位（Maya は内部単位の cm = 0.01、3ds Max はシステム単位）"""
    q = l["q"] if q is None else q
    e = float(l.get("exposure") or 0.0)
    k = 2.0 ** e
    t = l["type"]
    if t == "distant":
        return {"intensity": q / k, "exposure": e, "normalize": True}
    if l.get("ies"):
        peak = l["ies"].get("peak") or K_LM
        return {"intensity": j_of(l, q) / (mpu * mpu) * K_LM / peak / k, "exposure": e, "normalize": True}
    if t == "sphere":
        # 点・スポット・球: normalize オンで J（シーン単位）= intensity·2^e
        return {"intensity": j_of(l, q) / (mpu * mpu) / k, "exposure": e, "normalize": True}
    return {"intensity": q / k, "exposure": e, "normalize": False}


def arnold_to_q(t, intensity, exposure, normalize, mpu, size_area_m2=0.0, radius_m=0.0, ies_peak_cd=None):
    """Arnold の値 → 共通の量（q）。t は共通の種類（'rect' / 'disk' / 'sphere' / 'point' / 'distant' / 'dome' / 'mesh' / 'ies'）"""
    v = float(intensity) * 2.0 ** float(exposure or 0.0)
    if t in ("distant", "dome"):
        return v
    if t == "ies":
        return v * (ies_peak_cd or K_LM) / K_LM * mpu * mpu          # J（メートル）
    if t == "point":
        if normalize:
            return v * mpu * mpu                                      # J
        return 0.0
    if t == "sphere":                                                 # 半径あり → L
        if normalize:
            return v * mpu * mpu / (math.pi * radius_m * radius_m) if radius_m > 0 else 0.0
        return v
    # 面光源・メッシュ: normalize オンは面積（シーン単位²）で割る
    if normalize and size_area_m2 > 0:
        return v / (size_area_m2 / (mpu * mpu))
    return v


def cycles_ies_factor():
    """Cycles の IES テクスチャの出力 = この係数 × カンデラ（実測: Blender 5.x 0.0706、4.x 0.0765）"""
    try:
        import bpy
        return 0.0706 if bpy.app.version[0] >= 5 else 0.0765
    except Exception:
        return 0.0706


def cycles_values(l, q=None):
    """Blender（Cycles / EEVEE）のライト: {'energy'}（W、Sun は W/m²）、Dome・メッシュは {'strength'}"""
    q = l["q"] if q is None else q
    t = l["type"]
    if t == "distant":
        return {"energy": q}
    if t in ("dome", "mesh"):
        return {"strength": q}
    if l.get("ies"):
        peak = l["ies"].get("peak") or K_LM
        return {"energy": 4.0 * math.pi * j_of(l, q) / (cycles_ies_factor() * peak)}
    if t == "sphere":
        return {"energy": 4.0 * math.pi * j_of(l, q)}
    a = area_m2(l)
    return {"energy": math.pi * a * q}             # Blender の面光源は片面だけ（両面のライトも片面の明るさを合わせる）


def cycles_to_q(t, energy, area_m2_=0.0, radius_m=0.0, ies_peak_cd=None, two_sided=False):
    e = float(energy)
    if t in ("distant", "dome", "mesh"):
        return e
    if t == "ies":
        return e / (4.0 * math.pi) * cycles_ies_factor() * (ies_peak_cd or K_LM)
    if t == "point":
        return e / (4.0 * math.pi)
    if t == "sphere":
        return e / (4.0 * math.pi) / (math.pi * radius_m * radius_m) if radius_m > 0 else 0.0
    return e / (math.pi * area_m2_) if area_m2_ > 0 else 0.0


VRAY_UNITS = ("image", "lm", "luminance", "W", "radiance")     # V-Ray の units の番号順（0〜4）


def vray_to_q(units, value, area_m2_, two_sided=False):
    """V-Ray の面光源・球・メッシュ（units の番号）→ L"""
    sides = 2.0 if two_sided else 1.0
    u = VRAY_UNITS[int(units)] if 0 <= int(units) < len(VRAY_UNITS) else "image"
    v = float(value)
    if u in ("image", "radiance"):
        return v
    if u == "luminance":
        return v / K_LM
    if area_m2_ <= 0:
        return 0.0
    if u == "W":
        return v / (math.pi * area_m2_ * sides)
    return v / K_LM / (math.pi * area_m2_ * sides)        # lm


def photometric(l, q=None):
    """測光の値: 点・スポット・IES → cd、面光源 → cd（面に垂直な方向）と nit、平行光源 → lux、Dome → nit"""
    q = l["q"] if q is None else q
    t = l["type"]
    if t == "distant":
        return {"lux": q * K_LM}
    if t in ("dome", "mesh"):
        return {"nit": q * K_LM}
    if quantity_name(l) == "J" or l.get("ies"):
        j = j_of(l, q)
        return {"cd": j * K_LM, "lm": 4.0 * math.pi * j * K_LM}
    a = area_m2(l)
    if t == "sphere":
        j = j_of(l, q)
        return {"cd": j * K_LM, "lm": 4.0 * math.pi * j * K_LM, "nit": q * K_LM}
    # 片面の拡散の面光源: 垂直方向の光度 = L·A、光束 = π·L·A
    return {"cd": q * a * K_LM, "lm": math.pi * q * a * K_LM * (2.0 if l.get("two_sided") else 1.0), "nit": q * K_LM}


def unity_values(l, pipeline, q=None):
    """Unity の Light.intensity。HDRP は物理単位（cd / nit / lux）。Built-in・URP は単位なし
    （URP / Built-in の拡散は albedo · intensity · cosθ / d² で π を含まないので、照度 E のとき intensity = E / π）"""
    q = l["q"] if q is None else q
    p = photometric(l, q)
    t = l["type"]
    if pipeline == "hdrp":
        if t == "distant":
            return {"intensity": p["lux"], "unit": "Lux"}
        if t in ("rect", "disk"):
            return {"intensity": p["nit"], "unit": "Nits"}
        if t == "dome":
            return {"intensity": q * K_LM, "unit": "Nits"}
        return {"intensity": p["cd"], "unit": "Candela"}
    if t == "distant":
        return {"intensity": q / math.pi}
    if t == "dome":
        return {"intensity": q}
    if t in ("rect", "disk"):
        return {"intensity": q}           # Built-in / URP の面光源はベイク専用。表面の明るさ（L）をそのまま
    return {"intensity": j_of(l, q) / math.pi}


def unreal_values(l, q=None):
    """Unreal: 点・スポット・面光源 = cd（Candelas）、平行光源 = lux、SkyLight = Intensity Scale（HDRI の値 × 倍率 = 輝度の比）"""
    q = l["q"] if q is None else q
    p = photometric(l, q)
    t = l["type"]
    if t == "distant":
        return {"intensity": p["lux"]}
    if t == "dome":
        return {"intensity": q}
    return {"intensity": p["cd"]}


# --------------------------------------------------------------------------------------
# USD に書く（ストック）
# --------------------------------------------------------------------------------------
def _orthonormal(M):
    """行ベクトル形式 4x4 のスケールを外す（向きと位置だけ）"""
    rows = [[float(M[i][j]) for j in range(3)] for i in range(3)]
    out = []
    for r in rows:
        n = math.sqrt(sum(v * v for v in r)) or 1.0
        out.append([v / n for v in r] + [0.0])
    out.append([float(M[3][0]), float(M[3][1]), float(M[3][2]), 1.0])
    return out


def _bundle(src, cache_root, stock_dir, used, bundle, search_dirs):
    from . import usdkit
    if not src:
        return None
    if not os.path.isfile(src):
        found = usdkit.relink_texture(src, search_dirs or [])
        if found and os.path.isfile(found):
            src = found
        else:
            return None
    if not bundle:
        return src.replace("\\", "/")
    return usdkit.bundle_texture(src, cache_root, stock_dir, used)


def write_lights(usd_path, specs, cache_root, stock_dir, bundle=True, search_dirs=None, src_up=None, fps=None,
                 out_files=None):
    """
    specs（new_spec の形）を USD に UsdLux として書く。
      * プリム: 書き出したトランスフォーム（同じ名前の並び）があればそれを使う（階層・名前はほかのノードと同じ）。
        無ければ親（あれば）の下、無ければルートに作る
      * 行列: ワールドの値から、USD の親のワールドを割ってローカルにする（スケールは外す。大きさは width / height などで）
      * IES・HDRI・元のノードが使うファイルは texcache に入れる（usdkit.bundle_texture）
    戻り値: {'lights': 個数, 'tex_dirs': set, 'files': 入れたファイルの数, 'missing': [...], 'paths': [プリムのパス]}
    """
    from pxr import Gf, Sdf, Tf, Usd, UsdGeom, UsdLux
    from . import track

    info = {"lights": 0, "tex_dirs": set(), "files": 0, "missing": [], "paths": []}
    if not specs:
        return info
    stage = Usd.Stage.Open(usd_path)
    layer = stage.GetRootLayer()
    mpu = UsdGeom.GetStageMetersPerUnit(stage) or 0.01
    up = UsdGeom.GetStageUpAxis(stage)
    conv = track._UP_CONV.get((src_up, up)) if src_up and src_up != up else None
    # 軸を変えるとき、ライトの向き（ローカルの -Z）を保つ（カメラと同じ: ワールド側だけに掛ける）
    P = conv
    T_ = Sdf.ValueTypeNames
    seen_files = {}

    def file_of(src):
        if src in seen_files:
            return seen_files[src]
        r = _bundle(src, cache_root, stock_dir, info["tex_dirs"], bundle, search_dirs)
        if r is None:
            info["missing"].append(src)
        else:
            info["files"] += 1
        seen_files[src] = r
        return r

    all_times = set()
    for sp in specs:
        try:
            prim = _write_one(stage, sp, mpu, P, file_of, all_times, Gf, Sdf, Tf, Usd, UsdGeom, UsdLux, T_, track)
        except Exception as e:
            import traceback
            print("[StockPasteUSD] ライトを書けません %s: %s\n%s" % (sp.get("name"), e, traceback.format_exc()))
            prim = None
        if prim is not None:
            info["lights"] += 1
            info["paths"].append(str(prim.GetPath()))
    if all_times and not (layer.HasStartTimeCode() and layer.HasEndTimeCode()):
        ts = sorted(all_times)
        layer.startTimeCode, layer.endTimeCode = float(ts[0]), float(ts[-1])
        if fps:
            layer.timeCodesPerSecond = layer.framesPerSecond = float(fps)
    layer.Save()
    return info


def _write_one(stage, sp, mpu, P, file_of, all_times, Gf, Sdf, Tf, Usd, UsdGeom, UsdLux, T_, track):
    t = sp["type"]
    if t == "mesh":
        mp = track.find_prim(stage, sp["mesh_chain"]) if sp.get("mesh_chain") else None
        if mp is None or not mp.IsA(UsdGeom.Mesh):
            # Xform > Mesh のときは子のメッシュ
            if mp is not None:
                kids = [c for c in mp.GetChildren() if c.IsA(UsdGeom.Mesh)]
                mp = kids[0] if len(kids) == 1 else None
        if mp is None:
            print("[StockPasteUSD] メッシュライトのメッシュが USD にありません: %s" % sp.get("name"))
            return None
        UsdLux.MeshLightAPI.Apply(mp)
        prim = mp
        # 元のメッシュが非表示（mtoa の Show Original Mesh オフなど）でも、ライトの形として要るので表示にする
        img = UsdGeom.Imageable(prim)
        if img.GetVisibilityAttr().HasAuthoredValue() and img.GetVisibilityAttr().Get() == UsdGeom.Tokens.invisible:
            img.GetVisibilityAttr().Set(UsdGeom.Tokens.inherited)
        prim.CreateAttribute(MESH_VISIBLE_ATTR, T_.Bool, custom=True).Set(bool(sp.get("mesh_visible", True)))
        light = UsdLux.LightAPI(prim)
    else:
        prim = track.find_prim(stage, sp["chain"]) if sp.get("chain") else None
        if prim is not None and (prim.IsA(UsdGeom.Mesh) or prim.IsA(UsdGeom.Camera)):
            prim = None
        if prim is None:
            parent = None
            if len(sp.get("chain") or []) > 1:
                parent = track.find_prim(stage, sp["chain"][:-1])
            base = Tf.MakeValidIdentifier(sp.get("name") or "light")
            ppath = parent.GetPath() if parent is not None else Sdf.Path.absoluteRootPath
            pth, i = ppath.AppendChild(base), 1
            while stage.GetPrimAtPath(pth):
                pth, i = ppath.AppendChild("%s_%d" % (base, i)), i + 1
            prim = stage.DefinePrim(pth, _USD_TYPE[t])
        else:
            prim.SetTypeName(_USD_TYPE[t])
        _write_xform(stage, prim, sp, mpu, P, all_times, Gf, Usd, UsdGeom, track)
        light = UsdLux.LightAPI(prim)
    # 形
    L_ = 1.0 / mpu
    if t == "rect":
        r = UsdLux.RectLight(prim)
        r.CreateWidthAttr().Set(float(sp["width"]) * L_)
        r.CreateHeightAttr().Set(float(sp["height"]) * L_)
        if sp.get("texture"):
            f = file_of(sp["texture"])
            if f:
                r.CreateTextureFileAttr().Set(Sdf.AssetPath(f))
    elif t == "disk":
        UsdLux.DiskLight(prim).CreateRadiusAttr().Set(float(sp["radius"]) * L_)
    elif t == "cylinder":
        c = UsdLux.CylinderLight(prim)
        c.CreateRadiusAttr().Set(float(sp["radius"]) * L_)
        c.CreateLengthAttr().Set(float(sp["length"]) * L_)
    elif t == "sphere":
        s = UsdLux.SphereLight(prim)
        pt = bool(sp.get("point")) or not sp.get("radius")
        s.CreateRadiusAttr().Set(0.0 if pt else float(sp["radius"]) * L_)
        s.CreateTreatAsPointAttr().Set(pt)
    elif t == "distant":
        UsdLux.DistantLight(prim).CreateAngleAttr().Set(float(sp.get("angle") or 0.0))
    elif t == "dome":
        d = UsdLux.DomeLight(prim)
        if sp.get("texture"):
            f = file_of(sp["texture"])
            if f:
                d.CreateTextureFileAttr().Set(Sdf.AssetPath(f))
        d.CreateTextureFormatAttr().Set(UsdLux.Tokens.latlong)
    # 強さ
    qn = quantity_name(sp)
    e = float(sp.get("exposure") or 0.0)
    k = 2.0 ** e

    def to_intensity(q):
        if qn == "J":
            return 4.0 * q / (mpu * mpu) / k            # 仕様: normalize オンの球 J = I / 4（ステージの単位）
        return q / k

    light.CreateNormalizeAttr().Set(qn in ("J", "E"))
    light.CreateExposureAttr().Set(e)
    ia = light.CreateIntensityAttr()
    ca = light.CreateColorAttr()
    qs = [(s_.get("t"), s_.get("q", sp["q"])) for s_ in sp.get("samples") or []]
    cs = [(s_.get("t"), s_.get("color", sp["color"])) for s_ in sp.get("samples") or []]
    if len(qs) > 1 and any(abs(v - qs[0][1]) > 1e-9 * max(1.0, abs(qs[0][1])) for _, v in qs):
        for tt, v in qs:
            ia.Set(float(to_intensity(v)), Usd.TimeCode(tt) if tt is not None else Usd.TimeCode.Default())
            if tt is not None:
                all_times.add(tt)
    else:
        ia.Set(float(to_intensity(sp["q"])))
    if len(cs) > 1 and any(max(abs(a - b) for a, b in zip(v, cs[0][1])) > 1e-9 for _, v in cs):
        for tt, v in cs:
            ca.Set(Gf.Vec3f(*[float(x) for x in v]), Usd.TimeCode(tt) if tt is not None else Usd.TimeCode.Default())
    else:
        ca.Set(Gf.Vec3f(*[float(x) for x in sp["color"]]))
    if sp.get("temperature"):
        light.CreateEnableColorTemperatureAttr().Set(True)
        light.CreateColorTemperatureAttr().Set(float(sp["temperature"]))
    light.CreateDiffuseAttr().Set(float(sp.get("diffuse", 1.0)))
    light.CreateSpecularAttr().Set(float(sp.get("specular", 1.0)))
    sh = UsdLux.ShadowAPI.Apply(prim)
    sh.CreateShadowEnableAttr().Set(bool(sp.get("shadow", True)))
    if sp.get("spot") or sp.get("ies"):
        shp = UsdLux.ShapingAPI.Apply(prim)
        if sp.get("spot"):
            shp.CreateShapingConeAngleAttr().Set(float(sp["spot"]["angle"]))
            shp.CreateShapingConeSoftnessAttr().Set(float(sp["spot"].get("softness") or 0.0))
            if sp["spot"].get("focus"):
                shp.CreateShapingFocusAttr().Set(float(sp["spot"]["focus"]))
        if sp.get("ies"):
            f = file_of(sp["ies"]["file"])
            if f:
                shp.CreateShapingIesFileAttr().Set(Sdf.AssetPath(f))
            if sp["ies"].get("angle_scale"):
                shp.CreateShapingIesAngleScaleAttr().Set(float(sp["ies"]["angle_scale"]))
            shp.CreateShapingIesNormalizeAttr().Set(False)
            pk = ies_peak(sp["ies"]["file"])
            if pk:
                prim.CreateAttribute(IES_PEAK_ATTR, T_.Float, custom=True).Set(float(pk))
    prim.CreateAttribute(CAMERA_ATTR, T_.Bool, custom=True).Set(bool(sp.get("camera", True)))
    prim.CreateAttribute(TWO_SIDED_ATTR, T_.Bool, custom=True).Set(bool(sp.get("two_sided", False)))
    if sp.get("sun"):
        prim.CreateAttribute(SUN_ATTR, T_.Bool, custom=True).Set(True)
    if sp.get("source"):
        prim.CreateAttribute(SOURCE_ATTR, T_.String, custom=True).Set(str(sp["source"]))
    if sp.get("native"):
        nat = json.loads(json.dumps(sp["native"]))
        for fe in nat.get("files") or []:
            f = file_of(fe.get("path") or "")
            if f:
                fe["bundled"] = f
        prim.CreateAttribute(NATIVE_ATTR, T_.String, custom=True).Set(json.dumps(nat, ensure_ascii=False))
    return prim


def _write_xform(stage, prim, sp, mpu, P, all_times, Gf, Usd, UsdGeom, track):
    """ワールドの行列（メートル）→ 親のワールドを割ったローカルの xformOp:transform"""
    smps = sp.get("samples") or [{"t": None, "world": track.identity()}]
    parent = prim.GetParent()
    pxf = UsdGeom.Xformable(parent) if parent and not parent.IsPseudoRoot() and parent.IsA(UsdGeom.Xformable) else None
    parent_anim = False
    p_ = parent
    while p_ is not None and p_.IsValid() and not p_.IsPseudoRoot():
        if p_.IsA(UsdGeom.Xformable) and UsdGeom.Xformable(p_).GetTimeSamples():
            parent_anim = True
            break
        p_ = p_.GetParent()
    if len(smps) > 1 and not parent_anim and all(_close_m(s["world"], smps[0]["world"]) for s in smps[1:]):
        smps = [dict(smps[0], t=None)]
    xf = UsdGeom.Xformable(prim)
    # 子（ライトの下に入っているもの）の見た目の位置を保つため、今のワールドを覚えておく
    kids = [c for c in prim.GetChildren() if c.IsA(UsdGeom.Xformable)]
    times = [s.get("t") for s in smps]
    if kids:
        tc = sorted(set(xf.GetTimeSamples()) | set(x for x in times if x is not None))
        olds = {tt: xf.ComputeLocalToWorldTransform(Usd.TimeCode(tt) if tt is not None else Usd.TimeCode.Default())
                for tt in (tc or [None])}
    for prop in list(prim.GetPropertyNames()):
        if prop.startswith("xformOp:"):
            prim.RemoveProperty(prop)
    xf.ClearXformOpOrder()
    op = xf.AddTransformOp(UsdGeom.XformOp.PrecisionDouble)
    news = {}
    for s in smps:
        tt = s.get("t")
        M = _orthonormal(s["world"])
        if P:
            # ワールドの軸の入れ替え（向きはローカルのまま）: M' = M · P
            M = track.mul(M, P)
        for j in range(3):
            M[3][j] /= mpu
        W = Gf.Matrix4d(*[v for r in M for v in r])
        T = Usd.TimeCode(tt) if tt is not None else Usd.TimeCode.Default()
        if pxf is not None:
            PW = pxf.ComputeLocalToWorldTransform(T)
            loc = W * PW.GetInverse()
        else:
            loc = W
        op.Set(loc, T)
        news[tt] = W
        if tt is not None:
            all_times.add(tt)
    if kids:
        def new_at(tt):
            if tt in news:
                return news[tt]
            return xf.ComputeLocalToWorldTransform(Usd.TimeCode(tt) if tt is not None else Usd.TimeCode.Default())
        bad = False
        fixes = {}
        for tt, O in olds.items():
            D = O * new_at(tt).GetInverse()
            fixes[tt] = D
            if not Gf.IsClose(D, Gf.Matrix4d(1.0), 1e-6):
                bad = True
        if bad:
            for kid in kids:
                kx = UsdGeom.Xformable(kid)
                if kx.GetResetXformStack():
                    continue
                ops_ = kx.GetOrderedXformOps()
                fop = kx.AddTransformOp(UsdGeom.XformOp.PrecisionDouble, "stockPasteParentFix")
                kx.SetXformOpOrder([fop] + list(ops_), False)
                for tt, D in fixes.items():
                    fop.Set(D, Usd.TimeCode(tt) if tt is not None else Usd.TimeCode.Default())


def _close_m(a, b, eps=1e-10):
    return all(abs(float(a[i][j]) - float(b[i][j])) <= eps * max(1.0, abs(float(b[i][j]))) for i in range(4) for j in range(4))


# --------------------------------------------------------------------------------------
# USD から読む（貼る側。prepare_import の後のファイル = 貼るツールの軸・単位）
# --------------------------------------------------------------------------------------
def is_light(prim):
    try:
        from pxr import UsdLux
        if prim.HasAPI(UsdLux.LightAPI) or prim.HasAPI(UsdLux.MeshLightAPI):
            return True
        return prim.IsA(UsdLux.BoundableLightBase) or prim.IsA(UsdLux.NonboundableLightBase)
    except Exception:
        return prim.GetTypeName() in _FROM_USD


def count_lights(stage):
    return sum(1 for p in stage.TraverseAll() if is_light(p) and p.GetTypeName() not in ("PortalLight", "GeometryLight"))


def _m44(gm):
    return [[float(gm[i][j]) for j in range(4)] for i in range(4)]


def _get(prim, name, default=None, t=None):
    a = prim.GetAttribute(name)
    if not a or not a.HasAuthoredValue() and not a.HasFallbackValue():
        return default
    from pxr import Usd
    if t is None and a.GetNumTimeSamples() > 0:
        t_ = Usd.TimeCode.EarliestTime()      # 時間のサンプルだけのとき、既定の時刻ではフォールバック値が返る
    else:
        t_ = Usd.TimeCode(t) if t is not None else Usd.TimeCode.Default()
    v = a.Get(t_)
    if v is None:
        v = a.Get(Usd.TimeCode.EarliestTime())
    return default if v is None else v


def _resolve(prim, attr_name):
    """アセットのパス → 絶対パス"""
    a = prim.GetAttribute(attr_name)
    if not a or not a.HasAuthoredValue():
        return None
    v = a.Get()
    if v is None:
        return None
    p = getattr(v, "resolvedPath", "") or ""
    if p:
        return os.path.normpath(p)
    raw = getattr(v, "path", "") or str(v)
    if not raw:
        return None
    if os.path.isabs(raw):
        return os.path.normpath(raw)
    for spec in a.GetPropertyStack():
        lp = spec.layer.realPath
        if lp:
            cand = os.path.normpath(os.path.join(os.path.dirname(lp), raw))
            if os.path.exists(cand) or "<UDIM>" in cand:
                return cand
    return raw


def read_lights(usd_path, frames=None):
    """USD のライト → 貼る側の共通の形のリスト（長さ・面積はメートル、行列は行ベクトル形式・ステージの単位）。
      'type','point','spot','ies'{'file','peak','angle_scale'},'sun','width','height','radius','length','angle'（度・全角）,
      'q'（L / J / E。露出込み）,'q_samples'[(t,q)],'color','color_samples','temperature','exposure','shadow','camera',
      'two_sided','diffuse','specular','texture','mesh'（メッシュライトのメッシュのパス）,'mesh_visible',
      'path','name','parent'（親のパス or None）,'local'[(t,4x4)],'world'[(t,4x4)],'mpu','up','native'"""
    from pxr import Usd, UsdGeom, UsdLux
    st = Usd.Stage.Open(usd_path)
    mpu = UsdGeom.GetStageMetersPerUnit(st) or 0.01
    up = UsdGeom.GetStageUpAxis(st)
    out = []
    for prim in st.Traverse():
        if not is_light(prim):
            continue
        tn = prim.GetTypeName()
        is_mesh = prim.IsA(UsdGeom.Mesh)
        if is_mesh:
            t = "mesh"
        elif tn in _FROM_USD:
            t = _FROM_USD[tn]
        else:
            continue
        try:
            out.append(_read_one(st, prim, t, mpu, up, frames, Usd, UsdGeom, UsdLux))
        except Exception as e:
            print("[StockPasteUSD] ライトを読めません %s: %s" % (prim.GetPath(), e))
    return out


def _read_one(st, prim, t, mpu, up, frames, Usd, UsdGeom, UsdLux):
    l = {"type": t, "path": str(prim.GetPath()), "name": prim.GetName(), "mpu": mpu, "up": up,
         "parent": None if prim.GetParent().IsPseudoRoot() else str(prim.GetParent().GetPath())}
    m = float(mpu)
    l["width"] = float(_get(prim, "inputs:width", 1.0)) * m
    l["height"] = float(_get(prim, "inputs:height", 1.0)) * m
    l["radius"] = float(_get(prim, "inputs:radius", 0.5)) * m
    l["length"] = float(_get(prim, "inputs:length", 1.0)) * m
    l["angle"] = float(_get(prim, "inputs:angle", 0.53))
    tap = _get(prim, "treatAsPoint", False)
    l["point"] = t == "sphere" and (bool(tap) or l["radius"] <= 0.0)
    if l["point"]:
        l["radius"] = 0.0
    normalize = bool(_get(prim, "inputs:normalize", False))
    exposure = float(_get(prim, "inputs:exposure", 0.0))
    l["exposure"] = exposure
    l["normalize_src"] = normalize
    ia = prim.GetAttribute("inputs:intensity")
    ts = list(ia.GetTimeSamples()) if ia else []

    def q_of(I):
        v = float(I) * 2.0 ** exposure
        if t == "distant" or t == "dome":
            return v
        if l["point"]:
            # 仕様: normalize オン J = I/4（ステージの単位）。オフは半径 0 で 0 になるが、Maya などの書き出しは
            # 「点光源の intensity = 放射強度」として書くので、その意味で読む
            return (v / 4.0 if normalize else v) * m * m
        if normalize and t != "mesh":
            a = area_m2(l) / (m * m)
            return v / a if a > 0 else v
        return v

    I0 = float(_get(prim, "inputs:intensity", 1.0))
    l["q"] = q_of(I0)
    l["q_samples"] = [(float(tt), q_of(ia.Get(tt))) for tt in ts] if len(ts) > 1 else []
    ca = prim.GetAttribute("inputs:color")
    cts = list(ca.GetTimeSamples()) if ca else []
    c0 = _get(prim, "inputs:color", None)
    l["color"] = [float(x) for x in c0] if c0 is not None else [1.0, 1.0, 1.0]
    l["color_samples"] = [(float(tt), [float(x) for x in ca.Get(tt)]) for tt in cts] if len(cts) > 1 else []
    l["temperature"] = float(_get(prim, "inputs:colorTemperature", 6500.0)) if _get(prim, "inputs:enableColorTemperature", False) else None
    l["diffuse"] = float(_get(prim, "inputs:diffuse", 1.0))
    l["specular"] = float(_get(prim, "inputs:specular", 1.0))
    l["shadow"] = bool(_get(prim, "inputs:shadow:enable", True))
    l["camera"] = bool(_get(prim, CAMERA_ATTR, True))
    l["two_sided"] = bool(_get(prim, TWO_SIDED_ATTR, False))
    l["sun"] = bool(_get(prim, SUN_ATTR, False))
    l["source"] = str(_get(prim, SOURCE_ATTR, "") or "")
    l["mesh_visible"] = bool(_get(prim, MESH_VISIBLE_ATTR, True))
    if prim.HasAttribute("inputs:shaping:cone:angle") and prim.GetAttribute("inputs:shaping:cone:angle").HasAuthoredValue():
        l["spot"] = {"angle": float(_get(prim, "inputs:shaping:cone:angle", 90.0)),
                     "softness": float(_get(prim, "inputs:shaping:cone:softness", 0.0)),
                     "focus": float(_get(prim, "inputs:shaping:focus", 0.0))}
    else:
        l["spot"] = None
    ies = _resolve(prim, "inputs:shaping:ies:file")
    if ies:
        pk = _get(prim, IES_PEAK_ATTR, None)
        l["ies"] = {"file": ies, "peak": float(pk) if pk else ies_peak(ies),
                    "angle_scale": float(_get(prim, "inputs:shaping:ies:angleScale", 0.0))}
        if t == "sphere" and not normalize and not l["point"]:
            pass
    else:
        l["ies"] = None
    l["texture"] = _resolve(prim, "inputs:texture:file")
    l["mesh"] = l["path"] if t == "mesh" else None
    nat = _get(prim, NATIVE_ATTR, None)
    l["native"] = None
    if nat:
        try:
            n = json.loads(nat)
            base = None
            a = prim.GetAttribute(NATIVE_ATTR)
            for spec in a.GetPropertyStack():
                if spec.layer.realPath:
                    base = os.path.dirname(spec.layer.realPath)
            for fe in n.get("files") or []:
                if fe.get("bundled") and base and not os.path.isabs(fe["bundled"]):
                    fe["resolved"] = os.path.normpath(os.path.join(base, fe["bundled"]))
                elif fe.get("bundled"):
                    fe["resolved"] = fe["bundled"]
            l["native"] = n
        except Exception:
            l["native"] = None
    # 行列
    xf = UsdGeom.Xformable(prim)
    xts = list(xf.GetTimeSamples()) if not prim.IsA(UsdGeom.Mesh) else []
    # 親が動くときもワールドは動くので、親の時刻も入れる
    p = prim.GetParent()
    while p and not p.IsPseudoRoot():
        if p.IsA(UsdGeom.Xformable):
            xts += list(UsdGeom.Xformable(p).GetTimeSamples())
        p = p.GetParent()
    xts = sorted(set(xts))
    if frames is not None and len(xts) > 1:
        xts = [x for x in xts if frames[0] - 1e-6 <= x <= frames[1] + 1e-6] or xts
    T = [Usd.TimeCode(x) for x in xts] if len(xts) > 1 else [Usd.TimeCode.Default()]
    l["local"], l["world"] = [], []
    for tc in T:
        tt = None if tc.IsDefault() else float(tc.GetValue())
        l["world"].append((tt, _orthonormal(_m44(xf.ComputeLocalToWorldTransform(tc)))))
        l["local"].append((tt, _orthonormal(_m44(xf.GetLocalTransformation(tc)))))
    return l


def summary(l):
    """確認用の短い説明"""
    qn = "E" if l["type"] == "distant" else ("J" if l.get("point") or l.get("ies") else "L")
    return "%s %s %s=%.6g" % (l["name"], l["type"] + ("(point)" if l.get("point") else "") + ("(spot)" if l.get("spot") else "")
                              + ("(ies)" if l.get("ies") else ""), qn, l["q"])


# --------------------------------------------------------------------------------------
# 貼り付け用のファイルからライトを外す（各ツールの USD 読み込みにライトを作らせない。このツールが作る）
# --------------------------------------------------------------------------------------
def strip_for_import(stage, prims=None):
    """ライトのプリムを無効にする。子があるもの（トランスフォームとして要る）は Xform にして残す。
    メッシュライトは LightAPI を外さず、そのままメッシュとして読ませる。戻り値: 外した数"""
    from pxr import Sdf, UsdGeom
    n = 0
    for prim in list(prims if prims is not None else stage.TraverseAll()):
        if not prim.IsValid() or not is_light(prim) or prim.IsA(UsdGeom.Mesh):
            continue
        if any(True for _ in prim.GetChildren()):
            prim.SetTypeName("Xform")
            for prop in list(prim.GetPropertyNames()):
                if prop.startswith("inputs:") or prop.startswith("light:") or prop.startswith("stockPaste:") \
                        or prop in ("treatAsPoint", "collection:lightLink:includeRoot", "collection:shadowLink:includeRoot"):
                    prim.RemoveProperty(prop)
        else:
            # 無効にするだけでは読む DCC（3ds Max）があるので、型と API も外す（Scope は形として読まれない）
            prim.SetTypeName("Scope")
            try:
                prim.SetMetadata("apiSchemas", Sdf.TokenListOp.CreateExplicit([]))
            except Exception:
                pass
            prim.SetActive(False)
        n += 1
    return n


def strip_file(usd_path):
    """貼り付け用の一時ファイル（ルートレイヤー）でライトを外す"""
    from pxr import Sdf, Usd
    layer = Sdf.Layer.FindOrOpen(usd_path)
    st = Usd.Stage.Open(layer)
    n = strip_for_import(st)
    if n:
        layer.Save()
    return n


def lights_json(usd_path):
    """USD を読めない貼り先（Unity）向け: ライトの一覧（ストックの軸・単位のまま、量は共通の単位）"""
    ls = read_lights(usd_path)
    out = []
    for l in ls:
        d = {k: v for k, v in l.items() if k not in ("native",)}
        d["final_color"] = final_color(l)
        d["photometric"] = photometric(l)
        out.append(d)
    return out
