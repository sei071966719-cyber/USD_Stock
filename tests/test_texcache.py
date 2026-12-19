# -*- coding: utf-8 -*-
"""テクスチャのキャッシュ（usdkit.bundle_texture）の回帰テスト。外部レビュー 2026-12-17 No.1 / No.6
実行: python tests/test_texcache.py （pxr が要る: Blender の Python など）"""
import errno
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from stock_paste_usd import usdkit  # noqa: E402


def _w(path, data, inplace=False):
    if inplace:
        with open(path, "r+b") as fh:
            fh.write(data)
    else:
        with open(path + ".new", "wb") as fh:
            fh.write(data)
        os.replace(path + ".new", path)


def _r(stock, rel):
    with open(os.path.normpath(os.path.join(stock, rel)), "rb") as fh:
        return fh.read()


class _Env(object):
    def __enter__(self):
        self.root = tempfile.mkdtemp(prefix="spu_texcache_")
        self.proj = os.path.join(self.root, "proj")
        self.cache = os.path.join(self.root, "stocks", "texcache")
        for d in (self.proj, os.path.join(self.root, "stocks", "A"), os.path.join(self.root, "stocks", "B")):
            os.makedirs(d)
        self.A = os.path.join(self.root, "stocks", "A")
        self.B = os.path.join(self.root, "stocks", "B")
        return self

    def __exit__(self, *a):
        shutil.rmtree(self.root, ignore_errors=True)


def test_old_stock_keeps_image():
    for inplace in (False, True):
        with _Env() as e:
            src = os.path.join(e.proj, "body.png")
            with open(src, "wb") as fh:
                fh.write(b"RED_" * 8)
            ra = usdkit.bundle_texture(src, e.cache, e.A, set())
            _w(src, b"BLUE" * 8, inplace)
            assert _r(e.A, ra) == b"RED_" * 8, "元の画像を書き換えたら、前のストックが変わった"
            rb = usdkit.bundle_texture(src, e.cache, e.B, set())
            assert _r(e.A, ra) == b"RED_" * 8, "2 回目のストックで、前のストックが変わった"
            assert _r(e.B, rb) == b"BLUE" * 8, "2 回目のストックに古い画像が入った"


def test_same_image_shares_cache():
    with _Env() as e:
        src = os.path.join(e.proj, "body.png")
        with open(src, "wb") as fh:
            fh.write(b"SAME" * 8)
        ua, ub = set(), set()
        usdkit.bundle_texture(src, e.cache, e.A, ua)
        usdkit.bundle_texture(src, e.cache, e.B, ub)
        assert ua == ub and len(os.listdir(e.cache)) == 1


def test_udim_set():
    with _Env() as e:
        for t, c in (("1001", b"T1"), ("1002", b"T2")):
            with open(os.path.join(e.proj, "skin.%s.png" % t), "wb") as fh:
                fh.write(c * 8)
        pat = os.path.join(e.proj, "skin.<UDIM>.png")
        ra = usdkit.bundle_texture(pat, e.cache, e.A, set())
        assert ra.endswith("skin.<UDIM>.png")
        d = os.path.dirname(os.path.normpath(os.path.join(e.A, ra)))
        assert sorted(os.listdir(d)) == ["skin.1001.png", "skin.1002.png"]
        _w(os.path.join(e.proj, "skin.1002.png"), b"XX" * 8)
        rb = usdkit.bundle_texture(pat, e.cache, e.B, set())
        assert ra != rb
        assert _r(e.A, ra.replace("<UDIM>", "1002")) == b"T2" * 8


def test_copy_failure_keeps_source_path():
    with _Env() as e:
        src = os.path.join(e.proj, "body.png")
        with open(src, "wb") as fh:
            fh.write(b"PNG_" * 8)
        saved = shutil.copy2

        def fail(*a, **k):
            raise OSError(errno.ENOSPC, "No space left on device")
        shutil.copy2 = fail
        try:
            used = set()
            r = usdkit.bundle_texture(src, e.cache, e.A, used)
        finally:
            shutil.copy2 = saved
        assert os.path.normpath(r) == os.path.normpath(src), r
        assert not used


def test_changed_during_copy():
    """ハッシュを測ったあと・コピーの前に画像が描き直されても、そのハッシュのフォルダに別の中身を入れない（自動レビュー 2026-12-19 No.5）"""
    with _Env() as e:
        src = os.path.join(e.proj, "body.png")
        with open(src, "wb") as fh:
            fh.write(b"A" * 32)
        saved = shutil.copy2

        def racing(a, b, *k, **kw):
            with open(a, "wb") as fh:
                fh.write(b"B" * 32)
            return saved(a, b, *k, **kw)
        shutil.copy2 = racing
        try:
            r = usdkit.bundle_texture(src, e.cache, e.A, set())
        finally:
            shutil.copy2 = saved
        assert os.path.normpath(r) == os.path.normpath(src), r
        with open(src, "wb") as fh:
            fh.write(b"A" * 32)
        r2 = usdkit.bundle_texture(src, e.cache, e.B, set())
        assert _r(e.B, r2) == b"A" * 32, "A のハッシュのフォルダに別の中身が入った"


def test_prehash_same_as_serial():
    """並列で先に測ったハッシュ = 1 枚ずつ測ったハッシュ（キャッシュのフォルダ名が変わらない）"""
    with _Env() as e:
        paths = []
        for i in range(6):
            p = os.path.join(e.proj, "t%d.png" % i)
            with open(p, "wb") as fh:
                fh.write(os.urandom(300000 + i))
            paths.append(p)
        serial = [usdkit.bundle_texture(p, e.cache, e.A, set()) for p in paths]
        usdkit._SHA1_MEMO.clear()
        assert usdkit.prehash_files(paths) == 6
        assert len([k for k in usdkit._SHA1_MEMO if k[0] in [os.path.normcase(os.path.abspath(p)) for p in paths]]) == 6
        par = [usdkit.bundle_texture(p, e.cache, e.B, set()) for p in paths]
        usdkit._SHA1_MEMO.clear()
        assert [os.path.basename(os.path.dirname(x)) for x in serial] == [os.path.basename(os.path.dirname(x)) for x in par]


def test_memo_only_from_prehash():
    """1 枚ずつ測ったハッシュは覚えない（次のストックで、その場で書き換えて時刻まで戻した画像を古いハッシュで扱わない）"""
    with _Env() as e:
        usdkit._SHA1_MEMO.clear()
        src = os.path.join(e.proj, "body.tga")
        with open(src, "wb") as fh:
            fh.write(b"C" * 64)
        ra = usdkit.bundle_texture(src, e.cache, e.A, set())
        assert not usdkit._SHA1_MEMO
        st = os.stat(src)
        _w(src, b"D" * 64, inplace=True)
        os.utime(src, ns=(st.st_atime_ns, st.st_mtime_ns))
        rb = usdkit.bundle_texture(src, e.cache, e.B, set())
        assert ra != rb and _r(e.B, rb) == b"D" * 64 and _r(e.A, ra) == b"C" * 64


def test_prehash_follows_replace():
    """先に測ったあとで、大きさ・更新時刻が同じ別のファイルに置き換えられたら、覚えたハッシュを使わない（ファイル番号で見分ける）"""
    with _Env() as e:
        src = os.path.join(e.proj, "body.tga")
        other = os.path.join(e.proj, "x.tga")
        with open(src, "wb") as fh:
            fh.write(b"C" * 64)
        with open(other, "wb") as fh:
            fh.write(b"D" * 64)
        usdkit._SHA1_MEMO.clear()
        usdkit.prehash_files([src, other])
        st = os.stat(src)
        os.replace(other, src)
        os.utime(src, ns=(st.st_atime_ns, st.st_mtime_ns))
        try:
            rb = usdkit.bundle_texture(src, e.cache, e.B, set())
        finally:
            usdkit._SHA1_MEMO.clear()
        assert _r(e.B, rb) == b"D" * 64


if __name__ == "__main__":
    n = 0
    for k, v in sorted(globals().items()):
        if k.startswith("test_"):
            v()
            n += 1
    print("%d tests passed" % n)
