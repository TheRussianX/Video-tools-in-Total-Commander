import os
import sys
import tkinter as tk
from tkinter import filedialog
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.gridspec as gridspec
from matplotlib.widgets import CheckButtons

DEFAULT_SHOW_RAW = False
DEFAULT_SHOW_AVG = True
DEFAULT_SHOW_WRITE = True
DEFAULT_SHOW_READ = True

# Thresholds for single-layer Blu-ray burn/verify analysis
NORMAL_WOPC_MAX_SEC = 1.9       # Normal Pioneer WOPC/OPC laser recalibration pauses during write
FOCUS_CAL_MAX_GB = 0.35         # Initial TOC/focus calibration & spin-up zone at start of verify
FOCUS_CAL_NORMAL_SEC = 6.5      # Normal duration for initial focus calibration + ramp-up


def get_1x_speed_mbs(media_type):
    """Return 1x transfer rate in MB/s based on optical media type."""
    mt = media_type.upper()
    if "BD" in mt:
        return 4.495  # Blu-ray 1x = 4.495 MB/s (35.96 Mbps)
    if "DVD" in mt:
        return 1.385  # DVD 1x = 1.385 MB/s (11.08 Mbps)
    return 0.150      # CD 1x = 150 KB/s = 0.150 MB/s


def smooth_series(values, window=25):
    """Compute a moving average curve with edge padding so length matches input."""
    arr = np.array(values, dtype=float)
    n = len(arr)
    if n < window or window < 2:
        return arr.copy()
    pad_left = window // 2
    pad_right = window - 1 - pad_left
    padded = np.pad(arr, (pad_left, pad_right), mode="edge")
    kernel = np.ones(window) / float(window)
    return np.convolve(padded, kernel, mode="valid")


def analyze_speed_events(speeds, gbs, sample_sec, drop_threshold_ratio=0.30, trim_start=5, trim_end=5):
    """
    Detect continuous speed dips, separating initial focus calibration (<= 0.35 GB)
    from mid-disc data dips, and compute normalized curve jitter (%).
    """
    n = len(speeds)
    if n <= trim_start + trim_end + 10:
        return {
            "dips": [],
            "focus_dips": [],
            "jitter_pct": 0.0,
        }

    core = np.array(speeds[trim_start : n - trim_end], dtype=float)
    core_gb = np.array(gbs[trim_start : n - trim_end], dtype=float)
    m = len(core)

    win = min(80, max(20, m // 10))
    baseline = np.zeros(m)
    for i in range(m):
        lo = max(0, i - win)
        hi = min(m, i + win + 1)
        baseline[i] = np.percentile(core[lo:hi], 85)

    in_dip = core < (baseline * (1.0 - drop_threshold_ratio))

    data_dips = []
    focus_dips = []
    i = 0
    while i < m:
        if in_dip[i]:
            start = i
            while i < m and in_dip[i]:
                i += 1
            end = i
            dur_sec = round((end - start) * sample_sec, 2)
            local_base = float(np.mean(baseline[start:end]))
            min_spd = float(np.min(core[start:end]))
            mid_gb = float(np.mean(core_gb[start:end]))
            depth_ratio = max(0.0, min(1.0, (local_base - min_spd) / local_base)) if local_base > 0 else 0.0

            dip_obj = {
                "duration_sec": dur_sec,
                "depth_ratio": depth_ratio,
                "min_speed": min_spd,
                "gb": mid_gb,
            }
            if mid_gb <= FOCUS_CAL_MAX_GB:
                focus_dips.append(dip_obj)
            else:
                data_dips.append(dip_obj)
        else:
            i += 1

    clean_speeds = core.copy()
    clean_speeds[in_dip] = baseline[in_dip]

    kernel_size = 11
    if m > kernel_size:
        kernel = np.ones(kernel_size) / kernel_size
        smooth = np.convolve(clean_speeds, kernel, mode="valid")
        pad = kernel_size // 2
        residuals = clean_speeds[pad : pad + len(smooth)] - smooth
        mean_spd = float(np.mean(smooth))
        jitter_pct = round((float(np.std(residuals)) / mean_spd) * 100.0, 2) if mean_spd > 0 else 0.0
    else:
        jitter_pct = 0.0

    return {
        "dips": data_dips,
        "focus_dips": focus_dips,
        "jitter_pct": jitter_pct,
    }


def evaluate_read_curve_anomalies(d):
    """
    Evaluate whether the read/verify curve has critical defects requiring a re-burn (red)
    vs normal firmware behavior (orange).
    """
    vs = np.array(d["verify_speed"], dtype=float)
    if len(vs) < 20:
        return True, ["no verification data"]

    reasons = []
    non_zero = vs[vs > 0]
    if len(non_zero) < 20:
        return True, ["invalid read speed"]

    trim_len = len(non_zero)
    inner_slice = non_zero[8 : max(15, int(trim_len * 0.12))]
    outer_slice = non_zero[min(trim_len - 15, int(trim_len * 0.88)) : max(trim_len - 3, 1)]

    inner_med = float(np.median(inner_slice)) if len(inner_slice) else 0.0
    outer_med = float(np.median(outer_slice)) if len(outer_slice) else 0.0

    if outer_med <= inner_med * 1.15:
        reasons.append("throttled CAV curve")

    if d["verify_max"] > 0 and (d["verify_avg"] / d["verify_max"]) < 0.60:
        reasons.append("low read efficiency")

    if d["verify_dips"] > 0:
        reasons.append(f"{d['verify_dips']} dips/max {d['verify_dip_max_sec']:.1f}s")

    return (len(reasons) > 0), reasons


#-------------------------------------------------------------------------------P2

def parse_ibg_file(filepath):
    """Parse an ImgBurn .ibg graph data file and extract detailed burn/verify metrics."""
    data = {
        "name": os.path.basename(filepath),
        "media_type": "BD-R",
        "disc_id": "Unknown",
        "device": "Unknown",
        "sample_rate_ms": 100.0,
        "write_gb": [],
        "write_speed": [],
        "write_smooth": [],
        "write_buffer": [],
        "verify_gb": [],
        "verify_speed": [],
        "verify_smooth": [],
        "write_avg": 0.0,
        "write_max": 0.0,
        "write_buf_min": 100.0,
        "verify_avg": 0.0,
        "verify_max": 0.0,
        "write_wopc_dips": 0,
        "write_wopc_sec": 0.0,
        "write_abn_dips": 0,
        "write_abn_sec": 0.0,
        "write_abn_max_sec": 0.0,
        "write_jitter": 0.0,
        "verify_focus_sec": 0.0,
        "verify_dips": 0,
        "verify_dip_sec": 0.0,
        "verify_dip_max_sec": 0.0,
        "verify_jitter": 0.0,
        "plot_warnings": [],
        "rank_warnings": [],
    }

    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
        lines = f.readlines()

    section = None
    raw_write = []
    raw_verify = []

    for line in lines:
        line = line.strip()
        if not line:
            continue

        if line.startswith("[") and line.endswith("]"):
            sec_name = line[1:-1].upper()
            if sec_name == "START_CONFIGURATION":
                section = "config"
            elif sec_name == "START_WRITE_GRAPH_VALUES":
                section = "write"
            elif sec_name == "START_VERIFY_GRAPH_VALUES":
                section = "verify"
            else:
                section = None
            continue

        if section == "config" and "=" in line:
            k, v = line.split("=", 1)
            k = k.strip().upper()
            v = v.strip()
            if k == "MEDIA_TYPE":
                data["media_type"] = v
            elif k == "MEDIA_ID":
                data["disc_id"] = v
            elif k == "DEVICE_MAKEMODEL":
                data["device"] = v
            elif k == "SAMPLE_RATE":
                try:
                    data["sample_rate_ms"] = float(v)
                except ValueError:
                    pass

        elif section in ("write", "verify") and "," in line:
            parts = [p.strip() for p in line.split(",")]
            if len(parts) >= 2:
                try:
                    speed_x = float(parts[0])
                    sector = float(parts[1])
                    buf = float(parts[2]) if section == "write" and len(parts) >= 3 else 100.0

                    if section == "write":
                        raw_write.append((sector, speed_x, buf))
                    else:
                        raw_verify.append((sector, speed_x))
                except ValueError:
                    continue

    # Strip leading 0.00 spin-up samples before disc movement begins
    while raw_write and raw_write[0][1] == 0.0:
        raw_write.pop(0)
    while raw_verify and raw_verify[0][1] == 0.0:
        raw_verify.pop(0)

    base_mbs = get_1x_speed_mbs(data["media_type"])
    sector_to_gb = 2048.0 / (1024.0 ** 3)
    sample_sec = data["sample_rate_ms"] / 1000.0

    for sector, speed_x, buf in raw_write:
        data["write_gb"].append(sector * sector_to_gb)
        data["write_speed"].append(speed_x * base_mbs)
        data["write_buffer"].append(buf)

    for sector, speed_x in raw_verify:
        data["verify_gb"].append(sector * sector_to_gb)
        data["verify_speed"].append(speed_x * base_mbs)

    # Analyze Write Phase
    if data["write_speed"]:
        ws = np.array(data["write_speed"])
        non_zero_ws = ws[ws > 0]
        data["write_avg"] = float(np.mean(ws))
        data["write_max"] = float(np.max(non_zero_ws)) if len(non_zero_ws) else 0.0
        data["write_buf_min"] = float(np.min(data["write_buffer"]))
        data["write_smooth"] = smooth_series(ws, window=25)

        w_events = analyze_speed_events(
            ws, data["write_gb"], sample_sec, drop_threshold_ratio=0.25, trim_start=5, trim_end=4
        )
        all_w_dips = w_events["focus_dips"] + w_events["dips"]
        wopc_dips = [x for x in all_w_dips if x["duration_sec"] <= NORMAL_WOPC_MAX_SEC]
        abn_dips = [x for x in all_w_dips if x["duration_sec"] > NORMAL_WOPC_MAX_SEC]

        data["write_wopc_dips"] = len(wopc_dips)
        data["write_wopc_sec"] = round(sum(x["duration_sec"] for x in wopc_dips), 2)
        data["write_abn_dips"] = len(abn_dips)
        data["write_abn_sec"] = round(sum(x["duration_sec"] for x in abn_dips), 2)
        data["write_abn_max_sec"] = round(max((x["duration_sec"] for x in abn_dips), default=0.0), 2)
        data["write_jitter"] = w_events["jitter_pct"]
        data["_write_wopc_list"] = wopc_dips
        data["_write_abn_list"] = abn_dips

    # Analyze Verify Phase
    if data["verify_speed"]:
        vs = np.array(data["verify_speed"])
        non_zero_vs = vs[vs > 0]
        data["verify_avg"] = float(np.mean(vs))
        data["verify_max"] = float(np.max(non_zero_vs)) if len(non_zero_vs) else 0.0
        data["verify_smooth"] = smooth_series(vs, window=25)

        v_events = analyze_speed_events(
            vs, data["verify_gb"], sample_sec, drop_threshold_ratio=0.25, trim_start=5, trim_end=4
        )
        normal_focus = [x for x in v_events["focus_dips"] if x["duration_sec"] <= FOCUS_CAL_NORMAL_SEC]
        abn_focus = [x for x in v_events["focus_dips"] if x["duration_sec"] > FOCUS_CAL_NORMAL_SEC]

        real_v_dips = abn_focus + v_events["dips"]
        data["verify_focus_sec"] = round(sum(x["duration_sec"] for x in normal_focus), 2)
        data["verify_dips"] = len(real_v_dips)
        data["verify_dip_sec"] = round(sum(x["duration_sec"] for x in real_v_dips), 2)
        data["verify_dip_max_sec"] = round(max((x["duration_sec"] for x in real_v_dips), default=0.0), 2)
        data["verify_jitter"] = v_events["jitter_pct"]
        data["_verify_focus_list"] = normal_focus
        data["_verify_dip_list"] = real_v_dips

    # Build Plot Warnings and Ranking Warnings
    plot_w = []
    rank_w = []

    abnormal_curve, curve_reasons = evaluate_read_curve_anomalies(data)
    if abnormal_curve:
        detail = ", ".join(curve_reasons)
        plot_w.append((f"Warning: abnormal read curve ({detail})", "red"))
        rank_w.append((f"abnormal read curve ({detail})", "red"))
    elif data["verify_focus_sec"] > 0:
        plot_w.append((f"Notice: initial focus calibration ({data['verify_focus_sec']:.1f}s)", "orange"))
        rank_w.append((f"focus cal ({data['verify_focus_sec']:.1f}s)", "orange"))

    if data["verify_speed"]:
        vj = data["verify_jitter"]
        if 1.1 < vj <= 1.5:
            plot_w.append((f"Notice: moderate jitter {vj:.2f}% (1.1-1.5%)", "orange"))
            rank_w.append((f"moderate jitter {vj:.2f}%", "orange"))
        elif vj > 1.5:
            plot_w.append((f"Warning: abnormal jitter {vj:.2f}% (> 1.5%)", "red"))
            rank_w.append((f"abnormal jitter {vj:.2f}%", "red"))

    if data["write_abn_dips"] > 0:
        w_str = f"abnormal write curve ({data['write_abn_dips']} dips/max {data['write_abn_max_sec']:.1f}s)"
        plot_w.append((f"Warning: {w_str}", "red"))
        rank_w.append((w_str, "red"))

    data["plot_warnings"] = plot_w
    data["rank_warnings"] = rank_w
    return data

#----------------------------------------------------------P3A

def calculate_ibg_score(d):
    """Calculate a calibrated single-layer Blu-ray burn quality score (0-100)."""
    if not d["write_speed"] and not d["verify_speed"]:
        return 0.0

    score = 100.0

    if not d["verify_speed"]:
        score -= 35.0
    else:
        for dip in d.get("_verify_focus_list", []):
            score -= 0.15 * dip["duration_sec"]

        for dip in d.get("_verify_dip_list", []):
            dur = dip["duration_sec"]
            depth = dip["depth_ratio"]
            score -= (2.5 * depth) + (2.2 * (dur ** 0.8) * depth)

        v_jitter = d["verify_jitter"]
        if 1.1 < v_jitter <= 1.5:
            score -= (v_jitter - 1.1) * 2.0
        elif v_jitter > 1.5:
            score -= 0.8 + (v_jitter - 1.5) * 6.0

        if d["verify_max"] > 0:
            cav_ratio = d["verify_avg"] / d["verify_max"]
            if cav_ratio < 0.62:
                score -= (0.62 - cav_ratio) * 45.0

    for dip in d.get("_write_wopc_list", []):
        dur = dip["duration_sec"]
        score -= 0.05 + 0.10 * (dur ** 0.75)

    for dip in d.get("_write_abn_list", []):
        dur = dip["duration_sec"]
        depth = dip["depth_ratio"]
        score -= (0.8 * depth) + (1.85 * (dur ** 0.75) * depth)

    if d["write_buf_min"] < 90.0:
        score -= (90.0 - d["write_buf_min"]) * 0.25

    return max(0.0, min(100.0, round(score, 1)))


def get_input_files():
    """Retrieve 1 to 3 .ibg file paths from CLI arguments or a file dialog."""
    cli_args = [arg for arg in sys.argv[1:] if os.path.isfile(arg)]

    if cli_args:
        if len(cli_args) > 3:
            print(f"Warning: {len(cli_args)} files passed. Only the first 3 will be analyzed.")
        return cli_args[:3]

    root = tk.Tk()
    root.withdraw()
    filepaths = filedialog.askopenfilenames(
        title="Select 1 to 3 ImgBurn .ibg files",
        filetypes=[("ImgBurn Graph Data", "*.ibg"), ("All files", "*.*")],
    )
    return list(filepaths[:3])


def main():
    filepaths = get_input_files()
    if not filepaths:
        print("No valid .ibg files selected. Exiting.")
        return

    discs = []
    for fp in filepaths:
        info = parse_ibg_file(fp)
        info["score"] = calculate_ibg_score(info)
        discs.append(info)

    num_discs = len(discs)
    ranked = sorted(
        discs,
        key=lambda x: (
            x["score"],
            -x["verify_dip_sec"],
            -x["write_abn_sec"],
            -x["verify_focus_sec"],
            -x["verify_jitter"],
            x["verify_avg"],
        ),
        reverse=True,
    )


    dpi = float(plt.rcParams["figure.dpi"])  # De obicei 100 DPI (1 inch = 100 px)
    has_ranking = num_discs > 1              # Clasamentul apare doar pentru 2 sau 3 discuri

    # Dimensiuni fixe în PIXELI pentru fiecare grafic (axa X și axa Y):
    slot_w_px = 490.0    # Lungimea exactă a axei X (orizontală) în pixeli
    slot_h_px = 450.0    # Înălțimea exactă a axei Y (verticală) în pixeli
    gap_w_px = 116.0     # Spațiul orizontal dintre două grafice

    # Înălțimile fixe în pixeli pentru celelalte elemente și margini:
    warn_h_px = 170.0    # Înălțimea casetei de legendă + avertismente de sub grafic
    rank_h_px = 215.0 if num_discs == 2 else (275.0 if num_discs >= 3 else 0.0)
    gap_h_px = 65.0      # Spațiul vertical dintre rânduri

    left_px = 100.0      # Marginea din stânga
    right_px = 37.0      # Marginea din dreapta
    top_px = 100.0       # Marginea de sus (butoane + titlu)
    bottom_px = 30.0 if not has_ranking else 40.0

    # Calculăm automat dimensiunea totală a ferestrei în pixeli
    fig_w_px = left_px + right_px + (num_discs * slot_w_px) + ((num_discs - 1) * gap_w_px)
    if has_ranking:
        fig_h_px = top_px + bottom_px + slot_h_px + warn_h_px + rank_h_px + (2 * gap_h_px)
    else:
        fig_h_px = top_px + bottom_px + slot_h_px + warn_h_px + gap_h_px

    fig = plt.figure(figsize=(fig_w_px / dpi, fig_h_px / dpi), dpi=dpi)
    fig.canvas.manager.set_window_title("ImgBurn IBG Analyzer - Single-Layer BD Burn Quality")

    # Convertim dimensiunile din pixeli în proporțiile cerute de Matplotlib
    left_frac = left_px / fig_w_px
    right_frac = 1.0 - (right_px / fig_w_px)
    top_frac = 1.0 - (top_px / fig_h_px)
    bottom_frac = bottom_px / fig_h_px

    wspace_frac = gap_w_px / slot_w_px

    if has_ranking:
        avg_row_h_px = (slot_h_px + warn_h_px + rank_h_px) / 3.0
        hspace_frac = gap_h_px / avg_row_h_px
        gs = gridspec.GridSpec(
            3, num_discs,
            height_ratios=[slot_h_px, warn_h_px, rank_h_px],
            hspace=hspace_frac,
            wspace=wspace_frac
        )
    else:
        avg_row_h_px = (slot_h_px + warn_h_px) / 2.0
        hspace_frac = gap_h_px / avg_row_h_px
        gs = gridspec.GridSpec(
            2, 1,
            height_ratios=[slot_h_px, warn_h_px],
            hspace=hspace_frac
        )



    global_max_speed = max(
        [max(d["write_max"], d["verify_max"]) for d in discs] + [10.0]
    ) * 1.10

    plot_artists = []

    for idx, d in enumerate(discs):
        # Row 0: Speed Graph
        ax = fig.add_subplot(gs[0, idx])
        disc_artists = {
            "write_raw": [],
            "write_avg": [],
            "read_raw": [],
            "read_avg": [],
        }

        if d["write_speed"]:
            # Raw data: consecutive points connected p1-p2-p3... with point markers
            raw_w, = ax.plot(
                d["write_gb"], d["write_speed"],
                color="#1a75ff", linewidth=0.9,
                marker="o", markersize=1.0, markerfacecolor="#0052cc",
                alpha=0.85, label="Write Raw", zorder=2
            )
            # Smoothed moving average curve
            avg_w, = ax.plot(
                d["write_gb"], d["write_smooth"],
                color="#003d99", linewidth=1.0, label="Write Avg", visible=False, zorder=3
            )
            disc_artists["write_raw"].append(raw_w)
            disc_artists["write_avg"].append(avg_w)

        if d["verify_speed"]:
            raw_v, = ax.plot(
                d["verify_gb"], d["verify_speed"],
                color="#29a329", linewidth=0.9,
                marker="o", markersize=1.0, markerfacecolor="#196619",
                alpha=0.85, label="Verify Raw", zorder=2
            )
            avg_v, = ax.plot(
                d["verify_gb"], d["verify_smooth"],
                color="#004d00", linewidth=1.0, label="Verify Avg", visible=False, zorder=3
            )
            disc_artists["read_raw"].append(raw_v)
            disc_artists["read_avg"].append(avg_v)


        plot_artists.append(disc_artists)

        ax.set_ylim(0, global_max_speed)

        ax.set_xlim(left=0)
        ax.xaxis.set_major_formatter(plt.FormatStrFormatter("%.2g"))

        
        ax.set_title(
            f"Disc {idx + 1}: {d['name']}\n"
            f"[{d['media_type']} | {d['disc_id']}] — Score: {d['score']:.1f}/100",
            fontsize=9.8, fontweight="bold"
        )
        ax.set_xlabel("Data Written / Verified (GB)", fontsize=8.8)
        ax.set_ylabel("Speed (MB/s)", fontsize=8.8)
        ax.grid(True, linestyle="--", alpha=0.5)
        
#-------------------------------------------------------------------------------------P3B

        # Row 1: Legend bar + Single-line Warning Box directly BELOW each graph
        ax_sub = fig.add_subplot(gs[1, idx])
        ax_sub.axis("off")

        legend_text = (
            f"Write Avg: {d['write_avg']:.2f} MB/s  |  "
            f"Verify Avg: {d['verify_avg']:.2f} MB/s (Jitter: {d['verify_jitter']:.2f}%)"
        )
        ax_sub.add_patch(
            plt.Rectangle(
                (0.0, 0.72), 1.0, 0.25,
                transform=ax_sub.transAxes,
                facecolor="#eef5fc", edgecolor="#99badd", linewidth=0.9, zorder=0
            )
        )
        ax_sub.text(
            0.5, 0.845, legend_text,
            transform=ax_sub.transAxes,
            fontsize=7.8, fontweight="bold", color="#103050",
            va="center", ha="center"
        )

        if d["plot_warnings"]:
            has_red = any(lvl == "red" for _, lvl in d["plot_warnings"])
            box_bg = "#fff2f2" if has_red else "#fff7eb"
            box_edge = "#cc0000" if has_red else "#d95f02"

            ax_sub.add_patch(
                plt.Rectangle(
                    (0.0, 0.02), 1.0, 0.65,
                    transform=ax_sub.transAxes,
                    facecolor=box_bg, edgecolor=box_edge, linewidth=1.0, zorder=0
                )
            )

            wy = 0.59
            for w_text, w_lvl in d["plot_warnings"]:
                txt_color = "#cc0000" if w_lvl == "red" else "#d95f02"
                ax_sub.text(
                    0.025, wy, w_text,
                    transform=ax_sub.transAxes,
                    fontsize=7.7, fontweight="bold", color=txt_color,
                    va="top", ha="left"
                )
                wy -= 0.20
        else:
            ax_sub.add_patch(
                plt.Rectangle(
                    (0.0, 0.02), 1.0, 0.65,
                    transform=ax_sub.transAxes,
                    facecolor="#f2fbf4", edgecolor="#2e8b57", linewidth=1.0, zorder=0
                )
            )
            ax_sub.text(
                0.5, 0.345, "OK: Optimal burn & read curves",
                transform=ax_sub.transAxes,
                fontsize=8.0, fontweight="bold", color="#1e7e34",
                va="center", ha="center"
            )

    # Row 2: Overall Ranking Summary Table (doar pentru 2 sau 3 discuri)
    if has_ranking:
        ax_rank = fig.add_subplot(gs[2, :])
        ax_rank.axis("off")

        ax_rank.add_patch(
            plt.Rectangle(
                (0.005, 0.02), 0.99, 0.96,
                transform=ax_rank.transAxes,
                facecolor="#f0f4f8", edgecolor="#b0c4de", linewidth=1.2, zorder=0
            )
        )

        header = "DISC QUALITY RANKING (WEIGHTED BY SCORE, READ DIPS, ABNORMAL WRITE DIPS & JITTER):"
        ax_rank.text(
            0.018, 0.92 if num_discs == 3 else 0.90, header,
            transform=ax_rank.transAxes,
            fontsize=9.0, fontweight="bold", family="monospace", va="top", color="#1a2530"
        )

        rank_labels = ["RANK 1 (Best)", "RANK 2       ", "RANK 3       "]
        y_pos = 0.78 if num_discs == 3 else 0.73
        step = 0.255 if num_discs == 3 else 0.365
        indent_x = 0.018 + (16 * 0.0049 if num_discs == 3 else 16 * 0.0074)
        char_w = 0.00485 if num_discs == 3 else 0.0073

        for i, d in enumerate(ranked):
            prefix = f"{rank_labels[i]} | "
            # Rândul 1: Nume disc + Scor + Viteze medii
            line_1 = (
                f"{prefix}{d['name']:<22} | Score: {d['score']:>5.1f}/100 | "
                f"Write Avg: {d['write_avg']:>5.2f} MB/s | Verify Avg: {d['verify_avg']:>5.2f} MB/s"
            )
            ax_rank.text(
                0.018, y_pos, line_1,
                transform=ax_rank.transAxes,
                fontsize=8.3, fontweight="bold", family="monospace", va="top", color="#111111"
            )
            y_pos -= (0.072 if num_discs == 3 else 0.105)

            # Rândul 2: Detalii tehnice (WOPC, Dips, Focus, Jitter)
            line_2 = (
                f"WOPC: {d['write_wopc_dips']} | Write Abn: {d['write_abn_dips']}/{d['write_abn_sec']:.1f}s | "
                f"Read Dips: {d['verify_dips']}/{d['verify_dip_sec']:.1f}s | "
                f"Focus: {d['verify_focus_sec']:.1f}s | Jitter: {d['verify_jitter']:>4.2f}%"
            )
            ax_rank.text(
                indent_x, y_pos, line_2,
                transform=ax_rank.transAxes,
                fontsize=8.0, family="monospace", va="top", color="#334155"
            )
            y_pos -= (0.068 if num_discs == 3 else 0.098)

            # Rândul 3 (opțional): Avertismente colorate
            if d["rank_warnings"]:
                has_red = any(lvl == "red" for _, lvl in d["rank_warnings"])
                lead_label = "Warning: " if has_red else "Notice: "
                lead_color = "#cc0000" if has_red else "#d95f02"

                ax_rank.text(
                    indent_x, y_pos, lead_label,
                    transform=ax_rank.transAxes,
                    fontsize=8.0, fontweight="bold", family="monospace", va="top", color=lead_color
                )
                cur_x = indent_x + len(lead_label) * char_w

                for idx_w, (w_text, w_lvl) in enumerate(d["rank_warnings"]):
                    txt_color = "#cc0000" if w_lvl == "red" else "#d95f02"
                    sep = " | " if idx_w < len(d["rank_warnings"]) - 1 else ""
                    chunk = w_text + sep
                    ax_rank.text(
                        cur_x, y_pos, chunk,
                        transform=ax_rank.transAxes,
                        fontsize=8.0, fontweight="bold", family="monospace", va="top", color=txt_color
                    )
                    cur_x += len(chunk) * char_w

                y_pos -= (step - (0.140 if num_discs == 3 else 0.203))
            else:
                y_pos -= (step - (0.155 if num_discs == 3 else 0.220))



    # Horizontal side-by-side CheckBox controls in top-left corner (single row)
    # Aplicăm exact marginile în pixeli (stânga, dreapta, sus, jos)
    plt.subplots_adjust(top=top_frac, bottom=bottom_frac, left=left_frac, right=right_frac)

    # Funcție ajutătoare care poziționează butoanele direct în pixeli față de marginea de sus
    def btn_rect_px(x_px, w_px):
        btn_h_px = 36.0
        y_px = fig_h_px - 55.0
        return [x_px / fig_w_px, y_px / fig_h_px, w_px / fig_w_px, btn_h_px / fig_h_px]

    ax_chk_raw = plt.axes(btn_rect_px(100, 135), facecolor="#f4f7fa")
    chk_raw = CheckButtons(ax_chk_raw, ["Raw graph"], [DEFAULT_SHOW_RAW])
    chk_raw.labels[0].set_fontsize(8.5)
    chk_raw.labels[0].set_fontweight("bold")

    ax_chk_avg = plt.axes(btn_rect_px(242, 145), facecolor="#f4f7fa")
    chk_avg = CheckButtons(ax_chk_avg, ["Smooth Avg"], [DEFAULT_SHOW_AVG])
    chk_avg.labels[0].set_fontsize(8.5)
    chk_avg.labels[0].set_fontweight("bold")

    ax_chk_write = plt.axes(btn_rect_px(400, 105), facecolor="#eef5fc")
    chk_write = CheckButtons(ax_chk_write, ["Write"], [DEFAULT_SHOW_WRITE])
    chk_write.labels[0].set_fontsize(8.5)
    chk_write.labels[0].set_fontweight("bold")
    chk_write.labels[0].set_color("#003d99")

    ax_chk_read = plt.axes(btn_rect_px(512, 105), facecolor="#f2fbf4")
    chk_read = CheckButtons(ax_chk_read, ["Read"], [DEFAULT_SHOW_READ])
    chk_read.labels[0].set_fontsize(8.5)
    chk_read.labels[0].set_fontweight("bold")
    chk_read.labels[0].set_color("#004d00")


    def on_toggle(label):
        raw_visible = chk_raw.get_status()[0]
        avg_visible = chk_avg.get_status()[0]
        write_visible = chk_write.get_status()[0]
        read_visible = chk_read.get_status()[0]

        for disc_art in plot_artists:
            for art in disc_art["write_raw"]:
                art.set_visible(raw_visible and write_visible)
            for art in disc_art["write_avg"]:
                art.set_visible(avg_visible and write_visible)
            for art in disc_art["read_raw"]:
                art.set_visible(raw_visible and read_visible)
            for art in disc_art["read_avg"]:
                art.set_visible(avg_visible and read_visible)
        fig.canvas.draw_idle()

    chk_raw.on_clicked(on_toggle)
    chk_avg.on_clicked(on_toggle)
    chk_write.on_clicked(on_toggle)
    chk_read.on_clicked(on_toggle)
    on_toggle(None)  # Sincronizează automat vizibilitatea liniilor cu starea CheckBox-urilor
    plt.show()



if __name__ == "__main__":
    main()

