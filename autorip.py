import ctypes
import csv
import curses
from dataclasses import dataclass
from datetime import datetime
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import time
import argparse

# --- CONFIGURATION ---
# Leave as None to use defaults (C:\Rips on Windows, ~/Rips on Ubuntu)
OUTPUT_BASE_DIR = 'N:/Rips' if platform.system() == 'Windows' else '/media/michael/YOTUO/Rips'

# Windows drive letter (e.g., "E:") or Linux device path (e.g., "/dev/sr0")
DRIVE_ID = "E:" if platform.system() == "Windows" else "/dev/sr0"

# MakeMKV disc index ("disc:0" is the first optical drive on both OSes)
MAKEMKV_DISC = "disc:0"

# Recommended min and max title durations
# shorter/longer titles remain selectable.
MIN_LENGTH_SECONDS = 60 * 90 # mins
MAX_LENGTH_SECONDS = 60 * 180 # mins

# Optional: Explicit path to makemkvcon if not in your system PATH
CUSTOM_MAKEMKV_PATH = None
# ---------------------

skip_prompt = False  # Global variable to control skipping the title selection prompt

@dataclass
class DiscTitle:
    title_id: int
    name: str
    filename: str
    duration: str
    chapters: str
    file_size: str
    source: str
    file_size_bytes: int | None = None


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


def scan_disc(makemkv_exe: str, disc_id: str) -> list[DiscTitle]:
    """Scan a disc and return MakeMKV's title IDs, names, and output filenames."""
    result = subprocess.run(
        [makemkv_exe, "-r", "info", disc_id],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"MakeMKV scan failed with exit code {result.returncode}:\n{result.stdout}"
        )

    title_attributes: dict[int, dict[int, str]] = {}
    for line in result.stdout.splitlines():
        if not line.startswith("TINFO:"):
            continue

        try:
            fields = next(
                csv.reader([line.split(":", 1)[1]], escapechar="\\", strict=True)
            )
            title_id, attribute_id = int(fields[0]), int(fields[1])
            value = fields[3]
        except (csv.Error, IndexError, ValueError) as error:
            raise RuntimeError(f"Could not parse MakeMKV title data: {line}") from error

        title_attributes.setdefault(title_id, {})[attribute_id] = value

    titles = []
    for title_id, attributes in sorted(title_attributes.items()):
        name = attributes.get(2, "").strip()
        filename = attributes.get(27, "").strip()
        if name or filename:
            try:
                file_size_bytes = int(attributes.get(11, "").strip())
            except ValueError:
                file_size_bytes = None
            titles.append(
                DiscTitle(
                    title_id=title_id,
                    name=name or filename,
                    filename=filename,
                    duration=attributes.get(9, "").strip(),
                    chapters=attributes.get(8, "").strip(),
                    file_size=attributes.get(10, "").strip(),
                    source=attributes.get(16, "").strip(),
                    file_size_bytes=file_size_bytes,
                )
            )

    if not titles:
        raise RuntimeError(
            "MakeMKV did not report any titles. Scan output:\n" + result.stdout
        )
    return titles


def duration_to_seconds(duration: str) -> int | None:
    parts = duration.split(":")
    if len(parts) not in (2, 3):
        return None

    try:
        values = [int(part) for part in parts]
    except ValueError:
        return None

    if any(value < 0 for value in values) or values[-1] >= 60:
        return None
    if len(values) == 3:
        hours, minutes, seconds = values
        if minutes >= 60:
            return None
        return hours * 3600 + minutes * 60 + seconds

    minutes, seconds = values
    return minutes * 60 + seconds


def _title_picker(
    stdscr, disc_label: str, titles: list[DiscTitle]
) -> list[DiscTitle] | None:
    global skip_prompt
    recommended = [
        title
        for title in titles
        if (duration := duration_to_seconds(title.duration)) is not None
        and duration >= MIN_LENGTH_SECONDS
        and duration <= MAX_LENGTH_SECONDS
    ]
    recommended_ids = {title.title_id for title in recommended}
    optional_count = len(titles) - len(recommended)
    selected_ids: set[int] = set()
    cursor_id = recommended[0].title_id if recommended else None
    cursor_index = 0
    scroll_offset = 0
    show_more = False
    notice = ""
    stdscr.keypad(True)
    if skip_prompt:
        return [
            title for title in titles if title.title_id in recommended_ids
        ]

    has_colors = curses.has_colors()
    if has_colors:
        curses.start_color()
        curses.init_pair(1, curses.COLOR_CYAN, curses.COLOR_BLACK)
        curses.init_pair(2, curses.COLOR_GREEN, curses.COLOR_BLACK)
        curses.init_pair(3, curses.COLOR_YELLOW, curses.COLOR_BLACK)

    def visible_titles() -> list[DiscTitle]:
        return titles if show_more else recommended

    while True:
        stdscr.erase()
        height, width = stdscr.getmaxyx()

        def write_line(row: int, text: str, attribute: int = curses.A_NORMAL):
            if 0 <= row < height and width > 2:
                stdscr.addnstr(row, 1, text, width - 2, attribute)

        if height < 10:
            write_line(0, f"AUTO DISC RIPPER  |  {disc_label}")
            write_line(2, "Resize the terminal to at least 10 rows.")
            write_line(height - 1, "q: cancel")
            stdscr.refresh()
            if stdscr.getch() in (ord("q"), 27):
                return None
            continue

        visible = visible_titles()
        if cursor_id is not None:
            visible_ids = [title.title_id for title in visible]
            if cursor_id in visible_ids:
                cursor_index = visible_ids.index(cursor_id)
            else:
                cursor_index = min(max(0, cursor_index), max(0, len(visible) - 1))
                cursor_id = visible[cursor_index].title_id if visible else None
        else:
            cursor_index = 0

        hidden_selected = len(selected_ids - {title.title_id for title in visible})
        selected_summary = f"Selected: {len(selected_ids)}"
        if hidden_selected:
            selected_summary += f" ({hidden_selected} hidden; press m to review)"

        accent = (
            curses.color_pair(1) | curses.A_BOLD
            if has_colors
            else curses.A_BOLD
        )
        write_line(0, f"AUTO DISC RIPPER  |  {disc_label}", accent)
        write_line(
            1,
            f"Recommended: >= {MIN_LENGTH_SECONDS // 60} min & <= {MAX_LENGTH_SECONDS // 60} min  |  "
            f"{len(recommended)} recommended  |  {optional_count} others",
        )
        write_line(2, selected_summary)
        write_line(3, "-" * (width - 2))
        title_width = max(16, min(40, width - 78))
        write_line(
            4,
            f"{'SEL':<3}  {'STATUS':<13}  {'TITLE':<{title_width}}  "
            f"{'DURATION':>8}  {'CHAPTERS':>8}  {'SIZE':>8}  SOURCE",
            accent,
        )

        footer_top = height - 3
        list_rows = max(0, footer_top - 5)
        if visible:
            if cursor_index < scroll_offset:
                scroll_offset = cursor_index
            elif cursor_index >= scroll_offset + list_rows:
                scroll_offset = cursor_index - list_rows + 1
            scroll_offset = min(
                scroll_offset, max(0, len(visible) - list_rows)
            )

            for row_offset in range(list_rows):
                title_index = scroll_offset + row_offset
                if title_index >= len(visible):
                    break
                title = visible[title_index]
                is_recommended = title.title_id in recommended_ids
                status = "RECOMMENDED" if is_recommended else "OTHER"
                selected_mark = "[x]" if title.title_id in selected_ids else "[ ]"
                duration = title.duration or "unknown"
                chapters = f"{title.chapters} ch" if title.chapters else "-"
                size = title.file_size or "-"
                title_name = title.name[:title_width]
                title_text = (
                    f"{selected_mark:<3}  {status:<13}  "
                    f"{title_name:<{title_width}}  {duration:>8}  "
                    f"{chapters:>8}  {size:>8}  {title.source}"
                )
                if has_colors and title.title_id in selected_ids:
                    attribute = curses.color_pair(2) | curses.A_BOLD
                elif has_colors and not is_recommended:
                    attribute = curses.color_pair(3)
                else:
                    attribute = curses.A_NORMAL
                if title_index == cursor_index:
                    attribute |= curses.A_REVERSE
                write_line(5 + row_offset, title_text, attribute)
        else:
            write_line(
                5,
                "No recommended titles. Press m to show other titles.",
            )
            scroll_offset = 0

        write_line(footer_top, "-" * (width - 2))
        write_line(
            height - 2,
            "[Up]/[Down] move | [Space] select | [a] add recommended | [m] more | [e] export | [q] cancel",
        )
        write_line(height - 1, notice)
        stdscr.refresh()

        key = stdscr.getch()
        if key in (ord("q"), 27):
            return None
        if key in (ord("m"), ord("M")):
            current_id = visible[cursor_index].title_id if visible else None
            show_more = not show_more
            visible = visible_titles()
            visible_ids = [title.title_id for title in visible]
            if current_id in visible_ids:
                cursor_id = current_id
            elif visible:
                cursor_id = visible[min(cursor_index, len(visible) - 1)].title_id
            notice = (
                f"Showing all {len(visible)} titles."
                if show_more
                else "Showing recommended titles only."
            )
            continue
        if key in (ord("a"), ord("A")):
            selected_ids.update(recommended_ids)
            notice = f"All {len(recommended_ids)} recommended titles selected."
            continue
        if key == curses.KEY_UP and visible:
            cursor_index = max(0, cursor_index - 1)
            cursor_id = visible[cursor_index].title_id
            notice = ""
        elif key == curses.KEY_DOWN and visible:
            cursor_index = min(len(visible) - 1, cursor_index + 1)
            cursor_id = visible[cursor_index].title_id
            notice = ""
        elif key in (curses.KEY_PPAGE, curses.KEY_HOME) and visible:
            step = list_rows if key == curses.KEY_PPAGE else len(visible)
            cursor_index = max(0, cursor_index - step)
            cursor_id = visible[cursor_index].title_id
            notice = ""
        elif key in (curses.KEY_NPAGE, curses.KEY_END) and visible:
            step = list_rows if key == curses.KEY_NPAGE else len(visible)
            cursor_index = min(len(visible) - 1, cursor_index + step)
            cursor_id = visible[cursor_index].title_id
            notice = ""
        elif key in (ord(" "), curses.KEY_ENTER, 10, 13) and visible:
            title_id = visible[cursor_index].title_id
            if title_id in selected_ids:
                selected_ids.remove(title_id)
                notice = "Title deselected."
            else:
                selected_ids.add(title_id)
                notice = "Title selected."
        elif key in (ord("e"), ord("E")):
            if selected_ids:
                return [
                    title for title in titles if title.title_id in selected_ids
                ]
            notice = "Select at least one title before exporting."


def pick_titles(
    disc_label: str, titles: list[DiscTitle]
) -> list[DiscTitle] | None:
    return curses.wrapper(_title_picker, disc_label, titles)


def _parse_makemkv_progress_line(
    line: str,
) -> tuple[float | None, float | None, str | None] | None:
    record, separator, values = line.partition(":")
    if not separator or record not in {"PRGV", "PRGC"}:
        return None

    try:
        fields = next(csv.reader([values], escapechar="\\", strict=True))
    except csv.Error:
        return None

    if record == "PRGV":
        try:
            current, total, maximum = (int(value) for value in fields[:3])
        except (ValueError, TypeError):
            return None
        if maximum <= 0:
            return None
        return (
            min(1.0, max(0.0, current / maximum)),
            min(1.0, max(0.0, total / maximum)),
            None,
        )

    if len(fields) >= 3:
        return None, None, fields[2]
    return None


def _parse_makemkv_message(line: str) -> str | None:
    if not line.startswith("MSG:"):
        return None
    try:
        fields = next(
            csv.reader([line.partition(":")[2]], escapechar="\\", strict=True)
        )
    except csv.Error:
        return None
    return fields[3] if len(fields) >= 4 else None


def _format_elapsed(seconds: int) -> str:
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:02}:{minutes:02}:{seconds:02}"
    return f"{minutes:02}:{seconds:02}"


def _title_progress_weights(titles: list[DiscTitle]) -> list[float]:
    sizes = [title.file_size_bytes for title in titles]
    if all(size is not None and size > 0 for size in sizes):
        return [float(size) for size in sizes if size is not None]

    durations = [duration_to_seconds(title.duration) for title in titles]
    if all(duration is not None and duration > 0 for duration in durations):
        return [float(duration) for duration in durations if duration is not None]
    return [1.0] * len(titles)


def _export_progress(
    stdscr,
    makemkv_exe: str,
    titles: list[DiscTitle],
    target_folder: Path,
) -> tuple[list[str], list[str]]:
    stdscr.keypad(True)
    has_colors = curses.has_colors()
    if has_colors:
        curses.start_color()
        curses.init_pair(1, curses.COLOR_CYAN, curses.COLOR_BLACK)
        curses.init_pair(2, curses.COLOR_GREEN, curses.COLOR_BLACK)
        curses.init_pair(3, curses.COLOR_YELLOW, curses.COLOR_BLACK)

    started_at = time.monotonic()
    weights = _title_progress_weights(titles)
    total_weight = sum(weights)
    current_progress = 0.0
    title_total_progress = 0.0
    stage = "Starting MakeMKV..."
    last_message = ""
    failures = []
    failure_details = []

    def render(title_index: int, title: DiscTitle):
        stdscr.erase()
        height, width = stdscr.getmaxyx()

        def write_line(row: int, text: str, attribute: int = curses.A_NORMAL):
            if 0 <= row < height and width > 2:
                stdscr.addnstr(row, 1, text, width - 2, attribute)

        accent = (
            curses.color_pair(1) | curses.A_BOLD
            if has_colors
            else curses.A_BOLD
        )
        success = curses.color_pair(2) if has_colors else curses.A_NORMAL
        highlight = curses.color_pair(3) if has_colors else curses.A_NORMAL
        completed_weight = sum(weights[:title_index])
        overall_progress = (
            completed_weight + title_total_progress * weights[title_index]
        ) / total_weight
        elapsed = int(time.monotonic() - started_at)
        eta = (
            _format_elapsed(int(elapsed * (1 - overall_progress) / overall_progress))
            if overall_progress > 0 and overall_progress < 1
            else "--:--"
        )

        write_line(0, "AUTO DISC RIPPER  |  EXPORTING", accent)
        write_line(1, f"Title {title_index + 1} of {len(titles)}  |  {title.name}")
        write_line(2, f"Stage: {stage}", highlight)
        write_line(3, "-" * (width - 2))
        bar_width = max(8, min(40, width - 24))

        def progress_bar(label: str, progress: float) -> str:
            percent = int(progress * 100 + 0.5)
            filled = int(progress * bar_width + 0.5)
            bar = "#" * filled + "-" * (bar_width - filled)
            return f"{label:<8} [{bar}] {percent:3}%"

        write_line(4, progress_bar("Current", current_progress), success)
        write_line(5, progress_bar("Overall", overall_progress), accent)
        write_line(6, "-" * (width - 2))
        write_line(
            7,
            f"Selected: {len(titles)} titles  |  "
            f"Elapsed: {_format_elapsed(elapsed)}  |  ETA: {eta}",
        )
        write_line(8, f"Saving to: {target_folder}")
        write_line(9, last_message, highlight)
        if height < 11:
            write_line(height - 1, "Resize terminal for full progress details.")
        stdscr.refresh()

    for title_index, title in enumerate(titles):
        current_progress = 0.0
        title_total_progress = 0.0
        stage = "Preparing title..."
        saving_active = False
        cmd = [
            makemkv_exe,
            "-r",
            "--messages=-stdout",
            "--progress=-same",
            "mkv",
            MAKEMKV_DISC,
            str(title.title_id),
            str(target_folder),
        ]
        title_messages = []
        last_message = ""
        render(title_index, title)
        with subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
        ) as process:
            if process.stdout is None:
                raise RuntimeError("MakeMKV output stream was not created.")
            for line in process.stdout:
                parsed = _parse_makemkv_progress_line(line.strip())
                if parsed:
                    progress, total_progress, progress_stage = parsed
                    if progress_stage is not None:
                        saving_active = (
                            progress_stage.strip().casefold()
                            == "saving to mkv file"
                        )
                        if saving_active:
                            stage = progress_stage
                    if (
                        saving_active
                        and progress is not None
                        and total_progress is not None
                    ):
                        current_progress = progress
                        title_total_progress = total_progress
                else:
                    message = _parse_makemkv_message(line.strip())
                    if message:
                        last_message = message
                        title_messages.append(message)
                render(title_index, title)
            return_code = process.wait()

        current_progress = 1.0
        title_total_progress = 1.0
        if return_code != 0:
            failures.append(title.name)
            stage = f"MakeMKV exited with code {return_code}."
            failure_details.extend(
                f"{title.name}: {message}" for message in title_messages
            )
        elif title_index == len(titles) - 1:
            stage = "Export complete."
        else:
            stage = "Title complete."
        render(title_index, title)

    return failures, failure_details


def main():
    global skip_prompt
    global OUTPUT_BASE_DIR
    global MIN_LENGTH_SECONDS
    global MAX_LENGTH_SECONDS
    makemkv_exe = get_makemkv_exe()

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-prompt", action="store_true", help="automatically rips recommended titles without prompting")
    parser.add_argument("--sub-dir", type=str, help="specify a subdirectory under the base output directory for rips")
    parser.add_argument("--min-len", type=int, help="specify the minimum title length in minutes for recommended titles")
    parser.add_argument("--max-len", type=int, help="specify the maximum title length in minutes for recommended titles")
    args = parser.parse_args()
    skip_prompt = args.skip_prompt
    if args.sub_dir:
        if args.sub_dir.startswith("/") or args.sub_dir.startswith("\\"):
            print("Error: --sub-dir should be a relative path, not an absolute path.")
            sys.exit(1)
        OUTPUT_BASE_DIR = Path(OUTPUT_BASE_DIR) / args.sub_dir
    if args.min_len is not None:
        MIN_LENGTH_SECONDS = args.min_len * 60
    if args.max_len is not None:
        MAX_LENGTH_SECONDS = args.max_len * 60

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

                now_str = datetime.now().strftime("%H:%M:%S")
                print(f"[{now_str}] Disc detected: '{label}'")
                print("Scanning disc titles...")
                titles = scan_disc(makemkv_exe, MAKEMKV_DISC)
                selected_titles = pick_titles(label, titles)

                if selected_titles:
                    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                    target_folder = base_dir / f"{safe_name}_{timestamp}"
                    target_folder.mkdir(parents=True, exist_ok=True)
                    failures, failure_details = curses.wrapper(
                        _export_progress,
                        makemkv_exe,
                        selected_titles,
                        target_folder,
                    )

                    if failures:
                        print(
                            "Failed to export: " + ", ".join(failures)
                        )
                        for detail in failure_details:
                            print(f"  {detail}")
                else:
                    print("No titles selected.")

                done_str = datetime.now().strftime("%H:%M:%S")
                print(f"[{done_str}] Finished. Ejecting...\n")

                play_chime()
                eject_drive(DRIVE_ID)

                # Wait so the loop doesn't re-trigger before the tray opens
                time.sleep(10)

            time.sleep(3)

    except KeyboardInterrupt:
        print("\nStopped watching drive.")


if __name__ == "__main__":
    main()
