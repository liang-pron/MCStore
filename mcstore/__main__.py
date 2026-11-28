"""CLI: python -m mcstore [encode | scan | decode | gui]."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .datapack import create_pack
from .world import Store, find_stores, recover


def main() -> int:
    parser = argparse.ArgumentParser(description="MCStore · Java 26.3 方块文件存储")
    sub = parser.add_subparsers(dest="action")
    encode = sub.add_parser("encode", help="将文件编码为原版数据包")
    encode.add_argument("source", type=Path)
    encode.add_argument("--output", type=Path, default=Path("output"))
    encode.add_argument("--no-compress", action="store_true")
    scan = sub.add_parser("scan", help="扫描保存退出后的存档")
    scan.add_argument("world", type=Path)
    decode = sub.add_parser("decode", help="还原文件；默认自动选择唯一的完整文件")
    decode.add_argument("world", type=Path)
    decode.add_argument("--id", help="存储编号")
    decode.add_argument("--origin", nargs=3, type=int, metavar=("X", "Y", "Z"), help="手动起点；需同时提供 --id，可用于定位标记丢失时")
    decode.add_argument("--output", type=Path, default=Path("output/restored"))
    sub.add_parser("gui", help="打开中文窗口")
    args = parser.parse_args()
    try:
        if args.action in (None, "gui"):
            from .gui import main as gui_main
            gui_main()
        elif args.action == "encode":
            result = create_pack(args.source, args.output, compress=not args.no_compress)
            print(json.dumps(dict(result.info, datapack=str(result.path)), ensure_ascii=False, indent=2))
        elif args.action == "scan":
            print(json.dumps([{"id": store.store_id, "origin": store.origin, "complete": store.complete}
                              for store in find_stores(args.world)], ensure_ascii=False, indent=2))
        else:
            if args.origin:
                if not args.id:
                    raise ValueError("手动指定 --origin 时需要同时提供 --id")
                store = Store(args.id, tuple(args.origin))
            else:
                stores = [item for item in find_stores(args.world) if item.complete and (not args.id or item.store_id == args.id)]
                if len(stores) != 1:
                    raise ValueError(f"找到 {len(stores)} 个匹配文件，请先 scan，再使用 --id 和必要的 --origin 指定")
                store = stores[0]
            path = recover(args.world, store, args.output, lambda line: print(line, file=sys.stderr))
            print(f"SHA-256 校验通过：{path}")
    except (ValueError, OSError) as exc:
        print(f"操作未完成：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
