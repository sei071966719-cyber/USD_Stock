# -*- coding: utf-8 -*-
"""
3D トラッキング（カメラ・ロケーター）の受け渡し。DCC に依存しない部分（pxr と標準ライブラリだけ）。

  read_track(usd_path)      ストックの USD からカメラ・ロケーターを各フレームの値として読む
  nuke_specs(track, ...)    Nuke の Camera / Axis に入れる値（ノブ名: 値 / キー）を作る（host_nuke が使う）
  nuke_project(...)         Nuke 側の値から 2D 位置を求める（確認用。Nuke のカメラと同じ式）

行列は USD と同じ「行ベクトル」形式（p' = p M、移動は 4 行目）の 4x4 リスト。
USD のカメラのレンズ（焦点距離・アパーチャ・オフセット）は仕様どおり「シーン単位の 1/10」:
  mm = 値 × metersPerUnit × 100   （cm のステージなら mm と同じ数値）
"""
from __future__ import annotations

import math

ORDERS = ("XYZ", "XZY", "YXZ", "YZX", "ZXY", "ZYX")
DEFAULT_ORDER = "ZXY"           # Nuke のカメラ・Axis の既定
LOCATOR_ATTR = "stockPaste:locator"
FIT_ATTR = "stockPaste:filmFit"
RES_ATTR = "stockPaste:resolution"
PA_ATTR = "stockPaste:pixelAspect"
FITS = ("fill", "horizontal", "vertical", "overscan")


# --------------------------------------------------------------------------------------
# 行列（行ベクトル形式）
# --------------------------------------------------------------------------------------
def identity():
    return [[1.0 if i == j else 0.0 for j in range(4)] for i in range(4)]


def mul(a, b):
    n = len(a)
    return [[sum(a[i][k] * b[k][j] for k in range(n)) for j in range(n)] for i in range(n)]


def inverse(m):
    """4x4 の逆行列（ガウス・ジョルダン）"""
    a = [list(map(float, r)) + [1.0 if i == j else 0.0 for j in range(4)] for i, r in enumerate(m)]
    for c in range(4):
        p = max(range(c, 4), key=lambda r: abs(a[r][c]))
        if abs(a[p][c]) < 1e-300:
            raise ValueError("特異行列")
        a[c], a[p] = a[p], a[c]
        d = a[c][c]
        a[c] = [v / d for v in a[c]]
        for r in range(4):
            if r != c and a[r][c] != 0.0:
                f = a[r][c]
                a[r] = [x - f * y for x, y in zip(a[r], a[c])]
    return [r[4:] for r in a]


def _rot1(axis, deg):
    """1 軸の回転（行ベクトル形式の 3x3）"""
    r = math.radians(deg)
    c, s = math.cos(r), math.sin(r)
    if axis == 0:
        return [[1, 0, 0], [0, c, s], [0, -s, c]]
    if axis == 1:
        return [[c, 0, -s], [0, 1, 0], [s, 0, c]]
    return [[c, s, 0], [-s, c, 0], [0, 0, 1]]


def rot3(deg, order):
    """オイラー角（度、X/Y/Z の順に並べた値）→ 3x3（行ベクトル形式）。order は「先に回す軸」から書く（Maya・Nuke・USD と同じ）。
    例: ZXY = Z → X → Y の順に回す"""
    m = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
    for ch in order:
        a = "XYZ".index(ch)
        m = mul(m, _rot1(a, deg[a]))
    return m


def compose(t, r, s, order):
    """SRT（スケール → 回転 → 移動）の 4x4。Nuke の xform_order SRT・USD の translate/rotate/scale と同じ"""
    R = rot3(r, order)
    m = [[R[i][j] * s[i] for j in range(3)] + [0.0] for i in range(3)]
    m.append([float(t[0]), float(t[1]), float(t[2]), 1.0])
    return m


def _euler_raw(R, order):
    """3x3（行ベクトル形式）→ オイラー角（ラジアン、order の並び: 1 番目に回す軸の角度, 2 番目, 3 番目）。
    Shoemake の方法（固定軸・先に回す軸から）"""
    M = [[R[j][i] for j in range(3)] for i in range(3)]       # 列ベクトル形式に
    i, j, k = ("XYZ".index(order[0]), "XYZ".index(order[1]), "XYZ".index(order[2]))
    odd = (j - i) % 3 != 1
    cy = math.hypot(M[i][i], M[j][i])
    if cy > 1e-12:
        a = math.atan2(M[k][j], M[k][k])
        b = math.atan2(-M[k][i], cy)
        c = math.atan2(M[j][i], M[i][i])
    else:
        a = math.atan2(-M[j][k], M[j][j])
        b = math.atan2(-M[k][i], cy)
        c = 0.0
    if odd:
        a, b, c = -a, -b, -c
    return a, b, c


def euler(R, order, prev=None):
    """3x3（行ベクトル形式）→ 度（X, Y, Z の並び）。prev があれば、それに一番近い同じ向きの解（360 度の巻き・反転解）を選ぶ"""
    a, b, c = (math.degrees(v) for v in _euler_raw(R, order))
    cands = [(a, b, c), (a + 180.0, 180.0 - b, c + 180.0)]

    def to_xyz(v):
        out = [0.0, 0.0, 0.0]
        for n, ch in enumerate(order):
            out["XYZ".index(ch)] = v[n]
        return out

    if prev is None:
        return to_xyz(cands[0])
    best, bd = None, None
    for cand in cands:
        xyz = to_xyz(cand)
        xyz = [v + 360.0 * round((p - v) / 360.0) for v, p in zip(xyz, prev)]
        d = sum((v - p) ** 2 for v, p in zip(xyz, prev))
        if bd is None or d < bd - 1e-9:
            best, bd = xyz, d
    return best


def decompose(m, order, prev=None):
    """4x4（行ベクトル形式、シアーなし）→ (移動, 回転[度], スケール)"""
    t = [float(m[3][0]), float(m[3][1]), float(m[3][2])]
    rows = [[float(m[i][j]) for j in range(3)] for i in range(3)]
    s = [math.sqrt(sum(v * v for v in r)) for r in rows]
    det = (rows[0][0] * (rows[1][1] * rows[2][2] - rows[1][2] * rows[2][1])
           - rows[0][1] * (rows[1][0] * rows[2][2] - rows[1][2] * rows[2][0])
           + rows[0][2] * (rows[1][0] * rows[2][1] - rows[1][1] * rows[2][0]))
    if det < 0:
        s[0] = -s[0]
    R = [[rows[i][j] / s[i] if s[i] else 0.0 for j in range(3)] for i in range(3)]
    return t, euler(R, order, prev), s


def rot_angle(R1, R2):
    """2 つの回転（3x3 / 4x4 の左上）の差の角度（度）"""
    tr = sum(R1[i][k] * R2[i][k] for i in range(3) for k in range(3))   # trace(R1^T R2)
    return math.degrees(math.acos(max(-1.0, min(1.0, (tr - 1.0) / 2.0))))


def normalized_rot(m):
    rows = [[float(m[i][j]) for j in range(3)] for i in range(3)]
    out = []
    for r in rows:
        n = math.sqrt(sum(v * v for v in r)) or 1.0
        out.append([v / n for v in r])
    return out


# --------------------------------------------------------------------------------------
# フィルムフィット
# --------------------------------------------------------------------------------------
def fit_scale(fit, hap, vap, res=None, pa=1.0):
    """Maya のフィルムフィットを、横のアパーチャ基準（Nuke の考え方）の倍率にする。
    1 = 横のアパーチャが画面の幅にぴったり。>1 = 画面の方が広く写る（Nuke の win_scale と同じ向き）"""
    if not res or not hap or not vap:
        return 1.0
    W, H = float(res[0]), float(res[1])
    A = W * float(pa or 1.0) / H              # 画像の縦横比
    F = float(hap) / float(vap)               # フィルムの縦横比
    vert = A / F                              # 縦フィット（縦のアパーチャが画面の高さにぴったり）のときの倍率
    if fit == "vertical":
        return vert
    if fit == "fill":
        return 1.0 if A >= F else vert
    if fit == "overscan":
        return vert if A >= F else 1.0
    return 1.0


# --------------------------------------------------------------------------------------
# USD から読む
# --------------------------------------------------------------------------------------
def _rot_order_of(xf):
    """xformOp の回転の種類から回転の順番を取る（無ければ None）"""
    try:
        for op in xf.GetOrderedXformOps():
            parts = str(op.GetOpName()).split(":")         # xformOp:rotateZXY[:接尾辞]
            if len(parts) > 1 and parts[1].startswith("rotate") and parts[1][6:] in ORDERS:
                return parts[1][6:]
    except Exception:
        pass
    return None


def _m44(gm):
    return [[float(gm[i][j]) for j in range(4)] for i in range(4)]


def _is_locator(prim, UsdGeom):
    a = prim.GetAttribute(LOCATOR_ATTR)
    if a and a.HasAuthoredValue():
        return bool(a.Get())
    # ほかのツールのストック: 子の無い（空の）Xform をロケーターとみなす（Blender のエンプティなど）
    return prim.GetTypeName() == "Xform" and not any(c.IsA(UsdGeom.Imageable) for c in prim.GetChildren())


def stage_counts(stage):
    """(カメラの数, ロケーターの数)。ストックの meta 用（印の付いたロケーターだけ数える）"""
    from pxr import UsdGeom
    nc = nl = 0
    for p in stage.Traverse():
        if p.IsA(UsdGeom.Camera):
            nc += 1
        else:
            a = p.GetAttribute(LOCATOR_ATTR)
            if a and a.HasAuthoredValue() and a.Get():
                nl += 1
    return nc, nl


def read_track(usd_path, include_plain_xforms=True):
    """
    戻り値: {"mpu", "up", "tcps", "fps", "times": [タイムコード], "has_geometry",
             "cameras": [{"name", "path", "order", "fit", "res", "pa", "animated",
                          "samples": [{"t", "world", "focal", "hap", "vap", "hoff", "voff", "near", "far"}]}],
             "locators": [{"name", "path", "order", "animated", "samples": [{"t", "world"}]}]}
    レンズの値は mm、near / far はステージの単位。静止しているものは samples が 1 個（t = None）
    """
    from pxr import Usd, UsdGeom

    stage = Usd.Stage.Open(usd_path)
    mpu = UsdGeom.GetStageMetersPerUnit(stage) or 0.01
    lens = mpu * 100.0
    tcps = stage.GetTimeCodesPerSecond() or 24.0
    # framesPerSecond を書かないツール（Blender など。timeCodesPerSecond だけ）では既定の 24 が返るので、そのときは tcps
    rl = stage.GetRootLayer()
    fps = (stage.GetFramesPerSecond() if rl.HasFramesPerSecond() else tcps) or tcps
    if stage.HasAuthoredTimeCodeRange() and stage.GetEndTimeCode() > stage.GetStartTimeCode():
        t0, t1 = stage.GetStartTimeCode(), stage.GetEndTimeCode()
        times = [float(t) for t in range(int(math.floor(t0)), int(math.ceil(t1)) + 1)]
    else:
        times = []
    out = {"mpu": mpu, "up": UsdGeom.GetStageUpAxis(stage), "tcps": tcps, "fps": fps, "times": times,
           "cameras": [], "locators": [], "has_geometry": False}

    def varying(prim):
        p = prim
        while p and not p.IsPseudoRoot():
            if p.IsA(UsdGeom.Xformable) and UsdGeom.Xformable(p).TransformMightBeTimeVarying():
                return True
            if p.IsA(UsdGeom.Xformable) and UsdGeom.Xformable(p).GetResetXformStack():
                break
            p = p.GetParent()
        return False

    def tc(t):
        return Usd.TimeCode.Default() if t is None else Usd.TimeCode(t)

    for prim in stage.Traverse():
        if prim.IsA(UsdGeom.Gprim):
            out["has_geometry"] = True
            continue
        if prim.IsA(UsdGeom.Camera):
            cam = UsdGeom.Camera(prim)
            attrs = [cam.GetFocalLengthAttr(), cam.GetHorizontalApertureAttr(), cam.GetVerticalApertureAttr(),
                     cam.GetHorizontalApertureOffsetAttr(), cam.GetVerticalApertureOffsetAttr(),
                     cam.GetClippingRangeAttr()]
            anim = bool(times) and (varying(prim) or any(a.ValueMightBeTimeVarying() for a in attrs if a))
            fit = prim.GetAttribute(FIT_ATTR)
            res = prim.GetAttribute(RES_ATTR)
            pa = prim.GetAttribute(PA_ATTR)
            pj = cam.GetProjectionAttr().Get()
            C = {"name": prim.GetName(), "path": str(prim.GetPath()),
                 # 正投影なら hap / vap は見える範囲の幅・高さ（ワールドの mm）
                 "ortho": str(pj) == "orthographic",
                 "order": _rot_order_of(UsdGeom.Xformable(prim)) or DEFAULT_ORDER,
                 "fit": str(fit.Get()) if fit and fit.HasAuthoredValue() else None,
                 "res": [int(v) for v in res.Get()] if res and res.HasAuthoredValue() else None,
                 "pa": float(pa.Get()) if pa and pa.HasAuthoredValue() else 1.0,
                 "animated": anim, "samples": []}
            for t in (times if anim else [None]):
                T = tc(t)
                cr = attrs[5].Get(T)
                C["samples"].append({
                    "t": t, "world": _m44(UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(T)),
                    "focal": float(attrs[0].Get(T)) * lens, "hap": float(attrs[1].Get(T)) * lens,
                    "vap": float(attrs[2].Get(T)) * lens, "hoff": float(attrs[3].Get(T) or 0.0) * lens,
                    "voff": float(attrs[4].Get(T) or 0.0) * lens,
                    "near": float(cr[0]) if cr is not None else 0.1, "far": float(cr[1]) if cr is not None else 10000.0})
            out["cameras"].append(C)
            continue
        if prim.IsA(UsdGeom.Xformable) and (include_plain_xforms or prim.HasAttribute(LOCATOR_ATTR)) \
                and _is_locator(prim, UsdGeom):
            anim = bool(times) and varying(prim)
            L = {"name": prim.GetName(), "path": str(prim.GetPath()),
                 "order": _rot_order_of(UsdGeom.Xformable(prim)) or DEFAULT_ORDER, "animated": anim, "samples": []}
            for t in (times if anim else [None]):
                L["samples"].append({"t": t, "world": _m44(UsdGeom.Xformable(prim).ComputeLocalToWorldTransform(tc(t)))})
            out["locators"].append(L)
    return out


# --------------------------------------------------------------------------------------
# Nuke の値
# --------------------------------------------------------------------------------------
def _close(a, b, eps=1e-9):
    if isinstance(a, (list, tuple)):
        return all(_close(x, y, eps) for x, y in zip(a, b))
    return abs(a - b) <= eps * max(1.0, abs(a), abs(b))


def frame_mapper(track, nuke_fps=None, mode="frame"):
    """USD のタイムコード → Nuke のフレーム番号。
    frame: フレーム番号をそのまま合わせる（実写の素材と 1 対 1。既定）
    time : 秒で合わせる（fps が違うと、キーが小数のフレームに来る）"""
    tcps = float(track.get("tcps") or 24.0)
    fps = float(track.get("fps") or tcps)
    if mode == "time" and nuke_fps:
        return lambda t: t / tcps * float(nuke_fps)
    return lambda t: t * fps / tcps


def camera_values(sample, order, fit=None, res=None, pa=1.0, prev=None):
    """カメラの 1 サンプル → Nuke のノブの値"""
    t, r, s = decompose(sample["world"], order, prev)
    hap, vap = sample["hap"], sample["vap"]
    k = fit_scale(fit, hap, vap, res, pa)
    return {"translate": t, "rotate": r, "scaling": s, "focal": sample["focal"], "haperture": hap, "vaperture": vap,
            "win_translate": [2.0 * sample["hoff"] / hap, 2.0 * sample["voff"] / hap] if hap else [0.0, 0.0],
            "win_scale": [k, k], "near": sample["near"], "far": sample["far"]}


def axis_values(sample, order, prev=None):
    t, r, s = decompose(sample["world"], order, prev)
    return {"translate": t, "rotate": r, "scaling": s}


def _spec(kind, name, path, order, per_frame, frames):
    """per_frame: [{ノブ: 値}]。全フレームで同じ値のノブは static、変わるものは anim（[(フレーム, 値)]）に入れる"""
    static, anim = {}, {}
    for key in per_frame[0]:
        vals = [v[key] for v in per_frame]
        if frames is None or all(_close(vals[0], v) for v in vals[1:]):
            static[key] = vals[0]
        else:
            anim[key] = list(zip(frames, vals))
    static["rot_order"] = order
    static["xform_order"] = "SRT"
    return {"kind": kind, "name": name, "path": path, "static": static, "anim": anim}


def nuke_specs(track, nuke_fps=None, frame_mode="frame"):
    """read_track の結果 → [{"kind": "camera"|"axis", "name", "path", "static": {ノブ: 値}, "anim": {ノブ: [(フレーム, 値)]}}]"""
    fmap = frame_mapper(track, nuke_fps, frame_mode)
    out = []
    for C in track["cameras"]:
        prev, vals = None, []
        for smp in C["samples"]:
            v = camera_values(smp, C["order"], C.get("fit"), C.get("res"), C.get("pa", 1.0), prev)
            prev = v["rotate"]
            vals.append(v)
        frames = [fmap(s["t"]) for s in C["samples"]] if C["animated"] else None
        sp = _spec("camera", C["name"], C["path"], C["order"], vals, frames)
        sp["fit"], sp["res"], sp["pa"] = C.get("fit"), C.get("res"), C.get("pa", 1.0)
        out.append(sp)
    for L in track["locators"]:
        prev, vals = None, []
        for smp in L["samples"]:
            v = axis_values(smp, L["order"], prev)
            prev = v["rotate"]
            vals.append(v)
        frames = [fmap(s["t"]) for s in L["samples"]] if L["animated"] else None
        out.append(_spec("axis", L["name"], L["path"], L["order"], vals, frames))
    return out


def _num(v):
    v = float(v)
    if v == int(v) and abs(v) < 1e15:
        return "%d" % int(v)
    return repr(v)


def curve_script(keys):
    """[(フレーム, 値 or [値...])] → knob.fromScript() に渡す文字列（チャンネルごとの {curve x1 v x2 v ...}）"""
    n = len(keys[0][1]) if isinstance(keys[0][1], (list, tuple)) else 0
    chans = range(n) if n else [None]
    parts = []
    for c in chans:
        body = " ".join("x%s %s" % (_num(f), _num(v if c is None else v[c])) for f, v in keys)
        parts.append("{curve %s}" % body)
    return " ".join(parts)


def parse_curve_script(text):
    """curve_script の逆（確認用）: → [[(フレーム, 値)] × チャンネル]"""
    import re
    out = []
    for body in re.findall(r"\{curve ([^}]*)\}", text):
        toks, keys, f = body.split(), [], None
        for tok in toks:
            if tok.startswith("x"):
                f = float(tok[1:])
            else:
                keys.append((f, float(tok)))
                f = f + 1 if f is not None else None
        out.append(keys)
    return out


def spec_at(spec, frame):
    """spec の、あるフレームでの値（キーのあるフレームだけ。確認用）"""
    v = dict(spec["static"])
    for k, keys in spec["anim"].items():
        for f, val in keys:
            if abs(f - frame) < 1e-6:
                v[k] = val
                break
    return v


def nuke_project(cam, point, res, pa=1.0):
    """Nuke の Camera のノブの値（spec_at の結果）で、ワールドの点を画面のピクセル位置（左下が原点）にする。
    Nuke のカメラの式: 横のアパーチャ基準 x = focal·X/(-Z) / (haperture/2)、y も同じ倍率。
    ウィンドウ: x' = (x - win_translate.x) / win_scale.x（y も同様）。画面: px = (x'+1)·W/2、py = H/2 + y'·W·pixel aspect/2"""
    M = compose(cam["translate"], cam["rotate"], cam.get("scaling", (1, 1, 1)), cam["rot_order"])
    Mi = inverse(M)
    p = [float(point[0]), float(point[1]), float(point[2]), 1.0]
    q = [sum(p[k] * Mi[k][j] for k in range(4)) for j in range(4)]
    if q[2] >= 0:
        return None                           # カメラの後ろ
    half = cam["haperture"] / 2.0
    x = cam["focal"] * q[0] / (-q[2]) / half
    y = cam["focal"] * q[1] / (-q[2]) / half
    wt, ws = cam.get("win_translate", (0, 0)), cam.get("win_scale", (1, 1))
    x = (x - wt[0]) / ws[0]
    y = (y - wt[1]) / ws[1]
    W, H = float(res[0]), float(res[1])
    return [(x + 1.0) * W / 2.0, H / 2.0 + y * W * float(pa or 1.0) / 2.0]


# --------------------------------------------------------------------------------------
# DCC → USD（カメラ・ロケーターを、ツールの値から USD に書く。Blender / 3ds Max / Nuke で共通）
# --------------------------------------------------------------------------------------
def usd_project(smp, point, res, pa=1.0):
    """USD のカメラ（read_track のサンプル。レンズは mm、横のアパーチャを画面の幅に合わせる＝横フィット）で、
    ワールドの点を画面のピクセル位置（左下が原点）にする（確認用）"""
    Mi = inverse(smp["world"])
    p = [float(point[0]), float(point[1]), float(point[2]), 1.0]
    q = [sum(p[k] * Mi[k][j] for k in range(4)) for j in range(4)]
    if q[2] >= 0:
        return None
    u = smp["focal"] * q[0] / (-q[2])
    v = smp["focal"] * q[1] / (-q[2])
    W, H = float(res[0]), float(res[1])
    sx = (u - smp["hoff"]) / smp["hap"]                     # -0.5〜0.5
    sy = (v - smp["voff"]) / smp["hap"] * (W * float(pa or 1.0)) / H
    return [(sx + 0.5) * W, (sy + 0.5) * H]


def film_from_nuke(focal, hap, wt, ws, res, pa=1.0):
    """Nuke の Camera のレンズ（focal・haperture・win_translate・win_scale）と画像のサイズ →
    USD のレンズ（mm）: focal, 横のアパーチャ, 縦のアパーチャ, 横のオフセット, 縦のオフセット。
    アパーチャは画像の範囲そのもの（横・縦とも画面にぴったり）にする。
    Nuke: x' = (focal·X/(-Z)/(hap/2) − wt.x) / ws.x が画面の −1〜1。y' も同じ倍率で、画面の縦は ±H/(W·pa)
    （Nuke 17.1 の Reconcile3D で確認済み）。win_scale の横と縦が違うもの（縦横で違う倍率）は USD・ほかのツールの
    カメラでは表せないので、横の倍率に合わせる（呼ぶ側で知らせる）"""
    W, H = float(res[0]), float(res[1])
    A = W * float(pa or 1.0) / H
    hap_u = float(ws[0]) * hap
    vap_u = hap_u / A
    return float(focal), hap_u, vap_u, float(wt[0]) * hap / 2.0, float(wt[1]) * hap / 2.0


def film_from_blender(lens, sensor_w, sensor_h, fit, shift_x, shift_y, res, pa=1.0):
    """Blender のカメラ（sensor_fit・シフト）→ USD のレンズ（mm）。アパーチャは画像の範囲そのもの。
    Blender: fit が AUTO なら画像の長い方に sensor_width を合わせる。シフトは「合わせた方のセンサーの大きさ」が単位"""
    W, H = float(res[0]) * float(pa or 1.0), float(res[1])
    if fit == "VERTICAL":
        horiz, size = False, float(sensor_h)
    elif fit == "HORIZONTAL":
        horiz, size = True, float(sensor_w)
    else:
        horiz, size = W >= H, float(sensor_w)
    if horiz:
        hap, vap = size, size * H / W
    else:
        hap, vap = size * W / H, size
    return float(lens), hap, vap, float(shift_x) * size, float(shift_y) * size


def blender_film(focal, hap, vap, hoff, voff, res, pa=1.0):
    """USD のレンズ（mm）→ Blender のカメラ: sensor_fit は HORIZONTAL（横のアパーチャを画面の幅に合わせる。
    Nuke・Maya の考え方と同じ）。戻り値 (lens, sensor_width, sensor_height, shift_x, shift_y)"""
    return float(focal), float(hap), float(vap), float(hoff) / float(hap), float(voff) / float(hap)


def max_film(focal, hap, hoff, voff):
    """USD のレンズ（mm）→ 3ds Max の物理カメラ: (焦点距離, フィルムの幅, 横シフト %, 縦シフト %)。
    Max のシフトは「レンズを動かす量」をフィルムの幅に対する % で表すので、USD のオフセットと符号が逆"""
    return float(focal), float(hap), -100.0 * float(hoff) / float(hap), -100.0 * float(voff) / float(hap)


def film_from_max(focal, film_w, hshift, vshift, res, pa=1.0):
    """3ds Max の物理カメラ（または標準カメラの FOV から求めた焦点距離とレンダリングのアパーチャ幅）→ USD のレンズ（mm）"""
    W, H = float(res[0]) * float(pa or 1.0), float(res[1])
    hap = float(film_w)
    return float(focal), hap, hap * H / W, -float(hshift) / 100.0 * hap, -float(vshift) / 100.0 * hap


_UP_CONV = {
    # 行ベクトル形式で p' = p C（Z-up のワールド → Y-up のワールド: (x, y, z) → (x, z, −y)）
    ("Z", "Y"): [[1.0, 0.0, 0.0, 0.0], [0.0, 0.0, -1.0, 0.0], [0.0, 1.0, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]],
    ("Y", "Z"): [[1.0, 0.0, 0.0, 0.0], [0.0, 0.0, 1.0, 0.0], [0.0, -1.0, 0.0, 0.0], [0.0, 0.0, 0.0, 1.0]],
}


def _valid_names(name):
    from pxr import Tf
    out = {name, Tf.MakeValidIdentifier(name)}
    try:
        from . import usdkit
        out.add(usdkit.u_encode(name))
    except Exception:
        pass
    return out


def find_prim(stage, chain):
    """ツールのオブジェクトの親からの名前の並び（[一番上, ..., 自分]）→ USD のプリム。末尾から一番よく合うもの"""
    cands = [_valid_names(n) for n in chain]
    best, score = None, 0
    for p in stage.TraverseAll():
        if p.GetName() not in cands[-1]:
            continue
        segs = str(p.GetPath()).strip("/").split("/")
        s = 0
        for a, b in zip(reversed(segs), reversed(cands)):
            if a not in b:
                break
            s += 1
        if s > score:
            best, score = p, s
    return best


def write_track(path, items, src_up=None, frames=None, fps=None, create=None):
    """
    ツールから取ったカメラ・ロケーターを USD に書く（Maya 以外の共通。Maya は host_maya._write_track）。
      items: [{"kind": "camera" | "locator", "chain": [親..., 自分の名前], "order": "XYZ" など,
               "samples": [{"t": フレーム or None, "world": 4x4（行ベクトル形式、メートル、src_up のワールド）,
                            カメラは "focal", "hap", "vap", "hoff", "voff"（mm）, "near", "far"（メートル）}],
               "res": [W, H], "pa": ピクセル比}]
      src_up: ツールのワールドの上の軸（ステージと違えば変換する）
      create: (up, mpu) を渡すと、新しいステージを作る（Nuke のカメラだけのストックなど）
    値はワールドのまま（親があれば !resetXformStack!）。見つからないものはルートに新しく作る。
    戻り値: 書いたプリムのパスのリスト
    """
    from pxr import Gf, Sdf, Usd, UsdGeom

    if create:
        stage = Usd.Stage.CreateNew(path)
        UsdGeom.SetStageUpAxis(stage, create[0])
        UsdGeom.SetStageMetersPerUnit(stage, float(create[1]))
    else:
        stage = Usd.Stage.Open(path)
    layer = stage.GetRootLayer()
    mpu = UsdGeom.GetStageMetersPerUnit(stage) or 0.01
    up = UsdGeom.GetStageUpAxis(stage)
    conv = _UP_CONV.get((src_up, up)) if src_up and src_up != up else None
    lens = 1.0 / (mpu * 100.0)                       # mm → シーン単位の 1/10
    written = []
    for it in items:
        prim = find_prim(stage, it["chain"]) if not create else None
        if prim is None:
            from pxr import Tf
            base = "/" + Tf.MakeValidIdentifier(it["chain"][-1] or "track")
            pth, i = base, 1
            while stage.GetPrimAtPath(pth):
                pth, i = "%s_%d" % (base, i), i + 1
            prim = stage.DefinePrim(pth, "Camera" if it["kind"] == "camera" else "Xform")
        if it["kind"] == "camera" and prim.GetTypeName() != "Camera":
            prim.SetTypeName("Camera")
        order = it.get("order") or DEFAULT_ORDER
        if order not in ORDERS:
            order = DEFAULT_ORDER
        vals, prev = [], None
        smps = it["samples"]
        if len(smps) > 1 and all(_close(s["world"], smps[0]["world"], 1e-12) for s in smps[1:]):
            smps = [dict(smps[0], t=None)]          # 動かない: 移動・回転は 1 つの値
        for smp in smps:
            M = [list(map(float, r)) for r in smp["world"]]
            if conv:
                M = mul(M, conv)
            for j in range(3):
                M[3][j] /= mpu
            tr, r, s = decompose(M, order, prev)
            prev = r
            vals.append((smp.get("t"), tr, r, s))
        xf = UsdGeom.Xformable(prim)
        for prop in list(prim.GetPropertyNames()):
            if prop.startswith("xformOp:"):
                prim.RemoveProperty(prop)
        xf.ClearXformOpOrder()
        t_op = xf.AddTranslateOp(UsdGeom.XformOp.PrecisionDouble)
        r_op = getattr(xf, "AddRotate%sOp" % order)(UsdGeom.XformOp.PrecisionDouble)
        s_op = None
        if any(abs(v - 1.0) > 1e-9 for _, _, _, s in vals for v in s):
            s_op = xf.AddScaleOp(UsdGeom.XformOp.PrecisionDouble)
        if not prim.GetParent().IsPseudoRoot():
            xf.SetResetXformStack(True)
        for t, tr, r, s in vals:
            T = Usd.TimeCode.Default() if t is None else Usd.TimeCode(t)
            t_op.Set(Gf.Vec3d(*tr), T)
            r_op.Set(Gf.Vec3d(*r), T)
            if s_op:
                s_op.Set(Gf.Vec3d(*s), T)
        if it["kind"] == "camera":
            cam = UsdGeom.Camera(prim)
            A = {"f": cam.CreateFocalLengthAttr(), "ha": cam.CreateHorizontalApertureAttr(),
                 "va": cam.CreateVerticalApertureAttr(), "ho": cam.CreateHorizontalApertureOffsetAttr(),
                 "vo": cam.CreateVerticalApertureOffsetAttr(), "cr": cam.CreateClippingRangeAttr()}
            for a in A.values():
                a.Clear()
            # 正投影: hap / vap は「見える範囲の幅・高さ（ワールドの mm）」。USD の正投影は見える幅 = アパーチャ × 0.1 シーン単位
            # （Gf.Camera.APERTURE_UNIT = 0.1。2026-12-17 pxr で実測: アパーチャ 260 → 幅 26）なので、透視と同じ変換で書ける
            cam.CreateProjectionAttr().Set(UsdGeom.Tokens.orthographic if it.get("ortho") else UsdGeom.Tokens.perspective)
            static = len(it["samples"]) == 1 or all(
                all(abs(smp[k] - it["samples"][0][k]) <= 1e-9 * max(1.0, abs(smp[k]))
                    for k in ("focal", "hap", "vap", "hoff", "voff", "near", "far")) for smp in it["samples"])
            for smp in (it["samples"][:1] if static else it["samples"]):
                T = Usd.TimeCode.Default() if (static or smp.get("t") is None) else Usd.TimeCode(smp["t"])
                A["f"].Set(smp["focal"] * lens, T)
                A["ha"].Set(smp["hap"] * lens, T)
                A["va"].Set(smp["vap"] * lens, T)
                A["ho"].Set(smp["hoff"] * lens, T)
                A["vo"].Set(smp["voff"] * lens, T)
                A["cr"].Set(Gf.Vec2f(smp["near"] / mpu, smp["far"] / mpu), T)
            T_ = Sdf.ValueTypeNames
            prim.CreateAttribute(FIT_ATTR, T_.Token, custom=True).Set("horizontal")
            if it.get("res"):
                prim.CreateAttribute(RES_ATTR, T_.Int2, custom=True).Set(Gf.Vec2i(int(it["res"][0]), int(it["res"][1])))
                prim.CreateAttribute(PA_ATTR, T_.Float, custom=True).Set(float(it.get("pa") or 1.0))
        else:
            prim.CreateAttribute(LOCATOR_ATTR, Sdf.ValueTypeNames.Bool, custom=True).Set(True)
        written.append(str(prim.GetPath()))
    if frames and not (layer.HasStartTimeCode() and layer.HasEndTimeCode()):
        layer.startTimeCode, layer.endTimeCode = float(frames[0]), float(frames[-1])
        if fps:
            layer.timeCodesPerSecond = layer.framesPerSecond = float(fps)
    if fps and not layer.HasFramesPerSecond():
        # tcps だけのファイル（Blender の書き出し）: キーはフレーム番号のままなので fps は tcps と同じ
        layer.framesPerSecond = float(layer.timeCodesPerSecond if layer.HasTimeCodesPerSecond() else fps)
    if create and written:
        stage.SetDefaultPrim(stage.GetPrimAtPath(written[0]))
    layer.Save()
    return written
