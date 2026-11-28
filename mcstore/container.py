"""Self-describing file container encoded entirely in placed blocks."""
from __future__ import annotations

import hashlib
import json
import math
import re
import struct
import zlib

from . import nbt
from .codec import DEFAULT_PALETTE, bits_per_block, tile_capacity
from .palette import PALETTE_ID, STATE_PALETTE_ID, PALETTE2048_ID, PALETTE1024_ID

MAGIC = b"MCSTORE1"
MAX_FILE = 64 * 1024 * 1024
MAX_STORED = 16 * 1024 * 1024
MAX_HEADER = 4096
SECTION_SIZE = 4096


def validate_name(name: str) -> None:
    if (not isinstance(name, str) or not name or name in (".", "..")
            or len(name.encode("utf-8")) > 240 or name.endswith((" ", "."))
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name)
            or name.split(".")[0].upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}):
        raise ValueError("文件名不安全或过长，请先重命名源文件")


def layout(section_count: int) -> tuple[int, int, int]:
    """Spread large containers horizontally, with a maximum height of 128 blocks."""
    if section_count < 1:
        raise ValueError("结构单元数量必须为正数")
    width = math.ceil(section_count ** (1 / 3))
    depth = math.ceil(math.sqrt(section_count / width))
    height = math.ceil(section_count / (width * depth))
    if height > 8:
        height = 8
        width = math.ceil(math.sqrt(math.ceil(section_count / height)))
        depth = math.ceil(section_count / (width * height))
    return width, depth, height


def legacy_layout(section_count: int) -> tuple[int, int, int]:
    """The original 0.1 layout must remain stable when reading existing worlds."""
    width = min(8, math.ceil(section_count ** (1 / 3)))
    depth = min(8, math.ceil(math.sqrt(section_count / width)))
    height = math.ceil(section_count / (width * depth))
    return width, depth, height


def tile_offset(index: int, width: int, depth: int) -> tuple[int, int, int]:
    return (index % width * 16, index // (width * depth) * 16, (index // width) % depth * 16)


def make_container(raw: bytes, name: str, store_id: str, *, compress: bool = True,
                   palette_id: str = DEFAULT_PALETTE) -> tuple[bytes, dict]:
    validate_name(name)
    if not re.fullmatch(r"[0-9a-f]{12}", store_id):
        raise ValueError("存储编号必须为 12 位十六进制")
    if len(raw) > MAX_FILE:
        raise ValueError("支持最大 64 MiB 源文件")
    compressed = zlib.compress(raw, 9) if compress else raw
    use_compression = compress and len(compressed) < len(raw)
    stored = compressed if use_compression else raw
    if len(stored) > MAX_STORED:
        raise ValueError("压缩后超过 16 MiB 上限；请缩小文件或先拆分文件")
    capacity = tile_capacity(palette_id)
    info = {"version": 5 if palette_id == PALETTE1024_ID else 4 if palette_id == PALETTE2048_ID else 3 if palette_id == STATE_PALETTE_ID else 2,
            "id": store_id, "name": name, "size": len(raw),
            "stored_size": len(stored), "sha256": hashlib.sha256(raw).hexdigest(),
            "compression": "zlib" if use_compression else "raw", "palette": palette_id,
            "sections": 1, "width": 1, "depth": 1, "height": 1}
    if info["version"] >= 3:
        info["bits_per_block"] = bits_per_block(palette_id)
    # Header length and dimensions influence each other at section boundaries.
    for _ in range(10):
        header = json.dumps(info, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
        section_count = math.ceil((12 + len(header) + len(stored)) / capacity)
        width, depth, height = layout(section_count)
        updated = dict(info, sections=section_count, width=width, depth=depth, height=height)
        if updated == info:
            return MAGIC + struct.pack(">I", len(header)) + header + stored, info
        info = updated
    raise ValueError("无法确定容器布局")


def read_header(encoded: bytes) -> tuple[dict, int]:
    if len(encoded) < 12 or encoded[:8] != MAGIC:
        raise ValueError("未找到 MCStore 文件头；可能尚未生成完成，或起点错误")
    length = struct.unpack(">I", encoded[8:12])[0]
    if length > MAX_HEADER or length < 2 or 12 + length > len(encoded):
        raise ValueError("文件头长度非法或截断")
    try:
        info = json.loads(encoded[12:12 + length])
        if not isinstance(info, dict):
            raise ValueError("文件头必须为对象")
        validate_name(info["name"])
        for field in ("size", "stored_size", "sections", "width", "depth", "height"):
            if type(info[field]) is not int:
                raise ValueError("文件头数值类型非法")
        if (type(info["version"]) is not int
                or (info["version"], info["palette"]) not in ((1, PALETTE_ID), (2, PALETTE_ID), (3, STATE_PALETTE_ID), (4, PALETTE2048_ID), (5, PALETTE1024_ID))
                or not re.fullmatch(r"[0-9a-f]{12}", info["id"])
                or not re.fullmatch(r"[0-9a-f]{64}", info["sha256"])
                or info["compression"] not in ("raw", "zlib")
                or not 0 <= info["size"] <= MAX_FILE
                or not 0 <= info["stored_size"] <= MAX_STORED):
            raise ValueError("不支持或损坏的文件头")
        if info["version"] >= 3 and (type(info.get("bits_per_block")) is not int or info["bits_per_block"] != bits_per_block(info["palette"])):
            raise ValueError("文件头位宽非法")
        count = math.ceil((12 + length + info["stored_size"]) / tile_capacity(info["palette"]))
        expected = legacy_layout(count) if info["version"] == 1 else layout(count)
        if (info["sections"] != count or
                (info["width"], info["depth"], info["height"]) != expected):
            raise ValueError("文件头布局校验失败")
    except (KeyError, TypeError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("文件头损坏或字段缺失") from exc
    return info, 12 + length


def restore_container(encoded: bytes) -> tuple[str, bytes]:
    info, start = read_header(encoded)
    end = start + info["stored_size"]
    if end > len(encoded):
        raise ValueError("文件数据截断")
    payload = encoded[start:end]
    raw = nbt.decompress(payload, limit=MAX_FILE) if info["compression"] == "zlib" else payload
    if len(raw) != info["size"] or hashlib.sha256(raw).hexdigest() != info["sha256"]:
        raise ValueError("SHA-256 校验失败：编码方块可能损坏或被修改")
    return info["name"], raw
