# -*- coding: utf-8 -*-
"""
焼き込んだリグのコントローラー（Maya の NURBS カーブ）を、貼る側のボーンに付けるための共通の計算。

ストックの controls.json（rigbake が書く）:
  controls: [{name, joint（スケルトンのジョイントのパス）, color, curves: [{degree, periodic, knots, cvs, poly}]}]
    点はスケルトンの空間・バインドの姿勢（ステージの単位）
  space.bind: {ジョイントのパス: バインドの行列（16 個, 行ベクトル式）}

貼る側は、読み込んだボーンの静止（バインド）位置と space.bind の位置の対応から、ストックの空間 → 貼る側の空間の
アフィン変換を最小二乗で求める（軸の入れ替え・単位・読み込み側の回転をまとめて吸収する）。
pxr も numpy も使わない（3ds Max・Unreal でも動くように）。
"""
import json
import math
import os
import re

from . import core


def load(stock):
    p = os.path.join(stock.path, core.CONTROLS_FILE)
    if not os.path.isfile(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except Exception as e:
        core.log("controls.json を読めません: %s" % e)
        return None
    if not d.get("controls") or not (d.get("space") or {}).get("bind"):
        return None
    return d


def key(name):
    """名前の比べ方（読み込み側が : を _ にする・大文字小文字・_2 などの付け足しの違いを吸収）"""
    n = str(name).rsplit("/", 1)[-1].split(":")[-1]
    return re.sub(r"[^0-9a-z]", "", n.lower())


def bind_positions(data):
    """{key(ジョイント): (x, y, z)}（ストックのスケルトンの空間）"""
    out = {}
    for j, m in data["space"]["bind"].items():
        out.setdefault(key(j), (m[12], m[13], m[14]))
    return out


def _solve(A, b):
    """小さい連立一次方程式（ガウスの消去法・部分ピボット）。解けなければ None"""
    n = len(A)
    M = [list(A[i]) + [b[i]] for i in range(n)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        if abs(M[p][c]) < 1e-12:
            return None
        M[c], M[p] = M[p], M[c]
        for r in range(n):
            if r != c:
                f = M[r][c] / M[c][c]
                for k in range(c, n + 1):
                    M[r][k] -= f * M[c][k]
    return [M[i][n] / M[i][i] for i in range(n)]


def fit(src, dst, mirror=False):
    """src[i] → dst[i] の変換。戻り値 (apply(p), 最大誤差, 使った点の数)。点が足りなければ None。
    このツールの読み込みの違いは、軸の入れ替え・反転・単位（一様なスケール）・移動なので、まずその形（48 通り）で合わせる
    （ジョイントが 1 つの平面に並ぶリグでも解ける）。合わなければ一般のアフィン変換（最小二乗）"""
    if len(src) < 2:
        return None
    size = max(max(abs(v) for v in d) for d in dst) or 1.0
    best = _fit_axes(src, dst, mirror)
    # 合わない点（名前が同じ別のボーン・バインドの取れないボーン）が混ざっていれば、外してもう一度（2 回まで）
    for _ in range(2):
        if best is None or best[1] <= 1e-4 * size or len(src) < 8:
            break
        f0 = best[0]
        e = [max(abs(a - b) for a, b in zip(f0(s), d)) for s, d in zip(src, dst)]
        lim = sorted(e)[len(e) // 2] * 10 + 1e-6 * size
        keep = [i for i, v in enumerate(e) if v <= lim]
        if len(keep) == len(src) or len(keep) < max(4, len(src) // 2):
            break
        src, dst = [src[i] for i in keep], [dst[i] for i in keep]
        best = _fit_axes(src, dst, mirror)
    if best is not None and best[1] <= 1e-4 * size:
        return best
    aff = _fit_affine(src, dst) if len(src) >= 4 else None
    if aff is not None and (best is None or aff[1] < best[1]):
        return aff
    return best


def _perm_det(perm, sg):
    d = sg[0] * sg[1] * sg[2]
    inv = sum(1 for i in range(3) for j in range(i + 1, 3) if perm[i] > perm[j])
    return d * (-1 if inv % 2 else 1)


def _fit_axes(src, dst, mirror=False):
    """mirror=False: 鏡に映した対応（行列式 -1）は、ほかより明らかに合うときだけ選ぶ。
    ジョイントが 1 つの平面に並ぶと、その面の表裏が区別できず、鏡像も同じ誤差になるため。
    右手系どうし（USD → Maya・Blender・3ds Max）は鏡像にならない。左手系（Unreal）は mirror=True"""
    import itertools
    n = len(src)
    cs = [sum(p[k] for p in src) / n for k in range(3)]
    cd = [sum(p[k] for p in dst) / n for k in range(3)]
    S = [[p[k] - cs[k] for k in range(3)] for p in src]
    D = [[p[k] - cd[k] for k in range(3)] for p in dst]
    ss = sum(v * v for p in S for v in p)
    if ss < 1e-20:
        return None
    best = None
    for perm in itertools.permutations(range(3)):
        for sg in itertools.product((1.0, -1.0), repeat=3):
            # dst_k = s * sg_k * src_perm_k + t_k
            num = sum(sg[k] * s_[perm[k]] * d_[k] for s_, d_ in zip(S, D) for k in range(3))
            sc = num / ss
            if sc <= 0:
                continue
            e = max(abs(sc * sg[k] * s_[perm[k]] - d_[k]) for s_, d_ in zip(S, D) for k in range(3))
            # 好ましくない向き（鏡像かどうか）は、少し大きい誤差として比べる（同じ誤差なら好ましいほう）
            pref = (_perm_det(perm, sg) < 0) == bool(mirror)
            ek = e if pref else e * 1.5 + 1e-9 * (1.0 + sc * ss ** 0.5)
            if best is None or ek < best[4]:
                best = (e, perm, sg, sc, ek)
    if best is None:
        return None
    e, perm, sg, sc, _ = best
    t = [cd[k] - sc * sg[k] * cs[perm[k]] for k in range(3)]

    def apply(p):
        return tuple(sc * sg[k] * p[perm[k]] + t[k] for k in range(3))

    return apply, e, n


def _fit_affine(src, dst):
    # dst_k = a_k · (x, y, z, 1)  を k = 0..2 ごとに解く（正規方程式）
    ATA = [[0.0] * 4 for _ in range(4)]
    ATb = [[0.0] * 4 for _ in range(3)]
    for s, d in zip(src, dst):
        v = (s[0], s[1], s[2], 1.0)
        for i in range(4):
            for j in range(4):
                ATA[i][j] += v[i] * v[j]
            for k in range(3):
                ATb[k][i] += v[i] * d[k]
    rows = []
    for k in range(3):
        r = _solve(ATA, ATb[k])
        if r is None:
            return None
        rows.append(r)

    def apply(p):
        return tuple(rows[k][0] * p[0] + rows[k][1] * p[1] + rows[k][2] * p[2] + rows[k][3] for k in range(3))

    err = max(max(abs(a - b) for a, b in zip(apply(s), d)) for s, d in zip(src, dst))
    return apply, err, len(src)


def space_map(data, host_rest, mirror=False):
    """host_rest: {ボーンの名前: 静止（バインド）のワールド位置（貼る側の空間）}。mirror: 貼る側が左手系（Unreal）。
    戻り値 (apply, 最大誤差, 点の数) または None"""
    bp = bind_positions(data)
    src, dst = [], []
    for n, p in host_rest.items():
        q = bp.get(key(n))
        if q is not None:
            src.append(q)
            dst.append(tuple(p))
    return fit(src, dst, mirror)


def bone_for(ctrl, names):
    """コントローラーの joint（パス）に対応する、貼る側のボーンの名前（names の中から）"""
    k = key(ctrl["joint"])
    for n in names:
        if key(n) == k:
            return n
    return None


def _eig3(A, iters=50):
    """対称 3x3 の固有値・固有ベクトル（ヤコビ法）。戻り値 [(値, ベクトル)] を値の大きい順"""
    a = [list(r) for r in A]
    v = [[1.0 if i == j else 0.0 for j in range(3)] for i in range(3)]
    for _ in range(iters):
        p, q = max(((i, j) for i in range(3) for j in range(i + 1, 3)), key=lambda ij: abs(a[ij[0]][ij[1]]))
        if abs(a[p][q]) < 1e-15:
            break
        th = 0.5 * math.atan2(2 * a[p][q], a[q][q] - a[p][p])
        c, s = math.cos(th), math.sin(th)
        for k in range(3):
            akp, akq = a[k][p], a[k][q]
            a[k][p], a[k][q] = c * akp - s * akq, s * akp + c * akq
        for k in range(3):
            apk, aqk = a[p][k], a[q][k]
            a[p][k], a[q][k] = c * apk - s * aqk, s * apk + c * aqk
        for k in range(3):
            vkp, vkq = v[k][p], v[k][q]
            v[k][p], v[k][q] = c * vkp - s * vkq, s * vkp + c * vkq
    out = [(a[i][i], [v[0][i], v[1][i], v[2][i]]) for i in range(3)]
    return sorted(out, key=lambda x: -x[0])


def _cross(a, b):
    return [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]]


def _unit(a):
    n = sum(x * x for x in a) ** 0.5 or 1.0
    return [x / n for x in a]


def fit_shape(pts):
    """決まった形（Unreal の Control Rig のシェイプライブラリ）でカーブを近似する。
    戻り値 {"kind": "circle" | "square" | "box", "center", "x", "y", "z"（単位ベクトル・右手の組）, "half": (x, y, z の半分の大きさ)}
    平らな形は x・y の面に置く（ライブラリの平らな形は XY 面。2026-12-17 Unreal 5.7 の実物のバウンディングボックスで確認）"""
    n = len(pts)
    if n < 3:
        return None
    c = [sum(p[k] for p in pts) / n for k in range(3)]
    d = [[p[k] - c[k] for k in range(3)] for p in pts]
    cov = [[sum(q[i] * q[j] for q in d) / n for j in range(3)] for i in range(3)]
    (l0, e0), (l1, e1), (l2, e2) = _eig3(cov)
    if l0 <= 1e-20:
        return None
    x = _unit(e0)
    z = _unit(_cross(x, e1))
    y = _cross(z, x)
    flat = l2 <= (0.12 ** 2) * l0
    if not flat:
        # 立体（箱・球など）: 主軸の向きの箱
        half = tuple(max(abs(sum(a * b for a, b in zip(q, ax))) for q in d) for ax in (x, y, z))
        return {"kind": "box", "center": c, "x": x, "y": y, "z": z, "half": half}
    u = [(sum(a * b for a, b in zip(q, x)), sum(a * b for a, b in zip(q, y))) for q in d]
    r = [math.hypot(a, b) for a, b in u]
    rmean, rmax, rmin = sum(r) / n, max(r), min(r)
    if rmax - rmin <= 0.15 * rmean:
        return {"kind": "circle", "center": c, "x": x, "y": y, "z": z, "half": (rmean, rmean, 0.0)}
    if 1.25 <= rmax / max(rmin, 1e-12) <= 1.6:
        # 四角: いちばん遠い点（角）の向きから 45 度戻した向きを x にする（ライブラリの四角の角は (±50, ±50)）
        i = r.index(rmax)
        ang = math.atan2(u[i][1], u[i][0]) - math.pi / 4
        ca, sa = math.cos(ang), math.sin(ang)
        x2 = [ca * x[k] + sa * y[k] for k in range(3)]
        y2 = _cross(z, x2)
        h = rmax / math.sqrt(2.0)
        return {"kind": "square", "center": c, "x": x2, "y": y2, "z": z, "half": (h, h, 0.0)}
    # そのほかの平らな形（矢印・星など）: 囲む円
    return {"kind": "circle", "center": c, "x": x, "y": y, "z": z, "half": (rmax, rmax, 0.0)}


def color(ctrl, default=(0.2, 0.6, 1.0)):
    c = ctrl.get("color")
    return tuple(c) if c and len(c) == 3 else default
