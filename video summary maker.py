import asyncio
import base64
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from multiprocessing import freeze_support
from pathlib import Path

from tkinter import filedialog
from typing import List, Optional, Tuple, Dict, Any
# --- Dependency Check ---
try:
    from nicegui import ui, app, run
    from nicegui.events import ValueChangeEventArguments
except ImportError:
    print("Error: NiceGUI is required for this modern interface.")
    print("Please run: pip install nicegui")
    sys.exit(1)

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    print("Error: Pillow is required for image processing.")
    print("Please run: pip install Pillow")
    sys.exit(1)

# --- Configuration & Constants ---

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".avi", ".wmv", ".flv", ".webm", ".m4v"}
DEFAULT_OUTPUT_FOLDER = "Video Summaries"
MAX_WORKERS_CAP = 32

# Theme Constants (Cyberpunk/Dark Modern)
THEME_BG = "#0b0c10"        # Very dark gunmetal
THEME_SURFACE = "#1f2833"   # Dark blue-grey
THEME_PRIMARY = "#66fcf1"   # Neon Cyan
THEME_SECONDARY = "#45a29e" # Muted Cyan
THEME_ACCENT = "#c5c6c7"    # Light Grey
THEME_ERROR = "#ff0055"     # Neon Pink/Red for errors/alerts

# Font Styles
FONT_HEADER = "font-family: 'Orbitron', sans-serif; letter-spacing: 2px;"
FONT_MONO = "font-family: 'JetBrains Mono', 'Courier New', monospace;"

@dataclass
class AppConfig:
    input_dir: str = ""
    output_dir: str = ""
    recursive: bool = False
    cuda: bool = False
    workers: int = 12
    grid_cols: int = 5
    grid_rows: int = 5
    padding: int = 10
    header_height: int = 190
    cell_width: int = 320
    cell_height: int = 220

    @property
    def thumb_count(self) -> int:
        return self.grid_cols * self.grid_rows

# --- Core Logic (Async + Threading) ---

class VideoProcessor:
    def __init__(self, config: AppConfig):
        self.config = config
        self.executor = ThreadPoolExecutor(max_workers=config.workers)
        self.semaphore = asyncio.Semaphore(config.workers)

    async def check_ffmpeg(self) -> bool:
        """Verifies ffmpeg/ffprobe availability."""
        return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None

    def collect_videos(self) -> List[Path]:
        videos = []
        input_path = Path(self.config.input_dir)
        if not input_path.exists():
            return []

        if self.config.recursive:
            for root, _, files in os.walk(input_path):
                for name in files:
                    if Path(name).suffix.lower() in VIDEO_EXTENSIONS:
                        videos.append(Path(root) / name)
        else:
            for item in input_path.iterdir():
                if item.is_file() and item.suffix.lower() in VIDEO_EXTENSIONS:
                    videos.append(item)
        return sorted(videos)

    async def probe_video(self, video_path: Path) -> Dict[str, Any]:
        cmd = [
            "ffprobe", "-v", "error", "-print_format", "json",
            "-show_format", "-show_streams", str(video_path)
        ]
        
        process = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        stdout, stderr = await process.communicate()
        
        if process.returncode != 0:
            raise RuntimeError(f"ffprobe failed: {stderr.decode().strip()}")

        data = json.loads(stdout.decode())
        streams = data.get("streams", [])
        video_stream = next((s for s in streams if s.get("codec_type") == "video"), {})
        format_data = data.get("format", {})
        
        return {
            "duration": float(format_data.get("duration", 0.0) or 0.0),
            "size_bytes": int(format_data.get("size", 0) or 0),
            "width": int(video_stream.get("width", 0) or 0),
            "height": int(video_stream.get("height", 0) or 0),
            "codec": video_stream.get("codec_name", "unknown"),
        }

    async def extract_frame(self, video_path: Path, timestamp: float, output_path: Path, use_cuda: bool):
        cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{timestamp:.3f}"]
        if use_cuda:
            cmd.extend(["-hwaccel", "cuda"])
        cmd.extend([
            "-i", str(video_path),
            "-frames:v", "1",
            "-q:v", "2",
            str(output_path)
        ])

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            _, stderr = await asyncio.wait_for(process.communicate(), timeout=30.0)
            
            if process.returncode != 0:
                if use_cuda:
                    await self.extract_frame(video_path, timestamp, output_path, False)
                    return
                raise RuntimeError(stderr.decode().strip() or "ffmpeg extraction failed")
                
        except asyncio.TimeoutError:
             if use_cuda:
                await self.extract_frame(video_path, timestamp, output_path, False)
                return
             raise RuntimeError("ffmpeg timed out")

    def _draw_contact_sheet_sync(self, video_path: Path, info: Dict, frames: List[Path], output_file: Path):
        """CPU-bound image composition."""
        cfg = self.config
        width = cfg.padding + cfg.grid_cols * (cfg.cell_width + cfg.padding)
        height = cfg.header_height + cfg.padding + cfg.grid_rows * (cfg.cell_height + cfg.padding)
        
        image = Image.new("RGB", (width, height), color="#0f0f15")
        draw = ImageDraw.Draw(image)

        def load_font(size):
            for f in ("arial.ttf", "segoeui.ttf", "DejaVuSans.ttf", "Roboto-Regular.ttf"):
                try:
                    return ImageFont.truetype(f, size)
                except OSError:
                    continue
            return ImageFont.load_default()

        title_font = load_font(46)
        meta_font = load_font(28)

        # Draw Header
        draw.rectangle((0, 0, width, cfg.header_height), fill="#1a1a24")
        
        name = video_path.name
        def format_duration(s):
            h = int(s // 3600); m = int((s % 3600) // 60); sec = int(s % 60)
            return f"{h:02d}:{m:02d}:{sec:02d}" if h > 0 else f"{m:02d}:{sec:02d}"
        
        def format_size(b):
            mb = b / (1024 * 1024)
            return f"{mb:.1f} MB" if mb < 1024 else f"{mb/1024:.2f} GB"

        meta_text = (
            f"DURATION: {format_duration(info['duration'])}   |   "
            f"RES: {info['width']}x{info['height']}   |   "
            f"SIZE: {format_size(info['size_bytes'])}   |   "
            f"CODEC: {info['codec']}"
        )

        draw.text((cfg.padding, 20), f"FILE: {name}", fill="#66fcf1", font=title_font)
        draw.text((cfg.padding, 100), meta_text, fill="#c5c6c7", font=meta_font)

        # Draw Thumbnails
        for idx, frame_path in enumerate(frames):
            if idx >= len(frames): break
            try:
                with Image.open(frame_path) as frame:
                    frame = frame.convert("RGB")
                    frame.thumbnail((cfg.cell_width, cfg.cell_height), Image.Resampling.LANCZOS)
                    
                    tile = Image.new("RGB", (cfg.cell_width, cfg.cell_height), color="#000000")
                    ox = (cfg.cell_width - frame.width) // 2
                    oy = (cfg.cell_height - frame.height) // 2
                    tile.paste(frame, (ox, oy))
                    
                    col = idx % cfg.grid_cols
                    row = idx // cfg.grid_cols
                    x = cfg.padding + col * (cfg.cell_width + cfg.padding)
                    y = cfg.header_height + cfg.padding + row * (cfg.cell_height + cfg.padding)
                    
                    image.paste(tile, (x, y))
            except Exception as e:
                print(f"Error drawing frame {frame_path}: {e}")

        image.save(output_file, quality=90)
        return str(output_file)

    async def process_video(self, video_path: Path) -> Tuple[Path, Optional[str], Optional[str]]:
        async with self.semaphore:
            try:
                info = await self.probe_video(video_path)
                duration = info["duration"]
                
                count = self.config.thumb_count
                if duration <= 0:
                    timestamps = [0.0] * count
                else:
                    start, end = duration * 0.02, duration * 0.98
                    timestamps = [start + (end - start) * ((i + 1) / (count + 1)) for i in range(count)]

                with tempfile.TemporaryDirectory(prefix="vidsum_") as temp_dir:
                    frame_paths = []
                    for idx, ts in enumerate(timestamps):
                        out_frame = Path(temp_dir) / f"f_{idx:03d}.jpg"
                        await self.extract_frame(video_path, ts, out_frame, self.config.cuda)
                        frame_paths.append(out_frame)

                    if self.config.output_dir:
                        try:
                            rel = video_path.relative_to(Path(self.config.input_dir))
                            target_dir = Path(self.config.output_dir) / rel.parent
                        except ValueError:
                            target_dir = Path(self.config.output_dir)
                            
                        target_dir.mkdir(parents=True, exist_ok=True)
                        final_out = target_dir / f"{video_path.stem}_summary.jpg"
                    else:
                        target_dir = video_path.parent / DEFAULT_OUTPUT_FOLDER
                        target_dir.mkdir(parents=True, exist_ok=True)
                        final_out = target_dir / f"{video_path.stem}_summary.jpg"

                    loop = asyncio.get_running_loop()
                    await loop.run_in_executor(
                        self.executor,
                        self._draw_contact_sheet_sync,
                        video_path, info, frame_paths, final_out
                    )
                    
                    return video_path, None, str(final_out)

            except Exception as e:
                return video_path, str(e), None

# --- UI Application ---

class VideoSummaryApp:
    def __init__(self):
        self.config = AppConfig()
            
        self.setup_ui()

    def setup_ui(self):

        ui.colors(
            primary=THEME_PRIMARY,
            secondary=THEME_SECONDARY,
            accent=THEME_ACCENT,
            positive="#21BA45",
            negative=THEME_ERROR,
            dark=THEME_BG
        )
        
        ui.add_head_html(f"<style>@import url('https://fonts.googleapis.com/css2?family=Orbitron:wght@500;700&family=JetBrains+Mono:wght@400;700&display=swap'); body {{ background-color: {THEME_BG}; color: {THEME_ACCENT}; }}</style>")

        with ui.column().classes('w-full items-center gap-0'):
            # Header
            with ui.row().classes('w-full items-center justify-between p-6 bg-[#1f2833] shadow-lg mb-6 border-b border-[#66fcf1]'):
                with ui.row().classes('items-center gap-0'):
                    ui.icon('movie_filter', size='3em', color=THEME_PRIMARY)
                    with ui.column().classes('gap-0'):
                        ui.label('VIDEO SUMMARY MAKER').style(f'{FONT_HEADER} font-size: 2em; color: {THEME_PRIMARY}; text-shadow: 0 0 10px rgba(102, 252, 241, 0.5);')
                        ui.label('HIGH-PERFORMANCE CONTACT SHEET GENERATOR').style(f'{FONT_HEADER} font-size: 0.8em; color: {THEME_ACCENT}; opacity: 0.7;')
                
            # Content
            with ui.column().classes('w-full max-w-[1164px] gap-1 p-1'):
                
                # Top Row: Controls + Logs
                with ui.row().classes('w-full gap-1 items-stretch'):
                    
                    # Controls (Col 1) - minimal padding
                    with ui.card().classes('w-full md:w-1/3 p-2 gap-1 bg-[#1f2833] border border-[#2c3e50]'):
                        ui.label('INPUT / OUTPUT').style(f'{FONT_HEADER} color: white; font-size: 1.0em;')
                        
                        # Input Folder
                        with ui.row().classes('w-full items-center gap-1 no-wrap'):
                            self.input_input = ui.input('Input Folder', value=self.config.input_dir).props('outlined dense dark input-class="text-xs"').classes('w-full text-xs').bind_value(self.config, 'input_dir')
                            with self.input_input.add_slot('append'):
                                ui.button(icon='folder', on_click=self.pick_input_folder).props('flat dense round color=primary size=sm')

                        # Output Folder
                        with ui.row().classes('w-full items-center gap-1 no-wrap'):
                            self.output_input = ui.input('Output (Optional)', value=self.config.output_dir).props('outlined dense dark input-class="text-xs"').classes('w-full text-xs').bind_value(self.config, 'output_dir')
                            with self.output_input.add_slot('append'):
                                ui.button(icon='folder', on_click=self.pick_output_folder).props('flat dense round color=primary size=sm')

                        ui.separator().classes('bg-gray-700 my-1')
                        
                        ui.label('OPTIONS').style(f'{FONT_HEADER} color: white; font-size: 1.0em;')
                        
                        with ui.row().classes('w-full items-center gap-4'):
                            with ui.row().classes('items-center gap-1'):
                                ui.icon('autorenew', size='xs', color='primary')
                                ui.checkbox('Recursive', value=self.config.recursive).bind_value(self.config, 'recursive').props('dark dense size=xs').classes('text-xs')
                            
                            with ui.row().classes('items-center gap-1'):
                                ui.icon('memory', size='xs', color='primary')
                                with ui.checkbox('CUDA', value=self.config.cuda).bind_value(self.config, 'cuda').props('dark dense size=xs').classes('text-xs'):
                                     ui.tooltip('For most workflows, CUDA is slower').classes('bg-black text-xs')
                        
                        with ui.row().classes('items-center w-full gap-2'):
                            ui.label('Workers:').classes('text-gray-400 text-xs')
                            ui.slider(min=1, max=MAX_WORKERS_CAP, value=self.config.workers).bind_value(self.config, 'workers').classes('flex-grow').props('label-always snap color=primary dense label-text-color="black"')

                        ui.separator().classes('bg-gray-700 my-1')

                        self.start_btn = ui.button('START', on_click=self.start_processing).props('unelevated dense icon=play_arrow').classes('w-full bg-[#66fcf1] text-black font-bold text-sm h-8')
                        self.start_btn.style(f'{FONT_HEADER}')

                    # Logs (Col 2)
                    with ui.card().classes('flex-grow p-0 bg-black border border-gray-800 overflow-hidden max-w-[728px] max-h-[417px]'):
                         self.log_container = ui.log(max_lines=1000).classes('w-full h-full text-[#00ff00] p-2 font-mono text-xs overflow-y-auto shadow-inner leading-tight')
                         self.log_container.style(f'{FONT_MONO}')

                # Bottom Row: Status - compact
                with ui.card().classes('w-full p-2 py-1 bg-[#1f2833] border border-[#2c3e50] gap-1'):
                    with ui.row().classes('w-full items-center justify-between no-wrap'):
                        ui.label('STATUS').style(f'{FONT_HEADER} color: white; font-size: 0.9em;')
                        self.status_label = ui.label('Ready.').style(f'{FONT_MONO} color: {THEME_ACCENT}; font-size: 0.8em;')
                    self.progress_bar = ui.linear_progress(value=0, show_value=False).props('color=primary track-color=grey-9').classes('h-1 rounded mt-0')

        # Gallery
        with ui.column().classes('w-full max-w-[1164px] p-2 mt-4'):
             with ui.row().classes('w-full items-center justify-between border-b-2 border-[#66fcf1] pb-1'):
                 ui.label('LATEST SUMMARIES').style(f'{FONT_HEADER} color: white; font-size: 1.2em;')
                 self.output_path_label = ui.label('').style(f'{FONT_MONO} color: {THEME_ACCENT}; font-size: 0.8em;')
             
             self.gallery_container = ui.grid(columns=4).classes('w-full gap-2 mt-2')

    async def pick_input_folder(self):
        folder = await self.local_folder_picker()
        if folder:
            self.config.input_dir = folder
            self.input_input.set_value(folder)

    async def pick_output_folder(self):
        folder = await self.local_folder_picker()
        if folder:
            self.config.output_dir = folder
            self.output_input.set_value(folder)

    async def local_folder_picker(self) -> Optional[str]:
        def _pick():
            root = tk.Tk()
            root.withdraw()
            root.attributes('-topmost', True)
            path = filedialog.askdirectory()
            root.destroy()
            return path
        
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, _pick)

    async def log(self, message: str):
        ts = time.strftime("%H:%M:%S")
        self.log_container.push(f"[{ts}] {message}")

    async def start_processing(self):
        if not self.config.input_dir or not os.path.exists(self.config.input_dir):
            ui.notify('Invalid Input Directory', type='negative')
            return

        self.start_btn.disable()
        self.progress_bar.visible = True
        self.log_container.clear()
        self.gallery_container.clear()
        
        processor = VideoProcessor(self.config)
        
        if not await processor.check_ffmpeg():
            ui.notify('FFmpeg not found! Please install FFmpeg.', type='negative', close_button=True, multi_line=True)
            self.start_btn.enable()
            return

        videos = await asyncio.to_thread(processor.collect_videos)
        total = len(videos)
        
        if total == 0:
            ui.notify('No videos found.', type='warning')
            self.start_btn.enable()
            return

        await self.log(f"Found {total} video files. Starting workers={self.config.workers}...")
        
        completed = 0
        success_count = 0
        failures = []
        start_time = time.time()
        
        def update_progress():
            nonlocal completed
            completed += 1
            progress = completed / total
            self.progress_bar.value = progress
            elapsed = time.time() - start_time
            avg_time = elapsed / completed if completed > 0 else 0
            eta = avg_time * (total - completed)
            self.status_label.text = f"Processing: {completed}/{total} | Success: {success_count} | ETA: {int(eta)}s"

        tasks = [processor.process_video(v) for v in videos]
        
        for coro in asyncio.as_completed(tasks):
            video_path, error, out_path = await coro
            
            if error:
                failures.append((video_path, error))
                await self.log(f"FAIL: {video_path.name} - {error}")
                ui.notify(f"Failed: {video_path.name}", type='negative')
            else:
                success_count += 1
                await self.log(f"DONE: {video_path.name}")
                
                if out_path:
                    # Convert to base64 for display
                    try:
                        with open(out_path, "rb") as f:
                            b64 = base64.b64encode(f.read()).decode('utf-8')
                        src = f"data:image/jpeg;base64,{b64}"
                        with self.gallery_container:
                            with ui.card().classes('bg-black border border-gray-800 p-0 overflow-hidden cursor-pointer hover:border-[#66fcf1] transition-all') as card:
                                 ui.image(src).classes('w-full h-auto')
                                 ui.label(video_path.name).classes('text-xs text-gray-400 p-2 truncate w-full')
                                 card.on('click', lambda p=out_path: self.open_file(p))
                    except Exception as e:
                        await self.log(f"Preview Error: {e}")

            update_progress()

        duration = time.time() - start_time
        await self.log(f"FINISHED. Total time: {duration:.2f}s. Success: {success_count}/{total}.")
        
        if failures:
             ui.notify(f"Completed with {len(failures)} errors.", type='warning')
        else:
             ui.notify("All videos processed successfully!", type='positive')

        if self.config.output_dir:
            self.output_path_label.text = f"Output: {self.config.output_dir}"
        elif videos:
             # Just show the parent dir of the first video if no specific output dir
             self.output_path_label.text = f"Output: {videos[0].parent / DEFAULT_OUTPUT_FOLDER}"

        self.start_btn.enable()
        self.status_label.text = "Job Complete."

    def open_file(self, path):
        try:
            if sys.platform == 'win32':
                os.startfile(path)
            elif sys.platform == 'darwin':
                subprocess.call(['open', path])
            else:
                subprocess.call(['xdg-open', path])
        except Exception as e:
            ui.notify(f"Could not open file: {e}", type='negative')

def root():
    app_instance = VideoSummaryApp()

def main():

    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except:
            pass

    # Port finder

    import socket
    def find_port():
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(('', 0))
            return s.getsockname()[1]

    ui.run(
        root,
        title="Video Summary Maker",

        dark=True,
        native=True,
        window_size=(1000, 850),
        reload=False,
        port=find_port()
    )

from multiprocessing import freeze_support

if __name__ in {"__main__", "__mp_main__"}:
    freeze_support()
    main()