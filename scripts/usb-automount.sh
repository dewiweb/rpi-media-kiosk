#!/bin/bash
# USB Automount Script - called by udev rules
# Handles mount/unmount and triggers media playback via Flask API

LOG_FILE="/var/log/media-player.log"
USB_MOUNT="/media/usb"
DEVICE="/dev/$1"
ACTION="$2"
API_BASE="http://localhost:8080"

log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') [USB-AUTOMOUNT] $1" >> "$LOG_FILE"
}

case "$ACTION" in
    add)
        log "USB partition detected: $DEVICE"

        # Only handle real USB devices (sd*), not SD card (mmcblk*)
        case "$1" in
            mmcblk*) log "Ignoring non-USB device: $DEVICE"; exit 0 ;;
        esac

        # Use systemd-run to escape udev sandbox (restricted env blocks mount)
        systemd-run --no-block /usr/local/bin/usb-automount-worker.sh "$1"
        ;;

    remove)
        log "USB partition removed: $DEVICE"

        # Tell Flask to stop playback
        curl -s -X POST "$API_BASE/api/stop-player" 2>/dev/null
        log "Sent stop-player to API"

        # Unmount
        if mountpoint -q "$USB_MOUNT" 2>/dev/null; then
            umount -l "$USB_MOUNT" 2>/dev/null
            log "Unmounted $USB_MOUNT"
        fi

        log "Cleaned up after USB removal"
        ;;

    *)
        log "Unknown action: $ACTION"
        ;;
esac
