import ctypes
from datetime import datetime
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import time

# --- CONFIGURATION ---
# Leave as None to use defaults (C:\Rips on Windows, ~/Rips on Ubuntu)
OUTPUT_BASE_DIR = 'N:/Rips'

# Windows drive letter (e.g., "E:") or Linux device path (e.g., "/dev/sr0")
DRIVE_ID = "E:" if platform.system() == "Windows" else "/dev/sr0"

# MakeMKV disc index ("disc:0" is the first optical drive on both OSes)
MAKEMKV_DISC = "disc:0"

# Minimum title length in seconds (2400s = 40 mins)
MIN_LENGTH_SECONDS = 2400

# Optional: Explicit path to makemkvcon if not in your system PATH
CUSTOM_MAKEMKV_PATH = None
# ---------------------


def get_makemkv_exe() -> str:
    if CUSTOM_MAKEMKV_PATH and Path(CUSTOM_MAKEMKV_PATH).exists():
        return CUSTOM_MAKEMKV_PATH

    if platform.system() == "Windows":
        candidates = [
            r"C:\Program Files (x86)\MakeMKV\makemkvcon64.exe",
            r"C:\Program Files\MakeMKV\makemkvcon64.exe",
            shutil.which("makemkvcon64"),
            shutil.which("makemkvcon"),
        ]
    else:
        candidates = [
            shutil.which("makemkvcon"),
            "/usr/bin/makemkvcon",
            "/usr/local/bin/makemkvcon",
        ]

    for path in candidates:
        if path and Path(path).exists():
            return path

    sys.exit("Error: Could not find makemkvcon. Please set CUSTOM_MAKEMKV_PATH.")


def get_disc_label(drive_id: str) -> str | None:
    """Returns the disc's volume label if a readable disc is inserted, else None."""
    system = platform.system()

    if system == "Windows":
        drive_root = drive_id.rstrip("\\/") + "\\"
        vol_name_buf = ctypes.create_unicode_buffer(1024)
        # SetErrorMode prevents Windows popup dialogs if the drive is empty
        old_mode = ctypes.windll.kernel32.SetErrorMode(0x0001)
        try:
            success = ctypes.windll.kernel32.GetVolumeInformationW(
                ctypes.c_wchar_p(drive_root),
                vol_name_buf,
                ctypes.sizeof(vol_name_buf),
                None,
                None,
                None,
                None,
                0,
            )
            if success and vol_name_buf.value:
                return vol_name_buf.value
        finally:
            ctypes.windll.kernel32.SetErrorMode(old_mode)
        return None

    elif system == "Linux":
        try:
            # blkid reads the volume label directly from the block device without needing a mount point
            res = subprocess.run(
                ["blkid", "-o", "value", "-s", "LABEL", drive_id],
                capture_output=True,
                text=True,
                timeout=5,
            )
            label = res.stdout.strip()
            if res.returncode == 0 and label:
                return label
        except Exception:
            pass
        return None

    return None


def play_chime():
    """Plays an audio notification across Windows and Ubuntu."""
    system = platform.system()
    if system == "Windows":
        import winsound

        for freq, dur in [(800, 200), (1000, 200), (1200, 400)]:
            winsound.Beep(freq, dur)
    else:
        # Try Ubuntu system sound via paplay, fallback to terminal bell
        sound_file = "/usr/share/sounds/freedesktop/stereo/complete.oga"
        if shutil.which("paplay") and Path(sound_file).exists():
            subprocess.run(["paplay", sound_file], check=False)
        else:
            for _ in range(3):
                sys.stdout.write("\a")
                sys.stdout.flush()
                time.sleep(0.25)


def eject_drive(drive_id: str):
    """Ejects the optical tray on Windows or Ubuntu."""
    system = platform.system()
    if system == "Windows":
        drive_letter = drive_id.rstrip(":\\/")
        # Use Windows Multimedia MCI command to open the specific drive door
        alias = f"drive_{drive_letter}"
        mci = ctypes.windll.winmm.mciSendStringW
        mci(f"open {drive_letter}: type cdaudio alias {alias}", None, 0, None)
        mci(f"set {alias} door open", None, 0, None)
        mci(f"close {alias}", None, 0, None)
    else:
        subprocess.run(["eject", drive_id], check=False)


def main():
    makemkv_exe = get_makemkv_exe()

    if OUTPUT_BASE_DIR:
        base_dir = Path(OUTPUT_BASE_DIR)
    else:
        base_dir = (
            Path(r"C:\Rips")
            if platform.system() == "Windows"
            else Path.home() / "Rips"
        )

    base_dir.mkdir(parents=True, exist_ok=True)

    print(f"Using MakeMKV: {makemkv_exe}")
    print(f"Output directory: {base_dir}")
    print(f"Watching {DRIVE_ID} for discs... Press Ctrl+C to stop.\n")

    try:
        while True:
            label = get_disc_label(DRIVE_ID)

            if label:
                # Sanitize invalid folder characters
                safe_name = re.sub(r'[\\/:*?"<>|]', "_", label)
                timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                target_folder = base_dir / f"{safe_name}_{timestamp}"
                target_folder.mkdir(parents=True, exist_ok=True)

                now_str = datetime.now().strftime("%H:%M:%S")
                print(f"[{now_str}] Disc detected: '{label}'")
                print(f"Ripping to: {target_folder}")

                cmd = [
                    makemkv_exe,
                    "mkv",
                    MAKEMKV_DISC,
                    "all",
                    str(target_folder),
                    f"--minlength={MIN_LENGTH_SECONDS}",
                    "--progress=-same",
                ]

                subprocess.run(cmd, check=False)

                done_str = datetime.now().strftime("%H:%M:%S")
                print(f"[{done_str}] Rip complete! Ejecting...\n")

                play_chime()
                eject_drive(DRIVE_ID)

                # Wait so the loop doesn't re-trigger before the tray opens
                time.sleep(10)

            time.sleep(3)

    except KeyboardInterrupt:
        print("\nStopped watching drive.")


if __name__ == "__main__":
    main()
