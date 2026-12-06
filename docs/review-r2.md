VERDICT: BLOCK

# Round 2 独立盲评终审

**85/100，暂缓放行。** 标准双画幅均成功出片，六镜口播、字幕起点和片尾音乐通过独立测量。横屏拓扑标签遮挡在初次、单独和并发三次渲染中均可复现。另有容器时长超限被放行、正式录制失败后旧成功报告留存，以及缓存元数据损坏导致裸堆栈。候选自己的标准片报告给出了 `passed: true`。[横屏标签压制前后对照](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-16x9_work/host-label-comparison.png) · [候选的标准片报告](arena-run/rooms/blind-review-r2/test-runs/main/outputs/render-report.json) · [容器时长反例](arena-run/rooms/blind-review-r2/test-runs/container/counterexample.json)

## 四维评分

| 维度 | 得分 / 满分 | 评分依据 |
|---|---:|---|
| ① 端到端稳定性与音画、字幕对齐 | 29 / 35 | 标准片各流均在 3 ms 内，逐镜语音波形相符，41 条字幕的首个可见帧均在一帧内。并发时单镜最多晚 893 ms，容器超限也能通过验证。 |
| ② 通用性与导演契约 | 28 / 30 | 新网页七类动作、两种锚点、握手、录制与分镜钩子、单次回退均跑通。换页、换稿、换音色能生效。按镜重试节省 TTS，录屏仍重做整幅。 |
| ③ 画面演播观感 | 20 / 25 | 竖屏双表数据、双幅字幕边距和长标识通过。横屏 S3 主机名和 S5 聚光前的 HUD 字段仍被字幕压住。 |
| ④ CLI、自检与错误定位 | 8 / 10 | 缺包、非法剧本、禁用和遮挡均有准确提示。缓存元数据异常会泄出堆栈，正式录制早退时缺本次失败报告。 |
| **总分** | **85 / 100** | **R1 放行条件 1、4、6 有可复现失败。** |

## R1 六项放行条件

| 条件 | 结论 | 真机复验 |
|---|---|---|
| 1. 字幕避让与可见边距 | **未通过** | 竖屏 S4 路由行已完整可读。横屏 S3 在 23.754 s 的字幕卡边界为 x=[575,1344)、y=[894,1002)，压住 Server2、Server3 名称及关联标注，并盖到 Server4 名称。下一行 VM 标签仍可读。聚光启动后的静态间距不能代表之前的滚动过程。两画幅全部字幕卡、四组长标识测试通过。 [同帧对照](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-16x9_work/host-label-comparison.png) · [单独复跑](arena-run/rooms/blind-review-r2/test-runs/solo/out/vxlan-mlag-60s-16x9_work/23.754.png) · [并发复跑](arena-run/rooms/blind-review-r2/test-runs/load/16x9/out/vxlan-mlag-60s-16x9_work/23.754.png) |
| 2. 镜头与口播同步 | **媒体硬线通过；并发调度超建议值** | 单独执行双幅命令，横/竖每镜最大收尾偏差 +2/+1 ms。横竖两个进程并发、与其他复测部分重叠时，横屏六镜偏差为 +4/+1/+737/+1/+9/+775 ms，竖屏为 +1/+8/+8/+3/+1/+893 ms。日志点名超预算动作，例如横屏 S3 第 6 步 spotlight 预算缺口 1076 ms。初次与并发两幅 39.800 s 均已进入 Packet Walk。150 ms 的逐流硬线和逐镜建议值分别判定。 [单独日志](arena-run/rooms/blind-review-r2/test-runs/logs/solo.log) · [并发横屏](arena-run/rooms/blind-review-r2/test-runs/logs/load-16x9.log) · [并发竖屏](arena-run/rooms/blind-review-r2/test-runs/logs/load-9x16.log) |
| 3. 可信交互与错误语义 | **指定用例通过** | 自检、两种坏选择器、disabled、固定遮挡、显式 JS 降级、可滚开固定栏、非法 ID 和配置类型均实跑。错误提供了实际失败位置，详见下表。 [预演失败明细](arena-run/rooms/blind-review-r2/test-runs/errors/occlusion/out/dry-run-report.json) · [固定栏真实点击](arena-run/rooms/blind-review-r2/test-runs/logs/fixed.log) |
| 4. 换稿、换页、按镜重试及缓存恢复 | **部分通过** | V2 的首镜确实播放新语音，未改镜命中缓存。仅改网页的 V3 显示新读数，两镜语音均命中。指定 confirm 重试只重建该镜语音。截断单镜 WAV 能自行修复；保留合法 JSON、将缓存中的 `speech_ms` 损坏为字符串，正常 render 返回 1 并抛出 `ValueError`，该镜未重建。 [换稿波形与哈希](arena-run/rooms/blind-review-r2/test-runs/tide/independent.json) · [V3 首帧](arena-run/rooms/blind-review-r2/test-runs/tide/page-only/tide-16x9_work/0.05.png) · [缓存恢复对照](arena-run/rooms/blind-review-r2/test-runs/cache/result.json) · [CLI 裸堆栈](arena-run/rooms/blind-review-r2/test-runs/logs/damaged-meta-cli.log) |
| 5. 适配器与片尾 | **指定回环与片尾通过** | Fish Speech、CosyVoice 均成功接收 WAV，CosyVoice 裸 PCM 也成功。无同名转码错误。额外跑通 MP3 输入和无词边界 Fish Speech 完整出片。末镜 2 s 停顿的十个连续窗口均有音乐并渐弱，关闭 BGM 后十窗全零。在线 Edge 已实调，其余生产服务未联调。 [回环明细](arena-run/rooms/blind-review-r2/test-runs/loopback/result.json) · [完整 CLI](arena-run/rooms/blind-review-r2/test-runs/logs/loop-cli.log) · [十窗测量](arena-run/rooms/blind-review-r2/test-runs/tide/independent.json) |
| 6. 发布产物与失败门禁 | **未通过** | 一条标准命令产出两份 MP4、两份 ASS、共享 manifest 和两份报告。黑屏反例确实失败并写出报告。但在仅延迟视频流的测试副本上，容器 11800 ms 对 manifest 11106 ms，超出 694 ms，候选验证器仍正常返回通过。另将正式录制的第 2 步改成点击 disabled 后复用已有产物目录，CLI 返回 1，旧 `passed: true` 报告及录制报告、manifest 的 SHA-256 均与失败前相同。 [时长反例](arena-run/rooms/blind-review-r2/test-runs/container/counterexample.json) · [复现脚本](arena-run/rooms/blind-review-r2/test-runs/recheck_container.py) · [黑屏失败报告](arena-run/rooms/blind-review-r2/test-runs/blank/out/render-report.json) · [录制失败日志](arena-run/rooms/blind-review-r2/test-runs/logs/failed-render.log) · [失败前](arena-run/rooms/blind-review-r2/test-runs/failed-render/before.sha) · [失败后](arena-run/rooms/blind-review-r2/test-runs/failed-render/after.sha) |

## 标准成片及 41 条字幕

指定虚拟环境为 Python 3.12.16，Playwright 1.65.3，实际录制浏览器为 Chrome。标准剧本从空工作目录执行，双幅 dry-run 各检查 39 个动作，零失败、零警告。双幅正式命令退出 0，用时 212.0 s。另一次单独双幅复录使用独立工作目录及同批六镜 WAV。FFmpeg 本机构建使用 Pillow RGBA 硬字幕路径。[自检](arena-run/rooms/blind-review-r2/test-runs/logs/normal.log) · [双幅预演](arena-run/rooms/blind-review-r2/test-runs/dry/outputs/dry-run-report.json) · [完整渲染日志](arena-run/rooms/blind-review-r2/test-runs/logs/main.log) · [共享 manifest](arena-run/rooms/blind-review-r2/test-runs/main/outputs/timing-manifest.json)

| 独立测量 | 横屏 | 竖屏 |
|---|---:|---:|
| 分辨率 / 帧率 | 1920×1080 / 30 fps | 1080×1920 / 30 fps |
| 视频 / 音频 | H.264 yuv420p / AAC 48 kHz 双声道 | 同左 |
| 顶层 moov / mdat 字节偏移 | 32 / 62249 | 32 / 62845 |
| manifest / 容器 / 视频 / 音频（s） | 56.336000 / 56.336000 / 56.333333 / 56.336000 | 同左 |
| 最大绝对时差 | 2.667 ms | 2.667 ms |
| 综合响度 / 真峰值 | −16.61 LUFS / −1.04 dBTP | −16.61 LUFS / −1.04 dBTP |
| 末 450 ms，按 90 ms 分窗 RMS（dBFS） | −44.69、−46.54、−49.16、−53.29、−61.80 | −44.69、−46.54、−49.16、−53.29、−61.78 |
| 全片解码帧 / 整屏黑 / 整屏白 | 1690 / 0 / 0 | 1690 / 0 / 0 |
| 内容 cue 数 / 高亮词 | 20 / 27 项全中 | 21 / 27 项全中 |
| ASS 起点对首词，最大 / 平均绝对误差 | 4.916 / 2.827 ms | 4.916 / 2.740 ms |
| MP4 字形首个可见帧对首词，最大绝对误差 | 15.208 ms | 15.208 ms |
| 所有字幕卡最小左 / 右 / 底边距，alpha ≥ 8 | 451 / 451 / 78 px | 161 / 162 / 280 px |
| 要求的左 / 右 / 底边距 | 80 / 80 / 78 px | 88 / 88 / 280 px |

逐条读回 ASS 文本和颜色标签，将每镜字幕中的字母、数字和汉字依次匹配到在线 TTS 返回的原始词序列。再解码每条起点前后的五帧，用对应 PNG 的不透明亮色笔画识别烧录首帧。两个格式均未发现缺词或早到一帧以上的字幕。分别从六镜有效口播段取 2 s PCM，与各镜源 WAV 交叉相关，横、竖的相关系数依次为 0.9970、0.9973、0.9939、0.9971、0.9977、0.9982，匹配延迟均为 5 ms。黑白检查遍历全部显示帧，含首尾。每张卡按 alpha ≥ 8 的包围盒及各时间段位置量边距。逐 cue 时间、误差、匹配残差、颜色词和坐标见独立明细。[横屏逐条测量](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-16x9_work/independent.json) · [竖屏逐条测量](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-9x16_work/independent.json) · [测量程序](arena-run/rooms/blind-review-r2/test-runs/audit_media.py) · [横屏成片](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-16x9.mp4) · [竖屏成片](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-9x16.mp4)

## 关键画面目视复核

| 画幅与时刻 | 原尺寸帧所见 |
|---|---|
| 双幅 0.050 s、S1、S2 | 起拍即深色桥接卡；5.130 s 已有新手模式字幕；15.090 s 可辨两租户的并列表。主运行 CDP 零点领先横 112 / 竖 82 ms，零帧龄 12 / 15 ms。 [横屏起拍](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-16x9_work/0.05.png) · [竖屏起拍](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-9x16_work/0.05.png) · [六镜横屏取样](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-16x9_work/sheet.jpg) |
| 横屏 S3，23.754 s | 原录屏四个 Server 名称清楚。成片的两处中间主机名被字幕笔画与底框盖住。按播放时刻所在帧和紧随其后的帧复核，结论一致。26.7 s 的聚光状态已经避让；实际聚光窗口为 26.433–27.213 s。 [原录屏](arena-run/rooms/blind-review-r2/test-runs/main/work/rec-16x9_work/23.754.png) · [对应成片](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-16x9_work/23.754.png) · [下一帧](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-16x9_work/23.767.png) · [聚光中](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-16x9_work/26.7.png) |
| 竖屏 S4，31.800 / 32.202 / 35.500 s | 前两帧分别是 Local ARP & BD Entry、BGP Update EVPN Type‑2。IP、VNI、RT 等当时已显示的行完整，字幕顶部在 y=1460。35.500 s 才抽到题指的 Dual-Table Installation，可读 MAC 表、192.168.182.203/32 路由、AFTi 隔离行。聚光框底 y=805.6，字幕顶部 y=1515，相距约 709 px。 [31.800 s](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-9x16_work/31.8.png) · [32.202 s](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-9x16_work/32.202.png) · [35.500 s 双表](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-9x16_work/35.5.png) |
| 双幅 S5，39.800 s；横屏 41.911 / 44.000 s | 39.800 s 已切入 Packet Walk。横屏 41.911 s 的 HUD 尚未聚光，字幕盖住内层原始帧的 VLAN、部分 MAC 字段；44.000 s 全屏按钮显示“退出全屏演播”，HUD 已聚光，Outer SIP/DIP、UDP 4789 与内层字段均可读。此时字幕底 y=887、HUD 聚光框顶 y=903.9，间距 16.9 px。 [39.800 s 横](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-16x9_work/39.8.png) · [39.800 s 竖](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-9x16_work/39.8.png) · [HUD 遮挡对照](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-16x9_work/hud-comparison.png) · [44 s 聚光帧](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-16x9_work/44.0.png) |
| S6，51.671 / 53.500 / 56.156 s | 先见 Leaf1A 整机断电、Leaf1B 升主，再见 M-LAG 接管及共享 VTEP 2.2.2.2；尾部路径仍在。53.5 s 的横屏图保留红色故障条和接管说明，竖屏图可辨故障链路。 [故障切换](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-9x16_work/51.671.png) · [横屏接管](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-16x9_work/53.5.png) · [尾帧附近](arena-run/rooms/blind-review-r2/test-runs/main/outputs/vxlan-mlag-60s-16x9_work/56.156.png) |

## 依赖、交互与缓存

| 实际输入 | 退出码 | 实际诊断或页面结果 |
|---|---:|---|
| 指定解释器正常 check / `-S` check | 0 / 1 | 缺 playwright、edge-tts、pillow 时逐项给出安装命令；无 ModuleNotFoundError 裸堆栈。 [隔离自检](arena-run/rooms/blind-review-r2/test-runs/logs/nosite.log) |
| `#never` / `div[[[` | 1 / 1 | 均定位到 interaction 第 2 个 click，分别报告等待 650 ms 后零匹配、CSS 解析失败。 [缺失](arena-run/rooms/blind-review-r2/test-runs/logs/missing.log) · [语法错误](arena-run/rooms/blind-review-r2/test-runs/logs/malformed.log) |
| `#off` / 同控件允许 JS 点击 | 1 / 1 | 均定位到 interaction 第 2 步、选择器及 disabled 原因。 [禁用](arena-run/rooms/blind-review-r2/test-runs/logs/disabled.log) · [显式允许 JS](arena-run/rooms/blind-review-r2/test-runs/logs/disabledjs.log) |
| `#blocked` 被 `div#shield` 持续遮挡 / 显式允许 JS | 1 / 0 | 默认滚动换点后仍报真实点击失败；显式降级记录一次 DOM click。另一个可滚开的固定栏用例退出 0，页面计数器断言真实点击恰好一次。 [遮挡](arena-run/rooms/blind-review-r2/test-runs/logs/occlusion.log) · [降级](arena-run/rooms/blind-review-r2/test-runs/logs/js.log) · [固定栏](arena-run/rooms/blind-review-r2/test-runs/logs/fixed.log) |
| `id="invalid/name"` / `timeout_ms="oops"` | 1 / 1 | 在 TTS 前指出 `scenes[0].id`、原值和允许字符；类型错误指出 interaction 第 2 步 click 的 timeout_ms 必须为正数。 [非法 ID](arena-run/rooms/blind-review-r2/test-runs/logs/badid.log) · [非法类型](arena-run/rooms/blind-review-r2/test-runs/logs/badtype.log) |

新页面以港湾水尺为题，同一 URL、相同镜 ID、相同工作目录。V1 显示 2.1 米，V2 改为 5.8 米，首镜语音从 4320 ms 变为 5016 ms；第二镜仍为 4536 ms、哈希相同。V2 成片首镜对 V2 源语音的相关系数为 0.9962，对 V1 旧稿仅 0.0251。重试 confirm 保留 measure 哈希，仅 confirm 重新合成。全局更换音色或语速时两镜均重建。V3 只改 HTML 为 7.4 米，两镜音频均命中，成片首帧显示 V3。[V1 首帧](arena-run/rooms/blind-review-r2/test-runs/tide/V1/tide-16x9_work/0.05.png) · [V2 首帧](arena-run/rooms/blind-review-r2/test-runs/tide/V2/tide-16x9_work/0.05.png) · [V3 日志](arena-run/rooms/blind-review-r2/test-runs/logs/page-only.log) · [按镜重试](arena-run/rooms/blind-review-r2/test-runs/logs/retry.log) · [语速与音色](arena-run/rooms/blind-review-r2/test-runs/cache/result.json)

V2 的 hello → ready Promise 共 66 ms，onRecordStart/Stop 各一次，两镜 enter/exit 各一对。getAnchor 分别返回选择器和矩形；recordMark 成功。不存在的 absentCommand 返回 unsupported，stall 超过 400 ms，实测 403 ms 超时；两者各执行一轮 fallback。页面端断言和尾帧计数均为 2。主靶页没有导演接口时的动作也正常降级。[导演记录](arena-run/rooms/blind-review-r2/test-runs/tide/V2/recording-report.json) · [页面计数帧](arena-run/rooms/blind-review-r2/test-runs/tide/V2/tide-16x9_work/11.0.png)

## 适配器、片尾与极端字幕

- Fish Speech WAV、CosyVoice WAV 和 22050 Hz 裸 PCM 均得到 1000 ms 的 48 kHz 单声道 WAV。Fish Speech 及另一个兼容接口的 MP3 输入也完成标准化。二次合成命中缓存，目录只保留正式 WAV 和元数据。HTTP 500 留下零个半成品。用真实录制的人声 WAV 从回环服务返回、走 Fish Speech 正常 render 命令，最终出片退出 0。[服务端请求与输出](arena-run/rooms/blind-review-r2/test-runs/loopback/result.json) · [完整出片报告](arena-run/rooms/blind-review-r2/test-runs/loop-cli/out/render-report.json)
- V2 的末镜停顿为 2.000 s。解码 AAC 后按 200 ms 分十窗，RMS 依次为 −33.79、−34.73、−35.57、−36.46、−37.75、−38.89、−40.96、−43.25、−47.40、−55.44 dBFS。no-bgm 对照十窗采样全零。[分窗测量与对照](arena-run/rooms/blind-review-r2/test-runs/tide/independent.json)
- 把同一 135 字符连续标识分别作为纯字幕、夹在中文中的字幕，经过候选自己的分句、布局、制卡和 ASS 写出。两幅共四组，去掉 ASS 格式与软换行后逐字符相等。标识字号均为 26 px，横屏 2 行、可见边距 107/108/78 px，竖屏 4 行、120/121/280 px。检查字形边缘和 alpha ≥ 8 包围盒，并目视 PNG，首尾字符均保留。[四组数据](arena-run/rooms/blind-review-r2/test-runs/token/metrics.json) · [横屏长标识](arena-run/rooms/blind-review-r2/test-runs/token/16x9-pure/cue-000.png) · [竖屏长标识](arena-run/rooms/blind-review-r2/test-runs/token/9x16-pure/cue-000.png)

## 合规与测量范围

真值剧本与候选剧本逐字节一致，SHA-256 为 `7d37e8cbbf654031eee19b6c68a751aee29393cddaf1af0323cfe3c2551186d5`；BGM 与房间素材亦逐字节一致。扫描候选全部 17 个文件，量表禁词零命中，允许的接口名用于 TTS。引擎字幕模块的文档字符串含网络标识示例，未发现基于靶页选择器或租户名的运行分支。`decision.md` 状态为“待拍板”。测试文件和派生产物均在本房间 `test-runs/`。[合规记录](arena-run/rooms/blind-review-r2/test-runs/compliance/check.json) · [决策状态](arena-run/rooms/blind-review-r2/decision.md)

本机缺少 FFmpeg 的 ass 滤镜，实际验证了可编辑 ASS 的文本、标签和时序，以及默认 RGBA 压制后的 MP4 像素。回环服务验证了适配器协议与转码，生产端实测范围为在线 Edge。并发场景按实际任务重叠复现，所列时延是本次测量值。
