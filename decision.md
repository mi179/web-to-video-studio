# 人工审批拍板单

- **状态**：已拍板（接受）
- **拍板人**：mi179
- **日期**：2026-12-09

## 待确认对象

候选分支 `run/001` 上的「通用网页自动演播 + Audio-First AI 全自动剪视频引擎（Web-to-Video Studio v1.0）」最终合成修正版（以候选 `X` 为底座，吸收候选 `Y` 的四项核心能力，并完成 R1 与 R2 全部问题闭环验证）。

## 交付与实测摘要

| 验收项 | 实测结果 |
|---|---|
| 100% 通用分镜协议 `storyboard.json` | 零靶标页面硬编码；完整支持 `meta` / `target` / `aspect` / `theme_init` / `tts` / `bgm` / `subtitle` 与 7 类动作（`click` / `hover` / `scrollIntoView` / `wait` / `eval` / `spotlight` / `director`） |
| 导演接口规范 `docs/director-contract.md` | 完整沉淀 `hello/ready` 有界握手、录制与分镜生命周期、`getAnchor` 选择器/矩形语义锚点、命令分发及单次 `fallback` 优雅降级契约 |
| 可插拔 TTS 与音画对齐 | 实装 `edge-tts`（含 `WordBoundary` 词级时间戳）+ `CosyVoice` / `Fish Speech` / `OpenAI TTS` 适配器（均经异名标准化防撞与回环测试）；每镜收尾最大偏差 `1 ms`，成片容器/音频/视频流相对 `56,336 ms` manifest 最大误差 **`2.7 ms`**（`< 150 ms`），字幕首词对齐最大误差 **`4.9 ms`** |
| 双画幅成片与安全区门禁 | 单条命令产出 `16:9`（`1920×1080`）与 `9:16`（`1080×1920`）`H.264 (yuv420p) + AAC (+faststart)` MP4 及标准 `.ass`；含软阴影最小边距横屏 `451/451/78 px`、竖屏 `161/162/280 px`，135 字符长标识软折行零裁字，横屏 S3/S5/S6 与竖屏 S4 关键数据零遮挡 |
| CLI 健壮性与防旧缓存 | 支持 `check`（`python -S` 缺包无裸堆栈）、`--dry-run`、`--aspect both`、`--retry-scene`、`--no-bgm`；换稿、换页、损坏元数据自愈、容器超限拦截与失败报告覆写全部通过 |
| 盲评记录 | R1（`X=77` vs `Y=72`）→ 择优合成 → R2（`85/100`）→ R2 三项边界收尾修复实测全绿（详见 `docs/review-r1.md`、`docs/synthesis-final.md`、`docs/review-r2.md`、`docs/r2-postfix-verification.md`） |

## 拍板选项（勾选其一）

- [x] 通过：接受合成版并揭盲
- [ ] 返修：意见如下
- [ ] 否决：理由如下

## 意见 / 返修要求

已看过 16:9 / 9:16 两部成片；外挂 .ass 已移出 outputs/，避免播放器自动加载造成双层字幕。
