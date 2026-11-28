"""Byte streams <-> 4096 block symbols, without losing the ninth bit."""
from array import array

from .palette import PALETTE_ID, STATE_PALETTE_ID, PALETTE2048_ID, PALETTE1024_ID

BITS = {PALETTE_ID: 8, STATE_PALETTE_ID: 9, PALETTE2048_ID: 11, PALETTE1024_ID: 10}
DEFAULT_PALETTE = STATE_PALETTE_ID
CELLS = 4096


def bits_per_block(palette_id: str) -> int:
    try:
        return BITS[palette_id]
    except (KeyError, TypeError) as exc:
        raise ValueError("不支持的方块编码表") from exc


def tile_capacity(palette_id: str) -> int:
    return CELLS * bits_per_block(palette_id) // 8


def unpack_symbols(data: bytes, palette_id: str = DEFAULT_PALETTE) -> array:
    capacity = tile_capacity(palette_id)
    if len(data) > capacity:
        raise ValueError(f"单个结构最多承载 {capacity} 字节")
    data = data.ljust(capacity, b"\0")
    bits = bits_per_block(palette_id)
    if bits == 8:
        return array("H", list(data))
    result = array("H")
    for offset in range(0, capacity, bits):
        word = int.from_bytes(data[offset:offset + bits], "big")
        result.extend((word >> shift) & ((1 << bits) - 1) for shift in range(7 * bits, -1, -bits))
    return result


def pack_symbols(symbols, palette_id: str = DEFAULT_PALETTE) -> bytes:
    bits = bits_per_block(palette_id)
    if len(symbols) != CELLS or any(type(value) is not int or not 0 <= value < (1 << bits) for value in symbols):
        raise ValueError("结构必须包含 4096 个合法的方块编号")
    if bits == 8:
        return bytes(list(symbols))
    result = bytearray()
    for offset in range(0, CELLS, 8):
        word = 0
        for value in symbols[offset:offset + 8]:
            word = (word << bits) | value
        result.extend(word.to_bytes(bits, "big"))
    return bytes(result)
