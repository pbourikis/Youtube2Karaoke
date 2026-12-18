# Kyma · YouTube2Karaoke

Turn a recording into a karaoke MP4. Kyma lowers the lead vocal, highlights each word as it is sung and shows the next line underneath. It recognizes **Greek, Spanish and English** on your computer. You can paste your own lyrics, look them up or fix individual words by ear.

**[Download Kyma.exe for Windows x64](https://raw.githubusercontent.com/pbourikis/Youtube2Karaoke/v1.1.1/Windows/Kyma.exe)** · [All releases and checksums](https://github.com/pbourikis/Youtube2Karaoke/releases/latest) · [Watch the 24-second demo](https://github.com/pbourikis/Youtube2Karaoke/raw/main/web/sample.mp4) · [Run from source](#run-from-source)

## Start on Windows

1. Save **Kyma.exe** in a folder you can write to, such as `C:\Kyma`. You need a 64-bit Windows 10 or 11 PC. Python, administrator access and a separate installer are unnecessary.
2. Double-click the file. Keep the console window open. The first launch downloads about **193 MB** of tools and opens Kyma in your default browser. If the browser stays closed, copy the local address from the console.
3. Choose **Demo → Create demo** for a quick test. This uses the included music and timed lyrics, so it skips the AI downloads.
4. To quit, press **Ctrl+C** in the console. To move Kyma to a different folder or drive, take **both** `Kyma.exe` and `KymaData` with you.

The first real song downloads the models you need. The default combination is about **553 MB**. Allow several GB of free space for tools, models, temporary audio and videos. Later runs reuse the downloads. You can process local files offline once the required models are ready.

> **Download safety** · The Windows executable is unsigned. Windows may show an unknown publisher warning. Use the download link at the top of the [release page](https://github.com/pbourikis/Youtube2Karaoke/releases/latest). You can compare the output of `Get-FileHash .\Kyma.exe -Algorithm SHA256` in PowerShell with [SHA256SUMS.txt](https://raw.githubusercontent.com/pbourikis/Youtube2Karaoke/v1.1.1/Windows/SHA256SUMS.txt). If they differ, discard the download.

![Kyma studio with a song link, language, lyric and vocal controls, trim settings and a word highlighted in the video preview](docs/studio.png)

## Make your first video

**1. Pick a source you have permission to use.**

| Choose | What to do |
| --- | --- |
| **File** | Drop an MP3, WAV, FLAC, M4A, MP4 or another supported recording onto the file box. The browser accepts files up to 2 GB. |
| **YouTube** | Paste a link to one recorded video. Kyma selects the best available audio stream. Availability depends on YouTube. |
| **Spotify** | Paste a single song link and select **Find**. Check the title, artist and duration. Select **Use file**, paste a matching YouTube link or pick a result from **Find on YouTube**. |
| **Record** | Choose **File → Record from mic or line-in**, select an input, press **Start recording** and allow microphone access. Stop, listen, then choose **Save FLAC** or **Use recording**. |

Spotify links provide song details only. No account or API key is needed. Kyma never captures Spotify playback. Verify the version you pick, especially for live recordings and remixes. Albums and playlists are unsupported.

**2. Choose the sound and lyrics.** Start with **Auto-detect** or set the language yourself. At **0%** Kyma tries to remove the singer. Try **15–25%** for a guide vocal. **100%** keeps the original mix and skips separation. If you have the lyrics, choose **Add or search** before starting.

**3. Set the edges and background.** Choose **Trim silence** from the options below. Keep **Random** for a surprise or pick a color. **More settings** includes the title, recognition model, a second vocal separation pass and 720p or 1080p output.

**4. Select Create karaoke.** This can take several minutes on a CPU. Preview the result, open **Edit lyrics** to make corrections or choose **Download MP4**. Kyma also saves the project automatically. Reopen it from **My projects**.

### Trim silence

| Mode | What happens |
| --- | --- |
| **Off** | Keeps the entire track. This is the default. |
| **Silence only** | Removes quiet lead-in and trailing silence of at least 0.75 seconds, leaving about a quarter second at each trimmed edge. |
| **Smart trim** | Also ignores brief, isolated sounds beyond a long pause at either end. Listen to the result if your song has a count-in, a distant last note or a hidden ending. |

Kyma checks the original stereo mix before removing vocals. It preserves pauses **inside** the song, keeps the source file untouched and shows how much time it removed from each end. To change the cut, start a new project from the original recording.

## Get the lyrics right

**For rapid vocals or a strong accent**, choose the language explicitly, paste the full text in performance order and try **Large v3 Turbo**. Include each repeated chorus. A larger model can help, but unusual names, layered vocals and ad-libs still need a listen.

### Already have a link to the lyrics?

1. Choose your recording as usual. Leave the YouTube or Spotify link in the source box.
2. Choose **Add or search → Lyrics URL**. Paste the address of a public lyrics page and click **Import lyrics**. Pasting a link into the empty **Text** box also opens this tab.
3. Check the preview. Fix any missing lines, extra credits or repeated choruses. Select **Use lyrics → Create karaoke** to time the words against the singer.
4. For a saved video, open **My projects → Edit lyrics → Add or search → Lyrics URL**. Import the page, choose **Match**, listen to the result and select **Export MP4 again**. Kyma reuses the saved audio.

<details>
<summary>Show the Lyrics URL tab</summary>

![The Lyrics URL tab with the page address field and Import lyrics button](docs/lyrics-url.png)

</details>

Kyma reads public HTTPS pages with lyrics in the HTML, including supported layouts on letras.top, and direct TXT or LRC links. The page must be accessible without signing in or running JavaScript. If Kyma can’t find the lyrics, paste the text under **Text**. Check that you have permission to use the words.

**Does the page say `(x2)` or `(χ4)`?** Leave the mark at the end of the line. When matching a complete plain-text song, Kyma checks for an earlier copy of the chorus. If it cannot identify a longer section, it checks the last line. Kyma checks the words before and after the section and adds only repeats supported by the transcript. **Repeats matched 3 of 4** means three passes were found in the recording. To set an exact count yourself, remove the mark and paste the section as many times as it is sung.

### Other ways to add and adjust lyrics

- **Paste or import.** In **Add or search → Text**, paste the full text with one lyric line per row or choose **Open TXT or LRC**. Use UTF-8. Plain text works without timestamps. Kyma matches the words it heard, checks missing words against the vocal track and marks uncertain timing estimates.
- **Look up lyrics.** In **Add or search → Search online**, enter the title and artist. Pick the closest recording from [LRCLIB](https://lrclib.net/). If a title in Greek has no results, try the exact spelling used in the official release, including any Latin lettering.
- **Let Kyma search.** Tick **Automatically search by song title** and pick **Enable**. For local files, leave **More settings → Video title** blank to use the title and artist stored in the file. Kyma checks the full artist credit first and can try the lead artist for a collaboration. It uses the filename if the tags are missing. Enter a video title to override the lookup.
- **Check different versions.** A music video can have a longer intro than the album recording. Kyma compares the words and timestamps to find a consistent time shift. Check the artist, title and shift in the results. If there is no close match, Kyma keeps the transcript when available.
- **Fix a passage.** In **Edit lyrics → Add or search**, paste the corrected section with a few correct words on each side and tick **Replace this passage only**.
- **Fill a missing section.** If you see **Check gaps**, pick a time range and press **Listen**. Paste only the missing words and select **Preview timing**. Kyma fits them inside that gap and keeps the surrounding words in place. Leave instrumental breaks empty.
- **Check the timing.** Play the guide and follow the highlighted row. Use **▶** to hear one word, **Next estimate** to jump to uncertain timings and **↵** to end a line. Adjust a word's start and end in seconds. If all lyrics appear early, increase **Offset (s)**. For example, `0.25` delays them by a quarter second.
- **Try a different model.** Choose **Edit lyrics → Retry recognition** on a project with a saved vocal track. Pick the language and model. Tick **Keep my words and only update the timing** to preserve your text. Untick it to see a fresh transcript. Kyma reuses the saved audio. Close the editor to discard the preview or choose **Export MP4 again** to save.

When the isolated vocal track contains a long active section with no recognized words, Kyma retries that section locally. A retry can add processing time. It leaves the music and playback speed unchanged.

### Choose a model

| Model | Approximate download | When to try it |
| --- | ---: | --- |
| Tiny | 78 MB | Quick checks on slower computers |
| Base | 148 MB | Short clips or limited memory |
| Small | 486 MB | Default for a first song |
| Medium | 1.5 GB | A second pass on difficult vocals |
| Large v3 Turbo | 1.6 GB | Fast vocals or a difficult mix |
| Large v3 | 3.1 GB | A further attempt when you have time and memory |

**Ready** means the model is already available locally. Vocal separation uses a separate 67 MB UVR model. Only models you choose are downloaded. The portable app can copy a selected model from an earlier Kyma installation's default cache on the same PC.

## Find your files

Windows portable projects are in `KymaData\Videos` next to the executable. Source installations use `Videos` in the project folder. Every new song gets its own folder. Keep the whole project together for editing.

| File | Contents |
| --- | --- |
| `karaoke.mp4` | 30 fps H.264 video with the highlighted lyrics and stereo AAC audio targeting 320 kbps |
| `music.flac` | The selected mix as 24-bit, 44.1 kHz stereo FLAC |
| `lyrics.lrc` | Enhanced LRC with line and word timestamps |
| `lyrics.json` | Editable words, times, recognition results and project settings |
| `guide.m4a` | Listening copy with the singer, when vocals were reduced |
| `voice.flac` | Mono recognition audio for matching lyrics and retrying a model, when available |

A FLAC preserves the processed signal without further lossy compression. It cannot restore detail already lost in an MP3 or streamed source. Vocal removal can leave some singing behind or affect instruments. Recording uses the browser's audio input at its reported sample rate, up to 10 minutes or 256 MB of raw audio.

## Privacy and permitted use

Audio processing, transcription, alignment and video rendering run on your computer. The browser connects to a local server on `127.0.0.1`. Kyma downloads its tools and models from PyPI, GitHub and Hugging Face as needed. Spotify lookups send the track ID to Spotify. YouTube requests send the selected link or search terms to YouTube.

Lyrics searches are optional. LRCLIB receives the song title and, when available, artist. For a new local file, automatic search can read these two tags or use the filename without its extension. Set a video title before enabling automatic search if the file has a sensitive name or tags. Your audio, transcript and other file tags stay local.

**Lyrics URL** requests the page you choose and can follow up to three public HTTPS redirects. Use a public link without private access tokens. Kyma does not use your browser cookies, run page scripts or send your recording to the site. The project saves the words and their timing. It does not store the page URL.

Use music **and lyrics** you own or have permission to download, adapt and use in video. For Creative Commons material, check that the license allows your intended use and follow its attribution and sharing conditions. A paid streaming subscription alone does not grant recording or video synchronization rights. Follow the [Spotify terms](https://www.spotify.com/legal/end-user-agreement/), [Spotify developer policy](https://developer.spotify.com/policy) and [YouTube terms](https://www.youtube.com/t/terms). You are responsible for your inputs and how you use or share the results. The project authors do not grant rights to third-party material or accept responsibility for misuse.

## Troubleshooting

| Problem | Try this |
| --- | --- |
| First launch stopped | Check your connection, available disk space and write permissions. Reopen `Kyma.exe` in a short folder path. Run `.\Kyma.exe --check` from PowerShell in that folder to check the tools. |
| A model seems slow | Watch the MB counter. Public Hugging Face downloads work without an account and may be rate limited. A Windows symlink warning in an older build concerns disk space. Neither notice changes recognition quality. |
| My computer runs out of memory | Switch to Small or Base and export at 720p. Close other memory-heavy apps. |
| YouTube rejects a link | Try a local recording you have permission to use. If search is unavailable, choose **Search on YouTube** and paste a matching link. Some videos require sign-in or restrict access. |
| The browser blocks recording | Allow microphone access for the local page. Use a current Chrome, Edge or Firefox browser. Check the selected input and level meter. |
| I want to update | Quit Kyma. Replace `Kyma.exe` with the latest release and keep `KymaData`. To bring over old source projects, copy their complete song folders from `Videos` into `KymaData\Videos`. |

## Run from source

On macOS, Linux or Windows, install a **64-bit Python 3.11–3.13** interpreter. Python 3.12 or 3.13 is recommended. [Download the source ZIP](https://github.com/pbourikis/Youtube2Karaoke/archive/refs/heads/main.zip) and extract it, or use Git.

```sh
git clone https://github.com/pbourikis/Youtube2Karaoke.git
cd Youtube2Karaoke
python3 start.py
```

On Windows, double-click `Start.bat` or run `py start.py`. On macOS you can also run `sh Start.command`. The launcher creates a local `.venv` and installs dependencies including FFmpeg and Deno. If your Linux distribution packages `venv` separately, install its `python3-venv` package. Run `python3 start.py --update` to update source dependencies.

<details>
<summary><strong>Command-line examples</strong></summary>

Substitute `py start.py` on Windows or `.\Kyma.exe` with the portable release. Put links and paths in quotes.

```sh
python3 start.py --demo
python3 start.py "my song.flac" --lang el --model large-v3-turbo --lyrics lyrics.txt --smart-trim
python3 start.py "my song.mp3" --lang el --lyrics-url "https://lyrics.example/song"
python3 start.py "https://www.youtube.com/watch?v=VIDEO_ID" --lang es --online --trim-silence
python3 start.py "https://open.spotify.com/track/TRACK_ID" --audio "my recording.wav" --lang en
python3 start.py --project "Videos/My song" --lyrics fix.txt --partial
python3 start.py --project "Videos/My song" --lyrics-url "https://lyrics.example/song"
python3 start.py --project "Videos/My song" --relisten --lang el --model large-v3 --lyrics lyrics.txt
python3 start.py --project "Videos/My song" --offset 0.2 --theme ocean
python3 start.py --help
```

With a Spotify link in an interactive terminal, omit `--audio` to choose a recording. The `--project` commands update the saved project directly. New songs can use `--vocals 100` to keep the original mix, `--denoise` for two separation passes or `--height 720` for a smaller video. CPU is the default. `--device cuda` applies to Whisper and requires a compatible NVIDIA setup.

To skip transcription entirely, pass `--lyrics times.json` with [timed words like these](assets/demo.json). Use increasing, non-overlapping `start` and `end` times in seconds and optional `break_after` flags. For a new song, local timed references should use the original recording's timeline.

</details>

<details>
<summary><strong>Build, tests and credits</strong></summary>

See [Build the Windows portable release](portable/README.md) for the launcher, pinned packages, checksums and smoke tests.

After first launch, run `.venv/bin/python -m unittest discover -s tests -v` or `.venv\Scripts\python.exe -m unittest discover -s tests -v` on Windows. The tests use local fixtures and require no network or AI models. They cover source selection, stereo audio, edge trimming, word timing, editing, portable setup, recording and actual MP4 frames.

Kyma uses [yt-dlp](https://github.com/yt-dlp/yt-dlp) with [Deno](https://deno.com/), [UVR-MDX-NET-Inst_HQ_3](https://github.com/TRvlvr/model_repo/releases/tag/all_public_uvr_models) with [ONNX Runtime](https://onnxruntime.ai/), [faster-whisper](https://github.com/SYSTRAN/faster-whisper), [CTranslate2](https://github.com/OpenNMT/CTranslate2) and [FFmpeg](https://ffmpeg.org/) via imageio-ffmpeg. A custom `IMAGEIO_FFMPEG_EXE` needs libass and libx264 support.

The Inter font and its static Kyma Display variant come from [Inter](https://github.com/rsms/inter) under the [SIL Open Font License 1.1](assets/OFL.txt). The included demo music and multilingual lyrics were created for Kyma.

</details>
