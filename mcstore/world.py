"""Read Anvil regions in bulk, without Minecraft or per-block commands."""
from __future__ import annotations

import math
import re
import struct
from array import array
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import nbt
from .codec import BITS, pack_symbols
from .container import read_header, restore_container, tile_offset
from .palette import BLOCK_TO_BYTE, PALETTE_ID, STATE_PALETTE_ID, PALETTE2048_ID, PALETTE1024_ID, state_symbol


@dataclass(frozen=True)
class Store:
    store_id: str
    origin: tuple[int, int, int]
    complete: bool = True
    palette_id: str | None = None


def overworld_directory(world: Path) -> Path:
    """26.3 puts even vanilla dimensions under dimensions/minecraft/."""
    modern = Path(world) / "dimensions" / "minecraft" / "overworld"
    return modern if modern.is_dir() else Path(world)


def assert_world_closed(world: Path) -> None:
    """Check the game's existing lock, without creating or modifying save files."""
    lock = Path(world) / "session.lock"
    if not lock.exists():
        return
    try:
        with lock.open("rb") as stream:
            try:
                import msvcrt
            except ImportError:
                import fcntl
                fcntl.lockf(stream, fcntl.LOCK_SH | fcntl.LOCK_NB, 1)
                fcntl.lockf(stream, fcntl.LOCK_UN, 1)
            else:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError as exc:
        raise ValueError("存档正在被游戏使用或不可读取；请保存并退出世界后再扫描/还原") from exc


class RegionReader:
    def __init__(self, directory: Path):
        self.directory = Path(directory)

    def chunk(self, cx: int, cz: int) -> dict:
        path = self.directory / f"r.{cx // 32}.{cz // 32}.mca"
        try:
            with path.open("rb") as stream:
                size = path.stat().st_size
                if size < 8192:
                    raise ValueError("区域文件头截断")
                stream.seek(4 * ((cx & 31) + (cz & 31) * 32))
                location = struct.unpack(">I", stream.read(4))[0]
                sector, sectors = location >> 8, location & 255
                if not sector or not sectors:
                    raise ValueError(f"区块 ({cx}, {cz}) 不存在，可能尚未生成或保存")
                if sector < 2 or (sector + sectors) * 4096 > size:
                    raise ValueError("区块扇区位置非法或文件截断")
                stream.seek(sector * 4096)
                length = struct.unpack(">I", stream.read(4))[0]
                if length < 1 or length + 4 > sectors * 4096:
                    raise ValueError("区块数据长度非法")
                compression = stream.read(1)[0]
                if compression & 128:
                    if length != 1:
                        raise ValueError("外部区块记录长度非法")
                    external = self.directory / f"c.{cx}.{cz}.mcc"
                    with external.open("rb") as external_stream:
                        raw = external_stream.read(nbt.MAX_NBT + 1)
                else:
                    raw = stream.read(length - 1)
                if len(raw) > nbt.MAX_NBT:
                    raise ValueError("区块压缩数据超过读取上限")
            compression &= 127
            if compression in (1, 2):
                raw = nbt.decompress(raw, gzip=compression == 1)
            elif compression == 4:
                raise ValueError("此存档使用 LZ4 压缩；原型支持原版默认 zlib，以及 gzip/未压缩区块")
            elif compression != 3:
                raise ValueError(f"不支持的区块压缩方式：{compression}")
            return nbt.loads(raw)
        except (OSError, struct.error, IndexError) as exc:
            raise ValueError(f"读取区块 ({cx}, {cz}) 失败：{path.name}：{exc}") from exc

    def coordinates(self):
        for path in sorted(self.directory.glob("r.*.*.mca")):
            match = re.fullmatch(r"r\.(-?\d+)\.(-?\d+)\.mca", path.name)
            if not match:
                continue
            rx, rz = map(int, match.groups())
            try:
                with path.open("rb") as stream:
                    header = stream.read(4096)
                if len(header) != 4096:
                    raise ValueError(f"区域文件头截断：{path}")
                for index, (location,) in enumerate(struct.iter_unpack(">I", header)):
                    if location:
                        yield rx * 32 + index % 32, rz * 32 + index // 32
            except OSError as exc:
                raise ValueError(f"无法扫描区域文件：{path}：{exc}") from exc


def find_stores(world: Path, progress: Callable[[str], None] = lambda _: None) -> list[Store]:
    world = Path(world)
    if not world.is_dir():
        raise ValueError("存档目录不存在")
    assert_world_closed(world)
    reader = RegionReader(overworld_directory(world) / "entities")
    stores = []
    for index, (cx, cz) in enumerate(reader.coordinates()):
        progress(f"扫描实体区块 {index+1}")
        chunk = reader.chunk(cx, cz)
        entities = chunk.get("Entities", chunk.get("entities", []))
        if not isinstance(entities, list) or any(not isinstance(entity, dict) for entity in entities):
            raise ValueError(f"实体区块 ({cx}, {cz}) 的实体列表损坏")
        for entity in entities:
            if entity.get("id") != "minecraft:marker":
                continue
            data = entity.get("data", {})
            if not isinstance(data, dict) or data.get("mcstore") != 1:
                continue
            store_id = data.get("id", "")
            pos = entity.get("Pos", entity.get("pos", []))
            if (not isinstance(store_id, str) or not re.fullmatch(r"[0-9a-f]{12}", store_id)
                    or not isinstance(pos, list) or len(pos) != 3
                    or any(not isinstance(p, (int, float)) or not math.isfinite(p) for p in pos)):
                raise ValueError("发现损坏的 MCStore 定位标记")
            tags = entity.get("Tags", entity.get("tags", []))
            if not isinstance(tags, list):
                raise ValueError("定位标记的标签列表损坏")
            palette_id = data.get("palette")
            if palette_id is not None and (not isinstance(palette_id, str) or palette_id not in BITS):
                raise ValueError("定位标记使用了不支持的方块编码表")
            stores.append(Store(store_id, tuple(math.floor(p) for p in pos), "mcstore_complete" in tags, palette_id))
    return sorted(set(stores), key=lambda item: (item.store_id, item.origin))


class WorldReader:
    def __init__(self, world: Path, palette_id: str = PALETTE_ID):
        if palette_id not in BITS:
            raise ValueError("不支持的方块编码表")
        self.palette_id = palette_id
        self.reader = RegionReader(overworld_directory(Path(world)) / "region")
        self.chunks: OrderedDict[tuple, dict] = OrderedDict()
        self.sections: OrderedDict[tuple, tuple[array, bytes]] = OrderedDict()
        self.chunks_read = 0
        self.sections_read = 0

    def _section(self, cx: int, sy: int, cz: int) -> tuple[array, bytes]:
        key = (cx, sy, cz)
        if key in self.sections:
            self.sections.move_to_end(key)
            return self.sections[key]
        chunk_key = (cx, cz)
        if chunk_key not in self.chunks:
            chunk = self.reader.chunk(cx, cz)
            data = chunk.get("Level", chunk)
            if not isinstance(data, dict):
                raise ValueError("区块 Level 数据结构损坏")
            self.chunks[chunk_key] = data
            self.chunks_read += 1
            if len(self.chunks) > 64:
                self.chunks.popitem(last=False)
        self.chunks.move_to_end(chunk_key)
        chunk = self.chunks[chunk_key]
        sections = chunk.get("sections", chunk.get("Sections", []))
        if not isinstance(sections, list) or any(not isinstance(entry, dict) for entry in sections):
            raise ValueError("区块的区段列表损坏")
        section = next((entry for entry in sections if entry.get("Y") == sy), {})
        block_states = section.get("block_states", {})
        if not isinstance(block_states, dict):
            raise ValueError("区段方块状态结构损坏")
        palette = block_states.get("palette", section.get("Palette", []))
        longs = block_states.get("data", section.get("BlockStates", []))
        if (not isinstance(palette, list) or any(not isinstance(entry, (str, dict)) for entry in palette)
                or not isinstance(longs, list) or any(type(value) is not int for value in longs)):
            raise ValueError("区段状态表或索引数组类型非法")
        converted, valid = array("H", [0]) * 4096, bytearray(4096)
        if palette:
            if len(palette) > 4096:
                raise ValueError("区段状态表超出 4096 项")
            # Java NBT lists have one element type. In mixed state palettes,
            # default-state strings are wrapped in compounds with an empty key.
            names = [entry if isinstance(entry, str) else entry.get("id", entry.get("Name", entry.get("", "")))
                     for entry in palette]
            if any(not isinstance(name, str) or not name for name in names):
                raise ValueError("区段方块名称损坏")
            mapping = []
            for name, entry in zip(names, palette):
                name = name if ":" in name else f"minecraft:{name}"
                if self.palette_id == PALETTE_ID:
                    mapped = BLOCK_TO_BYTE.get(name)
                else:
                    properties = {} if isinstance(entry, str) else entry.get("properties", entry.get("Properties", {}))
                    mapped = state_symbol(name, properties, self.palette_id)
                mapping.append(mapped)
            if len(palette) == 1:
                if mapping[0] is not None:
                    converted[:] = array("H", [mapping[0]]) * 4096
                    valid[:] = b"\x01" * 4096
            else:
                bits = max(4, (len(palette) - 1).bit_length())
                per_long = 64 // bits
                if len(longs) != math.ceil(4096 / per_long):
                    raise ValueError("区段方块索引数组长度非法")
                mask = (1 << bits) - 1
                position = 0
                for long_value in longs:
                    value = long_value & ((1 << 64) - 1)
                    for _ in range(min(per_long, 4096 - position)):
                        palette_index = value & mask
                        if palette_index >= len(mapping):
                            raise ValueError("区段方块索引越界")
                        mapped = mapping[palette_index]
                        if mapped is not None:
                            converted[position] = mapped
                            valid[position] = 1
                        position += 1
                        value >>= bits
        result = converted, bytes(valid)
        self.sections[key] = result
        if len(self.sections) > 256:
            self.sections.popitem(last=False)
        self.sections_read += 1
        return result

    def read_tile(self, origin: tuple[int, int, int]) -> bytes:
        """Read a logical 16³ tile as row slices, even across unaligned sections."""
        ox, oy, oz = origin
        result = array("H")
        for y in range(oy, oy + 16):
            for z in range(oz, oz + 16):
                x = ox
                while x < ox + 16:
                    count = min(16 - (x & 15), ox + 16 - x)
                    values, valid = self._section(x // 16, y // 16, z // 16)
                    start = (y & 15) * 256 + (z & 15) * 16 + (x & 15)
                    if 0 in valid[start:start + count]:
                        raise ValueError(f"编码区域含未知或缺失方块，位置附近：({x}, {y}, {z})")
                    result.extend(values[start:start + count])
                    x += count
        return pack_symbols(result, self.palette_id)


def open_store(world: Path, store: Store) -> tuple[WorldReader, bytes, dict]:
    """Identify old/new encodings from the header, including manual-origin recovery."""
    candidates = (store.palette_id,) if store.palette_id else (PALETTE1024_ID, PALETTE2048_ID, STATE_PALETTE_ID, PALETTE_ID)
    errors = []
    for palette_id in candidates:
        reader = WorldReader(world, palette_id)
        try:
            first = reader.read_tile(store.origin)
            info, _ = read_header(first)
            if info["palette"] != palette_id:
                raise ValueError("文件头和方块编码表不匹配")
            if info["id"] != store.store_id:
                raise ValueError("定位标记与方块文件头不匹配")
            return reader, first, info
        except ValueError as exc:
            errors.append(exc)
    if len(errors) == 1:
        raise errors[0]
    raise ValueError("无法识别 256/512 编码：" + str(errors[0]))


def recover(world: Path, store: Store, output_directory: Path,
            progress: Callable[[str], None] = lambda _: None) -> Path:
    world = Path(world)
    assert_world_closed(world)
    if not store.complete:
        raise ValueError("此文件尚未生成完成，请回到游戏等待完成提示")
    reader, first, info = open_store(world, store)
    parts = [first]
    for index in range(1, info["sections"]):
        progress(f"读取区段 {index+1}/{info['sections']}")
        delta = tile_offset(index, info["width"], info["depth"])
        origin = tuple(a + b for a, b in zip(store.origin, delta))
        parts.append(reader.read_tile(origin))
    name, raw = restore_container(b"".join(parts))
    assert_world_closed(world)
    output_directory = Path(output_directory)
    output_directory.mkdir(parents=True, exist_ok=True)
    destination = output_directory / name
    # Never replace a user's existing file, including symbolic links.
    created = False
    try:
        with destination.open("xb") as stream:
            created = True
            stream.write(raw)
    except BaseException:
        if created:
            destination.unlink(missing_ok=True)
        raise
    progress(f"校验通过；区块解压 {reader.chunks_read} 次，物理区段读取 {reader.sections_read} 次")
    return destination
