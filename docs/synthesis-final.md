# 合成终稿说明（merge-final）

底座取自候选 X（R1 77/100），深度吸收候选 Y（72/100）的四项能力，并逐条修复 R1 指出的阻塞与边界问题。交付物在 `out/`，全部自测产物在 `selftest/`（房间根目录相对路径）。

* 引擎版本 `w2v 1.0.0`；代码 ≈ 4.4k 行（`out/studio/*.py` + `overlay.js` + `w2v.py`）。
* 环境：Darwin arm64 · Python 3.12.16（项目 venv）· Playwright 1.65.3 · ffmpeg 9.1（无 libass / drawtext，字幕走 PNG 叠加，同时产出 `.ass`）。
* 标准剧本 `out/storyboards/vxlan-mlag-60s.json` 与房间真值 `vxlan-mlag-60s-truth.json` 字节相同（SHA-256 `7d37e8cb…1186d5`）；`out/assets/ambient-tech-bgm.wav` 与房间根 BGM 字节相同（SHA-256 `a4ce9a6d…c88f`）。`cmp` 已验证。

---

## 1. R1 阻塞 / 边界问题逐条修复

| R1 问题 | 修复 | 证据 |
|---|---|---|
| **竖屏 S4 字幕压住路由卡**（31.8 / 32.202 s） | ① 舒适滚动带：顶 ≥ 84px、底 ≤ 视口高 − 字幕底边距 − 180px，**已在视口内却落在字幕带的元素也会被滚进带内**（X 只处理「接近视口边缘」）；② 页面已到底、不够滚时在滚动根节点补「呼吸留白」；③ **前瞻构图**：本镜后面有聚光目标时，动作间隙就把它滚进舒适带，所以聚光之前口播讲到它时字幕也不压读数；④ 录屏记录每次聚光的 `[x,y,w,h]` 与 `[t0,t1]`，阶段 3 把重叠（或间距 < 16px）的字幕在 0.15s 内平滑移走 | 抽帧 `selftest/r2_standard/frames_final/9x16-31.8.png`、`9x16-32.2.png`、`9x16-35.5.png`：路由卡整块在字幕之上，字幕落在页尾留白区；聚光窗口内字幕 ↔ 路由卡最小间距 709px（`final/avoid-check.json`） |
| **横屏 S3 字幕贴近主机标签** | 同上；`#mainTopo` 在聚光前就被整体滚入带内 | `frames_final/16x9-23.7.png`：Server1–4 与 VM 标签完整露出，字幕顶边距 VM 标签 ≈ 48px；`#mainTopo` 聚光窗口间距 120px |
| 横屏聚光 `#dpHud` 在底部，与默认字幕位冲突 | Stage 3 避让：字幕在聚光窗口内上移到 y=732，窗口结束后平滑回到 847 | `frames_final/16x9-44.0.png`；间距 16.9px（≥ 16 的门槛），`timing-manifest.json → subtitles.16x9[15].y` 记录了三段位置 |
| **字幕起点抢先**（超过一个短词） | 吸收 Y 的词边界驱动：起点 = 首词真实发音时刻，句间停顿只延长上一条 | ASS 回读起点 vs 首词真值：最大 **4.9ms**（均值 2.7–2.8ms）；成片首个可见帧最大 **15.2ms**（< 1 帧 33ms）；`render-report.json → aspects.*.alignment`，逐 cue 明细在同文件 `rows[]` |
| **超长不可拆标识静默切字 / 越界** | 按像素宽度软折行 + 缩字号（不低于 26px）；字面+底框+alpha≥8 软阴影一起校验；排不下直接报错 | 135 字符标识 4 组（两画幅 × 纯标识/混排）全部 PASS，无字符丢失，见 §3-③ |
| **换稿读旧语音**（Y 的缓存问题；X 未校音频哈希） | 缓存键 = 文案 + 音色/语速/音高 + 端点环境 + 标准化版本；每次命中还校验落盘音频 SHA-256 与时长 | §3-④：改一镜文案只重做该镜；截断 g3 的 wav 后自动重建 |
| **换页读旧画面**（Y 的录屏缓存问题） | 录屏**不复用**，每次必重录；`recording-report.json → page` 记录 HTML + 同目录 CSS/JS 的哈希指纹 | §3-④：V2 页成片首帧标题为 V2 |
| **WAV 适配器同名转码失败**（Y） | 适配器原始文件 `<id>.raw.<ext>` 与标准化 `<id>.norm.wav` 必不同名；探测通过后才原子改名为 `<id>.wav` | §3-⑤ 回环服务测试 |
| **disabled 点击被判通过**（Y） / 笼统错误（X） | disabled、`pointer-events:none`、遮挡无法命中 → 非零退出，指明 scene.id / 第几个动作 / 选择器 / 原因与建议；固定栏遮挡先滚动换点重试；只有显式 `allow_js_click:true` 才降级 DOM click 并记入报告 | §3-⑥ |
| **缺依赖自检抛堆栈**（X） | 全部第三方依赖延迟导入；`check` 仅用标准库，缺依赖时列清单与修复命令，退出码 1 | `python -S out/w2v.py check` → exit 1、0 个 Traceback |
| **`scene.id` 进缓存文件名**（X） | schema 校验 `^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$`，在进入 TTS 之前拦截 | `../etc/passwd` → 退出 1 |
| **重载下错镜**（Y）/ 动作无预算 | 每镜「必需动作预算」：按剩余时间倒排，按比例压缩 wait / 光标飞行 / 聚光驻留；预算不足时报告具体动作与超出毫秒数；每镜实际起止写入报告 | §3-② 并发负载 |
| X 合成器不校验成片 | `verify_output` 门禁（12 项），失败即非零退出 | 每次渲染日志与 `render-report.json → verify` |
| 人声轨比总时长短 64ms（自测中发现并修复） | 两遍 loudnorm 后的输出不再叠加 `apad`/`-t`（它们在该 ffmpeg 构建上反而少 64ms），改为精确拼接并在落盘后校验 ≤ 20ms | `voice-norm.json total_ms = 56336` = manifest 总时长 |

---

## 2. 四项吸收：X / Y / 合成版对照

| 吸收项 | X（底座） | Y | 合成版（本交付） |
|---|---|---|---|
| **① 词边界字幕 + 竖屏独立排版** | 按字数估计，字幕抢先 | 词边界精确，竖屏字面大，但超长标识失守 | 词边界驱动（起点 ≤ 5ms / 首帧 ≤ 15ms）；DP 断行（孤字数字行、标点前后断行惩罚）；27 个高亮词与 IP/端口整体不拆；超长标识像素软折行；竖屏独立断行与字号；字面+框+软阴影全部在安全边距内；字幕卡片 PNG + 同源 `.ass` |
| **② 有界导演接口** | 同名方法 / dispatch，降级可用，生命周期未接入 | hello/ready、生命周期、锚点完整 | `hello/ready` 握手、`onRecordStart/Stop`、`onSceneEnter/Exit`（含别名）、`getAnchor`（selector 或矩形）、兼容同名方法 / `dispatch` / `exec` / `invoke`；所有调用都有页面端 + Python 端双重超时；缺方法 / 失败 / 异常 / 超时 → `fallback` **有且仅有一次**；`docs/director-contract.md` 逐条对应运行时 |
| **③ 起拍标零 + 每镜计时** | 从 WebM 尾部反推偏移（2.3s / 4.7s 误差源） | CDP 显式标零，但负载下错镜 | CDP screencast + 显式 t0 + 30fps 网格采样保持；零点领先量与首帧新鲜度入报告；逐镜实际起止 / 偏差 / 逐动作起止与压缩比入报告；每镜必需动作预算 |
| **④ 自检 / 诊断 / 门禁** | 自检抛堆栈、无门禁 | 自检好，但 disabled 判通过、WAV 适配器失败 | 延迟导入 + 无堆栈自检；真实交互校验与精确定位；缓存哈希校验；人声 −17 LUFS 归一化 + 侧链闪避 + 片尾淡出；`verify_output` 12 项门禁 |

---

## 3. 六组强制回归数据

### ① `check`

| 命令 | 退出码 | Traceback |
|---|---:|---:|
| `python3 -S out/w2v.py check`（无第三方包） | **1** | 0 |
| `<venv>/python out/w2v.py check` | **0** | 0 |

无包时输出缺 `playwright / edge-tts / pillow` 并给出各自的 `…/python -m pip install <包>`。记录：`selftest/r1_check/no_site.txt`、`venv.txt`。

### ② 标准剧本双画幅

`--dry-run --aspect both`：16:9 与 9:16 各 39 个动作，失败 0、警告 0（`selftest/r2_standard/dry_final.log`）。

完整 `--aspect both`（`selftest/r2_standard/render_final.log`，`final/`）：

| 项 | 16:9 | 9:16 | 要求 |
|---|---|---|---|
| 视频 / 音频 / 容器 / manifest 总时长 | 56333 / 56336 / 56336 / 56336 ms | 同 | 偏差 < 150ms（实测最大 **3ms**） |
| 顶层 box | `ftyp, moov, free, mdat` | 同 | moov 在 mdat 前 ✓ |
| 编码 / 分辨率 / 帧率 | h264 yuv420p + aac 48k 2ch / 1920×1080 / 30 | … / 1080×1920 / 30 | ✓ |
| 综合响度 / 真峰值 | −16.6 LUFS / −1.0 dBFS | 同 | 人声 −17（两遍 loudnorm），混音 −16~−18 ✓ |
| 字幕起点 vs 首词真值 | ASS 最大 4.9ms；成片首帧最大 15.2ms；20 条 | 同；21 条 | ≤ 35ms ✓ |
| 字幕可见（alpha≥8）边距 | 左 451 / 右 451 / 下 **78**px | 左 161 / 右 162 / 下 **280**px | 80/80/78、88/88/280 ✓ |
| 每镜收尾偏差（实际 − 目标） | +9 / +3 / +1 / +2 / +2 / +2 ms | +1 / +4 / **+45** / +3 / +1 / +3 ms | < 150ms ✓ |
| 起拍零点 | 领先 116ms，首帧龄 16ms | 100ms / 34ms | 显式标零 ✓ |
| 无整屏闪烁 / 字幕-聚光无法避让 | 0 / 0 | 0 / 0 | ✓ |
| 尾部 BGM（末镜停顿仅 0.45s） | 54.3s −18.2 dB（口播）→ 55.1s −38 → 55.6s −44 → 56.1s −56 dB，平滑淡出而非硬切 | 同 | ✓（2 秒停顿的完整验证见 ④） |

聚光矩形 / 时间窗（`recording-report.json`）与字幕避让复核（`avoid_check.py`，PNG alpha≥8 实测包围盒）：

| 画幅 | 聚光 | 矩形 `[x,y,w,h]` | 窗口 ms | 字幕 y | 最小间距 |
|---|---|---|---|---|---:|
| 9:16 | S4 `#cpPanel .route-card` | [27, 569.4, 1026, 236.2] | 35404–36523 | 1515 | **709 px** |
| 9:16 | S3 `#mainTopo` | [9, 690.6, 1062, 577.9] | 26254–27505 | 1460 | 191 px |
| 16:9 | S3 `#mainTopo` | [349, 111.2, 1222, 662.7] | 26611–27242 | 894 | 120 px |
| 16:9 | S4 `#cpPanel .route-card` | [1522.2, 233.7, 350, 356.5] | 34734–36417 | 894 | 304 px |
| 16:9 | S5 `#dpHud` | [13.4, 903.9, 1527.2, 133.8] | 42731–44893 | **732（自动上移）** | 16.9 px |

人工查看的帧：`selftest/r2_standard/frames_final/` 下 `9x16-31.8.png`、`9x16-32.2.png`（路由卡整块可读，字幕在下方留白区）、`16x9-23.7.png`（拓扑与主机标签、VM 标签完整）、`9x16-35.5.png`（聚光中的 Dual-Table Installation 不被遮挡）、`16x9-44.0.png`（字幕让位给底部 HUD）、`9x16-39.8.png`（R1 的 39.8s 反例：已进入 S5 Packet Walk）。

**并发负载**（`selftest/r7_load/`）：

| 场景 | 观测 |
|---|---|
| 8 核机器上同时跑 16:9 与 9:16 两个渲染 + 4 个满载进程 | 最大每镜收尾偏差 **6ms**；仅 16:9 S3 聚光（超 3ms）与 9:16 S6 聚光（超 184ms）报告「预算不足」 |
| 极端：2 个渲染 + 8 个满载进程（负载均值 ≈ 32） | 大部分镜头 ≤ 14ms；横屏 S3 偏差 +340 / +581ms（两次），**报告指名「第 6 个动作 spotlight 超 416 / 1107ms」**；成片门禁（时长、响度等）仍全部通过，S4 之后立即回到 +1ms。这是预算耗尽后的诚实报告，不是静默错镜 |

### ③ 135 字符不可拆标识

`selftest/token135.py` → `selftest/r3_token135/`（结果 `result.json`，合成帧 `frame-*.png`）：

| 画幅 / 样例 | 字号 | 行数 | 软折行 | 可见边距 左/右/下 | 要求 | 字符丢失 |
|---|---:|---:|---|---|---|---|
| 16:9 纯标识 | 26 | 2 | 是 | 102 / 102 / 78 | 80 / 80 / 78 | 无 |
| 16:9 混排 | 26 | 3 | 是 | 102 / 102 / 78 | 同上 | 无 |
| 9:16 纯标识 | 26 | 3 | 是 | 117 / 118 / 280 | 88 / 88 / 280 | 无 |
| 9:16 混排 | 26 | 5 | 是 | 117 / 118 / 280 | 同上 | 无 |

### ④ 温室第三方页（`selftest/greenhouse/`，日志在 `selftest/r4_greenhouse/final_*.log`）

页面：固定顶栏 + 3 张读数卡 + disabled 按钮 + 兜底按钮计数器，并挂载自己的 `window.__DIRECTOR__`。4 镜，末镜 `pad_after_ms = 2000`，BGM `volume_db −12 / duck_db −12`。

| 项 | 结果 |
|---|---|
| V1 → V2（标题、标题行、读数、g1 文案同时改） | 同一 work-dir：**只有 g1 重新合成**（SHA 变），g2–g4 `缓存命中`；V2 成片首帧标题为 `GreenHouse Monitor V2 / 温室环境监控 · V2 改版`，字幕换成新文案（`selftest/r4_greenhouse/frames/v1-1.0s.png` vs `v2-1.0s.png`）；页面指纹 `26fab5dc…` → `e61fc143…` |
| `--retry-scene g2_controls` | 仅 g2 `合成（--retry-scene 强制重做）`，其余命中；不存在的 ID → 报错并列出可用 ID |
| 缓存损坏自愈 | 把 g3 的 wav 截断后重跑：`落盘音频 SHA-256 与元数据不符` → 自动重建，继续出片 |
| `--no-bgm` | 末镜停顿起始段 −91.0 dB（纯静音），门禁 `tail-silence` 通过 |
| **末镜 2s 尾部 BGM**（BGM 开） | 停顿起始 −35.3 dB → 末 0.18s −59.7 dB；3 秒曲线 −28.5 → −36.5 → … → −47.8 → −56.6 dB 平滑淡出（`measure_v1.json`）；时长 视频 30167 / 音频 30164 / 容器 30167ms |
| 音乐增益（成片 − 无 BGM 成片 还原） | 停顿 **−11.6 dB**（基础 −12）；口播中 **−24.3 dB**（−12 − 12）；与 R1 里 X 的 −11.56 / −24.65 同量级；尾部 29.0s −19.7、29.8s −32.1 dB（`bgm_gain.txt`） |
| 导演握手 | `hello` → `ready`(Promise) 共 121ms，`caps={name:"greenhouse",…}` |
| 钩子 | `onRecordStart`、4×`onSceneEnter/Exit`、`onRecordStop` 全部 `ok`，每镜收尾偏差 +1~+2ms |
| `getAnchor` | `temp-card`→选择器 `#cardTemp`；`soil-rect`→矩形（聚光画在矩形上） |
| **不存在的命令** `noSuchCommand` | `unsupported` → fallback 执行 **1 次**（`fallback_runs=1`） |
| **永不返回的命令** `hangCommand`（`timeout_ms=700`） | 703ms 后 `timeout` → fallback 执行 **1 次**，并产生一条警告 |
| 页面侧计数 | 成片 29.0s 帧里「fallback 触发: **2**」（g3 一次、g4 一次；`selftest/r4_greenhouse/frames_final/v1-29.0.png`），19.5s 帧为 1；干跑探针 `window.__FB == 2` |

### ⑤ 回环 HTTP WAV（`selftest/loopback_tts.py` → `selftest/r5_loopback/`）

本机起假服务，12 项断言全部 PASS：

* Fish Speech（RIFF WAV 44.1k）与 CosyVoice（RIFF WAV 24k、裸 PCM 22.05k）均合成成功并标准化为 48k 单声道 WAV；请求体含文案、参考音色/说话人、`speed=1.1`、鉴权头。
* 目录里只剩 `<id>.wav` + `<id>.meta.json`，无 `.raw.*` / `.norm.*` / `.tmp` 残留。
* 二次运行全部缓存命中（服务端不再收到请求）；换端点环境变量 → 缓存键变化。
* 服务返回 HTTP 500 → `TTSError`（带端点提示），且不留半成品 wav。
* 无词边界的服务走完整 `render` 流水线：权重估计字幕，门禁全过，退出码 0。

### ⑥ 坏选择器 / disabled / 遮挡（`selftest/r6_trust/`，均为 `--dry-run`）

| 用例 | 退出码 | 输出要点 |
|---|---:|---|
| 不存在的选择器 `#noSuchButton` | **1** | `scene.id=t1 第 2 个动作 (click) 选择器 #noSuchButton：页面里找不到任何匹配元素（0 个），已等待 4000ms` + 建议 |
| 语法错误 `div[[[` | **1** | `选择器无法解析` + 引号/方括号提示 |
| disabled 按钮 | **1** | `目标处于 disabled 状态，真实用户无法点击` |
| disabled + `allow_js_click:true` | **1** | 仍拒绝（disabled 时 DOM click 本来就不触发，不放行） |
| 被固定遮罩永久盖住 | **1** | `无法真实点击：occluded-by div#cover（已滚动换点重试仍被遮挡）` + 如何显式降级 |
| 同上 + `allow_js_click:true` | 0 | `JS click() 降级（剧本显式允许）`，计入 `js_clicks` 报告 |
| 固定筛选面板盖住舒适带 | 0 | 先判定被遮挡 → 滚动换点 → **真实点击成功**（页面计数器验证），备注 `固定栏遮挡，已滚动换点后真实点击` |
| `scene.id = ../etc/passwd` | 1 | 非法安全标识符，在进入 TTS 之前拦截 |
| `timeout_ms: "abc"` | 1 | `分镜 t1 第 1 个动作 (click) 的 timeout_ms 必须为正数` |

---

## 4. 已知限制（如实记录）

1. **极端负载**下单镜可能越过 150ms（实测最坏 +581ms，一次）；引擎会在报告里指名是哪个动作超了多少，不会静默错镜。常规并发（两个渲染 + 半数核满载）≤ 6ms。
2. **`--sub-engine ass`** 需要带 libass 的 ffmpeg；本机构建没有，故 `.ass` 只做了写出与回读（起点误差 4.9ms），未做烧录验证。默认 PNG 叠加路径为实测路径。
3. **录屏不复用**（有意设计）：每次渲染重录，页面指纹仅用于溯源。改一镜只会省 TTS，不会省录屏。
4. **disabled 控件永不放行 JS 点击**；`allow_js_click` 只针对「遮挡 / 无法命中」。
5. 生命周期钩子仅在正式录屏中调用，dry-run 不调用（握手、命令、锚点会调用）。
6. 标准剧本实际总长 56.34s（旁白的真实语音时长），并非 60.0s；这是剧本本身决定的。
7. edge-tts 需要联网；同一段文案两次合成的字节不完全相同，所以 `--retry-scene` 会得到新的 SHA（这也是它「确实重做了」的证据）。
8. 字幕避让保护的是**聚光目标**；未被聚光的页面区域靠「前瞻构图 + 字幕默认在底部留白区」降低遮挡概率，不做逐像素内容识别。

## 5. 文件清单

```
out/
  w2v.py                     CLI（check / validate / render）
  README.md
  docs/director-contract.md  导演接口契约（与运行时逐条一致）
  storyboards/vxlan-mlag-60s.json   = 真值
  assets/ambient-tech-bgm.wav       = 真值
  studio/  schema tts subtitles player overlay.js composer verify pipeline checkenv util errors
selftest/  r1_check … r7_load + 各探针脚本（text_probe / dry_probe / director_probe / token135 / loopback_tts / measure / bgm_gain / avoid_check）
decision.md   状态：待拍板
DONE
```
