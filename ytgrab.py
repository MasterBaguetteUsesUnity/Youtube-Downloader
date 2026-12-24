#!/usr/bin/env python3
"""
YTGrab - YouTube link grabber / converter built on yt-dlp + ffmpeg.

Turns a YouTube link into mp4, mkv, webm, mov, avi, flv, mp3, m4a, aac, opus,
flac, wav or ogg while keeping:
  * chapters / timestamps  (embedded in the file where the container supports it,
                            and always saved as <name>.chapters.txt)
  * the video description  (embedded as metadata + saved as <name>.description.txt)
  * title, channel, upload date, URL and thumbnail

Works the same on Windows and Ubuntu.  Run with no arguments for the GUI.
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import platform
import queue
import re
import shlex
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass, field
from pathlib import Path

__version__ = "1.0.0"

APP_DIR = Path(__file__).resolve().parent
EXE = ".exe" if os.name == "nt" else ""

# --------------------------------------------------------------------------- #
# Format tables
# --------------------------------------------------------------------------- #
VIDEO_FORMATS = ("mp4", "mkv", "webm", "mov", "avi", "flv")
# our name -> yt-dlp --audio-format value
AUDIO_FORMATS = {
    "mp3": "mp3", "m4a": "m4a", "aac": "aac", "opus": "opus",
    "flac": "flac", "wav": "wav", "ogg": "vorbis",
}
LOSSY_AUDIO = {"mp3", "m4a", "aac", "opus", "ogg"}
ALL_FORMATS = VIDEO_FORMATS + tuple(AUDIO_FORMATS)

QUALITIES = ("best", "2160", "1440", "1080", "720", "480", "360", "240", "144")
AUDIO_QUALITIES = ("best", "320", "256", "192", "160", "128", "96", "64")

# Containers yt-dlp can embed a thumbnail/cover into
THUMB_EMBED = {"mp3", "m4a", "mp4", "mkv", "mov", "ogg", "opus", "flac"}
THUMB_NEEDS_MUTAGEN = {"ogg", "opus", "flac"}
# Containers that can hold embedded chapters (checked with ffmpeg); everything
# else still gets the .chapters.txt sidecar.
CHAPTER_EMBED = {"mp4", "mkv", "webm", "mov", "mp3", "m4a", "opus"}
SUB_EMBED = {"mp4", "mkv", "mov"}


# --------------------------------------------------------------------------- #
# Options
# --------------------------------------------------------------------------- #
@dataclass
class Options:
    urls: list[str] = field(default_factory=list)
    fmt: str = "mp4"
    quality: str = "best"            # video height cap, or "best"
    audio_quality: str = "192"       # kbps for lossy audio, or "best"
    out_dir: str = str(Path.home() / "Downloads" / "YTGrab")
    playlist: bool = False
    embed_thumbnail: bool = True
    sidecar: bool = True             # write .description.txt / .chapters.txt
    split_chapters: bool = False     # also write one file per chapter
    subs: str = ""                   # e.g. "en" or "en,es"
    section: str = ""                # e.g. "1:30-4:00"
    cookies_from_browser: str = ""
    cookies_file: str = ""
    proxy: str = ""
    rate_limit: str = ""
    extra: list[str] = field(default_factory=list)   # raw yt-dlp args


# --------------------------------------------------------------------------- #
# Environment discovery (ffmpeg, JS runtime, optional modules)
# --------------------------------------------------------------------------- #
def _extend_path() -> None:
    """Add the usual install spots for Deno etc. to PATH for this process."""
    home = Path.home()
    extra = [home / ".deno" / "bin", home / ".local" / "bin", APP_DIR / "bin"]
    local = os.environ.get("LOCALAPPDATA")
    if local:
        extra.append(Path(local) / "Microsoft" / "WinGet" / "Links")
    cur = os.environ.get("PATH", "")
    parts = cur.split(os.pathsep) if cur else []
    for d in extra:
        if d.is_dir() and str(d) not in parts:
            parts.append(str(d))
    os.environ["PATH"] = os.pathsep.join(parts)


def _has_both(d: Path) -> bool:
    return (d / f"ffmpeg{EXE}").is_file() and (d / f"ffprobe{EXE}").is_file()


def find_ffmpeg_dir() -> str | None:
    """Return a dir holding ffmpeg+ffprobe, "" if both are on PATH, else None."""
    for d in (APP_DIR / "bin", APP_DIR):
        if _has_both(d):
            return str(d)
    w = shutil.which("ffmpeg")
    if w and _has_both(Path(w).parent):
        return str(Path(w).parent)
    if w and shutil.which("ffprobe"):
        return ""
    if os.name == "nt":
        roots: list[Path] = [Path("C:/ffmpeg/bin")]
        local = os.environ.get("LOCALAPPDATA")
        if local:
            roots += [Path(local) / "Microsoft" / "WinGet" / "Links",
                      Path(local) / "Microsoft" / "WinGet" / "Packages"]
        for env in ("ProgramFiles", "ProgramFiles(x86)"):
            if os.environ.get(env):
                roots.append(Path(os.environ[env]) / "ffmpeg" / "bin")
        for r in roots:
            if _has_both(r):
                return str(r)
            if r.is_dir() and r.name == "Packages":      # winget: Gyan.FFmpeg_*\ffmpeg-*\bin
                for hit in r.glob("Gyan.FFmpeg*/*/bin"):
                    if _has_both(hit):
                        return str(hit)
    return None


def _node_ok() -> bool:
    try:
        out = subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=10).stdout
        return int(out.strip().lstrip("v").split(".")[0]) >= 20
    except Exception:  # noqa: BLE001
        return False


def find_js_runtime_args() -> list[str]:
    """yt-dlp enables Deno by default. Anything else must be switched on."""
    if shutil.which("deno"):
        return []
    if shutil.which("node") and _node_ok():
        return ["--js-runtimes", "node"]
    if shutil.which("bun"):
        return ["--js-runtimes", "bun"]
    if shutil.which("qjs"):
        return ["--js-runtimes", "quickjs"]
    return []


def has_js_runtime() -> bool:
    return any(shutil.which(x) for x in ("deno", "node", "bun", "qjs"))


def have_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def doctor() -> int:
    """Print a diagnosis of the install. Returns non-zero if something is missing."""
    _extend_path()
    bad = 0
    pip_hint = 'pip install -U "yt-dlp[default]"'
    print("YTGrab %s  |  Python %s  |  %s" % (__version__, platform.python_version(), platform.platform()))
    if have_module("yt_dlp"):
        import yt_dlp
        print("[ok]   yt-dlp " + yt_dlp.version.__version__)
        if have_module("yt_dlp_ejs"):
            print("[ok]   yt-dlp-ejs installed")
        else:
            print("[warn] yt-dlp-ejs missing -> " + pip_hint)
    else:
        print("[FAIL] yt-dlp is not installed -> " + pip_hint)
        bad += 1
    ff = find_ffmpeg_dir()
    if ff is None:
        print("[FAIL] ffmpeg/ffprobe not found (see README for install commands)")
        bad += 1
    else:
        print("[ok]   ffmpeg: " + (ff or "on PATH"))
    js = [x for x in ("deno", "node", "bun", "qjs") if shutil.which(x)]
    if js:
        print("[ok]   JavaScript runtime(s): " + ", ".join(js))
        if "deno" not in js and not find_js_runtime_args():
            print("[warn] only an old/unsupported runtime found (Node must be 20+) - install Deno")
    else:
        print("[warn] no JavaScript runtime (Deno recommended) - YouTube may give limited formats or fail")
    if have_module("mutagen"):
        print("[ok]   mutagen installed")
    else:
        print("[warn] mutagen missing (only needed for cover art in ogg/opus/flac)")
    if have_module("tkinter"):
        print("[ok]   tkinter installed (GUI available)")
    else:
        print("[warn] tkinter missing (no GUI; on Ubuntu: sudo apt install python3-tk)")
    return 1 if bad else 0


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def fmt_ts(seconds: float) -> str:
    s = int(seconds)
    h, r = divmod(s, 3600)
    m, sec = divmod(r, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


_TS_LINE = re.compile(
    r"^\s*(?:[-*•▶►]\s*)?[\(\[]?((?:\d{1,2}:)?\d{1,2}:\d{2})[\)\]]?\s*[-–—:|.]*\s*(.+?)\s*$"
)


def _to_seconds(ts: str) -> int:
    n = 0
    for part in ts.split(":"):
        n = n * 60 + int(part)
    return n


def parse_description_timestamps(desc: str) -> list[tuple[int, str]]:
    """Pull '0:00 Intro' style lines out of a description."""
    found: list[tuple[int, str]] = []
    for line in (desc or "").splitlines():
        m = _TS_LINE.match(line)
        if m:
            found.append((_to_seconds(m.group(1)), m.group(2)))
    return found


def chapters_from_description(desc: str, duration: float | None) -> list[dict]:
    """Loose fallback used only when yt-dlp itself found no chapters."""
    ts = parse_description_timestamps(desc)
    if len(ts) < 3:
        return []
    starts = [t for t, _ in ts]
    if starts != sorted(set(starts)):          # must be strictly ascending
        return []
    if duration and starts[-1] >= duration:
        return []
    chapters = []
    for i, (start, title) in enumerate(ts):
        end = ts[i + 1][0] if i + 1 < len(ts) else (duration or start + 1)
        chapters.append({"start_time": float(start), "end_time": float(end), "title": title})
    return chapters


# --------------------------------------------------------------------------- #
# Build the yt-dlp argument list from Options
# --------------------------------------------------------------------------- #
def output_template(playlist: bool) -> str:
    # NB: a literal "/" must sit outside any %(field)s - yt-dlp sanitises "/" inside values.
    if playlist:
        return ("%(playlist_title|Single videos)s/"
                "%(playlist_index&{:03d} - |)s%(title).150s [%(id)s].%(ext)s")
    return "%(title).150s [%(id)s].%(ext)s"


CHAPTER_TEMPLATE = (
    "chapter:%(title).120s [chapters]/%(section_number)02d - %(section_title).120s.%(ext)s"
)


def build_args(o: Options) -> list[str]:
    fmt = o.fmt.lower().lstrip(".")
    if fmt not in ALL_FORMATS:
        raise ValueError(f"Unsupported format '{o.fmt}'. Choose from: {', '.join(ALL_FORMATS)}")
    q = str(o.quality).lower()
    if q != "best" and not q.isdigit():
        raise ValueError(f"Quality must be 'best' or a height such as 1080 (got '{o.quality}')")

    a: list[str] = []
    out = Path(o.out_dir).expanduser()
    a += ["-P", f"home:{out}", "-o", output_template(o.playlist), "-o", CHAPTER_TEMPLATE]
    a += ["--yes-playlist" if o.playlist else "--no-playlist"]
    a += ["--no-mtime"]

    # ---- format selection -------------------------------------------------
    if fmt in AUDIO_FORMATS:
        a += ["-f", "bestaudio/best", "-x", "--audio-format", AUDIO_FORMATS[fmt]]
        if fmt in ("m4a", "aac"):
            a += ["-S", "acodec:m4a"]       # avoid re-encoding when AAC already exists
        elif fmt == "opus":
            a += ["-S", "acodec:opus"]
        if fmt in LOSSY_AUDIO:
            aq = str(o.audio_quality).lower()
            a += ["--audio-quality", "0" if aq == "best" else f"{aq}K"]
    else:
        a += ["-f", "bv*+ba/b"]
        cap = "" if q == "best" else f"res:{q},"      # explicit height cap, if any
        if fmt in ("mp4", "mov", "avi", "flv"):
            # H.264 + AAC plays everywhere, so for these containers "best" means
            # best *compatible* (YouTube serves H.264 up to 1080p).
            sort = cap + "vcodec:h264,acodec:m4a" if cap else "vcodec:h264,res,acodec:m4a"
        elif fmt == "webm":
            sort = cap + "vcodec:vp9,acodec:opus" if cap else "res,vcodec:vp9,acodec:opus"
        else:  # mkv holds anything: just take the best streams
            sort = f"res:{q}" if q != "best" else ""
        if sort:
            a += ["-S", sort]
        if fmt in ("mp4", "mkv"):
            a += ["--merge-output-format", fmt]
        else:
            # webm: no-op when the merge already produced webm. mov/avi/flv: re-encode.
            a += ["--recode-video", fmt]

    # ---- keep description + timestamps + metadata -------------------------
    a += [
        "--embed-metadata",
        "--embed-chapters",
        # put the *whole* description in the player-visible "comment" tag too
        "--parse-metadata", r"description:(?s)(?P<meta_comment>.+)",
    ]

    if o.embed_thumbnail and fmt in THUMB_EMBED:
        if fmt not in THUMB_NEEDS_MUTAGEN or have_module("mutagen"):
            a += ["--embed-thumbnail", "--convert-thumbnails", "jpg"]

    if o.subs.strip():
        a += ["--write-subs", "--write-auto-subs", "--sub-langs", o.subs.strip(),
              "--convert-subs", "srt"]
        if fmt in SUB_EMBED:
            a += ["--embed-subs"]

    if o.section.strip():
        a += ["--download-sections", "*" + o.section.strip(), "--force-keyframes-at-cuts"]
    if o.split_chapters:
        a += ["--split-chapters"]

    # ---- network / auth ---------------------------------------------------
    if o.cookies_from_browser:
        a += ["--cookies-from-browser", o.cookies_from_browser]
    if o.cookies_file:
        a += ["--cookies", o.cookies_file]
    if o.proxy:
        a += ["--proxy", o.proxy]
    if o.rate_limit:
        a += ["--limit-rate", o.rate_limit]

    ff = find_ffmpeg_dir()
    if ff:
        a += ["--ffmpeg-location", ff]
    a += find_js_runtime_args()
    a += list(o.extra)
    return a


# --------------------------------------------------------------------------- #
# Download engine
# --------------------------------------------------------------------------- #
class _Logger:
    """Routes yt-dlp's console output to a callback (used by the GUI)."""

    def __init__(self, cb):
        self.cb = cb

    def debug(self, msg):
        if not str(msg).startswith("[debug] "):
            self.cb(str(msg))

    def info(self, msg):
        self.cb(str(msg))

    def warning(self, msg):
        self.cb(f"WARNING: {msg}")

    def error(self, msg):
        self.cb(f"ERROR: {msg}")


def _make_pps():
    """Create the two small post-processors (needs yt_dlp, so built lazily)."""
    from yt_dlp.postprocessor import PostProcessor

    class DescriptionChaptersPP(PostProcessor):
        """pre_process: if yt-dlp found no chapters, build them from loose
        '0:00 Intro' lines in the description so they get embedded too."""

        def run(self, info):
            if info.get("_type", "video") != "video" or info.get("chapters"):
                return [], info
            chapters = chapters_from_description(info.get("description") or "", info.get("duration"))
            if chapters:
                info["chapters"] = chapters
                self.to_screen(f"No chapters on YouTube; built {len(chapters)} from description timestamps")
            return [], info

    class SidecarPP(PostProcessor):
        """after_move: write <name>.description.txt and <name>.chapters.txt and
        remember the final file path."""

        def __init__(self, downloader=None, results=None, write_sidecar=True):
            super().__init__(downloader)
            self.results = results if results is not None else []
            self.write_sidecar = write_sidecar

        def run(self, info):
            fp = info.get("filepath") or info.get("_filename")
            if not fp:
                return [], info
            path = Path(fp)
            self.results.append(path)
            if not self.write_sidecar:
                return [], info
            base = path.with_suffix("")
            desc = (info.get("description") or "").strip()
            chapters = info.get("chapters") or []
            try:
                if desc or info.get("title"):
                    header = [
                        f"Title:    {info.get('title', '')}",
                        f"Channel:  {info.get('uploader') or info.get('channel') or ''}",
                        f"URL:      {info.get('webpage_url', '')}",
                        f"Uploaded: {info.get('upload_date', '')}",
                        f"Duration: {fmt_ts(info['duration']) if info.get('duration') else ''}",
                        "", "--- Description ---", "", desc,
                    ]
                    base.with_suffix(".description.txt").write_text("\n".join(header) + "\n", encoding="utf-8")
                if chapters:
                    lines = [f"{fmt_ts(c.get('start_time', 0))} {c.get('title', '')}".rstrip() for c in chapters]
                    base.with_suffix(".chapters.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
            except OSError as e:
                self.report_warning(f"Could not write sidecar files: {e}")
            return [], info

    return DescriptionChaptersPP, SidecarPP


def run_download(o: Options, on_progress=None, on_log=None, cancel: threading.Event | None = None) -> tuple[int, list[Path]]:
    """Download + convert. Returns (exit_code, [final files]).

    on_progress(percent|None, text) and on_log(text) are optional callbacks;
    without them yt-dlp prints its normal console output.
    """
    try:
        import yt_dlp
        from yt_dlp.utils import DownloadCancelled
    except ImportError:
        raise RuntimeError('yt-dlp is not installed. Run:  pip install -U "yt-dlp[default]"')

    _extend_path()
    if find_ffmpeg_dir() is None:
        raise RuntimeError("ffmpeg/ffprobe not found. See README (winget install Gyan.FFmpeg / sudo apt install ffmpeg).")
    if not o.urls:
        raise RuntimeError("No URL given.")

    argv = build_args(o) + ["--"] + [u.strip() for u in o.urls if u.strip()]
    try:
        parsed = yt_dlp.parse_options(argv)
    except SystemExit:
        raise RuntimeError("yt-dlp rejected one of the options (check --extra / --section / --subs values)")
    ydl_opts = dict(parsed.ydl_opts)
    urls = list(parsed.urls)

    def hook(d):
        if cancel is not None and cancel.is_set():
            raise DownloadCancelled("Cancelled by user")
        if on_progress is None:
            return
        st = d.get("status")
        if st == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            done = d.get("downloaded_bytes") or 0
            pct = (done / total * 100) if total else None
            spd = d.get("speed")
            eta = d.get("eta")
            bits = [f"{pct:.1f}%" if pct is not None else "…"]
            if spd:
                bits.append(f"{spd / 1048576:.2f} MiB/s")
            if eta is not None:
                bits.append(f"ETA {fmt_ts(eta)}")
            on_progress(pct, "  ·  ".join(bits))
        elif st == "finished":
            on_progress(100.0, "Download finished - converting / tagging…")

    def pp_hook(d):
        if on_progress is not None and d.get("status") == "started":
            on_progress(None, f"Processing: {d.get('postprocessor', '')}")

    ydl_opts["progress_hooks"] = [hook]
    ydl_opts["postprocessor_hooks"] = [pp_hook]
    if on_log is not None:
        ydl_opts["logger"] = _Logger(on_log)
        ydl_opts["noprogress"] = True
        ydl_opts["color"] = {"stdout": "never", "stderr": "never"}

    DescriptionChaptersPP, SidecarPP = _make_pps()
    results: list[Path] = []
    code = 0
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.add_post_processor(DescriptionChaptersPP(), when="pre_process")
            ydl.add_post_processor(SidecarPP(results=results, write_sidecar=o.sidecar), when="after_move")
            code = ydl.download(urls)
    except DownloadCancelled:
        return 130, results
    except yt_dlp.utils.DownloadError as e:
        if cancel is not None and cancel.is_set():
            return 130, results
        if on_log:
            on_log(f"ERROR: {e}")
        else:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1, results
    return int(code or 0), results


def preview(url: str, cookies_from_browser: str = "") -> dict:
    """Fetch metadata without downloading (title, chapters, description...)."""
    import yt_dlp
    _extend_path()
    argv = ["--no-playlist", "--skip-download"] + find_js_runtime_args()
    if cookies_from_browser:
        argv += ["--cookies-from-browser", cookies_from_browser]
    parsed = yt_dlp.parse_options(argv + ["--", url])
    o = dict(parsed.ydl_opts)
    o["quiet"] = True
    o["no_warnings"] = True
    with yt_dlp.YoutubeDL(o) as ydl:
        info = ydl.extract_info(url, download=False)
    # same loose fallback as the downloader
    if not info.get("chapters"):
        info["chapters"] = chapters_from_description(info.get("description") or "", info.get("duration"))
    return info


def update_ytdlp() -> int:
    print("Updating yt-dlp (and yt-dlp-ejs)…")
    return subprocess.call([sys.executable, "-m", "pip", "install", "-U", "yt-dlp[default]", "mutagen"])


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def make_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="ytgrab",
        description="Convert YouTube links to mp4/mp3/etc. keeping chapters (timestamps) and description.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "examples:\n"
            "  ytgrab https://youtu.be/VIDEOID                  # mp4, best compatible quality\n"
            "  ytgrab URL -f mp3 -a 320                         # 320 kbps mp3\n"
            "  ytgrab URL -f mkv -q 2160                        # 4K mkv\n"
            "  ytgrab URL -f m4a --split-chapters               # one file per chapter, too\n"
            "  ytgrab PLAYLIST_URL --playlist -f opus -o D:\\Music\n"
            "  ytgrab URL --section 1:30-4:00 -f mp3            # just a clip\n"
            "  ytgrab                                           # no args = GUI\n\n"
            "formats: " + ", ".join(ALL_FORMATS)
        ),
    )
    p.add_argument("urls", nargs="*", help="YouTube link(s) or video IDs")
    p.add_argument("-f", "--format", default="mp4", choices=ALL_FORMATS, metavar="FORMAT",
                   help=f"output format (default mp4): {', '.join(ALL_FORMATS)}")
    p.add_argument("-q", "--quality", default="best", metavar="HEIGHT",
                   help="video height cap: best, " + ", ".join(QUALITIES[1:]) +
                        "  (mp4/mov/avi/flv 'best' = best H.264, usually 1080p)")
    p.add_argument("-a", "--audio-quality", default="192", metavar="KBPS",
                   help="bitrate for lossy audio: best, " + ", ".join(AUDIO_QUALITIES[1:]) + " (default 192)")
    p.add_argument("-o", "--output", default=str(Path.home() / "Downloads" / "YTGrab"), metavar="DIR",
                   help="output folder (default ~/Downloads/YTGrab)")
    p.add_argument("--playlist", action="store_true", help="download the whole playlist if the link has one")
    p.add_argument("--no-thumbnail", action="store_true", help="don't embed cover art")
    p.add_argument("--no-sidecar", action="store_true", help="don't write .description.txt / .chapters.txt")
    p.add_argument("--split-chapters", action="store_true", help="also save each chapter as its own file")
    p.add_argument("--subs", default="", metavar="LANGS", help='download subtitles, e.g. "en" or "en,es"')
    p.add_argument("--section", default="", metavar="START-END", help='only this part, e.g. "1:30-4:00"')
    p.add_argument("--cookies-from-browser", default="", metavar="BROWSER",
                   help="use your browser's login (firefox, chrome, edge, brave...) for age/sign-in-gated videos")
    p.add_argument("--cookies", default="", metavar="FILE", help="Netscape cookies.txt")
    p.add_argument("--proxy", default="", metavar="URL")
    p.add_argument("--rate-limit", default="", metavar="RATE", help="e.g. 2M")
    p.add_argument("--extra", default="", metavar='"ARGS"', help="raw extra yt-dlp arguments (quoted)")
    p.add_argument("--gui", action="store_true", help="open the graphical interface")
    p.add_argument("--doctor", action="store_true", help="check that everything is installed")
    p.add_argument("--update", action="store_true", help="update yt-dlp (do this if downloads suddenly break)")
    p.add_argument("--version", action="version", version=f"ytgrab {__version__}")
    return p


def options_from_namespace(ns: argparse.Namespace) -> Options:
    return Options(
        urls=ns.urls, fmt=ns.format, quality=ns.quality, audio_quality=ns.audio_quality,
        out_dir=ns.output, playlist=ns.playlist, embed_thumbnail=not ns.no_thumbnail,
        sidecar=not ns.no_sidecar, split_chapters=ns.split_chapters, subs=ns.subs,
        section=ns.section, cookies_from_browser=ns.cookies_from_browser,
        cookies_file=ns.cookies, proxy=ns.proxy, rate_limit=ns.rate_limit,
        extra=shlex.split(ns.extra, posix=(os.name != "nt")) if ns.extra else [],
    )


def interactive_prompt() -> Options | None:
    """Text fallback when no URL was given and the GUI isn't available."""
    print(f"YTGrab {__version__} - press Ctrl+C to quit\n")
    try:
        url = input("YouTube link: ").strip()
        if not url:
            return None
        fmt = input(f"Format [{'/'.join(ALL_FORMATS)}] (mp4): ").strip().lower() or "mp4"
        o = Options(urls=[url], fmt=fmt)
        if fmt in VIDEO_FORMATS:
            o.quality = input(f"Max height [{'/'.join(QUALITIES)}] (best): ").strip() or "best"
        elif fmt in LOSSY_AUDIO:
            o.audio_quality = input(f"Bitrate kbps [{'/'.join(AUDIO_QUALITIES)}] (192): ").strip() or "192"
        d = input(f"Save to [{o.out_dir}]: ").strip()
        if d:
            o.out_dir = d
        return o
    except (KeyboardInterrupt, EOFError):
        print()
        return None


# --------------------------------------------------------------------------- #
# GUI (tkinter - ships with Windows Python; Ubuntu: sudo apt install python3-tk)
# --------------------------------------------------------------------------- #
def launch_gui() -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    _extend_path()
    root = tk.Tk()
    root.title(f"YTGrab {__version__}")
    root.minsize(720, 640)
    try:
        ttk.Style().theme_use("vista" if os.name == "nt" else "clam")
    except tk.TclError:
        pass

    q: queue.Queue = queue.Queue()
    cancel = threading.Event()
    state = {"worker": None, "last_files": []}

    pad = {"padx": 8, "pady": 4}
    frm = ttk.Frame(root, padding=10)
    frm.pack(fill="both", expand=True)
    frm.columnconfigure(1, weight=1)

    # --- URL(s)
    ttk.Label(frm, text="YouTube link(s)\n(one per line)").grid(row=0, column=0, sticky="nw", **pad)
    url_box = tk.Text(frm, height=3, wrap="none")
    url_box.grid(row=0, column=1, columnspan=3, sticky="ew", **pad)
    url_box.focus_set()

    # --- format / quality
    fmt_var = tk.StringVar(value="mp4")
    qual_var = tk.StringVar(value="best")
    aq_var = tk.StringVar(value="192")
    ttk.Label(frm, text="Format").grid(row=1, column=0, sticky="w", **pad)
    fmt_cb = ttk.Combobox(frm, textvariable=fmt_var, values=ALL_FORMATS, state="readonly", width=10)
    fmt_cb.grid(row=1, column=1, sticky="w", **pad)
    q_lbl = ttk.Label(frm, text="Max quality")
    q_lbl.grid(row=1, column=2, sticky="e", **pad)
    q_cb = ttk.Combobox(frm, textvariable=qual_var, values=QUALITIES, state="readonly", width=8)
    q_cb.grid(row=1, column=3, sticky="w", **pad)

    def sync_format(*_):
        f = fmt_var.get()
        if f in VIDEO_FORMATS:
            q_lbl.config(text="Max height")
            q_cb.config(values=QUALITIES, state="readonly", textvariable=qual_var)
        elif f in LOSSY_AUDIO:
            q_lbl.config(text="Bitrate (kbps)")
            q_cb.config(values=AUDIO_QUALITIES, state="readonly", textvariable=aq_var)
        else:
            q_lbl.config(text="Quality")
            q_cb.config(state="disabled")
    fmt_cb.bind("<<ComboboxSelected>>", sync_format)
    sync_format()

    # --- output dir
    out_var = tk.StringVar(value=str(Path.home() / "Downloads" / "YTGrab"))
    ttk.Label(frm, text="Save to").grid(row=2, column=0, sticky="w", **pad)
    ttk.Entry(frm, textvariable=out_var).grid(row=2, column=1, columnspan=2, sticky="ew", **pad)

    def browse():
        d = filedialog.askdirectory(initialdir=out_var.get() or str(Path.home()))
        if d:
            out_var.set(d)
    ttk.Button(frm, text="Browse…", command=browse).grid(row=2, column=3, sticky="w", **pad)

    # --- options
    opt = ttk.LabelFrame(frm, text="Keep / extras", padding=8)
    opt.grid(row=3, column=0, columnspan=4, sticky="ew", **pad)
    opt.columnconfigure(1, weight=1)
    playlist_v = tk.BooleanVar(value=False)
    thumb_v = tk.BooleanVar(value=True)
    side_v = tk.BooleanVar(value=True)
    split_v = tk.BooleanVar(value=False)
    ttk.Checkbutton(opt, text="Download whole playlist", variable=playlist_v).grid(row=0, column=0, sticky="w", columnspan=2)
    ttk.Checkbutton(opt, text="Embed cover art", variable=thumb_v).grid(row=0, column=2, sticky="w")
    ttk.Checkbutton(opt, text="Save description + timestamps as .txt", variable=side_v).grid(row=1, column=0, sticky="w", columnspan=2)
    ttk.Checkbutton(opt, text="Also split into one file per chapter", variable=split_v).grid(row=1, column=2, sticky="w")
    ttk.Label(opt, text="Subtitles (e.g. en,es)").grid(row=2, column=0, sticky="w", pady=3)
    subs_v = tk.StringVar()
    ttk.Entry(opt, textvariable=subs_v, width=14).grid(row=2, column=1, sticky="w")
    ttk.Label(opt, text="Only part (e.g. 1:30-4:00)").grid(row=2, column=2, sticky="e")
    sect_v = tk.StringVar()
    ttk.Entry(opt, textvariable=sect_v, width=14).grid(row=2, column=3, sticky="w", padx=4)
    ttk.Label(opt, text="Browser cookies").grid(row=3, column=0, sticky="w", pady=3)
    ck_v = tk.StringVar()
    ttk.Combobox(opt, textvariable=ck_v, width=12,
                 values=("", "firefox", "chrome", "edge", "brave", "chromium", "opera", "vivaldi")
                 ).grid(row=3, column=1, sticky="w")
    ttk.Label(opt, text="(only for age/sign-in-gated videos)", foreground="gray").grid(row=3, column=2, columnspan=2, sticky="w")

    # --- buttons
    btns = ttk.Frame(frm)
    btns.grid(row=4, column=0, columnspan=4, sticky="ew", **pad)
    go_btn = ttk.Button(btns, text="Download")
    go_btn.pack(side="left")
    cancel_btn = ttk.Button(btns, text="Cancel", state="disabled")
    cancel_btn.pack(side="left", padx=6)
    prev_btn = ttk.Button(btns, text="Preview info")
    prev_btn.pack(side="left")
    open_btn = ttk.Button(btns, text="Open folder")
    open_btn.pack(side="left", padx=6)
    ttk.Button(btns, text="Check setup", command=lambda: run_in_thread(check_setup)).pack(side="right")

    # --- progress + log
    bar = ttk.Progressbar(frm, mode="determinate", maximum=100)
    bar.grid(row=5, column=0, columnspan=4, sticky="ew", **pad)
    status = tk.StringVar(value="Ready")
    ttk.Label(frm, textvariable=status).grid(row=6, column=0, columnspan=4, sticky="w", **pad)
    logf = ttk.Frame(frm)
    logf.grid(row=7, column=0, columnspan=4, sticky="nsew", **pad)
    frm.rowconfigure(7, weight=1)
    log = tk.Text(logf, height=12, wrap="word", state="disabled", font=("Consolas" if os.name == "nt" else "monospace", 9))
    sb = ttk.Scrollbar(logf, command=log.yview)
    log.configure(yscrollcommand=sb.set)
    log.pack(side="left", fill="both", expand=True)
    sb.pack(side="right", fill="y")

    def write(msg: str):
        log.configure(state="normal")
        log.insert("end", msg.rstrip("\n") + "\n")
        log.see("end")
        log.configure(state="disabled")

    def pump():
        try:
            while True:
                kind, a, b = q.get_nowait()
                if kind == "log":
                    write(a)
                elif kind == "progress":
                    if a is None:
                        bar.configure(mode="indeterminate")
                        bar.start(12)
                    else:
                        bar.stop()
                        bar.configure(mode="determinate", value=a)
                    status.set(b)
                elif kind == "done":
                    bar.stop()
                    bar.configure(mode="determinate", value=100 if a == 0 else 0)
                    go_btn.config(state="normal")
                    cancel_btn.config(state="disabled")
                    status.set(b)
                elif kind == "call":
                    a()
        except queue.Empty:
            pass
        root.after(100, pump)

    def run_in_thread(fn):
        t = threading.Thread(target=fn, daemon=True)
        t.start()

    def current_options() -> Options:
        urls = [u.strip() for u in url_box.get("1.0", "end").splitlines() if u.strip()]
        return Options(
            urls=urls, fmt=fmt_var.get(), quality=qual_var.get(), audio_quality=aq_var.get(),
            out_dir=out_var.get().strip(), playlist=playlist_v.get(), embed_thumbnail=thumb_v.get(),
            sidecar=side_v.get(), split_chapters=split_v.get(), subs=subs_v.get(),
            section=sect_v.get(), cookies_from_browser=ck_v.get(),
        )

    def worker(o: Options):
        try:
            q.put(("log", f"Starting: {len(o.urls)} link(s) → {o.fmt}", None))
            code, files = run_download(
                o,
                on_progress=lambda p, t: q.put(("progress", p, t)),
                on_log=lambda m: q.put(("log", m, None)),
                cancel=cancel,
            )
            state["last_files"] = files
            if code == 130:
                q.put(("done", 1, "Cancelled"))
            elif code == 0:
                for f in files:
                    q.put(("log", f"Saved: {f}", None))
                q.put(("done", 0, f"Done - {len(files)} file(s) saved"))
            else:
                q.put(("done", 1, "Finished with errors - see log"))
        except Exception as e:  # noqa: BLE001
            q.put(("log", f"ERROR: {e}", None))
            q.put(("done", 1, "Error"))

    def start():
        o = current_options()
        if not o.urls:
            messagebox.showinfo("YTGrab", "Paste at least one YouTube link first.")
            return
        cancel.clear()
        go_btn.config(state="disabled")
        cancel_btn.config(state="normal")
        status.set("Working…")
        bar.configure(mode="determinate", value=0)
        run_in_thread(lambda: worker(o))

    def do_cancel():
        cancel.set()
        status.set("Cancelling…")

    def do_preview():
        o = current_options()
        if not o.urls:
            messagebox.showinfo("YTGrab", "Paste a YouTube link first.")
            return

        def job():
            try:
                q.put(("progress", None, "Fetching info…"))
                info = preview(o.urls[0], o.cookies_from_browser)
                lines = [
                    f"Title:    {info.get('title')}",
                    f"Channel:  {info.get('uploader') or info.get('channel')}",
                    f"Duration: {fmt_ts(info['duration']) if info.get('duration') else '?'}",
                ]
                ch = info.get("chapters") or []
                if ch:
                    lines.append(f"Chapters ({len(ch)}):")
                    lines += [f"   {fmt_ts(c['start_time'])}  {c.get('title', '')}" for c in ch]
                else:
                    lines.append("Chapters: none found")
                desc = (info.get("description") or "").strip()
                lines.append("Description: " + (desc[:300] + ("…" if len(desc) > 300 else "") if desc else "(empty)"))
                for ln in lines:
                    q.put(("log", ln, None))
                q.put(("done", 0, "Preview done"))
            except Exception as e:  # noqa: BLE001
                q.put(("log", f"ERROR: {e}", None))
                q.put(("done", 1, "Preview failed"))
        run_in_thread(job)

    def check_setup():
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            doctor()
        for ln in buf.getvalue().splitlines():
            q.put(("log", ln, None))

    def open_folder():
        d = Path(out_var.get()).expanduser()
        d.mkdir(parents=True, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(str(d))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(d)])
            else:
                subprocess.Popen(["xdg-open", str(d)])
        except Exception as e:  # noqa: BLE001
            messagebox.showerror("YTGrab", f"Couldn't open folder: {e}")

    go_btn.config(command=start)
    cancel_btn.config(command=do_cancel)
    prev_btn.config(command=do_preview)
    open_btn.config(command=open_folder)

    write("Paste a link, pick a format, press Download.")
    write("Chapters/timestamps and the description are kept automatically.")
    root.after(100, pump)
    root.after(300, lambda: run_in_thread(check_setup))
    root.mainloop()
    return 0


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")      # type: ignore[union-attr]
        except Exception:  # noqa: BLE001
            pass
    ns = make_parser().parse_args(argv)
    _extend_path()

    if ns.doctor:
        return doctor()
    if ns.update:
        return update_ytdlp()

    if not ns.urls:
        if have_module("tkinter"):
            try:
                return launch_gui()
            except Exception as e:  # e.g. no display on a headless box
                print(f"(GUI unavailable: {e}) - falling back to text mode\n")
        o = interactive_prompt()
        if o is None:
            return 0
    else:
        if ns.gui:
            return launch_gui()
        o = options_from_namespace(ns)

    try:
        code, files = run_download(o)
    except (RuntimeError, ValueError) as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    for f in files:
        print(f"Saved: {f}")
    return code


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nCancelled.")
        sys.exit(130)
