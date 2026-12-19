"""一覧の破損耐性、保存先と画像の切り替え、送受信の廃止を検証する。"""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from stock_paste_usd import core


def test_list():
    with tempfile.TemporaryDirectory() as tmp:
        for name in ("a", "b"):
            folder = Path(tmp, name, "stocks", "one")
            folder.mkdir(parents=True)
            (folder / "meta.json").write_text('{"name":"%s","created":"invalid"}' % name, encoding="utf-8-sig")
            bad = folder.parent / "bad"
            bad.mkdir()
            (bad / "meta.json").write_text("[1]")
            with patch.object(core, "stock_root", return_value=str(folder.parents[1])):
                assert core.stock_location().endswith(str(folder.parents[1]))
                sig = core.stocks_signature()
                with patch.object(core, "stocks_signature", side_effect=AssertionError):
                    items = core.list_stocks(sig)
                assert len(items) == 1 and items[0].name == name
                assert items[0].created == 0 and items[0].tooltip()
                assert items[0].thumb is None
                old = folder.stat().st_mtime_ns
                (folder / "thumb.png").touch()
                os.utime(folder, ns=(old, old + 2000000000))
                assert sig != core.stocks_signature()
                assert items[0].thumb_key[1] is not None
                assert not (folder.parents[1] / "sessions").exists()
    assert not hasattr(core, "send_stock") and not hasattr(core, "process_inbox")


def test_portable_root():
    with tempfile.TemporaryDirectory() as tmp, patch.object(core, "DEFAULT_STOCK_DIR", tmp):
        cfg = {}
        with patch.object(core, "load_config", return_value=cfg), patch.dict(os.environ, {core.ENV_DIR: ""}):
            assert core.stock_root() == tmp
            cfg["stock_dir"] = "relative"
            assert core.stock_root() == tmp and "代替先" in core.stock_location()
            os.environ[core.ENV_DIR] = os.path.join(tmp, "common")
            assert core.stock_root() == os.environ[core.ENV_DIR]
            cfg["stock_dir"] = "~/models"
            if core.usable_root("~/models"):
                assert core.stock_root() == core.usable_root("~/models")
            if os.name == "nt":
                os.environ["SPU_BASE"] = tmp
                cfg["stock_dir"] = r"%SPU_BASE%\models"
                assert core.stock_root() == os.path.join(tmp, "models")
                for remote in ("Z:\\models", r"\\server\share\models"):
                    cfg["stock_dir"] = remote
                    drive = os.path.splitdrive(remote)[0]
                    with patch.object(os.path, "isfile", return_value=False), patch.object(os.path, "isdir", side_effect=lambda d: not d.startswith(drive)):
                        assert core.stock_root() == os.environ[core.ENV_DIR]
                        assert "未接続" in core.stock_location()
                    with patch.object(os.path, "isfile", return_value=False), patch.object(os.path, "isdir", return_value=True):
                        assert core.stock_root() == remote and cfg["stock_dir"] == remote
                cfg["stock_dir"] = os.path.join(tmp, "日本語")
                with patch.object(core, "_short_path", side_effect=lambda p: p):
                    assert core.stock_root() == os.environ[core.ENV_DIR]


if __name__ == "__main__":
    test_list()
    test_portable_root()
    print("stock list PASS")

