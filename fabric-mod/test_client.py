"""Launch the installed Fabric client with dummy offline profile in an isolated test copy."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import uuid
import random
import argparse

from build import resolve_version, fabric_api_jar

ROOT = Path(__file__).resolve().parent


def main() -> None:
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reuse",type=Path,help="reopen one existing isolated .build test directory")
    parser.add_argument("--minecraft",type=Path,default=Path(os.environ.get("APPDATA",str(Path.home()))) / ".minecraft")
    parser.add_argument("--version",required=True,help="安装的 Fabric26.3 版本目录名")
    args=parser.parse_args()
    minecraft = args.minecraft
    version = minecraft / "versions" / args.version
    metadata, _ = resolve_version(minecraft, args.version)
    if args.reuse:
        base=args.reuse.resolve()
        if not base.is_dir() or not base.is_relative_to((ROOT / ".build").resolve()) or not (base / "saves/MCStoreTest/level.dat").is_file():
            raise ValueError("只能重开构建目录内的独立测试世界")
        import sys
        sys.path.insert(0,str(ROOT.parent))
        from mcstore.world import assert_world_closed
        assert_world_closed(base / "saves/MCStoreTest")
    else:
        base = ROOT / ".build" / ("client-" + uuid.uuid4().hex[:10])
        base.mkdir()
    (ROOT / ".build/client.txt").write_text(str(base), encoding="utf-8")
    (base / "mods").mkdir(exist_ok=True)
    for source in [ROOT / "dist/mcstore-fabric-0.3.0+mc26.3.jar", fabric_api_jar(minecraft,args.version)]:
        shutil.copy2(source, base / "mods" / source.name)
    if not args.reuse:
        passed = sorted(ROOT.glob(".build/engine-*/engine-passed.txt"), key=lambda path: path.stat().st_mtime)[-1].parent
        shutil.copytree(passed / "universe/gametestworld", base / "saves/MCStoreTest", ignore=shutil.ignore_patterns("datapacks", "session.lock"))
        (base / "options.txt").write_text("lang:zh_cn\nguiScale:2\nmaxFps:60\nrenderDistance:4\nsimulationDistance:4\n", encoding="utf-8")
    (base / "exports-custom").mkdir(exist_ok=True)
    benchmark=ROOT / ".build/perf-14MiB.bin"
    if not benchmark.exists():
        benchmark.write_bytes(random.Random(20261128).randbytes(14*1024*1024))
    cp = (ROOT / ".build/classpath.txt").read_text(encoding="utf-8").strip().split(os.pathsep)
    cp = os.pathsep.join(path for path in cp if str(ROOT / ".build/deps") not in path)
    natives = version / (args.version+"-natives")
    arguments = ["-Xmx3G", "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "--enable-native-access=ALL-UNNAMED",
                 "--add-exports", "java.base/jdk.internal.misc=ALL-UNNAMED"]
    if (natives / "lwjgl").is_dir():
        arguments += [f"-Dorg.lwjgl.librarypath={natives / 'lwjgl'}",f"-Djna.tmpdir={natives / 'jna'}"]
    arguments += ["-cp", cp, metadata["mainClass"], "--username", "MCStoreTest",
                 "--uuid", "00000000000000000000000000001234", "--accessToken", "0", "--version", "26.3",
                 "--versionType", "MCStoreTest", "--gameDir", str(base), "--assetsDir", str(minecraft / "assets"),
                 "--assetIndex", metadata["assetIndex"]["id"], "--width", "1100", "--height", "760",
                 "--quickPlaySingleplayer", "MCStoreTest"]
    java = Path((ROOT / ".build/java.txt").read_text(encoding="utf-8").strip())
    if java.with_name("javaw.exe").exists():
        java=java.with_name("javaw.exe")
    # The Windows launcher reads @argfiles in the native code page; direct Unicode
    # arguments avoid corrupting non-ASCII paths. Report the OS length limit early.
    if os.name == "nt" and len(subprocess.list2cmdline([str(java), *arguments])) >= 32000:
        raise ValueError("测试启动命令过长，请将仓库或游戏安装移到较短的路径")
    with (base / "client.log").open("w", encoding="utf-8") as stream:
        process = subprocess.Popen([str(java), *arguments], cwd=base, stdout=stream, stderr=subprocess.STDOUT)
    print(json.dumps({"test_directory": str(base), "pid": process.pid}, ensure_ascii=False),flush=True)
    print("Client exit:", process.wait(), flush=True)


if __name__ == "__main__":
    main()
