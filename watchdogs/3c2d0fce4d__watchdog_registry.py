"""
[DNA_TAG]
ORIGIN: Moto4_A9
PILLAR: valet_concierge
PATH: watchdog_registry.py
LAST_SYNC: 2026-08-02T01:12:54Z
[/DNA_TAG]
"""
#!/usr/bin/env python3
import time
import os
import hashlib
import logging

# --- Configuration ---
REGISTRY_PATH = "/data/data/com.termux/files/home/RootBase/model_registry.json"
AUDIT_PATH = "/data/data/com.termux/files/home/RootBase/WHO_DID_WHAT.md"
POLL_INTERVAL = 5.0 # seconds

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

def get_file_hash(filepath):
    """Calculates SHA256 hash of the file."""
    hasher = hashlib.sha256()
    with open(filepath, 'rb') as f:
        buf = f.read()
        hasher.update(buf)
    return hasher.hexdigest()

def update_audit_log(change_details):
    """Appends a new entry to the audit log."""
    timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
    entry = f"| {timestamp} | System | Updated | model_registry.json | {change_details} |\n"
    with open(AUDIT_PATH, 'a') as f:
        f.write(entry)
    logger.info(f"Audit log updated: {change_details}")

def run_watchdog():
    logger.info(f"Watchdog initialized. Monitoring {REGISTRY_PATH}")
    last_hash = get_file_hash(REGISTRY_PATH)
    
    while True:
        try:
            current_hash = get_file_hash(REGISTRY_PATH)
            if current_hash != last_hash:
                update_audit_log("Configuration Modified")
                last_hash = current_hash
        except Exception as e:
            logger.error(f"Watchdog error: {e}")
        
        time.sleep(POLL_INTERVAL)

if __name__ == "__main__":
    run_watchdog()
