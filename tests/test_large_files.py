"""Capacity, bounded geometry and legacy compatibility regression tests."""
import json
import math
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path

from mcstore.container import MAGIC, layout, make_container, read_header, restore_container, tile_offset
from mcstore.datapack import create_pack


class LargeFileTests(unittest.TestCase):
    def test_two_mib_uncompressed_file_roundtrip(self):
        raw = bytes(range(256)) * 8192
        encoded, info = make_container(raw, "large.bin", "0123456789ab", compress=False)
        self.assertEqual(info["version"], 3)
        self.assertEqual(read_header(encoded)[0], info)
        self.assertEqual(restore_container(encoded), ("large.bin", raw))
        self.assertLessEqual(info["height"], 8)

    def test_maximum_capacity_stays_under_128_blocks_high(self):
        for count in (1, 3, 64, 257, 512, 513, 4096, 4097):
            width, depth, height = layout(count)
            self.assertLessEqual(height, 8)
            self.assertGreaterEqual(width * depth * height, count)
            positions = {tile_offset(index, width, depth) for index in range(count)}
            self.assertEqual(len(positions), count)
            self.assertLessEqual(max(y for _, y, _ in positions) + 16, 128)

    def test_sixteen_mib_boundary_roundtrip(self):
        raw = b"x" * (16 * 1024 * 1024)
        encoded, info = make_container(raw, "limit.bin", "0123456789ab", compress=False)
        self.assertEqual(info["sections"], 3641)
        self.assertEqual(restore_container(encoded)[1], raw)
        with self.assertRaisesRegex(ValueError, "16 MiB"):
            make_container(raw + b"x", "too-big.bin", "0123456789ab", compress=False)

    def test_v1_container_remains_readable(self):
        import hashlib
        raw = bytes(range(256)) * 2500
        info = {"version": 1, "id": "0123456789ab", "name": "legacy.bin", "size": len(raw),
                "stored_size": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
                "compression": "raw", "palette": "stable256-v1", "sections": 1,
                "width": 1, "depth": 1, "height": 1}
        for _ in range(10):
            header = json.dumps(info, separators=(",", ":")).encode()
            count = math.ceil((12 + len(header) + len(raw)) / 4096)
            width = min(8, math.ceil(count ** (1 / 3)))
            depth = min(8, math.ceil(math.sqrt(count / width)))
            new = dict(info, sections=count, width=width, depth=depth, height=math.ceil(count / (width * depth)))
            if new == info:
                break
            info = new
        encoded = MAGIC + struct.pack(">I", len(header)) + header + raw
        self.assertEqual(restore_container(encoded), ("legacy.bin", raw))

    def test_pack_uses_only_current_tile_window(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "test.bin"
            source.write_bytes(bytes(range(256)) * 36)
            result = create_pack(source, root / "packs", compress=False)
            with zipfile.ZipFile(result.path) as archive:
                prefix = f"data/{result.namespace}/function/"
                begin = archive.read(prefix + "internal/begin.mcfunction").decode()
                self.assertEqual(begin.count("run forceload add"), 1)  # Just the anchor.
                self.assertIn("#pinned", begin)
                self.assertLess(begin.index("internal/load_fail"), begin.index("schedule function"))
                cleanup = archive.read(prefix + "internal/unload.mcfunction").decode()
                self.assertEqual(cleanup.count("forceload remove"), 4)
                self.assertIn("$(x0)", cleanup)
                for index in range(result.info["sections"]):
                    prepare = archive.read(prefix + f"internal/prepare/{index:04d}.mcfunction").decode()
                    self.assertEqual(prepare.count("run forceload add"), 4)
                    for corner in range(4):
                        self.assertLess(prepare.index(f"scoreboard players set #c{corner}"),
                                        prepare.index("run forceload query"))
                    place = archive.read(prefix + f"internal/place/{index:04d}.mcfunction").decode()
                    self.assertIn("internal/unload with storage", place)
                    self.assertEqual(place.count("execute unless loaded"), 4)
                    retry = archive.read(prefix + f"retry/{index:04d}.mcfunction").decode()
                    self.assertNotIn("prepare", retry)  # Retry must preserve ownership flags.
                    wait = archive.read(prefix + f"internal/retry/{index:04d}.mcfunction").decode()
                    self.assertIn("stopwatch query", wait)
                    self.assertIn("matches 30000..", wait)


if __name__ == "__main__":
    unittest.main()
