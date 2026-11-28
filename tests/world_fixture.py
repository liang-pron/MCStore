"""Independent game-save fixture writer (not used by the application)."""
import gzip
import json
import math
import struct
import zipfile
import zlib
from collections import defaultdict
from pathlib import Path

from mcstore import nbt
from mcstore.container import tile_offset


def write_regions(directory, chunks, compression=2, external=False):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    regions = defaultdict(dict)
    for (cx, cz), root in chunks.items():
        raw = nbt.dumps(root)
        encoded = gzip.compress(raw, mtime=0) if compression == 1 else zlib.compress(raw) if compression == 2 else raw
        if external:
            (directory / f"c.{cx}.{cz}.mcc").write_bytes(encoded)
            record = struct.pack(">IB", 1, compression | 128)
        else:
            record = struct.pack(">IB", len(encoded) + 1, compression) + encoded
        regions[(cx // 32, cz // 32)][(cx & 31) + (cz & 31) * 32] = record
    for (rx, rz), records in regions.items():
        header, payload = bytearray(8192), bytearray()
        sector = 2
        for index, record in sorted(records.items()):
            count = math.ceil(len(record) / 4096)
            struct.pack_into(">I", header, index * 4, (sector << 8) | count)
            payload.extend(record.ljust(count * 4096, b"\0"))
            sector += count
        (directory / f"r.{rx}.{rz}.mca").write_bytes(header + payload)


def save_pack_as_world(pack, world, origin, compression=2, external=False, legacy=False, corrupt=False):
    chunks = defaultdict(dict)
    with zipfile.ZipFile(pack) as archive:
        info = json.loads(archive.read("mcstore_manifest.json"))
        for index in range(info["sections"]):
            template = nbt.loads(gzip.decompress(archive.read(f"data/{info['namespace']}/structure/part_{index:04d}.nbt")))
            delta = tile_offset(index, info["width"], info["depth"])
            palette = [(entry.get("id", entry.get("Name")),
                        tuple(sorted(entry.get("properties", entry.get("Properties", {})).items())))
                       for entry in template["palette"]]
            for block in template["blocks"]:
                x, y, z = [a + b + c for a, b, c in zip(origin, delta, block["pos"])]
                section = chunks[(x // 16, z // 16)].setdefault(y // 16, [("minecraft:air", ())] * 4096)
                section[(y & 15) * 256 + (z & 15) * 16 + (x & 15)] = palette[block["state"]]
    if corrupt:
        x, y, z = origin
        chunks[(x // 16, z // 16)][y // 16][(y & 15) * 256 + (z & 15) * 16 + (x & 15)] = ("minecraft:air", ())
    roots = {}
    for (cx, cz), sections in chunks.items():
        serialized = []
        for sy, cells in sections.items():
            palette = sorted(set(cells), reverse=True)  # Engine may reorder palette!
            lookup = {name: i for i, name in enumerate(palette)}
            bits = max(4, (len(palette) - 1).bit_length())
            per_long = 64 // bits
            longs = []
            for offset in range(0, 4096, per_long):
                value = sum(lookup[name] << (i * bits) for i, name in enumerate(cells[offset:offset + per_long]))
                longs.append(value if value < 2**63 else value - 2**64)
            palette_tag = nbt.list_of(10, [
                {"": nbt.string(name)} if not legacy and not props else
                {"Name" if legacy else "id": nbt.string(name),
                 "Properties" if legacy else "properties": nbt.Tag(10, {key: nbt.string(value) for key, value in props})}
                for name, props in palette])
            state = {"palette": palette_tag, "data": nbt.longs(longs)}
            serialized.append({"Y": nbt.byte(sy), "block_states": nbt.Tag(10, state)})
        roots[(cx, cz)] = {"DataVersion": nbt.integer(5023), "xPos": nbt.integer(cx),
                           "zPos": nbt.integer(cz), "sections": nbt.list_of(10, serialized)}
    write_regions(Path(world) / "region", roots, compression, external)
    entity = {"id": nbt.string("minecraft:marker"), "Pos": nbt.list_of(6, list(origin)),
              "Tags": nbt.list_of(8, ["mcstore", "mcstore_complete"]),
              "data": nbt.Tag(10, {"mcstore": nbt.integer(1), "id": nbt.string(info["id"]), "palette": nbt.string(info["palette"])})}
    write_regions(Path(world) / "entities", {(origin[0] // 16, origin[2] // 16): {
        "DataVersion": nbt.integer(5023), "Entities": nbt.list_of(10, [entity])}}, compression, external)
