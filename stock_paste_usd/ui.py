# -*- coding: utf-8 -*-
"""Qt の一覧ウィンドウ（Maya / 3ds Max / Houdini / Nuke など PySide がある DCC で共通）"""
from __future__ import annotations

import datetime
import os

from . import TOOL_NAME, core

_Q = core.qt()
if _Q is None:
    raise ImportError("PySide が見つかりません")
QtCore, QtGui, QtWidgets = _Q

APP_BADGE = {"maya": ("Maya", "#2aa198"), "max": ("Max", "#3b82c4"), "blender": ("Blender", "#e87d0d"),
             "houdini": ("Houdini", "#d9541e"), "nuke": ("Nuke", "#c9a000"), "unreal": ("UE", "#555555"),
             "unity": ("Unity", "#333333"),
             "painter": ("Painter", "#b0306a")}
_WINDOW = None
_TOAST = None


def toast(text, error=False):
    """画面上部の通知（Maya 以外用。Maya は inViewMessage を使う）"""
    global _TOAST
    parent = core.host.main_window()
    if parent is None:
        return
    try:
        if _TOAST is not None:
            _TOAST.close()
    except RuntimeError:
        pass
    t = QtWidgets.QLabel("Stock USD   " + text, parent)
    t.setWindowFlags(QtCore.Qt.ToolTip | QtCore.Qt.FramelessWindowHint)
    t.setStyleSheet("QLabel{background:rgba(30,30,30,230);color:#eee;border:1px solid %s;border-radius:6px;"
                    "padding:8px 16px;font-size:13px;}" % ("#ff6b6b" if error else "#7fe0c4"))
    t.adjustSize()
    g = parent.geometry()
    t.move(g.x() + (g.width() - t.width()) // 2, g.y() + 70)
    t.show()
    QtCore.QTimer.singleShot(3000, t.close)
    _TOAST = t



# ウィンドウに出さない項目（既定値のまま動く。設定は ~/.stock_paste_usd/config.json で変えられる）
#   paste_instances = 同じ形はインスタンス（オン）、native_materials = 同じツールなら元のマテリアル（オン）、
#   namespace = 名前空間（オフ）、point_cache = 頂点アニメを USD から読む（オン）、thumbnail = サムネイル（オン）、accept = 受信（オン）
SIMPLE_HIDE = {"paste_instances", "native_materials", "namespace", "point_cache", "thumbnail", "accept"}

class _StockList(QtWidgets.QListWidget):
    deletePressed = QtCore.Signal()

    def keyPressEvent(self, ev):
        if ev.key() in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace):
            self.deletePressed.emit()
            return
        super(_StockList, self).keyPressEvent(ev)


class PartialPasteDialog(QtWidgets.QDialog):
    """一部だけ貼る: ストックの階層をチェックボックス付きのツリーで出し、選んだものだけペーストする"""

    def __init__(self, stock, parent=None):
        super(PartialPasteDialog, self).__init__(parent)
        self.stock = stock
        self.setWindowTitle("一部だけ貼る - %s" % stock.name)
        self.resize(460, 560)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(QtWidgets.QLabel("貼り付けるものにチェックを入れてください（親を選ぶと中身もすべて入ります）"))
        self.filter = QtWidgets.QLineEdit()
        self.filter.setPlaceholderText("名前で絞り込み")
        self.filter.textChanged.connect(self._apply_filter)
        lay.addWidget(self.filter)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["名前", "メッシュ"])
        self.tree.setColumnWidth(0, 320)
        lay.addWidget(self.tree, 1)
        items = {}
        try:
            from . import usdkit
            rows = usdkit.list_prims(stock.usd_file)
        except Exception as e:
            rows = []
            lay.addWidget(QtWidgets.QLabel("階層を読めません: %s" % e))
        for path, typ, depth, n, hidden in rows:
            parent_path = path.rsplit("/", 1)[0]
            it = QtWidgets.QTreeWidgetItem([path.rsplit("/", 1)[1] + ("（非表示）" if hidden else ""), str(n)])
            it.setData(0, QtCore.Qt.UserRole, path)
            it.setFlags(it.flags() | QtCore.Qt.ItemIsUserCheckable)
            it.setCheckState(0, QtCore.Qt.Unchecked)
            (items[parent_path].addChild(it) if parent_path in items else self.tree.addTopLevelItem(it))
            items[path] = it
        self.tree.expandToDepth(1)
        self.tree.itemChanged.connect(self._on_changed)
        row = QtWidgets.QHBoxLayout()
        for label, fn in (("すべて選択", lambda: self._set_all(QtCore.Qt.Checked)),
                          ("すべて解除", lambda: self._set_all(QtCore.Qt.Unchecked))):
            b = QtWidgets.QPushButton(label)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        ok = QtWidgets.QPushButton("ペースト")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        cancel = QtWidgets.QPushButton("キャンセル")
        cancel.clicked.connect(self.reject)
        row.addWidget(ok)
        row.addWidget(cancel)
        lay.addLayout(row)

    def _on_changed(self, it, col):
        # 親のチェックを子にも反映（子だけ選ぶこともできる）
        self.tree.blockSignals(True)
        st = it.checkState(0)

        def down(x):
            for i in range(x.childCount()):
                x.child(i).setCheckState(0, st)
                down(x.child(i))
        down(it)
        self.tree.blockSignals(False)

    def _set_all(self, st):
        for i in range(self.tree.topLevelItemCount()):
            self.tree.topLevelItem(i).setCheckState(0, st)

    def _apply_filter(self, text):
        text = text.strip().lower()

        def walk(x):
            vis = not text or text in x.text(0).lower()
            for i in range(x.childCount()):
                vis = walk(x.child(i)) or vis
            x.setHidden(not vis)
            return vis
        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))

    def selected_paths(self):
        out = []

        def walk(x):
            if x.checkState(0) == QtCore.Qt.Checked:
                out.append(x.data(0, QtCore.Qt.UserRole))    # 親が選ばれていれば子は書かなくてよい
                return
            for i in range(x.childCount()):
                walk(x.child(i))
        for i in range(self.tree.topLevelItemCount()):
            walk(self.tree.topLevelItem(i))
        return out


class StockPasteWindow(QtWidgets.QWidget):
    def __init__(self, parent=None):
        super(StockPasteWindow, self).__init__(parent)
        self.setWindowFlags(QtCore.Qt.Window | QtCore.Qt.Tool)
        self.setObjectName("StockPasteUSDWindow")
        self.setWindowTitle("%s  (%s)" % (TOOL_NAME, core.host.label()))
        self.resize(440, 640)
        self._icons = {}
        self._sig = None
        self._build()
        self.refresh(True)

    def _check(self, label, key, tip=None):
        cb = QtWidgets.QCheckBox(label)
        cb.setChecked(bool(core.opt(key)))
        cb.toggled.connect(lambda v, k=key: core.set_opt(k, bool(v)))
        if tip:
            cb.setToolTip(tip)
        if key in set(getattr(core.host, "UI_HIDE", ()) or ()) | SIMPLE_HIDE:
            cb.setVisible(False)
        return cb

    def _build(self):
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)

        row = QtWidgets.QHBoxLayout()
        self.name_edit = QtWidgets.QLineEdit()
        self.name_edit.setPlaceholderText("名前（空欄で自動）")
        self.name_edit.returnPressed.connect(self.on_stock)
        hide = set(getattr(core.host, "UI_HIDE", ()) or ()) | SIMPLE_HIDE     # そのツールでは意味の無い項目（Painter のリグなど）
        b = QtWidgets.QPushButton(getattr(core.host, "STOCK_LABEL", "ストック"))
        b.clicked.connect(self.on_stock)
        ba = QtWidgets.QPushButton("モーションのみ")
        ba.setToolTip("選んだキャラの動き（ボーン・ブレンドシェイプ・全体の移動）だけをストックします。\n"
                      "ペーストすると、選んでいるキャラに名前で対応付けて動きを付けます")
        ba.clicked.connect(self.on_stock_animation)
        row.addWidget(self.name_edit, 1)
        row.addWidget(b)
        row.addWidget(ba)
        ba.setVisible("animation_only" not in hide)
        lay.addLayout(row)

        row = QtWidgets.QHBoxLayout()
        row.addWidget(self._check("マテリアル", "materials", "マテリアルとテクスチャを共通形式で含める"))
        row.addWidget(self._check("モーション", "animation",
                                  "再生範囲のアニメーションも書き出す（オフなら現在フレームだけ・高速）"))
        row.addWidget(self._check("リグ", "rig", "ジョイント・ウェイト（スキン）・ブレンドシェイプも書き出す"))
        if getattr(core.host, "RIG_BAKE", False) and "rig" not in hide:
            # コンストレイン・IK などで動くリグの焼き込み（Maya）
            self.bake = QtWidgets.QComboBox()
            for k, label in (("auto", "焼込: 自動"), ("always", "焼込: 常に"), ("never", "焼込: しない")):
                self.bake.addItem(label, k)
            self.bake.setToolTip(
                "リグの書き出し方\n"
                "自動 = ジョイントのチェーンが分かれたリグ（グループの下に別々のチェーンがある）だけ焼き込む\n"
                "常に = スキンがあれば必ず焼き込む（コントローラー・コンストレイン・IK を持っていかず、\n"
                "　　　 評価したジョイントの動きを毎フレーム 1 つのスケルトンに焼き込む）\n"
                "しない = 今までどおり（Maya USD のスケルトン）")
            keys = ["auto", "always", "never"]
            cur = core.opt("rig_bake")
            self.bake.setCurrentIndex(keys.index(cur) if cur in keys else 0)
            self.bake.currentIndexChanged.connect(lambda i: core.set_opt("rig_bake", self.bake.itemData(i)))
            row.addWidget(self.bake)
        targets_r = list(getattr(core.host, "RENDER_TARGETS", []) or [])
        if targets_r:
            # Painter: 貼る先でどのマテリアルで組むか
            self.render_target = QtWidgets.QComboBox()
            for k, label in targets_r:
                self.render_target.addItem(label, k)
            self.render_target.setToolTip(
                "貼る先で組むマテリアル\n"
                "自動 = 貼る先のレンダラーに合わせる（今までどおり）\n"
                "Arnold = Maya: aiStandardSurface / 3ds Max: ai_standard_surface\n"
                "V-Ray = Maya・3ds Max: VRayMtl\n"
                "Blender・標準 = Blender: Principled BSDF / Maya: Standard Surface / 3ds Max: フィジカルマテリアル\n"
                "（Blender はどれを選んでも Principled BSDF。選んだレンダラーが貼る先に無いときは、いつもの組み方になります）")
            keys = [k for k, _ in targets_r]
            cur = core.opt("render_target")
            self.render_target.setCurrentIndex(keys.index(cur) if cur in keys else 0)
            self.render_target.currentIndexChanged.connect(
                lambda i: core.set_opt("render_target", self.render_target.itemData(i)))
            row.addWidget(self.render_target)
        row.addWidget(self._check("サムネ", "thumbnail"))
        row.addStretch(1)
        self.fmt = QtWidgets.QComboBox()
        self.fmt.addItems([".usdc", ".usda"])
        self.fmt.setToolTip(".usdc = バイナリ（速い・小さい）\n.usda = テキスト（中身を読める）")
        self.fmt.setCurrentText(core.opt("format"))
        self.fmt.currentTextChanged.connect(lambda v: core.set_opt("format", v))
        row.addWidget(self.fmt)
        lay.addLayout(row)

        self.list = _StockList()
        self.list.setViewMode(QtWidgets.QListView.IconMode)
        self.list.setIconSize(QtCore.QSize(96, 96))
        self.list.setGridSize(QtCore.QSize(116, 142))
        self.list.setResizeMode(QtWidgets.QListView.Adjust)
        self.list.setMovement(QtWidgets.QListView.Static)
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.list.setWordWrap(True)
        self.list.setUniformItemSizes(True)
        self.list.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.on_context_menu)
        self.list.itemDoubleClicked.connect(lambda it: self._paste([core.get_stock(it.data(QtCore.Qt.UserRole))]))
        self.list.deletePressed.connect(self.on_delete)
        lay.addWidget(self.list, 1)

        row = QtWidgets.QHBoxLayout()
        row.addWidget(self._check("名前空間", "namespace",
                                  "Maya: ストック名の名前空間へ\nその他: 名前の先頭にストック名を付ける"))
        row.addWidget(self._check("非表示", "include_hidden",
                                  "オフ: 非表示のオブジェクトは読み込まない（大きな背景で速い）\nオン: 非表示のものも読み込む（非表示のまま）"))
        row.addWidget(self._check("インスタンス", "paste_instances",
                                  "ストックでまとめた同じ形のメッシュを、インスタンス（形の共有）として貼る（シーンが軽くなる）\n"
                                  "オフ: それぞれ別のメッシュとして貼る（1 つだけ形を編集したいとき）"))
        if getattr(core.host, "POINT_CACHE", False) is True:
            row.addWidget(self._check("頂点キャッシュ", "point_cache",
                                      "頂点アニメーション（毎フレームの頂点位置）を、ストックの USD から直接読むデフォーマーで付ける（速い・軽い）\n"
                                      "オフ: Maya USD の標準の読み込み（フレームごとのメッシュを作るので重い。ストックを消しても動きが残る）"))
        row.addWidget(self._check("元マテリアル", "native_materials",
                                  "同じツールで作ったストックを貼るときは、元のマテリアル（ノード構成・全設定）をそのまま再現する\n"
                                  "オフ: 常に標準ノードで組み直す"))
        targets = list(getattr(core.host, "MATERIAL_TARGETS", []) or [])
        if targets:
            row.addWidget(QtWidgets.QLabel("マテリアル"))
            self.target_mat = QtWidgets.QComboBox()
            self.target_mat.addItems(targets)
            self.target_mat.setToolTip("ペースト時に作るマテリアルの種類\nauto = 元のマテリアルに近いものを自動で選ぶ")
            cur = core.opt("material_target")
            self.target_mat.setCurrentText(cur if cur in targets else targets[0])
            self.target_mat.currentTextChanged.connect(lambda v: core.set_opt("material_target", v))
            row.addWidget(self.target_mat)
        modes = list(getattr(core.host, "UDIM_MODES", []) or [])
        if modes:
            self.udim = QtWidgets.QComboBox()
            for k, label in modes:
                self.udim.addItem(label, k)
            self.udim.setToolTip("UDIM テクスチャの読み込み方\n1ノード: レンダラーの UDIM 対応マップ 1 つ（Arnold は ai_image）\n"
                                 "MultiTile: タイルごとの Bitmap。ビューポートにも表示される")
            keys = [k for k, _ in modes]
            cur = core.opt("max_udim")
            self.udim.setCurrentIndex(keys.index(cur) if cur in keys else 0)
            self.udim.currentIndexChanged.connect(lambda i: core.set_opt("max_udim", self.udim.itemData(i)))
            row.addWidget(self.udim)
        row.addStretch(1)
        for text, fn in getattr(core.host, "UI_EXTRA_BUTTONS", ()) or ():
            x = QtWidgets.QPushButton(text)
            x.clicked.connect(lambda _c=False, f=fn: f())
            row.addWidget(x)
        if hasattr(core.host, "undo_last_paste"):
            u = QtWidgets.QPushButton("取り消し")
            u.setToolTip("最後のペーストを削除します")
            u.clicked.connect(core.host.undo_last_paste)
            row.addWidget(u)
        b = QtWidgets.QPushButton("ペースト")
        b.clicked.connect(self.on_paste)
        row.addWidget(b)
        lay.addLayout(row)

        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel("送信先"))
        self.target = QtWidgets.QComboBox()
        self.target.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.target.setMinimumContentsLength(18)
        b = QtWidgets.QPushButton("送信")
        b.clicked.connect(self.on_send)
        row.addWidget(self.target, 1)
        row.addWidget(b)
        lay.addLayout(row)

        row = QtWidgets.QHBoxLayout()
        for label, fn in (("名前変更", self.on_rename), ("削除", self.on_delete),
                          ("フォルダ", self.on_open_folder), ("保存先...", self.on_change_root)):
            bb = QtWidgets.QPushButton(label)
            bb.clicked.connect(fn)
            row.addWidget(bb)
        lay.addLayout(row)

        cb = self._check("受信する", "accept")
        cb.toggled.connect(lambda v: core.write_heartbeat())
        lay.addWidget(cb)
        self.status = QtWidgets.QLabel()
        self.status.setStyleSheet("color:#999;font-size:11px;")
        self.status.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

    # ---------- 表示
    def _icon(self, stock):
        key = (stock.id, os.path.getmtime(stock.thumb) if stock.thumb else 0)
        ic = self._icons.get(key)
        if ic is not None:
            return ic
        size = 96
        pm = QtGui.QPixmap(size, size)
        pm.fill(QtGui.QColor("#2b2b2b"))
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing, True)
        p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform, True)
        img = QtGui.QPixmap(stock.thumb) if stock.thumb else QtGui.QPixmap()
        if not img.isNull():
            img = img.scaled(size - 4, size - 4, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
            p.drawPixmap((size - img.width()) // 2, (size - img.height()) // 2, img)
        else:
            p.setPen(QtGui.QColor("#777"))
            p.drawText(pm.rect(), QtCore.Qt.AlignCenter, "No Image")
        badge = APP_BADGE.get(stock.app)
        if badge:
            f = p.font()
            f.setPixelSize(10)
            f.setBold(True)
            p.setFont(f)
            w = QtGui.QFontMetrics(f).horizontalAdvance(badge[0]) + 8
            r = QtCore.QRectF(size - w - 3, 3, w, 14)
            p.setPen(QtCore.Qt.NoPen)
            p.setBrush(QtGui.QColor(badge[1]))
            p.drawRoundedRect(r, 3, 3)
            p.setPen(QtGui.QColor("white"))
            p.drawText(r, QtCore.Qt.AlignCenter, badge[0])
        p.end()
        ic = QtGui.QIcon(pm)
        self._icons[key] = ic
        return ic

    def refresh(self, force=False):
        if not self.isVisible() and not force:
            return
        sig = core.stocks_signature()
        if force or sig != self._sig:
            self._sig = sig
            selected = set(it.data(QtCore.Qt.UserRole) for it in self.list.selectedItems())
            self.list.clear()
            for s in core.list_stocks():
                it = QtWidgets.QListWidgetItem(self._icon(s), "%s%s\n%s" % (
                    s.name, {"animation": "（動き）", "material": "（マテリアル）"}.get(s.meta.get("kind"), ""),
                    datetime.datetime.fromtimestamp(s.created).strftime("%m/%d %H:%M")))
                it.setData(QtCore.Qt.UserRole, s.id)
                it.setToolTip(s.tooltip())
                it.setTextAlignment(QtCore.Qt.AlignHCenter | QtCore.Qt.AlignTop)
                self.list.addItem(it)
                if s.id in selected:
                    it.setSelected(True)
        cur = self.target.currentData()
        sessions = core.list_sessions()
        ids = [s["id"] for s in sessions]
        if ids != [self.target.itemData(i) for i in range(self.target.count()) if self.target.itemData(i)] \
                or not self.target.count():
            self.target.clear()
            for s in sessions:
                self.target.addItem(core.session_display(s), s["id"])
            if not sessions:
                self.target.addItem("（起動中の他のアプリがありません）", None)
            if cur in ids:
                self.target.setCurrentIndex(ids.index(cur))
        else:
            for i, s in enumerate(sessions):
                self.target.setItemText(i, core.session_display(s))
        self.status.setText("保存先: %s" % core.stock_root())

    # ---------- 操作
    def _selected(self, fallback_latest=False):
        out = [core.get_stock(it.data(QtCore.Qt.UserRole)) for it in self.list.selectedItems()]
        out = [s for s in out if s]
        if not out and fallback_latest:
            s = core.latest_stock()
            out = [s] if s else []
        return out

    def _paste(self, stocks):
        for s in stocks:
            if s:
                core.paste_stock(s)

    def on_stock(self):
        if core.stock_copy(self.name_edit.text()):
            self.name_edit.clear()

    def on_stock_animation(self):
        if core.stock_animation(self.name_edit.text() or None):
            self.name_edit.clear()

    def on_paste(self):
        self._paste(self._selected(True))

    def on_partial_paste(self):
        st = self._selected(True)
        if len(st) != 1:
            core.notify("一部だけ貼るストックを 1 つ選んでください", error=True)
            return
        dlg = PartialPasteDialog(st[0], self)
        if (dlg.exec() if hasattr(dlg, "exec") else dlg.exec_()):
            paths = dlg.selected_paths()
            if not paths:
                core.notify("貼り付けるものが選ばれていません", error=True)
                return
            core.paste_stock(st[0], include=paths)

    def _send_to(self, sid):
        stocks = self._selected(True)
        if not sid or not stocks:
            core.notify("送信先またはストックがありません", error=True)
            return
        for s in stocks:
            core.send_stock(s, sid, bool(core.opt("namespace")))
        core.notify("送信しました")

    def on_send(self):
        self._send_to(self.target.currentData())

    def on_rename(self):
        st = self._selected()
        if len(st) != 1:
            core.notify("名前を変えるストックを 1 つ選んでください", error=True)
            return
        name, ok = QtWidgets.QInputDialog.getText(self, "名前変更", "新しい名前", text=st[0].name)
        if ok and name.strip():
            core.rename_stock(st[0], name.strip())
            self.refresh(True)

    def on_delete(self):
        st = self._selected()
        if not st:
            return
        msg = "%d 件のストックを削除しますか？\n（全員の一覧から消えます）\n\n%s" % (
            len(st), "\n".join(s.name for s in st[:10]))
        if QtWidgets.QMessageBox.question(self, "削除", msg) != QtWidgets.QMessageBox.Yes:
            return
        for s in st:
            core.delete_stock(s)
        self.refresh(True)

    def on_open_folder(self):
        st = self._selected()
        path = st[0].path if len(st) == 1 else core.stocks_dir()
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(path))

    def on_change_root(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "ストックの保存先（全アプリ共通）", core.stock_root())
        if d and core.usable_root(d) is None:
            QtWidgets.QMessageBox.warning(
                self, "Stock Paste USD",
                "このフォルダは日本語などの全角文字を含むため、Maya / 3ds Max の USD が読み書きできません。\n"
                "半角英数字だけのフォルダ（例: D:\\stock_paste_usd）を選んでください。\n\n%s" % d)
            return
        if d:
            core.remove_heartbeat()
            core.set_stock_root(os.path.normpath(d))
            core.write_heartbeat()
            self._icons.clear()
            self.refresh(True)

    def on_context_menu(self, pos):
        it = self.list.itemAt(pos)
        if it is not None and not it.isSelected():
            self.list.clearSelection()
            it.setSelected(True)
        m = QtWidgets.QMenu(self)
        sel = self._selected()
        if sel and sel[0].meta.get("kind") == "material":
            m.addAction("選択に割り当て", self.on_paste)
            m.addAction("作るだけ", lambda: [core.build_material_stock(s_) for s_ in sel[:1]])
        else:
            m.addAction("ペースト", self.on_paste)
            m.addAction("一部ペースト...", self.on_partial_paste)
        sub = m.addMenu("送信")
        for s in core.list_sessions():
            sub.addAction(core.session_display(s), lambda sid=s["id"]: self._send_to(sid))
        sub.setEnabled(not sub.isEmpty())
        m.addSeparator()
        m.addAction("名前変更...", self.on_rename)
        m.addAction("フォルダを開く", self.on_open_folder)
        m.addAction("パスをコピー", lambda: [QtWidgets.QApplication.clipboard().setText(s.usd_file)
                                           for s in self._selected()[:1]])
        m.addSeparator()
        m.addAction("削除", self.on_delete)
        (m.exec if hasattr(m, "exec") else m.exec_)(self.list.mapToGlobal(pos))


def _refresh(force=False):
    try:
        if _WINDOW is not None:
            _WINDOW.refresh(force)
    except RuntimeError:
        pass


def show_window():
    global _WINDOW
    try:
        if _WINDOW is not None:
            _WINDOW.refresh(True)
            _WINDOW.show()
            _WINDOW.raise_()
            _WINDOW.activateWindow()
            return _WINDOW
    except RuntimeError:
        _WINDOW = None
    _WINDOW = StockPasteWindow(core.host.main_window())
    core.set_ui_refresh(_refresh)
    _WINDOW.show()
    return _WINDOW


def close_window():
    global _WINDOW
    try:
        if _WINDOW is not None:
            _WINDOW.close()
            _WINDOW.deleteLater()
    except RuntimeError:
        pass
    _WINDOW = None
