# -*- coding: utf-8 -*-
"""Unreal 5.7 への貼り付け精度の測定（比べる側。pxr の Python で動かす）。
  "<Blender の python.exe>" -I -X utf8 tests/dcc/ue_accuracy.py [手順,...] [--out フォルダ]
手順: model skin control camera light material geocache（省略で全部）
基準は「元のソフトが書いたストックの USD」を pxr で評価した値（回帰テストの rig_reference.py と同じ考え）。
Unreal 側は tests/dcc/unreal_accuracy.py を dcc-mcp で呼び、テスト用プロジェクト（D:\\StockPasteUSD\\_test の中）でだけ動く。
判定の基準は D:\\StockPasteUSD\\_test\\ue57_accuracy\\ue57_accuracy.md の「合格案」（暫定）。
座標: USD（右手系）→ UE（cm・Z 上・左手系）。Y 上: (x, y, z) → (x, z, y) × metersPerUnit × 100、
Z 上: (x, y, z) → (x, −y, z) × metersPerUnit × 100（run_regression.py の Unreal の実測 2026-12-19 と同じ対応）"""
import json
import math
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
DCC_MCP_SRC = os.environ.get("DCC_MCP_SRC") or r"C:\tools\dcc-mcp\src"
TEST_ROOT = os.path.normcase(os.path.abspath(os.environ.get("SPU_REG_TESTROOT") or r"D:\StockPasteUSD\_test"))
STOCKS = os.environ.get("SPU_REG_STOCKS") or r"D:\StockPasteUSD\_test\stocks"

# 合格案（ue57_accuracy.md「測り方と合格案」）
TOL_POS_CM = 0.01
TOL_ANG_DEG = 0.1
TOL_DEFORM_CM = 0.1

RESULTS = []
ANIM_INFO = {}


def res(feature, item, src, ue, diff, ok, note=""):
    """結果の表の 1 行。ok: True / False / None（欠測・判定不能）"""
    RESULTS.append({"機能": feature, "項目": item, "元": src, "UE": ue, "差": diff,
                    "合否": "合格" if ok is True else "不合格" if ok is False else "仕様の制限" if ok == "spec" else "欠測", "備考": note})
    print("%s | %s | %s | %s | %s | %s | %s" % (feature, item, src, ue, diff, RESULTS[-1]["合否"], note))


# ---------------------------------------------------------------- Unreal の呼び出し
def _client():
    if DCC_MCP_SRC not in sys.path:
        sys.path.insert(0, DCC_MCP_SRC)
    from dcc_mcp import client
    return client


def ue(code, timeout=600):
    r = _client().execute("unreal", code, timeout=timeout, undo=False)
    if isinstance(r, dict) and r.get("error"):
        raise RuntimeError("Unreal: %s" % str(r.get("error"))[-800:])
    txt = ""
    if isinstance(r, dict):
        txt = str(r.get("result") or r.get("value") or "") + str(r.get("stdout") or "")
    return txt if txt else str(r)


def ue_load():
    ue("exec(open(%r, encoding='utf-8').read())" % os.path.join(HERE, "unreal_accuracy.py"))


def ue_setup(sid):
    """貼る。失敗したら（時間切れ・接続の切れも）その場で片付けてから例外にする（自動レビュー 2340 No.3: 呼ぶ側の try の外で失敗すると
    ue_close が呼ばれず、貼ったアセットが残った）。時間切れでも Unreal の中の貼り付けは続くが、ブリッジは 1 つずつ流すので片付けはその後になる"""
    try:
        t = ue("print(acc_setup(%r, %r, %r, %r))" % (sid, os.path.join(HERE, "_reg.py"), os.path.join(HERE, "unreal_rig.py"), TEST_ROOT),
               timeout=1800)
        if "OK" not in t:
            raise RuntimeError("貼り付けできない: %s" % t[-400:])
        return t.strip()
    except Exception:
        try:
            print(ue_close())
        except Exception as e:
            print("片付けできない: %s" % e)
        raise


def ue_close():
    return ue("print(acc_close())", timeout=900).strip()


def ue_json(call, path, timeout=600):
    if os.path.isfile(path):
        os.remove(path)
    ue("print(%s)" % call, timeout=timeout)
    with open(path, encoding="utf-8") as f:
        return json.load(f)


# ---------------------------------------------------------------- 座標
def stage_conv(stage):
    from pxr import UsdGeom
    k = (UsdGeom.GetStageMetersPerUnit(stage) or 0.01) * 100.0
    if UsdGeom.GetStageUpAxis(stage) == "Z":
        return (lambda p: (p[0] * k, -p[1] * k, p[2] * k)), (lambda v: (v[0], -v[1], v[2]))
    return (lambda p: (p[0] * k, p[2] * k, p[1] * k)), (lambda v: (v[0], v[2], v[1]))


def row_xform(M, p):
    """UE の Matrix（行ベクトル）で点を変換"""
    return (p[0] * M[0][0] + p[1] * M[1][0] + p[2] * M[2][0] + M[3][0],
            p[0] * M[0][1] + p[1] * M[1][1] + p[2] * M[2][1] + M[3][1],
            p[0] * M[0][2] + p[1] * M[1][2] + p[2] * M[2][2] + M[3][2])


def row_dir(M, v):
    return (v[0] * M[0][0] + v[1] * M[1][0] + v[2] * M[2][0],
            v[0] * M[0][1] + v[1] * M[1][1] + v[2] * M[2][1],
            v[0] * M[0][2] + v[1] * M[1][2] + v[2] * M[2][2])


def sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def norm(a):
    L = math.sqrt(dot(a, a))
    return (a[0] / L, a[1] / L, a[2] / L) if L > 0 else (0.0, 0.0, 0.0)


def angle_deg(a, b):
    a, b = norm(a), norm(b)
    return math.degrees(math.acos(max(-1.0, min(1.0, dot(a, b)))))


def leafname(s):
    return s.rstrip("/").split("/")[-1]


def _san(s):
    return "".join(ch if ch.isalnum() else "_" for ch in s).lower()


# ---------------------------------------------------------------- モデル
def usd_meshes(stage, time_code=None):
    """メッシュごと: ワールドの点（UE cm）・面・面の角の UV・法線・面の材質名"""
    from pxr import Usd, UsdGeom, UsdShade, UsdSkel
    P, N = stage_conv(stage)
    tc = Usd.TimeCode.Default() if time_code is None else Usd.TimeCode(time_code)
    xc = UsdGeom.XformCache(tc)
    out = {}
    for prim in stage.Traverse():
        if not prim.IsA(UsdGeom.Mesh):
            continue
        m = UsdGeom.Mesh(prim)
        W = xc.GetLocalToWorldTransform(prim)
        pts = m.GetPointsAttr().Get(tc) or []
        wp = [P(W.Transform(p)) for p in pts]
        fvc = list(m.GetFaceVertexCountsAttr().Get(tc) or [])
        fvi = list(m.GetFaceVertexIndicesAttr().Get(tc) or [])
        st = None
        pv = UsdGeom.PrimvarsAPI(prim)
        for name in ("st", "UVMap", "map1", "uv"):
            v = pv.GetPrimvar(name)
            if v and v.HasValue():
                st = v
                break
        corner_uv = None
        if st is not None:
            vals = st.ComputeFlattened(tc)
            interp = st.GetInterpolation()
            if interp == "faceVarying":
                corner_uv = [tuple(x) for x in vals]
            elif interp in ("vertex", "varying"):
                corner_uv = [tuple(vals[i]) for i in fvi]
        corner_n = None
        na = m.GetNormalsAttr()
        if na.HasAuthoredValue():
            nv = na.Get(tc)
            ni = m.GetNormalsInterpolation()
            Wn = W.ExtractRotationMatrix().GetInverse().GetTranspose()     # 法線は逆転置（Gf は行ベクトル: n' = n × M）
            if ni == "faceVarying":
                corner_n = [N(norm(tuple(n * Wn))) for n in nv]
            elif ni in ("vertex", "varying"):
                corner_n = [N(norm(tuple(nv[i] * Wn))) for i in fvi]
        # 面の材質（GeomSubset → メッシュ全体の順）
        face_mat = [None] * len(fvc)
        whole = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
        if whole:
            face_mat = [whole.GetPrim().GetName()] * len(fvc)
        for sb in UsdShade.MaterialBindingAPI(prim).GetMaterialBindSubsets():
            mat = UsdShade.MaterialBindingAPI(sb.GetPrim()).ComputeBoundMaterial()[0]
            for fi in sb.GetIndicesAttr().Get() or []:
                if fi < len(face_mat):
                    face_mat[fi] = mat.GetPrim().GetName() if mat else None
        faces, k = [], 0
        for c in fvc:
            faces.append(list(range(k, k + c)))
            k += c
        out[str(prim.GetPath())] = {"points": wp, "fvi": fvi, "faces": faces, "uv": corner_uv, "n": corner_n,
                                    "face_mat": face_mat, "orient": m.GetOrientationAttr().Get(),
                                    "skinned": prim.HasAPI(UsdSkel.BindingAPI), "animated": m.GetPointsAttr().GetNumTimeSamples() > 1,
                                    "det": W.ExtractRotationMatrix().GetDeterminant()}
    return out


def step_model(work, sid, label):
    from pxr import Usd
    stage = Usd.Stage.Open(os.path.join(STOCKS, "stocks", sid, "stock.usdc"))
    allref = usd_meshes(stage)
    # 骨で動くメッシュはスケルタルメッシュ、点が動くメッシュは Geometry Cache になる（それぞれの手順で測る）
    ref = {k: v for k, v in allref.items() if not v["skinned"] and not v["animated"]}
    other = [leafname(k) + ("（骨）" if v["skinned"] else "（点のアニメ）") for k, v in allref.items() if k not in ref]
    ue_load()
    t = ue_setup(sid)
    try:
        d = ue_json("acc_static(%r)" % os.path.join(work, "ue_static_%s.json" % sid), os.path.join(work, "ue_static_%s.json" % sid))
        uemat = ue_json("acc_materials(%r)" % os.path.join(work, "ue_mat_%s.json" % sid), os.path.join(work, "ue_mat_%s.json" % sid))
        d_hp = ue_json("acc_static(%r, True)" % os.path.join(work, "ue_static_hp_%s.json" % sid),
                       os.path.join(work, "ue_static_hp_%s.json" % sid), timeout=1800)
    finally:
        print(ue_close())
    by_leaf = {}
    for path in ref:
        by_leaf.setdefault(leafname(path), []).append(path)
    worst = {"pos": (0.0, ""), "dim": (0.0, ""), "uv": (0.0, ""), "nrm": (0.0, ""), "nrm_n": 0, "nrm_hp": (0.0, ""), "nrm_hp_n": 0}
    builds = []
    unmatched, ambiguous, wrong_mat, flipped, missing_face, mat_checked = [], [], [], [], 0, 0
    tri_count = [0, 0]
    used = {}                 # 対応付けた USD の prim → UE の部品名（2 つの部品が同じ prim に当たる重なりを見つける。自動レビュー 2340 No.4）
    dup = []
    orient_checked = 0        # 向きを確かめられたメッシュの数（法線が無いと確かめられない）
    for comp in d["components"]:
        base = comp["name"]
        cand = by_leaf.get(base) or by_leaf.get(base.rsplit("_", 1)[0]) or []     # 部品名は「prim 名_番号」
        if len(cand) != 1:
            (ambiguous if cand else unmatched).append(base)
            continue
        if cand[0] in used:
            dup.append("%s と %s → %s" % (used[cand[0]], base, leafname(cand[0])))
            continue
        used[cand[0]] = base
        R = ref[cand[0]]
        U = d["meshes"][comp["mesh"]]
        M = comp["world"]
        up = [row_xform(M, p) for p in U["points"]]
        if len(up) != len(R["points"]):
            unmatched.append("%s（点 %d / %d）" % (base, len(up), len(R["points"])))
            continue
        for i, (a, b) in enumerate(zip(up, R["points"])):
            dd = math.dist(a, b)
            if dd > worst["pos"][0]:
                worst["pos"] = (dd, "%s 点 %d" % (base, i))
        for ax in range(3):
            ea = max(p[ax] for p in up) - min(p[ax] for p in up)
            eb = max(p[ax] for p in R["points"]) - min(p[ax] for p in R["points"])
            if abs(ea - eb) > worst["dim"][0]:
                worst["dim"] = (abs(ea - eb), "%s 軸 %s（UE %.4f / 元 %.4f）" % (base, "xyz"[ax], ea, eb))
        # 三角形 → 元の面（3 点を含む面）。UV と材質と向き
        p2f = {}
        for fi, face in enumerate(R["faces"]):
            for ci in face:
                p2f.setdefault(R["fvi"][ci], set()).add(fi)
        tri_count[0] += len(U["tris"])
        tri_count[1] += sum(len(f) - 2 for f in R["faces"])
        signs = []
        for vs, uvs, pg in U["tris"]:
            fs = p2f.get(vs[0], set()) & p2f.get(vs[1], set()) & p2f.get(vs[2], set())
            if not fs:
                missing_face += 1
                continue
            fi = min(fs)
            face = R["faces"][fi]
            pos_in = {R["fvi"][ci]: ci for ci in face}
            if R["uv"] is not None:
                for v, uv in zip(vs, uvs):
                    su = R["uv"][pos_in[v]]
                    du = max(abs(uv[0] - su[0]), abs(uv[1] - (1.0 - su[1])))
                    if du > worst["uv"][0]:
                        worst["uv"] = (du, "%s 面 %d" % (base, fi))
            # 向き: UE の三角形の法線と、元の面の法線（同じ 3 点を元の座標系で）を比べる。符号がそろっていれば逆転なし
            n_ue = cross(sub(up[vs[1]], up[vs[0]]), sub(up[vs[2]], up[vs[0]]))
            ref_n = None
            if R["n"] is not None:
                ref_n = R["n"][pos_in[vs[0]]]
            if ref_n is not None and dot(n_ue, n_ue) > 1e-12:
                signs.append(1 if dot(n_ue, ref_n) > 0 else -1)
            # 材質
            mats = comp["materials"]
            want = R["face_mat"][fi]
            got = mats[pg] if 0 <= pg < len(mats) else None
            mat_checked += 1
            if want is not None and (got is None or not same_material(want, got)):
                wrong_mat.append("%s 面 %d: 元 %s / UE %s" % (base, fi, want, got))
        if signs:
            # 期待する符号: UE への座標の入れ替え（行列式 −1）で、同じ向きの面は外積の符号が −1 になる。
            # USD の orientation が leftHanded なら面の回りが逆、prim の変換の行列式が負（鏡像）なら点の外積だけが逆になるので、それぞれ符号を反転。
            # 三角形ごとに期待と比べる（前は多数と少数が混ざったときだけ数え、全部が逆でも合格した。自動レビュー 2340 No.2）
            want = -1 * (-1 if R["orient"] == "leftHanded" else 1) * (1 if R["det"] > 0 else -1)
            bad_n = sum(1 for s in signs if s != want)
            orient_checked += 1
            if bad_n:
                flipped.append("%s（%d / %d）" % (base, bad_n, len(signs)))
        # 法線（描画データ）: 既定（8 bit）と高精度（16 bit）の両方
        if R["n"] is not None:
            normal_worst(worst, "nrm", base, R, M, U["render"])
            Uh = d_hp["meshes"].get(comp["mesh"])
            if Uh:
                normal_worst(worst, "nrm_hp", base, R, M, Uh["render"])
                builds.append(Uh["build"])
    n_comp = len(d["components"])
    missing = sorted(leafname(p) for p in ref if p not in used)
    res("モデル", "%s 部品数" % label, len(ref), n_comp, n_comp - len(ref),
        n_comp == len(ref) and not unmatched and not ambiguous and not dup and not missing,
        "スタティックメッシュの部品。対応なし %s・名前が重複 %s・同じ prim に 2 つ %s・UE に無い prim %s・別の手順で測るもの %s"
        % (unmatched[:5], ambiguous[:5], dup[:3], missing[:5], other))
    res("モデル", "%s 点の位置" % label, "USD の点（ワールド）", "LOD0 MeshDescription", "%.5f cm" % worst["pos"][0],
        worst["pos"][0] <= TOL_POS_CM, "最大: " + worst["pos"][1])
    res("モデル", "%s 寸法（各軸）" % label, "", "", "%.5f cm" % worst["dim"][0], worst["dim"][0] <= TOL_POS_CM, worst["dim"][1])
    res("モデル", "%s 三角形" % label, tri_count[1], tri_count[0], tri_count[0] - tri_count[1],
        tri_count[0] == tri_count[1] and missing_face == 0, "元の面に対応しない三角形 %d" % missing_face)
    sizes = [max(t["size"]) for m in uemat["materials"].values() for t in (m.get("texture") or {}).values()
             if t and t.get("size")]
    side = max(sizes) if sizes else None
    res("モデル", "%s UV（v は 1−v）" % label, "", "", "%.7f" % worst["uv"][0],
        (worst["uv"][0] <= 0.5 / side) if side else None,
        ("基準 半テクセル = 0.5/%d（貼った画像の最大の辺）" % side if side else "画像なし（半テクセルの基準が無い）") + "。最大: " + worst["uv"][1])
    res("モデル", "%s 法線" % label, "USD の normals", "描画データ（ビルド後）", "%.4f°" % worst["nrm"][0],
        (True if worst["nrm"][0] <= TOL_ANG_DEG else "spec" if worst["nrm_hp"][0] <= TOL_ANG_DEG else False) if worst["nrm_n"] else None,
        "%d 頂点。UE の既定は法線を 8 bit で持つ（量子化で約 0.3°）。16 bit で作り直すと下の行（取り込みの法線は保たれている）。最大: %s"
        % (worst["nrm_n"], worst["nrm"][1]))
    rn = sorted(set(str(b.get("recompute_normals")) for b in builds))
    res("モデル", "%s 法線（16 bit で作り直し）" % label, "USD の normals", "描画データ（高精度）", "%.4f°" % worst["nrm_hp"][0],
        worst["nrm_hp"][0] <= TOL_ANG_DEG if worst["nrm_hp_n"] else None,
        "%d 頂点。法線の再計算 %s。最大: %s" % (worst["nrm_hp_n"], rn, worst["nrm_hp"][1]))
    res("モデル", "%s 面の向き" % label, "", "%d メッシュ" % orient_checked, "逆転 %d メッシュ" % len(flipped),
        (not flipped) if orient_checked else None,
        str(flipped[:5]) if orient_checked else "元の法線が無く、向きを確かめられない")
    res("モデル", "%s 面の材質" % label, mat_checked, mat_checked - len(wrong_mat), len(wrong_mat), not wrong_mat, str(wrong_mat[:3]))
    return d


def normal_worst(worst, key, base, R, M, render):
    """描画データの頂点ごと: 位置で元の点を、UV で角を選び（同じ UV の角が複数なら一番近い法線）、元の法線との角度の最大"""
    grid = {}
    for i, p in enumerate(R["points"]):
        grid.setdefault(tuple(round(x, 2) for x in p), []).append(i)
    corners = {}
    for face in R["faces"]:
        for ci in face:
            corners.setdefault(R["fvi"][ci], []).append(ci)
    for sec in render:
        for p, n, uv in zip(sec["pos"], sec["nrm"], sec["uv"]):
            wpos = row_xform(M, p)
            ids = grid.get(tuple(round(x, 2) for x in wpos)) or \
                [min(range(len(R["points"])), key=lambda j: math.dist(R["points"][j], wpos))]
            cs = [c for i in ids for c in corners.get(i, [])]
            if R["uv"] is not None:
                du = {c: max(abs(uv[0] - R["uv"][c][0]), abs(uv[1] - (1 - R["uv"][c][1]))) for c in cs}
                best = min(du.values())
                cs = [c for c in cs if du[c] <= best + 1e-6]
            a = min(angle_deg(row_dir(M, n), R["n"][c]) for c in cs)
            worst[key + "_n"] += 1
            if a > worst[key][0]:
                worst[key] = (a, "%s 位置 %s" % (base, [round(x, 3) for x in wpos]))


def same_material(usd_name, ue_name):
    """USD の材質 prim 名と UE の材質名が同じ材質か（UE は MI_ を付け、記号を _ にする。Maya の USD は SG の名前）"""
    a, b = _san(usd_name), _san(ue_name)
    for pre in ("mi_", "m_"):
        if b.startswith(pre):
            b = b[len(pre):]
            break
    return a == b or (a.endswith("sg") and a[:-2] == b) or (b.endswith("sg") and b[:-2] == a)


# ---------------------------------------------------------------- スキン＋骨 / Control Rig
def _np():
    import numpy
    return numpy


def conv_matrix(stage):
    """USD のワールド（行ベクトル）→ UE の cm の行列 S（p_ue = p_usd × S）"""
    from pxr import Gf, UsdGeom
    k = (UsdGeom.GetStageMetersPerUnit(stage) or 0.01) * 100.0
    if UsdGeom.GetStageUpAxis(stage) == "Z":
        return Gf.Matrix4d(k, 0, 0, 0, 0, -k, 0, 0, 0, 0, k, 0, 0, 0, 0, 1)
    return Gf.Matrix4d(k, 0, 0, 0, 0, 0, k, 0, 0, k, 0, 0, 0, 0, 0, 1)


def gfm(rows):
    from pxr import Gf
    return Gf.Matrix4d(*[x for r in rows for x in r])


def rot_angle(A, B):
    """2 つの行列の回転部分（各行を正規化）の差の角度（度）"""
    np = _np()
    a = np.array([[A[i][j] for j in range(3)] for i in range(3)], float)
    b = np.array([[B[i][j] for j in range(3)] for i in range(3)], float)
    a /= np.linalg.norm(a, axis=1)[:, None]
    b /= np.linalg.norm(b, axis=1)[:, None]
    r = a.T @ b
    return math.degrees(math.acos(max(-1.0, min(1.0, (np.trace(r) - 1.0) / 2.0))))


class Foreground:
    """Sequencer の評価は Unreal が前面のときしか進まない（unreal_rig.py の注意）。測る間だけ前面に出す"""
    def __enter__(self):
        import ctypes
        from ctypes import wintypes
        _client()
        from dcc_mcp import winutil
        self.w = winutil
        self.wins = list(winutil.list_windows("Unreal Editor"))
        self.u = ctypes.WinDLL("user32", use_last_error=True)
        self.u.GetForegroundWindow.restype = wintypes.HWND
        self.u.SetForegroundWindow.argtypes = [wintypes.HWND]
        self.prev = self.u.GetForegroundWindow()
        self.front()
        return self

    def front(self):
        if self.wins:
            self.w._bring_to_front(self.wins[0]["hwnd"])

    def __exit__(self, *a):
        if self.prev:
            self.u.SetForegroundWindow(self.prev)


def usd_skel(stage, frames):
    """骨（USD の並び）・バインド（ワールド）・各フレームの骨のワールド行列"""
    from pxr import Usd, UsdGeom, UsdSkel
    cache = UsdSkel.Cache()
    for r in stage.Traverse():                      # 変形の問い合わせ（GetSkinningQuery）には Populate が要る
        if r.IsA(UsdSkel.Root):
            cache.Populate(UsdSkel.Root(r), Usd.PrimDefaultPredicate)
    skels =[p for p in stage.Traverse() if p.IsA(UsdSkel.Skeleton)]
    if len(skels) != 1:
        raise RuntimeError("Skeleton が %d 個" % len(skels))
    skel = UsdSkel.Skeleton(skels[0])
    q = cache.GetSkelQuery(skel)
    joints = [str(j) for j in q.GetJointOrder()]
    bind = list(skel.GetBindTransformsAttr().Get())
    jw, sw = {}, {}
    for f in frames:
        xc = UsdGeom.XformCache(Usd.TimeCode(f))
        jw[f] = list(q.ComputeJointWorldTransforms(xc, False))
        sw[f] = xc.GetLocalToWorldTransform(skels[0])
    meshes = []
    for prim in stage.Traverse():
        if prim.IsA(UsdGeom.Mesh) and prim.HasAPI(UsdSkel.BindingAPI):
            meshes.append(prim)
    return {"cache": cache, "skel": skel, "skel_prim": skels[0], "query": q, "joints": joints, "bind": bind, "jw": jw,
            "sw": sw, "meshes": meshes}


def read_ue_frames(work, frames, movers):
    """各フレームを Sequencer で評価させ、全部の骨のワールド行列を読む（評価が進んだかを、動くはずの骨で確かめる）"""
    got = {}
    with Foreground() as fg:
        for k, f in enumerate(frames):
            ue("print(acc_set(%d))" % f, timeout=60)
            out = os.path.join(work, "ue_bones_%s_%d.json" % (SID_NOW[0], f))
            prev = got.get(frames[k - 1]) if k else None
            mv = movers.get(f, [])
            for n_try in range(80):
                time.sleep(0.15)
                d = ue_json("acc_bones(%r, %d)" % (out, f), out, timeout=120)
                bones = d["skel"][0]["bones"] if d["skel"] else {}
                if int(d["time"]) == f and (prev is None or not mv or any(bones.get(n) != prev.get(n) for n in mv)):
                    break
                if n_try % 10 == 9:
                    fg.front()
                    ue("print(acc_set(%d))" % f, timeout=60)
            else:
                raise RuntimeError("f%d に進まない（時刻 %s）" % (f, d["time"]))
            got[f] = bones
    return got


SID_NOW = [None]


def step_skin(work, sid, label, control_rig, feature):
    SID_NOW[0] = sid
    from pxr import Usd, Gf, Vt
    np = _np()
    stage = Usd.Stage.Open(os.path.join(STOCKS, "stocks", sid, "stock.usdc"))
    f0, f1 = int(stage.GetStartTimeCode()), int(stage.GetEndTimeCode())
    frames = list(range(f0, f1 + 1))
    S = conv_matrix(stage)
    Si = S.GetInverse()
    U = usd_skel(stage, frames)
    leaf = [j.split("/")[-1] for j in U["joints"]]
    # 動くはずの骨（前のフレームから 0.1 mm 以上）: UE の評価が進んだかの確かめに使う
    movers = {}
    for k, f in enumerate(frames[1:], 1):
        pf = frames[k - 1]
        mv = [leaf[i] for i in range(len(leaf))
              if (U["jw"][f][i].ExtractTranslation() - U["jw"][pf][i].ExtractTranslation()).GetLength() * abs(S[0][0]) > 0.01]
        movers[f] = mv[:20]
    reuse = os.environ.get("SPU_ACC_REUSE") and os.path.isfile(os.path.join(work, "ue_ref_%s.json" % sid))
    if reuse:      # 測定スクリプトの直し中: 前回 Unreal から読んだファイルを使う（Unreal に触れない）
        ref = json.load(open(os.path.join(work, "ue_ref_%s.json" % sid), encoding="utf-8"))
        cp = os.path.join(work, "ue_ctrl_%s.json" % sid)
        ctrl = json.load(open(cp, encoding="utf-8")) if control_rig and os.path.isfile(cp) else None
        got = {f: json.load(open(os.path.join(work, "ue_bones_%s_%d.json" % (sid, f)), encoding="utf-8"))["skel"][0]["bones"] for f in frames}
    else:
        ref, ctrl, got = read_ue_skin(work, sid, control_rig, frames, movers)
    return compare_skin(stage, U, S, Si, leaf, frames, f0, f1, ref, ctrl, got, label, feature)


def read_ue_skin(work, sid, control_rig, frames, movers):
    ue_load()
    ue_setup(sid)
    try:
        so = ue("print(acc_seq_open(%s))" % control_rig).strip()
        if "OK" not in so:
            raise RuntimeError(so)
        comp = os.environ.get("SPU_ACC_BONE_COMPRESSION")     # 原因の切り分け用: 圧縮設定を替えて測る
        ANIM_INFO[sid] = ue("print(acc_anim_info(%r))" % (comp or None)).strip()
        print("アニメの圧縮:", ANIM_INFO[sid])
        ref = ue_json("acc_refpose(%r)" % os.path.join(work, "ue_ref_%s.json" % sid), os.path.join(work, "ue_ref_%s.json" % sid))
        ctrl = None
        if control_rig:
            ctrl = ue_json("acc_controls(%r)" % os.path.join(work, "ue_ctrl_%s.json" % sid), os.path.join(work, "ue_ctrl_%s.json" % sid))
        got = read_ue_frames(work, frames, movers)
    finally:
        print(ue_close())
    return ref, ctrl, got


def compare_skin(stage, U, S, Si, leaf, frames, f0, f1, ref, ctrl, got, label, feature):
    from pxr import Usd, Gf, Vt
    np = _np()
    R = ref["skel"][0]
    CW = gfm(R["comp_world"])
    ue_names = set(R["ref_world"])
    missing = [n for n in leaf if n not in ue_names]
    extra = sorted(ue_names - set(leaf))
    idx = [i for i, n in enumerate(leaf) if n in ue_names]
    # 参照ポーズ ⇔ USD のバインド（位置）
    refw = {n: gfm(m) * CW for n, m in R["ref_world"].items()}
    bind_err = max(((refw[leaf[i]].ExtractTranslation() - (U["bind"][i] * S).ExtractTranslation()).GetLength(), leaf[i]) for i in idx)
    pos_w = (0.0, "")
    rot_w = (0.0, "")
    per_frame_pos = []
    over_pos, over_rot = [], []
    Dus, Dues = {}, {}
    for f in frames:
        B = got[f]
        worst_f = 0.0
        Dus[f], Dues[f] = {}, {}
        for i in idx:
            n = leaf[i]
            bu = gfm(B[n])
            pu = (U["jw"][f][i] * S).ExtractTranslation()
            e = (bu.ExtractTranslation() - pu).GetLength()
            worst_f = max(worst_f, e)
            if e > TOL_POS_CM:
                over_pos.append((f, i, e))
            if e > pos_w[0]:
                pos_w = (e, "%s f%d（UE %s / 元 %s）" % (n, f, [round(x, 3) for x in bu.ExtractTranslation()], [round(x, 3) for x in pu]))
            d_usd = Si * (U["bind"][i].GetInverse() * U["jw"][f][i]) * S        # USD のバインドからの変化（UE の座標で）
            d_ue = refw[n].GetInverse() * bu                                     # UE の参照ポーズからの変化
            Dus[f][i], Dues[f][i] = d_usd, d_ue
            a = rot_angle(d_ue, d_usd)
            if a > TOL_ANG_DEG:
                over_rot.append((f, i, a))
            if a > rot_w[0]:
                rot_w = (a, "%s f%d" % (n, f))
        per_frame_pos.append(worst_f)
    # 変形した点: USD の点と重みを、USD の骨の変化と UE の骨の変化でそれぞれ動かして比べる（pxr の線形ブレンド）
    k_cm = abs(S[0][0])
    def_w = (0.0, "")
    nskin = 0
    from pxr import UsdGeom
    XU, XE = {}, {}
    for f in frames:                                 # 骨の変化をスケルトンの空間に戻す（フレームごとに 1 回）
        sw = U["sw"][f]
        swi = sw.GetInverse()
        xu, xe = [], []
        for i in range(len(leaf)):
            if i in Dus[f]:
                xu.append(sw * (S * Dus[f][i] * Si) * swi)
                xe.append(sw * (S * Dues[f][i] * Si) * swi)
            else:
                xu.append(Gf.Matrix4d(1))
                xe.append(Gf.Matrix4d(1))
        XU[f], XE[f] = Vt.Matrix4dArray(xu), Vt.Matrix4dArray(xe)
    for prim in U["meshes"]:
        skq = U["cache"].GetSkinningQuery(prim)
        if not skq:
            continue
        pts = UsdGeom.Mesh(prim).GetPointsAttr().Get(Usd.TimeCode(f0))
        nskin += len(pts)
        for f in frames:
            pa = Vt.Vec3fArray(pts)
            pb = Vt.Vec3fArray(pts)
            skq.ComputeSkinnedPoints(XU[f], pa, Usd.TimeCode(f))
            skq.ComputeSkinnedPoints(XE[f], pb, Usd.TimeCode(f))
            dd = np.linalg.norm(np.array(pa, float) - np.array(pb, float), axis=1) * k_cm
            j = int(dd.argmax())
            if dd[j] > def_w[0]:
                def_w = (float(dd[j]), "%s 点 %d f%d" % (prim.GetName(), j, f))
    res(feature, "%s 骨の数" % label, len(leaf), len(ue_names), len(ue_names) - len(leaf), not missing,
        "UE に無い %s・UE だけ %s" % (missing[:5], extra[:5]))
    res(feature, "%s 参照ポーズ ⇔ バインド（位置）" % label, "", "", "%.5f cm" % bind_err[0], bind_err[0] <= TOL_POS_CM, "最大: " + bind_err[1])
    sp, ns = spec_split(U, over_pos, got)
    res(feature, "%s 骨の位置（%d 本 × %d フレーム f%d〜%d）" % (label, len(idx), len(frames), f0, f1), "USD の骨（ワールド）",
        "Sequencer で評価した骨", "%.5f cm" % pos_w[0], True if not over_pos else "spec" if not ns else False,
        "最大: %s。基準超え %d / %d（うち UE の局所回転がほぼ 180° の骨の下 %d: %s）" % (pos_w[1], len(over_pos), len(idx) * len(frames), len(sp), sp[:3]))
    sp, ns = spec_split(U, over_rot, got)
    res(feature, "%s 骨の回転（バインドからの変化）" % label, "", "", "%.5f°" % rot_w[0], True if not over_rot else "spec" if not ns else False,
        "最大: %s。基準超え %d（うち UE の局所回転がほぼ 180° の骨の下 %d）" % (rot_w[1], len(over_rot), len(sp)))
    res(feature, "%s 変形した点（%d 点 × %d フレーム）" % (label, nskin, len(frames)), "USD の骨で変形", "UE の骨で変形",
        "%.5f cm" % def_w[0], def_w[0] <= TOL_DEFORM_CM,
        "同じ USD の点・重み（pxr の線形ブレンド）。UE の頂点・重みそのものは Python で読めない（頂点数 USD %d / UE %s。モーフは含めない）。最大: %s"
        % (nskin, R.get("vertices"), def_w[1]))
    if ctrl is not None:
        import re
        cj = json.load(open(os.path.join(STOCKS, "stocks", SID_NOW[0], "controls.json"), encoding="utf-8"))
        want = len(set(x["joint"] for x in cj["controls"] if x.get("curves")))     # 同じ骨の複数の形は 1 つのコントロールにまとめる
        logs = " / ".join(ctrl.get("logs", []))
        m = re.search(r"形のあるコントロール (\d+) 個・ボーン (\d+) 本", logs)
        got_n = int(m.group(1)) if m else None
        res(feature, "%s コントロール（形のあるもの）" % label, "%d（controls.json %d 個の骨ごと）" % (want, len(cj["controls"])),
            got_n, (got_n - want) if got_n is not None else "", got_n == want and "ベイクしました" in logs, logs[:200])
    return per_frame_pos


# ---------------------------------------------------------------- カメラ
def usd_cameras(stage, frames):
    """カメラごと・フレームごと: 位置（UE cm）・前方・上方（UE）・焦点と絞り（mm）・投影・正投影の幅（cm）・クリップ（cm）。
    USD のレンズの単位は「シーン単位の 1/10」（UsdGeomCamera の仕様: mm 換算 = 値 × metersPerUnit × 100）"""
    from pxr import Usd, UsdGeom
    P, N = stage_conv(stage)
    mpu = UsdGeom.GetStageMetersPerUnit(stage) or 0.01
    lens_mm = mpu * 100.0
    out = {}
    for prim in stage.Traverse():
        if not prim.IsA(UsdGeom.Camera):
            continue
        cam = UsdGeom.Camera(prim)
        rows = {}
        for f in frames:
            t = Usd.TimeCode(f)
            W = UsdGeom.XformCache(t).GetLocalToWorldTransform(prim)
            fwd = N(norm(tuple(-W[2][k] for k in range(3))))
            up = N(norm(tuple(W[1][k] for k in range(3))))
            clip = cam.GetClippingRangeAttr().Get(t)
            rows[f] = {"pos": P(W.ExtractTranslation()), "fwd": fwd, "up": up,
                       "focal": cam.GetFocalLengthAttr().Get(t) * lens_mm,
                       "hap": cam.GetHorizontalApertureAttr().Get(t) * lens_mm,
                       "vap": cam.GetVerticalApertureAttr().Get(t) * lens_mm,
                       "proj": cam.GetProjectionAttr().Get(t),
                       "ortho_w": cam.GetHorizontalApertureAttr().Get(t) * mpu * 10.0,       # 1/10 単位 → cm
                       "clip": (clip[0] * mpu * 100.0, clip[1] * mpu * 100.0) if clip else None}
        out[prim.GetName()] = rows
    return out


def poll_frames(work, frames, tag, read_call, moved):
    """フレームごとに Sequencer を進め、read_call（ファイルに書く Unreal の関数呼び出しの書式）で読む。
    時刻が合い、moved(前, 今) が真になる（動くはずのものが動いた）まで待つ"""
    got = {}
    with Foreground() as fg:
        for k, f in enumerate(frames):
            ue("print(acc_set(%d))" % f, timeout=60)
            out = os.path.join(work, "%s_%d.json" % (tag, f))
            prev = got.get(frames[k - 1]) if k else None
            for n_try in range(80):
                time.sleep(0.15)
                d = ue_json(read_call % out, out, timeout=120)
                if int(d["time"]) == f and (prev is None or moved(prev, d, f)):
                    break
                if n_try % 10 == 9:
                    fg.front()
                    ue("print(acc_set(%d))" % f, timeout=60)
            else:
                raise RuntimeError("f%d に進まない（時刻 %s）" % (f, d["time"]))
            got[f] = d
    return got


def step_camera(work, sid, label):
    from pxr import Usd
    stage = Usd.Stage.Open(os.path.join(STOCKS, "stocks", sid, "stock.usdc"))
    f0, f1 = int(stage.GetStartTimeCode()), int(stage.GetEndTimeCode())
    frames = list(range(f0, f1 + 1)) if f1 > f0 else [f0]
    ref = usd_cameras(stage, frames)
    if len(ref) != 1:
        raise RuntimeError("カメラが %d 個" % len(ref))
    cname, R = list(ref.items())[0]
    def key(r):
        return (r["pos"], r["ortho_w"], r["focal"])
    animated = any(key(R[f]) != key(R[frames[0]]) for f in frames)
    moving = {f: key(R[f]) != key(R[frames[k - 1]]) for k, f in enumerate(frames) if k}

    def moved(prev, d, f):
        """位置・正投影の幅・焦点のどれかが前のフレームから変わるはずなら、UE でも変わるまで待つ"""
        if not moving.get(f):
            return True
        if not prev["cams"] or not d["cams"]:
            return False
        a, b = prev["cams"][0], d["cams"][0]
        return (a["world"][3], a["ortho_width"], a.get("focal")) != (b["world"][3], b["ortho_width"], b.get("focal"))
    ue_load()
    ue_setup(sid)
    try:
        if animated:
            so = ue("print(acc_seq_open(False))").strip()
            if "OK" not in so:
                raise RuntimeError(so)
            got = poll_frames(work, frames, "ue_cam_%s" % sid, "acc_cam_now(%r)", moved)
        else:
            p = os.path.join(work, "ue_cam_%s.json" % sid)
            d = ue_json("acc_cam_now(%r)" % p, p)
            got = {frames[0]: d}
            frames = frames[:1]
    finally:
        print(ue_close())
    w = {"pos": (0.0, ""), "ang": (0.0, ""), "focal": 0.0, "sensor": 0.0, "px": 0.0, "ortho": 0.0, "clip": (0.0, "")}
    projs = set()
    for f in frames:
        cams = got[f]["cams"]
        if len(cams) != 1:
            raise RuntimeError("UE のカメラが %d 個（f%d）" % (len(cams), f))
        C, E = cams[0], R[f]
        M = C["world"]
        pos = (M[3][0], M[3][1], M[3][2])
        e = math.dist(pos, E["pos"])
        if e > w["pos"][0]:
            w["pos"] = (e, "f%d UE %s / 元 %s" % (f, [round(x, 3) for x in pos], [round(x, 3) for x in E["pos"]]))
        a = max(angle_deg(M[0][:3], E["fwd"]), angle_deg(M[2][:3], E["up"]))     # UE のカメラは +X が前・+Z が上
        if a > w["ang"][0]:
            w["ang"] = (a, "f%d" % f)
        ortho = "ORTHO" in C["projection"].upper()
        projs.add((ortho, E["proj"]))
        if ortho:
            w["ortho"] = max(w["ortho"], abs(C["ortho_width"] - E["ortho_w"]))
        elif "focal" in C:
            w["focal"] = max(w["focal"], abs(C["focal"] - E["focal"]))
            w["sensor"] = max(w["sensor"], abs(C["sensor"][0] - E["hap"]), abs(C["sensor"][1] - E["vap"]))
            # 1920 px 幅の画面の端の点の投影差（水平の画角の差）
            tu = E["hap"] / (2 * E["focal"])
            te = C["sensor"][0] / (2 * C["focal"])
            w["px"] = max(w["px"], 960.0 * abs(te / tu - 1.0))
        if E["clip"] and not ortho and C.get("override_custom_near_clipping_plane"):
            w["clip"] = max(w["clip"], (abs(C["custom_near_clipping_plane"] - E["clip"][0]), "近い面 f%d" % f))
    proj_ok = all((o and p == "orthographic") or (not o and p == "perspective") for o, p in projs)
    res("カメラ", "%s 投影の種類" % label, sorted(set(p for _o, p in projs)), sorted(set("ortho" if o else "persp" for o, _p in projs)), "",
        proj_ok)
    res("カメラ", "%s 位置（%d フレーム）" % (label, len(frames)), "", "", "%.5f cm" % w["pos"][0], w["pos"][0] <= TOL_POS_CM, w["pos"][1])
    res("カメラ", "%s 向き（前・上）" % label, "", "", "%.5f°" % w["ang"][0], w["ang"][0] <= TOL_ANG_DEG, w["ang"][1])
    if any(o for o, _p in projs):
        res("カメラ", "%s 正投影の幅" % label, round(R[frames[0]]["ortho_w"], 4), round(got[frames[0]]["cams"][0]["ortho_width"], 4),
            "%.5f cm" % w["ortho"], w["ortho"] <= TOL_POS_CM, "USD の水平の絞り × 1/10 単位")
    else:
        res("カメラ", "%s 焦点距離" % label, round(R[frames[0]]["focal"], 4), round(got[frames[0]]["cams"][0]["focal"], 4),
            "%.5f mm" % w["focal"], w["focal"] <= 0.01)
        res("カメラ", "%s センサー（幅・高さ）" % label, [round(R[frames[0]]["hap"], 4), round(R[frames[0]]["vap"], 4)],
            [round(x, 4) for x in got[frames[0]]["cams"][0]["sensor"]], "%.5f mm" % w["sensor"], w["sensor"] <= 0.01)
        res("カメラ", "%s 画面の端の投影（1920 px）" % label, "", "", "%.4f px" % w["px"], w["px"] <= 1.0)
    return got


# ---------------------------------------------------------------- ライト
def step_light(work, sid, label):
    sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
    from stock_paste_usd import lights as L
    LJ = json.load(open(os.path.join(STOCKS, "stocks", sid, "lights.json"), encoding="utf-8"))
    ue_load()
    ue_setup(sid)
    try:
        d = ue_json("acc_lights(%r)" % os.path.join(work, "ue_lights_%s.json" % sid), os.path.join(work, "ue_lights_%s.json" % sid))
    finally:
        print(ue_close())
    k = (LJ.get("meters_per_unit") or 1.0) * 100.0
    zup = (LJ.get("up_axis") or "Z") == "Z"
    P = (lambda p: (p[0] * k, -p[1] * k, p[2] * k)) if zup else (lambda p: (p[0] * k, p[2] * k, p[1] * k))
    Nv = (lambda v: (v[0], -v[1], v[2])) if zup else (lambda v: (v[0], v[2], v[1]))
    by = {}
    for r in d["lights"]:
        by.setdefault(r["actor"], []).append(r)
    w = {"pos": (0.0, ""), "dir": (0.0, ""), "int": (0.0, ""), "col": (0.0, ""), "cone": (0.0, ""), "size": (0.0, "")}
    missing = []
    for l in LJ["lights"]:
        cand = [v for a, v in by.items() if a == l["name"] or a.startswith(l["name"] + "_") or a.endswith(l["name"])]
        if not cand or len(cand[0]) != 1:
            missing.append(l["name"])
            continue
        U = cand[0][0]
        M = U["world"]
        W = l["world"][0][1]          # [[時刻, 行列], ...]。動かないライトは 1 つ
        pos = P((W[3][0], W[3][1], W[3][2]))
        e = math.dist((M[3][0], M[3][1], M[3][2]), pos)
        if e > w["pos"][0]:
            w["pos"] = (e, l["name"])
        if l["type"] != "sphere" or l.get("spot"):
            a = angle_deg(M[0][:3], Nv(norm((-W[2][0], -W[2][1], -W[2][2]))))   # UsdLux は −Z、UE は +X に照らす
            if a > w["dir"][0]:
                w["dir"] = (a, l["name"])
        exp = L.unreal_values(l)["intensity"] * (0.5 if l["type"] in ("rect", "disk") else 1.0)   # host_unreal.RECT_CD_SCALE（実測）
        rel = abs(U["intensity"] - exp) / exp if exp else abs(U["intensity"])
        if rel > w["int"][0]:
            w["int"] = (rel, "%s UE %.4g / 期待 %.4g" % (l["name"], U["intensity"], exp))
        fc = l.get("final_color") or l["color"]
        mx = max(fc) or 1.0
        uc = [srgb_decode(c / 255.0) for c in U["color"]]      # UE の light_color は 8 bit の sRGB（FColor）
        de = delta_e76([c / mx for c in fc], uc)
        if de > w["col"][0]:
            w["col"] = (de, "%s UE %s（線形 %s）/ 元 %s" % (l["name"], U["color"], [round(c, 4) for c in uc], [round(c / mx, 4) for c in fc]))
        if l.get("spot") and "outer_cone_angle" in U:
            inner, outer = L.spot_inner_outer(l["spot"])
            ca = max(abs(U["outer_cone_angle"] - outer), abs(U.get("inner_cone_angle", inner) - inner))
            if ca > w["cone"][0]:
                w["cone"] = (ca, "%s UE %.3f/%.3f / 元 %.3f/%.3f" % (l["name"], U.get("inner_cone_angle"), U["outer_cone_angle"], inner, outer))
        if l["type"] == "rect" and "source_width" in U:
            sz = max(abs(U["source_width"] - l["width"] * k), abs(U["source_height"] - l["height"] * k))
        elif l["type"] == "sphere" and "source_radius" in U:
            sz = abs(U["source_radius"] - l["radius"] * k)
        else:
            sz = 0.0
        if sz > w["size"][0]:
            w["size"] = (sz, l["name"])
    n = len(LJ["lights"])
    res("ライト", "%s 数" % label, n, n - len(missing), len(missing), not missing, str(missing))
    res("ライト", "%s 位置" % label, "", "", "%.5f cm" % w["pos"][0], w["pos"][0] <= TOL_POS_CM, w["pos"][1])
    res("ライト", "%s 向き" % label, "", "", "%.5f°" % w["dir"][0], w["dir"][0] <= TOL_ANG_DEG, w["dir"][1])
    res("ライト", "%s 強さ（cd / lux）" % label, "lights.unreal_values（面光源は ×0.5）", "", "%.4f%%" % (w["int"][0] * 100),
        w["int"][0] <= 0.01, "換算は製品の式（過去のレンダー比較 lights_unreal.md: 比 0.997〜1.023）。最大: " + w["int"][1])
    res("ライト", "%s 色（温度込み・最大 1 に正規化）" % label, "", "", "ΔE76 %.3f" % w["col"][0], w["col"][0] < 1.0, w["col"][1])
    res("ライト", "%s スポットの円錐（度）" % label, "", "", "%.4f°" % w["cone"][0], w["cone"][0] <= TOL_ANG_DEG, w["cone"][1])
    res("ライト", "%s 大きさ（面・球）" % label, "", "", "%.5f cm" % w["size"][0], w["size"][0] <= TOL_POS_CM, w["size"][1])
    return d


# ---------------------------------------------------------------- 色・材質
def lin_to_lab(c):
    """線形 Rec.709（D65）→ CIE Lab（D65）。sRGB の行列（IEC 61966-2-1）と CIE の式"""
    r, g, b = c[:3]
    X = 0.4124 * r + 0.3576 * g + 0.1805 * b
    Y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    Z = 0.0193 * r + 0.1192 * g + 0.9505 * b
    Xn, Yn, Zn = 0.95047, 1.0, 1.08883

    def fx(t):
        return t ** (1.0 / 3.0) if t > (6.0 / 29.0) ** 3 else t / (3 * (6.0 / 29.0) ** 2) + 4.0 / 29.0
    fX, fY, fZ = fx(X / Xn), fx(Y / Yn), fx(Z / Zn)
    return (116 * fY - 16, 500 * (fX - fY), 200 * (fY - fZ))


def srgb_decode(v):
    """sRGB の符号化値 → 線形（IEC 61966-2-1）"""
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def delta_e76(a, b):
    return math.dist(lin_to_lab(a), lin_to_lab(b))


def _v(P, d=None):
    if not P:
        return d
    v = P.get("value", d)
    return v


def step_material(work, sid, label):
    MJ = json.load(open(os.path.join(STOCKS, "stocks", sid, "materials.json"), encoding="utf-8"))
    v1 = MJ.get("materials") or {}
    ue_load()
    ue_setup(sid)
    try:
        d = ue_json("acc_materials(%r)" % os.path.join(work, "ue_mats_%s.json" % sid), os.path.join(work, "ue_mats_%s.json" % sid))
    finally:
        print(ue_close())
    rows = {"base": (0.0, ""), "metal": (0.0, ""), "rough": (0.0, ""), "spec": (0.0, ""), "emis": (0.0, ""), "emis_hue": (0.0, "")}
    checked, graph, unmatched, tex_bad, tex_n, skipped_base, out_gamut = 0, [], [], [], 0, [], []
    for uname, U in d["materials"].items():
        key = None
        for k, cm in v1.items():
            if same_material(k, uname) or same_material(cm.get("name", ""), uname):
                key = k
                break
        if key is None:
            unmatched.append(uname)
            continue
        cm = v1[key]
        if U.get("parent") != "M_StockPasteUSD_v3" and U.get("parent") != "M_StockPasteUSD_Character_v3":
            graph.append(uname)
            continue
        checked += 1
        S_, V_, T_ = U["scalar"], U["vector"], U["texture"]
        transmissive = float(_v(cm.get("transmission_weight"), 0.0) or 0.0) > 0
        if transmissive:
            skipped_base.append(uname)
        elif not (cm.get("base_color") or {}).get("tex") and _v(cm.get("base_color")) is not None:
            bc = [x * float(_v(cm.get("base_weight"), 1.0)) for x in _v(cm.get("base_color"))]     # 見た目の色 = 重み × 色
            if min(bc) < 0:
                # 元の色が Rec.709 の外（負の成分。広い色域の色を Rec.709 にしたもの）: UE の基本色は負を持てないので 0 に切る（製品の vec）
                out_gamut.append("%s %s" % (uname, [round(x, 4) for x in bc]))
                bc = [max(0.0, x) for x in bc]
            de = delta_e76(bc, V_["BaseColor"])
            if de > rows["base"][0]:
                rows["base"] = (de, "%s UE %s / 元 %s" % (uname, [round(x, 4) for x in V_["BaseColor"][:3]], [round(x, 4) for x in bc]))
        for k_, pn, row in (("metalness", "Metal", "metal"), ("specular_roughness", "Rough", "rough")):
            P = cm.get(k_) or {}
            if P.get("tex") or P.get("value") is None:
                continue
            v = P["value"]
            v = float(v[0] if isinstance(v, (list, tuple)) else v)
            e = abs(S_.get(pn, 0.0) - v) / max(abs(v), 1e-6) if v else abs(S_.get(pn, 0.0))
            if e > rows[row][0]:
                rows[row] = (e, "%s UE %.4f / 元 %.4f" % (uname, S_.get(pn, 0.0), v))
        # スペキュラー: UE は F0 = 0.08 × Specular（Specular 0.5 = 4%）
        ior = float(_v(cm.get("specular_ior"), 1.5) or 1.5)
        sw = _v(cm.get("specular_weight"), 1.0)
        sw = float(sw[0] if isinstance(sw, (list, tuple)) else sw)
        sc = _v(cm.get("specular_color"), [1, 1, 1])
        sc = 0.2126 * sc[0] + 0.7152 * sc[1] + 0.0722 * sc[2] if isinstance(sc, (list, tuple)) else float(sc)
        if not (cm.get("specular_weight") or {}).get("tex"):
            exp = max(0.0, min(1.0, sw * sc * ((ior - 1) / (ior + 1)) ** 2 / 0.08))
            e = abs(S_.get("Specular", 0.5) - exp)
            if e > rows["spec"][0]:
                rows["spec"] = (e, "%s UE %.4f / 元 %.4f" % (uname, S_.get("Specular", 0.5), exp))
        ew = float(_v(cm.get("emission_weight"), 0.0) or 0.0)
        if ew > 0 and not (cm.get("emission_color") or {}).get("tex"):
            ec = [c * ew * 683.0 for c in _v(cm.get("emission_color"), [1, 1, 1])]      # 画像の値 1 = 683 nit（lights.K_LM と同じ尺度）
            got = V_["Emissive"][:3]
            e = max(abs(g - x) / max(x, 1e-6) for g, x in zip(got, ec) if x > 1e-6)
            if e > rows["emis"][0]:
                rows["emis"] = (e, "%s UE %s / 元 %s" % (uname, [round(x, 3) for x in got], [round(x, 3) for x in ec]))
        # 画像: 色の画像は sRGB、データ（金属・粗さ・不透明度・法線）はリニア、法線は TC_NORMALMAP と緑の反転
        for k_, pn, color in (("base_color", "BaseColor", True), ("emission_color", "Emissive", True), ("metalness", "Metal", False),
                              ("specular_roughness", "Rough", False), ("opacity", "Opacity", False), ("normal", "Normal", False)):
            T = (cm.get(k_) or {}).get("tex")
            if not T:
                continue
            tex_n += 1
            t = T_.get(pn + "Tex")
            if not t or S_.get(pn + "UseTex", 0.0) != 1.0:
                tex_bad.append("%s %s: 画像なし" % (uname, pn))
                continue
            want_srgb = color and (T.get("cs") or "srgb").lower() in ("srgb", "srgb_texture", "sRGB".lower())
            if bool(t["srgb"]) != bool(want_srgb):
                tex_bad.append("%s %s: sRGB %s（期待 %s）" % (uname, pn, t["srgb"], want_srgb))
            if k_ == "normal":
                if "NORMALMAP" not in t["compression"]:
                    tex_bad.append("%s 法線の圧縮 %s" % (uname, t["compression"]))
                if bool(t.get("flip_green")) != (not bool((cm.get("normal") or {}).get("flip_y"))):    # UE は DirectX 形式。OpenGL（flip_y なし）は緑を反転
                    tex_bad.append("%s 法線の緑の反転 %s" % (uname, t.get("flip_green")))
            src = (t.get("source") or "").replace("/", "\\").lower()
            if src and not src.startswith(TEST_ROOT.lower()):
                tex_bad.append("%s %s: 読み込み元がテストの外 %s" % (uname, pn, src))
    res("材質", "%s 照合した材質" % label, len(d["materials"]), checked, "", None if not checked else not unmatched,
        "共通の親の材質 %d・個別のグラフ（SSS・層など。値はグラフの中で Python から読めない）%d %s・対応なし %s"
        % (checked, len(graph), graph[:4], unmatched[:4]))
    res("材質", "%s 基本色" % label, "重み × 色", "BaseColor", "ΔE76 %.4f" % rows["base"][0], rows["base"][0] < 1.0, rows["base"][1] + "（透過の材質は見た目の色が透過で決まるので除く: %s）" % skipped_base)
    res("材質", "%s 基本色が Rec.709 の外（負の成分）" % label, len(out_gamut), "", "", "spec" if out_gamut else True,
        "UE の基本色は負の値を持てない（0 に切った値と比べて上の行に含めた）: %s" % out_gamut[:3])
    res("材質", "%s 金属" % label, "", "", "%.4f%%" % (rows["metal"][0] * 100), rows["metal"][0] <= 0.01, rows["metal"][1])
    res("材質", "%s 粗さ" % label, "", "", "%.4f%%" % (rows["rough"][0] * 100), rows["rough"][0] <= 0.01, rows["rough"][1])
    res("材質", "%s スペキュラー（F0 = 0.08 × Specular）" % label, "", "", "%.5f" % rows["spec"][0], rows["spec"][0] <= 0.005, rows["spec"][1])
    res("材質", "%s 発光（683 nit / 重み 1）" % label, "", "", "%.4f%%" % (rows["emis"][0] * 100), rows["emis"][0] <= 0.01, rows["emis"][1])
    res("材質", "%s 画像の設定（色空間・法線）" % label, tex_n, tex_n - len(tex_bad), len(tex_bad), not tex_bad, str(tex_bad[:4]))
    return d


# ---------------------------------------------------------------- 頂点キャッシュ
def step_geocache(work, sid, label):
    from pxr import Usd, UsdGeom
    pcs = [f for f in os.listdir(os.path.join(STOCKS, "stocks", sid)) if f.startswith("pointcache_") and f.lower().endswith((".usd", ".usdc", ".usda"))]
    ue_load()
    ue_setup(sid)
    try:
        d = ue_json("acc_geocache(%r)" % os.path.join(work, "ue_gc_%s.json" % sid), os.path.join(work, "ue_gc_%s.json" % sid))
    finally:
        print(ue_close())
    st = Usd.Stage.Open(os.path.join(STOCKS, "stocks", sid, pcs[0]))
    meshes = [p for p in st.Traverse() if p.IsA(UsdGeom.Mesh) and UsdGeom.Mesh(p).GetPointsAttr().GetNumTimeSamples() > 1]
    ts = UsdGeom.Mesh(meshes[0]).GetPointsAttr().GetTimeSamples() if meshes else []
    fps = st.GetTimeCodesPerSecond()
    c = d["caches"]
    res("頂点キャッシュ", "%s Geometry Cache の数" % label, len(meshes), len(c), len(c) - len(meshes), len(c) == len(meshes), "USD %s" % pcs)
    if c and ts:
        n_usd = len(ts)
        n_ue = c[0]["frames"]
        res("頂点キャッシュ", "%s フレーム数" % label, n_usd, n_ue, n_ue - n_usd, n_ue == n_usd, "USD の時刻 %g〜%g @ %g fps" % (ts[0], ts[-1], fps))
        dur = (ts[-1] - ts[0]) / fps
        res("頂点キャッシュ", "%s 長さ（秒）" % label, round(dur, 5), round(c[0]["duration"], 5), round(c[0]["duration"] - dur, 5),
            abs(c[0]["duration"] - dur) <= 0.5 / fps, "差は 1 フレームの半分以内を合格")
    res("頂点キャッシュ", "%s 全点の位置" % label, "", "", "", None,
        "UE 5.7 の Python から Geometry Cache のデコード後の頂点を読む API が無い（GeometryCacheComponent は時間・フレーム数のみ）")
    return d


W_EPS = 1e-3     # 回転の四元数の |w| がこれ未満（ほぼ 180°）: UE はアニメの回転を w を省いた単精度（x, y, z）で持ち、
                  # w = √(1−x²−y²−z²) で戻すので、ここで最大 約 2√ε rad（ε = 1.19e-7 → 0.04°）落ちる（2026-12-19 実測: R_pelvis f164 |w| 8e-5 で 0.014°）


def ue_local_w(got, f, name, parent):
    """UE の骨の局所回転（親に対する。評価した骨のワールド行列から）の四元数の |w|。UE のルートは軸の変換を含むので USD の局所回転とは違う"""
    W = gfm(got[f][name])
    if parent:
        W = W * gfm(got[f][parent]).GetInverse()
    W = W.RemoveScaleShear()
    return abs(W.ExtractRotationQuat().GetReal())


def spec_split(U, overs, got):
    """基準を超えたもの (フレーム, 骨番号, 値) を、自分か親の UE の局所回転が |w| < W_EPS のもの（UE の格納形式の制限）とそれ以外に分ける"""
    joints = U["joints"]
    cache = {}
    spec, other = [], []
    for f, i, v in overs:
        path = joints[i].split("/")
        ws = []
        for k in range(1, len(path) + 1):
            n = path[k - 1]
            p = path[k - 2] if k > 1 else None
            key = (f, n)
            if key not in cache:
                cache[key] = ue_local_w(got, f, n, p) if n in got[f] and (p is None or p in got[f]) else 1.0
            ws.append(cache[key])
        (spec if min(ws) < W_EPS else other).append("%s f%d %.4f" % (path[-1][-14:], f, v))
    return spec, other


STEPS = {
    "skin": lambda w: step_skin(w, "20261214_215153_7c92e7", "実リグ（Maya・アニメのみ）", False, "スキン＋骨"),
    "skinP": lambda w: step_skin(w, "20261217_152852_273585", "実リグ P（元のアニメのトラック）", False, "スキン＋骨"),
    "camera": lambda w: [step_camera(w, "20261217_074710_656750", "動くカメラ shotcam（Blender・35 mm）"),
                         step_camera(w, "20261217_075302_055480", "正投影（Blender 700 cm）"),
                         step_camera(w, "20261217_075418_051239", "正投影（Maya）"),
                         step_camera(w, "20261217_075447_b6955d", "正投影の幅のアニメ（Maya 1200→600 cm）")],
    "light": lambda w: step_light(w, "20261217_073501_2e11f3", "点・スポット・面・平行（Blender）"),
    "material": lambda w: [step_material(w, "20261216_231909_bd584d", "動物園（Maya）"),
                           step_material(w, "20261217_152852_273585", "実リグ P")],
    "geocache": lambda w: step_geocache(w, "20261217_084209_19d88d", "final_blender の pc_wave"),
    "control": lambda w: step_skin(w, "20261217_152852_273585", "実リグ P（Control Rig のトラックだけで）", True, "Control Rig"),
}


def main(argv):
    out = None
    if "--out" in argv:
        i = argv.index("--out")
        out = argv[i + 1]
        argv = argv[:i] + argv[i + 2:]
    work = out or os.path.join(TEST_ROOT, "ue57_accuracy", "run_%s" % time.strftime("%Y%m%d_%H%M%S"))
    os.makedirs(work, exist_ok=True)
    steps = argv or ["model", "skin", "control", "camera", "light", "material", "geocache"]
    for s in steps:
        t0 = time.time()
        try:
            if s == "model":
                step_model(work, "20261216_231909_bd584d", "動物園（Maya）")
                step_model(work, "20261217_084209_19d88d", "final_blender（Blender）")
            else:
                STEPS[s](work)
        except Exception as e:
            import traceback
            traceback.print_exc()
            res(s, "測定", "", "", "", None, "エラー: %r" % e)
        print("-- %s %.1fs" % (s, time.time() - t0))
    with open(os.path.join(work, "results.json"), "w", encoding="utf-8") as f:
        json.dump(RESULTS, f, ensure_ascii=False, indent=1)
    print("結果:", os.path.join(work, "results.json"))
    return 0 if all(r["合否"] in ("合格", "仕様の制限") for r in RESULTS) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
