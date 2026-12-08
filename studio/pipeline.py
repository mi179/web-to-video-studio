"""三阶段流水线编排：TTS → 演播录屏 → 字幕与合成 → 成片门禁。"""

from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import util
from .errors import GateError, StudioError
from .schema import ASPECT_TAGS, Storyboard, load_storyboard, page_fingerprint

ENGINE_VERSION = "1.0.0"


@dataclass
class Options:
    storyboard: str
    aspect: str | None = None  # "16:9" | "9:16" | "both" | None（取剧本）
    dry_run: bool = False
    no_bgm: bool = False
    retry_scenes: set[str] = field(default_factory=set)
    output_dir: Path | None = None
    work_dir: Path | None = None
    sub_engine: str = "rgba"
    verbose: bool = False


def resolve_aspects(sb: Storyboard, arg: str | None) -> list[str]:
    if arg in (None, ""):
        return [sb.aspect]
    if arg == "both":
        return ["16:9", "9:16"]
    if arg not in ASPECT_TAGS:
        raise StudioError(f"不支持的画幅 {arg!r}", hint="可选：16:9 / 9:16 / both")
    return [arg]


def _dirs(sb: Storyboard, o: Options) -> tuple[Path, Path]:
    out = (o.output_dir or Path.cwd() / "outputs").expanduser().resolve()
    work = (o.work_dir or Path.cwd() / ".w2v-work" / sb.meta.output_name).expanduser().resolve()
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    return out, work


# ----------------------------------------------------------------------------
# dry-run
# ----------------------------------------------------------------------------
async def _dry_one(sb: Storyboard, aspect: str, verbose: bool) -> dict[str, Any]:
    from .player import Stage

    st = Stage(sb, aspect, mode="dry", verbose=verbose)
    try:
        await st.open()
        return await st.dry_run()
    finally:
        await st.close()


def run_dry(o: Options) -> int:
    sb = load_storyboard(o.storyboard)
    aspects = resolve_aspects(sb, o.aspect)
    out_dir, _ = _dirs(sb, o)
    util.log(f"{sb.meta.title}  ·  dry-run  ·  画幅 {', '.join(aspects)}  ·  {len(sb.scenes)} 个分镜（不合成语音、不录屏）")
    reports: dict[str, Any] = {}
    total_fail = 0
    for i, asp in enumerate(aspects, start=1):
        util.stage(i, len(aspects), f"{asp} 动作预演")
        rep = asyncio.run(_dry_one(sb, asp, o.verbose))
        reports[ASPECT_TAGS[asp]] = rep
        for r in rep["rows"]:
            tag = {"ok": "✓", "warn": "⚠", "fail": "✗"}[r["status"]]
            if r["status"] != "ok" or o.verbose:
                util.log(f"    {tag} {r['scene']} #{r['index']:<2} {r['target'][:56]:<56} {r['ms']:>5}ms  {r['message']}")
        for f in rep["failures"]:
            util.fail(
                f"scene.id=`{f['scene_id']}` 第 {f['action_index']} 个动作 ({f['action_type']}) 选择器 `{f.get('selector')}`：{f['reason']}"
                + (f"\n      建议：{f['hint']}" if f.get("hint") else "")
            )
        if rep["js_clicks"]:
            util.warn(f"{len(rep['js_clicks'])} 个点击经 allow_js_click 降级为 DOM click()（已记录）")
        (util.ok if not rep["fail"] else util.fail)(
            f"{asp}：{rep['actions']} 个动作 · 失败 {rep['fail']} · 警告 {rep['warn']} · 导演接口 {rep['director']} · {rep['elapsed_s']}s"
        )
        total_fail += rep["fail"]
    util.write_json(out_dir / "dry-run-report.json", {"storyboard": str(sb.source_path), "aspects": reports, "failed": total_fail})
    util.log(f"\n报告：{out_dir / 'dry-run-report.json'}")
    return 1 if total_fail else 0


# ----------------------------------------------------------------------------
# 辅助：ASS 回读，验证字幕起点 vs 词边界
# ----------------------------------------------------------------------------
def _parse_ass_starts(path: Path) -> list[int]:
    out: list[int] = []
    for ln in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"Dialogue:\s*\d+,(\d+):(\d+):(\d+)\.(\d+),", ln)
        if m:
            h, mi, s, cs = (int(x) for x in m.groups())
            out.append(((h * 60 + mi) * 60 + s) * 1000 + cs * 10)
    return out


def alignment_report(placements: list[Any], ass_path: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    """逐条字幕：ASS 回读起点、成片首帧显示时刻与「首词真实发音起点」的偏差。"""
    starts = _parse_ass_starts(ass_path)
    k = 0
    rows = []
    boundary_scenes = {s["id"]: bool(s.get("word_timings")) for s in manifest["scenes"]}
    for pl in placements:
        n = len(pl.segments)
        ass_start = starts[k] if k < len(starts) else None
        k += n
        c = pl.card.cue
        t0 = max(0.0, c.start_ms / 1000.0 - 0.5 / util.FPS)
        frame0 = -(-t0 * util.FPS // 1) / util.FPS  # 首个满足 t ≥ t0 的整帧时刻
        rows.append(
            {
                "cue": c.index, "scene": c.scene_id, "word_start_ms": round(c.word_ms, 1), "cue_start_ms": c.start_ms,
                "ass_start_ms": ass_start, "video_first_frame_ms": round(frame0 * 1000, 1),
                "ass_err_ms": None if ass_start is None else round(ass_start - c.word_ms, 1),
                "video_err_ms": round(frame0 * 1000 - c.word_ms, 1),
                "word_boundary": boundary_scenes.get(c.scene_id, False), "text": c.flat,
            }
        )
    ae = [abs(r["ass_err_ms"]) for r in rows if r["ass_err_ms"] is not None]
    ve = [abs(r["video_err_ms"]) for r in rows]
    return {
        "cues": len(rows), "max_ass_err_ms": max(ae, default=0), "max_video_err_ms": max(ve, default=0),
        "mean_ass_err_ms": round(sum(ae) / len(ae), 2) if ae else 0, "all_word_boundary": all(boundary_scenes.values()), "rows": rows,
    }


# ----------------------------------------------------------------------------
# render
# ----------------------------------------------------------------------------
def run_render(o: Options) -> int:
    from . import composer, subtitles, tts, verify
    from .player import Stage

    t_all = time.monotonic()
    sb = load_storyboard(o.storyboard)
    aspects = resolve_aspects(sb, o.aspect)
    out_dir, work = _dirs(sb, o)
    name = sb.meta.output_name
    # 启动前立即清除旧的成功报告，防止中途失败仍残留上次的 passed: true
    for stale_name in ("render-report.json", "recording-report.json", "timing-manifest.json"):
        (out_dir / stale_name).unlink(missing_ok=True)
    report: dict[str, Any] = {
        "engine": f"w2v {ENGINE_VERSION}", "storyboard": str(sb.source_path), "title": sb.meta.title, "output_name": name,
        "passed": False, "bgm": False, "retry_scenes": sorted(o.retry_scenes), "ffmpeg": util.ffmpeg_version(), "aspects": {},
    }
    rec_report: dict[str, Any] = {"storyboard": str(sb.source_path), "page": page_fingerprint(sb.target_path, sb.target_url), "aspects": {}}
    try:
        util.log(f"{sb.meta.title}  ·  {name}  ·  画幅 {', '.join(aspects)}  ·  BGM {'关' if o.no_bgm or not sb.bgm.resolved_path else '开'}")
        total_steps = 3 + len(aspects)

        # ---- 1) TTS -------------------------------------------------------------
        util.stage(1, total_steps, f"语音合成 ({sb.tts.provider} / {sb.tts.voice})")
        audios = tts.synthesize_all(sb, work, retry_scenes=o.retry_scenes, log=util.info)
        manifest = tts.build_manifest(sb, audios)
        util.write_json(work / "timing-manifest.json", manifest)
        util.ok(
            f"总时长 {manifest['total_duration_ms'] / 1000:.2f}s · {manifest['scene_count']} 镜 · "
            f"词边界 {'全部可用' if all(s['word_timings'] for s in manifest['scenes']) else '部分缺失（回退权重估计）'}"
        )

        # ---- 2) 人声轨 ----------------------------------------------------------
        util.stage(2, total_steps, "人声轨：补齐静音 → 拼接 → 响度归一化")
        voice = composer.build_voice_track(manifest, work)
        util.ok(f"输入 {voice['measured_input_lufs']:.1f} LUFS → 目标 {voice['target_lufs']} LUFS  ({'缓存' if voice.get('cached') else '新生成'})")
        bgm_cfg: dict[str, Any] | None = None
        if sb.bgm.resolved_path and not o.no_bgm:
            bgm_cfg = {"path": str(sb.bgm.resolved_path), "volume_db": sb.bgm.volume_db, "duck_db": sb.bgm.duck_db}

        # ---- 3) 每个画幅：录屏 → 字幕 → 合成 → 门禁 ---------------------------------
        report.update({
            "total_duration_ms": manifest["total_duration_ms"], "bgm": bool(bgm_cfg),
            "tts": {"provider": sb.tts.provider, "voice": sb.tts.voice, "scenes": [
                {"id": s["id"], "cached": s["cached"], "speech_ms": s["speech_ms"], "audio_sha256": s["audio_sha256"], "word_timings": s["word_timings"]}
                for s in manifest["scenes"]]},
            "voice": {k: v for k, v in voice.items() if k != "path"},
        })
        manifest_out = {**manifest, "subtitles": {}}
        gate_problems: list[str] = []
        for n, asp in enumerate(aspects, start=3):
            tag = ASPECT_TAGS[asp]
            util.stage(n, total_steps, f"{asp} 演播录屏 + 字幕合成")
            rec_mp4 = work / f"rec-{tag}.mp4"
            stage_obj = Stage(sb, asp, mode="record", verbose=o.verbose)

            async def go() -> dict[str, Any]:
                try:
                    await stage_obj.open()
                    return await stage_obj.record(manifest, rec_mp4)
                finally:
                    await stage_obj.close()

            rep = asyncio.run(go())
            spots = [{**s, "window_ms": [s["t0_ms"], s["t1_ms"]]} for s in rep["spotlights"]]
            rep["spotlights"] = spots
            rec_report["aspects"][tag] = rep
            util.ok(
                f"录屏完成：最大收尾偏差 {rep['max_end_drift_ms']}ms · 聚光 {len(spots)} 次 · 零点领先 {rep['zero_mark']['lead_in_ms']}ms · "
                f"导演接口 {rep['director']['state']}"
            )
            for w in rep["warnings"]:
                util.warn(w)

            style = subtitles.make_style(sb.subtitle, asp)
            cues = subtitles.build_aspect_cues(sb, manifest, asp)
            cards = subtitles.render_cards(cues, style, work / f"cards-{tag}")
            placements = subtitles.plan_placements(cards, spots, style)
            _, _, fam = subtitles.find_font()
            if o.sub_engine == "none":
                # 纯净无硬字幕画面：把 .ass 放在 MP4 同目录同名，方便播放器自动挂载软字幕或拖入剪辑软件
                ass_path = out_dir / f"{name}-{tag}.ass"
            else:
                # 画面已烧录圆角硬字幕：把备份 .ass 写入 work_dir/ass/（完全移出 output_dir 及其任何子目录，
                # 因为 IINA/mpv 默认会自动递归搜索同目录及 sub/subs/subtitles/ 子目录下的同名 .ass 造成双重字幕叠影！）
                (out_dir / f"{name}-{tag}.ass").unlink(missing_ok=True)
                (out_dir / "subtitles" / f"{name}-{tag}.ass").unlink(missing_ok=True)
                ass_path = work / "ass" / f"{name}-{tag}.ass"
            subtitles.write_ass(ass_path, placements, style, fam, sb.meta.title)
            moved = sum(1 for p in placements if any(s.moved for s in p.segments))
            mode_tip = "纯净画面 + 外挂 ASS（未烧录硬字幕）" if o.sub_engine == "none" else f"已烧录圆角硬字幕（备份 ASS 存于 {ass_path}）"
            util.ok(f"字幕 {len(cues)} 条（{mode_tip}；避让聚光 {moved} 条，软折行 {sum(c.wrapped for c in cards)} 条）")

            mp4 = out_dir / f"{name}-{tag}.mp4"
            comp = composer.compose(
                rec_video=rec_mp4, manifest=manifest, voice_wav=Path(voice["path"]), placements=placements, style=style, bgm=bgm_cfg,
                out_mp4=mp4, work_dir=work, sub_engine=o.sub_engine, ass_path=ass_path,
            )
            util.ok(f"成片 {mp4.name}")
            gate = verify.verify_output(
                mp4, expected_ms=manifest["total_duration_ms"], width=style.width, height=style.height, bgm=bool(bgm_cfg),
                last_pad_ms=int(manifest["scenes"][-1]["pad_after_ms"]),
                placements=None if o.sub_engine == "none" else placements,
                style=None if o.sub_engine == "none" else style,
                raise_on_fail=False,
            )
            for c in gate["checks"]:
                (util.ok if c["ok"] else util.fail)(f"门禁 {c['name']}: {c['detail'][:150]}")
            if not gate["passed"]:
                gate_problems += [f"{asp} {c['name']}: {c['detail']}" for c in gate["checks"] if not c["ok"]]
            align = alignment_report(placements, ass_path, manifest)
            report["aspects"][tag] = {
                "aspect": asp, "mp4": str(mp4), "ass": str(ass_path), "compose": comp, "verify": gate, "alignment": align,
                "recording": {k: rep[k] for k in ("zero_mark", "scenes", "max_end_drift_ms", "warnings", "frames")},
                "subtitle_layout": {
                    "cues": len(cues), "moved_for_spotlight": moved, "soft_wrapped": sum(c.wrapped for c in cards),
                    "font_px": style.font_px, "safe": {"x": style.safe_x, "bottom": style.safe_bottom},
                },
            }
            manifest_out["subtitles"][tag] = [
                {"index": p.card.cue.index, "scene": p.card.cue.scene_id, "start_ms": p.card.cue.start_ms, "end_ms": p.card.cue.end_ms,
                 "word_start_ms": round(p.card.cue.word_ms, 1), "text": p.card.cue.flat,
                 "y": [{"t0_ms": s.start_ms, "t1_ms": s.end_ms, "y": s.y} for s in p.segments]}
                for p in placements
            ]
            util.ok(f"字幕起点 vs 首词真值：ASS 最大 {align['max_ass_err_ms']}ms，成片首帧最大 {align['max_video_err_ms']}ms")

        util.write_json(out_dir / "timing-manifest.json", manifest_out)
        util.write_json(out_dir / "recording-report.json", rec_report)
        report["passed"] = not gate_problems
        report["elapsed_s"] = round(time.monotonic() - t_all, 1)
        util.write_json(out_dir / "render-report.json", report)
        util.log("")
        if gate_problems:
            raise GateError("成片门禁未通过", hint=f"详见 {out_dir / 'render-report.json'}", problems=gate_problems)
        util.ok(f"全部完成 · {report['elapsed_s']}s · 输出目录 {out_dir}")
        return 0
    except Exception as exc:
        report["passed"] = False
        report["error"] = {"type": type(exc).__name__, "message": str(exc)}
        report["elapsed_s"] = round(time.monotonic() - t_all, 1)
        rec_report["failed"] = True
        rec_report["error"] = str(exc)
        util.write_json(out_dir / "recording-report.json", rec_report)
        util.write_json(out_dir / "render-report.json", report)
        raise
