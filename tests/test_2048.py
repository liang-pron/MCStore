"""11-bit boundaries, semantic defaults and independent region-file recovery."""
import random
import tempfile
import unittest
from pathlib import Path

from mcstore.codec import pack_symbols, unpack_symbols, tile_capacity
from mcstore.container import make_container, restore_container
from mcstore.datapack import create_pack
from mcstore.palette import PALETTE2048_ID, STATES2048, STATES512, state_symbol
from mcstore.world import find_stores, recover
from tests.world_fixture import save_pack_as_world


class Encoding2048Tests(unittest.TestCase):
    def test_all_2048_and_partial_groups(self):
        symbols = list(range(2048)) * 2
        data = pack_symbols(symbols, PALETTE2048_ID)
        self.assertEqual(len(data), 5632)
        self.assertEqual(list(unpack_symbols(data, PALETTE2048_ID)), symbols)
        for size in (0, 1, 10, 11, 12, 5631, 5632):
            raw = random.Random(size).randbytes(size)
            restored = pack_symbols(unpack_symbols(raw, PALETTE2048_ID), PALETTE2048_ID)
            self.assertEqual(restored, raw.ljust(5632, b"\0"))

    def test_frozen_prefix_defaults_and_signatures(self):
        self.assertEqual(STATES2048[:512], tuple((n, tuple(sorted(p))) for n, p in STATES512))
        self.assertEqual(len(set(STATES2048)), 2048)
        for index, (name, properties) in enumerate(STATES2048):
            self.assertEqual(state_symbol(name, {**dict(properties), "waterlogged": "true"}, PALETTE2048_ID), index)
        # Light's actual block default is15; the codebook's first light entry is0.
        self.assertEqual(state_symbol("minecraft:light", {}, PALETTE2048_ID),
                         state_symbol("minecraft:light", {"level": "15"}, PALETTE2048_ID))

    def test_format4_and_reordered_unaligned_world(self):
        raw = random.Random(2048).randbytes(15000)
        data, header = make_container(raw, "2048状态.bin", "0123456789ab", compress=False, palette_id=PALETTE2048_ID)
        self.assertEqual((header["version"], header["bits_per_block"]), (4, 11))
        self.assertEqual(tile_capacity(PALETTE2048_ID), 5632)
        self.assertEqual(restore_container(data)[1], raw)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "2048状态.bin"
            source.write_bytes(raw)
            pack = create_pack(source, root / "packs", compress=False, palette_id=PALETTE2048_ID)
            world = root / "world"
            save_pack_as_world(pack.path, world, (-19, 65, -2))
            output = recover(world, find_stores(world)[0], root / "restored")
            self.assertEqual(output.read_bytes(), raw)
