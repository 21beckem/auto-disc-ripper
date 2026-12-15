## Installation

**Windows**

```bash
winget install MakeMKV
python -m pip install windows-curses
```

**Ubuntu**

```bash
sudo add-apt-repository ppa:heyarje/makemkv-beta
sudo apt update
sudo apt install makemkv-bin makemkv-oss
```

## MakeMKV Key

If only ripping standard DVDs, you can skip this step.

If ripping anything else (for instance, Blu-ray, UHD, HD-DVD, or BDAV), use

Check [here](https://forum.makemkv.com/forum/viewtopic.php?t=1053) for the latest beta key, or the most recent info about how to get a key.

Open the MakeMKV GUI once and enter this Key under **Help** > **Register**

## Usage

```bash
python autorip.py
```

When a disc is detected, the script scans and lists its titles. Titles at or
above the recommended 40-minute minimum are shown first; press `m` to include
shorter or unknown-duration titles. Use the arrow keys to move, Space or Enter
to select/deselect titles, or press `a` to add all recommended titles to the
selection. Press `e` to export the selection. The list shows duration, chapter
count, file size, and source when MakeMKV provides them. Press `q` to skip the
disc. During export, a themed progress screen shows the active title's progress,
overall progress across the selected titles, the current MakeMKV stage, elapsed
time, and an estimated time remaining. Progress bars track only the "Saving to
MKV file" stage; overall progress is weighted by MakeMKV's reported file sizes
in bytes (falling back to title durations if a size is unavailable).
