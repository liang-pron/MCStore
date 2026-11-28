"""Verify production Java jobs in a new official Minecraft26.3 GameTest world."""
from __future__ import annotations

import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.path.insert(0, str(PROJECT))
    from mcstore import nbt
    from mcstore.world import find_stores, recover, open_store

    base = ROOT / ".build" / ("engine-" + uuid.uuid4().hex[:10])
    base.mkdir()
    universe = base / "universe"
    if universe.exists() or not universe.resolve().is_relative_to(base.resolve()):
        raise ValueError("测试世界必须是构建目录内的新路径")
    pack = base / "packs" / "mcstore_test"

    def put(name: str, content: str | bytes) -> None:
        target = pack / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)

    put("pack.mcmeta", json.dumps({"pack": {"description": "MCStore mod engine test", "min_format": [121, 0], "max_format": [121, 0]}}))
    put("data/mcstore/test_instance/roundtrip.json", json.dumps({
        "type": "minecraft:function", "function": "mcstore:roundtrip", "environment": "minecraft:default",
        "structure": "mcstore:empty", "max_ticks": 200000, "setup_ticks": 0,
    }))
    empty = {"DataVersion": nbt.integer(5023), "size": nbt.list_of(3, [1, 1, 1]),
             "palette": nbt.list_of(10, [{"id": nbt.string("minecraft:air")}]),
             "blocks": nbt.list_of(10, [{"state": nbt.integer(0), "pos": nbt.list_of(3, [0, 0, 0])}]),
             "entities": nbt.list_of(10, [])}
    put("data/mcstore/structure/empty.nbt", gzip.compress(nbt.dumps(empty), mtime=0))
    classes = (ROOT / ".build/classes.txt").read_text(encoding="utf-8").strip()
    dependencies = (ROOT / ".build/classpath.txt").read_text(encoding="utf-8").strip()
    cp = classes + os.pathsep + dependencies
    java = Path((ROOT / ".build/java.txt").read_text(encoding="utf-8").strip())
    command = [str(java), "-Xmx1G", "-Djava.awt.headless=true", "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8",
               f"-Dmcstore.testdir={base}", "-cp", cp, "dev.mcstore.fabric.test.EngineMain",
               "--universe", str(universe), "--packs", str(base / "packs"), "--tests", "mcstore:roundtrip",
               "--report", str(base / "junit.xml")]
    print(f"Official GameTest log: {base / 'engine.log'}", flush=True)
    with (base / "engine.log").open("w", encoding="utf-8") as stream:
        result = subprocess.run(command, cwd=base, stdout=stream, stderr=subprocess.STDOUT, timeout=180)
    log = (base / "engine.log").read_text(encoding="utf-8", errors="replace")
    print("\n".join(line for line in log.splitlines() if not line.rstrip().endswith("[ ]"))[-9000:])
    if result.returncode or not (base / "engine-passed.txt").exists():
        raise RuntimeError(f"GameTest失败，查看 {base / 'engine.log'}")
    world = universe / "gametestworld"
    stores = [store for store in find_stores(world) if store.complete]
    if len(stores) != 5:
        raise AssertionError(f"expected five complete world markers, got {stores}")
    for store in stores:
        _,_,header=open_store(world,store)
        output = recover(world, store, base / "python-exports")
        source=base / "source.bin" if header["version"]==5 else base.parent / "python-source.bin"
        if output.read_bytes() != source.read_bytes():
            raise AssertionError("Java实际存档经Python解码数据不一致")
    print("PASS: actual v1/v2/v3/v4/v5 Java world jobs,entity-free new storage,and independent Python region-file decode")


if __name__ == "__main__":
    main()
