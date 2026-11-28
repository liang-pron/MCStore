"""Build against the exact, unobfuscated Minecraft 26.3 installation (Java 25)."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parent


def resolve_version(minecraft: Path, name: str, parents: tuple[str, ...] = ()) -> tuple[dict, Path]:
    """Resolve standard inherited Fabric profiles and flattened isolated-launcher profiles."""
    if not name or name in (".", "..") or "/" in name or "\\" in name or ":" in name:
        raise ValueError("版本名必须是 versions 下的目录名")
    if name in parents or len(parents) >= 8:
        raise ValueError("版本继承存在循环或层级过深")
    folder = minecraft / "versions" / name
    child = json.loads((folder / (name + ".json")).read_text(encoding="utf-8"))
    metadata, inherited_jar = {}, None
    if child.get("inheritsFrom"):
        metadata, inherited_jar = resolve_version(minecraft, child["inheritsFrom"], (*parents, name))
    libraries = {}
    for library in [*metadata.get("libraries", []), *child.get("libraries", [])]:
        parts = library["name"].split(":")
        libraries[(parts[0], parts[1], *parts[3:])] = library
    metadata = {**metadata, **child, "libraries": list(libraries.values())}
    jar_name = child.get("jar", name)
    if not isinstance(jar_name, str) or jar_name in ("", ".", "..") or any(char in jar_name for char in "/\\:"):
        raise ValueError("游戏 JAR 版本引用非法")
    jar = minecraft / "versions" / jar_name / (jar_name + ".jar")
    if not jar.is_file():
        if inherited_jar is None:
            raise FileNotFoundError(f"找不到游戏 JAR：{jar}")
        jar = inherited_jar
    return metadata, jar


def fabric_api_jar(minecraft: Path, name: str) -> Path:
    """Isolated profiles take precedence; standard installs keep mods at the game root."""
    for folder in (minecraft / "versions" / name / "mods", minecraft / "mods"):
        matches = sorted(folder.glob("fabric-api-*26.3*.jar"))
        if matches:
            if len(matches) != 1:
                raise ValueError(f"需要且只能有一份面向26.3的 Fabric API：{folder}")
            return matches[0]
    raise FileNotFoundError("请先在游戏根目录或隔离版本的 mods 中安装面向26.3的 Fabric API")


def java_args(path: Path, values: list[str]) -> None:
    path.write_text("\n".join('"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"' for value in values), encoding="utf-8")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minecraft", type=Path, default=Path(os.environ.get("APPDATA", str(Path.home()))) / ".minecraft")
    parser.add_argument("--version", required=True, help="安装的 Fabric26.3 版本目录名")
    parser.add_argument("--java", type=Path, default=Path(os.environ.get("APPDATA", "")) / ".minecraft/runtime/java-runtime-epsilon/bin/java.exe")
    parser.add_argument("--test", action="store_true")
    args = parser.parse_args()
    metadata, game_jar = resolve_version(args.minecraft, args.version)
    if metadata.get("javaVersion", {}).get("majorVersion") != 25:
        raise ValueError("需要 Minecraft 26.3 / Java 25 安装")
    build = ROOT / ".build"
    dependencies = build / "deps"
    dependencies.mkdir(parents=True, exist_ok=True)
    jars = [game_jar]
    for library in metadata["libraries"]:
        relative = library.get("downloads", {}).get("artifact", {}).get("path")
        if not relative:
            group, artifact, release, *classifier = library["name"].split(":")
            suffix = "-" + classifier[0] if classifier else ""
            relative = f"{group.replace('.', '/')}/{artifact}/{release}/{artifact}-{release}{suffix}.jar"
        path = args.minecraft / "libraries" / relative
        if path.is_file():  # Other platforms' native libraries are not needed.
            jars.append(path)
    with zipfile.ZipFile(fabric_api_jar(args.minecraft, args.version)) as archive:
        for name in archive.namelist():
            if name.startswith("META-INF/jars/") and name.endswith(".jar"):
                path = dependencies / Path(name).name
                path.write_bytes(archive.read(name))
                jars.append(path)
    cp = os.pathsep.join(str(path.resolve()) for path in jars)
    (build / "classpath.txt").write_text(cp, encoding="utf-8")
    classes = build / ("classes-" + uuid.uuid4().hex[:8])
    classes.mkdir()
    sources = sorted((ROOT / "src/main/java").rglob("*.java"))
    if not sources:
        raise ValueError("没有 Java 源文件")
    arguments = build / "compile.args"
    java_args(arguments, ["-encoding", "UTF-8", "--release", "25", "-classpath", cp, "-d", str(classes), *map(str, sources)])
    java_command = [str(args.java), "-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8", "-Dstderr.encoding=UTF-8"]
    (build / "java.txt").write_text(str(args.java.resolve()), encoding="utf-8")
    subprocess.run([*java_command, "-m", "jdk.compiler/com.sun.tools.javac.Main", "@" + str(arguments)], check=True)
    (build / "classes.txt").write_text(str(classes), encoding="utf-8")
    sys.path.insert(0, str(PROJECT))
    from mcstore.palette import BLOCKS, STATES512
    resources = {"mcstore/palette512.json": json.dumps([{"block": name, "properties": dict(props)} for name, props in STATES512]),
                 "mcstore/palette256.json": json.dumps(BLOCKS)}
    for name, data in resources.items():
        target = classes / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(data, encoding="utf-8")
    for path in (ROOT / "src/main/resources").rglob("*"):
        if path.is_file():
            target = classes / path.relative_to(ROOT / "src/main/resources")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(path.read_bytes())
    if args.test:
        from mcstore.container import make_container, restore_container
        from mcstore.palette import PALETTE_ID, STATE_PALETTE_ID, PALETTE2048_ID, PALETTE1024_ID
        import random
        import struct

        fixture_raw = random.Random(2026).randbytes(24000)
        (build / "python-source.bin").write_bytes(fixture_raw)
        for protocol, palette in ((1, PALETTE_ID), (2, PALETTE_ID), (3, STATE_PALETTE_ID), (4, PALETTE2048_ID), (5, PALETTE1024_ID)):
            encoded, info = make_container(fixture_raw, f"Python兼容{protocol}.bin", f"00000000000{protocol}", palette_id=palette)
            if protocol == 1:
                info["version"] = 1
                header = json.dumps(info, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
                encoded = b"MCSTORE1" + struct.pack(">I", len(header)) + header + fixture_raw
            (build / f"python-v{protocol}.bin").write_bytes(encoded)
        test_sources = sorted((ROOT / "src/test/java").rglob("*.java"))
        java_args(arguments, ["-encoding", "UTF-8", "--release", "25", "-classpath", str(classes) + os.pathsep + cp,
                              "-d", str(classes), *map(str, test_sources)])
        subprocess.run([*java_command, "-m", "jdk.compiler/com.sun.tools.javac.Main", "@" + str(arguments)], check=True)
        subprocess.run([*java_command, "-ea", "-cp", str(classes) + os.pathsep + cp, "dev.mcstore.fabric.FormatTests", str(build)], check=True)
        _, restored = restore_container((build / "java-container.bin").read_bytes())
        if restored != (build / "java-source.bin").read_bytes():
            raise AssertionError("Python could not restore Java container")
    dist = ROOT / "dist"
    dist.mkdir(exist_ok=True)
    output = dist / "mcstore-fabric-0.3.0+mc26.3.jar"
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in classes.rglob("*"):
            if path.is_file() and "test" not in path.relative_to(classes).parts and not path.name.startswith("FormatTests"):
                archive.write(path, path.relative_to(classes).as_posix())
    print(f"Built: {output} ({output.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
