"""Create vanilla 26.3 data packs with batched structure placement."""
from __future__ import annotations

import gzip
import json
import tempfile
import uuid
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import nbt
from .codec import DEFAULT_PALETTE, bits_per_block, tile_capacity, unpack_symbols
from .container import MAX_FILE, make_container, tile_offset
from .palette import BLOCKS, PALETTE_ID, STATES512, PALETTE2048_ID, STATES2048, PALETTE1024_ID, STATES1024

DATA_VERSION = 5023
PACK_VERSION = [121, 0]


@dataclass(frozen=True)
class PackResult:
    path: Path
    namespace: str
    info: dict

    @property
    def command(self) -> str:
        return f"/function {self.namespace}:build"


def _message(text: str, color: str = "aqua", target: str = "@s") -> str:
    return f"tellraw {target} " + json.dumps({"text": text, "color": color}, ensure_ascii=False)


def structure_bytes(data: bytes, palette_id: str = DEFAULT_PALETTE) -> bytes:
    """16³ cells in X-fastest, Z-next, Y-last order, using 26.3's id field."""
    values = unpack_symbols(data, palette_id)
    used = sorted(set(values))
    indices = {value: index for index, value in enumerate(used)}
    blocks = [{"pos": nbt.list_of(3, [i & 15, i >> 8, (i >> 4) & 15]),
               "state": nbt.integer(indices[value])} for i, value in enumerate(values)]
    palette = []
    for value in used:
        name, properties = (BLOCKS[value], ()) if palette_id == PALETTE_ID else (STATES1024 if palette_id == PALETTE1024_ID else STATES2048 if palette_id == PALETTE2048_ID else STATES512)[value]
        entry = {"id": nbt.string(name)}
        if properties:
            entry["properties"] = nbt.Tag(10, {key: nbt.string(item) for key, item in properties})
        palette.append(entry)
    root = {"DataVersion": nbt.integer(DATA_VERSION), "size": nbt.list_of(3, [16, 16, 16]),
            "palette": nbt.list_of(10, palette),
            "blocks": nbt.list_of(10, blocks), "entities": nbt.list_of(10, [])}
    return gzip.compress(nbt.dumps(root), mtime=0)


def create_pack(source: Path, output_directory: Path, *, compress: bool = True,
                progress: Callable[[str], None] = lambda _: None,
                palette_id: str = DEFAULT_PALETTE) -> PackResult:
    source = Path(source)
    if not source.is_file():
        raise ValueError("请选择一个普通文件")
    if source.stat().st_size > MAX_FILE:
        raise ValueError("支持最大 64 MiB 源文件")
    with source.open("rb") as stream:
        raw = stream.read(MAX_FILE + 1)
    store_id = uuid.uuid4().hex[:12]
    encoded, info = make_container(raw, source.name, store_id, compress=compress, palette_id=palette_id)
    capacity = tile_capacity(palette_id)
    namespace = f"mcs_{store_id}"
    objective = f"mc{store_id}"
    job_tag = f"mcstore_{store_id}"
    pending = f"@e[type=minecraft:marker,tag={job_tag},tag=mcstore_pending,limit=1]"
    width, depth, height = (info[key] * 16 for key in ("width", "depth", "height"))
    output_directory = Path(output_directory)
    output_directory.mkdir(parents=True, exist_ok=True)
    destination = output_directory / f"{namespace}.zip"
    if destination.exists():
        raise FileExistsError(destination)
    functions: dict[str, list[str]] = {}

    functions["build"] = [
        f"execute unless entity @s[type=minecraft:player] run return run {_message('请由玩家执行生成指令。', 'red')}",
        f"execute unless dimension minecraft:overworld run return run {_message('原型目前只支持主世界。', 'red')}",
        f"execute if entity @e[type=minecraft:marker,tag=mcstore_pending,limit=1] run return run {_message('已有 MCStore 任务正在生成，请等待或先取消该任务。', 'yellow')}",
        f"execute at @s align xyz positioned ~2 ~1 ~2 run function {namespace}:internal/check",
    ]
    functions["internal/check"] = [
        f"execute unless predicate {namespace}:height run return run {_message(f'当前位置高度不足，请站在 Y=-65 到 {319-height} 之间。', 'red')}",
        f"scoreboard objectives add {objective} dummy",
        f"summon minecraft:marker ~ ~ ~ {{Tags:[\"mcstore\",\"{job_tag}\",\"mcstore_pending\"],data:{{mcstore:1,id:\"{store_id}\",palette:\"{palette_id}\"}}}}",
        f"execute as {pending} at @s run function {namespace}:internal/begin",
    ]
    # Pin only the marker's chunk for the whole task. Each tile temporarily owns
    # at most four additional chunks; large footprints never load all at once.
    functions["internal/begin"] = [
        f"scoreboard players set #wait {objective} 0",
        f"scoreboard players set #window {objective} 0",
        f"stopwatch create {namespace}:load",
        f"execute store success score #anchor {objective} run forceload query ~ ~",
        f"execute if score #anchor {objective} matches 0 run forceload add ~ ~",
        f"execute store success score #pinned {objective} run forceload query ~ ~",
        f"execute if score #pinned {objective} matches 0 run return run function {namespace}:internal/load_fail",
        _message(f"MCStore 开始生成 {info['sections']:,} 个结构单元，范围 {width}×{height}×{depth} 格。请勿退出游戏。", target="@a[distance=..128]"),
        f"schedule function {namespace}:step/0000 10t replace",
    ]
    corners = (("x0", "z0"), ("x1", "z0"), ("x0", "z1"), ("x1", "z1"))
    functions["internal/unload"] = [
        f"$execute if score #c{index} {objective} matches 0 run forceload remove ~$({x}) ~$({z})"
        for index, (x, z) in enumerate(corners)
    ]
    unload = f"function {namespace}:internal/unload with storage {namespace}:runtime window"
    functions["internal/cleanup"] = [
        f"execute if score #window {objective} matches 1 run {unload}",
        f"scoreboard players set #window {objective} 0",
        f"execute if score #anchor {objective} matches 0 run forceload remove ~ ~",
        f"data remove storage {namespace}:runtime window",
        f"stopwatch remove {namespace}:load",
    ]
    functions["internal/finish"] = [
        "tag @s remove mcstore_pending", "tag @s add mcstore_complete",
        _message(f"MCStore 生成完成 [{store_id}]。保存并退出世界后，可在工具中扫描还原。", "green", "@a[distance=..128]"),
        f"function {namespace}:internal/cleanup",
        f"scoreboard objectives remove {objective}",
    ]
    abort = [f"function {namespace}:internal/cleanup", f"scoreboard objectives remove {objective}", "kill @s"]
    functions["internal/fail"] = [
        _message(f"MCStore 生成中断 [{store_id}]，请检查区块加载和高度后重新执行。已放置的方块会保留。", "red", "@a[distance=..128]"),
    ] + abort
    functions["internal/load_fail"] = [
        _message(f"MCStore 无法强制加载区块 [{store_id}]，可能已达到服务器加载上限。任务已取消，已放置的方块会保留。", "red", "@a[distance=..128]"),
    ] + abort
    functions["cancel"] = [command for i in range(info["sections"]) for command in (
        f"schedule clear {namespace}:step/{i:04d}", f"schedule clear {namespace}:retry/{i:04d}"
    )] + [
        f"execute in minecraft:overworld as {pending} at @s run function {namespace}:internal/fail"
    ]
    for index in range(info["sections"]):
        dx, dy, dz = tile_offset(index, info["width"], info["depth"])
        step = f"{index:04d}"
        functions[f"step/{step}"] = [f"execute in minecraft:overworld as {pending} at @s run function {namespace}:internal/prepare/{step}"]
        functions[f"retry/{step}"] = [f"execute in minecraft:overworld as {pending} at @s run function {namespace}:internal/place/{step}"]
        window = {"x0": dx, "x1": dx + 15, "z0": dz, "z1": dz + 15}
        prepare = [
            f"data modify storage {namespace}:runtime window set value {json.dumps(window, separators=(',', ':'))}",
            f"scoreboard players set #window {objective} 1",
            f"scoreboard players set #wait {objective} 0",
            f"stopwatch restart {namespace}:load",
        ]
        # If a force-load fails midway, cleanup must skip unprocessed corners.
        prepare.extend(f"scoreboard players set #c{corner} {objective} 1" for corner in range(4))
        for corner, (x, z) in enumerate(corners):
            prepare.extend([
                f"execute store success score #c{corner} {objective} run forceload query ~{window[x]} ~{window[z]}",
                f"execute if score #c{corner} {objective} matches 0 run forceload add ~{window[x]} ~{window[z]}",
                f"execute store success score #pinned {objective} run forceload query ~{window[x]} ~{window[z]}",
                f"execute if score #pinned {objective} matches 0 run return run function {namespace}:internal/load_fail",
            ])
        prepare.append(f"function {namespace}:internal/place/{step}")
        functions[f"internal/prepare/{step}"] = prepare
        retry = f"{namespace}:internal/retry/{step}"
        functions[f"internal/retry/{step}"] = [
            f"execute store result score #wait {objective} run stopwatch query {namespace}:load 1000",
            f"execute if score #wait {objective} matches 30000.. run return run function {namespace}:internal/fail",
            f"schedule function {namespace}:retry/{step} 5t replace",
        ]
        next_action = (f"schedule function {namespace}:step/{index+1:04d} 1t replace"
                       if index + 1 < info["sections"] else f"function {namespace}:internal/finish")
        functions[f"internal/place/{step}"] = [
            f"execute unless loaded ~{window[x]} ~{dy} ~{window[z]} run return run function {retry}"
            for x, z in corners
        ] + [
            f"execute store success score #ok {objective} run place template {namespace}:part_{step} ~{dx} ~{dy} ~{dz} none none 1.0 0 strict",
            f"execute if score #ok {objective} matches 0 run return run function {namespace}:internal/fail",
            unload, f"scoreboard players set #window {objective} 0",
        ]
        if (index + 1) % 64 == 0 and index + 1 < info["sections"]:
            functions[f"internal/place/{step}"].append(_message(
                f"MCStore 生成进度：{index+1}/{info['sections']} 单元。", target="@a[distance=..128]"))
        functions[f"internal/place/{step}"].append(next_action)

    manifest = dict(info, namespace=namespace, minecraft="26.3", bounds=[width, height, depth],
                    bits_per_block=bits_per_block(palette_id), tile_bytes=capacity,
                    command=f"/function {namespace}:build", cancel=f"/function {namespace}:cancel")
    # A temporary file prevents Minecraft from observing a half-written pack.
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=output_directory, suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
        with zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as archive:
            def put_json(name: str, value) -> None:
                archive.writestr(name, json.dumps(value, ensure_ascii=False, indent=2))

            put_json("pack.mcmeta", {"pack": {"description": f"MCStore · {source.name}",
                                               "min_format": PACK_VERSION, "max_format": PACK_VERSION}})
            put_json("mcstore_manifest.json", manifest)
            put_json(f"data/{namespace}/predicate/height.json", {
                "type": "minecraft:location_check",
                "predicate": {"position": {"y": {"min": -64, "max": 320 - height}}},
            })
            for name, commands in functions.items():
                archive.writestr(f"data/{namespace}/function/{name}.mcfunction", "\n".join(commands) + "\n")
            for index in range(info["sections"]):
                progress(f"生成结构 {index+1}/{info['sections']}")
                data = encoded[index * capacity:(index+1) * capacity]
                archive.writestr(f"data/{namespace}/structure/part_{index:04d}.nbt", structure_bytes(data, palette_id))
        # Atomic, no-replace publication (Path.rename refuses replacement on Windows).
        if destination.exists():
            raise FileExistsError(destination)
        temporary.rename(destination)
        temporary = None
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return PackResult(destination, namespace, manifest)
