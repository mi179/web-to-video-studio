# Round 2 终审三项边界问题收尾修复与实测核验记录

## 1. 根因与修复对照

| R2 报告项 | 精确根因位置 | 修复方案 | 复测结果 |
|---|---|---|---|
| **条件 1：横屏 S3（23.754s）主机标签与 S5 聚光前 HUD 遮挡** | `studio/overlay.js:269`、`studio/player.py:478` | ① `scrollPlan` 对略高于舒适带上沿的顶部工具栏按钮改为最小位移下移（`bandTop + 10`），消除每次点击滤镜后把下方 `#mainTopo` 猛推入底部字幕带的往复抖动；对 `sticky` 容器区分矮控件顶部防遮挡与超高画布底部防压字；② `player.py` 新增 `_sample_scene_spot_rects` 对本镜内紧凑型 `position: fixed` 目标（如全屏演播底部 `#dpHud`）在进入画面后即启动同镜持续避让，无需等到聚光外框点亮才抬升字幕 | 单条 `--aspect both` 退出码 `0`；抽帧核验 `23.754s`（`Server1~4` 及 8 台 VM 标签全露）、`43.800s`（聚光点亮前字幕已抬升至 `#dpHud` 上方，`VLAN/MAC/SIP/DIP` 全露）、`55.500s`（S6 `#dpTopo` 与字幕零重叠），`16:9` 与 `9:16` 门禁 `subtitle-avoid-spotlight` 均为 `0 处` |
| **条件 4：缓存元数据字段类型损坏抛 `ValueError` 裸堆栈** | `studio/tts.py:322` | `_load_cache` 增加 `isinstance(data, dict)` 及对 `int(data["speech_ms"])`、`words` 列表元素的 `(KeyError, TypeError, ValueError)` 捕获，损坏时返回缓存未命中并自动重建该镜音频 | 将 `.meta.json` 中 `speech_ms` 篡改为 `"unavailable"`、`words` 篡改为非列表字符串，均安全判定未命中并自动重生成，0 裸堆栈 |
| **条件 6：容器时长超限漏检 & 录制中途失败残留上次成功报告** | `studio/verify.py:226`、`studio/pipeline.py:148` | ① `verify_output` 将容器总时长 `abs(fmt - expected_ms)`、`abs(fmt - dv/da)` 与流起始偏移 `start_time` 一并纳入 `< 150ms` 门禁计算；② `run_render` 启动时立即清理旧报告，并在 `except` 分支强制落盘 `passed: false` 与具体错误详情 | R2 的 `+694ms` 延迟视频流反例 `late-video.mp4` 被 `duration` 门禁精准拦截（`passed: False`）；在已有成功报告的目录上触发 `#off` disabled 失败后，`render-report.json` 正确覆写为 `passed: False` |

## 2. 最终双画幅成片实测指标（单命令 `--aspect both`）

- **运行命令**：`python3 w2v.py render storyboards/vxlan-mlag-60s.json --aspect both --output-dir outputs --work-dir work/final`
- **退出码**：`0`（12/12 门禁在 `16:9` 与 `9:16` 下全部通过）
- **时长与对齐**：
  - `timing-manifest.json` 总时长：`56,336 ms`（6 镜，每镜单调时钟收尾最大偏差 **`1 ms`**）
  - `16:9`（`1920×1080`）与 `9:16`（`1080×1920`）：容器 `56,336 ms`（误差 `0 ms`）、音频流 `56,336 ms`（误差 `0 ms`）、视频流 `56,333.3 ms`（误差 `-2.7 ms`，远优于 `< 150 ms` 硬线）
  - ASS 字幕起点相对 `WordBoundary` 首词真值最大误差：`4.9 ms`；成片首帧显示最大误差：`15.2 ms`（`< 0.5 帧`）
  - 综合响度：`-16.6 LUFS` / 真峰值 `-1.0 dBFS`；`moov` 位于 `mdat` 之前（`faststart`）
  - 安全边距（含 `alpha >= 8` 软阴影）：横屏最小左/右/下 `451 / 451 / 78 px`（要求 `80 / 80 / 78`），竖屏最小左/右/下 `161 / 162 / 280 px`（要求 `88 / 88 / 280`），溢出 `0` 处、聚光重叠 `0` 处、整屏黑白闪烁 `0` 处。
