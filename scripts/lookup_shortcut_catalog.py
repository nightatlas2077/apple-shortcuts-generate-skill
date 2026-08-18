#!/usr/bin/env python3
"""Read-only lookup for pinned Shortcuts action and OS 27 trigger metadata."""

from __future__ import annotations

import argparse
import json
import sys

from shortcut_catalog import CatalogError, ShortcutCatalog, Target


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Look up bundled Shortcut metadata")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--identifier", help="Exact action or trigger identifier")
    group.add_argument("--query", help="Case-insensitive identifier/name search")
    parser.add_argument("--target-platform", choices=("ios", "macos"))
    parser.add_argument("--target-os-major", type=int, choices=(26, 27))
    parser.add_argument("--json", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        target = Target.parse(args.target_platform, args.target_os_major)
        catalog = ShortcutCatalog()
        query = args.identifier or args.query
        results = catalog.search(query, target)
        if args.identifier:
            results = [
                result
                for result in results
                if result.get("identifier") == args.identifier
            ]
    except CatalogError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    payload = {
        "query": query,
        "target": {"platform": target.platform, "os_major": target.os_major},
        "count": len(results),
        "results": results,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    elif not results:
        print("No bundled action or trigger matched.")
    else:
        for result in results:
            print(
                f"{result['kind']}: {result['identifier']}\n"
                f"  status: {result['status']}\n"
                f"  evidence: {result['evidence']}\n"
                f"  name: {result.get('display_name') or '-'}"
            )
    return 0 if results else 1


if __name__ == "__main__":
    raise SystemExit(main())
