#!/bin/bash
# Restart the iMessage attachments watcher to refresh its FSEvents stream.
# Long-running watcher processes can miss filesystem events; restarting forces
# a fresh initial scan that catches any files added since last restart.
echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] Restarting attachments watcher..."
launchctl stop ai.instar.AttachmentsWatcher
sleep 2
launchctl start ai.instar.AttachmentsWatcher
echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] Watcher restarted."
