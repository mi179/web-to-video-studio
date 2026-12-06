# 通用网页自动演播 + Audio-First AI 全自动剪视频引擎 · 盲写规范与四维评分量表

## 1. 核心目标与零耦合铁律
打造一套 **100% 通用的网页自动演播与全自动视频合成引擎（Web-to-Video Studio）**：
- **换任意网页只改 `storyboard.json` 剧本文件，引擎代码零修改**（引擎内部严禁硬编码任何特定靶标页面的选择器、模块 ID、业务文案或业务逻辑）。
- 使用 `../huawei-vxlan-mlag-lab/index.html`（只读，**严禁修改靶标仓库任何文件**）与标准剧本 `storyboards/vxlan-mlag-60s.json` 作为 0 号端到端验收靶子，实测一键吐出 `16:9`（`1920×1080`）与 `9:16`（`1080×1920`）两个可播放的高清成片 MP4。

---

## 2. 本机已核实的运行环境（直接复用，严禁全局装包）
- **Python 虚拟环境**：`.venv/bin/python`（Python 3.12.16，已安装 `edge-tts==7.4.2`、`playwright==1.65.3`、`pillow==13.0.0`）。
- **Playwright 浏览器与录屏辅助组件**：
  - 环境变量：`PLAYWRIGHT_BROWSERS_PATH=.pw-browsers`（引擎代码若检测到该目录存在，应在启动 Playwright 前自动设置 `os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", ...)`，免去用户手敲环境变量！）。
  - 浏览器启动：优先 `p.chromium.launch(channel="chrome", headless=True)`，失败时自动回退 `channel="msedge"` -> 默认 `p.chromium.launch(headless=True)`。
- **FFmpeg / FFprobe 精确能力（已实测 `/opt/homebrew/bin/ffmpeg` 9.1）**：
  - 已内置编码器/滤镜：`libx264`、`aac`、`libmp3lame`、`libopus`、`overlay`（含时间轴 `enable='between(t,START,END)'`）、`scale`、`pad`、`fps`、`tpad`、`concat`、`amix`、`adelay`、`afade`、`apad`、`atrim`、`sidechaincompress`。
  - **关键事实**：本机 Homebrew `ffmpeg 9.1` **未编译 `libass`（无 `ass`/`subtitles` 滤镜）且未编译 `libfreetype`（无 `drawtext` 滤镜）**。
  - **字幕渲染双轨硬要求**：
    1. 阶段 3 **必须**产出符合 ASS v4+ 标准的独立字幕文件 `<output>.ass`（含 `[Script Info]`、`[V4+ Styles]` 安全边距与描边底框、`[Events]` 中文语义断句换行与 `{\c&HBBGGRR&}` 关键词高亮变色标签）；
    2. 合成 MP4 硬字幕时，引擎应自动探测 `ffmpeg -filters`：若环境支持 `ass` 滤镜可选用 `ass=`，**当 `ffmpeg` 不含 `ass` 滤镜时（本机默认情况），必须自动走内置高分 RGBA 字幕图层渲染管线**（可用 Pillow 加载 `/System/Library/Fonts/Hiragino Sans GB.ttc` / `/System/Library/Fonts/STHeiti Medium.ttc` 或 Playwright 透明背景 HTML/CSS 渲染每条字幕卡片 PNG，再通过 `ffmpeg` `overlay=x=...:y=...:enable='between(t,t0,t1)'` 精准压制到画面安全区），确保在任何机器上都能烧录出高质感圆角底框 + 关键词高亮硬字幕！

---

## 3. 交付目录结构（房间 `out/` 内）
```text
out/
├── w2v.py                        # CLI 统一入口（可执行 python3 w2v.py ...）
├── studio/                       # 模块化引擎包（自由划分子模块，职责清晰）
│   ├── __init__.py
│   ├── schema.py                 # storyboard.json 校验与默认值归一化
│   ├── tts.py                    # 可插拔 TTS 适配器（edge-tts 实装 + CosyVoice / Fish Speech / OpenAI TTS 接口）
│   ├── player.py                 # Playwright 无头演播、非侵入式覆盖层注入、动作调度与时钟对齐录制
│   ├── subtitles.py              # 中文语义断句、.ass 生成与高分 RGBA 字幕条渲染
│   └── composer.py               # FFmpeg 音画对齐剪辑、BGM 自动闪避混音、H.264 + AAC 合成
├── docs/
│   └── director-contract.md      # window.__DIRECTOR__ 网页导演标准接口规范（面向后续 12 模块实验室）
├── storyboards/
│   └── vxlan-mlag-60s.json       # 与仓库真值逐字节一致的 0 号剧本
├── assets/
│   └── ambient-tech-bgm.wav      # 与仓库真值一致的可选环境背景音
└── README.md                     # 架构说明、CLI 用法、扩展指南
```

---

## 4. 协议与功能硬性指标

### 4.1 标准化分镜协议 `storyboard.json`
- 全局字段：
  - `meta`：`title`、`output_name`、可选 `version`/`author`
  - `target`：本地 `.html` 绝对/相对路径（自动转 `file://` URL）或 `http(s)://` / `file://` URL
  - `aspect`：`"16:9"`（`1920×1080`）或 `"9:16"`（`1080×1920`）
  - `theme_init`：可选初始动作数组（录制正式分镜前或起拍帧执行的初始化动作，如切深色主题、切新手模式）
  - `tts`：`provider`（默认 `"edge-tts"`，预留 `"cosyvoice"` / `"fish-speech"` / `"openai"`）、`voice`（默认 `"zh-CN-YunxiNeural"`）、`rate`、`volume`、`pitch`
  - `bgm`：可选对象 `{ "path": "...", "volume_db": -20.0, "duck_db": -10.0 }`（口播期间自动压低 BGM 音量 / sidechain 闪避，句间/片尾平滑过渡；支持 `--no-bgm` 或 `path: null` 关闭）
  - `subtitle`：字号、描边、主色、`highlight_color`（关键词高亮色）、半透明底框色、`16:9` 与 `9:16` 底部及左右安全区边距、每行最大字数
- 分镜数组 `scenes[]`：
  - `id`：唯一分镜 ID
  - `narration`：中文口播文案
  - `highlight_words`：字幕高亮关键词数组
  - `actions[]`：通用动作序列，必须完整支持 7 类动作：
    1. `click`（平滑移动虚拟光标到目标元素可见中心 → 触发点击波纹 → 真实点击）
    2. `hover`（平滑移动虚拟光标到目标元素并悬停）
    3. `scrollIntoView`（平滑滚动使目标元素进入视口舒适区域）
    4. `wait`（等待指定 `ms`）
    5. `eval`（在页面上下文安全执行 JS 脚本）
    6. `spotlight`（在目标元素周围绘制圆角高亮聚光灯框 + 柔和暗角聚焦遮罩，持续 `duration_ms` 后平滑淡出）
    7. `director`（若页面挂载了 `window.__DIRECTOR__` 对象则调用其标准方法，若页面未实现则优雅降级不报错，可选执行 `fallback` 动作）
  - `pad_after_ms`：句末呼吸停顿毫秒数

### 4.2 Audio-First 三阶段精准对齐流水线
1. **阶段 1（TTS 语音层 + `timing-manifest.json`）**：
   - 抽象 `TTSAdapter` 基类：实装 `EdgeTTSAdapter`（支持网络重试与单镜音频缓存），并提供结构完整、参数清晰、从环境变量读取端点的 `CosyVoiceAdapter`、`FishSpeechAdapter`、`OpenAITTSAdapter` 适配器类。
   - 逐镜合成音频并用 `ffprobe` 读取精确毫秒时长 `speech_ms`，加上 `pad_after_ms` 生成精确到毫秒的 `timing-manifest.json`（含总时长 `total_duration_ms`、每镜 `start_ms` / `speech_ms` / `pad_after_ms` / `duration_ms` / `end_ms` / `audio_path` / 断句 `cues[]`）。
   - 支持 `--retry-scene <scene_id>` 仅重跑指定分镜语音/片段。
2. **阶段 2（Playwright 无头演播录制层）**：
   - 非侵入式演播覆盖层（高 `z-index`、`pointer-events: none`，绝不遮挡真实点击）：
     - 自动隐藏页面滚动条；
     - 丝滑三阶贝塞尔虚拟光标（带自然加减速缓动与轻微弧度轨迹，严禁瞬移跳帧）；
     - 点击波纹动效；
     - `spotlight` 元素聚光灯高亮框（动态跟随元素位置，确保不越界）；
     - 持续微幅重绘心跳（避免 Chromium VFR 录屏在静态停留期丢帧缩水）。
   - 严格按 `timing-manifest.json` 中每镜的真实累计截止时间（monotonic deadline）推进：若本镜动作提前跑完，平滑驻留等待至该镜 `end_ms`；若动作耗时逼近本镜时长，自动压缩非必要等待以防跨镜漂移。
   - 精确记录正式起拍时间相对于录屏流起点的偏移 `lead_in_ms`（或在 `theme_init` 完成后再开启正式录制上下文并透传状态），保证画面第 0 毫秒就是第 1 镜起点，无白屏/初始化闪烁。
3. **阶段 3（语义字幕与 FFmpeg 成片层）**：
   - 中文语义自动断句换行（优先按标点切分分句，超长句按语义词边界/最大字数折行，严禁英文单词或数字如 `UDP 4789`、`Leaf1A`、`192.168.182.201` 从中间硬劈断！）。
   - 输出 `<output>.ass` + 压制硬字幕（严格遵守 `16:9` 与 `9:16` 底部及左右安全区，自动避开 B站/抖音/小红书底部文案区与右侧图标区，绝不越界裁切）。
   - 用 `ffmpeg` 输出标准 `H.264 (libx264, -pix_fmt yuv420p) + AAC (-b:a 192k, +faststart)` MP4。
   - **硬指标**：成片 `ffprobe` 实测总时长与音轨/`timing-manifest.json` 总时长误差 **必须 `< 150ms`**，无黑屏帧、无无声轨、无字幕越界。

### 4.3 CLI 接口约定
`w2v.py` 必须支持以下直观子命令/参数（带清晰的 `--help` 与友好中文报错提示）：
- `python3 w2v.py check`：环境与依赖全面自检（Python 包、`ffmpeg`/`ffprobe`、滤镜能力、Playwright 浏览器、中文字体），缺失时给出明确单条修复提示。
- `python3 w2v.py render <storyboard.json> [--aspect 16:9|9:16|both] [--output-dir <dir>] [--work-dir <dir>] [--dry-run] [--retry-scene <scene_id>] [--no-bgm]`：
  - `--dry-run`：校验 JSON 协议 + 启动无头浏览器在目标比例下实际跑一遍 `theme_init` 与全部 `scenes[].actions[]` 选择器可见性/可交互性检查，输出检查报告，不跑 TTS 与视频编码。
  - `--aspect both`（或分别传 `16:9` / `9:16`）：支持一条命令同时产出 `<output_name>-16x9.mp4`（及 `.ass`）与 `<output_name>-9x16.mp4`（及 `.ass`），且复用同一份阶段 1 TTS 语音与 `timing-manifest.json`！

---

## 5. 盲评四维打分权重（满分 100 分）
1. **① 端到端一键出片稳定性与音画/字幕精准对齐（35 分）**
   - 一条命令稳定跑通 `storyboards/vxlan-mlag-60s.json` 的 `16:9` 与 `9:16` 双成片 MP4 及 `--dry-run`、`--retry-scene`；
   - `ffprobe` 核验 `H.264 (yuv420p) + AAC` 流完整，视频流、音频流与 `timing-manifest.json` 时长误差 `< 150ms`；
   - 抽取关键帧核验每镜画面动作与对应口播字幕严格同步，无黑屏、无卡死、无初始化闪屏。
2. **② 引擎通用性与 `storyboard.json` / `director-contract.md` 可扩展性（30 分）**
   - 引擎代码 100% 零靶标硬编码（换任意本地 HTML / 在线网页仅改 JSON 即可运行）；
   - 7 类动作（含 `spotlight` 与 `director` 优雅降级）及 4 类可插拔 TTS 适配器（`edge-tts` + `CosyVoice` / `Fish Speech` / `OpenAI TTS`）设计干净正交；
   - `docs/director-contract.md` 接口规范专业完备（能力协商、生命周期、状态就绪 Promise、聚光灯锚点查询、录制确定性时钟/动画倍率控制、降级约定），可直接指导后续 12 模块接入。
3. **③ 画面演播观感（25 分）**
   - 丝滑贝塞尔虚拟光标轨迹、点击波纹、圆角聚光灯 + 暗角聚焦质感自然克制；
   - 字幕排版美观（中文断句自然、英文/数字不劈裂、关键词高亮醒目、柔边半透明底框清晰），`16:9` 与 `9:16` 均严格落在安全区内，零越界裁切；
   - 滚动条自动隐藏，`9:16` 竖屏下页面滚动与聚光灯构图清晰。
4. **④ CLI 使用体验、依赖检查与错误提示清晰度（10 分）**
   - `check`、`--dry-run`、`--aspect both`、`--retry-scene` 等 CLI 交互清晰，阶段进度日志一目了然；
   - 当故意传入不存在的选择器或损坏剧本时，报错精确指出 `scene.id`、动作序号与失败选择器，不抛裸堆栈。

---

## 6. 匿名红线
房间 `out/` 内所有源码、注释、文档、日志模板严禁出现任何 AI 模型或厂商字样（`claude`、`gemini`、`gpt`、`chatgpt`、`codex`、`openai-agent`、`anthropic`、`google`、`antigravity` 等；注：标准 TTS 适配器名 `openai` / `OpenAITTSAdapter` 允许用于对接 TTS 接口，除此以外不得出现模型身份暗示）。
