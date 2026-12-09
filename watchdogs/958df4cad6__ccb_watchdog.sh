#!/bin/bash
# CCB Workbench Process Guardian

UI_SCRIPT="/storage/emulated/0/RootBase/modules/ccb_workbench_v1/core/ui_engine.py"

if ! pgrep -f "ui_engine.py" > /dev/null; then
    echo "[Watchdog] Restarting UI Engine..."
    python3 "$UI_SCRIPT" > /dev/null 2>&1 &
else
    echo "[Watchdog] UI Engine is running."
fi

# Run pulse check
python3 /storage/emulated/0/RootBase/modules/ccb_workbench_v1/core/telemetry.py > /dev/null
