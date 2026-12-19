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
# PySide6 では QtGui、PySide2 では QtWidgets にある
_QActionGroup = getattr(QtGui, "QActionGroup", None) or QtWidgets.QActionGroup
_QShortcut = getattr(QtGui, "QShortcut", None) or QtWidgets.QShortcut

# 作ったツール。色はタイルの下端の細い帯にだけ使う（Unreal のコンテンツブラウザのアセットの種類の色の帯と同じ見せ方）
APP_BADGE = {"maya": ("Maya", "#3a9e96"), "max": ("3ds Max", "#4a7fb0"), "blender": ("Blender", "#c9772a"),
             "houdini": ("Houdini", "#c0603a"), "nuke": ("Nuke", "#b39a2e"), "unreal": ("Unreal", "#8a8a8a"),
             "unity": ("Unity", "#6e6e6e"),
             "painter": ("Painter", "#a2506f")}
KIND_LABEL = {"animation": "Animation", "material": "Materials"}
ROLE_META = 0x0101          # Qt.UserRole + 1: 2 行目（ツール・日時）
ROLE_APP = 0x0102
_WINDOW = None
_TOAST = None
# 主な操作（ストック・ペースト）のボタン。色は DCC のテーマの選択色を使う（独自の色を足さない）
_PRIMARY_QSS = ("QPushButton#spuPrimary, QToolButton#spuPrimary{background:palette(highlight);color:palette(highlighted-text);"
                "border:none;border-radius:2px;padding:4px 14px;font-weight:bold;}"
                "QPushButton#spuPrimary:hover, QToolButton#spuPrimary:hover{background:palette(highlight);}"
                "QPushButton#spuPrimary:pressed, QToolButton#spuPrimary:pressed{padding-top:5px;}")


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
    t = QtWidgets.QLabel(text, parent)
    t.setWindowFlags(QtCore.Qt.ToolTip | QtCore.Qt.FramelessWindowHint)
    # DCC のビューポート内メッセージ（Maya の inViewMessage）に合わせた、色を足さない落ち着いた帯。エラーだけ左端を赤に
    t.setStyleSheet("QLabel{background:#2a2a2a;color:#ddd;border:1px solid #444;border-left:3px solid %s;"
                    "padding:7px 14px;font-size:12px;}" % ("#d9534f" if error else "#666"))
    t.adjustSize()
    g = parent.geometry()
    t.move(g.x() + (g.width() - t.width()) // 2, g.y() + 70)
    t.show()
    QtCore.QTimer.singleShot(3000, t.close)
    _TOAST = t



# ウィンドウに出さない項目（既定値のまま動く。設定は ~/.stock_paste_usd/config.json で変えられる）
#   paste_instances = 同じ形はインスタンス（オン）、native_materials = 同じツールなら元のマテリアル（オン）、
#   namespace = 名前空間（オフ）、point_cache = 頂点アニメを USD から読む（オン）、thumbnail = サムネイル（オン）
SIMPLE_HIDE = {"paste_instances", "native_materials", "namespace", "point_cache", "thumbnail"}

class _StockList(QtWidgets.QListWidget):
    deletePressed = QtCore.Signal()

    def keyPressEvent(self, ev):
        if ev.key() in (QtCore.Qt.Key_Delete, QtCore.Qt.Key_Backspace):
            self.deletePressed.emit()
            return
        super(_StockList, self).keyPressEvent(ev)


class _TileDelegate(QtWidgets.QStyledItemDelegate):
    """アセットブラウザのタイル: サムネイル（下端に作ったツールの色の帯）・名前 1 行（左寄せ・省略）・灰色の 2 行目。
    参考: Unreal のコンテンツブラウザ（タイル・種類の色の帯）、Blender のアセットブラウザ（サムネイル＋名前）"""

    def __init__(self, view):
        super(_TileDelegate, self).__init__(view)
        self.view = view

    def thumb(self):
        return self.view.iconSize().width()

    def sizeHint(self, option, index):
        s = self.thumb()
        fm = option.fontMetrics
        return QtCore.QSize(s + 8, s + 10 + fm.height() * 2 + 2)

    def paint(self, p, option, index):
        p.save()
        pal = option.palette
        r = option.rect.adjusted(2, 2, -2, -2)
        sel = bool(option.state & QtWidgets.QStyle.State_Selected)
        hover = bool(option.state & QtWidgets.QStyle.State_MouseOver)
        if sel:
            c = QtGui.QColor(pal.color(QtGui.QPalette.Highlight))
            c.setAlpha(70)
            p.fillRect(r, c)
        elif hover:
            p.fillRect(r, QtGui.QColor(255, 255, 255, 14))
        s = self.thumb()
        tr = QtCore.QRect(r.x() + (r.width() - s) // 2, r.y() + 2, s, s)
        p.fillRect(tr, QtGui.QColor("#202020"))
        pm = index.data(QtCore.Qt.DecorationRole)
        if isinstance(pm, QtGui.QIcon):
            pm = pm.pixmap(s, s)
        app = index.data(ROLE_APP) or ""
        if pm is not None and not pm.isNull():
            img = pm.scaled(s, s, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
            p.drawPixmap(tr.x() + (s - img.width()) // 2, tr.y() + (s - img.height()) // 2, img)
        else:
            # サムネイルが無い: ツール名を薄く（何で作ったかは分かるように）
            p.setPen(QtGui.QColor("#4a4a4a"))
            f = QtGui.QFont(option.font)
            f.setPixelSize(max(10, s // 7))
            f.setBold(True)
            p.setFont(f)
            p.drawText(tr, QtCore.Qt.AlignCenter, APP_BADGE.get(app, (app or "USD",))[0])
        badge = APP_BADGE.get(app)
        if badge:
            p.fillRect(QtCore.QRect(tr.x(), tr.bottom() - 2, s, 3), QtGui.QColor(badge[1]))
        if sel:
            p.setPen(QtGui.QPen(pal.color(QtGui.QPalette.Highlight), 1))
            p.drawRect(r.adjusted(0, 0, -1, -1))
        fm = option.fontMetrics
        tx = QtCore.QRect(tr.x(), tr.bottom() + 4, s, fm.height())
        p.setFont(option.font)
        p.setPen(pal.color(QtGui.QPalette.HighlightedText if sel else QtGui.QPalette.Text))
        p.drawText(tx, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                   fm.elidedText(index.data(QtCore.Qt.DisplayRole) or "", QtCore.Qt.ElideRight, s))
        f2 = QtGui.QFont(option.font)
        f2.setPointSizeF(max(6.5, option.font.pointSizeF() * 0.88))
        p.setFont(f2)
        p.setPen(QtGui.QColor("#8a8a8a"))
        fm2 = QtGui.QFontMetrics(f2)
        tx2 = QtCore.QRect(tr.x(), tx.bottom() + 1, s, fm.height())
        p.drawText(tx2, QtCore.Qt.AlignLeft | QtCore.Qt.AlignVCenter,
                   fm2.elidedText(index.data(ROLE_META) or "", QtCore.Qt.ElideRight, s))
        p.restore()


class PartialPasteDialog(QtWidgets.QDialog):
    """一部だけ貼る: ストックの階層をチェックボックス付きのツリーで出し、選んだものだけペーストする"""

    def __init__(self, stock, parent=None):
        super(PartialPasteDialog, self).__init__(parent)
        self.stock = stock
        self.setWindowTitle("Selective Paste - %s" % stock.name)
        self.resize(460, 560)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(QtWidgets.QLabel("Select items to paste. Selecting a parent includes its children."))
        self.filter = QtWidgets.QLineEdit()
        self.filter.setPlaceholderText("Filter by Name")
        self.filter.textChanged.connect(self._apply_filter)
        lay.addWidget(self.filter)
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["Name", "Meshes"])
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
            it = QtWidgets.QTreeWidgetItem([path.rsplit("/", 1)[1] + (" (Hidden)" if hidden else ""), str(n)])
            it.setData(0, QtCore.Qt.UserRole, path)
            it.setFlags(it.flags() | QtCore.Qt.ItemIsUserCheckable)
            it.setCheckState(0, QtCore.Qt.Unchecked)
            (items[parent_path].addChild(it) if parent_path in items else self.tree.addTopLevelItem(it))
            items[path] = it
        self.tree.expandToDepth(1)
        self.tree.itemChanged.connect(self._on_changed)
        row = QtWidgets.QHBoxLayout()
        for label, fn in (("Select All", lambda: self._set_all(QtCore.Qt.Checked)),
                          ("Deselect All", lambda: self._set_all(QtCore.Qt.Unchecked))):
            b = QtWidgets.QPushButton(label)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        ok = QtWidgets.QPushButton("Paste")
        ok.setDefault(True)
        ok.clicked.connect(self.accept)
        cancel = QtWidgets.QPushButton("Cancel")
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
        self.setWindowTitle("%s — %s" % (TOOL_NAME, core.host.label()))
        self.resize(460, 660)
        self._icons = {}
        self._sig = None
        self._build()
        self.refresh(True)

    # ---------- 組み立て
    # 参考にした並び（Unreal のコンテンツブラウザ・Blender のアセットブラウザ・Quixel Bridge）:
    #   上 = 作る操作と検索・表示の大きさ・設定のメニュー / 中 = サムネイルのタイル / 下 = 件数と主な操作（ペースト）
    #   めったに変えない設定は「設定」メニューへ（ボタンやチェックを並べない）
    def _hidden(self):
        return set(getattr(core.host, "UI_HIDE", ()) or ())

    def _toggle(self, label, key, tip=None):
        """書き出しに含めるもの: 押したままになる平らなボタン（DCC のツールバーのトグルと同じ見た目）"""
        b = QtWidgets.QToolButton()
        b.setText(label)
        b.setCheckable(True)
        b.setAutoRaise(True)
        b.setChecked(bool(core.opt(key)))
        b.toggled.connect(lambda v, k=key: core.set_opt(k, bool(v)))
        if tip:
            b.setToolTip(tip)
        b.setVisible(key not in self._hidden())
        return b

    def _menu_check(self, menu, label, key, tip=None, after=None):
        if key in self._hidden():
            return None
        a = menu.addAction(label)
        a.setCheckable(True)
        a.setChecked(bool(core.opt(key)))
        if tip:
            a.setToolTip(tip)

        def on(v, k=key):
            core.set_opt(k, bool(v))
            if after:
                after()
        a.toggled.connect(on)
        return a

    def _menu_choice(self, menu, title, key, items, tip=None):
        """値を 1 つ選ぶ設定: サブメニューのラジオ（今の値をタイトルに出す）"""
        sub = menu.addMenu(title)
        if tip:
            sub.setToolTipsVisible(True)
            sub.menuAction().setToolTip(tip)
        grp = _QActionGroup(sub)
        grp.setExclusive(True)
        cur = core.opt(key)
        keys = [k for k, _ in items]
        if cur not in keys:
            cur = keys[0]

        def label(k):
            return "%s: %s" % (title, dict(items)[k])
        for k, lab in items:
            a = sub.addAction(lab)
            a.setCheckable(True)
            a.setChecked(k == cur)
            grp.addAction(a)
            a.triggered.connect(lambda _c=False, k_=k: (core.set_opt(key, k_), sub.setTitle(label(k_))))
        sub.setTitle(label(cur))
        return sub

    def _settings_menu(self):
        h = core.host
        hide = self._hidden()
        m = QtWidgets.QMenu(self)
        m.setToolTipsVisible(True)
        m.addSection("Export")
        if getattr(h, "RIG_BAKE", False) and "rig" not in hide:
            self._menu_choice(m, "Rig Baking", "rig_bake",
                              [("auto", "Auto"), ("always", "Always"), ("never", "Never")],
                              "Auto = ジョイントのチェーンが分かれたリグだけ焼き込む\n"
                              "Always = スキンがあれば必ず焼き込む（コントローラーの形はボーンに付けて持っていく）\n"
                              "Never = Maya USD のスケルトンのまま")
        targets_r = list(getattr(h, "RENDER_TARGETS", []) or [])
        if targets_r:
            self._menu_choice(m, "Target Material", "render_target", targets_r,
                              "ペースト先で作るマテリアル（選んだレンダラーが無いときは、いつもの組み方）")
        self._menu_choice(m, "USD Format", "format", [(".usdc", "USDC (Binary)"), (".usda", "USDA (Text)")])
        self._menu_check(m, "Generate Thumbnail", "thumbnail")
        m.addSection("Paste")
        self._menu_check(m, "Include Hidden", "include_hidden",
                         "オフ: 非表示のオブジェクトは読み込まない（大きな背景で速い）")
        self._menu_check(m, "Use Instances", "paste_instances",
                         "ストックでまとめた同じ形のメッシュを、形を共有してペーストする（シーンが軽くなる）")
        if getattr(h, "POINT_CACHE", False) is True:
            self._menu_check(m, "USD Point Cache", "point_cache",
                             "オフ: Maya USD の標準の読み込み（重い。ストックを消してもアニメーションが残る）")
        self._menu_check(m, "Restore Materials", "native_materials",
                         "同じツールで作ったストックは、元のマテリアル（ノード構成・全設定）をそのまま再現する")
        self._menu_check(m, "Use Namespace", "namespace",
                         "Maya: ストック名の名前空間へ / その他: 名前の先頭にストック名を付ける")
        targets = list(getattr(h, "MATERIAL_TARGETS", []) or [])
        if targets:
            self._menu_choice(m, "Materials", "material_target", [(t, t) for t in targets],
                              "ペースト時に作るマテリアルの種類（auto = 元に近いものを自動で選ぶ）")
        modes = list(getattr(h, "UDIM_MODES", []) or [])
        if modes:
            self._menu_choice(m, "UDIM", "max_udim", [(k, lab.replace("UDIM: ", "")) for k, lab in modes],
                              "Single Map = レンダラーの UDIM 対応マップ 1 つ / Per Tile = タイルごとの Bitmap（ビューポートにも出る）")
        m.addSection("Sharing")
        m.addAction("Change Location…", self.on_change_root)
        m.addAction("Open Location", lambda: QtGui.QDesktopServices.openUrl(
            QtCore.QUrl.fromLocalFile(core.stocks_dir())))
        return m

    def _build(self):
        self.setStyleSheet(_PRIMARY_QSS)
        hide = self._hidden()
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 4)
        lay.setSpacing(4)

        # 1 段目: 名前・ストック（主な操作）
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(4)
        self.name_edit = QtWidgets.QLineEdit()
        self.name_edit.setPlaceholderText("Name (optional)")
        self.name_edit.setClearButtonEnabled(True)
        self.name_edit.returnPressed.connect(self.on_stock)
        row.addWidget(self.name_edit, 1)
        sb = QtWidgets.QToolButton()
        sb.setObjectName("spuPrimary")
        sb.setText(getattr(core.host, "STOCK_LABEL", "Stock"))
        sb.setToolTip("選んだものをストックします（Ctrl+Enter）")
        sb.clicked.connect(self.on_stock)
        if "animation_only" not in hide:
            mm = QtWidgets.QMenu(sb)
            a = mm.addAction("Stock Motion")
            a.setToolTip("選んだキャラのアニメーション（ボーン・ブレンドシェイプ・全体の移動）だけ。\n"
                         "ペーストすると、選んでいるキャラに名前で対応付けてアニメーションを付けます")
            a.triggered.connect(self.on_stock_animation)
            mm.setToolTipsVisible(True)
            sb.setMenu(mm)
            sb.setPopupMode(QtWidgets.QToolButton.MenuButtonPopup)
        row.addWidget(sb)
        lay.addLayout(row)

        # 2 段目: 含めるもの（トグル）・設定メニュー
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(2)
        lab = QtWidgets.QLabel("Include")
        lab.setStyleSheet("color:#8a8a8a;")
        row.addWidget(lab)
        row.addWidget(self._toggle("Materials", "materials", "マテリアルとテクスチャを共通形式で含める"))
        row.addWidget(self._toggle("Animation", "animation", "再生範囲のアニメーションも書き出す（オフなら今のフレームだけ・速い）"))
        row.addWidget(self._toggle("Rig", "rig", "ジョイント・ウェイト・ブレンドシェイプ（とコントローラーの形）も書き出す"))
        for text, fn in getattr(core.host, "UI_EXTRA_BUTTONS", ()) or ():
            x = QtWidgets.QToolButton()
            x.setText(text)
            x.setAutoRaise(True)
            x.clicked.connect(lambda _c=False, f=fn: f())
            row.addWidget(x)
        row.addStretch(1)
        st = QtWidgets.QToolButton()
        st.setText("Settings")
        st.setAutoRaise(True)
        st.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        st.setMenu(self._settings_menu())
        row.addWidget(st)
        lay.addLayout(row)

        # 3 段目: 検索・サムネイルの大きさ
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(6)
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("Search")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._apply_search)
        row.addWidget(self.search, 1)
        self.size = QtWidgets.QSlider(QtCore.Qt.Horizontal)
        self.size.setRange(56, 192)
        self.size.setSingleStep(8)
        self.size.setValue(96)
        self.size.setFixedWidth(90)
        self.size.setToolTip("サムネイルの大きさ（一覧の上で Ctrl+ホイールでも変えられます）")
        self.size.valueChanged.connect(self._set_tile)
        row.addWidget(self.size)
        lay.addLayout(row)

        self.list = _StockList()
        self.list.setViewMode(QtWidgets.QListView.IconMode)
        self.list.setResizeMode(QtWidgets.QListView.Adjust)
        self.list.setMovement(QtWidgets.QListView.Static)
        self.list.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.list.setUniformItemSizes(True)
        self.list.setMouseTracking(True)
        self.list.setSpacing(2)
        self.list.setFrameShape(QtWidgets.QFrame.NoFrame)
        self.list.setItemDelegate(_TileDelegate(self.list))
        self.list.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.on_context_menu)
        self.list.itemDoubleClicked.connect(lambda it: self._paste([core.get_stock(it.data(QtCore.Qt.UserRole))]))
        self.list.deletePressed.connect(self.on_delete)
        self.list.viewport().installEventFilter(self)
        self.list.itemSelectionChanged.connect(self._update_count)
        lay.addWidget(self.list, 1)
        self._set_tile(self.size.value())

        # 下: 件数・取り消し・ペースト
        row = QtWidgets.QHBoxLayout()
        row.setSpacing(4)
        if hasattr(core.host, "undo_last_paste"):
            u = QtWidgets.QPushButton("Undo")
            u.setToolTip("直前のペーストを取り消します")
            u.clicked.connect(core.host.undo_last_paste)
            row.addWidget(u)
        b = QtWidgets.QPushButton("Paste")
        b.setObjectName("spuPrimary")
        b.setToolTip("選んだストックをペーストします（選んでいなければ最新のもの。ダブルクリックでもペーストできます）")
        b.clicked.connect(self.on_paste)
        row.addWidget(b)
        lay.addLayout(row)

        # ステータスバー: 件数・保存先（右クリックのメニューに名前変更・削除など）
        self.status = QtWidgets.QLabel()
        self.status.setStyleSheet("color:#8a8a8a;font-size:11px;")
        self.status.setTextInteractionFlags(QtCore.Qt.TextSelectableByMouse)
        lay.addWidget(self.status)
        _QShortcut(QtGui.QKeySequence("Ctrl+Return"), self, self.on_stock)
        _QShortcut(QtGui.QKeySequence("F2"), self, self.on_rename)
        _QShortcut(QtGui.QKeySequence("Ctrl+F"), self, self.search.setFocus)

    def _set_tile(self, s):
        self.list.setIconSize(QtCore.QSize(s, s))
        fm = self.list.fontMetrics()
        self.list.setGridSize(QtCore.QSize(s + 12, s + 14 + fm.height() * 2))

    def eventFilter(self, obj, ev):
        # 一覧の上で Ctrl+ホイール: サムネイルの大きさ（Blender・Unreal と同じ操作）
        if ev.type() == QtCore.QEvent.Wheel and ev.modifiers() & QtCore.Qt.ControlModifier:
            d = ev.angleDelta().y()
            self.size.setValue(self.size.value() + (16 if d > 0 else -16))
            return True
        return super(StockPasteWindow, self).eventFilter(obj, ev)

    def _apply_search(self, text=None):
        t = (self.search.text() if text is None else text).strip().lower()
        for i in range(self.list.count()):
            it = self.list.item(i)
            hay = ("%s %s" % (it.text(), it.data(ROLE_META) or "")).lower()
            it.setHidden(bool(t) and not all(w in hay for w in t.split()))
        self._update_count()

    def _update_count(self):
        n = self.list.count()
        shown = sum(1 for i in range(n) if not self.list.item(i).isHidden())
        sel = len(self.list.selectedItems())
        parts = ["%d items" % n if shown == n else "%d / %d items" % (shown, n)]
        if sel:
            parts.append("%d selected" % sel)
        root = core.stock_location()
        self.status.setText("   ".join(parts) + "   " + root)
        self.status.setToolTip("保存先: %s" % root)

    # ---------- 表示
    def _icon(self, stock):
        key = stock.thumb_key
        pm = self._icons.get(key)
        if pm is not None:
            return pm
        pm = QtGui.QPixmap(stock.thumb) if stock.thumb else QtGui.QPixmap()
        if not pm.isNull() and max(pm.width(), pm.height()) > 256:
            pm = pm.scaled(256, 256, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation)
        self._icons[key] = pm
        return pm

    def refresh(self, force=False):
        if not self.isVisible() and not force:
            return
        sig = core.stocks_signature()
        if force or sig != self._sig:
            if self._sig and self._sig[0] != sig[0]:
                self.list.clearSelection()
                self._icons.clear()
            self._sig = sig
            selected = set(it.data(QtCore.Qt.UserRole) for it in self.list.selectedItems())
            self.list.clear()
            for s in core.list_stocks(sig, force):
                it = QtWidgets.QListWidgetItem(s.name)
                it.setData(QtCore.Qt.DecorationRole, self._icon(s))
                meta = [APP_BADGE.get(s.app, (s.app or "",))[0], KIND_LABEL.get(s.meta.get("kind"), ""),
                        datetime.datetime.fromtimestamp(s.created).strftime("%m/%d %H:%M")]
                it.setData(ROLE_META, "  ".join(x for x in meta if x))
                it.setData(ROLE_APP, s.app or "")
                it.setData(QtCore.Qt.UserRole, s.id)
                it.setToolTip(s.tooltip())
                self.list.addItem(it)
                if s.id in selected:
                    it.setSelected(True)
            self._apply_search()
        self._update_count()

    # ---------- 操作
    def _selected(self, fallback_latest=False):
        if self._sig and self._sig[0] != core.stock_root():
            self.refresh(True)
            core.notify("保存先が変わりました。ストックを選び直してください。", error=True)
            return []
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

    def on_rename(self):
        st = self._selected()
        if len(st) != 1:
            core.notify("名前を変えるストックを 1 つ選んでください", error=True)
            return
        name, ok = QtWidgets.QInputDialog.getText(self, "Rename", "New Name", text=st[0].name)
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
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Library Location (All Apps)", core.stock_root())
        if d and core.usable_root(d) is None:
            QtWidgets.QMessageBox.warning(
                self, "Stock Paste USD",
                "このフォルダは日本語などの全角文字を含むため、Maya / 3ds Max の USD が読み書きできません。\n"
                "半角英数字だけのフォルダ（例: D:\\stock_paste_usd）を選んでください。\n\n%s" % d)
            return
        if d:
            core.set_stock_root(os.path.normpath(d))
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
            m.addAction("Assign", self.on_paste)
            m.addAction("Create Only", lambda: [core.build_material_stock(s_) for s_ in sel[:1]])
        else:
            m.addAction("Paste", self.on_paste)
            m.addAction("Selective Paste…", self.on_partial_paste)
        m.addSeparator()
        m.addAction("Rename…", self.on_rename)
        m.addAction("Open Folder", self.on_open_folder)
        m.addAction("Copy Path", lambda: [QtWidgets.QApplication.clipboard().setText(s.usd_file)
                                           for s in self._selected()[:1]])
        m.addSeparator()
        m.addAction("Delete", self.on_delete)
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
