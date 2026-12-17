# -*- coding: utf-8 -*-
"""
Nuke アダプタ（Nuke 14 以降の USD ベースの 3D システム）

  ペースト: GeoImport ノードを作り、ストックの USD をそのまま読む。
            マテリアルは USD に書かれた UsdPreviewSurface（カラースペース指定付き）を Nuke が直接使う。
            カメラ・ロケーター（Maya / Blender / 3ds Max の 3D トラッキング）は、Camera3 / Axis3（設定で Camera4 / Axis4）に
            キーとして入れる（track.py で値を作る）。ロケーターが多ければ Scene にまとめる。
  ストック: 選択した 3D ノードの結果を GeoExport で USD に書き出す。
            Camera / Axis（CameraTracker の出力を含む）は、毎フレームのワールド行列（親の Axis 込み）とレンズ
            （focal・haperture・win_translate・win_scale と画像のサイズ）から、ほかのツールで同じ画になるカメラ・
            ロケーターとして書く（track.write_track）。
"""
from __future__ import annotations

import os
import re

import nuke

from . import core, usdkit

NAME = "nuke"
MATERIAL_TARGETS = []
NATIVE_USD = True


def label():
    return "Nuke %s" % nuke.NUKE_VERSION_STRING


def scene_name():
    # nuke.root() はスクリプトを開いていない状態などで使えないことがある（ValueError）。scriptName は無題だと RuntimeError
    try:
        n = nuke.scriptName()
    except Exception:
        n = ""
    return os.path.basename(n) if n else "untitled"


def up_and_mpu():
    return "Y", 0.01


def working_space():
    try:
        cs = usdkit.norm_cs(nuke.root()["workingSpaceLUT"].value())
    except Exception:
        cs = None
    return cs if cs in ("acescg", "lin_rec709") else "lin_rec709"


def main_window():
    Q = core.qt()
    if not Q:
        return None
    for w in Q[2].QApplication.topLevelWidgets():
        if w.inherits("QMainWindow") and w.metaObject().className() == "Foundry::UI::DockMainWindow":
            return w
    return Q[2].QApplication.activeWindow()


def notify(text, error=False, big=False):
    try:
        from . import ui
        ui.toast(text, error)
    except Exception:
        pass


def selection_names():
    return [n.name() for n in nuke.selectedNodes()]


TRACK_CAMERAS = ("Camera", "Camera2", "Camera3", "Camera4")
TRACK_AXES = ("Axis", "Axis2", "Axis3", "Axis4")
_SCENES = ("Scene", "GeoScene")
MPU_KNOB = "spu_mpu"            # 貼り付けたカメラ・Axis に、何の単位の数値か（メートル / 単位）を覚えておく（ストックし直すときに使う）
_ANIM_KNOBS = ("translate", "rotate", "scaling", "uniform_scale", "skew", "pivot", "matrix", "focal", "haperture",
               "win_translate", "win_scale", "near", "far", "useMatrix", "look_rotate_x", "look_rotate_y", "look_rotate_z")


def _split_selection(sel):
    """選択 → (カメラ, Axis, ほか（形のノード）)。Scene / GeoScene を選んだら、つながったカメラ・Axis も入れる"""
    cams, axes, other, seen = [], [], [], set()

    def add(n, from_scene=False):
        if n is None or n.name() in seen:
            return
        c = n.Class()
        if c in TRACK_CAMERAS:
            seen.add(n.name())
            cams.append(n)
        elif c in TRACK_AXES:
            seen.add(n.name())
            axes.append(n)
        elif c in _SCENES and not from_scene:
            ins = [n.input(i) for i in range(n.inputs())]
            for x in ins:
                add(x, True)
            if any(x is not None and x.Class() not in TRACK_CAMERAS + TRACK_AXES for x in ins):
                seen.add(n.name())
                other.append(n)
        elif not from_scene:
            seen.add(n.name())
            other.append(n)
        # Scene の入力の形のノードは、Scene ごと書き出す（上）
    for n in sel:
        add(n)
    return cams, axes, other


def _is_animated(n, depth=0):
    if n is None or depth > 20:
        return False
    for k in _ANIM_KNOBS:
        kn = n.knob(k)
        try:
            if kn is not None and kn.isAnimated():
                return True
        except Exception:
            pass
    return any(_is_animated(n.input(i), depth + 1) for i in range(n.inputs())
               if n.input(i) is not None and n.input(i).Class() in TRACK_CAMERAS + TRACK_AXES)


def _world(n, f):
    """ノードのワールド行列（行ベクトル形式。親の Axis・look も含む Nuke 自身の値）。
    world_matrix は列ベクトル形式の行列を行の順に並べたもの"""
    k = n["world_matrix"]
    v = [k.getValueAt(f, i) for i in range(16)]
    return [[v[c * 4 + r] for c in range(4)] for r in range(4)]


def _node_mpu(nodes):
    """カメラ・Axis の数値の単位（メートル / 単位）。このツールで貼ったものは貼ったときの単位、ほかは設定の単位（auto は cm）"""
    for n in nodes:
        kn = n.knob(MPU_KNOB)
        if kn is not None and kn.value() > 0:
            return float(kn.value())
    mode = core.opt("nuke_units") or "auto"
    return 1.0 if mode == "m" else 0.01


def _track_items(cams, axes, o):
    """選んだカメラ・Axis → track.write_track の items（メートル）。戻り値: (items, frames)"""
    from . import track
    root = nuke.root()
    fmt = root.format()
    res, pa = (int(fmt.width()), int(fmt.height())), float(fmt.pixelAspect() or 1.0)
    mpu = _node_mpu(cams + axes)
    first, last = int(root["first_frame"].value()), int(root["last_frame"].value())
    anim = bool(o.get("animation")) and any(_is_animated(n) for n in cams + axes)
    frames = list(range(first, last + 1)) if anim else None
    items, odd = [], []
    for n in cams + axes:
        is_cam = n.Class() in TRACK_CAMERAS
        ts = frames if (anim and _is_animated(n)) else [None]
        smps = []
        for t in ts:
            f = float(t) if t is not None else float(nuke.frame())
            M = _world(n, f)
            for j in range(3):
                M[3][j] *= mpu
            s = {"t": t, "world": M}
            if is_cam:
                g = lambda k, i=None: (n[k].getValueAt(f) if i is None else n[k].getValueAt(f, i))
                wt, ws = (g("win_translate", 0), g("win_translate", 1)), (g("win_scale", 0), g("win_scale", 1))
                if abs(ws[0] - ws[1]) > 1e-9 and n.name() not in odd:
                    odd.append(n.name())
                foc, hap, vap, ho, vo = track.film_from_nuke(g("focal"), g("haperture"), wt, ws, res, pa)
                s.update(focal=foc, hap=hap, vap=vap, hoff=ho, voff=vo, near=g("near") * mpu, far=g("far") * mpu)
            smps.append(s)
        rot = n["rot_order"].value() if n.knob("rot_order") is not None else track.DEFAULT_ORDER
        items.append({"kind": "camera" if is_cam else "locator", "chain": [n.name()], "order": rot,
                      "samples": smps, "res": res, "pa": pa})
        if is_cam:
            pm = n.knob("projection_mode")
            if pm is not None and str(pm.value()) != "perspective":
                core.log("カメラ %s: projection_mode %s は透視投影として書きます" % (n.name(), pm.value()))
            if n.knob("winroll") is not None and abs(n["winroll"].getValueAt(nuke.frame())) > 1e-9:
                core.log("カメラ %s: winroll はほかのツールでは再現しません" % n.name())
    if odd:
        core.notify("win_scale の横と縦が違うカメラは、ほかのツールでは横の倍率に合わせます: %s" % ", ".join(odd), error=True)
    return items, frames, mpu


def export_usd(path, o):
    from . import track
    cams, axes, other = _split_selection(nuke.selectedNodes())
    first = int(nuke.root()["first_frame"].value()) if o.get("animation") else int(nuke.frame())
    last = int(nuke.root()["last_frame"].value()) if o.get("animation") else int(nuke.frame())
    if other:
        src = other[0]
        if len(other) > 1:
            src = nuke.nodes.GeoMerge(inputs=other)
        ex = nuke.nodes.GeoExport(inputs=[src])
        try:
            ex["file"].setValue(path.replace("\\", "/"))
            nuke.execute(ex, first, last)
        finally:
            nuke.delete(ex)
            if len(other) > 1:
                nuke.delete(src)
    if cams or axes:
        # 3D トラッキング: カメラ・Axis は Nuke のワールド行列とレンズから自前で書く（キーは毎フレーム）
        items, frames, mpu = _track_items(cams, axes, o)
        fps = float(nuke.root()["fps"].value())
        track.write_track(path, items, src_up="Y", frames=frames, fps=fps,
                          create=None if (other and os.path.isfile(path)) else ("Y", mpu))
        core.log("3D トラッキング: カメラ %d / Axis %d をストック（%s・%g m/単位）" % (
            len(cams), len(axes), "%d〜%d フレーム" % (frames[0], frames[-1]) if frames else "静止", mpu))
    return {}


def _node_name(name, prefix="stock_"):
    nm = re.sub(r"_+", "_", re.sub(r"[^0-9A-Za-z_]", "_", name or "")).strip("_")
    if not nm or nm[0].isdigit():
        nm = prefix + nm      # Nuke のノード名は半角英数字だけ（日本語の名前は「stock_...」に）
    return nm.strip("_") or prefix.strip("_")


def paste_units(stock, up, mpu):
    """貼り付けの単位。Nuke は単位を持たないので、数値をどの単位で持つかを選ぶ（設定 nuke_units）:
      auto  : カメラ・ロケーターのあるストックは元のツールの単位のまま（Maya が cm なら cm、m なら m）、ほかは cm（従来どおり）
      source: いつも元のツールの単位 / cm / m: いつもその単位"""
    mode = core.opt("nuke_units") or "auto"
    src = float(stock.meta.get("meters_per_unit") or mpu) if stock is not None else mpu
    if mode == "cm":
        return up, 0.01
    if mode == "m":
        return up, 1.0
    if mode == "source" or (mode == "auto" and stock is not None
                            and (stock.meta.get("cameras") or stock.meta.get("locators"))):
        return up, src
    return up, mpu


def import_usd(path, mats, o):
    stock = o.get("stock")
    for n in nuke.selectedNodes():
        n.setSelected(False)
    tr = None
    if stock is None or stock.meta.get("cameras") or stock.meta.get("locators"):
        try:
            from . import track
            tr = track.read_track(path, include_plain_xforms=False)
        except Exception as e:
            core.log("カメラ・ロケーターを読めません: %s" % e)
            tr = None
    out, geo = [], None
    if tr is None or tr["has_geometry"] or not (tr["cameras"] or tr["locators"]):
        # nuke.nodes.GeoImport() + setValue だとステージが読み込まれないため、createNode で作る
        # createNode の第 2 引数は TCL として解釈されるので、パス中の特殊文字を無効化する
        safe = re.sub(r"([\[\]{}$\\\"])", r"\\\1", path.replace("\\", "/"))
        geo = nuke.createNode("GeoImport", 'file "%s"' % safe, inpanel=False)
        try:
            geo.setName(_node_name(stock.name if stock else "stock"), uncollide=True)
        except Exception:
            pass
        out.append(geo.name())
    if tr and (tr["cameras"] or tr["locators"]):
        oc = [C["name"] for C in tr["cameras"] if C.get("ortho")]
        if oc:
            # Nuke の正投影（projection_mode）の幅の決まり方を確かめていないので、透視のまま入れる（v4.0 の制限）
            core.notify("正投影のカメラは Nuke では透視のカメラとして入れます（画が違います）: %s" % ", ".join(oc[:5]), error=True)
        out += build_track_nodes(tr, anchor=geo, stock_name=stock.name if stock else None)
    for n in nuke.selectedNodes():
        n.setSelected(False)
    for nm in out:
        try:
            nuke.toNode(nm).setSelected(True)
        except Exception:
            pass
    return out


# --------------------------------------------------------------------------------------
# 3D トラッキング（カメラ → Camera、ロケーター → Axis）
# --------------------------------------------------------------------------------------
SCENE_MIN_AXES = 3          # ロケーターがこの数以上なら Scene にまとめる
_CLASSES = {
    "classic": {"camera": ("Camera3", "Camera2", "Camera", "Camera4"), "axis": ("Axis3", "Axis2", "Axis", "Axis4"),
                "scene": ("Scene", "GeoScene")},
    "new": {"camera": ("Camera4", "Camera3", "Camera2"), "axis": ("Axis4", "Axis3", "Axis2"),
            "scene": ("GeoScene", "Scene")},
}


def _make_node(classes):
    for c in classes:
        try:
            return getattr(nuke.nodes, c)()
        except Exception:
            continue
    raise RuntimeError("Nuke のノードを作れません: %s" % ", ".join(classes))


def apply_spec(n, spec):
    """track.nuke_specs の 1 件をノードのノブに入れる（静止はそのまま、アニメーションはキー）"""
    from . import track
    for k, v in spec["static"].items():
        kn = n.knob(k)
        if kn is None:
            continue
        try:
            if isinstance(v, str):
                kn.setValue(v)
            elif isinstance(v, (list, tuple)):
                for i, x in enumerate(v):
                    kn.setValue(float(x), i)
            else:
                kn.setValue(float(v))
        except Exception as e:
            core.log("%s.%s を設定できません: %s" % (n.name(), k, e))
    for k, keys in spec["anim"].items():
        kn = n.knob(k)
        if kn is None:
            continue
        try:
            kn.fromScript(track.curve_script(keys))
        except Exception as e:
            core.log("%s.%s のキーを設定できません: %s" % (n.name(), k, e))


def build_track_nodes(tr, anchor=None, stock_name=None):
    from . import track
    mode = core.opt("nuke_3d") or "classic"
    cls = _CLASSES.get(mode, _CLASSES["classic"])
    try:
        nuke_fps = float(nuke.root()["fps"].value())
    except Exception:
        nuke_fps = None
    fmode = core.opt("nuke_frames") or "frame"
    specs = track.nuke_specs(tr, nuke_fps, fmode)
    src_fps = float(tr.get("fps") or 24.0)
    if nuke_fps and abs(nuke_fps - src_fps) > 1e-6:
        msg = ("ストックは %g fps、Nuke のプロジェクトは %g fps です（%s）" %
               (src_fps, nuke_fps, "フレーム番号で合わせました" if fmode != "time" else "秒で合わせました"))
        core.log(msg)
        notify(msg, error=True)
    if anchor is not None:
        x0, y0 = anchor.xpos() + 160, anchor.ypos()
    else:
        try:
            x0, y0 = (int(v) for v in nuke.center())
        except Exception:
            x0, y0 = 0, 0
    made, cams, axes = [], [], []
    ia = 0
    for sp in specs:
        n = _make_node(cls["camera" if sp["kind"] == "camera" else "axis"])
        try:
            n.setName(_node_name(sp["name"], "cam_" if sp["kind"] == "camera" else "loc_"), uncollide=True)
        except Exception:
            pass
        apply_spec(n, sp)
        try:
            n["label"].setValue(sp["path"])
        except Exception:
            pass
        try:
            kn = nuke.Double_Knob(MPU_KNOB, "Stock USD m/unit")
            kn.setFlag(nuke.INVISIBLE)
            n.addKnob(kn)
            kn.setValue(float(tr.get("mpu") or 0.01))
        except Exception as e:
            core.log("%s に単位を記録できません: %s" % (n.name(), e))
        if sp["kind"] == "camera":
            n.setXYpos(x0 + 110 * len(cams), y0)
            cams.append(n)
        else:
            n.setXYpos(x0 + 110 * (ia % 8), y0 + 90 + 70 * (ia // 8))
            ia += 1
            axes.append(n)
        made.append(n)
    if len(axes) >= SCENE_MIN_AXES:
        sc = _make_node(cls["scene"])
        try:
            sc.setName(_node_name((stock_name or "track") + "_scene", "track_"), uncollide=True)
        except Exception:
            pass
        for i, n in enumerate(cams + axes):
            sc.setInput(i, n)
        sc.setXYpos(x0, y0 + 90 + 70 * ((ia + 7) // 8) + 40)
        made.append(sc)
    core.log("3D トラッキング: カメラ %d / Axis %d（%s）" % (len(cams), len(axes), mode))
    return [n.name() for n in made]


def track_settings():
    """メニュー「3D トラッキングの設定...」"""
    cur = {k: core.opt(k) or d for k, d in (("nuke_units", "auto"), ("nuke_3d", "classic"), ("nuke_frames", "frame"))}
    choices = {"nuke_units": ["auto", "source", "cm", "m"], "nuke_3d": ["classic", "new"], "nuke_frames": ["frame", "time"]}
    # 項目名は記号なし（古い Panel は TCL を通るため）。説明は README の「3D トラッキング」
    labels = {"nuke_units": "単位", "nuke_3d": "3Dシステム", "nuke_frames": "フレーム"}
    p = nuke.Panel("Stock USD 3D トラッキング")
    for k in ("nuke_units", "nuke_3d", "nuke_frames"):
        items = [cur[k]] + [c for c in choices[k] if c != cur[k]]
        p.addEnumerationPulldown(labels[k], " ".join(items))
    if not p.show():
        return
    for k in ("nuke_units", "nuke_3d", "nuke_frames"):
        v = p.value(labels[k])
        if v in choices[k]:
            core.set_opt(k, v)


def show_window():
    from . import ui
    return ui.show_window()


def startup():
    m = nuke.menu("Nuke").addMenu("Stock USD")
    m.addCommand("選択をストック", "import stock_paste_usd.core as c; c.stock_copy()")
    m.addCommand("最新のストックをペースト", "import stock_paste_usd.core as c; c.paste_latest()")
    m.addSeparator()
    m.addCommand("3D トラッキングの設定...", "import stock_paste_usd.host_nuke as h; h.track_settings()")
    m.addCommand("Stock Paste USD ウィンドウ...", "import stock_paste_usd.host_nuke as h; h.show_window()")
    core.init(__import__(__name__, fromlist=["x"]))
