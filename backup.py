import json
import math
import os
import shutil
import subprocess
import tempfile
import threading
import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from tkinter import filedialog, messagebox
from tkinter import ttk

from PIL import Image, ImageDraw, ImageFont

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".avi", ".wmv", ".flv", ".webm", ".m4v"}
DEFAULT_OUTPUT_FOLDER = "Video Summaries"
MAX_WORKERS_CAP = 32
GRID_COLS = 5
GRID_ROWS = 5
THUMB_COUNT = GRID_COLS * GRID_ROWS
CELL_WIDTH = 320
CELL_HEIGHT = 180
PADDING = 10
HEADER_HEIGHT = 190


def collect_videos(input_dir, recursive):
    videos = []
    if recursive:
        for root, _, files in os.walk(input_dir):
            for name in files:
                if Path(name).suffix.lower() in VIDEO_EXTENSIONS:
                    videos.append(os.path.join(root, name))
    else:
        for name in os.listdir(input_dir):
            full = os.path.join(input_dir, name)
            if os.path.isfile(full) and Path(name).suffix.lower() in VIDEO_EXTENSIONS:
                videos.append(full)
    return sorted(videos)


def run_cmd(args, timeout=None):
    return subprocess.run(args, capture_output=True, text=True, timeout=timeout)


def probe_video(video_path):
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        video_path,
    ]
    result = run_cmd(cmd)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or "ffprobe failed")
    data = json.loads(result.stdout)
    streams = data.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
    format_data = data.get("format", {})
    duration = float(format_data.get("duration", 0.0) or 0.0)
    size_bytes = int(format_data.get("size", 0) or 0)
    width = int(video_stream.get("width", 0) or 0)
    height = int(video_stream.get("height", 0) or 0)
    codec = video_stream.get("codec_name", "unknown")
    return {
        "duration": duration,
        "size_bytes": size_bytes,
        "width": width,
        "height": height,
        "codec": codec,
    }


def format_duration(seconds):
    if seconds <= 0:
        return "unknown"
    total = int(round(seconds))
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def format_size(size_bytes):
    if size_bytes <= 0:
        return "unknown"
    mb = size_bytes / (1024 * 1024)
    if mb < 1024:
        return f"{mb:.1f} MB"
    gb = mb / 1024
    return f"{gb:.2f} GB"


def format_clock(seconds):
    total = max(0, int(round(seconds)))
    h = total // 3600
    m = (total % 3600) // 60
    s = total % 60
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def thumb_timestamps(duration, count):
    if duration <= 0:
        return [0.0] * count
    start = duration * 0.02
    end = duration * 0.98
    if end <= start:
        end = duration
    return [start + (end - start) * ((i + 1) / (count + 1)) for i in range(count)]


def extract_frame(video_path, timestamp, output_path, use_cuda):
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{timestamp:.3f}"]
    if use_cuda:
        cmd += ["-hwaccel", "cuda"]
    cmd += [
        "-i",
        video_path,
        "-frames:v",
        "1",
        "-q:v",
        "2",
        output_path,
    ]
    try:
        result = run_cmd(cmd, timeout=90)
    except subprocess.TimeoutExpired:
        if use_cuda:
            extract_frame(video_path, timestamp, output_path, use_cuda=False)
            return
        raise RuntimeError("ffmpeg frame extraction timed out")
    if result.returncode != 0:
        if use_cuda:
            extract_frame(video_path, timestamp, output_path, use_cuda=False)
            return
        raise RuntimeError(result.stderr.strip() or "ffmpeg frame extraction failed")


def draw_thumbnail(canvas, frame_path, x, y):
    with Image.open(frame_path) as frame:
        frame = frame.convert("RGB")
        frame.thumbnail((CELL_WIDTH, CELL_HEIGHT), Image.Resampling.LANCZOS)
        tile = Image.new("RGB", (CELL_WIDTH, CELL_HEIGHT), color=(20, 20, 20))
        ox = (CELL_WIDTH - frame.width) // 2
        oy = (CELL_HEIGHT - frame.height) // 2
        tile.paste(frame, (ox, oy))
        canvas.paste(tile, (x, y))


def load_font(size):
    for candidate in ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            pass
    return ImageFont.load_default()


def make_contact_sheet(video_path, output_file, use_cuda):
    info = probe_video(video_path)
    timestamps = thumb_timestamps(info["duration"], THUMB_COUNT)

    width = PADDING + GRID_COLS * (CELL_WIDTH + PADDING)
    height = HEADER_HEIGHT + PADDING + GRID_ROWS * (CELL_HEIGHT + PADDING)
    image = Image.new("RGB", (width, height), color=(30, 30, 30))
    draw = ImageDraw.Draw(image)
    title_font = load_font(46)
    meta_font = load_font(30)

    name = Path(video_path).name
    meta_line_1 = f"File: {name}"
    meta_line_2 = (
        f"Duration: {format_duration(info['duration'])}    "
        f"Resolution: {info['width']}x{info['height']}    "
        f"Size: {format_size(info['size_bytes'])}    "
        f"Codec: {info['codec']}"
    )

    draw.rectangle((0, 0, width, HEADER_HEIGHT), fill=(12, 12, 12))
    draw.text((PADDING, 16), meta_line_1, fill=(245, 245, 245), font=title_font)
    draw.text((PADDING, 92), meta_line_2, fill=(200, 200, 200), font=meta_font)

    with tempfile.TemporaryDirectory(prefix="vidsum_") as temp_dir:
        for idx, ts in enumerate(timestamps):
            frame_file = os.path.join(temp_dir, f"f_{idx:02d}.jpg")
            extract_frame(video_path, ts, frame_file, use_cuda)
            col = idx % GRID_COLS
            row = idx // GRID_COLS
            x = PADDING + col * (CELL_WIDTH + PADDING)
            y = HEADER_HEIGHT + PADDING + row * (CELL_HEIGHT + PADDING)
            draw_thumbnail(image, frame_file, x, y)

    image.save(output_file, quality=92)


def safe_output_path(video_path, input_dir, output_dir):
    rel = Path(video_path).relative_to(input_dir)
    stem = rel.stem
    rel_parent = rel.parent
    target_dir = Path(output_dir) / rel_parent
    target_dir.mkdir(parents=True, exist_ok=True)
    return str(target_dir / f"{stem}_summary.jpg")


def auto_output_path(video_path):
    video = Path(video_path)
    target_dir = video.parent / DEFAULT_OUTPUT_FOLDER
    target_dir.mkdir(parents=True, exist_ok=True)
    return str(target_dir / f"{video.stem}_summary.jpg")


def process_videos(input_dir, output_dir, recursive, use_auto_output, workers, use_cuda, set_status, on_done):
    try:
        if not use_auto_output:
            os.makedirs(output_dir, exist_ok=True)
        videos = collect_videos(input_dir, recursive)
        if not videos:
            on_done("No video files found.", False)
            return

        failures = []
        success = 0
        total = len(videos)
        run_start = time.perf_counter()
        progress_lock = threading.Lock()
        started = 0
        completed = 0
        stop_status = threading.Event()
        set_status(f"Starting {total} video(s) with {workers} worker(s)...")

        def status_ticker():
            while not stop_status.is_set():
                with progress_lock:
                    started_now = started
                    done_now = completed
                elapsed = time.perf_counter() - run_start
                avg = (elapsed / done_now) if done_now else 0.0
                eta = avg * (total - done_now) if done_now else 0.0
                set_status(
                    f"Started {started_now}/{total}  |  Done {done_now}/{total}"
                    f"  |  Elapsed {format_clock(elapsed)}"
                    f"  |  ETA {format_clock(eta)}"
                )
                stop_status.wait(0.5)

        ticker = threading.Thread(target=status_ticker, daemon=True)
        ticker.start()

        def run_one(video):
            with progress_lock:
                nonlocal started
                started += 1
            out_path = auto_output_path(video) if use_auto_output else safe_output_path(video, input_dir, output_dir)
            try:
                make_contact_sheet(video, out_path, use_cuda)
                return video, None
            except Exception as exc:
                return video, str(exc)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(run_one, video): video for video in videos}
            for future in as_completed(futures):
                video, err = future.result()
                if err:
                    failures.append((video, err))
                else:
                    success += 1
                with progress_lock:
                    completed += 1

        stop_status.set()
        ticker.join(timeout=0.2)

        elapsed_total = time.perf_counter() - run_start
        avg_per_video = elapsed_total / total if total else 0.0
        videos_per_min = (success / elapsed_total) * 60 if elapsed_total > 0 else 0.0
        frames_per_sec = (success * THUMB_COUNT) / elapsed_total if elapsed_total > 0 else 0.0
        stats = (
            "Benchmark Stats:\n"
            f"Elapsed: {format_clock(elapsed_total)} ({elapsed_total:.2f}s)\n"
            f"Videos: {success}/{total} (failed: {len(failures)})\n"
            f"Avg per video: {avg_per_video:.2f}s\n"
            f"Throughput: {videos_per_min:.2f} videos/min, {frames_per_sec:.2f} frames/s\n"
            f"Workers: {workers}, CUDA decode: {'on' if use_cuda else 'off'}"
        )
        if failures:
            first_video, first_error = failures[0]
            message = (
                f"Finished with errors.\nSuccess: {success}/{total}\n\n"
                f"First failed file:\n{first_video}\n\n{first_error}\n\n{stats}"
            )
            on_done(message, False)
        else:
            if use_auto_output:
                on_done(
                    f"Done. Created {success} summary image(s).\n"
                    f"Auto output folder name: {DEFAULT_OUTPUT_FOLDER}\n\n{stats}",
                    True,
                )
            else:
                on_done(f"Done. Created {success} summary image(s).\n\n{stats}", True)
    except Exception as exc:
        on_done(f"Unexpected error:\n{exc}", False)


def main():
    root = tk.Tk()
    root.title("Video Summary Image Maker")
    root.geometry("920x360")
    root.minsize(860, 340)
    root.configure(bg="#121417")

    style = ttk.Style(root)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(".", font=("Segoe UI", 11))
    style.configure("Header.TLabel", font=("Segoe UI Semibold", 18))
    style.configure("SubHeader.TLabel", font=("Segoe UI", 10))
    style.configure("Input.TLabel", font=("Segoe UI", 11, "bold"))
    style.configure("Muted.TLabel", font=("Segoe UI", 10))
    style.configure("Accent.TButton", padding=(14, 8), font=("Segoe UI Semibold", 10))
    style.configure("Secondary.TButton", padding=(12, 8), font=("Segoe UI", 10))
    style.configure("App.TCheckbutton", font=("Segoe UI", 10))
    style.configure("HeaderSwitch.TCheckbutton", font=("Segoe UI", 10))

    input_var = tk.StringVar()
    output_var = tk.StringVar()
    recurse_var = tk.BooleanVar(value=False)
    status_var = tk.StringVar(value="Ready")
    light_mode_var = tk.BooleanVar(value=False)
    cpu_count = os.cpu_count() or 8
    default_workers = min(MAX_WORKERS_CAP, max(1, min(10, cpu_count)))
    workers_var = tk.IntVar(value=default_workers)
    cuda_var = tk.BooleanVar(value=False)

    def apply_theme():
        light = light_mode_var.get()
        if light:
            bg, panel, panel_alt = "#F3F6FA", "#FFFFFF", "#EEF2F7"
            fg, muted, accent, accent_active, border = "#0F1720", "#4A5A6A", "#1678FF", "#3A94FF", "#CDD5DF"
            secondary_active, disabled_bg, disabled_fg = "#E4EAF2", "#D8DEE7", "#738193"
            accent_fg = "#FFFFFF"
        else:
            bg, panel, panel_alt = "#121417", "#1A1F24", "#15191E"
            fg, muted, accent, accent_active, border = "#E6EDF3", "#9DA7B1", "#4AA3FF", "#6DB5FF", "#2A313A"
            secondary_active, disabled_bg, disabled_fg = "#20262D", "#2E3A45", "#7D8895"
            accent_fg = "#0B1B2E"

        root.configure(bg=bg)
        style.configure(".", background=bg, foreground=fg)
        style.configure("App.TFrame", background=bg)
        style.configure("Card.TFrame", background=panel)
        style.configure("Input.TLabel", background=panel, foreground=fg)
        style.configure("Muted.TLabel", background=panel, foreground=muted)
        style.configure("Header.TLabel", background=bg, foreground=fg)
        style.configure("SubHeader.TLabel", background=bg, foreground=muted)
        style.configure("App.TCheckbutton", background=panel, foreground=fg)
        style.configure("HeaderSwitch.TCheckbutton", background=bg, foreground=muted)
        style.map("App.TCheckbutton", foreground=[("disabled", disabled_fg)])
        style.map("HeaderSwitch.TCheckbutton", foreground=[("active", fg)])
        style.configure(
            "TEntry",
            fieldbackground=panel_alt,
            background=panel_alt,
            foreground=fg,
            bordercolor=border,
            lightcolor=border,
            darkcolor=border,
            insertcolor=fg,
        )
        style.map("TEntry", bordercolor=[("focus", accent)], lightcolor=[("focus", accent)], darkcolor=[("focus", accent)])
        style.configure(
            "TSpinbox",
            fieldbackground=panel_alt,
            background=panel_alt,
            foreground=fg,
            bordercolor=border,
            lightcolor=border,
            darkcolor=border,
            arrowsize=14,
        )
        style.map("TSpinbox", bordercolor=[("focus", accent)], lightcolor=[("focus", accent)], darkcolor=[("focus", accent)])
        style.configure("Accent.TButton", background=accent, foreground=accent_fg, bordercolor=accent)
        style.map("Accent.TButton", background=[("active", accent_active), ("disabled", disabled_bg)], foreground=[("disabled", disabled_fg)])
        style.configure("Secondary.TButton", background=panel_alt, foreground=fg, bordercolor=border)
        style.map("Secondary.TButton", background=[("active", secondary_active), ("disabled", secondary_active)], foreground=[("disabled", disabled_fg)])
        style.configure(
            "Status.Horizontal.TProgressbar",
            troughcolor=panel_alt,
            background=accent,
            bordercolor=panel_alt,
            lightcolor=accent,
            darkcolor=accent,
        )

    apply_theme()

    def browse_input():
        path = filedialog.askdirectory(title="Choose Input Folder")
        if path:
            input_var.set(path)

    def browse_output():
        path = filedialog.askdirectory(title="Choose Output Folder")
        if path:
            output_var.set(path)

    def set_status(text):
        root.after(0, lambda: status_var.set(text))

    def done(message, success):
        def _finish():
            start_btn.state(["!disabled"])
            progress.stop()
            progress.grid_remove()
            status_var.set("Ready")
            if success:
                messagebox.showinfo("Complete", message)
                try:
                    os.startfile(output_var.get().strip() or input_var.get().strip())
                except OSError:
                    pass
            else:
                messagebox.showwarning("Finished", message)

        root.after(0, _finish)

    def start():
        input_dir = input_var.get().strip()
        output_dir = output_var.get().strip()
        recursive = recurse_var.get()
        use_auto_output = not output_dir
        workers = max(1, min(MAX_WORKERS_CAP, int(workers_var.get() or 1)))
        use_cuda = bool(cuda_var.get())

        if not input_dir:
            messagebox.showerror("Missing Folder", "Select an input folder.")
            return
        if not os.path.isdir(input_dir):
            messagebox.showerror("Invalid Input", "Input folder does not exist.")
            return
        if shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None:
            messagebox.showerror("Missing Tools", "ffmpeg and ffprobe must both be available in PATH.")
            return

        if not use_auto_output:
            try:
                os.makedirs(output_dir, exist_ok=True)
            except Exception as exc:
                messagebox.showerror("Output Folder Error", f"Cannot create output folder:\n{exc}")
                return

        status_var.set(
            ("Starting..." if not use_auto_output else f"Starting... (auto: {DEFAULT_OUTPUT_FOLDER})")
            + f"  workers={workers} cuda={'on' if use_cuda else 'off'}"
        )
        start_btn.state(["disabled"])
        progress.grid()
        progress.start(14)
        worker = threading.Thread(
            target=process_videos,
            args=(input_dir, output_dir, recursive, use_auto_output, workers, use_cuda, set_status, done),
            daemon=True,
        )
        worker.start()

    outer = ttk.Frame(root, style="App.TFrame", padding=18)
    outer.pack(fill=tk.BOTH, expand=True)
    outer.columnconfigure(0, weight=1)

    ttk.Label(outer, text="Video Summary Image Maker", style="Header.TLabel").grid(row=0, column=0, sticky="w")
    ttk.Checkbutton(
        outer,
        text="Light mode",
        variable=light_mode_var,
        command=apply_theme,
        style="HeaderSwitch.TCheckbutton",
    ).grid(row=0, column=1, sticky="e")
    ttk.Label(
        outer,
        text="Generate a 5x5 contact sheet + metadata header for each video.",
        style="SubHeader.TLabel",
    ).grid(row=1, column=0, sticky="w", pady=(2, 12))

    card = ttk.Frame(outer, style="Card.TFrame", padding=14)
    card.grid(row=2, column=0, sticky="nsew")
    card.columnconfigure(1, weight=1)

    ttk.Label(card, text="Input Folder", style="Input.TLabel").grid(row=0, column=0, sticky="w", pady=(0, 8))
    ttk.Entry(card, textvariable=input_var).grid(row=0, column=1, sticky="we", padx=(12, 8), pady=(0, 8))
    ttk.Button(card, text="Browse", command=browse_input, style="Secondary.TButton").grid(
        row=0, column=2, pady=(0, 8)
    )

    ttk.Label(card, text="Output Folder", style="Input.TLabel").grid(row=1, column=0, sticky="w", pady=(0, 8))
    ttk.Entry(card, textvariable=output_var).grid(row=1, column=1, sticky="we", padx=(12, 8), pady=(0, 8))
    ttk.Button(card, text="Browse", command=browse_output, style="Secondary.TButton").grid(
        row=1, column=2, pady=(0, 8)
    )

    opts = ttk.Frame(card, style="Card.TFrame")
    opts.grid(row=2, column=1, sticky="w", pady=(0, 10))

    ttk.Checkbutton(opts, text="Include subfolders", variable=recurse_var, style="App.TCheckbutton").grid(
        row=0, column=0, sticky="w", padx=(0, 14)
    )
    ttk.Checkbutton(opts, text="NVIDIA decode", variable=cuda_var, style="App.TCheckbutton").grid(
        row=0, column=1, sticky="w", padx=(0, 14)
    )
    ttk.Label(opts, text="Workers", style="Muted.TLabel").grid(row=0, column=2, sticky="w", padx=(2, 6))
    ttk.Spinbox(opts, from_=1, to=MAX_WORKERS_CAP, width=4, textvariable=workers_var).grid(row=0, column=3, sticky="w")

    actions = ttk.Frame(card, style="Card.TFrame")
    actions.grid(row=3, column=0, columnspan=3, sticky="we")
    actions.columnconfigure(0, weight=1)

    start_btn = ttk.Button(actions, text="Create Summary Images", command=start, style="Accent.TButton")
    start_btn.grid(row=0, column=0, sticky="w")
    ttk.Button(actions, text="Exit", command=root.destroy, style="Secondary.TButton").grid(row=0, column=1, sticky="e")

    ttk.Label(
        card,
        text=f"Tip: leave Output Folder blank to auto-create '{DEFAULT_OUTPUT_FOLDER}' in each video folder.",
        style="Muted.TLabel",
    ).grid(row=4, column=0, columnspan=3, sticky="w", pady=(10, 6))

    progress = ttk.Progressbar(card, mode="indeterminate", style="Status.Horizontal.TProgressbar")
    progress.grid(row=5, column=0, columnspan=3, sticky="we", pady=(2, 6))
    progress.grid_remove()

    status_label = ttk.Label(card, textvariable=status_var, style="Muted.TLabel")
    status_label.grid(row=6, column=0, columnspan=3, sticky="we")
    status_label.configure(anchor="w")

    root.mainloop()


if __name__ == "__main__":
    main()
