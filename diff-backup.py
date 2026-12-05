#!/usr/bin/env python3
"""
Diff-Based State Backup — back up only the files that changed.

Hashes every file in a source tree into a JSON manifest, diffs against the
last manifest, packs just the changed files into a timestamped tar.gz, and
uploads it with a configurable command. A --full run archives everything.

Config (CLI flags win over env vars):
  --source DIR        tree to back up        (env SOURCE_DIR, default: cwd)
  --state FILE        manifest path          (env STATE_FILE,
                        default: <source>/.diff-backup-manifest.json)
  --target URL        upload destination     (env BACKUP_TARGET, required
                        unless --dry-run)
  --upload-cmd TPL    upload command template (env UPLOAD_CMD,
                        default: "uplink cp {archive} {target}")
  --exclude GLOB      extra exclude glob (repeatable)
  --max-size MB       skip files larger than this (default 50)
  --full              archive every file, not just changes
  --dry-run           report the changed set; build/upload nothing

The upload command is split with shlex and run without a shell; {archive}
and {target} are substituted as single arguments. Any backend that takes a
file and a destination works: uplink (Storj), rclone, aws s3 cp, scp, ...

Honest scope: this tracks *changes*. It is not a retention or versioning
policy — what you keep, and for how long, is up to your target's lifecycle
rules or your own cleanup.
"""
import argparse
import fnmatch
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_EXCLUDES = [
    "venv/*", "*/venv/*", "__pycache__/*", "*/__pycache__/*",
    ".git/*", "node_modules/*", "*/node_modules/*",
    ".env", "*/.env",  # never back up live credential files by default
]
DEFAULT_UPLOAD_CMD = "uplink cp {archive} {target}"


def file_hash(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def load_manifest(state_file):
    if os.path.exists(state_file):
        with open(state_file) as f:
            return json.load(f)
    return {"files": {}, "last_full": None}


def save_manifest(state_file, manifest):
    os.makedirs(os.path.dirname(os.path.abspath(state_file)), exist_ok=True)
    with open(state_file, "w") as f:
        json.dump(manifest, f, indent=1, sort_keys=True)


def iter_source_files(source, excludes, max_bytes, state_file):
    source = Path(source)
    state_abs = os.path.abspath(state_file)
    for path in sorted(source.rglob("*")):
        if not path.is_file():
            continue
        if os.path.abspath(path) == state_abs:
            continue  # the manifest itself is not backup content
        rel = path.relative_to(source).as_posix()
        if any(fnmatch.fnmatch(rel, pat) for pat in excludes):
            continue
        try:
            if path.stat().st_size > max_bytes:
                continue
        except OSError:
            continue
        yield path, rel


def plan_changes(source, manifest, files, full):
    changed, unchanged = [], []
    new_hashes = {}
    for path, rel in files:
        digest = file_hash(path)
        new_hashes[rel] = digest
        if full or manifest["files"].get(rel) != digest:
            changed.append((path, rel))
        else:
            unchanged.append(rel)
    return changed, unchanged, new_hashes


def build_archive(source, changed):
    fd, tmp = tempfile.mkstemp(suffix=".tar.gz")
    os.close(fd)
    with tarfile.open(tmp, "w:gz") as tar:
        for path, rel in changed:
            tar.add(path, arcname=rel)
    return tmp


def run_upload(upload_cmd, archive, target):
    argv = [part.replace("{archive}", archive).replace("{target}", target)
            for part in shlex.split(upload_cmd)]
    if not any(archive in part for part in argv):
        argv += [archive, target]
    return subprocess.run(argv, capture_output=True, text=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Diff-based state backup")
    ap.add_argument("--source", default=os.environ.get("SOURCE_DIR", "."))
    ap.add_argument("--state", default=os.environ.get("STATE_FILE"))
    ap.add_argument("--target", default=os.environ.get("BACKUP_TARGET"))
    ap.add_argument("--upload-cmd", default=os.environ.get(
        "UPLOAD_CMD", DEFAULT_UPLOAD_CMD))
    ap.add_argument("--exclude", action="append", default=[])
    ap.add_argument("--max-size", type=float, default=50.0,
                    help="skip files larger than this many MB (default 50)")
    ap.add_argument("--full", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    source = os.path.abspath(args.source)
    state_file = args.state or os.path.join(source, ".diff-backup-manifest.json")
    excludes = DEFAULT_EXCLUDES + args.exclude
    max_bytes = int(args.max_size * 1_000_000)

    manifest = load_manifest(state_file)
    files = list(iter_source_files(source, excludes, max_bytes, state_file))
    changed, unchanged, new_hashes = plan_changes(
        source, manifest, files, args.full)

    print(f"Files: {len(files)} total | {len(changed)} changed | "
          f"{len(unchanged)} unchanged")

    if not changed:
        print("No changes - backup skipped")
        return 0

    if args.dry_run:
        for _, rel in changed:
            print(f"  would back up: {rel}")
        print("Dry run - nothing archived or uploaded, manifest untouched")
        return 0

    if not args.target:
        print("ERROR: no upload target. Set BACKUP_TARGET or pass --target "
              "(or use --dry-run).", file=sys.stderr)
        return 2

    tmp = build_archive(source, changed)
    try:
        size_mb = os.path.getsize(tmp) / 1e6
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")[:21]
        target = args.target.rstrip("/") + f"/diff-{timestamp}.tar.gz"
        print(f"Diff archive: {size_mb:.2f} MB ({len(changed)} files)")
        r = run_upload(args.upload_cmd, tmp, target)
        if r.returncode != 0:
            print(f"Upload failed: {(r.stderr or r.stdout)[:300]}",
                  file=sys.stderr)
            return 1
        print(f"Uploaded: {target}")
    finally:
        os.remove(tmp)

    manifest["files"] = new_hashes
    if args.full:
        manifest["last_full"] = datetime.now(timezone.utc).strftime(
            "%Y%m%d-%H%M%S")
    save_manifest(state_file, manifest)
    return 0


if __name__ == "__main__":
    sys.exit(main())
