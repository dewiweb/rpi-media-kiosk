#!/usr/bin/env python3
"""
Media Player Web Management Interface
Flask app serving a dashboard to configure and control the RPi media player.
Accessible via WiFi AP at http://192.168.4.1:8080
"""

import json
import os
import subprocess
import shutil
import glob
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote as url_quote

from flask import (
    Flask, render_template, request, redirect, url_for,
    flash, jsonify, send_from_directory
)
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = "mediaplayer-secret-key-change-me"

# --- Player State ---
# Current media being displayed by the Chromium kiosk player
PLAYER_STATE = {
    "type": "none",     # none, video, image, pdf, converting
    "file": None,        # filename
    "url": None,         # URL for single file
    "urls": [],          # URLs for multiple images
    "loop": True,
    "timestamp": 0,      # changes when media changes
    "slide_interval": 5,
    "paused": False,
}

# --- Paths ---
# Auto-detect home: use the parent of the webapp directory
_APP_DIR = os.path.dirname(os.path.abspath(__file__))
_HOME_DIR = os.path.dirname(_APP_DIR)
CONFIG_FILE = os.path.join(_HOME_DIR, "config", "media-config.json")
LOG_FILE = "/var/log/media-player.log"
USB_MOUNT = "/media/usb"
UPLOAD_DIR = os.path.join(_HOME_DIR, "media")
ALLOWED_EXTENSIONS = {
    "pptx", "ppt", "odp",
    "jpg", "jpeg", "png", "gif", "bmp",
    "mp4", "avi", "mkv", "mov", "wmv", "flv", "webm", "m4v", "mpg", "mpeg",
    "pdf"
}

# --- Helpers ---

def _get_display_user():
    """Detect the main display user (UID 1000) and return (username, homedir)."""
    import pwd
    try:
        info = pwd.getpwuid(1000)
        return info.pw_name, info.pw_dir
    except KeyError:
        return "pi", "/home/pi"

def kill_playback():
    """Stop all media playback processes."""
    for proc in ["libreoffice", "soffice"]:
        subprocess.run(["pkill", "-9", "-f", proc], capture_output=True)
    if os.path.exists("/tmp/media-player.pid"):
        os.remove("/tmp/media-player.pid")

def run_as_user(cmd_str):
    """Run a command as the display user (UID 1000) with DISPLAY=:0."""
    username, _ = _get_display_user()
    subprocess.Popen(
        ["su", "-", username, "-c", f"DISPLAY=:0 {cmd_str}"],
        start_new_session=True,
    )

def load_config():
    """Load configuration from JSON file."""
    try:
        with open(CONFIG_FILE, "r") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {
            "settings": {
                "slide_interval": 5,
                "loop_playback": True,
                "fullscreen": True,
                "hide_cursor": True,
            },
            "paths": {
                "usb_mount_point": "/media/usb",
                "temp_dir": "/tmp/media-player",
                "log_file": "/var/log/media-player.log",
            },
            "display": {
                "resolution": "1920x1080",
                "orientation": "landscape",
                "background_color": "black",
            },
        }


def save_config(config):
    """Save configuration to JSON file."""
    os.makedirs(os.path.dirname(CONFIG_FILE), exist_ok=True)
    with open(CONFIG_FILE, "w") as f:
        json.dump(config, f, indent=2)


def get_log_lines(n=100):
    """Return the last n lines of the log file."""
    try:
        result = subprocess.run(
            ["tail", "-n", str(n), LOG_FILE],
            capture_output=True, text=True, timeout=5
        )
        return result.stdout.strip().split("\n") if result.stdout.strip() else []
    except Exception:
        return []


def get_player_status():
    """Check if the media player is currently running."""
    pid_file = "/tmp/media-player.pid"
    if os.path.exists(pid_file):
        try:
            with open(pid_file) as f:
                pid = int(f.read().strip())
            os.kill(pid, 0)  # Check if process exists
            return {"running": True, "pid": pid}
        except (ValueError, ProcessLookupError, PermissionError):
            pass
    return {"running": False, "pid": None}


def get_usb_info():
    """Get info about mounted USB drive."""
    image_exts = {"jpg", "jpeg", "png", "gif", "bmp"}
    info = {"mounted": False, "files": [], "folders": [], "device": None, "size": None}
    try:
        result = subprocess.run(
            ["mountpoint", "-q", USB_MOUNT], capture_output=True, timeout=5
        )
        if result.returncode == 0:
            info["mounted"] = True
            # Get device info
            df_result = subprocess.run(
                ["df", "-h", USB_MOUNT],
                capture_output=True, text=True, timeout=5
            )
            if df_result.stdout:
                lines = df_result.stdout.strip().split("\n")
                if len(lines) > 1:
                    parts = lines[1].split()
                    info["device"] = parts[0] if len(parts) > 0 else "?"
                    info["size"] = parts[1] if len(parts) > 1 else "?"
                    info["used"] = parts[2] if len(parts) > 2 else "?"
                    info["available"] = parts[3] if len(parts) > 3 else "?"

            # List media files (non-image or root-level images)
            for ext in ALLOWED_EXTENSIONS:
                for f in glob.glob(os.path.join(USB_MOUNT, "**", f"*.{ext}"), recursive=True):
                    rel = os.path.relpath(f, USB_MOUNT)
                    info["files"].append(rel)
            info["files"].sort()

            # Detect image folders (directories containing images)
            for entry in sorted(os.listdir(USB_MOUNT)):
                dirpath = os.path.join(USB_MOUNT, entry)
                if os.path.isdir(dirpath) and not entry.startswith(".") and entry != "System Volume Information":
                    img_count = sum(
                        1 for f2 in os.listdir(dirpath)
                        if os.path.isfile(os.path.join(dirpath, f2))
                        and f2.rsplit(".", 1)[-1].lower() in image_exts
                    )
                    if img_count > 0:
                        info["folders"].append({"name": entry, "count": img_count})
    except Exception:
        pass
    return info


def get_system_info():
    """Get basic system information."""
    info = {}
    try:
        # Uptime
        result = subprocess.run(
            ["uptime", "-p"], capture_output=True, text=True, timeout=5
        )
        info["uptime"] = result.stdout.strip() if result.stdout else "unknown"

        # CPU temperature
        try:
            with open("/sys/class/thermal/thermal_zone0/temp") as f:
                temp = int(f.read().strip()) / 1000
                info["cpu_temp"] = f"{temp:.1f}°C"
        except Exception:
            info["cpu_temp"] = "unknown"

        # Memory
        result = subprocess.run(
            ["free", "-h"], capture_output=True, text=True, timeout=5
        )
        if result.stdout:
            lines = result.stdout.strip().split("\n")
            if len(lines) > 1:
                parts = lines[1].split()
                info["ram_total"] = parts[1] if len(parts) > 1 else "?"
                info["ram_used"] = parts[2] if len(parts) > 2 else "?"

        # Disk
        result = subprocess.run(
            ["df", "-h", "/"], capture_output=True, text=True, timeout=5
        )
        if result.stdout:
            lines = result.stdout.strip().split("\n")
            if len(lines) > 1:
                parts = lines[1].split()
                info["disk_total"] = parts[1] if len(parts) > 1 else "?"
                info["disk_used"] = parts[2] if len(parts) > 2 else "?"

        # IP address
        result = subprocess.run(
            ["hostname", "-I"], capture_output=True, text=True, timeout=5
        )
        info["ip"] = result.stdout.strip() if result.stdout else "unknown"

    except Exception:
        pass
    return info


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


# --- Routes ---

@app.route("/")
def index():
    """Dashboard page."""
    config = load_config()
    player = get_player_status()
    usb = get_usb_info()
    system = get_system_info()
    logs = get_log_lines(20)
    return render_template(
        "index.html",
        config=config,
        player=player,
        usb=usb,
        system=system,
        logs=logs,
    )


@app.route("/settings", methods=["GET", "POST"])
def settings():
    """Settings page."""
    config = load_config()
    if request.method == "POST":
        try:
            config["settings"]["slide_interval"] = int(request.form.get("slide_interval", 5))
            config["settings"]["loop_playback"] = request.form.get("loop_playback") == "on"
            config["settings"]["fullscreen"] = request.form.get("fullscreen") == "on"
            config["settings"]["hide_cursor"] = request.form.get("hide_cursor") == "on"
            config["display"]["resolution"] = request.form.get("resolution", "1920x1080")
            config["display"]["background_color"] = request.form.get("background_color", "black")
            save_config(config)
            flash("Configuration sauvegardée avec succès.", "success")
        except Exception as e:
            flash(f"Erreur: {e}", "danger")
        return redirect(url_for("settings"))
    return render_template("settings.html", config=config)


@app.route("/wifi", methods=["GET", "POST"])
def wifi():
    """WiFi AP settings page."""
    hostapd_conf = "/etc/hostapd/hostapd.conf"
    current = {"ssid": "MediaPlayer-AP", "password": "mediaplayer", "channel": "7"}
    try:
        with open(hostapd_conf, "r") as f:
            for line in f:
                line = line.strip()
                if line.startswith("ssid="):
                    current["ssid"] = line.split("=", 1)[1]
                elif line.startswith("wpa_passphrase="):
                    current["password"] = line.split("=", 1)[1]
                elif line.startswith("channel="):
                    current["channel"] = line.split("=", 1)[1]
    except FileNotFoundError:
        pass

    if request.method == "POST":
        new_ssid = request.form.get("ssid", "").strip()
        new_pass = request.form.get("password", "").strip()
        new_channel = request.form.get("channel", "7").strip()
        if len(new_ssid) < 1 or len(new_ssid) > 32:
            flash("Le SSID doit faire entre 1 et 32 caractères.", "danger")
        elif len(new_pass) < 8 or len(new_pass) > 63:
            flash("Le mot de passe doit faire entre 8 et 63 caractères.", "danger")
        else:
            try:
                with open(hostapd_conf, "r") as f:
                    content = f.read()
                import re
                content = re.sub(r"^ssid=.*$", f"ssid={new_ssid}", content, flags=re.MULTILINE)
                content = re.sub(r"^wpa_passphrase=.*$", f"wpa_passphrase={new_pass}", content, flags=re.MULTILINE)
                content = re.sub(r"^channel=.*$", f"channel={new_channel}", content, flags=re.MULTILINE)
                with open(hostapd_conf, "w") as f:
                    f.write(content)
                flash("WiFi mis à jour. Redémarrez pour appliquer.", "success")
                current["ssid"] = new_ssid
                current["password"] = new_pass
                current["channel"] = new_channel
            except Exception as e:
                flash(f"Erreur: {e}", "danger")
        return redirect(url_for("wifi"))
    return render_template("wifi.html", wifi=current)


@app.route("/logs")
def logs():
    """Logs page."""
    lines = get_log_lines(200)
    return render_template("logs.html", logs=lines)


@app.route("/api/logs")
def api_logs():
    """API endpoint for live log updates."""
    n = request.args.get("n", 50, type=int)
    lines = get_log_lines(n)
    return jsonify({"logs": lines})


@app.route("/upload", methods=["GET", "POST"])
def upload():
    """File upload page."""
    uploaded_files = []
    uploaded_folders = []
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    image_exts = {"jpg", "jpeg", "png", "gif", "bmp"}
    for f in sorted(os.listdir(UPLOAD_DIR)):
        fpath = os.path.join(UPLOAD_DIR, f)
        if os.path.isfile(fpath):
            size = os.path.getsize(fpath)
            uploaded_files.append({
                "name": f,
                "size": f"{size / 1024:.1f} KB" if size < 1048576 else f"{size / 1048576:.1f} MB",
            })
        elif os.path.isdir(fpath):
            imgs = [i for i in os.listdir(fpath)
                    if os.path.isfile(os.path.join(fpath, i))
                    and i.rsplit('.', 1)[-1].lower() in image_exts]
            uploaded_folders.append({
                "name": f,
                "count": len(imgs),
            })

    if request.method == "POST":
        if "file" not in request.files:
            flash("Aucun fichier sélectionné.", "danger")
            return redirect(url_for("upload"))
        file = request.files["file"]
        if file.filename == "":
            flash("Aucun fichier sélectionné.", "danger")
            return redirect(url_for("upload"))
        if file and allowed_file(file.filename):
            filename = secure_filename(file.filename)
            dest = os.path.join(UPLOAD_DIR, filename)
            file.save(dest)
            # Ensure file is owned by display user
            try:
                import pwd
                uid = pwd.getpwnam(_get_display_user()[0]).pw_uid
                gid = pwd.getpwnam(_get_display_user()[0]).pw_gid
                os.chown(dest, uid, gid)
            except Exception:
                pass
            flash(f"Fichier '{filename}' uploadé avec succès.", "success")
        else:
            flash("Type de fichier non supporté.", "danger")
        return redirect(url_for("upload"))
    return render_template("upload.html", files=uploaded_files, folders=uploaded_folders)


@app.route("/upload/delete/<filename>", methods=["POST"])
def delete_upload(filename):
    """Delete an uploaded file."""
    filepath = os.path.join(UPLOAD_DIR, os.path.basename(filename))
    if os.path.exists(filepath):
        os.remove(filepath)
        flash(f"Fichier '{filename}' supprimé.", "success")
    else:
        flash("Fichier introuvable.", "danger")
    return redirect(url_for("upload"))


@app.route("/upload-folder", methods=["POST"])
def upload_folder():
    """Upload a folder of images."""
    files = request.files.getlist("files")
    if not files or files[0].filename == "":
        flash("Aucun dossier sélectionné.", "danger")
        return redirect(url_for("upload"))

    image_exts = {"jpg", "jpeg", "png", "gif", "bmp"}
    # Extract folder name from the first file's path
    first_path = files[0].filename  # e.g. "MyFolder/image1.jpg"
    folder_name = secure_filename(first_path.split("/")[0]) if "/" in first_path else "dossier"
    if not folder_name:
        folder_name = "dossier"
    folder_path = os.path.join(UPLOAD_DIR, folder_name)
    os.makedirs(folder_path, exist_ok=True)

    count = 0
    for f in files:
        if f.filename == "":
            continue
        ext = f.filename.rsplit(".", 1)[-1].lower() if "." in f.filename else ""
        if ext not in image_exts:
            continue
        fname = secure_filename(os.path.basename(f.filename))
        if not fname:
            continue
        dest = os.path.join(folder_path, fname)
        f.save(dest)
        try:
            import pwd
            info = pwd.getpwnam(_get_display_user()[0])
            os.chown(dest, info.pw_uid, info.pw_gid)
        except Exception:
            pass
        count += 1

    # chown the folder itself
    try:
        import pwd
        info = pwd.getpwnam(_get_display_user()[0])
        os.chown(folder_path, info.pw_uid, info.pw_gid)
    except Exception:
        pass

    if count > 0:
        flash(f"Dossier '{folder_name}' uploadé ({count} images).", "success")
    else:
        flash("Aucune image trouvée dans le dossier.", "warning")
        if os.path.isdir(folder_path) and len(os.listdir(folder_path)) == 0:
            os.rmdir(folder_path)
    return redirect(url_for("upload"))


@app.route("/upload/delete-folder/<foldername>", methods=["POST"])
def delete_folder(foldername):
    """Delete an uploaded folder."""
    folder_path = os.path.join(UPLOAD_DIR, os.path.basename(foldername))
    if os.path.isdir(folder_path):
        shutil.rmtree(folder_path)
        flash(f"Dossier '{foldername}' supprimé.", "success")
    else:
        flash("Dossier introuvable.", "danger")
    return redirect(url_for("upload"))


@app.route("/control/<action>", methods=["POST"])
def control(action):
    """Control the media player."""
    if action == "restart":
        kill_playback()
        if os.path.ismount(USB_MOUNT):
            run_as_user("/usr/local/bin/media-player.sh")
            flash("Lecteur redémarré.", "success")
        else:
            flash("Aucune clé USB montée.", "warning")

    elif action == "stop":
        kill_playback()
        PLAYER_STATE.update({
            "type": "none", "file": None, "url": None, "urls": [],
            "timestamp": time.time(),
        })
        flash("Lecteur arrêté.", "success")

    elif action == "play-local":
        kill_playback()
        flash("Utilisez les boutons ▶ sur la page Fichiers.", "warning")

    elif action == "reboot":
        flash("Redémarrage en cours...", "warning")
        subprocess.Popen(["sudo", "reboot"], start_new_session=True)

    else:
        flash("Action inconnue.", "danger")

    return redirect(url_for("index"))


@app.route("/play-file/<filename>", methods=["POST"])
def play_file(filename):
    """Play a specific file from the local media folder."""
    # Use original filename (may contain spaces) but prevent path traversal
    clean_name = os.path.basename(filename)
    filepath = os.path.join(UPLOAD_DIR, clean_name)
    if not os.path.exists(filepath):
        flash(f"Fichier '{clean_name}' introuvable.", "danger")
        return redirect(url_for("upload"))

    kill_playback()
    import time
    time.sleep(0.5)

    ext = clean_name.rsplit(".", 1)[-1].lower() if "." in clean_name else ""
    video_exts = {"mp4", "avi", "mkv", "mov", "wmv", "flv", "webm", "m4v", "mpg", "mpeg"}
    image_exts = {"jpg", "jpeg", "png", "gif", "bmp"}

    if ext in video_exts:
        run_as_user(f"/usr/local/bin/video-player.sh '{filepath}' true")
        flash(f"Lecture vidéo : {clean_name}", "success")
    elif ext in image_exts:
        run_as_user(f"feh --fullscreen --auto-zoom --hide-pointer '{filepath}'")
        flash(f"Affichage image : {clean_name}", "success")
    elif ext == "pdf":
        run_as_user(f"/usr/local/bin/media-player.sh '{filepath}'")
        flash(f"Lecture PDF : {clean_name}", "success")
    elif ext in {"pptx", "ppt", "odp"}:
        run_as_user(f"/usr/local/bin/media-player.sh '{filepath}'")
        flash(f"Lecture présentation : {clean_name}", "success")
    else:
        flash(f"Type de fichier non supporté pour la lecture.", "warning")

    return redirect(url_for("upload"))


# --- Player & API ---

@app.route("/player")
def player():
    """Fullscreen media player page (displayed by Chromium kiosk)."""
    resp = app.make_response(render_template("player.html"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp


@app.route("/api/current")
def api_current():
    """Return current player state for polling."""
    return jsonify(PLAYER_STATE)


@app.route("/api/play", methods=["POST"])
def api_play():
    """Set the current media to play."""
    data = request.get_json() or {}
    filename = data.get("file", "")
    clean_name = os.path.basename(filename)
    filepath = os.path.join(UPLOAD_DIR, clean_name)

    if not os.path.exists(filepath):
        return jsonify({"error": f"File not found: {clean_name}"}), 404

    config = load_config()
    interval = config.get("settings", {}).get("slide_interval", 5)
    loop = config.get("settings", {}).get("loop_playback", True)
    ext = clean_name.rsplit(".", 1)[-1].lower() if "." in clean_name else ""

    video_exts = {"mp4", "avi", "mkv", "mov", "wmv", "flv", "webm", "m4v", "mpg", "mpeg"}
    image_exts = {"jpg", "jpeg", "png", "gif", "bmp"}
    pptx_exts = {"pptx", "ppt", "odp"}

    # Stop old shell-based playback if any
    kill_playback()

    if ext in video_exts:
        PLAYER_STATE.update({
            "type": "video",
            "file": clean_name,
            "url": f"/media-files/{clean_name}",
            "urls": [],
            "loop": loop,
            "timestamp": time.time(),
            "slide_interval": interval,
        })
    elif ext in image_exts:
        PLAYER_STATE.update({
            "type": "image",
            "file": clean_name,
            "url": f"/media-files/{clean_name}",
            "urls": [f"/media-files/{clean_name}"],
            "loop": loop,
            "timestamp": time.time(),
            "slide_interval": interval,
        })
    elif ext == "pdf" or ext in pptx_exts:
        # Convert PDF/PPTX pages to JPEG images server-side, then show as slideshow
        import hashlib, threading
        slides_base = "/tmp/media-player/slides"
        os.makedirs(slides_base, exist_ok=True)
        os.chmod(slides_base, 0o777)
        file_hash = hashlib.md5(clean_name.encode()).hexdigest()[:8]
        slide_dir = os.path.join(slides_base, file_hash)

        # Check if already converted
        if os.path.isdir(slide_dir) and len(os.listdir(slide_dir)) > 0:
            slide_files = sorted(os.listdir(slide_dir))
            urls = [f"/slides/{file_hash}/{f}" for f in slide_files]
            PLAYER_STATE.update({
                "type": "image",
                "file": clean_name,
                "url": urls[0] if urls else None,
                "urls": urls,
                "loop": loop,
                "timestamp": time.time(),
                "slide_interval": interval,
            })
        else:
            # Show converting state, start in background
            PLAYER_STATE.update({
                "type": "converting",
                "file": clean_name,
                "url": None, "urls": [],
                "loop": loop,
                "timestamp": time.time(),
                "slide_interval": interval,
            })
            def do_convert():
                try:
                    os.makedirs(slide_dir, exist_ok=True)
                    os.chmod(slide_dir, 0o777)
                    pdf_to_use = filepath
                    # If PPTX, convert to PDF first
                    if ext in pptx_exts:
                        _user, _home = _get_display_user()
                        pdf_tmp = os.path.join(slide_dir, "source.pdf")
                        subprocess.run(
                            ["sudo", "-u", _user, "HOME=" + _home,
                             "libreoffice", "--headless", "--norestore", "--nologo",
                             "--convert-to", "pdf", "--outdir", slide_dir, filepath],
                            capture_output=True, timeout=180
                        )
                        # LibreOffice outputs with original name but .pdf extension
                        lo_output = os.path.join(slide_dir,
                            os.path.splitext(clean_name)[0] + ".pdf")
                        if os.path.exists(lo_output) and os.path.getsize(lo_output) > 0:
                            os.rename(lo_output, pdf_tmp)
                            pdf_to_use = pdf_tmp
                        else:
                            raise Exception("LibreOffice conversion failed")

                    # Convert PDF pages to JPEG images
                    subprocess.run(
                        ["pdftoppm", "-jpeg", "-r", "150", "-scale-to", "1600",
                         pdf_to_use, os.path.join(slide_dir, "slide")],
                        capture_output=True, timeout=120
                    )
                    # Clean up temp PDF
                    tmp_pdf = os.path.join(slide_dir, "source.pdf")
                    if os.path.exists(tmp_pdf):
                        os.remove(tmp_pdf)

                    slide_files = sorted([f for f in os.listdir(slide_dir)
                                          if f.endswith(".jpg")])
                    if slide_files:
                        urls = [f"/slides/{file_hash}/{f}" for f in slide_files]
                        PLAYER_STATE.update({
                            "type": "image",
                            "file": clean_name,
                            "url": urls[0],
                            "urls": urls,
                            "loop": loop,
                            "timestamp": time.time(),
                            "slide_interval": interval,
                        })
                    else:
                        raise Exception("No slides generated")
                except Exception as e:
                    import traceback
                    traceback.print_exc()
                    PLAYER_STATE.update({
                        "type": "none", "file": None,
                        "url": None, "urls": [],
                        "timestamp": time.time(),
                    })
            threading.Thread(target=do_convert, daemon=True).start()
    else:
        return jsonify({"error": "Unsupported file type"}), 400

    return jsonify(PLAYER_STATE)


@app.route("/api/play-all", methods=["POST"])
def api_play_all():
    """Play all images in the media folder as a slideshow."""
    config = load_config()
    interval = config.get("settings", {}).get("slide_interval", 5)
    loop = config.get("settings", {}).get("loop_playback", True)
    kill_playback()

    image_exts = {"jpg", "jpeg", "png", "gif", "bmp"}
    images = sorted([
        f for f in os.listdir(UPLOAD_DIR)
        if os.path.isfile(os.path.join(UPLOAD_DIR, f))
        and f.rsplit(".", 1)[-1].lower() in image_exts
    ]) if os.path.isdir(UPLOAD_DIR) else []

    if images:
        PLAYER_STATE.update({
            "type": "image",
            "file": "all-images",
            "url": f"/media-files/{images[0]}",
            "urls": [f"/media-files/{img}" for img in images],
            "loop": loop,
            "timestamp": time.time(),
            "slide_interval": interval,
        })
    return jsonify(PLAYER_STATE)


@app.route("/api/play-folder", methods=["POST"])
def api_play_folder():
    """Play all images in a subfolder as a slideshow."""
    data = request.get_json() or {}
    folder_name = os.path.basename(data.get("folder", ""))
    folder_path = os.path.join(UPLOAD_DIR, folder_name)

    if not os.path.isdir(folder_path):
        return jsonify({"error": f"Folder not found: {folder_name}"}), 404

    config = load_config()
    interval = config.get("settings", {}).get("slide_interval", 5)
    loop = config.get("settings", {}).get("loop_playback", True)
    kill_playback()

    image_exts = {"jpg", "jpeg", "png", "gif", "bmp"}
    images = sorted([
        f for f in os.listdir(folder_path)
        if os.path.isfile(os.path.join(folder_path, f))
        and f.rsplit(".", 1)[-1].lower() in image_exts
    ])

    if images:
        PLAYER_STATE.update({
            "type": "image",
            "file": f"📁 {folder_name}",
            "url": f"/media-files/{folder_name}/{images[0]}",
            "urls": [f"/media-files/{folder_name}/{img}" for img in images],
            "loop": loop,
            "timestamp": time.time(),
            "slide_interval": interval,
        })
    else:
        return jsonify({"error": "No images in folder"}), 400
    return jsonify(PLAYER_STATE)


@app.route("/api/play-usb", methods=["POST"])
def api_play_usb():
    """Scan USB drive and play media by priority: video > pptx > pdf > images."""
    import hashlib, threading

    if not os.path.ismount(USB_MOUNT):
        return jsonify({"error": "No USB drive mounted"}), 404

    config = load_config()
    interval = config.get("settings", {}).get("slide_interval", 5)
    loop = config.get("settings", {}).get("loop_playback", True)
    kill_playback()

    # Show scanning state on player + web UI
    PLAYER_STATE.update({
        "type": "scanning",
        "file": "Clé USB détectée...",
        "url": None, "urls": [],
        "timestamp": time.time(),
        "slide_interval": interval,
        "paused": False,
    })

    video_exts = {"mp4", "avi", "mkv", "mov", "wmv", "flv", "webm", "m4v", "mpg", "mpeg"}
    image_exts = {"jpg", "jpeg", "png", "gif", "bmp"}
    pptx_exts = {"pptx", "ppt", "odp"}

    def scan_files(exts):
        found = []
        for root, dirs, files in os.walk(USB_MOUNT):
            for f in sorted(files):
                if f.rsplit(".", 1)[-1].lower() in exts:
                    found.append(os.path.relpath(os.path.join(root, f), USB_MOUNT))
        return sorted(found)

    # Priority 1: Videos
    videos = scan_files(video_exts)
    if videos:
        if len(videos) == 1:
            PLAYER_STATE.update({
                "type": "video",
                "file": f"USB: {videos[0]}",
                "url": f"/usb-files/{url_quote(videos[0])}",
                "urls": [],
                "loop": loop,
                "timestamp": time.time(),
                "slide_interval": interval,
                "paused": False,
            })
        else:
            # Multiple videos — play first one (TODO: playlist support)
            PLAYER_STATE.update({
                "type": "video",
                "file": f"USB: {len(videos)} vidéos",
                "url": f"/usb-files/{url_quote(videos[0])}",
                "urls": [],
                "loop": loop,
                "timestamp": time.time(),
                "slide_interval": interval,
                "paused": False,
            })
        return jsonify(PLAYER_STATE)

    # Priority 2: PPTX/PPT/ODP
    pptx_files = scan_files(pptx_exts)
    if pptx_files:
        first_pptx = pptx_files[0]
        abs_path = os.path.join(USB_MOUNT, first_pptx)
        slides_base = "/tmp/media-player/slides"
        os.makedirs(slides_base, exist_ok=True)
        os.chmod(slides_base, 0o777)
        file_hash = hashlib.md5(("usb:" + first_pptx).encode()).hexdigest()[:8]
        slide_dir = os.path.join(slides_base, file_hash)

        if os.path.isdir(slide_dir) and len(os.listdir(slide_dir)) > 0:
            slide_files = sorted(os.listdir(slide_dir))
            urls = [f"/slides/{file_hash}/{f}" for f in slide_files if f.endswith(".jpg")]
            if urls:
                PLAYER_STATE.update({
                    "type": "image", "file": f"USB: {first_pptx}",
                    "url": urls[0], "urls": urls,
                    "loop": loop, "timestamp": time.time(),
                    "slide_interval": interval, "paused": False,
                })
                return jsonify(PLAYER_STATE)

        PLAYER_STATE.update({
            "type": "converting", "file": f"USB: {first_pptx}",
            "url": None, "urls": [],
            "loop": loop, "timestamp": time.time(),
            "slide_interval": interval, "paused": False,
        })

        def do_convert_usb_pptx():
            try:
                os.makedirs(slide_dir, exist_ok=True)
                os.chmod(slide_dir, 0o777)
                _user, _home = _get_display_user()
                # PPTX → PDF
                subprocess.run(
                    ["sudo", "-u", _user, f"HOME={_home}",
                     "libreoffice", "--headless", "--norestore", "--nologo",
                     "--convert-to", "pdf", "--outdir", slide_dir, abs_path],
                    capture_output=True, timeout=180
                )
                lo_output = os.path.join(slide_dir,
                    os.path.splitext(os.path.basename(first_pptx))[0] + ".pdf")
                pdf_tmp = os.path.join(slide_dir, "source.pdf")
                if os.path.exists(lo_output) and os.path.getsize(lo_output) > 0:
                    os.rename(lo_output, pdf_tmp)
                else:
                    raise Exception("LibreOffice conversion failed")
                # PDF → JPEG
                subprocess.run(
                    ["pdftoppm", "-jpeg", "-r", "150", "-scale-to", "1600",
                     pdf_tmp, os.path.join(slide_dir, "slide")],
                    capture_output=True, timeout=120
                )
                if os.path.exists(pdf_tmp):
                    os.remove(pdf_tmp)
                slide_files = sorted([f for f in os.listdir(slide_dir) if f.endswith(".jpg")])
                if slide_files:
                    urls = [f"/slides/{file_hash}/{f}" for f in slide_files]
                    PLAYER_STATE.update({
                        "type": "image", "file": f"USB: {first_pptx}",
                        "url": urls[0], "urls": urls,
                        "loop": loop, "timestamp": time.time(),
                        "slide_interval": interval, "paused": False,
                    })
                else:
                    raise Exception("No slides generated")
            except Exception:
                import traceback; traceback.print_exc()
                PLAYER_STATE.update({
                    "type": "none", "file": None, "url": None, "urls": [],
                    "timestamp": time.time(), "paused": False,
                })
        threading.Thread(target=do_convert_usb_pptx, daemon=True).start()
        return jsonify(PLAYER_STATE)

    # Priority 3: PDF
    pdf_files = scan_files({"pdf"})
    if pdf_files:
        first_pdf = pdf_files[0]
        abs_path = os.path.join(USB_MOUNT, first_pdf)
        slides_base = "/tmp/media-player/slides"
        os.makedirs(slides_base, exist_ok=True)
        os.chmod(slides_base, 0o777)
        file_hash = hashlib.md5(("usb:" + first_pdf).encode()).hexdigest()[:8]
        slide_dir = os.path.join(slides_base, file_hash)

        if os.path.isdir(slide_dir) and len(os.listdir(slide_dir)) > 0:
            slide_files = sorted(os.listdir(slide_dir))
            urls = [f"/slides/{file_hash}/{f}" for f in slide_files if f.endswith(".jpg")]
            if urls:
                PLAYER_STATE.update({
                    "type": "image", "file": f"USB: {first_pdf}",
                    "url": urls[0], "urls": urls,
                    "loop": loop, "timestamp": time.time(),
                    "slide_interval": interval, "paused": False,
                })
                return jsonify(PLAYER_STATE)

        PLAYER_STATE.update({
            "type": "converting", "file": f"USB: {first_pdf}",
            "url": None, "urls": [],
            "loop": loop, "timestamp": time.time(),
            "slide_interval": interval, "paused": False,
        })

        def do_convert_usb_pdf():
            try:
                os.makedirs(slide_dir, exist_ok=True)
                os.chmod(slide_dir, 0o777)
                subprocess.run(
                    ["pdftoppm", "-jpeg", "-r", "150", "-scale-to", "1600",
                     abs_path, os.path.join(slide_dir, "slide")],
                    capture_output=True, timeout=120
                )
                slide_files = sorted([f for f in os.listdir(slide_dir) if f.endswith(".jpg")])
                if slide_files:
                    urls = [f"/slides/{file_hash}/{f}" for f in slide_files]
                    PLAYER_STATE.update({
                        "type": "image", "file": f"USB: {first_pdf}",
                        "url": urls[0], "urls": urls,
                        "loop": loop, "timestamp": time.time(),
                        "slide_interval": interval, "paused": False,
                    })
                else:
                    raise Exception("No slides generated")
            except Exception:
                import traceback; traceback.print_exc()
                PLAYER_STATE.update({
                    "type": "none", "file": None, "url": None, "urls": [],
                    "timestamp": time.time(), "paused": False,
                })
        threading.Thread(target=do_convert_usb_pdf, daemon=True).start()
        return jsonify(PLAYER_STATE)

    # Priority 4: Images
    images = scan_files(image_exts)
    if images:
        urls = [f"/usb-files/{url_quote(img)}" for img in images]
        PLAYER_STATE.update({
            "type": "image",
            "file": f"USB: {len(images)} images",
            "url": urls[0],
            "urls": urls,
            "loop": loop,
            "timestamp": time.time(),
            "slide_interval": interval,
            "paused": False,
        })
        return jsonify(PLAYER_STATE)

    return jsonify({"error": "No supported media files on USB"}), 404


@app.route("/api/play-usb-file", methods=["POST"])
def api_play_usb_file():
    """Play a specific file from the USB drive."""
    import hashlib, threading

    if not os.path.ismount(USB_MOUNT):
        return jsonify({"error": "No USB drive mounted"}), 404

    data = request.get_json() or {}
    filename = data.get("file", "")
    filepath = os.path.join(USB_MOUNT, filename)

    if not os.path.exists(filepath):
        return jsonify({"error": f"File not found: {filename}"}), 404

    config = load_config()
    interval = config.get("settings", {}).get("slide_interval", 5)
    loop = config.get("settings", {}).get("loop_playback", True)
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    video_exts = {"mp4", "avi", "mkv", "mov", "wmv", "flv", "webm", "m4v", "mpg", "mpeg"}
    image_exts = {"jpg", "jpeg", "png", "gif", "bmp"}
    pptx_exts = {"pptx", "ppt", "odp"}

    kill_playback()

    if ext in video_exts:
        PLAYER_STATE.update({
            "type": "video",
            "file": f"USB: {filename}",
            "url": f"/usb-files/{url_quote(filename)}",
            "urls": [],
            "loop": loop,
            "timestamp": time.time(),
            "slide_interval": interval,
            "paused": False,
        })
    elif ext in image_exts:
        PLAYER_STATE.update({
            "type": "image",
            "file": f"USB: {filename}",
            "url": f"/usb-files/{url_quote(filename)}",
            "urls": [f"/usb-files/{url_quote(filename)}"],
            "loop": loop,
            "timestamp": time.time(),
            "slide_interval": interval,
            "paused": False,
        })
    elif ext == "pdf" or ext in pptx_exts:
        slides_base = "/tmp/media-player/slides"
        os.makedirs(slides_base, exist_ok=True)
        os.chmod(slides_base, 0o777)
        file_hash = hashlib.md5(("usb:" + filename).encode()).hexdigest()[:8]
        slide_dir = os.path.join(slides_base, file_hash)

        if os.path.isdir(slide_dir) and len(os.listdir(slide_dir)) > 0:
            slide_files = sorted([f for f in os.listdir(slide_dir) if f.endswith(".jpg")])
            if slide_files:
                urls = [f"/slides/{file_hash}/{f}" for f in slide_files]
                PLAYER_STATE.update({
                    "type": "image", "file": f"USB: {filename}",
                    "url": urls[0], "urls": urls,
                    "loop": loop, "timestamp": time.time(),
                    "slide_interval": interval, "paused": False,
                })
                return jsonify(PLAYER_STATE)

        PLAYER_STATE.update({
            "type": "converting", "file": f"USB: {filename}",
            "url": None, "urls": [],
            "loop": loop, "timestamp": time.time(),
            "slide_interval": interval, "paused": False,
        })

        def do_convert_usb_file():
            try:
                os.makedirs(slide_dir, exist_ok=True)
                os.chmod(slide_dir, 0o777)
                pdf_to_use = filepath
                if ext in pptx_exts:
                    _user, _home = _get_display_user()
                    subprocess.run(
                        ["sudo", "-u", _user, f"HOME={_home}",
                         "libreoffice", "--headless", "--norestore", "--nologo",
                         "--convert-to", "pdf", "--outdir", slide_dir, filepath],
                        capture_output=True, timeout=180
                    )
                    lo_output = os.path.join(slide_dir,
                        os.path.splitext(os.path.basename(filename))[0] + ".pdf")
                    pdf_tmp = os.path.join(slide_dir, "source.pdf")
                    if os.path.exists(lo_output) and os.path.getsize(lo_output) > 0:
                        os.rename(lo_output, pdf_tmp)
                        pdf_to_use = pdf_tmp
                    else:
                        raise Exception("LibreOffice conversion failed")
                subprocess.run(
                    ["pdftoppm", "-jpeg", "-r", "150", "-scale-to", "1600",
                     pdf_to_use, os.path.join(slide_dir, "slide")],
                    capture_output=True, timeout=120
                )
                tmp_pdf = os.path.join(slide_dir, "source.pdf")
                if os.path.exists(tmp_pdf):
                    os.remove(tmp_pdf)
                slide_files = sorted([f for f in os.listdir(slide_dir) if f.endswith(".jpg")])
                if slide_files:
                    urls = [f"/slides/{file_hash}/{f}" for f in slide_files]
                    PLAYER_STATE.update({
                        "type": "image", "file": f"USB: {filename}",
                        "url": urls[0], "urls": urls,
                        "loop": loop, "timestamp": time.time(),
                        "slide_interval": interval, "paused": False,
                    })
                else:
                    raise Exception("No slides generated")
            except Exception:
                import traceback; traceback.print_exc()
                PLAYER_STATE.update({
                    "type": "none", "file": None, "url": None, "urls": [],
                    "timestamp": time.time(), "paused": False,
                })
        threading.Thread(target=do_convert_usb_file, daemon=True).start()
    else:
        return jsonify({"error": "Unsupported file type"}), 400

    return jsonify(PLAYER_STATE)


@app.route("/api/play-usb-folder", methods=["POST"])
def api_play_usb_folder():
    """Play an image folder from the USB drive as a slideshow."""
    if not os.path.ismount(USB_MOUNT):
        return jsonify({"error": "No USB drive mounted"}), 404

    data = request.get_json() or {}
    folder_name = data.get("folder", "")
    folder_path = os.path.join(USB_MOUNT, folder_name)

    if not os.path.isdir(folder_path):
        return jsonify({"error": f"Folder not found: {folder_name}"}), 404

    config = load_config()
    interval = config.get("settings", {}).get("slide_interval", 5)
    loop = config.get("settings", {}).get("loop_playback", True)

    image_exts = {"jpg", "jpeg", "png", "gif", "bmp"}
    images = sorted([
        f for f in os.listdir(folder_path)
        if os.path.isfile(os.path.join(folder_path, f))
        and f.rsplit(".", 1)[-1].lower() in image_exts
    ])

    if not images:
        return jsonify({"error": "No images in folder"}), 400

    kill_playback()
    urls = [f"/usb-files/{url_quote(folder_name)}/{url_quote(img)}" for img in images]
    PLAYER_STATE.update({
        "type": "image",
        "file": f"USB: {folder_name}/ ({len(images)} images)",
        "url": urls[0],
        "urls": urls,
        "loop": loop,
        "timestamp": time.time(),
        "slide_interval": interval,
        "paused": False,
    })
    return jsonify(PLAYER_STATE)


@app.route("/api/stop-player", methods=["POST"])
def api_stop_player():
    """Stop playback."""
    kill_playback()
    PLAYER_STATE.update({
        "type": "none", "file": None, "url": None, "urls": [],
        "timestamp": time.time(), "paused": False,
    })
    return jsonify(PLAYER_STATE)


@app.route("/api/usb-info")
def api_usb_info():
    """Return USB drive info and file list."""
    return jsonify(get_usb_info())


@app.route("/api/pause", methods=["POST"])
def api_pause():
    """Pause playback."""
    PLAYER_STATE["paused"] = True
    return jsonify(PLAYER_STATE)


@app.route("/api/resume", methods=["POST"])
def api_resume():
    """Resume playback."""
    PLAYER_STATE["paused"] = False
    return jsonify(PLAYER_STATE)


@app.route("/media-files/<path:filename>")
def serve_media(filename):
    """Serve media files to the player."""
    return send_from_directory(UPLOAD_DIR, filename)


@app.route("/converted-files/<path:filename>")
def serve_converted(filename):
    """Serve converted files (PPTX->PDF)."""
    return send_from_directory("/tmp/media-player/pptx-web-convert", filename)


@app.route("/usb-files/<path:filename>")
def serve_usb(filename):
    """Serve media files from the USB drive."""
    return send_from_directory(USB_MOUNT, filename)


@app.route("/slides/<path:filename>")
def serve_slides(filename):
    """Serve slide images (PDF/PPTX pages converted to JPEG)."""
    return send_from_directory("/tmp/media-player/slides", filename)


# --- Main ---

if __name__ == "__main__":
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    app.run(host="0.0.0.0", port=8080, debug=False)
