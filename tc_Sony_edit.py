import os
import re
import sys
import time
import struct
import ctypes
import tempfile
import subprocess
from datetime import datetime
from xml.sax.saxutils import escape

PMB_FOLDER = r"d:\Portable x86\PlayMemories Home"

def get_mp4_duration(filepath):
    """Extrage durata exacta din atomul mvhd (chiar si cand moov e la finalul fisierului)."""
    try:
        with open(filepath, "rb") as f:
            file_size = os.path.getsize(filepath)
            while f.tell() < file_size:
                header = f.read(8)
                if len(header) < 8:
                    break
                atom_size, atom_type = struct.unpack(">I4s", header)
                if atom_size == 1:
                    ext_header = f.read(8)
                    if len(ext_header) < 8:
                        break
                    atom_size = struct.unpack(">Q", ext_header)[0]
                    header_len = 16
                elif atom_size == 0:
                    atom_size = file_size - f.tell() + 8
                    header_len = 8
                else:
                    header_len = 8

                if atom_type == b"moov":
                    moov_end = f.tell() + (atom_size - header_len)
                    while f.tell() < moov_end:
                        sub_header = f.read(8)
                        if len(sub_header) < 8:
                            break
                        sub_size, sub_type = struct.unpack(">I4s", sub_header)
                        if sub_type == b"mvhd":
                            version = struct.unpack(">B", f.read(1))[0]
                            f.read(3)
                            if version == 1:
                                f.read(16)
                                timescale, duration = struct.unpack(">IQ", f.read(12))
                            else:
                                f.read(8)
                                timescale, duration = struct.unpack(">II", f.read(8))
                            if timescale > 0:
                                return duration / float(timescale)
                            break
                        else:
                            if sub_size < 8:
                                break
                            f.seek(sub_size - 8, 1)
                    break
                else:
                    if atom_size < header_len:
                        break
                    f.seek(atom_size - header_len, 1)
    except Exception:
        pass
    return 10.0

def get_ole_date_from_filename_or_stat(filepath):
    """Extrage data din formatul ExifTool (YYYY-MM-DD__HH.MM.SS) si o converteste in OLE Date."""
    fname = os.path.basename(filepath)
    match = re.search(r"(\d{4})-(\d{2})-(\d{2})__(\d{2})\.(\d{2})\.(\d{2})", fname)
    if match:
        dt = datetime(*map(int, match.groups()))
        ole_epoch = datetime(1899, 12, 30)
        delta = dt - ole_epoch
        return delta.days + (delta.seconds / 86400.0)
    
    ts = os.path.getmtime(filepath)
    utc_offset = time.localtime(ts).tm_gmtoff if hasattr(time.localtime(ts), 'tm_gmtoff') else -time.timezone
    return (ts + utc_offset) / 86400.0 + 25569.0

def maximize_process_window(pid, timeout=5.0):
    user32 = ctypes.windll.user32
    SW_MAXIMIZE = 3
    end_time = time.time() + timeout
    found = False

    def enum_windows_callback(hwnd, lParam):
        nonlocal found
        if user32.IsWindowVisible(hwnd):
            window_pid = ctypes.c_ulong()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(window_pid))
            if window_pid.value == pid:
                user32.ShowWindow(hwnd, SW_MAXIMIZE)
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
    if len(sys.argv) < 3:
        sys.exit(1)

    mode = next(iter(sys.argv[1:]), "").lower()
    raw_files = sys.argv[2:]

    valid_files = []
    for f in raw_files:
        clean_path = f.strip('"')
        if os.path.isfile(clean_path):
            valid_files.append(clean_path)

    if not valid_files:
        sys.exit(1)

    valid_files.sort(key=lambda p: os.path.basename(p).lower())

    if mode == "auto":
        mode = "combine" if len(valid_files) > 1 else "trim"

    if mode == "trim":
        valid_files = valid_files[:1]

    items_xml = []
    content_id = 1587
    folders_to_watch = set()

    for clean_path in valid_files:
        folders_to_watch.add(os.path.dirname(os.path.abspath(clean_path)))
        escaped_path = escape(clean_path)
        
        duration = get_mp4_duration(clean_path)
        ole_date = get_ole_date_from_filename_or_stat(clean_path)

        item = f"""                <dict>
                    <key>AspectX</key><integer>16</integer>
                    <key>AspectY</key><integer>9</integer>
                    <key>CameraMetaType</key><integer>0</integer>
                    <key>CaptureFps</key><integer>8</integer>
                    <key>ContentId</key><integer>{content_id}</integer>
                    <key>ContentType</key><integer>537071875</integer>
                    <key>DateTimeCreated</key><real>{ole_date:.15f}</real>
                    <key>DateTimeModefied</key><real>{ole_date:.15f}</real>
                    <key>DateTimeOriginal</key><real>{ole_date:.15f}</real>
                    <key>Duration</key><real>{duration:.15f}</real>
                    <key>FileTypes</key><array><integer>537071875</integer></array>
                    <key>Files</key><array><string>{escaped_path}</string></array>
                    <key>FolderID</key><integer>24</integer>
                    <key>FormatFps</key><integer>8</integer>
                    <key>FrameRate</key><integer>8</integer>
                    <key>Hash</key><string>00030000564944454FD594E9CA1C6653FE9E0EE5767F08D99949447790317AAD568B801EE8B637A1D3D736B7D6AE71EB53584156430000000008000000000000</string>
                    <key>ImageHeight</key><integer>2160</integer>
                    <key>ImageWidth</key><integer>3840</integer>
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
            <key>GroupName</key><string>_combined</string>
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

    if mode == "trim":
        exe_path = os.path.join(PMB_FOLDER, "PMBVideoTrimming.exe")
        args = [exe_path, "/browser", "/modd", "/input", xml_path]
    elif mode == "combine":
        exe_path = os.path.join(PMB_FOLDER, "PMBVideoCombining.exe")
        args = [exe_path, "/browser", "/input", xml_path]
    else:
        sys.exit(1)

    proc = subprocess.Popen(args, startupinfo=startupinfo)

    if mode == "trim":
        maximize_process_window(proc.pid)

    proc.wait()

    for folder in folders_to_watch:
        for fname in os.listdir(folder):
            if fname.lower().endswith(".modd"):
                try:
                    os.remove(os.path.join(folder, fname))
                except OSError:
                    pass

if __name__ == "__main__":
    main()
