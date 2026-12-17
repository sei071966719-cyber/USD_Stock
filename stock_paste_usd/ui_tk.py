# -*- coding: utf-8 -*-
"""tkinter の一覧ウィンドウ（Qt / PySide の無い DCC 用。Unreal Engine の Python には PySide が無い）。
ui.py（Qt）と同じ項目・操作。ウィンドウの描画は DCC の毎フレームの処理から回す（host.ui_pump）。

DCC 側（host）に要るもの:
  ui_pump(fn) -> 止める関数   … fn を毎フレーム呼ぶ（Unreal: register_slate_post_tick_callback）
  owner_hwnd()（任意）         … このウィンドウを DCC のメインウィンドウの上に置くための HWND（Windows）
"""
from __future__ import annotations

import datetime
import math
import os
import subprocess
import sys
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk
from tkinter import font as tkfont

_PKG = __name__.rsplit(".", 1)[0]
_WIN = None
_THUMB = 72          # 一覧のサムネイルの大きさ（画素）

# ui.py と同じ（ウィンドウに出さない項目）
SIMPLE_HIDE = {"paste_instances", "native_materials", "namespace", "point_cache", "thumbnail", "accept"}


def _core():
    """いつも今の core（更新の自動反映で core が読み直されても、古いものを使い続けない）"""
    return sys.modules[_PKG + ".core"]


def _host():
    return _core().host


def _hide():
    return set(getattr(_host(), "UI_HIDE", ()) or ()) | SIMPLE_HIDE


class _Tip(object):
    """マウスを載せたときの説明"""

    def __init__(self, w, text):
        self.w, self.text, self.top = w, text, None
        w.bind("<Enter>", self.show, add="+")
        w.bind("<Leave>", self.hide, add="+")

    def show(self, _e=None):
        if self.top is not None or not self.text:
            return
        self.top = t = tk.Toplevel(self.w)
        t.wm_overrideredirect(True)
        t.wm_geometry("+%d+%d" % (self.w.winfo_rootx() + 10, self.w.winfo_rooty() + self.w.winfo_height() + 4))
        tk.Label(t, text=self.text, justify="left", background="#ffffe0", relief="solid", borderwidth=1,
                 padx=6, pady=4).pack()

    def hide(self, _e=None):
        if self.top is not None:
            self.top.destroy()
            self.top = None


# 配色（Unreal エディタの暗い配色に寄せる。選択色は Unreal の選択の青に近いもの）
BG, FIELD, LINE, BTN, BTN_HOVER = "#242424", "#151515", "#383838", "#383838", "#454545"
FG, DIM = "#d0d0d0", "#8a8a8a"
ACCENT, ACCENT_HOVER = "#1f6fd1", "#2a7de0"
# 作ったツール: 名前と、タイルの下端の細い帯の色（ui.py と同じ）
APP_BADGE = {"maya": ("Maya", "#3a9e96"), "max": ("3ds Max", "#4a7fb0"), "blender": ("Blender", "#c9772a"),
             "houdini": ("Houdini", "#c0603a"), "nuke": ("Nuke", "#b39a2e"), "unreal": ("Unreal", "#8a8a8a"),
             "unity": ("Unity", "#6e6e6e"), "painter": ("Painter", "#a2506f")}
KIND = {"animation": "動き", "material": "マテリアル"}


def _open_path(path):
    try:
        os.startfile(path)
    except AttributeError:
        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path])


class _Tiles(object):
    """サムネイルのタイルの一覧（Canvas）。クリック・Ctrl/Shift で複数選択・ダブルクリック・右クリック・Delete・
    ホイールでスクロール・Ctrl+ホイールで大きさ"""

    def __init__(self, parent, owner):
        self.cv = tk.Canvas(parent, background=FIELD, highlightthickness=0, borderwidth=0)
        sb = ttk.Scrollbar(parent, orient="vertical", command=self.cv.yview)
        self.cv.configure(yscrollcommand=sb.set)
        self.cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.items, self.sel, self.anchor, self.size, self.img_for = [], [], None, 72, None
        self.on_double = self.on_menu = self.on_select = self.on_delete = self.on_zoom = None
        self.font = tkfont.Font(root=owner.root, size=9)
        self.small = tkfont.Font(root=owner.root, size=8)
        self.big = tkfont.Font(root=owner.root, size=10, weight="bold")
        self._w = 0
        self.cv.bind("<Configure>", self._on_resize)
        self.cv.bind("<Button-1>", self._click)
        self.cv.bind("<Control-Button-1>", lambda e: self._click(e, ctrl=True))
        self.cv.bind("<Shift-Button-1>", lambda e: self._click(e, shift=True))
        self.cv.bind("<Double-1>", self._double)
        self.cv.bind("<Button-3>", self._menu)
        self.cv.bind("<MouseWheel>", self._wheel)
        self.cv.bind("<Control-MouseWheel>", lambda e: self.on_zoom and self.on_zoom(8 if e.delta > 0 else -8))
        self.cv.bind("<Delete>", lambda e: self.on_delete and self.on_delete())
        self.cv.bind("<Control-a>", lambda e: self.selection_set([i[0] for i in self.items]))

    # Treeview と同じ呼び方（ウィンドウの操作から使う）
    def selection(self):
        return list(self.sel)

    def selection_set(self, ids):
        ids = [ids] if isinstance(ids, str) else list(ids)
        self.sel = [i for i in ids if self.exists(i)]
        self._draw()
        if self.on_select:
            self.on_select()

    def exists(self, iid):
        return any(i[0] == iid for i in self.items)

    def set_items(self, items, size, img_for, keep_scroll=False):
        y = self.cv.yview()[0] if keep_scroll else 0.0
        self.items, self.size, self.img_for = items, size, img_for
        self.sel = [i for i in self.sel if self.exists(i)]
        self._draw()
        self.cv.yview_moveto(y)

    # 並べ方
    def _cell(self):
        return self.size + 12, self.size + 12 + self.font.metrics("linespace") + self.small.metrics("linespace")

    def _cols(self):
        cw, _ = self._cell()
        return max(1, (max(self.cv.winfo_width(), cw) - 4) // cw)

    def _on_resize(self, e):
        if e.width != self._w:
            self._w = e.width
            self._draw()

    def _elide(self, text, font, width):
        if font.measure(text) <= width:
            return text
        while text and font.measure(text + "…") > width:
            text = text[:-1]
        return text + "…"

    def _draw(self):
        cv = self.cv
        cv.delete("all")
        cw, ch = self._cell()
        cols, s = self._cols(), self.size
        sel = set(self.sel)
        for n, (iid, name, meta, app, stock) in enumerate(self.items):
            x0, y0 = 2 + (n % cols) * cw, 2 + (n // cols) * ch
            on = iid in sel
            if on:
                cv.create_rectangle(x0 + 1, y0 + 1, x0 + cw - 2, y0 + ch - 2, fill="#1b3a5f", outline=ACCENT)
            tx, ty = x0 + 6, y0 + 4
            cv.create_rectangle(tx, ty, tx + s, ty + s, fill="#202020", outline="")
            img = self.img_for(stock) if self.img_for else None
            if img is not None:
                cv.create_image(tx + s // 2, ty + s // 2, image=img)
            else:
                cv.create_text(tx + s // 2, ty + s // 2, text=APP_BADGE.get(app, (app or "USD",))[0],
                               fill="#4a4a4a", font=self.big)
            badge = APP_BADGE.get(app)
            if badge:
                cv.create_rectangle(tx, ty + s - 3, tx + s, ty + s, fill=badge[1], outline="")
            ly = ty + s + 3
            cv.create_text(tx, ly, anchor="nw", text=self._elide(name, self.font, s),
                           fill="#ffffff" if on else FG, font=self.font)
            cv.create_text(tx, ly + self.font.metrics("linespace"), anchor="nw",
                           text=self._elide(meta, self.small, s), fill=DIM, font=self.small)
        rows = (len(self.items) + cols - 1) // cols
        cv.configure(scrollregion=(0, 0, cols * cw, max(rows * ch + 4, 1)))
        if not self.items:
            cv.create_text(max(cv.winfo_width(), 200) // 2, 40, text="ストックがありません", fill=DIM, font=self.font)

    # 操作
    def _index(self, e):
        cw, ch = self._cell()
        x, y = self.cv.canvasx(e.x) - 2, self.cv.canvasy(e.y) - 2
        c, r = int(x // cw), int(y // ch)
        if x < 0 or c >= self._cols():
            return None
        n = r * self._cols() + c
        return n if 0 <= n < len(self.items) else None

    def _click(self, e, ctrl=False, shift=False):
        self.cv.focus_set()
        n = self._index(e)
        if n is None:
            if not ctrl and not shift:
                self.selection_set([])
            return
        iid = self.items[n][0]
        if shift and self.anchor is not None:
            a = next((k for k, it in enumerate(self.items) if it[0] == self.anchor), n)
            lo, hi = min(a, n), max(a, n)
            self.selection_set([it[0] for it in self.items[lo:hi + 1]])
            return
        if ctrl:
            self.selection_set([i for i in self.sel if i != iid] if iid in self.sel else self.sel + [iid])
        else:
            self.selection_set([iid])
        self.anchor = iid

    def _double(self, e):
        if self._index(e) is not None and self.on_double:
            self.on_double()

    def _menu(self, e):
        n = self._index(e)
        if n is not None and self.items[n][0] not in self.sel:
            self.selection_set([self.items[n][0]])
        if self.on_menu:
            self.on_menu(e)

    def _wheel(self, e):
        self.cv.yview_scroll(-1 if e.delta > 0 else 1, "units")


class PartialPasteDialog(object):
    """一部だけ貼る: ストックの階層をチェック付きのツリーで出し、選んだものだけペーストする"""
    ON, OFF = "☑ ", "☐ "

    def __init__(self, parent, stock):
        self.stock, self.result = stock, None
        self.top = t = tk.Toplevel(parent)
        t.title("一部だけ貼る - %s" % stock.name)
        t.geometry("460x560")
        t.transient(parent)
        ttk.Label(t, text="貼り付けるものにチェックを入れてください（親を選ぶと中身もすべて入ります）").pack(anchor="w", padx=8, pady=(8, 2))
        self.filter = tk.StringVar()
        self.filter.trace_add("write", lambda *_: self._apply_filter())
        ttk.Entry(t, textvariable=self.filter).pack(fill="x", padx=8)
        fr = ttk.Frame(t)
        fr.pack(fill="both", expand=True, padx=8, pady=4)
        self.tree = ttk.Treeview(fr, columns=("n",), selectmode="browse")
        self.tree.heading("#0", text="名前")
        self.tree.heading("n", text="メッシュ")
        self.tree.column("n", width=70, anchor="e")
        sb = ttk.Scrollbar(fr, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.checked, self.names, self.parent_of = set(), {}, {}
        try:
            from . import usdkit
            rows = usdkit.list_prims(stock.usd_file)
        except Exception as e:
            rows = []
            ttk.Label(t, text="階層を読めません: %s" % e).pack()
        for path, typ, depth, n, hidden in rows:
            pp = path.rsplit("/", 1)[0]
            self.names[path] = path.rsplit("/", 1)[1] + ("（非表示）" if hidden else "")
            self.parent_of[path] = pp
            self.tree.insert(pp if self.tree.exists(pp) else "", "end", iid=path, text=self.OFF + self.names[path],
                             values=(n,), open=depth <= 1)
        self.tree.bind("<Button-1>", self._click)
        self.tree.bind("<space>", lambda e: self._toggle(self.tree.focus()))
        row = ttk.Frame(t)
        row.pack(fill="x", padx=8, pady=8)
        ttk.Button(row, text="すべて選択", command=lambda: self._set_all(True)).pack(side="left")
        ttk.Button(row, text="すべて解除", command=lambda: self._set_all(False)).pack(side="left", padx=4)
        ttk.Button(row, text="キャンセル", command=t.destroy).pack(side="right")
        ttk.Button(row, text="ペースト", command=self._ok).pack(side="right", padx=4)
        t.grab_set()

    def _show(self, iid):
        self.tree.item(iid, text=(self.ON if iid in self.checked else self.OFF) + self.names[iid])

    def _set(self, iid, on):
        (self.checked.add if on else self.checked.discard)(iid)
        self._show(iid)
        for c in self.tree.get_children(iid):
            self._set(c, on)

    def _toggle(self, iid):
        if iid:
            self._set(iid, iid not in self.checked)

    def _click(self, e):
        if self.tree.identify_region(e.x, e.y) == "tree" and self.tree.identify_element(e.x, e.y) != "Treeitem.indicator":
            self._toggle(self.tree.identify_row(e.y))

    def _set_all(self, on):
        for iid in self.tree.get_children(""):
            self._set(iid, on)

    def _apply_filter(self):
        text = self.filter.get().strip().lower()
        if not text:
            return
        for iid, name in self.names.items():
            if text in name.lower():
                p = self.parent_of.get(iid)
                while p and self.tree.exists(p):
                    self.tree.item(p, open=True)
                    p = self.parent_of.get(p)
                self.tree.see(iid)
                self.tree.selection_set(iid)
                return

    def _ok(self):
        out = []

        def walk(iid):
            if iid in self.checked:
                out.append(iid)          # 親が選ばれていれば子は書かなくてよい
                return
            for c in self.tree.get_children(iid):
                walk(c)
        for iid in self.tree.get_children(""):
            walk(iid)
        self.result = out
        self.top.destroy()


class StockPasteWindow(object):
    def __init__(self):
        c = _core()
        self.root = tk.Tk()
        self.root.withdraw()                   # 隠れた親（ウィンドウは下の Toplevel）
        self.win = w = tk.Toplevel(self.root)
        w.title("%s — %s" % (getattr(sys.modules[_PKG], "TOOL_NAME", "Stock Paste USD"), _host().label()))
        w.geometry("480x680")
        w.minsize(380, 420)
        w.protocol("WM_DELETE_WINDOW", self.close)
        self._images, self._sig, self._sessions, self._stocks = {}, None, [], []
        self._vars = {}
        self._build()
        self._own()
        self.refresh(True)
        self._stop_pump = _host().ui_pump(self._pump)
        c.set_ui_refresh(_refresh)

    # ---------- ウィンドウ
    def _own(self):
        """DCC のメインウィンドウを持ち主にする（DCC の後ろに隠れない・DCC を最小化すると一緒に隠れる）"""
        try:
            owner = _host().owner_hwnd() if hasattr(_host(), "owner_hwnd") else None
            if owner and os.name == "nt":
                import ctypes
                self.win.update_idletasks()
                hwnd = ctypes.windll.user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
                GWLP_HWNDPARENT = -8
                ctypes.windll.user32.SetWindowLongPtrW(ctypes.c_void_p(hwnd), GWLP_HWNDPARENT, ctypes.c_void_p(owner))
        except Exception:
            pass

    def _pump(self):
        try:
            self.root.update()
        except tk.TclError:
            self._dispose()

    def alive(self):
        try:
            return bool(self.win.winfo_exists())
        except Exception:
            return False

    def show(self):
        self.win.deiconify()
        self.win.lift()
        self.win.focus_force()
        self.refresh(True)

    def close(self):
        self._dispose()

    def _dispose(self):
        global _WIN
        try:
            if self._stop_pump:
                self._stop_pump()
        except Exception:
            pass
        self._stop_pump = None
        try:
            self.root.destroy()
        except Exception:
            pass
        if _WIN is self:
            _WIN = None

    # ---------- 作り
    # 並びは ui.py（Qt）と同じ: 上 = 名前・ストック / 含めるもの・設定 / 検索・大きさ、中 = タイル、下 = 送信・ペースト・ステータス
    def _theme(self):
        """Unreal エディタに合わせた暗い配色（tk の既定の Windows の灰色だと Unreal の中で浮く）"""
        w = self.win
        w.configure(background=BG)
        st = ttk.Style(w)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        for nm in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):     # この tk はこのウィンドウ専用
            try:
                tkfont.nametofont(nm, root=self.root).configure(size=9)
            except Exception:
                pass
        st.configure(".", background=BG, foreground=FG, fieldbackground=FIELD, bordercolor=LINE,
                     lightcolor=BG, darkcolor=BG, troughcolor=FIELD, focuscolor=ACCENT, insertcolor=FG,
                     selectbackground=ACCENT, selectforeground="#ffffff")
        st.configure("TButton", background=BTN, padding=(10, 3), relief="flat")
        st.map("TButton", background=[("active", BTN_HOVER), ("pressed", FIELD)])
        st.configure("Primary.TButton", background=ACCENT, foreground="#ffffff", font=self._bold)
        st.map("Primary.TButton", background=[("active", ACCENT_HOVER), ("pressed", ACCENT)])
        st.configure("Tool.TCheckbutton", background=BG, foreground=FG, padding=(6, 2), indicatorsize=0)
        st.configure("Toggle.Toolbutton", background=BG, foreground=DIM, padding=(8, 2), relief="flat")
        st.map("Toggle.Toolbutton", background=[("selected", BTN), ("active", BTN_HOVER)],
               foreground=[("selected", FG)])
        st.configure("Dim.TLabel", foreground=DIM)
        st.configure("TEntry", padding=(4, 3))
        st.configure("TCombobox", arrowcolor=FG, background=BTN)
        st.map("TCombobox", fieldbackground=[("readonly", FIELD)], foreground=[("readonly", FG)])
        st.configure("Vertical.TScrollbar", background=BTN, arrowcolor=DIM, gripcount=0)
        st.configure("Horizontal.TScale", background=BTN)
        st.configure("Treeview", background=FIELD, fieldbackground=FIELD, foreground=FG)
        st.configure("TMenubutton", background=BG, foreground=FG, padding=(8, 2), relief="flat")
        w.option_add("*Menu.background", "#2b2b2b")
        w.option_add("*Menu.foreground", FG)
        w.option_add("*Menu.activeBackground", ACCENT)
        w.option_add("*Menu.activeForeground", "#ffffff")
        w.option_add("*Menu.relief", "flat")

    def _settings_menu(self, parent):
        """めったに変えない設定はメニューへ（ui.py の「設定」と同じ中身）"""
        c, h, hide = _core(), _host(), set(getattr(_host(), "UI_HIDE", ()) or ())
        m = tk.Menu(parent, tearoff=0)

        def check(label, key, after=None):
            if key in hide:
                return
            v = tk.BooleanVar(value=bool(c.opt(key)))
            self._vars[key] = v

            def on():
                _core().set_opt(key, bool(v.get()))
                if after:
                    after()
                self._update_count()
            m.add_checkbutton(label=label, variable=v, command=on)

        def choice(title, key, items):
            sub = tk.Menu(m, tearoff=0)
            keys = [k for k, _ in items]
            cur = c.opt(key)
            v = tk.StringVar(value=cur if cur in keys else keys[0])
            for k, lab in items:
                sub.add_radiobutton(label=lab, value=k, variable=v, command=lambda: _core().set_opt(key, v.get()))
            m.add_cascade(label=title, menu=sub)

        m.add_command(label="書き出し", state="disabled")
        targets_r = list(getattr(h, "RENDER_TARGETS", []) or [])
        if targets_r:
            choice("組むマテリアル", "render_target", targets_r)
        choice("形式", "format", [(".usdc", ".usdc（バイナリ・速い）"), (".usda", ".usda（テキスト）")])
        check("サムネイルを作る", "thumbnail")
        m.add_separator()
        m.add_command(label="貼り付け", state="disabled")
        check("非表示のものも読む", "include_hidden")
        check("同じ形はインスタンス", "paste_instances")
        check("同じツールなら元のマテリアル", "native_materials")
        check("名前空間に入れる（名前の先頭にストック名）", "namespace")
        m.add_separator()
        m.add_command(label="共有", state="disabled")
        check("ほかのアプリから受信する", "accept", after=lambda: _core().write_heartbeat())
        m.add_command(label="保存先を変更...", command=self.on_change_root)
        m.add_command(label="保存先のフォルダを開く", command=lambda: _open_path(_core().stocks_dir()))
        return m

    def _build(self):
        h, hide = _host(), _hide()
        w = self.win
        self._bold = tkfont.Font(root=self.root, size=9, weight="bold")
        self._theme()

        top = ttk.Frame(w)
        top.pack(fill="x", padx=6, pady=(6, 2))
        self.name = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.name)
        e.pack(side="left", fill="x", expand=True)
        e.bind("<Return>", lambda _e: self.on_stock())
        _Tip(e, "ストックの名前（空欄で自動）")
        ttk.Button(top, text=getattr(h, "STOCK_LABEL", "ストック"), style="Primary.TButton",
                   command=self.on_stock).pack(side="left", padx=(4, 0))
        if "animation_only" not in hide:
            mb = ttk.Menubutton(top, text="▾", width=2, style="TMenubutton")
            mm = tk.Menu(mb, tearoff=0)
            mm.add_command(label="動きだけストック", command=self.on_stock_animation)
            mb["menu"] = mm
            mb.pack(side="left")
            _Tip(mb, "動きだけストック: 選んだキャラの動き（ボーン・ブレンドシェイプ・全体の移動）だけ")

        row = ttk.Frame(w)
        row.pack(fill="x", padx=6, pady=2)
        ttk.Label(row, text="含める", style="Dim.TLabel").pack(side="left", padx=(0, 4))
        for label, key, tip in (("マテリアル", "materials", "マテリアルとテクスチャを共通形式で含める"),
                                ("動き", "animation", "再生範囲のアニメーションも書き出す"),
                                ("リグ", "rig", "ジョイント・ウェイト・ブレンドシェイプも書き出す")):
            if key in hide:
                continue
            v = tk.BooleanVar(value=bool(_core().opt(key)))
            v.trace_add("write", lambda *_a, k=key, var=v: _core().set_opt(k, bool(var.get())))
            self._vars[key] = v
            b = ttk.Checkbutton(row, text=label, variable=v, style="Toggle.Toolbutton")
            b.pack(side="left", padx=1)
            _Tip(b, tip)
        for text, fn in getattr(h, "UI_EXTRA_BUTTONS", ()) or ():
            ttk.Button(row, text=text, command=fn).pack(side="left", padx=4)
        sm = ttk.Menubutton(row, text="設定", style="TMenubutton")
        sm["menu"] = self._settings_menu(sm)
        sm.pack(side="right")

        row = ttk.Frame(w)
        row.pack(fill="x", padx=6, pady=(2, 4))
        self.search = tk.StringVar()
        self.search.trace_add("write", lambda *_: self._fill())
        se = ttk.Entry(row, textvariable=self.search)
        se.pack(side="left", fill="x", expand=True)
        _Tip(se, "検索（名前・ツール名・日時）")
        self.size = tk.IntVar(value=_THUMB)
        sc = ttk.Scale(row, from_=48, to=160, variable=self.size, length=90,
                       command=lambda _v: self._fill(keep_scroll=True))
        sc.pack(side="left", padx=(6, 0))
        _Tip(sc, "サムネイルの大きさ（一覧の上で Ctrl+ホイールでも変えられます）")

        # 下の段を先に置く（一覧が広がっても押し出されないように）
        bottom = ttk.Frame(w)
        bottom.pack(side="bottom", fill="x")
        row = ttk.Frame(bottom)
        row.pack(fill="x", padx=6, pady=(4, 2))
        self.target = ttk.Combobox(row, state="readonly", width=18)
        self.target.pack(side="left", fill="x", expand=True)
        _Tip(self.target, "送信先（起動中のほかのアプリ）")
        ttk.Button(row, text="送信", command=self.on_send).pack(side="left", padx=(4, 10))
        if hasattr(h, "undo_last_paste"):
            ttk.Button(row, text="取り消し", command=h.undo_last_paste).pack(side="left", padx=(0, 4))
        ttk.Button(row, text="ペースト", style="Primary.TButton", command=self.on_paste).pack(side="left")
        self.status = tk.StringVar()
        ttk.Label(bottom, textvariable=self.status, style="Dim.TLabel").pack(fill="x", padx=8, pady=(0, 6))

        fr = ttk.Frame(w)
        fr.pack(fill="both", expand=True, padx=6)
        self.list = _Tiles(fr, self)
        self.list.on_double = lambda: self.on_paste()
        self.list.on_menu = self.on_context_menu
        self.list.on_select = self._update_count
        self.list.on_delete = self.on_delete
        self.list.on_zoom = lambda d: (self.size.set(max(48, min(160, self.size.get() + d))), self._fill(keep_scroll=True))
        w.bind("<F2>", lambda e: self.on_rename())
        w.bind("<Control-f>", lambda e: se.focus_set())
        w.bind("<Control-Return>", lambda e: self.on_stock())

    # ---------- 表示
    def _image(self, s, size):
        key = (s.id, os.path.getmtime(s.thumb) if s.thumb else 0)
        full = self._images.get(key)
        if full is None and s.thumb:
            try:
                full = tk.PhotoImage(master=self.root, file=s.thumb)
            except Exception:
                full = False
            self._images[key] = full
        if not full:
            return None
        k = max(1, int(math.ceil(max(full.width(), full.height()) / float(size))))
        sk = key + (k,)
        img = self._images.get(sk)
        if img is None:
            img = full.subsample(k, k) if k > 1 else full
            self._images[sk] = img
        return img

    def _fill(self, keep_scroll=False):
        """検索で絞ってタイルを並べ直す"""
        if not hasattr(self, "list"):
            return
        t = self.search.get().strip().lower()
        items = []
        for s in self._stocks:
            meta = "  ".join(x for x in (APP_BADGE.get(s.app, (s.app or "",))[0], KIND.get(s.meta.get("kind"), ""),
                                         datetime.datetime.fromtimestamp(s.created).strftime("%m/%d %H:%M")) if x)
            if t and not all(x in ("%s %s" % (s.name, meta)).lower() for x in t.split()):
                continue
            items.append((s.id, s.name, meta, s.app or "", s))
        size = int(self.size.get())
        self.list.set_items(items, size, lambda s: self._image(s, size), keep_scroll)
        self._update_count()

    def refresh(self, force=False):
        if not self.alive():
            return
        c = _core()
        sig = c.stocks_signature()
        if force or sig != self._sig:
            self._sig = sig
            self._stocks = c.list_stocks()
            self._fill(keep_scroll=True)
        sessions = c.list_sessions()
        ids = [x["id"] for x in sessions]
        cur = self._sessions[self.target.current()]["id"] if self._sessions and 0 <= self.target.current() < len(self._sessions) else None
        self._sessions = sessions
        self.target["values"] = [c.session_display(x) for x in sessions] or ["（起動中の他のアプリがありません）"]
        self.target.current(ids.index(cur) if cur in ids else 0)
        self._update_count()

    def _update_count(self):
        if not hasattr(self, "list"):
            return
        c = _core()
        n, shown, sel = len(self._stocks), len(self.list.items), len(self.list.selection())
        parts = ["%d 件" % n if shown == n else "%d / %d 件" % (shown, n)]
        if sel:
            parts.append("%d 件を選択" % sel)
        if not c.opt("accept"):
            parts.append("受信しない")
        self.status.set("   ".join(parts) + "   " + c.stock_root())

    # ---------- 操作
    def _selected(self, fallback_latest=False):
        c = _core()
        out = [c.get_stock(i) for i in self.list.selection()]
        out = [s for s in out if s]
        if not out and fallback_latest:
            s = c.latest_stock()
            out = [s] if s else []
        return out

    def on_stock(self):
        if _core().stock_copy(self.name.get()):
            self.name.set("")
            self.refresh(True)

    def on_stock_animation(self):
        if _core().stock_animation(self.name.get() or None):
            self.name.set("")
            self.refresh(True)

    def on_paste(self):
        for s in self._selected(True):
            _core().paste_stock(s)

    def on_partial_paste(self):
        st = self._selected(True)
        if len(st) != 1:
            _core().notify("一部だけ貼るストックを 1 つ選んでください", error=True)
            return
        d = PartialPasteDialog(self.win, st[0])
        self.win.wait_window(d.top)
        if d.result is None:
            return
        if not d.result:
            _core().notify("貼り付けるものが選ばれていません", error=True)
            return
        _core().paste_stock(st[0], include=d.result)

    def _send_to(self, sid):
        stocks = self._selected(True)
        if not sid or not stocks:
            _core().notify("送信先またはストックがありません", error=True)
            return
        for s in stocks:
            _core().send_stock(s, sid, bool(_core().opt("namespace")))
        _core().notify("送信しました")

    def on_send(self):
        i = self.target.current()
        self._send_to(self._sessions[i]["id"] if 0 <= i < len(self._sessions) else None)

    def on_rename(self):
        st = self._selected()
        if len(st) != 1:
            _core().notify("名前を変えるストックを 1 つ選んでください", error=True)
            return
        name = simpledialog.askstring("名前変更", "新しい名前", initialvalue=st[0].name, parent=self.win)
        if name and name.strip():
            _core().rename_stock(st[0], name.strip())
            self.refresh(True)

    def on_delete(self):
        st = self._selected()
        if not st:
            return
        msg = "%d 件のストックを削除しますか？\n（全員の一覧から消えます）\n\n%s" % (len(st), "\n".join(s.name for s in st[:10]))
        if not messagebox.askyesno("削除", msg, parent=self.win):
            return
        for s in st:
            _core().delete_stock(s)
        self.refresh(True)

    def on_open_folder(self):
        st = self._selected()
        path = st[0].path if len(st) == 1 else _core().stocks_dir()
        _open_path(path)

    def on_change_root(self):
        c = _core()
        d = filedialog.askdirectory(parent=self.win, title="ストックの保存先（全アプリ共通）", initialdir=c.stock_root())
        if not d:
            return
        if c.usable_root(d) is None:
            messagebox.showwarning("Stock Paste USD",
                                   "このフォルダは日本語などの全角文字を含むため、Maya / 3ds Max の USD が読み書きできません。\n"
                                   "半角英数字だけのフォルダ（例: D:\\stock_paste_usd）を選んでください。\n\n%s" % d, parent=self.win)
            return
        c.remove_heartbeat()
        c.set_stock_root(os.path.normpath(d))
        c.write_heartbeat()
        self._images.clear()
        self.refresh(True)

    def on_context_menu(self, e):
        c = _core()
        m = tk.Menu(self.win, tearoff=0)
        sel = self._selected()
        if sel and sel[0].meta.get("kind") == "material":
            m.add_command(label="選択に割り当て", command=self.on_paste)
            m.add_command(label="作るだけ", command=lambda: [c.build_material_stock(s_) for s_ in sel[:1]])
        else:
            m.add_command(label="ペースト", command=self.on_paste)
            m.add_command(label="一部ペースト...", command=self.on_partial_paste)
        sub = tk.Menu(m, tearoff=0)
        sessions = c.list_sessions()
        for s in sessions:
            sub.add_command(label=c.session_display(s), command=lambda sid=s["id"]: self._send_to(sid))
        m.add_cascade(label="送信", menu=sub, state="normal" if sessions else "disabled")
        m.add_separator()
        m.add_command(label="名前変更...", command=self.on_rename)
        m.add_command(label="フォルダを開く", command=self.on_open_folder)

        def copy_path():
            if sel:
                self.win.clipboard_clear()
                self.win.clipboard_append(sel[0].usd_file)
        m.add_command(label="パスをコピー", command=copy_path)
        m.add_separator()
        m.add_command(label="削除", command=self.on_delete)
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()


def _refresh(force=False):
    if _WIN is not None and _WIN.alive():
        _WIN.refresh(force)


def show_window():
    global _WIN
    if _WIN is not None and _WIN.alive():
        _WIN.show()
        return _WIN
    _WIN = StockPasteWindow()
    return _WIN


def close_window():
    global _WIN
    if _WIN is not None:
        _WIN.close()
    _WIN = None
