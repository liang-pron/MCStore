"""Round-trip tests simulate a game save, including palette reordering."""
import hashlib
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from mcstore import nbt
from mcstore.codec import tile_capacity
from mcstore.container import make_container, read_header, restore_container
from mcstore.datapack import create_pack
from mcstore.palette import BLOCKS
from mcstore.world import WorldReader, find_stores, recover
from tests.world_fixture import save_pack_as_world, write_regions


class ContainerTests(unittest.TestCase):
    def test_binary_and_unicode_roundtrip(self):
        for raw in (b"", bytes(range(256)) * 37, b"abc" * 10000):
            encoded, info = make_container(raw, "测试😀.bin", "0123456789ab")
            self.assertEqual(restore_container(encoded), ("测试😀.bin", raw))
            self.assertEqual(read_header(encoded)[0]["sha256"], hashlib.sha256(raw).hexdigest())
            capacity = tile_capacity(info["palette"])
            self.assertEqual(info["sections"], (len(encoded) + capacity - 1) // capacity)

    def test_corruption_fails(self):
        encoded, _ = make_container(bytes(range(256)), "x.bin", "0123456789ab", compress=False)
        damaged = encoded[:-1] + bytes([encoded[-1] ^ 1])
        with self.assertRaisesRegex(ValueError, "校验"):
            restore_container(damaged)

    def test_unsafe_filename_fails(self):
        with self.assertRaises(ValueError):
            make_container(b"x", "../x", "0123456789ab")


class NbtTests(unittest.TestCase):
    def test_types_and_modified_utf8(self):
        original = {"文本": nbt.string("a\0😀"), "nums": nbt.longs([0, -1, 2**63 - 1]),
                    "list": nbt.list_of(10, [{"x": nbt.integer(3)}]), "bytes": nbt.byte_array(b"\0\xff")}
        decoded = nbt.loads(nbt.dumps(original))
        self.assertEqual(decoded["文本"], "a\0😀")
        self.assertEqual(decoded["nums"], [0, -1, 2**63 - 1])
        self.assertEqual(decoded["list"], [{"x": 3}])
        self.assertEqual(decoded["bytes"], b"\0\xff")

    def test_truncated_input_fails(self):
        with self.assertRaises(ValueError):
            nbt.loads(b"\x0a\x00\x00\x03\x00")


class WorldTests(unittest.TestCase):
    def test_palette_is_256_distinct_blocks(self):
        self.assertEqual(len(BLOCKS), 256)
        self.assertEqual(len(set(BLOCKS)), 256)

    def test_pack_world_roundtrip_without_source_or_pack(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "二进制.bin"
            raw = bytes(range(256)) * 36
            source.write_bytes(raw)
            result = create_pack(source, root / "packs", compress=False)
            world = root / "world"
            origin = (-19, 65, -2)  # Deliberately crosses chunk and region boundaries.
            save_pack_as_world(result.path, world, origin, compression=2)
            source.unlink()
            anchors = find_stores(world)
            self.assertEqual(len(anchors), 1)
            self.assertEqual(anchors[0].origin, origin)
            output = recover(world, anchors[0], root / "restored")
            self.assertEqual(output.read_bytes(), raw)
            with self.assertRaises(FileExistsError):
                recover(world, anchors[0], root / "restored")

    def test_gzip_external_chunks_and_legacy_palette(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "empty.dat"
            source.write_bytes(b"")
            result = create_pack(source, root / "packs")
            world = root / "world"
            save_pack_as_world(result.path, world, (0, 64, 0), compression=1, external=True, legacy=True)
            store = find_stores(world)[0]
            self.assertEqual(recover(world, store, root / "out").read_bytes(), b"")

    def test_26_3_dimension_directory_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "modern.bin"
            source.write_bytes(b"modern dimension layout")
            pack = create_pack(source, root / "packs")
            world = root / "world"
            modern = world / "dimensions" / "minecraft" / "overworld"
            save_pack_as_world(pack.path, modern, (-19, 65, -2))
            store = find_stores(world)[0]
            self.assertEqual(recover(world, store, root / "out").read_bytes(), source.read_bytes())

    def test_unknown_block_is_not_silently_zero(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "x"
            source.write_bytes(b"hello")
            result = create_pack(source, root / "packs")
            world = root / "world"
            save_pack_as_world(result.path, world, (0, 64, 0), corrupt=True)
            with self.assertRaisesRegex(ValueError, "方块"):
                recover(world, find_stores(world)[0], root / "out")
            self.assertFalse((root / "out" / "x").exists())

    def test_region_compression_diagnostic(self):
        with tempfile.TemporaryDirectory() as directory:
            world = Path(directory)
            (world / "region").mkdir()
            with self.assertRaisesRegex(ValueError, "区块"):
                WorldReader(world).read_tile((0, 64, 0))

    def test_malformed_marker_is_a_diagnostic(self):
        with tempfile.TemporaryDirectory() as directory:
            world = Path(directory)
            entity = {"id": nbt.string("minecraft:marker"), "Pos": nbt.integer(7),
                      "data": nbt.Tag(10, {"mcstore": nbt.integer(1), "id": nbt.string("0123456789ab")})}
            write_regions(world / "entities", {(0, 0): {"Entities": nbt.list_of(10, [entity])}})
            with self.assertRaisesRegex(ValueError, "定位标记"):
                find_stores(world)

    def test_malformed_palette_is_a_diagnostic(self):
        with tempfile.TemporaryDirectory() as directory:
            world = Path(directory)
            section = {"Y": nbt.byte(4), "block_states": nbt.Tag(10, {"palette": nbt.list_of(3, [4])})}
            write_regions(world / "region", {(0, 0): {"sections": nbt.list_of(10, [section])}})
            with self.assertRaisesRegex(ValueError, "类型非法"):
                WorldReader(world).read_tile((0, 64, 0))

    def test_malformed_legacy_level_is_a_diagnostic(self):
        with tempfile.TemporaryDirectory() as directory:
            world = Path(directory)
            write_regions(world / "region", {(0, 0): {"Level": nbt.integer(4)}})
            with self.assertRaisesRegex(ValueError, "Level"):
                WorldReader(world).read_tile((0, 64, 0))

    def test_output_close_failure_removes_only_our_partial_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "small.bin"
            source.write_bytes(b"small buffered output")
            pack = create_pack(source, root / "packs")
            save_pack_as_world(pack.path, root / "world", (0, 64, 0))
            store = find_stores(root / "world")[0]
            real_open = Path.open

            class FailingClose:
                def __init__(self, stream):
                    self.stream = stream

                def __enter__(self):
                    return self.stream

                def __exit__(self, *args):
                    self.stream.close()
                    raise OSError("simulated disk full at close")

            def selective_open(path, mode="r", *args, **kwargs):
                stream = real_open(path, mode, *args, **kwargs)
                return FailingClose(stream) if mode == "xb" else stream

            with patch.object(Path, "open", selective_open):
                with self.assertRaisesRegex(OSError, "disk full"):
                    recover(root / "world", store, root / "out")
            self.assertFalse((root / "out" / source.name).exists())


class DatapackTests(unittest.TestCase):
    def test_jobs_share_a_global_guard_and_use_26_3_predicates(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "data.bin"
            source.write_bytes(bytes(range(256)))
            for _ in range(2):
                result = create_pack(source, root / "packs")
                with zipfile.ZipFile(result.path) as archive:
                    build = archive.read(f"data/{result.namespace}/function/build.mcfunction").decode()
                    self.assertIn("@e[type=minecraft:marker,tag=mcstore_pending,limit=1]", build)
                    self.assertIn("positioned ~2 ~1 ~2", build)
                    predicate = json.loads(archive.read(f"data/{result.namespace}/predicate/height.json"))
                    self.assertEqual(predicate["type"], "minecraft:location_check")
                    self.assertNotIn("condition", predicate)

    def test_input_file_is_not_a_zip_attachment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.bin"
            source.write_bytes(b"example")
            result = create_pack(source, root / "packs")
            with zipfile.ZipFile(result.path) as archive:
                self.assertFalse(any(name.endswith("source.bin") for name in archive.namelist()))


if __name__ == "__main__":
    unittest.main()
