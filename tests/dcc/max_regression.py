# -*- coding: utf-8 -*-
"""3ds Max の回帰テスト（3dsmaxbatch で流す。ユーザーの Max は使わない）
  3dsmaxbatch tests/dcc/max_regression.py   （結果は環境変数 SPU_REG_OUT のファイル）
一覧は tests/REGRESSION.md"""
import os
from pymxs import runtime as rt

__reg_file__ = os.environ.get("SPU_REG_FILE") or os.path.abspath(__file__)
exec(open(os.path.join(os.path.dirname(__reg_file__), "_reg.py"), encoding="utf-8").read())
core, host = reg_load("max")
R = Reg("max")
TEX = os.path.join(os.path.dirname(REG_STOCKS), "zoo", "tex")


def fresh():
    rt.resetMaxFile(rt.name("noPrompt"))


def paste(sid):
    st = core.get_stock(sid)
    assert st is not None, "テスト用ストックがありません: %s" % sid
    return core.paste_stock(st, quiet=True)


def _bmp():
    png = sorted(f for f in os.listdir(TEX) if f.endswith(".png"))[0]
    return rt.Bitmaptexture(filename=os.path.join(TEX, png))


# X01 / レビュー 12-17 No.8: 強さ 0 のバンプ・法線マップが 1.0 で渡っていた
def x01():
    out = []
    cm = {}
    b2 = rt.ai_bump2d(bump_height=0.0)
    for pn in ("bump_map_shader", "bump_map"):     # 画像を入れる口（版で名前が違う）
        try:
            setattr(b2, pn, _bmp())
            break
        except Exception:
            continue
    host._bump(b2, 1.0, cm)
    out.append(("ai_bump2d", cm.get("bump", {}).get("depth")))
    cm = {}
    host._bump(rt.Normal_Bump(normal_map=_bmp(), mult_spin=0.0), 1.0, cm)
    out.append(("Normal_Bump", cm.get("normal", {}).get("strength")))
    cm = {}
    host._bump(rt.Normal_Bump(normal_map=_bmp(), mult_spin=0.5), 1.0, cm)
    out.append(("Normal_Bump0.5", cm.get("normal", {}).get("strength")))
    assert out[0][1] == 0.0 and out[1][1] == 0.0 and abs(out[2][1] - 0.5) < 1e-6, out
    return str(out)
R.run("X01_bump_zero", x01)


# X02 / P3: OpenPBR_Material を Arnold で描くと発光が 2.09 倍（477.7 nit/単位で入れる）
def x02():
    fresh()
    try:
        rt.renderers.current = rt.Arnold()
    except Exception:
        return "Arnold が無いので省略"
    v = host._opbr_nits_per_unit()
    assert abs(v - 477.67) < 0.1, v
R.run("X02_openpbr_arnold_nits", x02)


def _cam():
    cs = [o for o in rt.objects if rt.superClassOf(o) == rt.camera]
    assert cs, "カメラが無い"
    return cs[0]


def _ortho_width_m(c, t):
    import math
    with rt.at_time(t) if hasattr(rt, "at_time") else _Dummy():
        pass
    td = rt.execute("fn _spuTd c t = (at time t c.baseObject.targetDistance)")(c, t)
    fov = rt.execute("fn _spuFov c t = (at time t c.fov)")(c, t)
    return 2.0 * td * math.tan(math.radians(fov) / 2.0) * float(rt.units.decodeValue("1m") and 1.0) / _m()


class _Dummy(object):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _m():
    """システム単位での 1 m"""
    return float(rt.units.decodeValue("1m"))


# X03 / P6-2: 正投影カメラ（Maya 幅 1200 cm）を物理カメラ（FOV 178°）で貼っていた → Free カメラ・ortho・幅 12 m
def x03():
    fresh()
    paste("20261217_075418_051239")
    c = _cam()
    assert bool(rt.execute("fn _spuOrtho c = c.baseObject.orthoProjection")(c)), "orthoProjection がオフ: %s" % rt.classOf(c)
    w = _ortho_width_m(c, 0)
    assert abs(w - 12.0) < 0.01, "幅 %.4f m" % w
    return "%s 幅 %.3f m" % (rt.classOf(c), w)
R.run("X03_ortho_camera_paste", x03)


# X04 / P7-1: Max の USD 読み込みは頂点キャッシュを読まない → PC2 と Point Cache 修飾子
def x04():
    fresh()
    paste("20261217_072624_3ce27b")
    mods = [str(rt.classOf(m)) for o in rt.objects for m in o.modifiers]
    assert any("Point_Cache" in m or "PointCache" in m for m in mods), "Point Cache が無い: %s" % mods
R.run("X04_point_cache", x04)


# X05 / v4.1.1 の確認: Maya の動く球 1 つ（10 フレームで ty 3 cm）→ 30 fps の Max で 12.5 フレーム目に 3 cm
def x05():
    fresh()
    paste("20261219_110515_8ef0f0")
    s = rt.getNodeByName("maya_check_sphere")
    assert s is not None, "貼れていない"
    z0 = float(rt.execute("fn _spuZ s t = (at time t s.pos.z)")(s, rt.execute("1.25f")))
    z1 = float(rt.execute("fn _spuZ2 s t = (at time t s.pos.z)")(s, rt.execute("12.5f")))
    cm = z1 / _m() * 100.0
    assert abs(z0) < 1e-4 and abs(cm - 3.0) < 0.01, (z0, cm)
R.run("X05_maya_anim_into_30fps", x05)

# X06: 実リグ（280 本・212 フレーム・24 fps）を 30 fps の Max に貼り、選んだ骨のワールド位置（m）を書き出す。
#      24 fps の f フレーム = Max の f × 30 / 24 フレーム（時間で合わせる貼り方。X05 と同じ）
def x06():
    import json
    ref = json.load(open(os.environ["SPU_REG_RIGREF"], encoding="utf-8"))
    fresh()
    paste(os.environ.get("SPU_REG_RIGSTOCK", "20261214_215153_7c92e7"))
    fps = float(rt.frameRate)
    m = _m()
    getpos = rt.execute("fn _spuRigPos n t = (at time t n.transform.pos)")
    pick = {}
    for J in ref["joints"].values():
        n = J["name"]
        node = rt.getNodeByName(n)
        if node is None:
            node = next((o for o in rt.objects if str(o.name).split(":")[-1] == n), None)
        if node is not None:
            pick[n] = node
    got = {}
    for f in ref["frames"]:
        t = rt.execute("%.6ff" % (f * fps / 24.0))
        got[str(f)] = {n: [float(c) / m for c in (lambda p: (p.x, p.y, p.z))(getpos(o, t))] for n, o in pick.items()}
    json.dump(got, open(os.environ["SPU_REG_RIGOUT"], "w", encoding="utf-8"))
    return "書き出し %d 本・%g fps" % (len(pick), fps)
if os.environ.get("SPU_REG_RIGREF"):
    R.run("X06_rig_motion_dump", x06)


# X07: 頂点キャッシュ（Blender の波 441 頂点・24 fps）を 30 fps の Max に貼り（PC2 と Point Cache 修飾子）、
#      フレームごとの頂点のワールド位置（m）を書き出す。24 fps の f = Max の f × 30 / 24（比べるのは実行役の pc_compare）
def x07():
    import json
    ref = json.load(open(os.environ["SPU_REG_PCREF"], encoding="utf-8"))
    fresh()
    paste(os.environ["SPU_REG_PCSTOCK"])
    fps = float(rt.frameRate)
    m = _m()
    verts = rt.execute("fn _spuVerts o t = (at time t (local tm = snapshotAsMesh o; for i in 1 to tm.numverts collect (getVert tm i)))")
    geo = rt.execute("fn _spuIsGeo o = (superClassOf o == GeometryClass)")
    got = {}
    for n in ref["meshes"]:
        # Max は入れ物（Point）と形が同じ名前になるので、形の方は "pc_wave001" のように番号が付く
        import re as _re
        nodes = [o for o in rt.objects if _re.match(_re.escape(n) + r"\d*$", str(o.name).split(":")[-1]) and geo(o)]
        assert nodes, "メッシュが無い: %s" % n
        row = got.setdefault(n, {})
        for f in ref["frames"]:
            t = rt.execute("%.6ff" % (f * fps / 24.0))
            row[str(f)] = [[float(p.x) / m, float(p.y) / m, float(p.z) / m] for p in verts(nodes[0], t)]
    json.dump(got, open(os.environ["SPU_REG_PCOUT"], "w", encoding="utf-8"))
    return "書き出し %d メッシュ・%g fps" % (len(got), fps)
if os.environ.get("SPU_REG_PCREF"):
    R.run("X07_point_cache_dump", x07)


# X08: 動きだけ貼る（P7 で nkey で探せない・ボーンの回転が 2 倍だった）。実リグを貼ってキーを消してから、
#      動きだけのストック（SPU_REG_ANIMSTOCK）を貼り、選んだ骨のワールド位置（m）を書き出す（基準は元の実リグの USD）
def x08():
    import json
    ref = json.load(open(os.environ["SPU_REG_RIGREF"], encoding="utf-8"))
    fresh()
    paste(os.environ.get("SPU_REG_RIGSTOCK", "20261214_215153_7c92e7"))
    rt.execute("for o in objects do deleteKeys o #allKeys")
    rt.select(rt.objects)
    rep = core.paste_animation(core.get_stock(os.environ["SPU_REG_ANIMSTOCK"]), quiet=True)
    assert rep and rep.get("joints"), "動きが付かない: %s" % rep
    fps = float(rt.frameRate)
    m = _m()
    getpos = rt.execute("fn _spuAnimPos n t = (at time t n.transform.pos)")
    pick = {}
    for J in ref["joints"].values():
        node = rt.getNodeByName(J["name"]) or next((o for o in rt.objects if str(o.name).split(":")[-1] == J["name"]), None)
        if node is not None:
            pick[J["name"]] = node
    got = {}
    for f in ref["frames"]:
        t = rt.execute("%.6ff" % (f * fps / 24.0))
        got[str(f)] = {n: [float(c) / m for c in (lambda p: (p.x, p.y, p.z))(getpos(o, t))] for n, o in pick.items()}
    json.dump(got, open(os.environ["SPU_REG_ANIMOUT"], "w", encoding="utf-8"))
    return "ボーン %d・見つからない名前 %d・%g fps" % (rep.get("joints", 0), len(rep.get("missing", [])), fps)
if os.environ.get("SPU_REG_ANIMSTOCK"):
    R.run("X08_paste_animation_dump", x08)


class _RtProxy(object):
    """host_max の rt の代わり。名前を指定したものだけ差し替え、ほかは本物の pymxs.runtime を返す（失敗を起こすため）"""
    def __init__(self, real, over):
        self._real, self._over = real, over

    def __getattr__(self, n):
        return self._over[n] if n in self._over else getattr(self._real, n)


def _capture_notify():
    got, old = [], core.notify

    def f(text, error=False, big=False):
        got.append((bool(error), str(text)))
    core.notify = f
    return got, old


def _drop_stock(st):
    """テストで作ったストックは最後に core.delete_stock で消す（Max が USD を開いたままだと、その場では消せないことがある）"""
    if st is not None:
        R.made.append(st.id)


# X09 / 2026-12-19: ストックの書き出しの間だけインスタンスを個別にする処理で、失敗が黙って隠れていた
#      （個別にできない → 名前・マテリアルが失われることがあるのに成功扱い。戻せない → シーンが変わったままなのにログだけ）。
#      失敗したら利用者に知らせる・失敗しなければ必ずインスタンスに戻る
def x09():
    fresh()
    a = rt.Box(length=10, width=10, height=10, name="x09_a")
    b = rt.instance(a)
    b.name, b.position = "x09_b", rt.Point3(30, 0, 0)
    c = rt.instance(a)
    c.name, c.position = "x09_c", rt.Point3(60, 0, 0)
    m = rt.PhysicalMaterial(name="x09_mat")        # マテリアルの無いメッシュは「要確認」の知らせが出るので付けておく
    for x in (a, b, c):
        x.material = m
    # 1) 失敗なし: 書き出し後にインスタンスに戻っている・エラーの知らせが無い
    rt.select([a, b, c])
    got, old = _capture_notify()
    try:
        st = core.stock_copy("reg_x09_ok")
    finally:
        core.notify = old
    _drop_stock(st)
    assert st is not None, "ストックできない: %s" % got
    assert rt.areNodesInstances(a, b) and rt.areNodesInstances(a, c), "書き出しのあとインスタンスに戻っていない"
    assert not [t for e, t in got if e], got
    # 2) 2 つ目を個別にできない・戻すのに失敗する（試験のために起こす）→ 両方とも利用者に知らせる
    real = host.rt
    exe = real.execute
    n_uniq = [0]

    def exe2(code):
        f = exe(code)
        if "fn _spUnique" in code:
            def g(n):
                n_uniq[0] += 1
                if n_uniq[0] == 2:
                    raise RuntimeError("試験: 個別にできない")
                return f(n)
            return g
        return f

    def bad_replace(*x):
        raise RuntimeError("試験: インスタンスに戻せない")
    host.rt = _RtProxy(real, {"execute": exe2, "instanceReplace": bad_replace})
    rt.select([a, b, c])
    got, old = _capture_notify()
    try:
        st = core.stock_copy("reg_x09_fail")
    finally:
        host.rt = real
        core.notify = old
    _drop_stock(st)
    errs = [t for e, t in got if e]
    assert any("個別にできなかった" in t for t in errs), "個別にできなかったことを知らせない: %s" % got
    assert any("インスタンスに戻せなかった" in t for t in errs), "戻せなかったことを知らせない: %s" % got
    return "失敗なし: インスタンスに戻る / 失敗あり: %d 件知らせた" % len(errs)
R.run("X09_export_instances_failures", x09)


# X10 / 2026-12-19: マテリアルのストックの割り当てで、1 つ組み立てに失敗すると残りも割り当てられず、知らせも無かった
#      （pymxs.undo が例外を握りつぶす）。失敗したものだけ飛ばして残りは割り当て、最後に一覧で知らせる
def x10():
    fresh()
    from stock_paste_usd import usdkit
    st = core.get_stock("20261216_234752_f09b52")
    assert st is not None, "テスト用のマテリアルのストック（zoo）がありません"
    mats = core._mats_for_host(usdkit.read_materials(st.usd_file, host.working_space()))
    keys = sorted(mats)[:3]
    boxes = [rt.Box(length=10, width=10, height=10, name="x10_%d" % i, position=rt.Point3(i * 20, 0, 0)) for i in range(3)]
    rt.select(boxes)
    targets = sorted(host.material_targets(), key=lambda t: t["object"])
    plan = [(targets[i], keys[i]) for i in range(3)]
    orig = host._Builder.build

    def bad(self, cm, target):
        if cm is mats[keys[0]]:
            raise RuntimeError("試験: 組み立ての失敗")
        return orig(self, cm, target)
    host._Builder.build = bad
    got, old = _capture_notify()
    try:
        done = host.assign_materials(plan, mats, st) or []
    finally:
        host._Builder.build = orig
        core.notify = old
    errs = [t for e, t in got if e]
    mat = [host._get(x, "material") for x in boxes]
    assert mat[1] is not None and mat[2] is not None, "失敗のあとの残りが割り当てられていない（done=%s）" % done
    assert mat[0] is None, "失敗したものに何かが割り当てられた"
    assert any("x10_0" in t for t in errs), "割り当てられなかったものを知らせない: %s" % got
    return "残り 2 個は割り当て・失敗 1 個を知らせた"
R.run("X10_assign_materials_failures", x10)


def _rig_ready():
    fresh()
    paste(os.environ.get("SPU_REG_RIGSTOCK", "20261214_215153_7c92e7"))
    rt.execute("for o in objects do deleteKeys o #allKeys")
    rt.select(rt.objects)
    return core.get_stock(os.environ["SPU_REG_ANIMSTOCK"])


def _n_keyed():
    return int(rt.execute("(local c = 0; for o in objects where o.pos.controller != undefined and "
                          "(try (numKeys o.pos.controller) catch (0)) > 0 do c += 1; c)"))


# X11 / Codex 通し点検 1219 No.3: Skin が覚えているバインド時の行列を読めないボーンを、今の姿勢で黙って代わりにしていた
#      （途中の姿勢のキャラで位置がずれるのに成功扱い）。読めなければ、キーを書く前に止めて知らせる（試験のために読めなくする）
def x11():
    anim = _rig_ready()
    old = host._SKIN_BIND_MXS
    host._SKIN_BIND_MXS = old.replace("skinUtils.GetBoneBindTM n b", "(throw \"試験: 読めない\")")
    got, oldn = _capture_notify()
    try:
        rep = core.paste_animation(anim, quiet=True)
    finally:
        host._SKIN_BIND_MXS = old
        core.notify = oldn
    keyed = _n_keyed()
    assert not rep, "読めないのに貼った（ボーン %s）" % (rep.get("joints") if isinstance(rep, dict) else rep)
    assert any(e for e, t in got), "知らせが無い: %s" % got
    assert keyed == 0, "止めたのにキーが %d 個のノードに書かれた" % keyed
    return "止めて知らせた・キーなし"
if os.environ.get("SPU_REG_ANIMSTOCK"):
    R.run("X11_skin_bind_unreadable", x11)


# X12 / Codex 通し点検 1219 No.7: 動きの書き込みが途中で止まると、MAXScript のグローバル（_spuSkelCtx）にノードが残っていた
def x12():
    anim = _rig_ready()
    orig = host._skel_frame_fns

    def fns():
        s, f = orig()
        cnt = [0]

        def f2(*a):
            cnt[0] += 1
            if cnt[0] == 3:
                raise RuntimeError("試験: 3 フレーム目で止まる")
            return f(*a)
        return s, f2
    host._skel_frame_fns = fns
    got, oldn = _capture_notify()
    try:
        rep = core.paste_animation(anim, quiet=True)
    finally:
        host._skel_frame_fns = orig
        core.notify = oldn
    ctx = rt.execute("_spuSkelCtx")
    left = int(rt.execute("if classOf _spuSkelCtx == Array and _spuSkelCtx.count > 0 then _spuSkelCtx[1].count else 0"))
    assert not rep and any(e for e, t in got), "止まったのに成功扱い: %s %s" % (rep, got)
    assert left == 0, "グローバルにノードが %d 個残った" % left
    return "止まって知らせた・グローバルは空（%s）" % (str(ctx)[:40])
if os.environ.get("SPU_REG_ANIMSTOCK"):
    R.run("X12_anim_failure_releases_ctx", x12)


# X13 / ユーザー指示 2026-12-20: 「動きだけ貼る」が途中で止まると、書きかけのキーが残っていた → 止まったら貼る前の状態に自動で戻す
_SNAP_MXS = r"""
fn _spuX13Snap = (
    local ss = stringStream ""
    for o in objects do (
        local nk = 0
        for c in #(o.pos.controller, o.rotation.controller, o.scale.controller) where c != undefined do
            nk += (try (numKeys c) catch (0))
        format "%|%|" o.name nk to:ss
        for f in #(0, 1, 2, 3, 7, 10, 25) do (at time f (local m = o.transform; format "%,%,%,%;" m.row1 m.row2 m.row3 m.row4 to:ss))
        format "\n" to:ss
    )
    ss as string
)
"""


def _x13_case(hold_open):
    """hold_open=False: 元に戻すの記録が開いていない（ふだんの Max）→ theHold.Cancel で戻る。キー・姿勢とも完全に同じ
    hold_open=True: ほかの記録が開いている（3dsmaxbatch のスクリプトの中など）→ 貼る前の写し・値で戻る。キーは同じ・姿勢は単精度の丸め以内"""
    anim = _rig_ready()
    # 貼る前に「動きの付いた途中の姿勢」を作る: 骨の一部にキー（0 と 10 フレーム）と、キーの無い姿勢の変更
    rt.execute("(local bs = for o in objects where (classOf o == BoneGeometry or classOf o == Dummy or matchPattern o.name pattern:\"*joint*\") collect o;"
               " local k = 0; for i = 1 to bs.count by 7 do (k += 1; with animate on (at time 0 (rotate bs[i] (eulerAngles 0 0 5)); at time 10 (rotate bs[i] (eulerAngles 0 12 0))));"
               " for i = 3 to bs.count by 11 do (rotate bs[i] (eulerAngles 4 0 0)); k)")
    closed = 0
    while rt.theHold.Holding() and closed < 50:           # 前の操作が開いたままの記録を閉じる（このテストのシーンの中だけ）
        rt.theHold.Accept("x13")
        closed += 1
    if hold_open:
        rt.theHold.Begin()
    rt.execute(_SNAP_MXS)
    snap = rt.execute("_spuX13Snap")
    before = str(snap())
    orig = host._skel_frame_fns

    def fns():
        s, f = orig()
        cnt = [0]

        def f2(*a):
            cnt[0] += 1
            if cnt[0] == 3:
                raise RuntimeError("試験: 3 フレーム目で止まる")
            return f(*a)
        return s, f2
    host._skel_frame_fns = fns
    got, oldn = _capture_notify()
    try:
        rep = core.paste_animation(anim, quiet=True)
    finally:
        host._skel_frame_fns = orig
        core.notify = oldn
        if hold_open and rt.theHold.Holding():
            rt.theHold.Accept("x13")
    after = str(snap())
    assert not rep and any(e for e, t in got), "止まったのに成功扱い: %s %s" % (rep, got)
    lb, la = before.splitlines(), after.splitlines()
    assert [x.split("|")[0] for x in lb] == [x.split("|")[0] for x in la], "ノードが変わった（%d → %d）" % (len(lb), len(la))
    keys = [(a.split("|")[0], a.split("|")[1], b.split("|")[1]) for a, b in zip(lb, la) if a.split("|")[1] != b.split("|")[1]]
    assert not keys, "キーの数が貼る前と違う %d 個（名前・前→後）: %s" % (len(keys), keys[:4])
    import re as _re
    worst, n_diff = (0.0, ""), 0
    for a, b in zip(lb, la):
        if a != b:
            n_diff += 1
            na = [float(x) for x in _re.findall(r"-?\d+\.?\d*(?:e-?\d+)?", a.split("|", 2)[2])]
            nb = [float(x) for x in _re.findall(r"-?\d+\.?\d*(?:e-?\d+)?", b.split("|", 2)[2])]
            # 差を値の大きさで割る（MAXScript の表示は有効 6 桁なので、12.3456 の最後の桁の 1 は 1e-4・相対 1e-5）
            d = max((abs(x - y) / max(1.0, abs(x)) for x, y in zip(na, nb)), default=0.0)
            if d > worst[0]:
                worst = (d, a.split("|")[0])
    tol = 1e-5 if hold_open else 0.0
    assert worst[0] <= tol, "姿勢が貼る前と違う %d 個・相対の最大 %g（%s）" % (n_diff, worst[0], worst[1])
    nk = sum(int(x.split("|")[1]) for x in lb if "|" in x)
    return "%d ノード・キー計 %d が同じ・姿勢の差 相対の最大 %g（%d ノード）%s" % (len(lb), nk, worst[0], n_diff,
                                                                      "・開いていた記録 %d を閉じた" % closed if closed else "")


def x13():
    return _x13_case(False)


def x13b():
    return _x13_case(True)


if os.environ.get("SPU_REG_ANIMSTOCK"):
    R.run("X13_anim_failure_rolls_back", x13)
    R.run("X13b_anim_failure_rolls_back_hold_open", x13b)
R.finish(core)
