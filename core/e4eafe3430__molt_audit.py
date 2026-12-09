#!/usr/bin/env python3
import hashlib
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

SEARCH_ROOTS = [
    Path("/data/data/com.termux/files/home"),
    Path("/storage/emulated/0/Bleak Narratives"),
    Path("/storage/emulated/0/Chrono Scouts"),
    Path("/storage/emulated/0/Projects"),
    Path("/storage/emulated/0/RECOVERY_ZONE"),
]

STAGING_DIR = Path("/storage/emulated/0/RECOVERY_ZONE/molt_staging")
LOG_FILE = Path("/data/data/com.termux/files/home/.zeroclaw/workspace/audit_findings.log")

EXCLUDE_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".cache", "molt_staging"}
KEYWORDS = ("molt", "watchdog", "recursive")

def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()

def main():
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    seen_hashes = {}
    duplicates = []
    staged_new = []

    # Index any already-staged files first
    for existing in STAGING_DIR.glob("*"):
        if existing.is_file():
            seen_hashes[sha256_file(existing)] = str(existing)

    for root in SEARCH_ROOTS:
        if not root.exists():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in EXCLUDE_DIRS]
            for fname in filenames:
                low = fname.lower()
                if not any(k in low for k in KEYWORDS):
                    continue
                if not low.endswith((".py", ".sh", ".md", ".json", ".toml", ".sql")):
                    continue
                src = Path(dirpath) / fname
                try:
                    digest = sha256_file(src)
                except OSError:
                    continue

                if digest in seen_hashes:
                    duplicates.append((str(src), seen_hashes[digest]))
                else:
                    dest_name = f"{digest[:10]}__{src.name}"
                    dest = STAGING_DIR / dest_name
                    shutil.copy2(src, dest)
                    seen_hashes[digest] = str(dest)
                    staged_new.append((str(src), str(dest)))

    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    lines = [
        f"\n=== MOLT AUDIT {ts} ===",
        f"Unique staged files total: {len(seen_hashes)}",
        f"Newly staged this run:     {len(staged_new)}",
        f"Exact duplicates skipped:  {len(duplicates)}",
    ]
    for src, dest in staged_new:
        lines.append(f"  [NEW] {src} -> {dest}")

    with LOG_FILE.open("a", encoding="utf-8") as log:
        log.write("\n".join(lines) + "\n")

    print("\n".join(lines))

if __name__ == "__main__":
    main()
