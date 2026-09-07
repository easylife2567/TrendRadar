#!/usr/bin/env python3
"""Create a consistent, credential-free TrendRadar backup staging tree."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import urllib.parse
from contextlib import closing
from pathlib import Path

import yaml

SENSITIVE = ("key", "secret", "password", "token", "webhook")


def scrub(value):
    if isinstance(value, dict):
        return {
            key: ("" if any(word in str(key).lower() for word in SENSITIVE) else scrub(item))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [scrub(item) for item in value]
    return value


def backup_database(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    uri = "file:" + urllib.parse.quote(str(source.resolve())) + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True, timeout=30)) as src:
        with closing(sqlite3.connect(target)) as dst:
            src.backup(dst)
            result = dst.execute("PRAGMA integrity_check").fetchone()
            if not result or result[0] != "ok":
                raise RuntimeError(f"integrity_check failed for {source.name}")
            dst.commit()


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--project-root", type=Path, required=True)
    parser.add_argument("--output-root", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()

    destination = args.destination.resolve()
    destination.mkdir(parents=True, exist_ok=True)
    output_target = destination / "output"

    for source in sorted(args.output_root.rglob("*.db")) if args.output_root.is_dir() else []:
        backup_database(source, output_target / source.relative_to(args.output_root))

    for name in ("html", "txt", "meta"):
        source = args.output_root / name
        if source.is_dir():
            shutil.copytree(source, output_target / name, dirs_exist_ok=True)

    config_target = destination / "config"
    config_target.mkdir(parents=True, exist_ok=True)
    for pattern in ("*.txt", "timeline*.yaml"):
        for source in (args.project_root / "config").glob(pattern):
            shutil.copy2(source, config_target / source.name)
    config_file = args.project_root / "config" / "config.yaml"
    if config_file.is_file():
        data = yaml.safe_load(config_file.read_text(encoding="utf-8")) or {}
        (config_target / "config.sanitized.yaml").write_text(
            yaml.safe_dump(scrub(data), allow_unicode=True, sort_keys=False), encoding="utf-8"
        )

    files = [path for path in destination.rglob("*") if path.is_file()]
    manifest = {
        "format": 1,
        "files": [
            {
                "path": str(path.relative_to(destination)),
                "size": path.stat().st_size,
                "sha256": sha256(path),
            }
            for path in sorted(files)
        ],
    }
    (destination / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
