"""Run the prototype through Mojang's 26.3 GameTest engine in a fresh test world.

No normal saves are opened. Does not start the dedicated-server entry point or
accept an EULA. Requires an already downloaded official server bundle and Java 25.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
import subprocess
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    sys.path.insert(0, str(ROOT))
    from mcstore import nbt
    from mcstore.codec import pack_symbols, unpack_symbols
    from mcstore.datapack import create_pack, structure_bytes
    from mcstore.palette import STATE_PALETTE_ID, STATES512
    from mcstore.world import RegionReader, WorldReader, find_stores, overworld_directory, recover

    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--java", type=Path, required=True)
    parser.add_argument("--server", type=Path, required=True)
    parser.add_argument("--bytes", type=int, default=9216, help="uncompressed test payload size")
    parser.add_argument("--paged", action="store_true", help="preload only the anchor to exercise rolling windows")
    args = parser.parse_args()
    server = args.server.resolve()
    if hashlib.sha1(server.read_bytes()).hexdigest() != "33680f5f2ac32864d6d7cf5e56a705fdb3e05f4c":
        raise ValueError("需要官方 Java 26.3 服务端文件；SHA-1 不匹配")
    base = ROOT / "validation" / f"engine_{uuid.uuid4().hex[:12]}"
    base.mkdir(parents=True, exist_ok=False)
    # GameTest resets its universe directory. Require it to be new and confined.
    universe = base / "universe"
    if universe.exists() or not universe.resolve().is_relative_to(base.resolve()):
        raise ValueError("测试世界路径检查失败")
    source = base / "真实引擎测试.bin"
    if not 0 <= args.bytes <= 16 * 1024 * 1024:
        raise ValueError("测试数据大小必须为 0 到 16 MiB")
    raw = (bytes(range(256)) * math.ceil(args.bytes / 256))[:args.bytes]
    source.write_bytes(raw)
    packs = base / "packs"
    pack = create_pack(source, packs, compress=False)
    # GameTest deliberately runs ticks without a real-time sleep. Leave enough
    # virtual setup ticks for asynchronous generation/IO across many windows.
    setup_ticks = max(100_000, pack.info["sections"] * 2000)
    harness = packs / "mcstore_validation"

    def put(path: str, data: str | bytes):
        target = harness / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)

    put("pack.mcmeta", json.dumps({"pack": {"description": "MCStore engine validation", "min_format": [121, 0], "max_format": [121, 0]}}))
    put("data/mcstore_validation/test_instance/roundtrip.json", json.dumps({
        "type": "minecraft:function", "function": "minecraft:always_pass",
        "environment": {"type": "minecraft:function", "setup": "mcstore_validation:setup", "teardown": "mcstore_validation:teardown"},
        "structure": "mcstore_validation:empty", "max_ticks": setup_ticks + 1000,
        "setup_ticks": setup_ticks,
    }))
    empty = {"DataVersion": nbt.integer(5023), "size": nbt.list_of(3, [1, 1, 1]),
             "palette": nbt.list_of(10, [{"id": nbt.string("minecraft:air")}]),
             "blocks": nbt.list_of(10, [{"state": nbt.integer(0), "pos": nbt.list_of(3, [0, 0, 0])}]),
             "entities": nbt.list_of(10, [])}
    put("data/mcstore_validation/structure/empty.nbt", gzip.compress(nbt.dumps(empty), mtime=0))
    probe = pack_symbols(list(range(512)) * 8, STATE_PALETTE_ID)
    put("data/mcstore_validation/structure/states.nbt", structure_bytes(probe, STATE_PALETTE_ID))
    probe_commands = [
        f"execute unless loaded {x} 65 {z} run return run schedule function mcstore_validation:probe 5t replace"
        for x, z in ((400, -2), (415, -2), (400, 13), (415, 13))
    ] + [
        "place template mcstore_validation:states 400 65 -2 none none 1.0 0 strict",
        "fill 399 64 -3 416 81 14 minecraft:stone outline",
        "fill 399 64 -3 416 81 14 minecraft:air outline",
        "fill 399 64 -3 416 81 14 minecraft:water outline",
    ]
    # Flowing water need not waterlog a slab. Explicitly exercise the ignored
    # fluid attribute while preserving the name and data-bearing slab type.
    for name in sorted({name for name, _ in STATES512 if name.endswith("_slab")}):
        for kind in ("bottom", "top"):
            probe_commands.append(f"fill 400 65 -2 415 80 13 {name}[type={kind},waterlogged=true] replace {name}[type={kind}]")
    probe_commands.append("say MCSTORE_512_STATE_PROBE_PLACED")
    put("data/mcstore_validation/function/probe.mcfunction", "\n".join(probe_commands) + "\n")
    store_id = pack.info["id"]
    forced_area = "-19 -2" if args.paged else "-32 -16 32 32"
    setup = ["say MCSTORE_ENGINE_SETUP", "forceload add " + forced_area,
             "forceload add 400 -2 415 13", "schedule function mcstore_validation:probe 20t replace",
             f"scoreboard objectives add mc{store_id} dummy", "schedule function mcstore_validation:begin 20t replace"]
    put("data/mcstore_validation/function/setup.mcfunction", "\n".join(setup) + "\n")
    put("data/mcstore_validation/function/begin.mcfunction",
        "execute unless loaded -19 65 -2 run return run schedule function mcstore_validation:begin 5t replace\n" +
        "say MCSTORE_ENGINE_BEGIN\n" +
        f"execute positioned -19 65 -2 run summon minecraft:marker ~ ~ ~ {{Tags:[\"mcstore\",\"mcstore_{store_id}\",\"mcstore_pending\"],data:{{mcstore:1,id:\"{store_id}\"}}}}\n" +
        f"execute in minecraft:overworld as @e[type=minecraft:marker,tag=mcstore_{store_id}] at @s run function {pack.namespace}:internal/begin\n")
    put("data/mcstore_validation/function/teardown.mcfunction",
        "forceload remove " + forced_area + "\nforceload remove 400 -2 415 13\n")
    log = base / "engine.log"
    command = [str(args.java.resolve()), "-Xmx1G", "-Djava.awt.headless=true",
               "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-Dstderr.encoding=UTF-8",
               "-DbundlerMainClass=net.minecraft.gametest.Main", "-jar", str(server),
               "--universe", str(universe), "--packs", str(packs),
               "--tests", "mcstore_validation:roundtrip", "--report", str(base / "junit.xml")]
    print(f"Running official 26.3 GameTest; log: {log}", flush=True)
    with log.open("w", encoding="utf-8") as stream:
        process = subprocess.run(command, cwd=server.parent, stdout=stream, stderr=subprocess.STDOUT, timeout=300)
    text = log.read_text(encoding="utf-8", errors="replace")
    print("\n".join(line for line in text.splitlines() if not line.rstrip().endswith("[ ]"))[-12000:], flush=True)
    if process.returncode or "Failed to load function" in text or "Failed to parse" in text:
        raise RuntimeError(f"官方引擎验证失败，请查看 {log}")
    world = universe / "gametestworld"
    stores = [store for store in find_stores(world) if store.store_id == store_id]
    if len(stores) != 1 or not stores[0].complete:
        raise RuntimeError(f"未找到已完成的定位标记：{stores}")
    result = recover(world, stores[0], base / "restored", lambda line: print(line) if "校验通过" in line else None)
    if result.read_bytes() != raw:
        raise AssertionError("实际引擎往返数据不一致")
    actual_probe = WorldReader(world, STATE_PALETTE_ID).read_tile((400, 65, -2))
    if actual_probe != probe:
        raise AssertionError("512 状态经过相邻更新/水流/保存后发生变化")
    if set(unpack_symbols(actual_probe, STATE_PALETTE_ID)) != set(range(512)):
        raise AssertionError("未验证全部 512 个状态")
    regions = RegionReader(overworld_directory(world) / "region")
    wet = 0
    for cx, cz in ((25, -1), (25, 0)):
        for section in regions.chunk(cx, cz)["sections"]:
            wet += sum(isinstance(entry, dict) and entry.get("properties", {}).get("waterlogged") == "true"
                       for entry in section.get("block_states", {}).get("palette", []))
    if not wet:
        raise AssertionError("水浸属性验证没有生效")
    report = {"minecraft": "26.3", "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest(),
              "origin": stores[0].origin, "sections": pack.info["sections"],
              "format_version": pack.info["version"], "paged": args.paged,
              "palette_states": len(STATES512), "bits_per_block": pack.info["bits_per_block"],
              "waterlogged_palette_entries": wet,
              "all_512_states_after_updates": True, "restored": str(result), "passed": True}
    (base / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
