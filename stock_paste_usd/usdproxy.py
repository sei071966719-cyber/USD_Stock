# -*- coding: utf-8 -*-
"""
Python に USD（pxr）が入っていないツール（Substance 3D Painter など）で、usdkit の USD 処理を
別のプロセス（usdworker.py）に任せる。install() すると usdkit の該当する関数が置き換わるので、
core からはふだんどおり usdkit.xxx() を呼べばよい。

USD の Python を持つ実行ファイルは、次の順に探す:
  1. 環境変数 STOCK_PASTE_USD_PYTHON
  2. 設定（config.json の "usd_python"）
  3. Blender に付属の Python（Blender 3.x 以降は USD の Python を同梱している。新しい版を優先）
"""
from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import threading

from . import usdkit

# pxr を使う関数（純粋な Python の関数はそのまま手元で動かす）
PXR_FUNCS = ["finalize_stock", "instance_groups", "list_prims", "prepare_import", "read_animation", "read_materials",
             "render_thumbnail", "stage_info", "strip_to_animation", "write_mesh_extras", "write_visible_layer",
             "tidy_painter_export", "remove_temp", "meshes_without_uv", "deactivate_prims", "write_material_scope", "uv_tiles"]

_WORKER = None
_LOCK = threading.Lock()
START_TIMEOUT_SEC = 60.0


def has_pxr():
    try:
        import pxr  # noqa: F401
        return True
    except Exception:
        return False


def _fixed_drives():
    """ローカルのハードディスク（"C:\\" など）。CD や USB、ネットワークドライブは見ない（空のドライブで止まらないように）"""
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        mask = k32.GetLogicalDrives()
        out = []
        for i in range(26):
            if mask & (1 << i):
                d = chr(65 + i) + ":\\"
                if k32.GetDriveTypeW(ctypes.c_wchar_p(d)) == 3:   # DRIVE_FIXED
                    out.append(d)
        return out
    except Exception:
        return []


def _registry_blender_dirs():
    """「アプリと機能」に登録された Blender のインストール先（D ドライブなどに入れた場合）"""
    out = []
    try:
        import winreg
    except Exception:
        return out
    path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (getattr(winreg, "KEY_WOW64_64KEY", 0), getattr(winreg, "KEY_WOW64_32KEY", 0)):
            try:
                key = winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view)
            except OSError:
                continue
            try:
                i = 0
                while True:
                    try:
                        name = winreg.EnumKey(key, i)
                    except OSError:
                        break
                    i += 1
                    try:
                        with winreg.OpenKey(key, name) as sub:
                            disp = str(winreg.QueryValueEx(sub, "DisplayName")[0])
                            if not disp.lower().startswith("blender"):
                                continue
                            loc = ""
                            try:
                                loc = str(winreg.QueryValueEx(sub, "InstallLocation")[0])
                            except OSError:
                                pass
                            if not loc:
                                try:
                                    icon = str(winreg.QueryValueEx(sub, "DisplayIcon")[0]).split(",")[0].strip('"')
                                    loc = os.path.dirname(icon)
                                except OSError:
                                    pass
                            if loc:
                                out.append(loc)
                    except OSError:
                        continue
            finally:
                winreg.CloseKey(key)
    return out


def _blender_pythons():
    out = []
    roots = [os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramW6432", "")]
    # 別のドライブの Program Files（D:\Program Files\Blender Foundation など）
    roots += [d + r"Program Files" for d in _fixed_drives()]
    for r in filter(None, set(roots)):
        out += glob.glob(os.path.join(r, "Blender Foundation", "Blender *", "*", "python", "bin", "python.exe"))
    for d in _registry_blender_dirs():
        out += glob.glob(os.path.join(d, "*", "python", "bin", "python.exe"))
    # Steam 版など
    out += glob.glob(os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Steam", "steamapps", "common", "Blender",
                                  "*", "python", "bin", "python.exe"))

    def ver(p):
        m = re.search(r"[\\/](\d+)\.(\d+)[\\/]python[\\/]", p)
        return (int(m.group(1)), int(m.group(2))) if m else (0, 0)
    return sorted(set(out), key=ver, reverse=True)


def find_python():
    cands = []
    env = os.environ.get("STOCK_PASTE_USD_PYTHON")
    if env:
        cands.append(env)
    try:
        from . import core
        c = core.load_config().get("usd_python")
        if c:
            cands.append(c)
    except Exception:
        pass
    cands += _blender_pythons()
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


class _Worker(object):
    def __init__(self, python):
        here = os.path.dirname(os.path.abspath(__file__))
        self.python = python
        env = dict(os.environ)
        for k in list(env):
            if k.startswith(("PYTHON", "PXR_")):          # 呼び出し元の Python の設定を持ち込まない
                env.pop(k)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            from . import core
            log = open(os.path.join(core.temp_dir(), "usdworker.log"), "a", encoding="utf-8", errors="ignore")
        except Exception:
            log = subprocess.DEVNULL
        self.log = log
        self.p = subprocess.Popen([python, "-u", os.path.join(here, "usdworker.py")], stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, stderr=log, env=env, creationflags=flags)
        # 起動しないまま応答が無い（壊れた Python など）ときに、ツールが固まり続けないように
        guard = threading.Timer(START_TIMEOUT_SEC, self._kill)
        guard.daemon = True
        guard.start()
        try:
            first = self._read()
            if not first.get("ok"):
                raise RuntimeError("USD の処理用のプロセスを起動できません: %s" % first.get("error"))
        except Exception:
            self.close()
            raise
        finally:
            guard.cancel()

    def _kill(self):
        try:
            self.p.kill()
        except Exception:
            pass

    def _read(self):
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("USD の処理用のプロセスが終了しました（%s）" % self.python)
            line = line.strip()
            if line.startswith(b"{"):           # ライブラリが標準出力に書いた行は読み飛ばす
                return json.loads(line.decode("utf-8"))

    def call(self, fn, args, kw):
        req = {"fn": fn, "args": args, "kw": kw, "temp_dir": usdkit.TEMP_DIR}
        self.p.stdin.write((json.dumps(req, ensure_ascii=False, default=_conv) + "\n").encode("utf-8"))
        self.p.stdin.flush()
        try:
            res = self._read()
        except Exception:
            self.close()                # 途中で落ちた・壊れた応答: 次の呼び出しで起動し直す
            raise
        if not res.get("ok"):
            raise RuntimeError("USD の処理でエラー（%s）:\n%s" % (fn, res.get("error")))
        return res.get("result")

    def alive(self):
        return self.p.poll() is None

    def close(self):
        try:
            self.p.stdin.write(b'{"fn": "_quit"}\n')
            self.p.stdin.flush()
            self.p.stdin.close()
            self.p.wait(3)
        except Exception:
            try:
                self.p.kill()
            except Exception:
                pass
        for f in (self.p.stdout, self.p.stderr):
            try:
                if f:
                    f.close()
            except Exception:
                pass
        try:
            if self.log not in (None, subprocess.DEVNULL):
                self.log.close()
        except Exception:
            pass


def _conv(o):
    if isinstance(o, (set, tuple, frozenset)):
        return list(o)
    if hasattr(o, "usd_file"):              # Stock などは渡さない
        return None
    return str(o)


def call(fn, *args, **kw):
    global _WORKER
    with _LOCK:
        if _WORKER is None or not _WORKER.alive():
            py = find_python()
            if not py:
                raise RuntimeError("USD を処理できる Python が見つかりません。Blender（無料）をインストールするか、"
                                   "環境変数 STOCK_PASTE_USD_PYTHON に USD 入りの python.exe を指定してください")
            _WORKER = _Worker(py)
        return _WORKER.call(fn, list(args), kw)


def _make(fn):
    def f(*args, **kw):
        return call(fn, *args, **kw)
    f.__name__ = fn
    return f


def install():
    """usdkit の USD 処理を、別プロセスで動くものに置き換える（pxr があれば何もしない）。戻り値: 置き換えたか"""
    if has_pxr():
        return False
    for fn in PXR_FUNCS:
        if hasattr(usdkit, fn):
            setattr(usdkit, fn, _make(fn))
    return True


def shutdown():
    global _WORKER
    if _WORKER is not None:
        _WORKER.close()
        _WORKER = None
