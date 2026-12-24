# YTGrab - YouTube link → mp4 / mp3 / anything, with timestamps + description kept

One Python script (`ytgrab.py`) on top of **yt-dlp** and **ffmpeg**. Windows and Ubuntu.
No arguments = graphical window. With a link = command line.

## What "keeps timestamps and description" means

| What | How it's kept |
|---|---|
| **Timestamps (chapters)** | Embedded as real chapters (they show up in VLC, mpv, Plex, Apple/Android players…) **and** always saved as `<name>.chapters.txt` in the familiar `0:00 Intro` format. If YouTube has no official chapters but the description contains `0:00 Intro` style lines, those are turned into chapters automatically. |
| **Description** | Embedded in the file's metadata (`description` + `comment` tags) **and** always saved as `<name>.description.txt` (with title, channel, URL, date). |
| Title, channel, date, URL, cover art | Embedded where the format allows. |

Embedding support depends on the container (checked with ffmpeg):

| Format | Embedded chapters | Notes |
|---|---|---|
| mp4, mkv, webm, mov | yes | mp4/mkv/mov can also embed subtitles + cover art |
| mp3, m4a, opus | yes | cover art embedded |
| avi, flv, aac, ogg, flac, wav | no (format limitation) | the `.chapters.txt` / `.description.txt` files still keep everything |

Extras: `--split-chapters` also saves one file per chapter; `--section 1:30-4:00` downloads only a clip.

## Install

### Windows 10/11
1. Download/unzip this folder anywhere.
2. Double-click **`windows\install.bat`**. It sets up a private Python environment, installs yt-dlp, and uses `winget` to install **Python**, **ffmpeg** and **Deno** if they're missing.
3. Double-click **`windows\run.bat`** to open the app.

*(No winget? Install Python 3.10+ from python.org, ffmpeg from gyan.dev - or just drop `ffmpeg.exe` + `ffprobe.exe` into a `bin` folder next to `ytgrab.py` - and Deno from deno.com.)*

### Ubuntu / Debian (22.04+)
```bash
bash ubuntu/install.sh          # add --no-gui on a server (skips python3-tk)
./ubuntu/run.sh                 # GUI (text prompt if there's no display)
```

## Command line

```
run.bat   "URL" [options]        (Windows - keep the quotes, URLs contain &)
./ubuntu/run.sh 'URL' [options]  (Ubuntu)
```

```
ytgrab URL                              mp4, best H.264 quality (up to 1080p)
ytgrab URL -f mp3 -a 320                320 kbps mp3
ytgrab URL -f mkv -q 2160               4K mkv
ytgrab URL -f m4a --split-chapters      m4a + a separate file per chapter
ytgrab PLAYLIST_URL --playlist -f opus -o D:\Music
ytgrab URL --section 1:30-4:00 -f mp3   just that part
ytgrab URL --subs en                    also grab English subtitles
ytgrab URL --cookies-from-browser firefox   age/sign-in-gated videos
ytgrab --doctor                         check ffmpeg / yt-dlp / Deno / tkinter
ytgrab --update                         update yt-dlp (do this first if downloads break)
```
Formats: `mp4 mkv webm mov avi flv mp3 m4a aac opus flac wav ogg`.
Output goes to `~/Downloads/YTGrab` unless you pass `-o`.

## Notes / troubleshooting
* **Downloads suddenly fail or only low quality appears** → `--update`, and make sure Deno is installed (`--doctor` tells you). yt-dlp now needs a JavaScript runtime for full YouTube support; Deno is enabled automatically, Node 20+/Bun/QuickJS are detected as fallbacks.
* **mp4/mov/avi/flv "best"** means best *H.264* (max 1080p on YouTube) so files play everywhere. For 1440p/4K use `-f mkv` or `-f webm`, or an explicit `-q 2160`.
* **mov/avi/flv/webm** are produced by re-encoding when needed, so they take longer.
* "Sign in to confirm you're not a bot" → use `--cookies-from-browser <your browser>`.
* Only download content you own, that is licensed for it, or that you otherwise have permission to copy; YouTube's Terms of Service restrict downloading.
