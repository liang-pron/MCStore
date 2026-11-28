"""9-bit packing, state signatures, and compatibility with byte-coded worlds."""
import tempfile
import unittest
from array import array
from pathlib import Path

from mcstore.codec import pack_symbols, tile_capacity, unpack_symbols
from mcstore.container import make_container, read_header, restore_container
from mcstore.datapack import create_pack
from mcstore.palette import PALETTE_ID, STATE_PALETTE_ID, STATES512, state_symbol
from mcstore.world import find_stores, open_store, recover
from tests.world_fixture import save_pack_as_world


class StateEncodingTests(unittest.TestCase):
    def test_exactly_512_unique_state_signatures(self):
        self.assertEqual(len(STATES512), 512)
        self.assertEqual(len(set(STATES512)), 512)
        for index, (name, properties) in enumerate(STATES512):
            self.assertEqual(state_symbol(name, dict(properties)), index)

    def test_orientation_and_slab_type_are_data(self):
        self.assertNotEqual(state_symbol("minecraft:oak_log", {"axis": "x"}),
                            state_symbol("minecraft:oak_log", {"axis": "y"}))
        self.assertNotEqual(state_symbol("minecraft:stone_slab", {"type": "top"}),
                            state_symbol("minecraft:stone_slab", {"type": "bottom"}))
        self.assertEqual(state_symbol("minecraft:stone_slab", {"type": "top", "waterlogged": "true"}),
                         state_symbol("minecraft:stone_slab", {"type": "top", "waterlogged": "false"}))

    def test_all_symbols_survive_bit_packing(self):
        symbols = array("H", list(range(512)) * 8)
        encoded = pack_symbols(symbols, STATE_PALETTE_ID)
        self.assertEqual(len(encoded), 4608)
        self.assertEqual(unpack_symbols(encoded, STATE_PALETTE_ID), symbols)
        self.assertEqual(tile_capacity(PALETTE_ID), 4096)
        old = array("H", list(range(256)) * 16)
        self.assertEqual(pack_symbols(old, PALETTE_ID), bytes(range(256)) * 16)

    def test_partial_byte_groups_and_padding(self):
        for size in (0, 1, 8, 9, 10, 4607, 4608):
            raw = bytes((i * 37 + 19) & 255 for i in range(size))
            result = pack_symbols(unpack_symbols(raw, STATE_PALETTE_ID), STATE_PALETTE_ID)
            self.assertEqual(result[:size], raw)
            self.assertEqual(result[size:], b"\0" * (4608 - size))
        with self.assertRaises(ValueError):
            pack_symbols([512] * 4096, STATE_PALETTE_ID)

    def test_container_uses_fewer_tiles_and_can_still_make_v2(self):
        raw = bytes(range(256)) * 512
        new, modern = make_container(raw, "test.bin", "0123456789ab", compress=False)
        old, legacy = make_container(raw, "test.bin", "0123456789ab", compress=False, palette_id=PALETTE_ID)
        self.assertEqual(modern["version"], 3)
        self.assertEqual(modern["bits_per_block"], 9)
        self.assertLess(modern["sections"], legacy["sections"])
        self.assertEqual(read_header(new)[0], modern)
        self.assertEqual(restore_container(new)[1], raw)
        self.assertEqual(restore_container(old)[1], raw)

    def test_stateful_world_roundtrip_after_palette_reordering(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "状态.bin"
            source.write_bytes(bytes(range(256)) * 60)
            for palette_id in (STATE_PALETTE_ID, PALETTE_ID):
                pack = create_pack(source, root / "packs", compress=False, palette_id=palette_id)
                world = root / palette_id
                save_pack_as_world(pack.path, world, (-19, 65, -2))
                store = find_stores(world)[0]
                _, _, info = open_store(world, store)
                self.assertEqual(info["palette"], palette_id)
                destination = recover(world, store, root / (palette_id + "-out"))
                self.assertEqual(destination.read_bytes(), source.read_bytes())


if __name__ == "__main__":
    unittest.main()
