# Web-to-Video Studio 网页变视频

[English](README.en.md)

把一个网页按你写好的分镜剧本（一份 JSON）自动“演”一遍：点按钮、滚动、高亮重点，同时配上 AI 语音和字幕，合成横屏 16:9 或竖屏 9:16 的 MP4。适合想给自己的网页、小工具或实验页面做讲解视频，又不想手动录屏剪辑的人。

![成片里的一帧：用来测试的演示网页（温室监控，数据是假的），鼠标正在点按钮，底部是自动生成的字幕](docs/images/screenshot.png)

## 下载和安装

没有打包好的安装包，从源码运行。

### 支持哪些系统

| 系统 | 状态 |
| --- | --- |
| macOS（Apple 芯片） | 已测：环境自检、剧本校验、预演和真实渲染都跑通过 |
| macOS（Intel） | 没测过 |
| Linux | 没测过（代码里有找 Linux 中文字体和浏览器的逻辑，但没实际跑过） |
| Windows | 没测过 |

### 需要准备

- Python 3.11 或更新版本
- ffmpeg（要带 `libx264` 编码器和 `loudnorm`、`sidechaincompress` 等滤镜的完整版；macOS 上 `brew install ffmpeg` 即可）
- Chrome / Edge，或者用 Playwright 装一个 Chromium
- 一款中文字体（macOS 自带；其他系统可以用环境变量 `W2V_FONT_PATH` 指定字体文件）
- 能联网：默认的语音服务 edge-tts 要连微软的在线语音

### 安装步骤

在仓库根目录：

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt

# 电脑上没有 Chrome / Edge 时，装一个 Chromium 到仓库里的 .pw-browsers（程序会自动找到它）
PLAYWRIGHT_BROWSERS_PATH=.pw-browsers .venv/bin/python -m playwright install chromium

# 环境自检：缺什么会列出来，退出码 1
.venv/bin/python w2v.py check
```

自检提示的修复命令里，Python 路径写的是作者电脑上的位置，照着换成你自己的 `.venv/bin/python` 就行。

## 快速开始：做一段 10 秒的小视频

仓库里自带的示例剧本 `storyboards/vxlan-mlag-60s.json` 指向一个没有公开的网页，**别人拿到仓库是跑不起来的**。下面这个最小例子可以直接用。

找个空文件夹，新建 `demo.html`：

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

同一个文件夹里新建 `demo.json`（剧本）：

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

然后在这个文件夹里运行（把 `<仓库目录>` 换成你放仓库的位置）：

```bash
<仓库目录>/.venv/bin/python <仓库目录>/w2v.py validate demo.json            # 只检查剧本格式
<仓库目录>/.venv/bin/python <仓库目录>/w2v.py render demo.json --dry-run     # 只预演动作，不配音不录屏
<仓库目录>/.venv/bin/python <仓库目录>/w2v.py render demo.json --output-dir out
```

最后一步会联网合成语音，成功后在 `out/` 里得到 `hello-demo-16x9.mp4`，旁边还有几份 JSON 报告。在作者的 Mac 上这个例子大约 20 秒跑完，所有成片检查都通过。

要做自己的视频，就把 `target` 换成你的网页（本地 HTML 路径，或 `http(s)://` 网址），再按下面的字段说明改分镜。

## 功能

- **语音先行**：先合成配音拿到每句的真实时长，再按时长去演网页，画面和声音对得上
- **字幕**：字幕在每个词被读出来的那一刻出现；中文自动断行；字幕会自动避开正在高亮的区域
- **真实交互**：点击走真实鼠标事件；按钮被禁用、被遮挡会直接报错并说明是哪一镜哪一步，不会悄悄跳过
- **两种画幅**：`--aspect 16:9`、`9:16` 或 `both`
- **背景音乐**：可选，人声说话时自动压低
- **成片自动检查**：编码、分辨率、帧率、时长、响度、字幕是否出界等，任一项不过就以非零退出码结束
- **多种配音**：默认 edge-tts（免费、有词级时间戳）；也支持 CosyVoice、Fish Speech、OpenAI 兼容接口（这三种没有词级时间戳，字幕时间按字数估算；目前只用本地替身测过，没连过真实服务）

## 命令

| 命令 | 作用 |
| --- | --- |
| `check` | 环境自检 |
| `validate <剧本>` | 只校验剧本格式 |
| `render <剧本>` | 渲染成片 |

`render` 常用选项：

| 选项 | 说明 |
| --- | --- |
| `--aspect 16:9\|9:16\|both` | 画幅，不写就用剧本里的 `aspect` |
| `--dry-run` | 只预演所有动作，检查选择器、禁用按钮、遮挡等问题 |
| `--no-bgm` | 不加背景音乐 |
| `--retry-scene ID` | 重新合成某一镜的语音（可写多次），其他镜用缓存 |
| `--output-dir DIR` | 成片目录，默认当前目录下的 `outputs` |
| `--work-dir DIR` | 中间文件目录，默认 `./.w2v-work/<output_name>` |
| `--sub-engine rgba\|ass\|none` | 字幕方式：`rgba`（默认，烧进画面）、`ass`（用 libass 烧录）、`none`（不烧录，只给外挂 `.ass`） |
| `--no-burn-subtitles` | 等同 `--sub-engine none` |
| `-v` | 详细输出 |

## 剧本字段

```jsonc
{
  "meta": { "title": "…", "output_name": "demo-60s" },   // output_name 只能用字母、数字、. _ -
  "target": "page/index.html",                            // 本地 HTML（相对剧本所在目录）或 URL
  "aspect": "16:9",                                       // 16:9 或 9:16
  "theme_init": [ /* 录屏前执行的动作，不进成片 */ ],
  "tts": { "provider": "edge-tts", "voice": "zh-CN-YunxiNeural", "rate": "+0%" },
  "bgm": { "path": "assets/ambient-tech-bgm.wav", "volume_db": -20, "duck_db": -10 },  // 可省略
  "subtitle": { "font_size": 42 },                        // 可省略，还有边距、颜色等
  "stage": { "ready_timeout_ms": 8000 },                  // 可省略
  "scenes": [
    { "id": "s1", "narration": "…", "highlight_words": ["VXLAN"], "pad_after_ms": 300,
      "actions": [ { "type": "click", "selector": "#btn" } ] }
  ]
}
```

- `scenes[].id` 只能用字母、数字、`_`、`-`，最长 64 个字符（它会用在缓存文件名里）。
- 动作类型：`click` `hover` `scrollIntoView` `wait` `eval` `spotlight` `director`。可选字段：`timeout_ms`、`nth`、`duration_ms`、`padding`、`allow_js_click`、`fallback`。
- 想让网页配合演示（比如让某张卡片闪一下），可以在页面里挂一个“导演接口”，见 [docs/director-contract.md](docs/director-contract.md)。不挂也能正常用。
- 换配音服务：`cosyvoice`（环境变量 `COSYVOICE_API_URL` `COSYVOICE_SPEAKER` `COSYVOICE_API_KEY` `COSYVOICE_SAMPLE_RATE`）、`fish-speech`（`FISH_SPEECH_API_URL` `FISH_SPEECH_REFERENCE_ID` `FISH_SPEECH_API_KEY`）、`openai`（`OPENAI_API_KEY` `OPENAI_BASE_URL` `OPENAI_TTS_MODEL`）。自己写适配器：继承 `studio.tts.TTSAdapter` 并调用 `register_adapter(name, cls)`。

## 输出文件

| 文件 | 内容 |
| --- | --- |
| `<output_name>-16x9.mp4` / `-9x16.mp4` | 成片：H.264 + AAC 48kHz 立体声 |
| `timing-manifest.json` | 每一镜的起止时间、词时间戳、字幕位置 |
| `render-report.json` | 语音缓存、响度、合成参数、成片检查结果 |
| `recording-report.json` | 录屏时每一镜、每个动作的实际时间和高亮区域 |

字幕的 `.ass` 备份默认放在工作目录的 `ass/` 子目录里（避免播放器自动加载同名字幕造成重影）；用 `--no-burn-subtitles` 时直接放在成片旁边。

## 常见问题

**自检说缺浏览器？**
装 Chrome 或 Edge，或者按上面的命令用 Playwright 装 Chromium 到仓库的 `.pw-browsers`。

**字幕方块乱码 / 自检说没找到中文字体？**
设置 `W2V_FONT_PATH=<中文字体文件路径>`（`.ttc` 文件可再用 `W2V_FONT_INDEX` 指定第几个字形）。

**没网能用吗？**
默认的 edge-tts 要联网。已经合成过的语音有缓存，文案不变就不会重新请求。

**`--dry-run` 也会生成文件吗？**
会在当前目录的 `outputs/` 下写一份 `dry-run-report.json`。

**为什么每次都重新录屏？**
故意的：保证你改了网页或动作后成片一定跟着变。只有语音会缓存。

## 实现细节

流程是：语音合成（拿词时间戳）→ 时间表 → Playwright 按时间表演播并录屏（30fps）→ 生成字幕 → FFmpeg 合成（人声响度归一化 + 背景音乐自动闪避）→ 成片检查。

**字幕**
- 起点取 edge-tts 的词边界，误差在 1 帧内；句间停顿只延长上一条，不推迟下一条。
- 中文按整体最优分行，不把高亮词、IP、端口这类标识从中间切开；超长标识按像素宽度折行，必要时缩小字号（不低于 `min_font_size`），排不下就报错，不会悄悄截断。
- 录屏时记录每次高亮的位置和时间，合成时把和高亮重叠的字幕平滑挪开。
- 后面要高亮的目标会提前滚进画面里不被字幕挡住的区域。

**演播**
- 每一镜按配音时长分配动作时间，太挤时按比例压缩等待、光标移动和高亮停留；还放不下会在报告里指出哪个动作超了多少毫秒。
- 点击用真实鼠标事件；只有动作里写了 `"allow_js_click": true` 才退回 DOM `click()`，并记进报告（禁用的按钮即使写了也不放行）。

**音频**
- 各镜语音补齐静音后拼接，两遍 `loudnorm` 归一到约 −17 LUFS。
- 背景音乐用人声做侧链压缩，说话时压低、停顿时回升，片尾淡出。

**缓存**
- 语音缓存按文案、音色、语速、音调和适配器配置区分，每次都校验文件哈希和时长，坏了会自动重做。
- 录屏不缓存，每次都重录。

**成片检查**（任一不过则非零退出，详情写进 `render-report.json`）
`moov` 在 `mdat` 前 · H.264/yuv420p + AAC · 分辨率 · 30fps · 音视频时长与时间表偏差 < 150ms · 不是静音 · 响度在 −21~−13 LUFS · 片尾背景音乐淡出 · 没有整屏闪烁 · 字幕不出安全边距 · 字幕与高亮不重叠。

## 开发记录

- [导演接口契约](docs/director-contract.md)
- 合成终稿说明：[docs/synthesis-final.md](docs/synthesis-final.md)
- 多模型盲评与验收记录：[decision.md](decision.md)、[docs/review-r1.md](docs/review-r1.md)、[docs/review-r2.md](docs/review-r2.md)、[docs/r2-postfix-verification.md](docs/r2-postfix-verification.md)、[spec/BLIND_RUBRIC.md](spec/BLIND_RUBRIC.md)
- 许可证：[MIT](LICENSE)
