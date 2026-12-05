# diff-state-backup

Incremental backup that only uploads what changed: hash every file in a
tree into a JSON manifest, diff against the last manifest, and upload just
the changed set — instead of re-syncing the whole workspace on every run.

Born from a real failure: a full workspace wipe, recovered from backups
that turned out to be heavy full syncs run too rarely because each one
re-uploaded everything. A backup cheap enough to run constantly beats a
perfect one you avoid running.

## How it works

1. Walk the source tree (skipping `.git`, `node_modules`, `__pycache__`,
   venvs, files over `--max-size`, and `.env` files — see Limits).
2. SHA-256 each file; compare with the manifest from the last run.
3. Pack the changed files (paths preserved) into one timestamped
   `diff-<UTC>.tar.gz`.
4. Upload it with a configurable command, then — only on success — write
   the new manifest. A failed upload leaves the old manifest in place, so
   the next run re-sends the same changes.

## Quick start

```bash
# See what would be backed up, touch nothing:
python3 diff-backup.py --source ~/workspace --dry-run

# Storj via uplink (the original setup):
BACKUP_TARGET="sj://your-bucket/workspace-diffs" \
  python3 diff-backup.py --source ~/workspace

# Any S3 target via rclone:
BACKUP_TARGET="remote:bucket/diffs" UPLOAD_CMD="rclone copyto {archive} {target}" \
  python3 diff-backup.py --source ~/workspace

# Full archive of everything (also stamps last_full in the manifest):
python3 diff-backup.py --source ~/workspace --full

python3 test_diff_backup.py   # offline self-tests
```

Config is flags first, env vars second: `--source`/`SOURCE_DIR`,
`--state`/`STATE_FILE` (default `<source>/.diff-backup-manifest.json`),
`--target`/`BACKUP_TARGET`, `--upload-cmd`/`UPLOAD_CMD`
(default `uplink cp {archive} {target}`). The upload command is split with
shlex and executed **without a shell**; `{archive}` and `{target}` are
substituted as single arguments. Extra excludes: repeat `--exclude GLOB`.

The manifest is a plain JSON map of relative path → SHA-256, plus a
`last_full` timestamp — see `manifest.example.json`. It lives outside the
uploaded archive and is never itself backed up.

## Limits

- **Changes, not retention.** This tool decides *what* to upload, not how
  long to keep it. Versioning/retention is your storage backend's job
  (lifecycle rules) or yours.
- **`.env` files are excluded by default** — live credential files don't
  belong in a diff archive. Override with an explicit `--exclude` set only
  if you understand what you're doing; there is no flag to include them,
  deliberately.
- **Hash truncation is gone.** An earlier version of this tool compared
  16-hex-char hash prefixes; this one compares full SHA-256 digests.
- **Deletes are not propagated.** A file removed locally simply stops
  appearing in new diffs; old archives still contain it. Restores are
  "extract the newest archive containing the path", newest first.
- Stdlib-only Python 3.10+. The upload backend (uplink/rclone/…) is yours
  to install and authenticate.

## License

MIT — see `LICENSE`.
