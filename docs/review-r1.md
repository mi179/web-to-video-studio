VERDICT: BLOCK

# Round 1 匿名真机盲评

**推荐以 X 为合成底座，X 77/100，Y 72/100。** 两份实现用原样剧本都能一次生成双画幅，四个成片的最大流时长误差只有 **2.667 ms**。阻断交付的是内容正确性。X 竖屏的字幕盖住正在解释的路由表，部分字幕提前超过一个短词。Y 经过一次成功预检和渲染，仍能交付旧旁白、旧页面和提前消失的片尾音乐。X 在换稿、真实点击和片尾处理上给出了更可靠的起点。

| 评分维度 | 满分 | X | Y | 决定分差的实测 |
|---|---:|---:|---:|---|
| 端到端稳定性与音画、字幕对齐 | 35 | 29 | 22 | X 换稿重建语音、片尾音乐完整，字幕抢先。Y 标准剧本字幕精确，暖缓存换稿却读旧词，重载下还会跨镜。 |
| 通用性与导演契约 | 30 | 22 | 23 | 两者均零改代码跑通新页面。Y 的握手、生命周期和锚点接通更完整，WAV 适配器却卡在转码。X 的直接命令和降级有效，多项文档钩子尚未接入。 |
| 画面演播观感 | 25 | 19 | 19 | X 聚焦直接，竖屏路由卡被字幕遮住。Y 竖屏字面较大，关键动作在初次成片里落后于解说。两者普通字幕均完整，超长标识均失守。 |
| CLI、自检与错误定位 | 10 | 7 | 8 | 坏选择器均能精确定位。X 的缺依赖自检抛堆栈；Y 能给修复命令，但会把 disabled 点击判成通过。 |
| **合计** | **100** | **77** | **72** | **选择 X，发布前执行本文末尾的合成验收。** |

## 实测范围与复现入口

本轮在指定盲评房间、Darwin arm64、Python 3.12.16、Chrome 158.0.8127.108、Playwright 1.65.3、FFmpeg 9.1 上执行。FFmpeg 缺少 ass、drawtext 滤镜，四片皆走 Pillow RGBA 压制，均另有 ASS v4+。两份标准 JSON 的 SHA-256 与房间真值相同（7d37e8cbbf654031eee19b6c68a751aee29393cddaf1af0323cfe3c2551186d5）。两份 BGM 彼此字节相同，房间没有独立的 BGM 真值文件。通过加载目标网页运行演播，源码审查限于匿名候选。核对了入口、所有 studio 源文件、README、导演契约和剧本。 [量表](arena-run/rooms/blind-review-r1/BLIND_RUBRIC.md) · [真值](arena-run/rooms/blind-review-r1/vxlan-mlag-60s-truth.json) · [X 自检](arena-run/rooms/blind-review-r1/test-runs/X/check.log) · [Y 自检](arena-run/rooms/blind-review-r1/test-runs/Y/check.log)

在房间根目录运行下列命令，K 分别取 X、Y。用新的复跑目录可保留本轮原始证据。

~~~sh
R="$PWD"
K=X
P=.venv/bin/python
export PYTHONDONTWRITEBYTECODE=1
export PLAYWRIGHT_BROWSERS_PATH=.pw-browsers
C="$R/candidates/$K"
T="$R/test-runs/$K"
S="$C/storyboards/vxlan-mlag-60s.json"
mkdir -p "$T/replay/tmp"
export TMPDIR="$T/replay/tmp"
cd "$T"
"$P" "$C/w2v.py" check
"$P" "$C/w2v.py" render "$S" --dry-run --aspect both --work-dir replay/dry
"$P" "$C/w2v.py" render "$S" --aspect both --output-dir replay/outputs --work-dir replay/work
~~~

| 实际执行的用例 | X 退出码 | Y 退出码 | 观察 |
|---|---:|---:|---|
| check / 标准 dry-run 双画幅 / 标准双片 | 0 / 0 / 0 | 0 / 0 / 0 | 每种画幅各执行初始化 4 步、分镜动作 35 步。靶页无导演对象，两者均降级。Y 竖屏两次命中固定栏，用 DOM click 继续。 |
| 两镜新网页，双画幅 | 0 | 0 | 各生成两套 MP4/ASS，manifest 15,508 ms。七类动作均执行。 |
| 新网页，暖缓存，retry-scene confirm 加 no-bgm | 0 | 0 | 两者均只重合成 confirm 语音，measure 的解码 PCM 一致。X 重录整个画幅，Y 在镜长不变时复用整个画幅。两者都未实现独立视频分镜替换。 |
| 标准剧本，单独横屏，no-bgm | 0 | 0 | 复用各自六镜语音，以实录单片作为音频对照，并复核调度负载。 |
| 坏选择器 / 禁用按钮 dry-run | 1 / 1 | 2 / 0 | 坏选择器均无堆栈。Y 对禁用按钮仅警告。 |

原始产物在各自的 outputs 和 work。X 把 manifest 放在 work，Y 同时交付到 outputs。首轮在同机并行运行，耗时 X 295.84 s、Y 247 s，不能据此推断单机吞吐差距。 [X 实跑日志](arena-run/rooms/blind-review-r1/test-runs/X/main.log) · [Y 实跑日志](arena-run/rooms/blind-review-r1/test-runs/Y/main.log) · [X 时间轴](arena-run/rooms/blind-review-r1/test-runs/X/work/timing-manifest.json) · [Y 时间轴](arena-run/rooms/blind-review-r1/test-runs/Y/outputs/timing-manifest.json)

## 四个成片的独立测量

以下为 ffprobe 的秒数。括号为相对 manifest **56.336000 s** 的毫秒差。每一项的绝对误差均严格小于 150 ms。四片全部为 30 fps、H.264/yuv420p、AAC 双声道 48 kHz。编码器目标 192 kb/s，表列实际平均 AAC 码率。直接遍历 MP4 顶层 box，四片 moov 都在字节 32，位于 mdat 之前。

| 成片 | 容器 s（Δ ms） | 视频 s（Δ ms） | 音频 s（Δ ms） | mdat 偏移 B | AAC kb/s | 综合响度 LUFS / 真峰值 dBTP |
|---|---:|---:|---:|---:|---:|---:|
| [X 1920×1080](arena-run/rooms/blind-review-r1/test-runs/X/outputs/vxlan-mlag-60s-16x9.mp4) | 56.336000（0） | 56.333333（−2.667） | 56.336000（0） | 62,771 | 191.4 | −23.37 / −5.81 |
| [X 1080×1920](arena-run/rooms/blind-review-r1/test-runs/X/outputs/vxlan-mlag-60s-9x16.mp4) | 56.336000（0） | 56.333333（−2.667） | 56.336000（0） | 62,955 | 191.6 | −23.37 / −5.81 |
| [Y 1920×1080](arena-run/rooms/blind-review-r1/test-runs/Y/outputs/vxlan-mlag-60s-16x9.mp4) | 56.336000（0） | 56.333333（−2.667） | 56.336000（0） | 62,521 | 182.8 | −16.60 / −1.20 |
| [Y 1080×1920](arena-run/rooms/blind-review-r1/test-runs/Y/outputs/vxlan-mlag-60s-9x16.mp4) | 56.336000（0） | 56.333333（−2.667） | 56.336000（0） | 62,709 | 182.8 | −16.60 / −1.20 |

用 ffmpeg 解码全部四片，每片 1,690 帧。将每帧缩成 64×36 灰度，按 ≥98% 像素 ≤12 或 ≥243 检查近整屏黑白帧，6,760 帧均未命中。又抽查了首帧附近、分镜和动作序列。该检测覆盖所定义阈值下的单帧整屏闪变，局部遮挡靠原尺寸图判读。 [X 横屏测量](arena-run/rooms/blind-review-r1/test-runs/X/outputs/vxlan-mlag-60s-16x9_work/audit.json) · [X 竖屏测量](arena-run/rooms/blind-review-r1/test-runs/X/outputs/vxlan-mlag-60s-9x16_work/audit.json) · [Y 横屏测量](arena-run/rooms/blind-review-r1/test-runs/Y/outputs/vxlan-mlag-60s-16x9_work/audit.json) · [Y 竖屏测量](arena-run/rooms/blind-review-r1/test-runs/Y/outputs/vxlan-mlag-60s-9x16_work/audit.json)

**口播与音乐。** 将成片与真实合成的逐镜语音解码为 8 kHz 单声道，逐镜在起点后 0.8–2.0 s 做归一化互相关。两候选六镜均在约 +5 ms 处与对应语音吻合，两个画幅中 X 相关系数 0.9912–0.9964，Y 为 0.9939–0.9967。另用两候选自己的 no-bgm 成片作差，再向原始 BGM 波形投影；这能区分人声响度变化和音乐增益变化。 [X 标准片音轨](arena-run/rooms/blind-review-r1/test-runs/X/main-audio.json) · [Y 标准片音轨](arena-run/rooms/blind-review-r1/test-runs/Y/main-audio.json)

| 温室对照，同一首音乐，基础 −12 dB，闪避 −12 dB | X | Y |
|---|---|---|
| 口播 2.0–2.8 s 的实测音乐增益 | −24.65 dB | −23.74 dB |
| 停顿 5.05–5.68 s 的实测音乐增益 | −11.56 dB | −11.91 dB |
| 末镜说话轨结束后 13.9–14.5 s，混音 RMS | −30.56 dBFS | 解码样本全零 |
| 14.7–15.1 s，混音 RMS | −35.92 dBFS，继续淡出 | 解码样本全零 |
| no-bgm 对照，在上述停顿和片尾 | 全零 | 全零 |

X 使用人声侧链压缩，Y 按 manifest 时间窗自动降低音乐。标准片两画幅在 1.2–2.0 s 的音乐增益均为 X −32.34 dB、Y −29.74 dB；在 9.98–10.18 s 的停顿分别回升到 −19.56 和 −27.10 dB。Y 的末镜语音文件在 13.508 s 结束，剧本另留 2.000 s。Y 的 amix 以未补尾的人声为第一输入并选 duration=first，之后 apad 填入静音，截去片尾音乐；原标准片 55.98–56.22 s 也测得全零。X 在混音前已将人声补到总长。 [X 音轨对照](arena-run/rooms/blind-review-r1/test-runs/X/audio-audit.json) · [Y 音轨对照](arena-run/rooms/blind-review-r1/test-runs/Y/audio-audit.json) · [X 混音实现](arena-run/rooms/blind-review-r1/candidates/X/studio/composer.py:201) · [Y 混音实现](arena-run/rooms/blind-review-r1/candidates/Y/studio/composer.py:103)

## 每镜画面、字幕与时钟

每个标准片各保留 28 张原尺寸 PNG，包括请求的 0.050 s、六镜中点、56.156 s 收尾，以及另外 20 个动作时刻。定位时间取该时间或其后的第一张可显示帧。下表使用相同 manifest 时间并排看图。 [X 横屏逐镜](arena-run/rooms/blind-review-r1/test-runs/X/outputs/vxlan-mlag-60s-16x9_work/scenes.jpg) · [X 竖屏逐镜](arena-run/rooms/blind-review-r1/test-runs/X/outputs/vxlan-mlag-60s-9x16_work/scenes.jpg) · [Y 横屏逐镜](arena-run/rooms/blind-review-r1/test-runs/Y/outputs/vxlan-mlag-60s-16x9_work/scenes.jpg) · [Y 竖屏逐镜](arena-run/rooms/blind-review-r1/test-runs/Y/outputs/vxlan-mlag-60s-9x16_work/scenes.jpg)

| 取样 s | X | Y |
|---|---|---|
| 起拍 0.050 | 横屏已见桥接卡与光标波纹，竖屏仍可见顶部介绍；已是深色，第一条字幕已出现。 | 双幅深色桥接卡，首句字幕从约 0.09 s 出现。两者均未见白色初始化页。 |
| S1 5.130 | 横屏蓝框突出展开卡，竖屏仍在从模式栏转向卡片。 | 模式栏与起步卡同屏，横屏展开卡的动作较晚。 |
| S2 15.090 | 主机和租户表已出现，12.000 s 横、竖屏可见双列表聚光。 | 双租户表可辨，竖屏字幕落在其下方的次要信息区。 |
| S3 23.754 | 四层拓扑聚光，横屏字幕贴近图下方主机标签；竖屏图与字幕分开。 | 过滤器和拓扑可辨，26.500 s 聚光框已围住拓扑。 |
| S4 32.202 | 横屏路由卡在右侧，字幕在下方；**竖屏字幕正压在聚光中的 Dual-Table Installation 路由行上**，遮挡读数。 | 可见控制平面及阶段按钮；动作较迟，初次成片在 39.800 s 仍显示上一镜控制平面，字幕已在讲对称 IRB。 |
| S5 41.911 | 已进入报文演播，竖屏 HUD 聚光与两行字幕可分别辨认。 | 已进入报文视图；45.800 s 可见底部 HUD 聚光，竖屏字幕较大。 |
| S6 51.671 / 收尾 56.156 | 可见故障状态与切换后的路径，尾帧保留路由路径及侧栏/下栏。 | 故障后的路径可见，竖屏收尾聚光仍在拓扑上；初次横屏故障动作晚于口播。 |

X 竖屏 S4 的原尺寸截面里，路由行确实位于字幕背后。X 仅在目标接近视口外边缘时才调用舒适滚动，已在视口内、却落在字幕带的元素会漏过。Y 初次录制的错镜随负载变化，单独重新录制的 39.800 s 已进入 Packet Walk。 [X 遮挡细节](arena-run/rooms/blind-review-r1/test-runs/X/outputs/vxlan-mlag-60s-9x16_work/detail.png) · [X 聚光滚动判断](arena-run/rooms/blind-review-r1/candidates/X/studio/player.py:397) · [Y 初录错镜](arena-run/rooms/blind-review-r1/test-runs/Y/outputs/vxlan-mlag-60s-9x16_work/detail.png) · [Y 横屏单独复录](arena-run/rooms/blind-review-r1/test-runs/Y/solo-outputs/vxlan-mlag-60s-16x9_work/S5.png)

**调度与动作。** 初次横/竖屏各镜结束偏差的最大值，X 为 +170/+56 ms，Y 为 +909/+468 ms。单独横屏复录时 X 六镜最大 +2 ms，Y 最大 +9 ms。150 ms 的量表硬线用于媒体流总长；此处另列动作调度偏差，用来解释相同片长下为何仍会错镜。X 的起拍偏移从 WebM 尾部反推，横/竖为 2,339/4,680 ms；Y 在 CDP 流显式标零，实测 57/39 ms。二者按 rAF 和三阶贝塞尔移标，点击有扩散波纹、聚光有圆角柔边暗场，抽帧未见浏览器原生滚动条。X 的移动较短，Y 的光标路径较长、停顿较明显；Y 预算耗尽时会直接设置光标位置。 [X 横屏动作](arena-run/rooms/blind-review-r1/test-runs/X/outputs/vxlan-mlag-60s-16x9_work/actions.jpg) · [Y 横屏动作](arena-run/rooms/blind-review-r1/test-runs/Y/outputs/vxlan-mlag-60s-16x9_work/actions.jpg) · [X 移标](arena-run/rooms/blind-review-r1/candidates/X/studio/overlay.py:226) · [Y 移标](arena-run/rooms/blind-review-r1/candidates/Y/studio/overlay.js:105) · [Y 调度](arena-run/rooms/blind-review-r1/candidates/Y/studio/player.py:489) · [X 复录](arena-run/rooms/blind-review-r1/test-runs/X/solo.log) · [Y 复录](arena-run/rooms/blind-review-r1/test-runs/Y/solo.log)

**字幕同步与断行。** 将独立 ASS 的每条起点与逐镜 TTS 词边界匹配。X 两种画幅均有 6/20 条提前至少 150 ms，“切到新手人话模式”提前 374 ms（4.330 对 4.704 s），“点选主机查平行宇宙路由表”提前 365 ms。X 会把上一句末尾和下一句开头一起挪入停顿。Y 横 20 条、竖 21 条，ASS 起点相对首词为 −5 至 +4 ms，符合百分秒量化。两者均用青色正确标出真值中的全部 27 个关键词，无多余高亮；新剧本的 Leaf1A、UDP 4789、192.168.182.201 也完整。Y 竖屏把“一串口语数字”断成“配点 / 二零六”，把“3000”单独置于一行，语义节奏较弱。 [X 对齐明细](arena-run/rooms/blind-review-r1/test-runs/X/cue-onsets.txt) · [Y 对齐明细](arena-run/rooms/blind-review-r1/test-runs/Y/cue-onsets.txt) · [X 停顿处理](arena-run/rooms/blind-review-r1/candidates/X/studio/tts.py:528) · [Y 词时间处理](arena-run/rooms/blind-review-r1/candidates/Y/studio/subtitles.py:266) · [X 竖屏 ASS](arena-run/rooms/blind-review-r1/test-runs/X/outputs/vxlan-mlag-60s-9x16.ass) · [Y 竖屏 ASS](arena-run/rooms/blind-review-r1/test-runs/Y/outputs/vxlan-mlag-60s-9x16.ass)

**安全区。** 下表为全部标准字幕卡合成到输出像素坐标后的最小留白，顺序为左 / 右 / 底。字面按 alpha ≥150、蓝 ≥215、绿 ≥145 提取；主体按 alpha ≥150，软影按 alpha ≥8 单独计量。标准片全部字面及主体达标。若验收覆盖整个可见装饰层，两者的软影都伸入底部保留带。 [X 安全区](arena-run/rooms/blind-review-r1/test-runs/X/safe-area.json) · [Y 安全区](arena-run/rooms/blind-review-r1/test-runs/Y/safe-area.json)

| 成片 | 要求 px | 字面 px | 主体 px | 软影最小底边距 px |
|---|---|---|---|---:|
| X 横 | 80 / 80 / 78 | 496 / 498 / 94 | 462 / 462 / 78 | 64 |
| X 竖 | 88 / 88 / 280 | 245 / 245 / 294 | 215 / 214 / 280 | 266 |
| Y 横 | 80 / 80 / 78 | 497 / 497 / 97 | 467 / 466 / 79 | 54 |
| Y 竖 | 88 / 88 / 280 | 180 / 181 / 305 | 141 / 142 / 281 | 256 |

额外把一个 135 字符不可拆标识送入两个候选自己的分词、折行、PNG 渲染器（仅测字幕层）。X 的字面触及 932 px 位图左右边缘，两端被切，输出字面 x=74…1006；Y 产生宽 1408 px 位图，居中后字面 x=−111…1191，超出 1080 宽视口。两者都在达到最小字号后退出拟合。 [X 测试卡](arena-run/rooms/blind-review-r1/test-runs/X/fixture/long-token/cue-000.png) · [Y 测试卡](arena-run/rooms/blind-review-r1/test-runs/Y/fixture/long-token/cue.png) · [X 裁宽处](arena-run/rooms/blind-review-r1/candidates/X/studio/subtitles.py:577) · [Y 拟合处](arena-run/rooms/blind-review-r1/candidates/Y/studio/subtitles.py:483)

## 第三方页面、坏剧本与逐文件对照

**导演调用有页面端断言。** 温室页面与原靶页没有共用选择器或业务对象。剧本用相对路径加载本地 HTML，实际点击“采样”，调用异步 calibrate({value:"27°C"})，下一动作断言按钮已点击且读数已变为 27°C。下一镜调用不存在的命令，再断言 fallback 已执行。两者均在两个比例跑通。X 的画面记录了 calibrated；Y 的画面记录了 hello、ready、record、measure、calibrated。对照运行时实现，X 支持同名方法、dispatch 和 exec，但启动仅探测对象存在，未自动调用文档列出的 ready、getCapabilities、onStageEnter/Exit，spotlight 校验仍强制 selector。Y 接入握手、就绪、录制/分镜生命周期，以及 selector/rect 锚点；普通命令有超时，生命周期回调本身没有同等超时保护。两者四类适配器均有类实现，实际标准片均用在线 edge-tts，其他真实供应端未逐一联调。 [温室初版](arena-run/rooms/blind-review-r1/test-runs/X/fixture/page-v1.html) · [七动作剧本](arena-run/rooms/blind-review-r1/test-runs/X/fixture/storyboard.json) · [X 成片截帧](arena-run/rooms/blind-review-r1/test-runs/X/fixture/outputs/greenhouse-16x9_work/revision.png) · [Y 成片截帧](arena-run/rooms/blind-review-r1/test-runs/Y/fixture/outputs/greenhouse-16x9_work/revision.png) · [X 契约](arena-run/rooms/blind-review-r1/candidates/X/docs/director-contract.md:65) · [X 分派](arena-run/rooms/blind-review-r1/candidates/X/studio/player.py:173) · [X 动作校验](arena-run/rooms/blind-review-r1/candidates/X/studio/schema.py:179) · [Y 契约](arena-run/rooms/blind-review-r1/candidates/Y/docs/director-contract.md:69) · [Y 握手](arena-run/rooms/blind-review-r1/candidates/Y/studio/overlay.js:300) · [Y 锚点](arena-run/rooms/blind-review-r1/candidates/Y/studio/player.py:405)

**Y 的音频缓存可产生“新字幕读旧稿”。** 在同一 work-dir 保留 measure 的 TTS 缓存，将该镜旁白从“请在温室采样，观察读数变为二十七度”改成“降雪停止，今日无需采样”，普通 render，不加 retry。X 重建，口播由 4,752 ms 变为 3,480 ms。Y 打印“缓存命中”并成功输出 4,752 ms 旧语音，新旧 WAV 的 SHA-256 完全相同（eed055b19dcb9142da4b19d161ed10276b031dc199f58faed3cfb02720a54e32）。Y 先构造带 hash 后缀的路径，再用 with_suffix(".wav") 将 hash 替换掉，命中时也未比对元数据中的 narration/signature。X 的命中判断校验文案和语音参数指纹，但未校验已储存的音频哈希。 [改稿剧本](arena-run/rooms/blind-review-r1/test-runs/Y/fixture/changed.json) · [X 改稿日志](arena-run/rooms/blind-review-r1/test-runs/X/changed.log) · [Y 改稿日志](arena-run/rooms/blind-review-r1/test-runs/Y/changed.log) · [Y 实现](arena-run/rooms/blind-review-r1/candidates/Y/studio/tts.py:259) · [X 实现](arena-run/rooms/blind-review-r1/candidates/X/studio/tts.py:574)

**Y 的画面缓存遗漏页面内容。** 保持 URL、动作和参数不变，只把测试页标题从“月台观测站”改为“极地气象站”。在初版 work 的副本上执行 --retry-scene confirm --no-bgm。X 重录后出现新标题，Y 重用了整幅旧片，4.800 s 解码截图与初版 PNG 的 SHA-256 完全相同（657a0d86c6125a22c68b5c03df399a1efe88397dd1519fa8ea039133d3496d37）。Y README 确实提供 --rerecord 手动恢复；普通命令的缓存键只含 URL、初始化、扁平动作序列、镜头 ID、时长、画幅和引擎版本。 [X 新标题](arena-run/rooms/blind-review-r1/test-runs/X/fixture/warm-outputs/greenhouse-16x9_work/revision.png) · [Y 旧标题](arena-run/rooms/blind-review-r1/test-runs/Y/fixture/warm-outputs/greenhouse-16x9_work/revision.png) · [Y 指纹](arena-run/rooms/blind-review-r1/candidates/Y/studio/schema.py:108) · [Y 复用判断](arena-run/rooms/blind-review-r1/candidates/Y/studio/pipeline.py:157) · [Y 手动重录说明](arena-run/rooms/blind-review-r1/candidates/Y/README.md:106)

**Y 的 WAV 适配器不能完成标准化。** 用本机回环 HTTP 服务返回可解码的真实 WAV，走候选自己的 Fish Speech HTTP 适配器和正常 render 入口。收到 HTTP 200 后，FFmpeg 报 “same as Input #0 - exiting”，CLI 退出 1。Y 对 WAV 源和标准化目标分配了同一文件名。CosyVoice 声明同一 file_ext，共用这条路径，属于源码推论。X 将适配器结果直接交给 probe 与混音，避免此处同路径转码；其外部接口格式仍需与所用服务核对。 [回环复现程序](arena-run/rooms/blind-review-r1/test-runs/Y/wav_test.py) · [原始错误](arena-run/rooms/blind-review-r1/test-runs/Y/wav-test.log) · [Y WAV 写入与转码](arena-run/rooms/blind-review-r1/candidates/Y/studio/tts.py:270) · [X 合成与探测](arena-run/rooms/blind-review-r1/candidates/X/studio/tts.py:595)

**CLI 的失败语义。** 在两者运行 render fixture/broken.json --dry-run，均报告分镜 measure、第 2 个动作 click、#sensor-does-not-exist，X 等待 5,000 ms，Y 等待约 2,500 ms 并输出逐动作 JSON，无裸堆栈。换成 covered.json，将 #sample 设为 disabled，X 返回 1，错误措辞笼统；Y 明确认出 disabled，仍返回 0 并总结“所有选择器可见且可交互”。真值竖屏里 Y 两次实际记录 occluded-by span.brand-sub 后调用 DOM click。再用同一解释器的 -S check 模拟缺包，X 在注册命令前导入 PIL 并抛 ModuleNotFoundError；Y 返回 1，同时为各缺包列出修复命令。 [X 坏选择器](arena-run/rooms/blind-review-r1/test-runs/X/broken.log) · [Y 坏选择器](arena-run/rooms/blind-review-r1/test-runs/Y/broken.log) · [X 禁用按钮](arena-run/rooms/blind-review-r1/test-runs/X/disabled.log) · [Y 禁用按钮](arena-run/rooms/blind-review-r1/test-runs/Y/disabled.log) · [Y 点击降级](arena-run/rooms/blind-review-r1/candidates/Y/studio/player.py:349) · [X 缺包自检](arena-run/rooms/blind-review-r1/test-runs/X/no-site-check.log) · [Y 缺包自检](arena-run/rooms/blind-review-r1/test-runs/Y/no-site-check.log)

**独立验收的必要性。** X 的合成器读取时长和流元数据，仅在音/视频流缺失时拒绝产物，达到 150 ms 误差仍可返回成功；Y 的 verify_output 会逐流检查编码、分辨率、时长阈值、faststart 与黑屏，流水线能以非零状态结束。不过 Y 仍可让镜头晚点、失效点击和错误缓存通过。两者的运行路径未发现依赖靶站选择器、模块 ID 或租户名的行为分支。Y 的字幕注释中有网络标识示例，未参与运行时分支。 [X 验证与返回](arena-run/rooms/blind-review-r1/candidates/X/studio/composer.py:307) · [Y 验证](arena-run/rooms/blind-review-r1/candidates/Y/studio/composer.py:133) · [Y CLI 退出判断](arena-run/rooms/blind-review-r1/candidates/Y/studio/pipeline.py:211)

## 合成蓝图与放行条件

保留 X 的真实 locator 点击、文案指纹、按镜音频缓存和人声驱动的 BGM 混音。从 Y 吸收以下四项，分别验收后合并。

| 吸收项 | 接入位置与验收 |
|---|---|
| ① 词边界驱动字幕与竖屏独立排版 | 接入 X 的字幕生成阶段，沿用首词真实时间，停顿只延长上一条。标准片逐 cue 对齐目标 ≤1 视频帧，保留 27 个高亮及 IP/端口原子性。 [Y 实现](arena-run/rooms/blind-review-r1/candidates/Y/studio/subtitles.py:321) |
| ② 有界等待的导演握手、录制生命周期和语义锚点 | 增加 ready/hello、分镜通知、getAnchor(selector/rect)，兼容 X 的同名方法和 dispatch。对命令、就绪及生命周期分别限时；缺方法、显式失败、异常、超时的降级动作均只执行一次。用温室页检查顺序、参数和可见结果。 [Y 握手与命令桥](arena-run/rooms/blind-review-r1/candidates/Y/studio/overlay.js:280) |
| ③ 起拍帧显式标零与每镜计时证据 | 接入时间戳标零、首帧就绪、逐镜实际截止记录；保留 X 的真实命中。用场景标记页比对首帧和切镜，不将尾帧填充或流时长达标当作画面同步。 [Y 录制](arena-run/rooms/blind-review-r1/candidates/Y/studio/player.py:550) |
| ④ 逐动作诊断、延迟加载自检及成片门禁 | 输出分镜/动作/选择器、每镜时序与独立 render-report；在 check 路径按需导入依赖。把逐流阈值、黑白屏、静音、box 顺序和可见像素边界接入退出码。 [Y 自检](arena-run/rooms/blind-review-r1/candidates/Y/studio/checkenv.py:49) · [Y 逐动作报告](arena-run/rooms/blind-review-r1/candidates/Y/studio/player.py:521) |

**发布前必须通过的回归。**

1. **字幕避让关键数据。** 用真值竖屏 S4 的 31.8、32.202 s，对照字幕矩形、聚光范围与路由行。优先调滚动或画面构图，必要时把字幕移往另一安全区；验收时聚光目标中的重要读数不得被字幕覆盖。横屏 S3 同查主机标签。标准片横/竖的字面、框、可见软影均须符合配置边距。对单个超长不可拆标识，应完整放入安全区，或在渲染前明确指出该 cue 无法排版，禁止静默切字出片。
2. **镜头与口播同步。** 单独运行及并发负载下重放双画幅；以初次成片 39.800 s 的反例验证 S5 已进入报文模块。为必要动作保留执行预算，压缩等待和移标，超出预算应报告具体动作。合成验收建议每镜截止偏差也控制在 150 ms 内，并以词边界和抽帧检查画面状态。容器、视频流、音频流各自相对 manifest 的硬线仍是严格小于 150 ms。
3. **可信交互与错误处理。** disabled、遮挡后无法真实命中的必需动作应返回非零；固定头栏场景可滚动换点重试。若允许脚本点击替代，应由剧本明确声明并写入报告。坏选择器、缺依赖和配置值类型错误须给出修复位置与短提示。X 的 scene.id 会参与缓存文件名，应在 schema 验证为合法单文件标识后才进入 TTS。 [X 校验](arena-run/rooms/blind-review-r1/candidates/X/studio/schema.py:392) · [X 缓存取名](arena-run/rooms/blind-review-r1/candidates/X/studio/tts.py:565)
4. **换稿、换页、按镜重试。** 以改稿和页面 V1/V2 对照作发布门禁。相同 ID 修改文案、音色或语速必须改变相应语音；未改镜应复用。录屏键应包括页面内容版本、按镜分组的动作和时长，远端页面无法可靠判定版本时应重录或要求明确版本。只对可恢复初始状态的镜头复用片段，跨镜共享状态须从可信快照或前序动作重建。损坏缓存应自动重建。
5. **适配器与片尾。** 每个适配器的源文件和标准化输出使用不同路径，完成探测后再原子提交缓存。用回环 PCM/WAV/MP3 响应验证接口，用真实配置分别验收生产供应端。测试末镜带 2 s 停顿：开启 BGM 时在停顿中有连续音乐并淡出，关闭时只保留人声。保留 Y 的人声响度处理思路时，实测最终混音响度与真峰值，并保留 X 的完整片尾。
6. **发布产物。** 一条标准双画幅命令必须交付两份 MP4、两份可编辑 ASS、共享 manifest 与含失败原因的报告。复验顶层 moov 位于 mdat 前、H.264/yuv420p + AAC、目标分辨率、每流时长、逐镜真实口播、高亮完整和关键画面。以上任一门禁失败时返回非零，报告保留具体失败镜与证据路径。

实测日志、原始命令退出码、核验脚本、完整帧图均存放在各候选的 test-runs 目录。碰撞、换稿、旧页、片尾和 WAV 五项反例可独立复现。
