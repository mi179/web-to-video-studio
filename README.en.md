# Web-to-Video Studio

[简体中文](README.md)

Give it a web page and a storyboard (a JSON file) and it "performs" the page for you: clicks buttons, scrolls, highlights things, while adding AI narration and subtitles, then renders a landscape 16:9 or portrait 9:16 MP4. For people who want an explainer video for their own page, tool or demo without screen-recording and editing by hand.

![A frame from a rendered video: a demo test page (a greenhouse monitor with fake data), the cursor clicking a button, auto-generated subtitle at the bottom](docs/images/screenshot.png)

## Download and install

There is no packaged release; run it from source.

### Supported systems

| System | Status |
| --- | --- |
| macOS (Apple silicon) | Tested: environment check, storyboard validation, dry run and real render all work |
| macOS (Intel) | Not tested |
| Linux | Not tested (the code looks for Linux CJK fonts and browsers, but it has never been run there) |
| Windows | Not tested |

### Requirements

- Python 3.11 or newer
- ffmpeg, a full build with the `libx264` encoder and filters such as `loudnorm` and `sidechaincompress` (`brew install ffmpeg` on macOS)
- Chrome / Edge, or a Chromium installed through Playwright
- A CJK font for Chinese subtitles (bundled with macOS; elsewhere point `W2V_FONT_PATH` at a font file)
- Internet access: the default voice, edge-tts, uses Microsoft's online speech service

### Install

At the repository root:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt

# No Chrome / Edge? Install Chromium into the repo's .pw-browsers (found automatically)
PLAYWRIGHT_BROWSERS_PATH=.pw-browsers .venv/bin/python -m playwright install chromium

# Environment check: lists anything missing and exits with code 1
.venv/bin/python w2v.py check
```

The fix commands printed by `check` contain a Python path from the author's machine; replace it with your own `.venv/bin/python`.

## Quick start: a 10-second video

The bundled storyboard `storyboards/vxlan-mlag-60s.json` points at a page that is not public, **so it will not run for anyone else**. Use this minimal example instead.

In an empty folder, create `demo.html`:

```html
<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <title>演示页</title>
  <style>
    body { font-family: sans-serif; background: #0f172a; color: #e2e8f0; padding: 60px; }
    .card { border: 1px solid #334155; border-radius: 12px; padding: 24px; width: 360px; }
    button { font-size: 20px; padding: 10px 24px; margin-top: 24px; }
  </style>
</head>
<body>
  <h1>我的小工具</h1>
  <div class="card" id="status">当前状态：<b id="state">未开始</b></div>
  <button id="start" onclick="document.getElementById('state').textContent='运行中'">开始</button>
</body>
</html>
```

In the same folder, create the storyboard `demo.json`:

```json
{
  "meta": { "title": "最小示例", "output_name": "hello-demo" },
  "target": "demo.html",
  "aspect": "16:9",
  "tts": { "provider": "edge-tts", "voice": "zh-CN-YunxiNeural" },
  "scenes": [
    {
      "id": "s1",
      "narration": "这是一个最小的演示页面，先看看当前状态。",
      "actions": [ { "type": "spotlight", "selector": "#status", "duration_ms": 1500 } ]
    },
    {
      "id": "s2",
      "narration": "点一下开始按钮，状态就变成运行中。",
      "actions": [ { "type": "click", "selector": "#start" }, { "type": "wait", "ms": 800 } ]
    }
  ]
}
```

For English narration, change the `narration` text and set `voice` to an English edge-tts voice.

Then, inside that folder (replace `<repo>` with where you cloned the repository):

```bash
<repo>/.venv/bin/python <repo>/w2v.py validate demo.json            # check the storyboard format only
<repo>/.venv/bin/python <repo>/w2v.py render demo.json --dry-run     # rehearse the actions, no voice, no recording
<repo>/.venv/bin/python <repo>/w2v.py render demo.json --output-dir out
```

The last step goes online for the voice. When it succeeds, `out/` contains `hello-demo-16x9.mp4` plus a few JSON reports. On the author's Mac this example finished in about 20 seconds with every output check passing.

For your own video, point `target` at your page (a local HTML path or an `http(s)://` URL) and edit the scenes as described below.

## Features

- **Audio first:** narration is synthesized first to get real durations, then the page is performed to that timing, so picture and voice line up
- **Subtitles:** each line appears when its first word is spoken; Chinese line breaking; subtitles move out of the way of highlighted areas
- **Real interaction:** clicks are real mouse events; a disabled or covered button fails loudly, naming the scene and step, instead of being skipped
- **Two aspect ratios:** `--aspect 16:9`, `9:16` or `both`
- **Background music:** optional, ducked under the voice
- **Automatic output checks:** codec, resolution, frame rate, duration, loudness, subtitle margins and more; any failure exits non-zero
- **Several voice providers:** edge-tts by default (free, word-level timestamps); also CosyVoice, Fish Speech and OpenAI-compatible APIs (no word timestamps, so subtitle timing is estimated by character count; only tested against local stand-ins, never a real service)

## Commands

| Command | What it does |
| --- | --- |
| `check` | Environment check |
| `validate <storyboard>` | Validate the storyboard only |
| `render <storyboard>` | Render the video |

Common `render` options:

| Option | Meaning |
| --- | --- |
| `--aspect 16:9\|9:16\|both` | Aspect ratio; defaults to the storyboard's `aspect` |
| `--dry-run` | Rehearse every action to catch bad selectors, disabled buttons, overlaps |
| `--no-bgm` | No background music |
| `--retry-scene ID` | Re-synthesize the voice for one scene (repeatable); others use the cache |
| `--output-dir DIR` | Output folder, default `outputs` in the current directory |
| `--work-dir DIR` | Intermediate files, default `./.w2v-work/<output_name>` |
| `--sub-engine rgba\|ass\|none` | Subtitles: `rgba` (default, burned in), `ass` (burned in via libass), `none` (not burned in, sidecar `.ass` only) |
| `--no-burn-subtitles` | Same as `--sub-engine none` |
| `-v` | Verbose output |

## Storyboard fields

```jsonc
{
  "meta": { "title": "…", "output_name": "demo-60s" },   // output_name: letters, digits, . _ - only
  "target": "page/index.html",                            // local HTML (relative to the storyboard) or URL
  "aspect": "16:9",                                       // 16:9 or 9:16
  "theme_init": [ /* actions run before recording, not in the video */ ],
  "tts": { "provider": "edge-tts", "voice": "zh-CN-YunxiNeural", "rate": "+0%" },
  "bgm": { "path": "assets/ambient-tech-bgm.wav", "volume_db": -20, "duck_db": -10 },  // optional
  "subtitle": { "font_size": 42 },                        // optional; margins, colors, etc.
  "stage": { "ready_timeout_ms": 8000 },                  // optional
  "scenes": [
    { "id": "s1", "narration": "…", "highlight_words": ["VXLAN"], "pad_after_ms": 300,
      "actions": [ { "type": "click", "selector": "#btn" } ] }
  ]
}
```

- `scenes[].id`: letters, digits, `_`, `-`, up to 64 characters (used in cache file names).
- Action types: `click` `hover` `scrollIntoView` `wait` `eval` `spotlight` `director`. Optional fields: `timeout_ms`, `nth`, `duration_ms`, `padding`, `allow_js_click`, `fallback`.
- To let the page cooperate (e.g. flash a card on cue), it can expose a "director" interface; see [docs/director-contract.md](docs/director-contract.md) (Chinese). Not required.
- Other voice providers: `cosyvoice` (env `COSYVOICE_API_URL` `COSYVOICE_SPEAKER` `COSYVOICE_API_KEY` `COSYVOICE_SAMPLE_RATE`), `fish-speech` (`FISH_SPEECH_API_URL` `FISH_SPEECH_REFERENCE_ID` `FISH_SPEECH_API_KEY`), `openai` (`OPENAI_API_KEY` `OPENAI_BASE_URL` `OPENAI_TTS_MODEL`). Custom adapter: subclass `studio.tts.TTSAdapter` and call `register_adapter(name, cls)`.

## Output files

| File | Contents |
| --- | --- |
| `<output_name>-16x9.mp4` / `-9x16.mp4` | The video: H.264 + AAC 48 kHz stereo |
| `timing-manifest.json` | Per-scene timing, word timestamps, subtitle positions |
| `render-report.json` | Voice cache, loudness, render settings, output check results |
| `recording-report.json` | Actual timing of each scene and action, highlight areas |

The `.ass` subtitle backup goes to `ass/` inside the work folder by default (so players do not auto-load it and show double subtitles); with `--no-burn-subtitles` it sits next to the video.

## FAQ

**`check` says no browser?**
Install Chrome or Edge, or install Chromium into the repo's `.pw-browsers` with the command above.

**Subtitles show boxes / `check` finds no CJK font?**
Set `W2V_FONT_PATH=<font file>` (for `.ttc` files, `W2V_FONT_INDEX` picks the face).

**Does it work offline?**
The default edge-tts needs the internet. Synthesized voice is cached; unchanged text is not requested again.

**Does `--dry-run` write files?**
Yes, a `dry-run-report.json` under `outputs/` in the current directory.

**Why does it re-record every time?**
On purpose: changes to the page or actions always show up in the video. Only the voice is cached.

## Implementation details

Pipeline: speech synthesis (word timestamps) → timing manifest → Playwright performs and records the page to that timing (30 fps) → subtitles → FFmpeg mix (voice loudness normalization + background music ducking) → output checks.

**Subtitles**
- Start times come from edge-tts word boundaries, within one frame; pauses extend the previous line instead of delaying the next.
- Chinese text is broken into lines with a global optimizer that keeps highlighted words, IPs and ports intact; overlong tokens wrap by pixel width and shrink down to `min_font_size`, and if they still do not fit the render fails instead of silently cutting text.
- Highlight positions and times are recorded during capture; overlapping subtitles are moved away smoothly at compose time.
- Upcoming highlight targets are scrolled early into the area not covered by subtitles.

**Performance**
- Each scene's actions get a time budget from the narration; when tight, waits, cursor moves and highlight dwell are compressed proportionally, and if it still does not fit the report names the action and by how many milliseconds.
- Clicks use real mouse events; only actions with `"allow_js_click": true` fall back to DOM `click()`, and that is logged (disabled controls are never allowed).

**Audio**
- Scene audio is padded with silence and concatenated, then normalized with two-pass `loudnorm` to about −17 LUFS.
- Background music is sidechain-compressed by the voice and fades out at the end.

**Cache**
- Voice cache keys include text, voice, rate, pitch and adapter settings; file hash and duration are checked every time and broken entries are regenerated.
- Recordings are never cached.

**Output checks** (any failure exits non-zero; details in `render-report.json`)
`moov` before `mdat` · H.264/yuv420p + AAC · resolution · 30 fps · audio/video duration within 150 ms of the manifest · not silent · loudness −21 to −13 LUFS · background music fades at the end · no full-screen flashes · subtitles inside safe margins · no subtitle/highlight overlap.

## Development notes

- [Director contract](docs/director-contract.md)
- Final synthesis notes: [docs/synthesis-final.md](docs/synthesis-final.md)
- Multi-model blind review and acceptance records: [decision.md](decision.md), [docs/review-r1.md](docs/review-r1.md), [docs/review-r2.md](docs/review-r2.md), [docs/r2-postfix-verification.md](docs/r2-postfix-verification.md), [spec/BLIND_RUBRIC.md](spec/BLIND_RUBRIC.md)
- License: [MIT](LICENSE)
