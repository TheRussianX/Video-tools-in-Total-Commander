import configparser
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext, ttk

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))

INI_PATH = os.path.join(APP_DIR, "ffmpeg_join.ini")
DEFAULT_FFMPEG = r"d:\Portable x64\FFMpeg\bin\ffmpeg.exe"
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
VALID_EXTS = (".mp4", ".m4v", ".mov")

AUDIO_MODES = [
    "Direct Stream Copy (no conversion)",
    "Auto (Copy AAC / PCM->AAC)",
    "Force AAC",
]


def natural_sort_key(filepath):
    name = os.path.basename(filepath)
    return [
        int(text) if text.isdigit() else text.lower()
        for text in re.split(r"(\d+)", name)
    ]


class FFmpegJoinGUI:

    def __init__(self, root, initial_files=None):
        self.root = root
        self.root.title("FFmpeg Lossless MP4 Joiner (Sony / GoPro / Panasonic)")
        self.root.geometry("840x660")
        self.root.minsize(740, 560)

        self.files = []
        self.load_config()
        self.setup_ui()

        if initial_files:
            self.load_initial_files(initial_files)

    def load_config(self):
        cfg = configparser.ConfigParser()
        if os.path.isfile(INI_PATH):
            cfg.read(INI_PATH, encoding="utf-8")

        default_ff = DEFAULT_FFMPEG
        local_ff = os.path.join(APP_DIR, "ffmpeg.exe")
        if not os.path.isfile(default_ff):
            if os.path.isfile(local_ff):
                default_ff = local_ff
            elif shutil.which("ffmpeg"):
                default_ff = shutil.which("ffmpeg")

        self.ffmpeg_path = cfg.get(
            "Tools", "ffmpeg_path", fallback=default_ff
        )
        self.last_in_dir = cfg.get("Paths", "last_in_dir", fallback="")
        self.last_out_dir = cfg.get("Paths", "last_out_dir", fallback="")
        self.saved_audio_mode = cfg.get(
            "Audio", "audio_mode", fallback=AUDIO_MODES[0]
        )
        if self.saved_audio_mode not in AUDIO_MODES:
            self.saved_audio_mode = AUDIO_MODES[0]
        self.saved_aac_bitrate = cfg.get(
            "Audio", "aac_bitrate", fallback="192k"
        )

        if not os.path.isfile(INI_PATH):
            self.save_config()

    def save_config(self):
        cfg = configparser.ConfigParser()
        cfg["Tools"] = {"ffmpeg_path": self.ffmpeg_path}
        cfg["Paths"] = {
            "last_in_dir": self.last_in_dir,
            "last_out_dir": self.last_out_dir,
        }
        audio_mode = (
            self.audio_mode_var.get()
            if hasattr(self, "audio_mode_var")
            else self.saved_audio_mode
        )
        aac_bitrate = (
            self.aac_bitrate_var.get()
            if hasattr(self, "aac_bitrate_var")
            else self.saved_aac_bitrate
        )
        cfg["Audio"] = {
            "audio_mode": audio_mode,
            "aac_bitrate": aac_bitrate,
        }
        try:
            with open(INI_PATH, "w", encoding="utf-8") as f:
                cfg.write(f)
        except Exception:
            pass

    def get_ffprobe_path(self):
        return os.path.join(os.path.dirname(self.ffmpeg_path), "ffprobe.exe")

    def setup_ui(self):
        # --- 1. File List ---
        list_frame = ttk.LabelFrame(
            self.root, text="1. MP4 Files to Join (in order)", padding=10
        )
        list_frame.pack(fill="both", expand=True, padx=10, pady=5)

        left_box = ttk.Frame(list_frame)
        left_box.pack(side="left", fill="both", expand=True)

        self.listbox = tk.Listbox(
            left_box, selectmode=tk.EXTENDED, font=("Segoe UI", 9)
        )
        scrollbar = ttk.Scrollbar(
            left_box, orient="vertical", command=self.listbox.yview
        )
        self.listbox.configure(yscrollcommand=scrollbar.set)

        self.listbox.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        btn_col = ttk.Frame(list_frame)
        btn_col.pack(side="right", fill="y", padx=(10, 0))

        ttk.Button(
            btn_col, text="+ Add MP4...", command=self.add_files
        ).pack(fill="x", pady=2)
        ttk.Button(
            btn_col, text="Sort A → Z", command=self.sort_files
        ).pack(fill="x", pady=2)
        ttk.Separator(btn_col, orient="horizontal").pack(fill="x", pady=6)
        ttk.Button(btn_col, text="▲ Move Up", command=self.move_up).pack(
            fill="x", pady=2
        )
        ttk.Button(btn_col, text="▼ Move Down", command=self.move_down).pack(
            fill="x", pady=2
        )
        ttk.Separator(btn_col, orient="horizontal").pack(fill="x", pady=6)
        ttk.Button(
            btn_col, text="Remove Selected", command=self.remove_selected
        ).pack(fill="x", pady=2)
        ttk.Button(btn_col, text="Clear All", command=self.clear_all).pack(
            fill="x", pady=2
        )

#---------------------------------------------------P2

        # --- 2. Track Options, Audio & Output ---
        opt_frame = ttk.LabelFrame(
            self.root, text="2. Options & Output File", padding=10
        )
        opt_frame.pack(fill="x", padx=10, pady=5)

        self.only_av_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            opt_frame,
            text="Keep Video + Audio only (ignore camera telemetry like Sony rtmd / GoPro gpmd - recommended)",
            variable=self.only_av_var,
        ).pack(anchor="w", pady=(0, 8))

        aud_row = ttk.Frame(opt_frame)
        aud_row.pack(fill="x", pady=(0, 8))

        ttk.Label(aud_row, text="Audio Mode (Video always Copy):").pack(
            side="left", padx=(0, 8)
        )

        self.audio_mode_var = tk.StringVar(value=self.saved_audio_mode)
        self.audio_combo = ttk.Combobox(
            aud_row,
            textvariable=self.audio_mode_var,
            values=AUDIO_MODES,
            state="readonly",
            width=32,
        )
        self.audio_combo.pack(side="left", padx=(0, 10))
        self.audio_combo.bind(
            "<<ComboboxSelected>>", lambda e: self.save_config()
        )

        ttk.Label(aud_row, text="AAC Bitrate:").pack(side="left", padx=(0, 5))
        self.aac_bitrate_var = tk.StringVar(value=self.saved_aac_bitrate)
        self.aac_combo = ttk.Combobox(
            aud_row,
            textvariable=self.aac_bitrate_var,
            values=["128k", "160k", "192k", "256k", "320k"],
            width=8,
        )
        self.aac_combo.pack(side="left")
        self.aac_combo.bind(
            "<<ComboboxSelected>>", lambda e: self.save_config()
        )

        out_row = ttk.Frame(opt_frame)
        out_row.pack(fill="x")

        ttk.Label(out_row, text="Save As:").pack(side="left", padx=(0, 8))
        self.out_var = tk.StringVar()
        ttk.Entry(out_row, textvariable=self.out_var).pack(
            side="left", fill="x", expand=True, padx=(0, 5)
        )
        ttk.Button(
            out_row, text="Browse...", command=self.browse_output
        ).pack(side="left")

        # --- 3. Start Button, Progress & Log ---
        self.btn_join = ttk.Button(
            self.root,
            text="▶ Check Compatibility & Join Files (FFmpeg)",
            command=self.start_join,
        )
        self.btn_join.pack(fill="x", padx=10, pady=5, ipady=6)

        self.progress = ttk.Progressbar(self.root, mode="indeterminate")
        self.progress.pack(fill="x", padx=10, pady=(0, 5))

        log_frame = ttk.LabelFrame(self.root, text="Execution Log", padding=5)
        log_frame.pack(fill="both", expand=False, padx=10, pady=(0, 10))

        self.log_text = scrolledtext.ScrolledText(
            log_frame, height=8, state="disabled", font=("Consolas", 9)
        )
        self.log_text.pack(fill="both", expand=True)

    def log(self, msg):
        self.log_text.configure(state="normal")
        self.log_text.insert(tk.END, msg + "\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state="disabled")

    def refresh_listbox(self):
        self.listbox.delete(0, tk.END)
        for idx, fp in enumerate(self.files, start=1):
            self.listbox.insert(
                tk.END, f"{idx:02d}.  {os.path.basename(fp)}   ({fp})"
            )

    def load_initial_files(self, paths):
        valid = []
        for p in paths:
            norm_p = os.path.normpath(p)
            if os.path.isfile(norm_p) and norm_p.lower().endswith(VALID_EXTS):
                if norm_p not in valid:
                    valid.append(norm_p)

        if not valid:
            return

        self.files = sorted(valid, key=natural_sort_key)
        self.refresh_listbox()

        first_dir = os.path.dirname(self.files[0])
        self.last_in_dir = first_dir
        self.save_config()

        out_dir = (
            self.last_out_dir
            if os.path.isdir(self.last_out_dir)
            else first_dir
        )
        self.out_var.set(os.path.join(out_dir, "joined_output.mp4"))
        self.log(
            f"[Info] Loaded {len(self.files)} file(s) from command line."
        )

    def add_files(self):
        init_dir = (
            self.last_in_dir if os.path.isdir(self.last_in_dir) else None
        )
        paths = filedialog.askopenfilenames(
            title="Select MP4 Files to Join",
            initialdir=init_dir,
            filetypes=[
                ("MP4/MOV Files", "*.mp4 *.m4v *.mov"),
                ("All Files", "*.*"),
            ],
        )
        if not paths:
            return

        self.last_in_dir = os.path.dirname(paths[0])
        self.save_config()

        for p in paths:
            norm_p = os.path.normpath(p)
            if norm_p not in self.files:
                self.files.append(norm_p)
        self.files.sort(key=natural_sort_key)
        self.refresh_listbox()

        if not self.out_var.get() and self.files:
            out_dir = (
                self.last_out_dir
                if os.path.isdir(self.last_out_dir)
                else self.last_in_dir
            )
            self.out_var.set(os.path.join(out_dir, "joined_output.mp4"))

        self.log(f"[Info] Total files in list: {len(self.files)}")

    def sort_files(self):
        self.files.sort(key=natural_sort_key)
        self.refresh_listbox()

    def move_up(self):
        sel = self.listbox.curselection()
        if not sel or sel[0] == 0:
            return
        idx = sel[0]
        self.files[idx - 1], self.files[idx] = (
            self.files[idx],
            self.files[idx - 1],
        )
        self.refresh_listbox()
        self.listbox.selection_set(idx - 1)

    def move_down(self):
        sel = self.listbox.curselection()
        if not sel or sel[0] >= len(self.files) - 1:
            return
        idx = sel[0]
        self.files[idx + 1], self.files[idx] = (
            self.files[idx],
            self.files[idx + 1],
        )
        self.refresh_listbox()
        self.listbox.selection_set(idx + 1)

    def remove_selected(self):
        for idx in reversed(self.listbox.curselection()):
            del self.files[idx]
        self.refresh_listbox()

    def clear_all(self):
        self.files.clear()
        self.refresh_listbox()
        self.out_var.set("")

    def browse_output(self):
        init_dir = (
            self.last_out_dir if os.path.isdir(self.last_out_dir) else None
        )
        out = filedialog.asksaveasfilename(
            title="Save Joined File",
            initialdir=init_dir,
            defaultextension=".mp4",
            filetypes=[("MP4 File", "*.mp4"), ("MOV File", "*.mov")],
        )
        if out:
            self.out_var.set(out)
            self.last_out_dir = os.path.dirname(out)
            self.save_config()

#---------------------------------------P3

    def inspect_with_ffprobe(self, filepath):
        """Extract exact Video + Audio parameters using ffprobe (JSON)."""
        info = {
            "v_codec": None,
            "v_profile": None,
            "v_pix_fmt": None,
            "v_res": None,
            "v_fps": None,
            "has_audio": False,
            "a_codec": None,
            "a_channels": None,
            "a_rate": None,
            "a_sample_fmt": None,
        }
        ffprobe = self.get_ffprobe_path()
        try:
            res = subprocess.run(
                [
                    ffprobe,
                    "-v",
                    "quiet",
                    "-print_format",
                    "json",
                    "-show_streams",
                    filepath,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=NO_WINDOW,
            )
            data = json.loads(res.stdout)
            for s in data.get("streams", []):
                stype = s.get("codec_type")
                if stype == "video" and not info["v_codec"]:
                    info["v_codec"] = s.get("codec_name")
                    info["v_profile"] = s.get("profile")
                    info["v_pix_fmt"] = s.get("pix_fmt")
                    w, h = s.get("width"), s.get("height")
                    if w and h:
                        info["v_res"] = f"{w}x{h}"
                    info["v_fps"] = s.get("r_frame_rate")

                elif stype == "audio" and not info["has_audio"]:
                    info["has_audio"] = True
                    info["a_codec"] = s.get("codec_name")
                    info["a_channels"] = s.get("channels")
                    info["a_rate"] = s.get("sample_rate")
                    info["a_sample_fmt"] = s.get("sample_fmt")
        except Exception as e:
            err_msg = f"[Warning] ffprobe error on {os.path.basename(filepath)}: {e}"
            self.log(err_msg)
        return info

    def start_join(self):
        if not os.path.isfile(self.ffmpeg_path):
            messagebox.showerror(
                "Error", f"Cannot find ffmpeg.exe at:\n{self.ffmpeg_path}"
            )
            return

        if not os.path.isfile(self.get_ffprobe_path()):
            messagebox.showerror(
                "Error",
                f"Cannot find ffprobe.exe next to ffmpeg.exe:\n{self.get_ffprobe_path()}",
            )
            return

        if len(self.files) < 2:
            messagebox.showwarning(
                "Warning", "Please add at least 2 MP4 files to join!"
            )
            return

        out_file = self.out_var.get().strip()
        if not out_file:
            messagebox.showwarning(
                "Warning", "Please specify a destination filename!"
            )
            return

        out_dir = os.path.dirname(out_file)
        if out_dir:
            self.last_out_dir = out_dir
        self.save_config()

        audio_mode = self.audio_mode_var.get()
        aac_bitrate = self.aac_bitrate_var.get().strip()

        self.btn_join.configure(state="disabled")
        self.progress.start(12)
        self.log("-" * 50)
        self.log("⏳ Starting file analysis with FFprobe...")

        threading.Thread(
            target=self.process_join_worker,
            args=(list(self.files), out_file, audio_mode, aac_bitrate),
            daemon=True,
        ).start()
    def process_join_worker(self, file_list, out_file, audio_mode, aac_bitrate):
        temp_dir = None
        try:
            total = len(file_list)
            specs = []
            for i, fp in enumerate(file_list, start=1):
                self.root.after(
                    0,
                    lambda idx=i, name=os.path.basename(fp): self.log(
                        f"[{idx}/{total}] Inspecting: {name}"
                    ),
                )
                specs.append((fp, self.inspect_with_ffprobe(fp)))

            ref_fp, ref = specs[ 0 ]
            mismatches = []
            checks = [
                ("v_codec", "Video Codec"),
                ("v_profile", "Video Profile"),
                ("v_pix_fmt", "Pixel Format / Bit-depth"),
                ("v_res", "Resolution"),
                ("v_fps", "Framerate (FPS)"),
                ("has_audio", "Audio Presence"),
                ("a_codec", "Audio Codec"),
                ("a_channels", "Audio Channels"),
                ("a_rate", "Audio Sample Rate"),
            ]

            for fp, cur in specs[1:]:
                diffs = []
                for key, label in checks:
                    if ref[key] != cur[key]:
                        diffs.append(
                            f"{label}: [{cur[key]}] instead of [{ref[key]}]"
                        )
                if diffs:
                    mismatches.append(
                        f"• {os.path.basename(fp)}:\n    "
                        + "\n    ".join(diffs)
                    )

            if mismatches:
                decision = {"ok": False}
                ev = threading.Event()
                details = "\n".join(mismatches)

                def ask_user():
                    decision["ok"] = messagebox.askyesno(
                        "Warning - Mismatched Parameters Detected!",
                        f"Reference ({os.path.basename(ref_fp)}):\n"
                        f"Video: {ref['v_codec']} ({ref['v_profile']}) | {ref['v_res']} @ {ref['v_fps']} FPS\n"
                        f"Audio: {ref['a_codec']} | {ref['a_channels']}ch @ {ref['a_rate']}Hz\n\n"
                        f"Differences found:\n{details}\n\n"
                        f"Continue anyway?",
                        icon="warning",
                    )
                    ev.set()

                self.root.after(0, ask_user)
                ev.wait()
                if not decision["ok"]:
                    self.root.after(
                        0,
                        lambda: self.log("[Canceled] Join aborted by user."),
                    )
                    return

            temp_dir = tempfile.mkdtemp(prefix="ffmpeg_join_")
            list_txt = os.path.join(temp_dir, "concat_list.txt")
            with open(list_txt, "w", encoding="utf-8") as lf:
                for fp, _ in specs:
                    safe_fp = fp.replace("\\", "/").replace("'", "'\\''")
                    lf.write(f"file '{safe_fp}'\n")

            is_pcm = ref["a_codec"] and ref["a_codec"].startswith("pcm_")
            final_out = out_file

            cmd = [
                self.ffmpeg_path,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                list_txt,
            ]

            if self.only_av_var.get():
                cmd.extend(["-map", "0:v", "-map", "0:a?"])
            else:
                cmd.extend(["-map", "0"])

            cmd.extend(["-c:v", "copy"])

            if not ref["has_audio"]:
                pass
            elif audio_mode == "Direct Stream Copy (no conversion)":
                cmd.extend(["-c:a", "copy"])
                if is_pcm and final_out.lower().endswith(".mp4"):
                    final_out = os.path.splitext(final_out)[ 0 ] + ".mov"
                    self.root.after(
                        0,
                        lambda: self.log(
                            "[Info] PCM detected with Stream Copy -> saving automatically as .MOV for compatibility."
                        ),
                    )
            elif audio_mode == "Force AAC" or (
                audio_mode == "Auto (Copy AAC / PCM->AAC)" and is_pcm
            ):
                cmd.extend(["-c:a", "aac", "-b:a", aac_bitrate])
                self.root.after(
                    0,
                    lambda: self.log(
                        f"[Audio] Video Copy + converting Audio to AAC ({aac_bitrate})..."
                    ),
                )
            else:
                cmd.extend(["-c:a", "copy"])
                self.root.after(
                    0,
                    lambda: self.log(
                        "[Audio] Video Copy + Audio Stream Copy (100% lossless)..."
                    ),
                )

            cmd.extend(["-movflags", "+faststart"])
            cmd.append(final_out)

            self.root.after(
                0,
                lambda: self.log(
                    f"[FFmpeg] Joining {total} files into: {os.path.basename(final_out)}..."
                ),
            )

            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=NO_WINDOW,
            )

            buf = ""
            while True:
                ch = process.stdout.read(1)
                if not ch and process.poll() is not None:
                    break
                if ch in ("\r", "\n"):
                    line = buf.strip()
                    if line and (
                        "time=" in line or "Error" in line or "Invalid" in line
                    ):
                        self.root.after(0, self.log, line)
                    buf = ""
                else:
                    buf += ch

            process.wait()
            if process.returncode == 0:
                self.root.after(
                    0, lambda: self.log("✅ Join completed successfully!")
                )
                self.root.after(
                    0,
                    lambda: messagebox.showinfo(
                        "Success",
                        f"Files were joined successfully!\n\nOutput:\n{final_out}",
                    ),
                )
            else:
                self.root.after(
                    0,
                    lambda: self.log(
                        f"❌ FFmpeg error (exit code {process.returncode})."
                    ),
                )
        except Exception as e:
            err_msg = f"❌ Exception: {str(e)}"
            self.root.after(0, lambda msg=err_msg: self.log(msg))
        finally:
            if temp_dir and os.path.isdir(temp_dir):
                shutil.rmtree(temp_dir, ignore_errors=True)
            self.root.after(0, self.progress.stop)
            self.root.after(0, lambda: self.btn_join.configure(state="normal"))


if __name__ == "__main__":
    root = tk.Tk()
    style = ttk.Style()
    if "clam" in style.theme_names():
        style.theme_use("clam")
    app = FFmpegJoinGUI(root, initial_files=sys.argv[1:])
    root.mainloop()
