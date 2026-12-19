# -*- coding: utf-8 -*-
"""過去に壊れて直した不具合の回帰テスト（DCC 不要。pxr が要る: Blender の Python など）。一覧は tests/REGRESSION.md
実行: python tests/test_regression_core.py"""
import json
import os
import shutil
import sys
import tempfile
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from stock_paste_usd import core, usdkit  # noqa: E402
from stock_paste_usd.matlang import schema, units  # noqa: E402


def _host_unreal(project_file=None):
    """unreal モジュールの代わりを入れて host_unreal を読み込む（UE 無しで純粋な関数だけ試す）"""
    un = mock.MagicMock()
    if project_file:
        un.Paths.get_project_file_path = lambda: project_file
        un.Paths.convert_relative_path_to_full = lambda p: p
    with mock.patch.dict(sys.modules, {"unreal": un}):
        sys.modules.pop("stock_paste_usd.host_unreal", None)
        import importlib
        return importlib.import_module("stock_paste_usd.host_unreal")


# R04: SSS の距離の倍率（subsurface_radius_scale）が作業色空間の色変換を受けていた（2026-12-16 P1）
def test_r04_subsurface_scale_is_not_a_color():
    cm = {"subsurface_radius_scale": {"value": [1.0, 0.5, 0.25]}, "base_color": {"value": [1.0, 0.5, 0.25]}}
    usdkit._convert_material_colors(cm, "acescg", "lin_rec709")
    assert cm["subsurface_radius_scale"]["value"] == [1.0, 0.5, 0.25]
    assert cm["base_color"]["value"] != [1.0, 0.5, 0.25], "色の方は変換されるはず"


# R11: Max の OpenPBR_Material を Arnold で描くと発光が 2.09 倍（2026-12-17 P3、実測 477.7 nit/単位）
def test_r11_max_openpbr_nits():
    assert abs(units.MAX_OPENPBR_ARNOLD_NITS_PER_UNIT - 477.67) < 0.1


# R12/R13: Unreal の RectLight 2 倍（実測 ×0.5）・発光 683・SSS の Extinction 0.1・SSS の 0 が既定値に戻る（レビュー 12-17 No.7）
def test_r12_r13_unreal_constants_and_sss_zero():
    hu = _host_unreal()
    assert hu.RECT_CD_SCALE == 0.5 and hu.EMISSIVE_NITS == 683.0 and hu.SSS_EXTINCTION == 0.1
    w, col, mfp, dist = hu._sss({"subsurface_weight": {"value": 1.0}, "subsurface_radius": {"value": 0.0}})
    assert dist == 0.0, "半径 0 が既定値になった: %r" % dist
    assert col == [float(c) for c in schema.DEFAULT["subsurface_color"]][:3] or len(col) == 3
    assert hu._sss({"subsurface_weight": {"value": 0.0}}) is None


# R14: .uproject を書く途中で失敗すると壊れた JSON が残った（自動レビュー 12-19 No.3）
def test_r14_uproject_write_is_atomic():
    d = tempfile.mkdtemp(prefix="spu_reg_")
    try:
        p = os.path.join(d, "T.uproject")
        with open(p, "w", encoding="utf-8") as f:
            json.dump({"FileVersion": 3, "Plugins": [{"Name": "USDImporter", "Enabled": False}]}, f)
        hu = _host_unreal(p)
        real = json.dump

        def bad(obj, f, **k):
            f.write('{"Fi')
            raise OSError(28, "No space left on device")
        json.dump = bad
        try:
            try:
                hu._enable_in_uproject()
            except OSError:
                pass
        finally:
            json.dump = real
        with open(p, encoding="utf-8") as f:
            json.load(f)                      # 読めること（壊れていない）
        assert hu._enable_in_uproject() is True
        with open(p, encoding="utf-8") as f:
            names = {x["Name"]: x["Enabled"] for x in json.load(f)["Plugins"]}
        assert names.get("USDImporter") is True
    finally:
        shutil.rmtree(d, ignore_errors=True)


# R15: Blender で 12 fps の動きが 24 fps のシーンに 24 フレームとして入り、切り替えられなかった（2026-12-17 v4.1.0）
def test_r15_paste_fps_modes():
    class H(object):
        TIME_IS_FRAME = True
        fps = 24.0

        def scene_fps(self):
            return self.fps

        def set_scene_fps(self, v):
            self.fps = v
    saved_host, saved_opt = core.host, core.opt
    try:
        for mode, want_dst, want_scene, want_range in (("time", 24.0, 24.0, 12.0), ("scene", 12.0, 12.0, 12.0),
                                                       ("frames", None, 24.0, 24.0)):
            h = H()
            core.host = h
            core.opt = lambda k, m=mode: m if k == "paste_fps" else saved_opt(k)
            assert core._paste_dst_fps(12.0, True) == want_dst, mode
            assert h.fps == want_scene, mode
            assert core._range_fps(12.0) == want_range, mode
        core.opt = lambda k: "bogus" if k == "paste_fps" else saved_opt(k)
        assert core._paste_fps_mode() == "time"
    finally:
        core.host, core.opt = saved_host, saved_opt


if __name__ == "__main__":
    n = 0
    for k, v in sorted(globals().items()):
        if k.startswith("test_"):
            v()
            n += 1
    print("%d tests passed" % n)
