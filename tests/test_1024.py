"""Entity-free ten-bit files and compatibility-preserving codebook order."""
import random
import tempfile
import unittest
from pathlib import Path

from mcstore.codec import pack_symbols, unpack_symbols, tile_capacity
from mcstore.container import make_container, restore_container
from mcstore.datapack import create_pack
from mcstore.palette import PALETTE1024_ID, STATES1024, STATES512, state_symbol
from mcstore.world import find_stores, recover
from tests.world_fixture import save_pack_as_world


class Encoding1024Tests(unittest.TestCase):
    def test_all_symbols_and_ten_byte_boundaries(self):
        symbols = list(range(1024)) * 4
        encoded = pack_symbols(symbols, PALETTE1024_ID)
        self.assertEqual(len(encoded), 5120)
        self.assertEqual(list(unpack_symbols(encoded, PALETTE1024_ID)), symbols)
        for size in (0, 1, 9, 10, 11, 5119, 5120):
            raw = random.Random(size).randbytes(size)
            self.assertEqual(pack_symbols(unpack_symbols(raw, PALETTE1024_ID), PALETTE1024_ID), raw.ljust(5120, b"\0"))
        with self.assertRaises(ValueError):
            pack_symbols([1024] * 4096, PALETTE1024_ID)

    def test_no_bookshelf_and_frozen_prefix(self):
        self.assertEqual(STATES1024[:512], tuple((n, tuple(sorted(p))) for n, p in STATES512))
        self.assertEqual(len(set(STATES1024)), 1024)
        self.assertNotIn("minecraft:chiseled_bookshelf", {name for name, _ in STATES1024})
        for index, (name, properties) in enumerate(STATES1024):
            self.assertEqual(state_symbol(name, {**dict(properties), "waterlogged": "true"}, PALETTE1024_ID), index)

    def test_v5_unaligned_region_file_roundtrip(self):
        raw = random.Random(1024).randbytes(15000)
        encoded, header = make_container(raw, "无实体.bin", "0123456789ab", compress=False, palette_id=PALETTE1024_ID)
        self.assertEqual((header["version"], header["bits_per_block"]), (5, 10))
        self.assertEqual(tile_capacity(PALETTE1024_ID), 5120)
        self.assertEqual(restore_container(encoded)[1], raw)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "无实体.bin"
            source.write_bytes(raw)
            pack = create_pack(source, root / "packs", compress=False, palette_id=PALETTE1024_ID)
            world = root / "world"
            save_pack_as_world(pack.path, world, (-19, 65, -2))
            output = recover(world, find_stores(world)[0], root / "exports")
            self.assertEqual(output.read_bytes(), raw)
