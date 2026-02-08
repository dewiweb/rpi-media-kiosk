# Raspberry Pi Media Player Kiosk

Turn any Raspberry Pi into a fullscreen kiosk media player. Automatically plays videos, PowerPoint presentations, PDFs, and image slideshows from a USB drive or local storage — all rendered in Chromium.

## Features

- **Auto USB playback** — plug in a USB drive, playback starts (video > PPTX > PDF > images)
- **Video with HDMI audio** — `.mp4`, `.avi`, `.mkv`, `.mov`, `.wmv`, `.webm`, `.m4v`, `.mpg`, `.mpeg`
- **Presentations** — server-side `.pptx`, `.ppt`, `.odp` → JPEG conversion via LibreOffice
- **PDF** — server-side → JPEG conversion via `pdftoppm`
- **Image slideshow** — `.jpg`, `.jpeg`, `.png`, `.gif`, `.bmp` with crossfade transitions
- **Chromium kiosk** — minimal X11 + matchbox-wm, no desktop, hidden cursor
- **Pause / Resume** — via web UI or keyboard (Space, arrows, Escape)
- **Web interface** — file upload, local & USB management, playback controls
- **WiFi Access Point** — the Pi creates its own WiFi network, no router needed
- **Portable** — installs on any RPi, auto-detects user and paths

## Architecture

```
Boot → X11 kiosk (matchbox-wm + Chromium)
     → Flask API (port 8080) controls everything:
        - /player        → fullscreen page on HDMI display
        - /api/current   → player state (polling)
        - /api/play-usb  → auto-scan and play USB media
        - /api/play      → play a local file
        - Web UI         → manage from phone/PC
```

USB priority: **Video** > **PPTX** > **PDF** > **Image folder** > **Loose images**

## Requirements

| Item | Details |
|------|---------|
| Board | Raspberry Pi 3B+ or newer |
| OS | Raspberry Pi OS Lite (Bookworm recommended) |
| SD Card | 16 GB+ microSD |
| USB Drive | FAT32, NTFS, or exFAT formatted |

## Installation

### 1. Flash Raspberry Pi OS Lite

Use [Raspberry Pi Imager](https://www.raspberrypi.com/software/) to flash **Raspberry Pi OS Lite** to your microSD card.

> Enable SSH and set a password in the Imager advanced settings.

### 2. Copy the project to the Pi

```bash
scp -r ./ <USER>@<PI_IP>:~/media-player-setup/
```

### 3. Run the installer

```bash
ssh <USER>@<PI_IP>
cd ~/media-player-setup
sudo bash install.sh
```

The installer will:
1. Update system packages
2. Install dependencies (X11, Chromium, matchbox-wm, LibreOffice, Flask, hostapd…)
3. Copy USB scripts to `/usr/local/bin/`
4. Configure udev rules for USB detection
5. Enable systemd services (kiosk, USB monitor, web UI)
6. Install the Flask web interface
7. Configure the WiFi Access Point
8. Set HDMI as default audio output
9. Optimize boot settings (GPU memory, overscan, blanking)

> The installer auto-detects the main user (UID 1000) and adapts all paths accordingly.

### 4. Reboot

```bash
sudo reboot
```

## Usage

### USB Drive

1. Put videos, PPTX, PDF, or images on a USB drive
2. Plug it in → playback starts automatically
3. Unplug → playback stops

### Local Storage + Web UI

1. Connect to WiFi **`MediaPlayer-AP`** (password: **`mediaplayer`**)
2. Open **`http://192.168.4.1:8080`**
3. Upload files or image folders
4. Click ▶ to start playback

### Keyboard Controls (on the Pi display)

| Key | Action |
|-----|--------|
| `Space` | Pause / Resume |
| `→` | Next slide / Skip video +10s |
| `←` | Previous slide / Rewind video -10s |
| `Escape` | Stop playback |

### Supported Formats

| Type | Extensions |
|------|------------|
| Video | `.mp4` `.avi` `.mkv` `.mov` `.wmv` `.flv` `.webm` `.m4v` `.mpg` `.mpeg` |
| Presentation | `.pptx` `.ppt` `.odp` |
| Document | `.pdf` |
| Image | `.jpg` `.jpeg` `.png` `.gif` `.bmp` |

## Web Interface

| Page | Description |
|------|-------------|
| **Dashboard** | System status, player state, USB info, CPU temperature, live logs |
| **Files** | Upload files/folders, play local & USB content with ▶ buttons |
| **Settings** | Slide interval, loop mode, resolution |
| **WiFi** | Change SSID, password, channel |
| **Logs** | Real-time log viewer |

> The web UI is in French, fully responsive, and mobile-friendly.

### WiFi Connection

| Setting | Value |
|---------|-------|
| **SSID** | `MediaPlayer-AP` |
| **Password** | `mediaplayer` |
| **IP** | `192.168.4.1` |
| **Web UI** | `http://192.168.4.1:8080` |

## Configuration

Edit via the web UI or `~/config/media-config.json`:

| Setting | Default | Description |
|---------|---------|-------------|
| `slide_interval` | `5` | Seconds between slides |
| `loop_playback` | `true` | Loop continuously |
| `fullscreen` | `true` | Fullscreen display |
| `hide_cursor` | `true` | Hide mouse cursor |

## Project Structure

```
├── install.sh                      # Main installer script
├── config/
│   └── media-config.json           # Playback configuration
├── scripts/
│   ├── usb-monitor.sh              # USB event monitoring (udevadm)
│   ├── usb-automount.sh            # udev-triggered USB mount/unmount
│   ├── usb-automount-worker.sh     # Mount worker (systemd-run)
│   └── xinitrc                     # X11 kiosk session (matchbox-wm + Chromium)
├── webapp/
│   ├── app.py                      # Flask application (API + web UI)
│   ├── requirements.txt            # Python dependencies
│   └── templates/
│       ├── base.html               # Base layout (dark theme)
│       ├── index.html              # Dashboard
│       ├── player.html             # Chromium player (HDMI display)
│       ├── upload.html             # File management (local + USB)
│       ├── settings.html           # Settings
│       ├── wifi.html               # WiFi AP configuration
│       └── logs.html               # Log viewer
├── wifi-ap/
│   ├── hostapd.conf                # WiFi AP configuration
│   └── dnsmasq.conf                # DHCP/DNS configuration
└── systemd/
    ├── kiosk-display.service       # Kiosk display service
    ├── usb-monitor.service         # USB monitoring service
    └── media-webui.service         # Flask web UI service
```

### Installed Locations on the Pi

```
/usr/local/bin/                     # Executable scripts
/etc/udev/rules.d/99-usb-media.rules  # USB udev rules
/etc/systemd/system/                # Systemd services
/etc/hostapd/hostapd.conf           # WiFi AP config
/etc/dnsmasq.conf                   # DHCP config
~/config/                           # Media configuration
~/webapp/                           # Flask web interface
~/media/                            # Local media storage (uploads)
~/.xinitrc                          # X11 kiosk session
/var/log/media-player.log           # Runtime logs
/media/usb/                         # USB mount point
```

## Troubleshooting

| Problem | Solution |
|---------|----------|
| Black screen, no playback | Check USB format (FAT32/NTFS/exFAT). Logs: `cat /var/log/media-player.log` |
| PPTX not converting | Check LibreOffice: `libreoffice --version` |
| PDF not displaying | Check pdftoppm: `pdftoppm -v` |
| No display at all | `systemctl status kiosk-display` |
| USB not detected | `udevadm monitor` and `lsblk` |
| No audio | `pactl list sinks short` — check HDMI output |
| Can't connect to WiFi | `systemctl status hostapd` |
| Web UI not loading | `systemctl status media-webui` |

## Logs

```bash
tail -f /var/log/media-player.log
```

## License

MIT
