#!/usr/bin/env python3
"""Verify pinned third-party data against the checked-in SHA-256 manifest."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_MANIFEST = REPOSITORY_ROOT / "data/shortcuts-playground-v1.2.1/manifest.json"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Verify vendored Shortcuts data")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        payload = json.loads(args.manifest.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"error: cannot read manifest: {exc}", file=sys.stderr)
        return 1
    failures = []
    for entry in payload.get("files", []):
        relative = entry.get("path")
        expected_hash = entry.get("sha256")
        expected_bytes = entry.get("bytes")
        if not isinstance(relative, str) or not isinstance(expected_hash, str):
            failures.append(f"invalid manifest entry: {entry!r}")
            continue
        path = REPOSITORY_ROOT / relative
        if not path.is_file():
            failures.append(f"missing: {relative}")
            continue
        actual_bytes = path.stat().st_size
        if isinstance(expected_bytes, int) and actual_bytes != expected_bytes:
            failures.append(
                f"size mismatch: {relative}: {actual_bytes} != {expected_bytes}"
            )
        actual_hash = sha256(path)
        if actual_hash != expected_hash:
            failures.append(
                f"sha256 mismatch: {relative}: {actual_hash} != {expected_hash}"
            )
    if failures:
        for failure in failures:
            print(f"error: {failure}", file=sys.stderr)
        return 1
    print(
        f"Verified {len(payload.get('files', []))} vendored files from "
        f"{payload.get('upstream', {}).get('tag', 'unknown tag')}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
