# -*- coding: utf-8 -*-
"""
Maya: コンストレイン・IK・コントローラーで動くリグを「焼き込んだ 1 つの UsdSkel」として書く。

Maya USD のスケルトンの書き出しは「一番上のジョイントごとに 1 つの Skeleton」を作る。
ジョイントのチェーンがジョイントでないグループの下で分かれているリグ（袖・髪・スカートのチェーンを
グループで整理したもの）では Skeleton がいくつにも分かれ、複数の Skeleton にまたがるメッシュはスキンを書けず
（毎フレームの頂点になる）、コンストレインで動く小物（歯・目）も正しく付いてこない。

ここでは、
  * Maya USD にはメッシュ・マテリアル・UV だけを静止で書かせ（スケルトン・スキンなし）、
  * 評価したジョイントのワールド行列を毎フレーム取り（コンストレイン・IK・ジョイントでない親・スケールの
    グループもすべて入った値）、1 つの Skeleton と SkelAnimation にまとめ、
  * バインドポーズは skinCluster の bindPreMatrix、メッシュはスキン前の形（Orig）、ウェイトは skinCluster から、
    ブレンドシェイプはターゲットの差分と毎フレームのウェイトで書く。
  * スキンのない動くメッシュ（コンストレインで頭に付いた歯など）は、そのメッシュのボーンを足して 1 つのボーンに
    ウェイト 1 で付ける（リジッド）。
  * チェーンが複数あれば共通の親（ジョイントの共通の祖先、なければ原点）をルートのボーンにする。
  * コントローラー・コンストレイン・IK・ジョイントは書かない（メッシュを含まないグループは消す）。

ユーザーのシーンは変えない: 時間を動かして評価するが、最後に元の時間に戻す。その間は Undo の記録を止め、
画面の更新も止める。
"""
from __future__ import annotations

import math
import re
import time

import maya.cmds as cmds
import maya.api.OpenMaya as om
import maya.api.OpenMayaAnim as oma

from . import core

try:
    import numpy as _np
except Exception:          # numpy の無い Maya でも動くように
    _np = None

SKEL_NAME = "Skeleton"
ANIM_NAME = "Animation"
ROOT_NAME = "root"


# --------------------------------------------------------------------------------------
# 小物
# --------------------------------------------------------------------------------------
def _dag(name):
    sel = om.MSelectionList()
    sel.add(name)
    return sel.getDagPath(0)


def _obj(name):
    sel = om.MSelectionList()
    sel.add(name)
    return sel.getDependNode(0)


def _long(n):
    r = cmds.ls(n, long=True)
    return r[0] if r else n


def _is_joint(n):
    try:
        return cmds.nodeType(n) == "joint"
    except Exception:
        return False


def _parent(n):
    return n.rsplit("|", 1)[0] if n.count("|") > 1 else None


def _ancestors_of(n):
    out = []
    p = _parent(n)
    while p:
        out.append(p)
        p = _parent(p)
    return out


def _mm(lst):
    return om.MMatrix([float(v) for v in lst])


def _token(name):
    from pxr import Tf
    return Tf.MakeValidIdentifier(re.sub(r"[^0-9A-Za-z_]", "_", name.split("|")[-1])) or "joint"


def _mesh_shapes(roots):
    out = []
    for r in roots:
        if cmds.objectType(r, isAType="mesh"):
            cand = [r]
        else:
            cand = (cmds.listRelatives(r, shapes=True, fullPath=True, type="mesh", noIntermediate=True) or []) + \
                   (cmds.listRelatives(r, allDescendents=True, fullPath=True, type="mesh", noIntermediate=True) or [])
        for m in cand:
            if m not in out:
                out.append(m)
    return out


def _skin_of(shape):
    """メッシュを直接変形する skinCluster（ブレンドシェイプのターゲットなど、ほかのメッシュの上流のものは除く）"""
    hist = cmds.listHistory(shape, pruneDagObjects=True) or []
    obj = _obj(shape)
    for sc in cmds.ls(hist, type="skinCluster") or []:
        try:
            fn = oma.MFnGeometryFilter(_obj(sc))
            outs = fn.getOutputGeometry()
            if any(outs[i] == obj for i in range(len(outs))):
                return sc
        except Exception:
            continue
    return None


def _deformers_of(shape):
    hist = cmds.listHistory(shape, pruneDagObjects=True) or []
    obj = _obj(shape)
    out = []
    for d in cmds.ls(hist, type="geometryFilter") or []:
        try:
            outs = oma.MFnGeometryFilter(_obj(d)).getOutputGeometry()
            if any(outs[i] == obj for i in range(len(outs))):
                out.append(d)
        except Exception:
            continue
    return out


def _top_joint(j):
    """ジョイントのチェーンの一番上（親がジョイントでなくなるところ）"""
    top = j
    p = _parent(j)
    while p and _is_joint(p):
        top = p
        p = _parent(p)
    return top


# --------------------------------------------------------------------------------------
# 判定
# --------------------------------------------------------------------------------------
def plan(roots, mode="auto"):
    """
    焼き込みで書くかを判定する。書くなら計画（dict）、今までどおり（Maya USD のスケルトン）なら None。
    mode: "auto"（判定）/ "always"（スキンがあれば必ず焼き込む）/ "never"
    焼き込む条件（auto）:
      * スキンのインフルエンスのジョイントのチェーンが 2 つ以上に分かれている（Maya USD は Skeleton が分かれる）
      * インフルエンスにジョイントでないもの（ロケーター・グループ）がある
    """
    if mode == "never":
        return None
    shapes = _mesh_shapes(roots)
    skinned, plain = [], []
    for m in shapes:
        sc = _skin_of(m)
        (skinned if sc else plain).append((m, sc))
    if not skinned:
        return None
    infl = []
    for _, sc in skinned:
        for j in cmds.ls(cmds.skinCluster(sc, q=True, influence=True) or [], long=True):
            if j not in infl:
                infl.append(j)
    tops, nonjoint, skel_roots = [], [], []
    for j in infl:
        if _is_joint(j):
            t = _top_joint(j)
            # Maya USD の Skeleton の単位: 祖先の中で一番上のジョイント（間にグループがあっても同じ Skeleton になる）
            r = next((a for a in reversed(_ancestors_of(j)) if _is_joint(a)), j)
        else:
            t = r = j
            nonjoint.append(j)
        if t not in tops:
            tops.append(t)
        if r not in skel_roots:
            skel_roots.append(r)
    reasons = []
    if len(skel_roots) > 1:
        reasons.append("ジョイントのチェーンが %d 個に分かれている" % len(skel_roots))
    if nonjoint:
        reasons.append("ジョイントでないインフルエンスがある（%s）" % ", ".join(n.split("|")[-1] for n in nonjoint[:3]))
    if mode != "always" and not reasons:
        return None
    if not reasons:
        reasons.append("焼き込みを指定")
    return {"roots": list(roots), "skinned": skinned, "plain": plain, "influences": infl, "tops": tops,
            "reason": "リグを焼き込んで書き出します（%s）: メッシュ %d（スキン %d）・インフルエンス %d"
                      % ("・".join(reasons), len(shapes), len(skinned), len(infl))}


# --------------------------------------------------------------------------------------
# サンプリング（時間を動かして評価。必ず元に戻す）
# --------------------------------------------------------------------------------------
class _TimeGuard(object):
    def __init__(self):
        self.t = None
        self.undo = None
        self.suspend = False

    def __enter__(self):
        self.t = cmds.currentTime(q=True)
        try:
            self.undo = cmds.undoInfo(q=True, state=True)
            if self.undo:
                cmds.undoInfo(stateWithoutFlush=False)      # 時間の変更を Undo に残さない（キューは消さない）
        except Exception:
            self.undo = None
        try:
            if not cmds.about(batch=True):
                cmds.refresh(suspend=True)
                self.suspend = True
        except Exception:
            self.suspend = False
        return self

    def __exit__(self, *a):
        try:
            cmds.currentTime(self.t, edit=True, update=True)
        finally:
            if self.suspend:
                try:
                    cmds.refresh(suspend=False)
                except Exception:
                    pass
            if self.undo:
                try:
                    cmds.undoInfo(stateWithoutFlush=True)
                except Exception:
                    pass
        return False


def _sample(nodes, frames, weight_plugs, point_shapes):
    """frames ごとに nodes のワールド行列（MMatrix）、ブレンドシェイプのウェイト、point_shapes の頂点（オブジェクト空間）"""
    paths = [_dag(n) for n in nodes]
    plugs = []
    for p in weight_plugs:
        sel = om.MSelectionList()
        sel.add(p)
        plugs.append(sel.getPlug(0))
    pfns = [om.MFnMesh(_dag(s)) for s in point_shapes]
    W = [[] for _ in nodes]
    B = [[] for _ in weight_plugs]
    P = [[] for _ in point_shapes]
    for f in frames:
        if f is not None:
            cmds.currentTime(f, edit=True, update=True)
        for i, dp in enumerate(paths):
            W[i].append(dp.inclusiveMatrix())
        for i, pl in enumerate(plugs):
            B[i].append(pl.asDouble())
        for i, fn in enumerate(pfns):
            P[i].append(fn.getPoints(om.MSpace.kObject))
    return W, B, P


def _same(a, b, tol=1e-4):
    scale = 1.0 + abs(a.getElement(3, 0)) + abs(a.getElement(3, 1)) + abs(a.getElement(3, 2))
    return all(abs(a.getElement(i, j) - b.getElement(i, j)) <= tol * (scale if i == 3 else 1.0)
               for i in range(4) for j in range(4))


# --------------------------------------------------------------------------------------
# ブレンドシェイプ
# --------------------------------------------------------------------------------------
_COMP = re.compile(r"\[(\d+)(?::(\d+))?\]")


def _expand_components(comps):
    out = []
    for c in comps or []:
        m = _COMP.search(c)
        if not m:
            continue
        a = int(m.group(1))
        b = int(m.group(2)) if m.group(2) is not None else a
        out.extend(range(a, b + 1))
    return out


def _blendshapes_of(shape, base_pts, deformers):
    """メッシュのブレンドシェイプのターゲット: [(bs, index, 名前, 重みのプラグ, [(頂点, (dx,dy,dz))])]"""
    out = []
    obj = _obj(shape)
    for bs in [d for d in deformers if cmds.nodeType(d) == "blendShape"]:
        try:
            fn = oma.MFnGeometryFilter(_obj(bs))
            gi = fn.indexForOutputShape(obj)
        except Exception:
            continue
        alias = cmds.aliasAttr(bs, q=True) or []
        names = {}
        for k in range(0, len(alias) - 1, 2):
            m = re.match(r"weight\[(\d+)\]", alias[k + 1])
            if m:
                names[int(m.group(1))] = alias[k]
        env = float(cmds.getAttr(bs + ".envelope"))
        for i in cmds.getAttr(bs + ".weight", multiIndices=True) or []:
            grp = "%s.inputTarget[%d].inputTargetGroup[%d]" % (bs, gi, i)
            items = cmds.getAttr(grp + ".inputTargetItem", multiIndices=True) or []
            if 6000 not in items:
                continue
            if len(items) > 1:
                core.log("ブレンドシェイプ %s.%s の中間ターゲットは書き出しません" % (bs, names.get(i, i)))
            it = grp + ".inputTargetItem[6000]"
            deltas = []
            src = cmds.listConnections(it + ".inputGeomTarget", s=True, d=False, shapes=True) or []
            if src and cmds.objectType(src[0], isAType="mesh"):
                tp = om.MFnMesh(_dag(_long(src[0]))).getPoints(om.MSpace.kObject)
                if len(tp) != len(base_pts):
                    core.log("ブレンドシェイプ %s.%s: 頂点数が違うので書き出しません" % (bs, names.get(i, i)))
                    continue
                for v in range(len(tp)):
                    d = tp[v] - base_pts[v]
                    if abs(d.x) > 1e-7 or abs(d.y) > 1e-7 or abs(d.z) > 1e-7:
                        deltas.append((v, (d.x, d.y, d.z)))
            else:
                pts = cmds.getAttr(it + ".inputPointsTarget") or []
                ids = _expand_components(cmds.getAttr(it + ".inputComponentsTarget") or [])
                for v, p in zip(ids, pts):
                    if v < len(base_pts) and (abs(p[0]) > 1e-7 or abs(p[1]) > 1e-7 or abs(p[2]) > 1e-7):
                        deltas.append((v, (p[0], p[1], p[2])))
            if not deltas:
                continue
            out.append((bs, i, names.get(i, "%s_%d" % (bs.split(":")[-1], i)), "%s.weight[%d]" % (bs, i), deltas, env))
    return out


def _orig_shape(shape):
    """スキン・ブレンドシェイプの前の形（Orig）"""
    try:
        r = cmds.deformableShape(shape, originalGeometry=True) or []
        if r and r[0]:
            sel = om.MSelectionList()
            sel.add(r[0])
            try:
                node = sel.getPlug(0).node()
            except Exception:
                node = sel.getDependNode(0)
            if node.hasFn(om.MFn.kMesh):
                return node
    except Exception:
        pass
    for h in cmds.listHistory(shape) or []:
        try:
            if cmds.nodeType(h) == "mesh" and cmds.getAttr(h + ".intermediateObject") \
                    and not cmds.listConnections(h + ".inMesh", s=True, d=False):
                return _obj(_long(h))
        except Exception:
            continue
    return None


# --------------------------------------------------------------------------------------
# 書き出し
# --------------------------------------------------------------------------------------
def write(path, pl, frames, keep_nodes=(), usd_prims_for=None):
    """
    Maya USD が静止で書いた USD（スケルトン・スキンなし）に、焼き込んだ UsdSkel を足す。
    pl: plan() の結果。frames: (開始, 終了) または None（今のフレームだけ）。
    keep_nodes: 消してはいけないノード（カメラ・ロケーター）。usd_prims_for: host_maya._usd_prims_for
    """
    from pxr import Gf, Usd, UsdGeom, UsdSkel, Vt

    t_all = time.time()
    roots = pl["roots"]
    stage = Usd.Stage.Open(path)
    layer = stage.GetRootLayer()
    mpu = UsdGeom.GetStageMetersPerUnit(stage) or 0.01
    k = 0.01 / mpu                                    # Maya の内部単位（cm）→ ステージの単位
    K = om.MMatrix([k, 0, 0, 0, 0, k, 0, 0, 0, 0, k, 0, 0, 0, 0, 1])

    # ---- SkelRoot: 書き出したルート（複数なら Maya USD がまとめた親）
    rp = usd_prims_for(stage, roots)
    top_paths = [p for p in (rp.get(r) for r in roots) if p is not None]
    if not top_paths:
        raise RuntimeError("書き出した USD の中にルートが見つかりません")
    wrapped = len(roots) > 1 or any(cmds.listRelatives(r, shapes=True, type="mesh") for r in roots)
    if wrapped:
        root_prim = stage.GetPrimAtPath(top_paths[0]).GetParent()
    else:
        root_prim = stage.GetPrimAtPath(top_paths[0])
    if root_prim.IsPseudoRoot():
        raise RuntimeError("スケルトンを置く親がありません")
    root_prim.SetTypeName("SkelRoot")

    # ---- メッシュ → プリム
    skinned = [(m, sc) for m, sc in pl["skinned"]]
    plain = [m for m, _ in pl["plain"]]
    cands = []
    for m in [m for m, _ in skinned] + plain:
        cands += [m, m.rsplit("|", 1)[0]]
    mp = usd_prims_for(stage, cands)

    def mesh_prim(shape):
        for n in (shape, shape.rsplit("|", 1)[0]):
            p = mp.get(n)
            if p is not None:
                prim = stage.GetPrimAtPath(p)
                if prim and prim.IsA(UsdGeom.Mesh):
                    return prim
        return None

    # ---- ボーンにするノード
    bones = []                       # Maya のノード（ロングネーム）
    for t in pl["tops"]:
        if t not in bones:
            bones.append(t)
        if _is_joint(t):
            for j in reversed(cmds.listRelatives(t, allDescendents=True, fullPath=True, type="joint") or []):
                if j not in bones:
                    bones.append(j)
    for j in pl["influences"]:
        if j not in bones:
            bones.append(j)

    # スキンのないメッシュ: 動くかを調べるために、変換（とデフォーマーがあれば頂点）をサンプリングする
    plain_xf = []
    for m in plain:
        x = m.rsplit("|", 1)[0]
        if x not in plain_xf:
            plain_xf.append(x)
    deformed_plain = [m for m in plain if _deformers_of(m)]
    skin_xf = [m.rsplit("|", 1)[0] for m, _ in skinned]

    # ブレンドシェイプ（スキンの前）
    infos = {}
    weight_plugs = []
    for m, sc in skinned:
        orig = _orig_shape(m)
        info = {"sc": sc, "orig": orig}
        infos[m] = info
        if orig is None:
            core.log("スキン前の形が見つかりません（今の形で書きます）: %s" % m)
            continue
        fo = om.MFnMesh(orig)
        info["pts"] = fo.getPoints(om.MSpace.kObject)
        dfs = _deformers_of(m)
        others = sorted(set(cmds.nodeType(d) for d in dfs) - {"skinCluster", "blendShape", "tweak"})
        if others:
            core.log("スキン以外の変形（%s）は書き出しません: %s" % (", ".join(others), m.split("|")[-1]))
        try:
            bsl = _blendshapes_of(m, info["pts"], dfs)
        except Exception as e:
            core.log("ブレンドシェイプを読めません %s: %s" % (m, e))
            bsl = []
        info["bs"] = bsl
        for b in bsl:
            if b[3] not in weight_plugs:
                weight_plugs.append(b[3])

    # ---- サンプリング（先頭は今のフレーム = Maya USD が静止で書いた時刻）
    t0 = time.time()
    if frames:
        fl = [float(f) for f in range(int(math.floor(frames[0])), int(math.ceil(frames[1])) + 1)]
    else:
        fl = []
    cur = cmds.currentTime(q=True)
    # ルートのボーンの候補（チェーンの上の祖先）も一緒に取る
    anc_c = []
    for t in pl["tops"] + plain_xf:
        for a in _ancestors_of(t):
            if a not in anc_c:
                anc_c.append(a)
    # コントローラー（NURBS カーブ）: 動かすボーンを決めるために一緒にサンプリングする
    try:
        ctrls = _find_controls(roots)
    except Exception as e:
        core.log("コントローラーを調べられません: %s" % e)
        ctrls = []
    sample_nodes = []
    for n in list(bones) + plain_xf + skin_xf + anc_c + [c for c, _ in ctrls]:
        if n not in sample_nodes:
            sample_nodes.append(n)
    with _TimeGuard():
        W, Bw, P = _sample(sample_nodes, [cur] + fl, weight_plugs, deformed_plain)
    t_sample = time.time() - t0
    Wd = {n: W[i] for i, n in enumerate(sample_nodes)}
    # 行: 0 = 今のフレーム、1.. = fl。書くサンプル（アニメーションなしなら今のフレームだけを既定値として）
    rows = list(range(1, len(fl) + 1)) if fl else [0]
    # 動きなしでも今のフレームに 1 つキーを書く（読み込み側によっては時間のないアニメーションを使わず、
    # バインドの姿勢で表示するため）
    times = fl if fl else [float(cur)]
    T_EXP = 0

    # スキンなしメッシュ → リジッドのボーン。動かないものもボーンにする（動きを書き出すかどうかでボーンの組み立てが
    # 変わらないように。「モーションのみ」のストックを、動きなしで貼ったキャラに名前で付けられる）
    rigid = {}
    for m in plain:
        x = m.rsplit("|", 1)[0]
        if True:
            if x not in bones:
                bones.append(x)
            rigid[m] = x
    # 頂点が動くスキンなしメッシュ（スキン以外の変形）: 頂点を毎フレーム書く
    point_anim = {}
    for i, m in enumerate(deformed_plain):
        ps = [P[i][r] for r in rows]
        if len(ps) > 1 and any(any((a - b).length() > 1e-6 for a, b in zip(ps[0], q)) for q in ps[1:]):
            point_anim[m] = ps

    # ---- スキン（＋スキン前のブレンドシェイプ）で Maya と同じ形になるかを、メッシュごとに確かめる。
    # ならないもの（スキンのあとのデフォーマー・ポストデフォメーションのターゲット・デュアルクォータニオン・
    # スキンのあとで頂点数が変わるもの など）は、そのメッシュだけ毎フレームの頂点で書く
    t0 = time.time()
    all_t = [cur] + fl
    skin_bad = {}
    try:
        check_rows = _check_rows(rows, Bw)
        with _TimeGuard():
            _, _, Pc = _sample([], [all_t[r] for r in check_rows], [], [m for m, _ in skinned])
        wp_index = {p: i for i, p in enumerate(weight_plugs)}
        for k, (m, sc) in enumerate(skinned):
            r_ = _skin_error(m, sc, infos[m], Wd, Bw, wp_index, check_rows, Pc[k])
            if r_ is not None:
                skin_bad[m] = r_
        if skin_bad:
            bad = [m for m, _ in skinned if m in skin_bad]
            with _TimeGuard():
                _, _, Pb = _sample([], [all_t[r] for r in rows], [], bad)
            for m, ps in zip(bad, Pb):
                skin_bad[m] = skin_bad[m] + (ps,)
    except Exception as e:
        core.log("スキンの確認を飛ばしました: %s" % e)
    t_check = time.time() - t0

    # ---- 階層: 親 = 一番近いボーンの祖先。上が複数なら共通の祖先（なければ原点）をルートのボーンにする
    ROOT = "__root__"
    bset = set(bones)
    parent = {b: next((a for a in _ancestors_of(b) if a in bset), None) for b in bones}
    tops = [b for b in bones if parent[b] is None]
    order = list(bones)
    root_label = None
    if len(tops) > 1:
        common = None
        for b in tops:
            anc = _ancestors_of(b)
            common = anc if common is None else [a for a in common if a in anc]
        lca = next((a for a in (common or []) if a in Wd), None)
        if lca:
            Wd[ROOT] = Wd[lca]
            root_label = lca
        else:
            Wd[ROOT] = [om.MMatrix() for _ in W[0]]
        for b in tops:
            parent[b] = ROOT
        parent[ROOT] = None
        order = [ROOT] + order
    depth = {}

    def dep(b):
        if b not in depth:
            depth[b] = 0 if parent[b] is None else dep(parent[b]) + 1
        return depth[b]

    order.sort(key=dep)

    # 名前（Blender のボーン名になる。スケルトン内で一意に）
    names, used = {}, set()
    for b in order:
        n = (_token(root_label) if root_label else ROOT_NAME) if b == ROOT else _token(b)
        base, i = n, 2
        while n in used:
            n = "%s_%d" % (base, i)
            i += 1
        used.add(n)
        names[b] = n

    def jpath(b):
        return names[b] if parent[b] is None else jpath(parent[b]) + "/" + names[b]

    # ---- バインド（ワールド, cm）: インフルエンスは bindPreMatrix、ほかは親のバインドに今の相対の変換を掛ける
    bind = {}
    alias = {}          # (ジョイント, skinCluster) → 別のバインドのボーン（同じジョイントでもバインドの姿勢が違うとき）
    extra = []          # [(名前, ジョイント, バインド)]
    for m, sc in skinned:
        fn = oma.MFnSkinCluster(_obj(sc))
        ip = fn.influenceObjects()
        for i in range(len(ip)):
            j = ip[i].fullPathName()
            idx = fn.indexForInfluenceObject(ip[i])
            bm = _mm(cmds.getAttr("%s.bindPreMatrix[%d]" % (sc, idx))).inverse()
            if j not in bind:
                bind[j] = bm
            elif not _same(bm, bind[j]):
                a = next((nm for nm, jj, bb in extra if jj == j and _same(bb, bm)), None)
                if a is None:
                    a = "%s_bind%d" % (names[j], len(extra) + 2)
                    extra.append((a, j, bm))
                alias[(j, sc)] = a
    for b in order:
        if b in bind:
            continue
        p = parent[b]
        if b in rigid.values() or p is None or p not in bind:
            bind[b] = Wd[b][T_EXP]
        else:
            bind[b] = Wd[b][T_EXP] * Wd[p][T_EXP].inverse() * bind[p]

    # ---- USD に書く
    def gf(M):
        return Gf.Matrix4d(*[M.getElement(i, j) for i in range(4) for j in range(4)])

    # SkelRoot の変換は Maya の値で書き直す（単位が cm でないシーンでは、Maya USD はコンストレインなどで決まる値・
    # 変形したメッシュの頂点をシーンの単位で、ほかを cm で書くことがあり、そのままでは混ざるため）。
    # スケルトンの空間 = ルートのノードのローカル（cm）。ルートのプリムの変換 = ルートのワールド × 単位
    xc0 = UsdGeom.XformCache(Usd.TimeCode.Default())
    Ws_usd = xc0.GetLocalToWorldTransform(root_prim)          # Maya USD が書いたもの（対応の取れないメッシュ用）
    if wrapped:
        Wroot = K
    else:
        Wroot = _dag(roots[0]).inclusiveMatrix() * K
    Wsi = Wroot.inverse()
    Ws = gf(Wroot)
    _set_xform(root_prim, Ws)
    to_skel = lambda M: M * K * Wsi

    skel_name = SKEL_NAME
    i = 2
    while root_prim.GetChild(skel_name):
        skel_name = "%s%d" % (SKEL_NAME, i)
        i += 1
    skel = UsdSkel.Skeleton.Define(stage, root_prim.GetPath().AppendChild(skel_name))
    index = {b: i for i, b in enumerate(order)}
    tokens = [jpath(b) for b in order]
    nodes_of = list(order)
    par_index = [index[parent[b]] if parent[b] is not None else -1 for b in order]
    bind_list = [to_skel(bind[b]) for b in order]
    for a, j, bm in extra:
        index[("alias", a)] = len(tokens)
        tokens.append((jpath(parent[j]) + "/" + a) if parent[j] is not None else a)
        nodes_of.append(j)
        par_index.append(index[parent[j]] if parent[j] is not None else -1)
        bind_list.append(to_skel(bm))
    # バインドの姿勢のスケール（スケールしたグループの下のジョイントなど）は、ボーンの空間で外す（変形は同じ）。
    # Blender などのボーンはレストにスケールを持てないため
    unscale = [_unscale(M) for M in bind_list]
    bind_list = [X * M for X, M in zip(unscale, bind_list)]
    # Blender はボーンを head・tail・roll で作り直す。ボーンの向きが Blender の -Y に近いと roll の計算が
    # 不正確になり（Blender の特異点）、静止姿勢が少しずれて子や頂点に伝わる。貼り付けの軸の変換では
    # ボーンの向き = ジョイントの -Z（Y-up）/ -Y（Z-up）なので、そうなるボーンはローカルの X 軸まわりに 90° 回した
    # 向きで書く（バインドと動きの両方に同じ回転を掛けるので、変形は同じ）
    n_turn = 0
    row, target = (2, (0.0, 0.0, -1.0)) if (cmds.upAxis(q=True, axis=True) or "y").lower() == "y" else (1, (0.0, -1.0, 0.0))
    F = om.MMatrix([1, 0, 0, 0, 0, 0, 1, 0, 0, -1, 0, 0, 0, 0, 0, 1])
    for i, M in enumerate(bind_list):
        Mw = M * Wroot
        v = om.MVector(Mw.getElement(row, 0), Mw.getElement(row, 1), Mw.getElement(row, 2))
        if v.length() > 1e-9 and (v.normal() * om.MVector(*target)) > SINGULAR_COS:
            unscale[i] = F * unscale[i]
            bind_list[i] = F * M
            n_turn += 1
    if n_turn:
        core.log("向きを変えたボーン（Blender の特異点を避ける）: %d" % n_turn)
    rest = [M * bind_list[par_index[i]].inverse() if par_index[i] >= 0 else M for i, M in enumerate(bind_list)]
    skel.CreateJointsAttr().Set(Vt.TokenArray(tokens))
    skel.CreateBindTransformsAttr().Set(Vt.Matrix4dArray([gf(M) for M in bind_list]))
    skel.CreateRestTransformsAttr().Set(Vt.Matrix4dArray([gf(M) for M in rest]))

    # ---- アニメーション（ローカル = ワールド × 親のワールドの逆）
    anim = UsdSkel.Animation.Define(stage, skel.GetPath().AppendChild(ANIM_NAME))
    anim.CreateJointsAttr().Set(Vt.TokenArray(tokens))
    shear = 0.0
    for si, (r, t) in enumerate(zip(rows, times)):
        world = [X * to_skel(Wd[b][r]) for X, b in zip(unscale, nodes_of)]
        local = [M * world[par_index[i]].inverse() if par_index[i] >= 0 else M for i, M in enumerate(world)]
        T = Usd.TimeCode.Default() if t is None else Usd.TimeCode(t)
        xs = Vt.Matrix4dArray([gf(M) for M in local])
        anim.SetTransforms(xs, T)
        if si in (0, len(rows) // 2, len(rows) - 1) and hasattr(UsdSkel, "MakeTransforms"):
            try:
                re_ = UsdSkel.MakeTransforms(anim.GetTranslationsAttr().Get(T), anim.GetRotationsAttr().Get(T),
                                             anim.GetScalesAttr().Get(T))
                for a_, b_ in zip(re_, xs):
                    for rr in range(3):
                        for cc in range(3):
                            shear = max(shear, abs(a_[rr][cc] - b_[rr][cc]))
            except Exception:
                pass
    if shear > 1e-3:
        core.log("ジョイントの行列にせん断（親の不均一なスケール）があり、移動・回転・スケールでは表せない分がずれます（最大 %.4f）" % shear)

    # ブレンドシェイプのウェイト
    bs_tokens = []
    bs_tok_of = {}
    for m, sc in skinned:
        for b in infos[m].get("bs") or []:
            key = (b[0], b[1])
            if key in bs_tok_of:
                continue
            n = _token(b[2])
            base, i = n, 2
            while n in bs_tokens:
                n = "%s_%d" % (base, i)
                i += 1
            bs_tokens.append(n)
            bs_tok_of[key] = (n, weight_plugs.index(b[3]), b[5])
    if bs_tokens:
        anim.CreateBlendShapesAttr().Set(Vt.TokenArray(bs_tokens))
        wa = anim.CreateBlendShapeWeightsAttr()
        keys = sorted(bs_tok_of.values(), key=lambda v: bs_tokens.index(v[0]))
        for row, t in zip(rows, times):
            T = Usd.TimeCode.Default() if t is None else Usd.TimeCode(t)
            wa.Set(Vt.FloatArray([float(Bw[wi][row] * env) for _, wi, env in keys]), T)

    # ---- コントローラー: 形（スケルトンの空間・バインドの姿勢）と、動かすボーン（貼る側でボーンに形を付ける）
    controls = []
    if ctrls:
        try:
            controls = _controls_data(ctrls, [b for b in order if b != ROOT], Wd, rows, bind, jpath, to_skel)
        except Exception as e:
            core.log("コントローラーを書けません: %s" % e)
            controls = []

    sb = UsdSkel.BindingAPI.Apply(skel.GetPrim())
    sb.CreateAnimationSourceRel().SetTargets([anim.GetPath()])
    rb = UsdSkel.BindingAPI.Apply(root_prim)
    rb.CreateSkeletonRel().SetTargets([skel.GetPath()])

    # ---- コントローラー・ジョイント・コンストレインなど、メッシュを含まないものを消す
    removed = _prune(stage, roots, keep_nodes, usd_prims_for, root_prim)

    # ---- メッシュの形をスケルトンの空間に移す（SkelRoot の下の変換はあとで全部単位行列にする）。
    # 読み込み側（Blender 4.2 など）によって、スキンのメッシュの上の Xform の扱いが違うため、
    # FBX のキャラと同じ「メッシュは原点・形はバインドの姿勢」にしておくのが一番確実
    # 対応の取れるメッシュは Maya の今のワールド行列と頂点、取れないものは Maya USD の値
    static_m = {}
    for prim in Usd.PrimRange(root_prim):
        if prim.IsA(UsdGeom.Mesh):
            static_m[prim.GetPath()] = xc0.GetLocalToWorldTransform(prim) * Ws_usd.GetInverse()
    maya_m = {}
    for m in plain:
        prim = mesh_prim(m)
        x = m.rsplit("|", 1)[0]
        if prim is not None and x in Wd:
            maya_m[prim.GetPath()] = (m, gf(to_skel(Wd[x][T_EXP])))
    done = set()
    I4 = Gf.Matrix4d(1.0)

    # ---- メッシュ: スキン
    n_skin = n_rigid = n_bs = n_point = 0
    moved = []
    for m, sc in skinned:
        prim = mesh_prim(m)
        if prim is None:
            core.log("USD の中に見つかりません（スキンのメッシュ）: %s" % m)
            continue
        info = infos[m]
        mesh = UsdGeom.Mesh(prim)
        nv = len(mesh.GetPointsAttr().Get() or [])
        bad = skin_bad.get(m)
        if bad is not None and len(bad) > 2 and len(bad[2]) == len(rows) and all(len(q) == nv for q in bad[2]):
            # スキンでは同じ形にならない → 毎フレームの頂点（スケルトンの空間）
            x_ = m.rsplit("|", 1)[0]
            smp = [(t, _xf_points([(p.x, p.y, p.z) for p in q], gf(to_skel(Wd[x_][r]))))
                   for t, r, q in zip(times, rows, bad[2])]
            _freeze_mesh(prim, I4, samples=smp)
            for pn in ("normals", "primvars:normals", "primvars:normals:indices"):
                prim.RemoveProperty(pn)          # 形が変わるので法線は読み込み側で計算させる
            done.add(prim.GetPath())
            n_point += 1
            core.log("スキンだけでは Maya と同じ形にならないので（最大 %.3g cm・%s）、毎フレームの頂点で書きました: %s"
                     % (bad[0], bad[1], m.split("|")[-2]))
            continue
        if info.get("orig") is None or len(info["pts"]) != nv:
            core.log("スキン前と後で頂点数が違うので、スキンを書きません（今の形）: %s" % m.split("|")[-1])
            continue
        G = _mm(cmds.getAttr(sc + ".geomMatrix"))
        Gs = gf(to_skel(G))
        _freeze_mesh(prim, Gs, pts=[(p.x, p.y, p.z) for p in info["pts"]], orig_fn=om.MFnMesh(info["orig"]))
        done.add(prim.GetPath())
        fn = oma.MFnSkinCluster(_obj(sc))
        ipaths = fn.influenceObjects()
        inf_nodes = [ipaths[i].fullPathName() for i in range(len(ipaths))]
        comp = om.MFnSingleIndexedComponent().create(om.MFn.kMeshVertComponent)
        om.MFnSingleIndexedComponent(comp).setCompleteData(nv)
        w, ni = fn.getWeights(_dag(m), comp)
        cols = []
        for j in inf_nodes:
            a = alias.get((j, sc))
            cols.append(index[("alias", a)] if a else index[j])
        ji, jw, es = _pack_weights(w, ni, nv, cols)
        b = UsdSkel.BindingAPI.Apply(prim)
        b.CreateSkeletonRel().SetTargets([skel.GetPath()])
        b.CreateJointIndicesPrimvar(False, es).Set(ji)
        b.CreateJointWeightsPrimvar(False, es).Set(jw)
        b.CreateGeomBindTransformAttr().Set(I4)
        if cmds.getAttr(sc + ".skinningMethod") not in (0, -1):
            core.log("デュアルクォータニオンのスキン（%s）は線形として書きます" % sc)
        # Maya のスキンは「バインド時のメッシュの位置」を基準にする。今のメッシュの位置が違えば結果がずれる
        x_ = m.rsplit("|", 1)[0]
        if x_ in Wd and any(not _same(Wd[x_][r], G) for r in rows):
            moved.append(m.split("|")[-1])
        # ブレンドシェイプ（差分もスケルトンの空間に）
        bsl = info.get("bs") or []
        if bsl:
            names_, rels = [], []
            for bs, ti, nm, plug, deltas, env in bsl:
                tok = bs_tok_of[(bs, ti)][0]
                child = tok
                ci = 2
                while prim.GetChild(child) and not prim.GetChild(child).IsA(UsdSkel.BlendShape):
                    child = "%s_%d" % (tok, ci)
                    ci += 1
                shp = UsdSkel.BlendShape.Define(stage, prim.GetPath().AppendChild(child))
                shp.CreateOffsetsAttr().Set(Vt.Vec3fArray([Gf.Vec3f(Gs.TransformDir(Gf.Vec3d(*d))) for _, d in deltas]))
                shp.CreatePointIndicesAttr().Set(Vt.IntArray([v for v, _ in deltas]))
                names_.append(tok)
                rels.append(shp.GetPath())
                n_bs += 1
            b.CreateBlendShapesAttr().Set(Vt.TokenArray(names_))
            b.CreateBlendShapeTargetsRel().SetTargets(rels)
        n_skin += 1
    if moved:
        core.log("バインドしたときからメッシュの位置が変わっているスキンがあります（Maya の結果と少しずれることがあります）: %s"
                 % ", ".join(moved[:5]))

    # ---- メッシュ: リジッド（スキンのない動くメッシュ）。バインド = 今のフレームのメッシュの位置
    for m, x in rigid.items():
        prim = mesh_prim(m)
        if prim is None or prim.GetPath() in done:
            continue
        nv = len(UsdGeom.Mesh(prim).GetPointsAttr().Get() or [])
        if not nv:
            continue
        ps = point_anim.get(m)
        _freeze_plain(prim, m, maya_m, static_m, times, ps)
        done.add(prim.GetPath())
        b = UsdSkel.BindingAPI.Apply(prim)
        b.CreateSkeletonRel().SetTargets([skel.GetPath()])
        b.CreateJointIndicesPrimvar(False, 1).Set(Vt.IntArray([index[x]] * nv))
        b.CreateJointWeightsPrimvar(False, 1).Set(Vt.FloatArray([1.0] * nv))
        b.CreateGeomBindTransformAttr().Set(I4)
        n_rigid += 1
    # ---- そのほかのメッシュ（動かないもの・頂点だけ動くもの）も同じ空間に
    for m in plain:
        prim = mesh_prim(m)
        if prim is None or prim.GetPath() in done:
            continue
        ps = point_anim.get(m)
        _freeze_plain(prim, m, maya_m, static_m, times, ps)
        done.add(prim.GetPath())
        if ps:
            core.log("スキンのない変形を毎フレームの頂点で書きました: %s" % m.split("|")[-1])
    for pth, M in static_m.items():
        if pth not in done:
            _freeze_mesh(stage.GetPrimAtPath(pth), M)
    # SkelRoot の下の変換を単位行列に
    for prim in Usd.PrimRange(root_prim):
        if prim == root_prim or not prim.IsA(UsdGeom.Xformable):
            continue
        xf = UsdGeom.Xformable(prim)
        if xf.GetOrderedXformOps() or xf.GetResetXformStack():
            xf.ClearXformOpOrder()
            for pn in list(prim.GetPropertyNames()):
                if pn.startswith("xformOp:"):
                    prim.RemoveProperty(pn)

    if times:
        layer.startTimeCode, layer.endTimeCode = times[0], times[-1]
        from . import host_maya
        layer.timeCodesPerSecond = layer.framesPerSecond = host_maya.mel_fps()
    layer.Save()
    core.log("焼き込み: ボーン %d・フレーム %d・スキン %d・リジッド %d・ブレンドシェイプ %d・頂点アニメーション %d・"
             "消したプリム %d（サンプリング %.2fs / 確認 %.2fs / 全体 %.2fs）"
             % (len(tokens), len(rows), n_skin, n_rigid, n_bs, n_point, removed,
                t_sample, t_check, time.time() - t_all))
    if ctrls:
        core.log("コントローラー: %d 個中 %d 個をボーンに付けて書きました（動かすボーンが分からないものは書きません）"
                 % (len(ctrls), len(controls)))
    return {"bones": len(tokens), "frames": len(rows), "skin": n_skin, "rigid": n_rigid, "blendshapes": n_bs,
            "point": n_point, "removed": removed, "sample_s": t_sample, "check_s": t_check,
            "total_s": time.time() - t_all, "controls": controls,
            "controls_space": {"meters_per_unit": mpu, "up_axis": UsdGeom.GetStageUpAxis(stage),
                               "skel_xform": [float(Ws[i][j]) for i in range(4) for j in range(4)],
                               # ジョイントのバインド（スケルトンの空間）: 貼る側でボーンとの対応（軸・単位の違い）を求める
                               "bind": {jpath(b): [to_skel(bind[b]).getElement(i, j) for i in range(4) for j in range(4)]
                                        for b in order if b in bind}} if controls else None}


# --------------------------------------------------------------------------------------
# コントローラー（NURBS カーブ）→ 動かすボーンと形
# --------------------------------------------------------------------------------------
def _find_controls(roots):
    """roots の下の、NURBS カーブを持つ変換ノード（コントローラー）: [(変換, [カーブのシェイプ])]"""
    out = {}
    for r in roots:
        for s in cmds.listRelatives(r, allDescendents=True, fullPath=True, type="nurbsCurve") or []:
            if cmds.getAttr(s + ".intermediateObject"):
                continue
            x = s.rsplit("|", 1)[0]
            out.setdefault(x, []).append(s)
    return sorted(out.items())


def _linked_bones(ctrl, bset):
    """コントローラーが動かすボーンの候補（コンストレイン・直接のつなぎ）。
    ctrl とその子（IK ハンドル・オフセットのロケーターなど）をターゲットにしたコンストレインの、拘束されるノード"""
    found = []
    srcs = [ctrl] + [n for n in (cmds.listRelatives(ctrl, allDescendents=True, fullPath=True, type="transform") or [])
                     if not cmds.listRelatives(n, shapes=True, type="nurbsCurve")]
    for con in set(cmds.listConnections(srcs, s=False, d=True, type="constraint") or []):
        # 拘束されるノード = constraintParentInverseMatrix の入力（無ければコンストレインの親）
        tgt = cmds.listConnections(con + ".constraintParentInverseMatrix", s=True, d=False) if \
            cmds.attributeQuery("constraintParentInverseMatrix", node=con, exists=True) else None
        if not tgt:
            tgt = cmds.listRelatives(con, parent=True)
        for t in cmds.ls(tgt or [], long=True):
            if t in bset and t not in found:
                found.append(t)
    # 直接のつなぎ（ctrl.rotate → joint.rotate、間に unitConversion などが 2 段まで）
    level = [ctrl]
    seen = set(level)
    for _ in range(3):
        nxt = []
        for n in level:
            for d in cmds.listConnections(n, s=False, d=True, skipConversionNodes=True) or []:
                dl = _long(d)
                if dl in seen:
                    continue
                seen.add(dl)
                if dl in bset:
                    if dl not in found:
                        found.append(dl)
                elif cmds.nodeType(d) in ("unitConversion", "multiplyDivide", "plusMinusAverage", "decomposeMatrix",
                                          "multMatrix", "composeMatrix", "blendColors", "pairBlend"):
                    nxt.append(dl)
        level = nxt
    return found


def _rigid_err(Wc, Wb, rows):
    """コントローラーとボーンの相対の変換が、どれだけ一定か（行列の要素の差の最大。移動は cm）"""
    rel0 = Wc[rows[0]] * Wb[rows[0]].inverse()
    e = 0.0
    for r in rows[1:]:
        rel = Wc[r] * Wb[r].inverse()
        for i in range(4):
            for j in range(3):
                e = max(e, abs(rel.getElement(i, j) - rel0.getElement(i, j)) * (0.1 if i == 3 else 1.0))
    return e


def _moves(W, rows):
    return any(not _same(W[rows[0]], W[r]) for r in rows[1:])


def _controls_data(ctrls, bones, Wd, rows, bind, jpath, to_skel):
    bset = set(bones)
    step = max(1, len(rows) // 24)
    chk = sorted(set([0] + rows[::step] + [rows[-1]]))
    out = []
    for ctrl, shapes in ctrls:
        if ctrl not in Wd:
            continue
        cand = _linked_bones(ctrl, bset)
        how = "link"
        if cand:
            # 候補の中で一番いっしょに動くもの
            cand.sort(key=lambda b: _rigid_err(Wd[ctrl], Wd[b], chk))
            b = cand[0]
        else:
            # つなぎが見つからない: 一緒に動く（相対が一定な）動くボーンのうち、一番近いもの。動きが無ければ付けない
            if len(chk) < 3 or not _moves(Wd[ctrl], chk):
                continue
            pc = om.MPoint(Wd[ctrl][0].getElement(3, 0), Wd[ctrl][0].getElement(3, 1), Wd[ctrl][0].getElement(3, 2))
            best = None
            for b_ in bones:
                if b_ not in Wd or not _moves(Wd[b_], chk) or _rigid_err(Wd[ctrl], Wd[b_], chk) > 1e-3:
                    continue
                pb = om.MPoint(Wd[b_][0].getElement(3, 0), Wd[b_][0].getElement(3, 1), Wd[b_][0].getElement(3, 2))
                d = pc.distanceTo(pb)
                if best is None or d < best[0]:
                    best = (d, b_)
            if best is None:
                continue
            b = best[1]
            how = "rigid"
        if b not in bind:
            continue
        # 今のフレーム（行 0）のカーブのワールドの点 → ボーンのローカル → バインドの姿勢のスケルトンの空間
        to_bind = Wd[b][0].inverse() * bind[b]
        M = to_skel(to_bind)
        curves = []
        for s in shapes:
            fn = om.MFnNurbsCurve(_dag(s))
            cvs = fn.cvPositions(om.MSpace.kWorld)
            pts = [[p.x, p.y, p.z] for p in (om.MPoint(c) * M for c in cvs)]
            # 折れ線（NURBS を描けない読み込み側用）: スパンごとに 8 点
            n_poly = max(8, fn.numSpans * 8)
            lo, hi = fn.knotDomain
            poly = []
            for i in range(n_poly + (0 if fn.form == om.MFnNurbsCurve.kPeriodic else 1)):
                q = om.MPoint(fn.getPointAtParam(lo + (hi - lo) * i / float(n_poly), om.MSpace.kWorld)) * M
                poly.append([q.x, q.y, q.z])
            curves.append({"degree": fn.degree, "periodic": fn.form == om.MFnNurbsCurve.kPeriodic,
                           "knots": list(fn.knots()), "cvs": pts, "poly": poly})
        col = _curve_color(ctrl, shapes)
        out.append({"name": ctrl.split("|")[-1].split(":")[-1], "path": ctrl, "joint": jpath(b), "how": how,
                    "color": col, "curves": curves})
    return out


_INDEX_COLORS = {4: (0.6, 0.0, 0.16), 6: (0.0, 0.0, 1.0), 13: (1.0, 0.0, 0.0), 14: (0.0, 1.0, 0.0), 15: (0.0, 0.25, 0.6),
                 17: (1.0, 1.0, 0.0), 18: (0.39, 0.86, 1.0), 20: (1.0, 0.69, 0.69), 21: (0.89, 0.67, 0.47),
                 22: (1.0, 1.0, 0.39), 23: (0.0, 0.6, 0.33), 9: (0.78, 0.0, 0.78), 12: (0.6, 0.15, 0.0)}


def _curve_color(ctrl, shapes):
    """Maya の表示色（描画のオーバーライド。シェイプが優先）。無ければ None"""
    for n in list(shapes) + [ctrl]:
        try:
            if not cmds.getAttr(n + ".overrideEnabled"):
                continue
            if cmds.attributeQuery("overrideRGBColors", node=n, exists=True) and cmds.getAttr(n + ".overrideRGBColors"):
                return [round(v, 4) for v in cmds.getAttr(n + ".overrideColorRGB")[0]]
            idx = cmds.getAttr(n + ".overrideColor")
            if idx in _INDEX_COLORS:
                return list(_INDEX_COLORS[idx])
            try:
                return [round(v, 4) for v in cmds.colorIndex(idx, q=True)]
            except Exception:
                return None
        except Exception:
            continue
    return None


def _freeze_plain(prim, m, maya_m, static_m, times, ps):
    """スキンのないメッシュ: Maya の今の頂点（オブジェクト空間）とワールド行列でスケルトンの空間へ"""
    hit = maya_m.get(prim.GetPath())
    if hit is None or hit[0] != m:
        _freeze_mesh(prim, static_m[prim.GetPath()])
        return
    fn = om.MFnMesh(_dag(m))
    pts = fn.getPoints(om.MSpace.kObject)
    from pxr import UsdGeom
    if len(pts) != len(UsdGeom.Mesh(prim).GetPointsAttr().Get() or []):
        _freeze_mesh(prim, static_m[prim.GetPath()])
        return
    _freeze_mesh(prim, hit[1], pts=[(p.x, p.y, p.z) for p in pts], orig_fn=fn,
                 samples=[(t, [(p.x, p.y, p.z) for p in q]) for t, q in zip(times, ps)] if ps else None)


def _set_xform(prim, M):
    """プリムの変換を 1 つの行列にする（単位行列なら変換なし）"""
    from pxr import Gf, UsdGeom
    xf = UsdGeom.Xformable(prim)
    xf.ClearXformOpOrder()
    for pn in list(prim.GetPropertyNames()):
        if pn.startswith("xformOp:"):
            prim.RemoveProperty(pn)
    if not Gf.IsClose(M, Gf.Matrix4d(1.0), 1e-12):
        xf.AddTransformOp(UsdGeom.XformOp.PrecisionDouble).Set(M)


def _unscale(M):
    """行列（行ベクトル）の 3x3 = S・R の S を外す行列 X（X・M の 3x3 = R）。numpy が無ければ単位行列"""
    if _np is None:
        return om.MMatrix()
    A = _np.array([[M.getElement(i, j) for j in range(3)] for i in range(3)])
    try:
        U, s, Vt_ = _np.linalg.svd(A)
        R = U @ Vt_
        S = A @ R.T
        if abs(_np.linalg.det(S)) < 1e-12 or _np.allclose(S, _np.eye(3), atol=1e-9):
            return om.MMatrix()
        Si = _np.linalg.inv(S)
    except Exception:
        return om.MMatrix()
    return om.MMatrix([Si[0, 0], Si[0, 1], Si[0, 2], 0, Si[1, 0], Si[1, 1], Si[1, 2], 0,
                       Si[2, 0], Si[2, 1], Si[2, 2], 0, 0, 0, 0, 1])


SINGULAR_COS = math.cos(math.radians(15.0))   # Blender のボーンの向きが -Y からこれより近ければ向きを変える
CHECK_TOL_CM = 0.02     # スキンの確認の許容（cm）。これより大きくずれるメッシュは毎フレームの頂点で書く
CHECK_FRAMES = 12        # 確認するフレームの数の上限


def _check_rows(rows, Bw):
    """確認するフレーム（行）: 先頭・最後・等間隔と、各ブレンドシェイプのウェイトが一番大きいところ"""
    n = len(rows)
    pick = []
    for k in range(6):
        r = rows[int(round(k * (n - 1) / 5.0))] if n > 1 else rows[0]
        if r not in pick:
            pick.append(r)
    extra = []
    for vals in Bw:
        if not vals:
            continue
        r = max(rows, key=lambda x: abs(vals[x]))
        if abs(vals[r]) > 1e-6 and r not in pick and r not in extra:
            extra.append(r)
    extra.sort(key=lambda r: -max(abs(v[r]) for v in Bw if v))
    return (pick + extra)[:max(CHECK_FRAMES, len(pick))]


def _np_mat(M):
    return _np.array([[M.getElement(i, j) for j in range(4)] for i in range(4)])


def _skin_reasons(m, sc):
    """スキンで表せない変形の候補（ログ用）"""
    out = []
    others = sorted(set(cmds.nodeType(d) for d in _deformers_of(m)) - {"skinCluster", "blendShape", "tweak"})
    if others:
        out.append("ほかのデフォーマー: " + ", ".join(others))
    try:
        if cmds.getAttr(sc + ".skinningMethod") not in (0, -1):
            out.append("デュアルクォータニオン")
    except Exception:
        pass
    for bs in [d for d in _deformers_of(m) if cmds.nodeType(d) == "blendShape"]:
        try:
            for i in cmds.getAttr(bs + ".weight", multiIndices=True) or []:
                for g in cmds.getAttr(bs + ".inputTarget", multiIndices=True) or [0]:
                    if cmds.getAttr("%s.inputTarget[%d].inputTargetGroup[%d].postDeformersMode" % (bs, g, i)):
                        out.append("ポストデフォメーション（タンジェント空間）のターゲット")
                        raise StopIteration
        except StopIteration:
            pass
        except Exception:
            pass
    return "・".join(out) or "原因不明"


def _skin_error(m, sc, info, Wd, Bw, wp_index, rows_, P, tol=None):
    """書き出すスキン（Orig＋ブレンドシェイプ → 線形スキン）と Maya の結果の最大の差（cm）。
    許容内なら None、超えれば (差, 原因の候補)"""
    if _np is None:
        return None
    tol = CHECK_TOL_CM if tol is None else tol
    if info.get("orig") is None:
        return (float("inf"), "スキン前の形が見つからない")
    base = _np.array([(p.x, p.y, p.z) for p in info["pts"]], dtype=_np.float64)
    nv = len(base)
    if any(len(q) != nv for q in P):
        return (float("inf"), "スキンのあとで頂点数が変わる")
    x = m.rsplit("|", 1)[0]
    fn = oma.MFnSkinCluster(_obj(sc))
    ip = fn.influenceObjects()
    names = [ip[i].fullPathName() for i in range(len(ip))]
    if any(n not in Wd for n in names) or x not in Wd:
        return None
    comp = om.MFnSingleIndexedComponent().create(om.MFn.kMeshVertComponent)
    om.MFnSingleIndexedComponent(comp).setCompleteData(nv)
    w, ni = fn.getWeights(_dag(m), comp)
    a = _np.array(w, dtype=_np.float64).reshape(nv, ni)
    a[a < 1e-9] = 0.0
    es = max(1, int((a > 0).sum(1).max()))
    order = _np.argsort(-a, axis=1)[:, :es]
    ww = _np.take_along_axis(a, order, 1)
    s = ww.sum(1, keepdims=True)
    s[s == 0] = 1.0
    ww = ww / s
    G = _np_mat(_mm(cmds.getAttr(sc + ".geomMatrix")))
    GB = [G @ _np_mat(_mm(cmds.getAttr("%s.bindPreMatrix[%d]" % (sc, fn.indexForInfluenceObject(ip[i])))))
          for i in range(len(ip))]
    bsl = []
    for bs, ti, nm, plug, deltas, env in info.get("bs") or []:
        if plug in wp_index and deltas:
            bsl.append((wp_index[plug], env, _np.array([v for v, _ in deltas]), _np.array([d for _, d in deltas])))
    worst = 0.0
    for k, r in enumerate(rows_):
        b = base.copy()
        for pi, env, idx, d in bsl:
            wv = Bw[pi][r] * env
            if wv:
                b[idx] += wv * d
        bh = _np.hstack([b, _np.ones((nv, 1))])
        A = _np.stack([GB[i] @ _np_mat(Wd[names[i]][r]) for i in range(len(ip))])
        Mv = _np.zeros((nv, 4, 4))
        for c in range(es):
            Mv += ww[:, c, None, None] * A[order[:, c]]
        pred = _np.einsum("vi,vij->vj", bh, Mv)[:, :3]
        Wm = _np_mat(Wd[x][r])
        q = _np.array([(p.x, p.y, p.z) for p in P[k]], dtype=_np.float64)
        act = q @ Wm[:3, :3] + Wm[3, :3]
        worst = max(worst, float(_np.abs(pred - act).max()))
    if worst <= tol:
        return None
    return (worst, _skin_reasons(m, sc))


def _pack_weights(w, ni, nv, cols):
    """skinCluster の重み（頂点 × インフルエンス）→ UsdSkel の jointIndices / jointWeights（0 でないものだけ、正規化）"""
    from pxr import Vt
    if _np is not None:
        a = _np.array(w, dtype=_np.float64).reshape(nv, ni)
        a[a < 1e-9] = 0.0
        cnt = (a > 0).sum(1)
        es = max(1, int(cnt.max()) if nv else 1)
        order = _np.argsort(-a, axis=1)[:, :es]
        ww = _np.take_along_axis(a, order, 1)
        s = ww.sum(1, keepdims=True)
        s[s == 0] = 1.0
        ww = ww / s
        ci = _np.array(cols, dtype=_np.int32)[order]
        ci[ww == 0] = 0
        return Vt.IntArray(ci.reshape(-1).tolist()), Vt.FloatArray(ww.reshape(-1).astype(_np.float32).tolist()), es
    rows = []
    es = 1
    for v in range(nv):
        r = [(w[v * ni + i], cols[i]) for i in range(ni) if w[v * ni + i] >= 1e-9]
        r.sort(reverse=True)
        rows.append(r)
        es = max(es, len(r))
    ji, jw = [], []
    for r in rows:
        s = sum(x for x, _ in r) or 1.0
        for i in range(es):
            if i < len(r):
                jw.append(r[i][0] / s)
                ji.append(r[i][1])
            else:
                jw.append(0.0)
                ji.append(0)
    return Vt.IntArray(ji), Vt.FloatArray(jw), es


def _xf_points(pts, M):
    """点の配列（タプルまたは Gf）× 行列（行ベクトル）→ Vt.Vec3fArray"""
    from pxr import Gf, Vt
    if _np is not None:
        a = _np.asarray([tuple(p) for p in pts], dtype=_np.float64).reshape(-1, 3)
        Mn = _np.array([[M[i][j] for j in range(4)] for i in range(4)])
        r = a @ Mn[:3, :3] + Mn[3, :3]
        return Vt.Vec3fArray.FromNumpy(r.astype(_np.float32)) if hasattr(Vt.Vec3fArray, "FromNumpy") else \
            Vt.Vec3fArray([Gf.Vec3f(*v) for v in r.tolist()])
    return Vt.Vec3fArray([Gf.Vec3f(M.Transform(Gf.Vec3d(*p))) for p in pts])


def _xf_normals(ns, M):
    from pxr import Gf, Vt
    N = Gf.Matrix4d(M).GetInverse().GetTranspose()
    if _np is not None:
        a = _np.asarray([tuple(n) for n in ns], dtype=_np.float64).reshape(-1, 3)
        Nn = _np.array([[N[j][i] for j in range(3)] for i in range(3)])     # 行ベクトル: n' = n · (A^-1)^T
        r = a @ Nn.T
        ln = _np.linalg.norm(r, axis=1, keepdims=True)
        ln[ln == 0] = 1.0
        r = r / ln
        return Vt.Vec3fArray.FromNumpy(r.astype(_np.float32)) if hasattr(Vt.Vec3fArray, "FromNumpy") else \
            Vt.Vec3fArray([Gf.Vec3f(*v) for v in r.tolist()])
    out = []
    for n in ns:
        v = Gf.Matrix4d(M).GetInverse().TransformDir(Gf.Vec3d(*n))     # 近似（回転・一様スケールなら同じ）
        out.append(Gf.Vec3f(v.GetNormalized()))
    return Vt.Vec3fArray(out)


def _freeze_mesh(prim, M, pts=None, orig_fn=None, samples=None):
    """メッシュの形を M（メッシュのローカル → スケルトンの空間）で移す。pts: 新しい点（スキン前の形）、
    orig_fn: 法線を取るメッシュ（スキン前の形）、samples: [(時刻, 点)] 毎フレームの点"""
    from pxr import Usd, UsdGeom
    mesh = UsdGeom.Mesh(prim)
    pa = mesh.GetPointsAttr()
    if samples:
        pa.Clear()
        for t, q in samples:
            pa.Set(_xf_points(q, M), Usd.TimeCode.Default() if t is None else Usd.TimeCode(t))
    else:
        src = pts if pts is not None else (pa.Get() or [])
        for t in pa.GetTimeSamples():
            pa.ClearAtTime(t)
        pa.Set(_xf_points(src, M))
    try:
        ext = mesh.GetExtentAttr()
        for t in ext.GetTimeSamples():
            ext.ClearAtTime(t)
        ext.Set(UsdGeom.PointBased.ComputeExtent(pa.Get()))
    except Exception:
        pass
    fv = None
    if orig_fn is not None:
        counts, ids = orig_fn.getNormalIds()
        nrm = orig_fn.getNormals()
        fv = [(nrm[i].x, nrm[i].y, nrm[i].z) for i in ids]
    na = mesh.GetNormalsAttr()
    if na and na.HasAuthoredValue():
        cur = na.Get()
        if fv is not None:
            if cur is not None and len(cur) == len(fv):
                na.Set(_xf_normals(fv, M))
            else:
                na.Clear()
        elif cur is not None and len(cur):
            na.Set(_xf_normals(cur, M))
    pv = UsdGeom.PrimvarsAPI(prim).GetPrimvar("normals")
    if pv and pv.HasAuthoredValue():
        cur = pv.Get()
        if fv is not None:
            if pv.GetInterpolation() == UsdGeom.Tokens.faceVarying and cur is not None and \
                    (len(cur) == len(fv) or pv.IsIndexed()):
                if pv.IsIndexed():
                    prim.RemoveProperty("primvars:normals:indices")
                pv.Set(_xf_normals(fv, M))
            else:
                prim.RemoveProperty("primvars:normals")
                prim.RemoveProperty("primvars:normals:indices")
        elif cur is not None and len(cur):
            pv.Set(_xf_normals(cur, M))


def _prune(stage, roots, keep_nodes, usd_prims_for, root_prim):
    """メッシュ・カメラ・ライト・指定のノードを含まないトランスフォーム（ジョイント・コントローラー・IK・
    コンストレインなど）を USD から消す。消すのは一番上のものだけ。USD 側でもメッシュなどを含まないことを確かめる"""
    from pxr import Usd, UsdGeom, UsdLux, UsdSkel

    def _needed(q):
        if q.IsA(UsdGeom.Mesh) or q.IsA(UsdGeom.Camera) or q.IsA(UsdSkel.Skeleton) or q.IsA(UsdSkel.Root):
            return True
        try:
            return q.HasAPI(UsdLux.LightAPI)
        except Exception:
            return False

    keep_shapes = []
    for r in roots:
        keep_shapes += cmds.listRelatives(r, allDescendents=True, fullPath=True, type="mesh", noIntermediate=True) or []
        keep_shapes += cmds.listRelatives(r, allDescendents=True, fullPath=True, type="camera") or []
        try:
            keep_shapes += cmds.ls(cmds.listRelatives(r, allDescendents=True, fullPath=True) or [], lights=True, long=True) or []
        except Exception:
            pass
    keep = set()
    for s in list(keep_shapes) + list(keep_nodes or []):
        keep.add(s)
        keep.update(_ancestors_of(s))
    cand = []
    for r in roots:
        for t in cmds.listRelatives(r, allDescendents=True, fullPath=True, type="transform") or []:
            if t in keep:
                continue
            p = _parent(t)
            if p is None or p in keep:
                cand.append(t)
    if not cand:
        return 0
    pm = usd_prims_for(stage, cand)
    n = 0
    for t in cand:
        pp = pm.get(t)
        if pp is None:
            continue
        prim = stage.GetPrimAtPath(pp)
        if not prim or prim == root_prim or not prim.GetPath().HasPrefix(root_prim.GetPath()):
            continue
        if any(_needed(q) for q in Usd.PrimRange(prim)):
            continue
        stage.RemovePrim(prim.GetPath())
        n += 1
    return n
