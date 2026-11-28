"""Exercise real Tk widgets and background jobs without opening game saves."""
import gzip
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import patch

from mcstore import nbt
from mcstore.gui import App, check_target_world
from tests.world_fixture import save_pack_as_world


class GuiFlowTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.app = App(self.root)
        self.errors = []
        self.info = []
        self.error_patch = patch("mcstore.gui.messagebox.showerror", lambda *args, **kwargs: self.errors.append(args))
        self.info_patch = patch("mcstore.gui.messagebox.showinfo", lambda *args, **kwargs: self.info.append(args))
        self.error_patch.start()
        self.info_patch.start()

    def tearDown(self):
        self.error_patch.stop()
        self.info_patch.stop()
        self.app._close()

    def wait_for_job(self):
        deadline = time.monotonic() + 20
        while self.app.busy and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.01)
        self.assertFalse(self.app.busy, "GUI background job did not finish")

    def test_encode_scan_recover_with_actual_widgets(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            world = root / "world"
            world.mkdir()
            level = {"Data": nbt.Tag(10, {"Version": nbt.Tag(10, {"Name": nbt.string("26.3")})})}
            (world / "level.dat").write_bytes(gzip.compress(nbt.dumps(level)))
            source = root / "窗口测试.bin"
            source.write_bytes(bytes(range(256)) * 20)
            self.app.file_var.set(str(source))
            self.app.world_var.set(str(world))
            self.app.compress_var.set(False)
            self.app._encode()
            self.wait_for_job()
            self.assertFalse(self.errors)
            self.assertIsNotNone(self.app.result)
            self.assertIn("/function mcs_", self.app.details.get("1.0", "end"))
            save_pack_as_world(self.app.result.path, world / "dimensions/minecraft/overworld", (-19, 65, -2))
            self.app.scan_world_var.set(str(world))
            self.app._scan()
            self.wait_for_job()
            self.assertEqual(len(self.app.tree.get_children()), 1)
            self.app.restore_var.set(str(root / "restored"))
            self.app._restore()
            self.wait_for_job()
            self.assertFalse(self.errors)
            self.assertEqual((root / "restored" / source.name).read_bytes(), source.read_bytes())
            self.assertIn("校验通过", self.app.status_var.get())

    def test_invalid_input_is_reported_and_ui_recovers(self):
        self.app.file_var.set("Z:/does-not-exist/missing.bin")
        self.app._encode()
        self.wait_for_job()
        self.assertEqual(len(self.errors), 1)
        self.assertTrue(all(button["state"] != "disabled" for button in self.app.buttons))

    def test_wrong_world_version_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            world = Path(directory)
            root = {"Data": nbt.Tag(10, {"Version": nbt.Tag(10, {"Name": nbt.string("1.21.4")})})}
            (world / "level.dat").write_bytes(gzip.compress(nbt.dumps(root)))
            with self.assertRaisesRegex(ValueError, "1.21.4"):
                check_target_world(world)


if __name__ == "__main__":
    unittest.main()
