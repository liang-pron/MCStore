"""Small, bounded Java-edition NBT reader/writer; no third-party dependencies."""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass
from typing import Any

MAX_NBT = 64 * 1024 * 1024


@dataclass(frozen=True)
class Tag:
    kind: int
    value: Any


def byte(value: int) -> Tag:
    return Tag(1, value)


def integer(value: int) -> Tag:
    return Tag(3, value)


def string(value: str) -> Tag:
    return Tag(8, value)


def longs(value: list[int]) -> Tag:
    return Tag(12, value)


def byte_array(value: bytes) -> Tag:
    return Tag(7, value)


def list_of(kind: int, values: list) -> Tag:
    return Tag(9, (kind, values))


def _utf_encode(value: str) -> bytes:
    units = value.encode("utf-16-be", "surrogatepass")
    output = bytearray()
    for (unit,) in struct.iter_unpack(">H", units):
        if 0 < unit < 128:
            output.append(unit)
        elif unit < 2048:
            output.extend((0xC0 | (unit >> 6), 0x80 | (unit & 63)))
        else:
            output.extend((0xE0 | (unit >> 12), 0x80 | ((unit >> 6) & 63), 0x80 | (unit & 63)))
    if len(output) > 65535:
        raise ValueError("NBT 字符串过长")
    return struct.pack(">H", len(output)) + output


def _utf_decode(value: bytes) -> str:
    # Java's modified UTF-8 encodes NUL as C0 80 and supplementary characters
    # as UTF-16 surrogate pairs rather than ordinary four-byte UTF-8.
    text = value.replace(b"\xc0\x80", b"\x00").decode("utf-8", "surrogatepass")
    return text.encode("utf-16-be", "surrogatepass").decode("utf-16-be")


def dumps(root: dict[str, Tag], name: str = "") -> bytes:
    def payload(tag: Tag) -> bytes:
        kind, value = tag.kind, tag.value
        formats = {1: ">b", 2: ">h", 3: ">i", 4: ">q", 5: ">f", 6: ">d"}
        if kind in formats:
            return struct.pack(formats[kind], value)
        if kind == 7:
            return struct.pack(">i", len(value)) + bytes(value)
        if kind == 8:
            return _utf_encode(value)
        if kind == 9:
            child_kind, items = value
            return struct.pack(">bi", child_kind, len(items)) + b"".join(
                payload(Tag(child_kind, item)) for item in items
            )
        if kind == 10:
            return b"".join(bytes([child.kind]) + _utf_encode(key) + payload(child)
                            for key, child in value.items()) + b"\x00"
        if kind in (11, 12):
            fmt = "i" if kind == 11 else "q"
            return struct.pack(">i", len(value)) + struct.pack(f">{len(value)}{fmt}", *value)
        raise ValueError(f"不支持的 NBT 类型 {kind}")

    return b"\x0a" + _utf_encode(name) + payload(Tag(10, root))


def loads(raw: bytes) -> dict:
    if len(raw) > MAX_NBT:
        raise ValueError("NBT 数据超过安全读取上限")
    offset = 0
    nodes = 0

    def take(count: int) -> bytes:
        nonlocal offset
        if count < 0 or offset + count > len(raw):
            raise ValueError("NBT 数据截断或长度非法")
        result = raw[offset:offset + count]
        offset += count
        return result

    def number(fmt: str):
        return struct.unpack(fmt, take(struct.calcsize(fmt)))[0]

    def text() -> str:
        try:
            return _utf_decode(take(number(">H")))
        except UnicodeError as exc:
            raise ValueError("NBT 字符串编码非法") from exc

    def count() -> int:
        result = number(">i")
        if result < 0 or result > MAX_NBT:
            raise ValueError("NBT 数组长度非法")
        return result

    def payload(kind: int, depth: int):
        nonlocal nodes
        nodes += 1
        if depth > 64 or nodes > 4_000_000:
            raise ValueError("NBT 嵌套或节点数量超过上限")
        formats = {1: ">b", 2: ">h", 3: ">i", 4: ">q", 5: ">f", 6: ">d"}
        if kind in formats:
            return number(formats[kind])
        if kind == 7:
            return take(count())
        if kind == 8:
            return text()
        if kind == 9:
            child_kind, length = number(">B"), count()
            if length > 4_000_000 or (child_kind == 0 and length):
                raise ValueError("NBT 列表长度或类型非法")
            return [payload(child_kind, depth + 1) for _ in range(length)]
        if kind == 10:
            result = {}
            while True:
                child_kind = number(">B")
                if child_kind == 0:
                    return result
                key = text()
                result[key] = payload(child_kind, depth + 1)
        if kind in (11, 12):
            length = count()
            width, fmt = (4, "i") if kind == 11 else (8, "q")
            return list(struct.unpack(f">{length}{fmt}", take(length * width)))
        raise ValueError(f"不支持的 NBT 类型 {kind}")

    if number(">B") != 10:
        raise ValueError("NBT 根节点必须是 Compound")
    text()
    result = payload(10, 0)
    if offset != len(raw):
        raise ValueError("NBT 末尾存在额外数据")
    return result


def decompress(raw: bytes, *, gzip: bool = False, limit: int = MAX_NBT) -> bytes:
    """Reject oversized, truncated and concatenated compressed inputs."""
    try:
        decoder = zlib.decompressobj(31 if gzip else 15)
        result = decoder.decompress(raw, limit + 1)
        if len(result) > limit or decoder.unconsumed_tail:
            raise ValueError("解压数据超过读取上限")
        if not decoder.eof or decoder.unused_data:
            raise ValueError("压缩数据截断或包含额外内容")
        return result
    except zlib.error as exc:
        raise ValueError(f"压缩数据损坏：{exc}") from exc
