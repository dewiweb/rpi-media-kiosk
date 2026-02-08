#!/bin/bash
# USB Monitor Script
# Watches for USB drive insertion/removal and triggers media playback via Flask API

LOG_FILE="/var/log/media-player.log"
USB_MOUNT="/media/usb"
API_BASE="http://localhost:8080"

log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') [USB-MONITOR] $1" >> "$LOG_FILE"
}

cleanup() {
    log "USB monitor shutting down"
    exit 0
}

mount_usb() {
    local device="$1"
    mkdir -p "$USB_MOUNT"

    # Unmount stale mount if any
    if mountpoint -q "$USB_MOUNT" 2>/dev/null; then
        umount -l "$USB_MOUNT" 2>/dev/null
        sleep 1
    fi

    # Retry mount with filesystem detection
    for attempt in 1 2 3; do
        sleep 2
        FSTYPE=$(blkid -o value -s TYPE "$device" 2>/dev/null)
        log "Mount attempt $attempt: $device (fstype: ${FSTYPE:-unknown})"

        if [ -n "$FSTYPE" ]; then
            mount -t "$FSTYPE" -o ro "$device" "$USB_MOUNT" 2>/dev/null
            if mountpoint -q "$USB_MOUNT" 2>/dev/null; then
                log "Mounted $device at $USB_MOUNT (read-only, fstype: $FSTYPE)"
                return 0
            fi
        fi

        mount -o ro "$device" "$USB_MOUNT" 2>/dev/null
        if mountpoint -q "$USB_MOUNT" 2>/dev/null; then
            log "Mounted $device at $USB_MOUNT (read-only, auto)"
            return 0
        fi
    done

    log "Failed to mount $device after 3 attempts"
    return 1
}

unmount_usb() {
    if mountpoint -q "$USB_MOUNT" 2>/dev/null; then
        umount -l "$USB_MOUNT" 2>/dev/null
        log "Unmounted $USB_MOUNT"
    fi
}

trap cleanup SIGTERM SIGINT

log "USB monitor started"

LAST_ADD_TIME=0

# Monitor udev events for USB block devices
stdbuf -oL udevadm monitor --kernel --subsystem-match=block 2>/dev/null | while read -r line; do
    if echo "$line" | grep -q "add.*sd[a-z]"; then
        # Debounce: ignore duplicate add events within 10 seconds
        NOW=$(date +%s)
        if [ $((NOW - LAST_ADD_TIME)) -lt 10 ]; then
            log "Ignoring duplicate add event (debounce)"
            continue
        fi
        LAST_ADD_TIME=$NOW

        # Extract device path — prefer partition (sd*N) over raw disk (sd*)
        DEVICE=""
        sleep 3
        DEVICE=$(lsblk -lnpo NAME,TYPE | grep "part" | grep "sd" | awk '{print $1}' | tail -1)

        # Skip non-USB devices
        case "$DEVICE" in
            *mmcblk*) continue ;;
        esac

        if [ -n "$DEVICE" ]; then
            log "USB device detected: $DEVICE"
            sleep 2
            if mount_usb "$DEVICE"; then
                sleep 1
                RESULT=$(curl -s -X POST "$API_BASE/api/play-usb" 2>&1)
                log "API play-usb response: $RESULT"
            fi
        fi
    elif echo "$line" | grep -q "remove.*sd[a-z]"; then
        log "USB device removed"
        curl -s -X POST "$API_BASE/api/stop-player" 2>/dev/null
        log "Sent stop-player to API"
        unmount_usb
    fi
done
