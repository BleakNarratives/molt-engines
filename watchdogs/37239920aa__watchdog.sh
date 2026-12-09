#!/bin/bash
# core/watchdog.sh
# GRIMOIRE Watchdog — Precognitive monitoring of critical files

ROOT_DIR="/storage/ED7B-AD5A/root_2026"
LOG_FILE="$ROOT_DIR/grimoire.log"
RESTORE_SPELL="$HOME/GRIMOIRE/spells/restore_home.sh"

echo "[GRIMOIRE WATCHDOG] Starting inotify service on $HOME..." | tee -a "$LOG_FILE"

# Monitor $HOME for deletions or moves of critical files
inotifywait -m -r -e delete,move "$HOME" 2>/dev/null | while read path action file; do
  echo "[GRIMOIRE WATCHDOG] $action detected: $path$file" >> "$LOG_FILE"
  
  # Trigger restoration if critical files are tampered with
  case "$file" in
    ".bashrc"|".env"|"GRIMOIRE"|"storage")
      echo "[GRIMOIRE WATCHDOG] CRITICAL FILE TAMPERED: $file. Triggering restoration spell..." | tee -a "$LOG_FILE"
      bash "$RESTORE_SPELL"
      ;;
  esac
done
