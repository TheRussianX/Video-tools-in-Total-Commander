"""
Sony PlayMemories Home (PMB) XAVC-S Trimmer & Combiner Launcher
Optimized for standalone compilation (PyInstaller / Nuitka).

================================================================================
PLAYMEMORIES HOME CONTENTINFO XML SPECIFICATION
================================================================================
PMBVideoTrimming.exe and PMBVideoCombining.exe accept an Apple Property List
(.plist) XML file via the `/input <xml_path>` command-line argument.

Root & Group Structure:
- XMLFileType (string): Must be "ContentInfoXML".
- SourceApp (string): Usually "Browser" to mimic the main PMB gallery.
- DatabaseID (string): GUID of the PMB database.
- ContentsGroupList (array): Contains dicts representing clip groups.
  - GroupName (string): Group name ("_combined" or first clip name).
  - ContentsList (array): List of <dict> elements, one per video file.

Clip Dictionary Keys (<dict> inside ContentsList):
- AspectX / AspectY (integer): Display aspect ratio (e.g., 16 and 9).
- CameraMetaType (integer): Camera metadata type flag (0 for standard XAVC-S).
- ContentId (integer): Arbitrary unique integer ID per item in the XML list.
- ContentType (integer): Internal PMB media type ID (537071875 = XAVC-S MP4).
- FileTypes (array<integer>): Array containing the ContentType integer.
- Files (array<string>): Full XML-escaped file path(s) to the MP4 clip.
- FolderID (integer): Internal PMB folder reference ID (e.g., 24).
- DateTimeCreated / DateTimeModefied / DateTimeOriginal (real):
    OLE Automation Date (floating-point days since Dec 30, 1899).
    Note: "DateTimeModefied" is intentionally misspelled to match Sony's schema.
- Duration (real): Exact clip duration in seconds (float).
- ImageWidth / ImageHeight (integer): Video resolution (3840x2160 or 1920x1080).
- CaptureFps / FormatFps / FrameRate (integer):
    Sony PMB uses internal enumerated integer codes instead of raw FPS values:
      * 8 = 25 fps (PAL 4K & 1080p)
      * 6 = 50 fps (PAL 1080p)
      * 4 = 100 fps (PAL 1080p High Frame Rate)
- Hash (string): 63-byte hex signature containing "VIDEO" (564944454F) and
    "XAVC" (58415643) magic bytes. Static valid hash works for external tools.
- Is3D / IsMVC / IsUserDefined3D (boolean): Stereoscopic flags (<false/>).
- Make / Model (string): Camera manufacturer and model ("SONY", "FDR-AX53").
- Ranking / Rating (integer): User star rating / ranking metadata (0).
- Selected / Visible (boolean): UI state flags (<true/>).
================================================================================
"""

import os
import re
import sys
import time
import struct
import ctypes
import tempfile
import subprocess
import configparser
from datetime import datetime
from xml.sax.saxutils import escape


def show_error_and_exit(title, message, exit_code=1):
    """Displays a native Windows error MessageBox and exits."""
    ctypes.windll.user32.MessageBoxW(0, message, title, 0x10)
    sys.exit(exit_code)


def get_app_directory():
    """Returns the directory containing the script or compiled executable."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def load_pmb_folder():
    """Reads PMB_FOLDER from tc_Sony_edit.ini next to the executable/script."""
    app_dir = get_app_directory()
    ini_path = os.path.join(app_dir, "tc_Sony_edit.ini")

    if not os.path.isfile(ini_path):
        show_error_and_exit(
            "Configuration Missing",
            f"Configuration file not found:\n{ini_path}\n\n"
            "Create 'tc_Sony_edit.ini' with a [Settings] section and PMB_FOLDER path."
        )

    config = configparser.ConfigParser()
    try:
        config.read(ini_path, encoding="utf-8")
    except Exception as exc:
        show_error_and_exit(
            "Configuration Error",
            f"Failed to parse configuration file:\n{ini_path}\n\nError: {exc}"
        )

    pmb_folder = None
    if config.has_option("Settings", "PMB_FOLDER"):
        pmb_folder = config.get("Settings", "PMB_FOLDER").strip().strip('"')
    else:
        for section in config.sections():
            if config.has_option(section, "PMB_FOLDER"):
                pmb_folder = config.get(section, "PMB_FOLDER").strip().strip('"')
                break

    if not pmb_folder:
        show_error_and_exit(
            "Configuration Error",
            f"'PMB_FOLDER' key is missing or empty in:\n{ini_path}\n\n"
            "Example:\n[Settings]\nPMB_FOLDER=D:\\Portable x86\\PlayMemories Home"
        )

    if not os.path.isdir(pmb_folder):
        show_error_and_exit(
            "Invalid Directory",
            f"The configured PlayMemories Home directory does not exist:\n{pmb_folder}"
        )

    return pmb_folder


def iter_atoms(f, end_pos):
    """Yields (atom_type, data_offset, atom_end) for ISO BMFF atoms."""
    while f.tell() < end_pos:
        pos = f.tell()
        header = f.read(8)
        if len(header) < 8:
            break
        size, atom_type = struct.unpack(">I4s", header)
        if size == 1:
            ext = f.read(8)
            if len(ext) < 8:
                break
            size = struct.unpack(">Q", ext)[0]
            hdr_len = 16
        elif size == 0:
            size = end_pos - pos
            hdr_len = 8
        else:
            hdr_len = 8

        if size < hdr_len:
            break
        atom_end = pos + size
        yield atom_type, f.tell(), atom_end
        f.seek(atom_end)
def parse_video_trak(f, trak_end):
    """Extracts (is_video, width, height, fps) from a single MP4 trak atom."""
    trak_w, trak_h = 0, 0
    is_video = False
    mdia_ts, sample_delta = 0, 0

    for trak_type, _, sub_end in iter_atoms(f, trak_end):
        if trak_type == b"tkhd":
            version = struct.unpack(">B", f.read(1))[0]
            f.read(3)
            skip_bytes = (32 if version == 1 else 20) + 16 + 36
            f.seek(skip_bytes, 1)
            w_fixed, h_fixed = struct.unpack(">II", f.read(8))
            trak_w = w_fixed >> 16
            trak_h = h_fixed >> 16
        elif trak_type == b"mdia":
            for mdia_type, _, mdia_end in iter_atoms(f, sub_end):
                if mdia_type == b"mdhd":
                    version = struct.unpack(">B", f.read(1))[0]
                    f.read(3)
                    f.seek(16 if version == 1 else 8, 1)
                    mdia_ts = struct.unpack(">I", f.read(4))[0]
                elif mdia_type == b"hdlr":
                    f.seek(8, 1)
                    if f.read(4) == b"vide":
                        is_video = True
                elif mdia_type == b"minf":
                    for minf_type, _, minf_end in iter_atoms(f, mdia_end):
                        if minf_type == b"stbl":
                            for stbl_type, _, _ in iter_atoms(f, minf_end):
                                if stbl_type == b"stts":
                                    f.seek(4, 1)
                                    if struct.unpack(">I", f.read(4))[0] > 0:
                                        _, sample_delta = struct.unpack(">II", f.read(8))

    fps = (mdia_ts / float(sample_delta)) if (mdia_ts > 0 and sample_delta > 0) else 25.0
    return is_video, trak_w, trak_h, fps


def get_mp4_metadata(filepath):
    """Extracts duration, width, height, and Sony PMB FPS code (8, 6, or 4)."""
    duration, width, height, actual_fps = 10.0, 1920, 1080, 25.0
    try:
        file_size = os.path.getsize(filepath)
        with open(filepath, "rb") as f:
            for top_type, _, top_end in iter_atoms(f, file_size):
                if top_type == b"moov":
                    for moov_type, _, moov_end in iter_atoms(f, top_end):
                        if moov_type == b"mvhd":
                            version = struct.unpack(">B", f.read(1))[0]
                            f.read(3)
                            if version == 1:
                                f.read(16)
                                timescale, dur = struct.unpack(">IQ", f.read(12))
                            else:
                                f.read(8)
                                timescale, dur = struct.unpack(">II", f.read(8))
                            if timescale > 0:
                                duration = dur / float(timescale)
                        elif moov_type == b"trak":
                            is_vid, w, h, fps = parse_video_trak(f, moov_end)
                            if is_vid and w > 0 and h > 0:
                                width, height, actual_fps = w, h, fps
                    break
    except Exception:
        pass

    if actual_fps >= 75.0:
        pmb_fps_code = 4   # 100 fps
    elif actual_fps >= 37.5:
        pmb_fps_code = 6   # 50 fps
    else:
        pmb_fps_code = 8   # 25 fps

    return duration, width, height, pmb_fps_code


def get_ole_date_from_filename_or_stat(filepath):
    """Extracts OLE Automation Date from ExifTool filename or file mtime."""
    fname = os.path.basename(filepath)
    match = re.search(r"(\d{4})-(\d{2})-(\d{2})__(\d{2})\.(\d{2})\.(\d{2})", fname)
    if match:
        dt = datetime(*map(int, match.groups()))
        delta = dt - datetime(1899, 12, 30)
        return delta.days + (delta.seconds / 86400.0)

    ts = os.path.getmtime(filepath)
    local_tm = time.localtime(ts)
    utc_offset = local_tm.tm_gmtoff if hasattr(local_tm, "tm_gmtoff") else -time.timezone
    return (ts + utc_offset) / 86400.0 + 25569.0


def maximize_process_window(pid, timeout=5.0):
    """Finds the visible top-level window belonging to `pid` and maximizes it."""
    user32 = ctypes.windll.user32
    end_time = time.time() + timeout
    found = False

    def enum_windows_callback(hwnd, lParam):
        nonlocal found
        if user32.IsWindowVisible(hwnd):
            window_pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
            if window_pid.value == pid:
                user32.ShowWindow(hwnd, 3)  # 3 = SW_MAXIMIZE
                found = True
                return False
        return True

    EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    callback = EnumWindowsProc(enum_windows_callback)

    while time.time() < end_time and not found:
        user32.EnumWindows(callback, 0)
        if not found:
            time.sleep(0.1)


def main():
    pmb_folder = load_pmb_folder()

    if len(sys.argv) < 3:
        show_error_and_exit(
            "Invalid Arguments",
            "Usage:\ntc_Sony_edit.exe <trim|combine|auto> <file1.mp4> [file2.mp4 ...]"
        )

    mode = sys.argv[1].strip().lower()
    valid_files = [f.strip('"') for f in sys.argv[2:] if os.path.isfile(f.strip('"'))]

    if not valid_files:
        show_error_and_exit("No Valid Files", "None of the specified video files could be found.")

    valid_files.sort(key=lambda p: os.path.basename(p).lower())

    if mode == "auto":
        mode = "combine" if len(valid_files) > 1 else "trim"

    if mode == "trim":
        valid_files = valid_files[:1]
    elif mode != "combine":
        show_error_and_exit("Invalid Mode", f"Unsupported mode: '{mode}'. Use trim, combine, or auto.")

    items_xml = []
    content_id = 1587
    folders_to_watch = set()

    for clean_path in valid_files:
        folders_to_watch.add(os.path.dirname(os.path.abspath(clean_path)))
        duration, width, height, fps_code = get_mp4_metadata(clean_path)
        ole_date = get_ole_date_from_filename_or_stat(clean_path)

        item = f"""                <dict>
                    <key>AspectX</key><integer>16</integer>
                    <key>AspectY</key><integer>9</integer>
                    <key>CameraMetaType</key><integer>0</integer>
                    <key>CaptureFps</key><integer>{fps_code}</integer>
                    <key>ContentId</key><integer>{content_id}</integer>
                    <key>ContentType</key><integer>537071875</integer>
                    <key>DateTimeCreated</key><real>{ole_date:.15f}</real>
                    <key>DateTimeModefied</key><real>{ole_date:.15f}</real>
                    <key>DateTimeOriginal</key><real>{ole_date:.15f}</real>
                    <key>Duration</key><real>{duration:.15f}</real>
                    <key>FileTypes</key><array><integer>537071875</integer></array>
                    <key>Files</key><array><string>{escape(clean_path)}</string></array>
                    <key>FolderID</key><integer>24</integer>
                    <key>FormatFps</key><integer>{fps_code}</integer>
                    <key>FrameRate</key><integer>{fps_code}</integer>
                    <key>Hash</key><string>00030000564944454FD594E9CA1C6653FE9E0EE5767F08D99949447790317AAD568B801EE8B637A1D3D736B7D6AE71EB53584156430000000008000000000000</string>
                    <key>ImageHeight</key><integer>{height}</integer>
                    <key>ImageWidth</key><integer>{width}</integer>
                    <key>Is3D</key><false/>
                    <key>IsMVC</key><false/>
                    <key>IsUserDefined3D</key><false/>
                    <key>Make</key><string>SONY</string>
                    <key>Model</key><string>FDR-AX53</string>
                    <key>Ranking</key><integer>0</integer>
                    <key>Rating</key><integer>0</integer>
                    <key>Selected</key><true/>
                    <key>Visible</key><true/>
                </dict>"""
        items_xml.append(item)
        content_id += 1

    group_name = "_combined" if mode == "combine" else escape(os.path.splitext(os.path.basename(valid_files[0]))[0])
    xml_path = os.path.join(tempfile.gettempdir(), f"pmb_custom_{mode}.xml")

    full_xml = f"""<?xml version="1.0" encoding="utf-8"?>
<plist version="1.0">
<dict>
    <key>ContentsGroupList</key>
    <array>
        <dict>
            <key>ContentsList</key>
            <array>
{chr(10).join(items_xml)}
            </array>
            <key>GroupName</key><string>{group_name}</string>
        </dict>
    </array>
    <key>DatabaseID</key><string>{{06FCCD97-559B-41F0-9D84-DAED96BA91C2}}</string>
    <key>SourceApp</key><string>Browser</string>
    <key>XMLFileType</key><string>ContentInfoXML</string>
</dict>
</plist>
"""

    with open(xml_path, "w", encoding="utf-8") as xml_file:
        xml_file.write(full_xml)

    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startupinfo.wShowWindow = 3

    exe_name = "PMBVideoTrimming.exe" if mode == "trim" else "PMBVideoCombining.exe"
    exe_path = os.path.join(pmb_folder, exe_name)
    if not os.path.isfile(exe_path):
        show_error_and_exit("Executable Not Found", f"Could not find {exe_name} in:\n{pmb_folder}")

    args = [exe_path, "/browser", "/modd", "/input", xml_path] if mode == "trim" else [exe_path, "/browser", "/input", xml_path]
    proc = subprocess.Popen(args, startupinfo=startupinfo)

    if mode == "trim":
        maximize_process_window(proc.pid)

    proc.wait()

    for folder in folders_to_watch:
        try:
            for fname in os.listdir(folder):
                if fname.lower().endswith(".modd"):
                    try:
                        os.remove(os.path.join(folder, fname))
                    except OSError:
                        pass
        except OSError:
            pass


if __name__ == "__main__":
    main()
