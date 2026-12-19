"""共通マテリアルの保存漏れを通常の成功として通知しない。"""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stock_paste_usd.core import _material_warning


def test_material_warning():
    opts = {"materials": True}
    mesh = {"meshes": 1}
    assert _material_warning(opts, mesh, {"materials": 0})
    assert _material_warning(opts, mesh, {"materials": 1, "missing": ["a.png"]})
    assert not _material_warning(opts, mesh, {"materials": 1})
    assert not _material_warning(opts, {"meshes": 0}, {})
    assert not _material_warning(dict(opts, anim_only=True), mesh, {})
    assert not _material_warning({"materials": False}, mesh, {})


if __name__ == "__main__":
    test_material_warning()
    print("material warnings PASS")
