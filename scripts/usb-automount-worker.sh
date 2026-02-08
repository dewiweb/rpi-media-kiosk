#!/bin/bash
# USB Automount Worker - called via systemd-run from usb-automount.sh
# Runs outside udev sandbox so mount/curl work properly

LOG_FILE="/var/log/media-player.log"
USB_MOUNT="/media/usb"
DEVICE="/dev/$1"
API_BASE="http://localhost:8080"

log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') [USB-WORKER] $1" >> "$LOG_FILE"
}

log "Worker started for $DEVICE"

mkdir -p "$USB_MOUNT"

# Unmount stale mount if any
if mountpoint -q "$USB_MOUNT" 2>/dev/null; then
    umount -l "$USB_MOUNT" 2>/dev/null
    sleep 1
fi

# Wait for device to settle, retry mount
MOUNTED=false
for attempt in 1 2 3; do
    sleep 3
    FSTYPE=$(blkid -o value -s TYPE "$DEVICE" 2>/dev/null)
    log "Mount attempt $attempt: $DEVICE (fstype: ${FSTYPE:-unknown})"

    # Try with explicit filesystem type
    if [ -n "$FSTYPE" ]; then
        MOUNT_ERR=$(mount -t "$FSTYPE" -o ro "$DEVICE" "$USB_MOUNT" 2>&1)
        if mountpoint -q "$USB_MOUNT" 2>/dev/null; then
            MOUNTED=true
            break
        fi
        log "mount -t $FSTYPE failed: $MOUNT_ERR"
    fi

    # Fallback: auto-detect
    MOUNT_ERR=$(mount -o ro "$DEVICE" "$USB_MOUNT" 2>&1)
    if mountpoint -q "$USB_MOUNT" 2>/dev/null; then
        MOUNTED=true
        break
    fi
    log "mount auto failed: $MOUNT_ERR"
done

if [ "$MOUNTED" = true ]; then
    log "Mounted $DEVICE at $USB_MOUNT (read-only, fstype: $FSTYPE)"
    sleep 1
    RESULT=$(curl -s -X POST "$API_BASE/api/play-usb" 2>&1)
    log "API play-usb response: $RESULT"
else
    log "Failed to mount $DEVICE after 3 attempts"
fi
