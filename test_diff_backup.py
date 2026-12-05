#!/usr/bin/env python3
"""Offline self-tests for diff-backup.py. No network, no real upload:
--dry-run and a local `cp` upload command stand in for a backend."""
import importlib.util
import json
import os
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location("diff_backup",
                                              HERE / "diff-backup.py")
db = importlib.util.module_from_spec(spec)
spec.loader.exec_module(db)

FAILURES = []


def check(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond:
        FAILURES.append(name)


def run_cli(*argv):
    return subprocess.run(
        [sys.executable, str(HERE / "diff-backup.py"), *argv],
        capture_output=True, text=True)


def main():
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "src"
        (src / "sub").mkdir(parents=True)
        (src / "a.txt").write_text("alpha")
        (src / "sub" / "b.txt").write_text("beta")
        (src / ".env").write_text("EXAMPLE_ONLY=1")
        (src / "__pycache__").mkdir()
        (src / "__pycache__" / "junk.pyc").write_text("x")
        state = Path(td) / "manifest.json"
        dest = Path(td) / "dest"
        dest.mkdir()

        # 1. Dry run reports both real files, excludes .env and __pycache__,
        #    and writes no manifest.
        r = run_cli("--source", str(src), "--state", str(state), "--dry-run")
        check("dry-run exit 0", r.returncode == 0)
        check("dry-run sees a.txt", "a.txt" in r.stdout)
        check("dry-run sees sub/b.txt", "sub/b.txt" in r.stdout)
        check("dry-run excludes .env", ".env" not in r.stdout)
        check("dry-run excludes __pycache__", "junk.pyc" not in r.stdout)
        check("dry-run writes no manifest", not state.exists())

        # 2. Real run with a cp "upload": archive lands at target, manifest
        #    records both files.
        r = run_cli("--source", str(src), "--state", str(state),
                    "--target", str(dest), "--upload-cmd", "cp {archive} {target}")
        check("upload exit 0", r.returncode == 0)
        archives = list(dest.glob("diff-*.tar.gz"))
        check("one archive uploaded", len(archives) == 1)
        if archives:
            with tarfile.open(archives[0]) as tar:
                names = sorted(tar.getnames())
            check("archive holds exactly the 2 files",
                  names == ["a.txt", "sub/b.txt"])
        man = json.loads(state.read_text())
        check("manifest has both files",
              sorted(man["files"]) == ["a.txt", "sub/b.txt"])

        # 3. Second run: nothing changed -> skipped, no new archive.
        r = run_cli("--source", str(src), "--state", str(state),
                    "--target", str(dest), "--upload-cmd", "cp {archive} {target}")
        check("no-change exit 0", r.returncode == 0)
        check("no-change reported", "No changes" in r.stdout)
        check("still one archive", len(list(dest.glob("diff-*.tar.gz"))) == 1)

        # 4. Modify one file -> only that file is in the next archive.
        (src / "a.txt").write_text("alpha v2")
        r = run_cli("--source", str(src), "--state", str(state),
                    "--target", str(dest), "--upload-cmd", "cp {archive} {target}")
        check("change run exit 0", r.returncode == 0)
        archives = sorted(dest.glob("diff-*.tar.gz"))
        check("second archive uploaded", len(archives) == 2)
        if len(archives) == 2:
            with tarfile.open(archives[-1]) as tar:
                names = tar.getnames()
            check("diff archive holds only a.txt", names == ["a.txt"])

        # 5. --full re-archives everything.
        r = run_cli("--source", str(src), "--state", str(state),
                    "--target", str(dest), "--upload-cmd", "cp {archive} {target}",
                    "--full")
        check("full exit 0", r.returncode == 0)
        man = json.loads(state.read_text())
        check("full stamps last_full", bool(man.get("last_full")))

        # 6. No target and not dry-run -> clear error, exit 2.
        (src / "a.txt").write_text("alpha v3")
        env = dict(os.environ)
        env.pop("BACKUP_TARGET", None)
        r = subprocess.run(
            [sys.executable, str(HERE / "diff-backup.py"),
             "--source", str(src), "--state", str(state)],
            capture_output=True, text=True, env=env)
        check("missing target exits 2", r.returncode == 2)

    print()
    if FAILURES:
        print(f"{len(FAILURES)} FAILURE(S): {FAILURES}")
        return 1
    print("ALL TESTS PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
