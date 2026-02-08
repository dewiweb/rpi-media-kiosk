#!/bin/bash
# ============================================================
# Raspberry Pi 3B+ Auto Media Player - Installation Script
# ============================================================
# Run this script on a fresh Raspberry Pi OS Lite installation.
# Usage: sudo bash install.sh
# ============================================================

set -e

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

log_info()  { echo -e "${GREEN}[INFO]${NC}  $1"; }
log_warn()  { echo -e "${YELLOW}[WARN]${NC}  $1"; }
log_error() { echo -e "${RED}[ERROR]${NC} $1"; }

# --- Pre-flight checks ---
if [ "$(id -u)" -ne 0 ]; then
    log_error "This script must be run as root (sudo bash install.sh)"
    exit 1
fi

# Auto-detect the main user (UID 1000)
PI_USER=$(getent passwd 1000 | cut -d: -f1)
if [ -z "$PI_USER" ]; then
    PI_USER="pi"
    if ! id "$PI_USER" &>/dev/null; then
        log_warn "User 'pi' not found. Creating it..."
        useradd -m -s /bin/bash "$PI_USER"
    fi
fi
PI_HOME=$(getent passwd "$PI_USER" | cut -d: -f6)
if [ -z "$PI_HOME" ]; then
    PI_HOME="/home/$PI_USER"
fi
log_info "Detected user: $PI_USER (home: $PI_HOME)"

log_info "============================================"
log_info " Raspberry Pi Auto Media Player Installer"
log_info "============================================"
echo ""

# --- Step 1: Update system ---
log_info "Step 1/13: Updating system packages..."
apt-get update -qq
apt-get upgrade -y -qq

# --- Step 2: Install dependencies ---
log_info "Step 2/13: Installing required packages..."
apt-get install -y -qq \
    xserver-xorg \
    xinit \
    x11-xserver-utils \
    matchbox-window-manager \
    chromium-browser \
    libreoffice-impress \
    libreoffice-common \
    poppler-utils \
    unclutter \
    jq \
    curl \
    usbutils \
    udisks2 \
    ntfs-3g \
    exfat-fuse \
    exfatprogs \
    pipewire \
    pipewire-pulse \
    python3 \
    python3-pip \
    python3-flask \
    rfkill \
    hostapd \
    dnsmasq

log_info "All dependencies installed"

# --- Step 3: Create directories ---
log_info "Step 3/13: Creating directories..."
mkdir -p /media/usb
mkdir -p /tmp/media-player
mkdir -p $PI_HOME/config
mkdir -p /var/log

touch /var/log/media-player.log
chown $PI_USER:$PI_USER /var/log/media-player.log

# Create a temp staging dir for sed-replaced scripts
STAGING_DIR=$(mktemp -d)
trap "rm -rf $STAGING_DIR" EXIT

# Copy all scripts to staging and replace /home/pi with actual home
for src in "$SCRIPT_DIR"/scripts/*.sh; do
    cp "$src" "$STAGING_DIR/$(basename "$src")"
    sed -i "s|/home/pi|$PI_HOME|g" "$STAGING_DIR/$(basename "$src")"
done

# --- Step 4: Install scripts ---
log_info "Step 4/13: Installing scripts..."

cp "$STAGING_DIR/usb-monitor.sh"            /usr/local/bin/usb-monitor.sh
cp "$STAGING_DIR/usb-automount.sh"           /usr/local/bin/usb-automount.sh
cp "$STAGING_DIR/usb-automount-worker.sh"    /usr/local/bin/usb-automount-worker.sh

chmod +x /usr/local/bin/usb-monitor.sh
chmod +x /usr/local/bin/usb-automount.sh
chmod +x /usr/local/bin/usb-automount-worker.sh

log_info "Scripts installed to /usr/local/bin/"

# --- Step 5: Install config ---
log_info "Step 5/13: Installing configuration..."
cp "$SCRIPT_DIR/config/media-config.json" $PI_HOME/config/media-config.json
chown -R $PI_USER:$PI_USER $PI_HOME/config

# --- Step 6: Install xinitrc ---
log_info "Step 6/13: Setting up X11 kiosk display (Chromium + matchbox-wm)..."
cp "$SCRIPT_DIR/scripts/xinitrc" $PI_HOME/.xinitrc
sed -i "s|/home/pi|$PI_HOME|g" $PI_HOME/.xinitrc
chmod +x $PI_HOME/.xinitrc
chown $PI_USER:$PI_USER $PI_HOME/.xinitrc

# Allow user to start X and access TTY
usermod -aG tty,video $PI_USER 2>/dev/null || true
if ! grep -q "allowed_users=anybody" /etc/X11/Xwrapper.config 2>/dev/null; then
    mkdir -p /etc/X11
    echo "allowed_users=anybody" > /etc/X11/Xwrapper.config
    echo "needs_root_rights=yes" >> /etc/X11/Xwrapper.config
fi

# --- Step 7: Install udev rules ---
log_info "Step 7/13: Installing udev rules..."
cat > /etc/udev/rules.d/99-usb-media.rules <<'UDEVEOF'
# Automatically mount USB drives and trigger media player
ACTION=="add", KERNEL=="sd[a-z][0-9]*", SUBSYSTEM=="block", RUN+="/usr/local/bin/usb-automount.sh %k add"
ACTION=="remove", KERNEL=="sd[a-z][0-9]*", SUBSYSTEM=="block", RUN+="/usr/local/bin/usb-automount.sh %k remove"
UDEVEOF
udevadm control --reload-rules
udevadm trigger
log_info "Udev rules installed and reloaded"

# --- Step 8: Install systemd services ---
log_info "Step 8/13: Installing systemd services..."

# Prepare systemd services with correct paths
for svc in "$SCRIPT_DIR"/systemd/*.service; do
    cp "$svc" "$STAGING_DIR/$(basename "$svc")"
    sed -i "s|/home/pi|$PI_HOME|g" "$STAGING_DIR/$(basename "$svc")"
    sed -i "s|User=pi|User=$PI_USER|g" "$STAGING_DIR/$(basename "$svc")"
done
cp "$STAGING_DIR/kiosk-display.service" /etc/systemd/system/kiosk-display.service
cp "$STAGING_DIR/usb-monitor.service"   /etc/systemd/system/usb-monitor.service
cp "$STAGING_DIR/media-webui.service"   /etc/systemd/system/media-webui.service

systemctl daemon-reload
systemctl enable kiosk-display.service
systemctl enable usb-monitor.service
systemctl enable media-webui.service

# Disable legacy services that conflict with Flask API-based playback
systemctl disable local-media-watcher.service 2>/dev/null || true
systemctl stop local-media-watcher.service 2>/dev/null || true

log_info "Systemd services enabled (kiosk-display, usb-monitor, media-webui)"

# --- Step 9: Install web management interface ---
log_info "Step 9/13: Installing web management interface..."
mkdir -p $PI_HOME/webapp
cp -r "$SCRIPT_DIR/webapp/"* $PI_HOME/webapp/
chown -R $PI_USER:$PI_USER $PI_HOME/webapp
mkdir -p $PI_HOME/media
chown $PI_USER:$PI_USER $PI_HOME/media

# Install Python dependencies
pip3 install --break-system-packages flask werkzeug 2>/dev/null || pip3 install flask werkzeug
log_info "Web interface installed at $PI_HOME/webapp/"

# --- Step 10: Configure WiFi Access Point ---
log_info "Step 10/13: Configuring WiFi Access Point..."

# Stop services during config
systemctl stop hostapd 2>/dev/null || true
systemctl stop dnsmasq 2>/dev/null || true

# Configure static IP for wlan0 (compatible with both dhcpcd and NetworkManager)
if systemctl is-active NetworkManager &>/dev/null; then
    # NetworkManager is in use — tell it to ignore wlan0
    mkdir -p /etc/NetworkManager/conf.d
    cat > /etc/NetworkManager/conf.d/99-unmanaged-wlan0.conf <<'NMEOF'
[keyfile]
unmanaged-devices=interface-name:wlan0
NMEOF
    log_info "NetworkManager: wlan0 set to unmanaged"

    # Create a systemd service to assign static IP before hostapd/dnsmasq
    cat > /etc/systemd/system/wlan0-static-ip.service <<'IPEOF'
[Unit]
Description=Set static IP on wlan0 for AP
Before=hostapd.service dnsmasq.service
After=network-pre.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStartPre=/usr/sbin/rfkill unblock wifi
ExecStartPre=/sbin/ip link set wlan0 up
ExecStart=/sbin/ip addr add 192.168.4.1/24 dev wlan0
ExecStop=/sbin/ip addr del 192.168.4.1/24 dev wlan0

[Install]
WantedBy=multi-user.target
IPEOF
    systemctl daemon-reload
    systemctl enable wlan0-static-ip.service
    log_info "Static IP service created for wlan0"
else
    # dhcpcd is in use — configure static IP the traditional way
    if ! grep -q "# WiFi Access Point" /etc/dhcpcd.conf 2>/dev/null; then
        cat >> /etc/dhcpcd.conf <<'APEOF'

# WiFi Access Point - static IP
interface wlan0
    static ip_address=192.168.4.1/24
    nohook wpa_supplicant
APEOF
    fi
    log_info "Static IP configured for wlan0 via dhcpcd"
fi

# Install hostapd config
cp "$SCRIPT_DIR/wifi-ap/hostapd.conf" /etc/hostapd/hostapd.conf

if grep -q '^#DAEMON_CONF=' /etc/default/hostapd 2>/dev/null; then
    sed -i 's|^#DAEMON_CONF=.*|DAEMON_CONF="/etc/hostapd/hostapd.conf"|' /etc/default/hostapd
elif ! grep -q 'DAEMON_CONF=' /etc/default/hostapd 2>/dev/null; then
    mkdir -p /etc/default
    echo 'DAEMON_CONF="/etc/hostapd/hostapd.conf"' >> /etc/default/hostapd
fi

# Install dnsmasq config
if [ -f /etc/dnsmasq.conf ] && [ ! -f /etc/dnsmasq.conf.orig ]; then
    mv /etc/dnsmasq.conf /etc/dnsmasq.conf.orig
fi
cp "$SCRIPT_DIR/wifi-ap/dnsmasq.conf" /etc/dnsmasq.conf

# Enable IP forwarding
sed -i 's/#net.ipv4.ip_forward=1/net.ipv4.ip_forward=1/' /etc/sysctl.conf 2>/dev/null || true
sysctl -w net.ipv4.ip_forward=1 2>/dev/null || true

# Unblock WiFi and disable wpa_supplicant (conflicts with hostapd)
rfkill unblock wifi 2>/dev/null || true
systemctl stop wpa_supplicant 2>/dev/null || true
systemctl disable wpa_supplicant 2>/dev/null || true
systemctl mask wpa_supplicant 2>/dev/null || true

# Enable AP services
systemctl unmask hostapd 2>/dev/null || true
systemctl enable hostapd
systemctl enable dnsmasq

log_info "WiFi AP configured: SSID=MediaPlayer-AP, Password=mediaplayer"

# --- Boot config tweaks ---
log_info "Applying boot configuration tweaks..."

# Ensure GPU memory is adequate for display
CONFIG_TXT="/boot/config.txt"
if [ -f "/boot/firmware/config.txt" ]; then
    CONFIG_TXT="/boot/firmware/config.txt"
fi

if [ -f "$CONFIG_TXT" ]; then
    # Set GPU memory to 128MB for smooth graphics
    if grep -q "^gpu_mem=" "$CONFIG_TXT"; then
        sed -i 's/^gpu_mem=.*/gpu_mem=128/' "$CONFIG_TXT"
    else
        echo "gpu_mem=128" >> "$CONFIG_TXT"
    fi

    # Disable overscan
    if grep -q "^disable_overscan=" "$CONFIG_TXT"; then
        sed -i 's/^disable_overscan=.*/disable_overscan=1/' "$CONFIG_TXT"
    else
        echo "disable_overscan=1" >> "$CONFIG_TXT"
    fi

    log_info "Boot config updated: gpu_mem=128, disable_overscan=1"
fi

# Disable console blanking via kernel cmdline
CMDLINE="/boot/cmdline.txt"
if [ -f "/boot/firmware/cmdline.txt" ]; then
    CMDLINE="/boot/firmware/cmdline.txt"
fi

if [ -f "$CMDLINE" ]; then
    if ! grep -q "consoleblank=0" "$CMDLINE"; then
        sed -i 's/$/ consoleblank=0/' "$CMDLINE"
        log_info "Console blanking disabled in cmdline.txt"
    fi
fi

# --- Disable display managers and login prompts that conflict with kiosk ---
systemctl stop lightdm 2>/dev/null || true
systemctl disable lightdm 2>/dev/null || true
systemctl mask lightdm 2>/dev/null || true
systemctl disable getty@tty1.service 2>/dev/null || true
log_info "Disabled lightdm and getty@tty1 (conflicts with kiosk)"

# --- Step 11: Configure HDMI audio output ---
log_info "Step 11/13: Configuring HDMI audio as default..."
# Add HDMI audio default to xsessionrc
if ! grep -q 'pactl set-default-sink' $PI_HOME/.xsessionrc 2>/dev/null; then
    echo 'pactl set-default-sink alsa_output.platform-3f902000.hdmi.hdmi-stereo' >> $PI_HOME/.xsessionrc
    chown $PI_USER:$PI_USER $PI_HOME/.xsessionrc
fi
log_info "HDMI audio set as default output"

# --- Step 12: Boot config tweaks (already done above) ---
log_info "Step 12/13: Boot config already applied."

# --- Step 13: Final checks ---
log_info "Step 13/13: Running final checks..."

# Verify key files exist
for f in /usr/local/bin/usb-monitor.sh /usr/local/bin/usb-automount.sh \
         /usr/local/bin/usb-automount-worker.sh $PI_HOME/webapp/app.py \
         /etc/hostapd/hostapd.conf /etc/dnsmasq.conf; do
    if [ ! -f "$f" ]; then
        log_error "Missing file: $f"
    fi
done

# --- Summary ---
echo ""
log_info "============================================"
log_info " Installation Complete!"
log_info "============================================"
echo ""
log_info "The system is now configured to:"
echo "  1. Boot into Chromium kiosk (fullscreen, matchbox-wm)"
echo "  2. Auto-detect and play USB media (video > PPTX > PDF > images)"
echo "  3. Web UI to manage local files and USB content"
echo "  4. Pause/Resume via web UI and keyboard"
echo "  5. Server-side PDF/PPTX to JPEG conversion"
echo "  6. WiFi Access Point for remote control"
echo "  7. HDMI audio output by default"
echo ""
log_info "WiFi Access Point:"
echo "  SSID:     MediaPlayer-AP"
echo "  Password: mediaplayer"
echo "  IP:       192.168.4.1"
echo ""
log_info "Web Interface:  http://192.168.4.1:8080"
log_info "Supported file types:"
echo "  - Videos: .mp4, .avi, .mkv, .mov, .wmv, .flv, .webm, .m4v, .mpg, .mpeg"
echo "  - Presentations: .pptx, .ppt, .odp"
echo "  - Documents: .pdf"
echo "  - Images: .jpg, .jpeg, .png, .gif, .bmp"
echo ""
log_info "Configuration: $PI_HOME/config/media-config.json"
log_info "Logs:          /var/log/media-player.log"
echo ""
log_warn "Please reboot to activate: sudo reboot"
echo ""
