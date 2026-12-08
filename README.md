# Web-to-Video Studio

把**任意网页**按一份分镜剧本（`storyboard.json`）演播、配音、加字幕，合成 **横屏 16:9 / 竖屏 9:16** 成片。
流水线是「音频先行」：先合成语音拿到真实时长与词边界 → 再按每镜时长演播并录屏 → 最后压字幕、混音、自动验收。

```
TTS(词边界) → timing-manifest → Playwright 演播录屏(CDP 屏幕流, 30fps, 显式标零)
          → 字幕(词边界起点 + 聚光避让) → FFmpeg 合成(人声归一化 + BGM 侧链闪避) → verify_output 门禁
```

## 快速开始

```bash
# 使用项目虚拟环境（含 playwright / edge-tts / pillow）
PY=.venv/bin/python
export PLAYWRIGHT_BROWSERS_PATH=.pw-browsers   # 可省略，引擎会自动探测

$PY out/w2v.py check                                                    # 环境自检
$PY out/w2v.py render out/storyboards/vxlan-mlag-60s.json --dry-run --aspect both   # 只预演动作
$PY out/w2v.py render out/storyboards/vxlan-mlag-60s.json --aspect both --output-dir outputs
```

`check` 只依赖标准库：在缺依赖的解释器里（例如 `python -S out/w2v.py check`）会列出缺什么和对应安装命令，退出码 1，不会出现 Traceback。

## 命令

| 命令 | 作用 |
|---|---|
| `check` | 环境自检（Python 包 / ffmpeg 滤镜与编码器 / 浏览器 / 中文字体） |
| `validate <剧本>` | 只校验剧本格式 |
| `render <剧本>` | 渲染成片 |

`render` 选项：

| 选项 | 说明 |
|---|---|
| `--aspect 16:9\|9:16\|both` | 画幅，缺省取剧本里的 `aspect` |
| `--dry-run` | 预演所有动作（不合成语音、不录屏）：坏选择器、disabled、遮挡、导演接口一次查完；有失败时退出码非零 |
| `--no-bgm` | 不混 BGM，停顿为纯静音 |
| `--retry-scene ID` | 强制重新合成指定分镜的语音（可重复），其余分镜命中缓存 |
| `--output-dir DIR` | 成片目录，缺省 `./outputs` |
| `--work-dir DIR` | 中间文件目录（语音缓存、录屏、字幕卡片），缺省 `./.w2v-work/<output_name>` |
| `--sub-engine rgba\|ass\|none` | 字幕模式；默认 `rgba` = 预渲染圆角硬字幕烧录进画面（备份 `.ass` 存入 `work_dir/ass/`，保持 `output_dir` 纯净，彻底防止 IINA/mpv 自动扫描 `subtitles/` 子目录造成双重字幕叠影）；`ass` = libass 烧录；`none`（或 `--no-burn-subtitles`）= 纯净无硬字幕画面 + 同目录外挂 `.ass` |
| `--no-burn-subtitles` | 等同 `--sub-engine none`：画面不压制硬字幕，可在播放器内自由开关或拖入剪辑软件 |
| `-v` | 详细输出 |

## 交付物（`output_dir`）

| 文件 | 内容 |
|---|---|
| `<output_name>-16x9.mp4` / `-9x16.mp4` | 成片：H.264 yuv420p + AAC 48kHz 立体声，`moov` 在 `mdat` 前（faststart） |
| `work_dir/ass/<output_name>-16x9.ass` / `-9x16.ass` | 独立 ASS 字幕备份（默认移出 `output_dir` 以防 IINA/mpv 自动挂载同名外挂字幕导致重影；`--no-burn-subtitles` 模式下直接生成在 `output_dir`） |
| `timing-manifest.json` | 逐镜起止、词边界、字幕起点与纵向位置 |
| `render-report.json` | TTS 缓存命中、人声归一化、逐画幅的合成参数、**门禁结果**、字幕起点与首词真值的误差 |
| `recording-report.json` | 逐镜**实际**起止与偏差、逐动作起止与预算压缩比、聚光矩形 `[x,y,w,h]` + 时间窗 `[t0,t1]`、导演接口调用记录、`allow_js_click` 记录、页面内容指纹 |

## 剧本字段

```jsonc
{
  "meta": { "title": "…", "output_name": "demo-60s" },         // output_name 仅字母数字 . _ -
  "target": "page/index.html",                                  // 本地 html 或 URL
  "aspect": "16:9",
  "theme_init": [ /* 动作，录屏前执行，不计入成片 */ ],
  "tts": { "provider": "edge-tts", "voice": "zh-CN-YunxiNeural", "rate": "+0%" },
  "bgm": { "path": "assets/ambient-tech-bgm.wav", "volume_db": -20, "duck_db": -10 },
  "subtitle": { "font_size": 42, "safe_margin_bottom_16_9": 78, "safe_margin_bottom_9_16": 280, "safe_margin_x_16_9": 80, "safe_margin_x_9_16": 88 },
  "stage": { "scroll_top_px": 84, "scroll_bottom_reserve_px": 180, "ready_timeout_ms": 8000, "command_timeout_ms": 5000, "hook_timeout_ms": 2500 },
  "scenes": [
    { "id": "s1", "narration": "…", "highlight_words": ["VXLAN"], "pad_after_ms": 300,
      "actions": [ { "type": "click", "selector": "#btn" } ] }
  ]
}
```

* `scene.id` 必须是安全标识符（`[A-Za-z0-9_][A-Za-z0-9_-]{0,63}`），它会参与缓存文件名，`../x`、含 `/` `.` 空格的一律拒绝。
* 动作类型：`click` `hover` `scrollIntoView` `wait` `eval` `spotlight` `director`。选择器动作可改用 `anchor`（见 `docs/director-contract.md`）。可选字段：`timeout_ms`、`nth`（第几个匹配）、`duration_ms`（聚光/悬停时长）、`padding`（聚光外扩）、`allow_js_click`、`fallback`。
* TTS 适配器：`edge-tts`（默认，免费，有词边界）、`cosyvoice`（`COSYVOICE_API_URL` `COSYVOICE_SPEAKER` `COSYVOICE_API_KEY` `COSYVOICE_SAMPLE_RATE`）、`fish-speech`（`FISH_SPEECH_API_URL` `FISH_SPEECH_REFERENCE_ID` `FISH_SPEECH_API_KEY`）、`openai`（`OPENAI_API_KEY` `OPENAI_BASE_URL` `OPENAI_TTS_MODEL`，类 `OpenAITTSAdapter`）。后三种没有词边界，字幕自动退回按字权重估计。
  自己的适配器：继承 `studio.tts.TTSAdapter` 并 `register_adapter(name, cls)`。

## 关键行为（做了什么、为什么）

**字幕**
* 起点就是首个词被读出的真实时刻（edge-tts `WordBoundary`），误差 ≤ 1 帧；句间停顿只延长上一条的结尾，不会把下一条推迟。
* 中文自然断行：整体按 DP 分行，惩罚孤字数字行、不在标点/连词前后随意断；27 个高亮词与 IP/端口等标识当作整体，不会从中间切开。
* 超长不可拆标识（例如 135 个字符）按像素宽度软折行并必要时缩小字号（不低于 `min_font_size`），保证**字面 + 底框 + alpha≥8 的软阴影**都在安全边距内；排不下会报错而不是静默切字。
* **聚光避让**：录屏时记录每次聚光的屏幕矩形与时间窗；合成阶段把与聚光重叠（或间距 < `avoid_gap`）的字幕在 0.15s 内平滑移到安全高度，并重新核对。
* **前瞻构图**：本镜后面有聚光目标时，动作间隙就把它滚进舒适带（顶部 ≥ 84px，底部 ≤ 视口高 − 字幕底边距 − 180px），页面已到底部不够滚时在滚动根节点补一段呼吸留白，让口播讲到它的时候字幕不压住读数。

**演播**
* 起点标零：CDP 屏幕流 + 显式 t0 + 30fps 网格采样保持，首帧就是成片第 0 毫秒，不再从 WebM 尾部反推偏移。
* 每镜「必需动作预算」：按镜头时长倒排，负载高时按比例压缩 `wait` / 光标飞行 / 聚光驻留；仍然放不下会在报告里指名具体哪个动作超了多少毫秒。每镜实际起止写入 `recording-report.json`。
* **可信交互**：点击走真实鼠标事件。目标 disabled / `pointer-events:none` → 失败；被固定栏等遮挡 → 先滚动换点重试；仍不行 → 失败并给出 `scene.id`、动作序号、选择器、原因。只有动作显式写 `"allow_js_click": true` 才降级为 DOM `click()`，并记入报告（disabled 控件即使声明了也不放行）。
* 导演接口见 `docs/director-contract.md`，与运行时逐条一致。

**音频**
* 各镜语音按 `duration_ms` 补齐静音后拼成完整总长，两遍 `loudnorm` 归一化到 −17 LUFS（真峰值 ≤ −1.5 dBTP）。
* BGM：以补齐后的完整人声做侧链压缩，口播压低、句间回升；整片尾部按末镜呼吸停顿平滑淡出。`--no-bgm` 时停顿为静音。

**缓存**
* 语音缓存键 = 文案 + 音色/语速/音高 + 适配器端点环境 + 标准化流程版本；落盘音频的 SHA-256 与时长每次都校验，损坏会自动重做。
* 适配器原始文件（`<id>.raw.<ext>`）与标准化输出（`<id>.norm.wav`）文件名不同，探测通过后才原子改名为 `<id>.wav`。
* 录屏**不复用**：每次渲染都重录，保证页面或动作改动一定反映到成片；`recording-report.json → page` 记录本地 HTML 及其同目录 CSS/JS 的 SHA-256 指纹，便于外部缓存或溯源。

## 成片门禁 `verify_output`

渲染结束自动执行，任何一项失败都会以非零码退出（详情写入 `render-report.json → aspects.<tag>.verify`）：

`moov` 在 `mdat` 前 · 视频 h264/yuv420p、音频 aac · 分辨率与目标一致 · 帧率 30 · 视频/音频/容器相对 manifest 总时长偏差 < 150ms · 非静音 · 综合响度 −21~−13 LUFS · 末镜停顿 BGM 持续并已淡出（`--no-bgm` 则静音）· 64×36 灰度 10fps 抽样无整屏闪烁 · 字幕 PNG 的 alpha≥8 可见包围盒全部在安全边距内 · 无法避让的字幕/聚光重叠为 0。

## 目录

```
out/
  w2v.py                         CLI 入口（仅标准库）
  studio/
    schema.py  tts.py  subtitles.py  player.py  overlay.js  composer.py  verify.py  pipeline.py  checkenv.py  util.py  errors.py
  docs/director-contract.md      导演接口契约
  storyboards/vxlan-mlag-60s.json
  assets/ambient-tech-bgm.wav
```
