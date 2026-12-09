"""阶段 3b：FFmpeg 音画对齐成片。

* 人声：各镜语音按 ``duration_ms`` 补齐静音后拼接成 **完整总长** 的人声轨，两遍 loudnorm 归一化到
  约 -17 LUFS（线性模式，保持动态），整片只做一次，多画幅共享；
* BGM：以补齐后的人声做侧链压缩（口播压低、句间回升），末镜呼吸停顿内 BGM 连续不断，并按停顿长度平滑淡出；
  ``--no-bgm`` 时停顿为纯静音；
* 字幕：``rgba``（默认）= 预渲染 PNG 卡片 + ``overlay`` 精确压制，聚光窗口内用 y 表达式平滑避让；
  ``ass`` = 仅当 ffmpeg 带 libass 且显式要求时使用；
* 输出 H.264 (yuv420p) + AAC 192k 48kHz 立体声 + faststart。
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from . import util
from .errors import ComposeError, StudioError
from .subtitles import Placement, SubStyle, y_expression
from .util import FPS

VOICE_LUFS = -17.0
VOICE_TP = -1.5


def _fnum(x: float) -> str:
    return f"{x:.3f}".rstrip("0").rstrip(".") or "0"


def _sidechain_ratio(duck_db: float) -> float:
    """期望压低分贝数（如 -10dB）→ sidechaincompress 压缩比。"""
    return max(2.0, min(18.0, round(1.5 + abs(duck_db) * 0.65, 2)))


# ----------------------------------------------------------------------------
# 人声轨
# ----------------------------------------------------------------------------
def build_voice_track(manifest: dict[str, Any], work_dir: Path, log: Any = None) -> dict[str, Any]:
    """拼接补齐 + 两遍 loudnorm。返回 {path, measured, total_ms}。同样输入命中缓存。"""
    scenes = manifest["scenes"]
    total_ms = int(manifest["total_duration_ms"])
    out = work_dir / "voice-norm.wav"
    side = work_dir / "voice-norm.json"
    key = util.sha1([s["audio_sha256"] for s in scenes], [s["duration_ms"] for s in scenes], VOICE_LUFS, VOICE_TP, "v2", length=20)
    if out.is_file() and side.is_file():
        try:
            meta = json.loads(side.read_text(encoding="utf-8"))
            if meta.get("key") == key and abs(util.probe_duration_ms(out) - total_ms) <= 20:
                return {**meta, "path": str(out), "cached": True}
        except (OSError, ValueError, StudioError):
            pass
    inputs: list[str] = []
    parts: list[str] = []
    labels = ""
    for i, s in enumerate(scenes):
        inputs += ["-i", s["audio_path"]]
        d = int(s["duration_ms"]) / 1000.0
        parts.append(
            f"[{i}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,apad=whole_dur={d:.3f},"
            f"atrim=0:{d:.3f},asetpts=PTS-STARTPTS[a{i}]"
        )
        labels += f"[a{i}]"
    parts.append(f"{labels}concat=n={len(scenes)}:v=0:a=1[cat]")
    ff = util.find_bin("ffmpeg")
    ln = f"loudnorm=I={VOICE_LUFS}:TP={VOICE_TP}:LRA=11"
    p1 = util.run(
        [ff, "-hide_banner", "-nostats", *inputs, "-filter_complex", ";".join(parts + [f"[cat]{ln}:print_format=json[o]"]), "-map", "[o]", "-f", "null", "-"],
        what="人声响度测量", timeout=300,
    )
    m = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", p1.stderr, flags=re.S)
    if not m:
        raise ComposeError("无法解析 loudnorm 测量结果", hint="确认 ffmpeg 含 loudnorm 滤镜")
    meas = json.loads(m[-1])
    ln2 = (
        f"{ln}:measured_I={meas['input_i']}:measured_TP={meas['input_tp']}:measured_LRA={meas['input_lra']}:"
        f"measured_thresh={meas['input_thresh']}:offset={meas['target_offset']}:linear=true"
    )
    tmp = work_dir / "voice-norm.tmp.wav"
    util.run(
        [ff, "-y", "-hide_banner", "-v", "error", *inputs, "-filter_complex",
         ";".join(parts + [f"[cat]{ln2},aresample=48000[o]"]),
         "-map", "[o]", "-c:a", "pcm_s16le", tmp],  # 逐镜已补齐，拼接后长度即总长；这里不再叠加 apad/-t（它们会让末尾少 64ms）
        what="人声响度归一化", timeout=300,
    )
    got = util.probe_duration_ms(tmp)
    if abs(got - total_ms) > 20:
        raise ComposeError(f"人声轨长度 {got}ms 与总时长 {total_ms}ms 不符（>20ms）", hint="检查各镜音频是否可解码；删除工作目录里的 voice-norm.* 后重试")
    tmp.replace(out)
    meta = {"key": key, "target_lufs": VOICE_LUFS, "measured_input_lufs": float(meas["input_i"]), "measured_input_tp": float(meas["input_tp"]), "total_ms": util.probe_duration_ms(out)}
    util.write_json(side, meta)
    return {**meta, "path": str(out), "cached": False}


# ----------------------------------------------------------------------------
# 成片
# ----------------------------------------------------------------------------
def compose(
    *,
    rec_video: Path,
    manifest: dict[str, Any],
    voice_wav: Path,
    placements: list[Placement],
    style: SubStyle,
    bgm: dict[str, Any] | None,
    out_mp4: Path,
    work_dir: Path,
    sub_engine: str = "rgba",
    ass_path: Path | None = None,
) -> dict[str, Any]:
    total_ms = int(manifest["total_duration_ms"])
    T = total_ms / 1000.0
    W, H = style.width, style.height
    tag = style.aspect.replace(":", "x")
    inputs: list[str] = ["-i", str(rec_video), "-i", str(voice_wav)]
    n_in = 2
    bgm_idx = None
    if bgm and bgm.get("path"):
        inputs += ["-stream_loop", "-1", "-i", str(bgm["path"])]
        bgm_idx = n_in
        n_in += 1
    has_limiter = "alimiter" in util.ffmpeg_filters()

    f: list[str] = []
    f.append(f"[0:v]fps={FPS},scale={W}:{H}:flags=bicubic,setsar=1,format=yuv420p,tpad=stop_mode=clone:stop_duration=2[v0]")
    cur = "v0"
    if sub_engine == "none":
        pass
    elif sub_engine == "ass":
        assert ass_path is not None
        esc = str(ass_path).replace("\\", "/").replace(":", r"\:").replace("'", r"\'")
        f.append(f"[{cur}]ass='{esc}'[vsub]")
        cur = "vsub"
    else:
        for i, pl in enumerate(placements):
            inputs += ["-i", str(pl.card.png)]
            idx = n_in
            n_in += 1
            c = pl.card.cue
            t0 = max(0.0, c.start_ms / 1000.0 - 0.5 / FPS)  # 取最近的整帧，起点误差 ≤ 半帧
            t1 = max(t0 + 0.1, c.end_ms / 1000.0 - 0.5 / FPS)
            y = y_expression(pl)
            ev = ":eval=frame" if "t-" in y else ""
            nxt = f"vs{i}"
            f.append(
                f"[{cur}][{idx}:v]overlay=x={pl.x}:y='{y}'{ev}:enable='between(t,{_fnum(t0)},{_fnum(t1)})':format=auto[{nxt}]"
            )
            cur = nxt
    f.append(f"[{cur}]trim=duration={_fnum(T)},setpts=PTS-STARTPTS[vout]")

    # ---- 音频：人声(已补齐至总长) → 侧链闪避 BGM → 片尾淡出 ------------------------
    lim = ",alimiter=limit=0.95" if has_limiter else ""
    f.append(f"[1:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,apad=whole_dur={_fnum(T)},atrim=0:{_fnum(T)},asetpts=PTS-STARTPTS[voice]")
    fade_d = 0.0
    if bgm_idx is not None:
        last_pad = int(manifest["scenes"][-1]["pad_after_ms"]) / 1000.0
        fade_d = min(2.5, max(0.9, last_pad + 0.5), T * 0.4)
        f.append("[voice]asplit=2[v_mix][v_sc]")
        f.append(
            f"[{bgm_idx}:a]aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,atrim=0:{_fnum(T)},asetpts=PTS-STARTPTS,"
            f"volume={float(bgm.get('volume_db', -20.0)):.2f}dB,afade=t=in:st=0:d=0.35,afade=t=out:st={_fnum(T - fade_d)}:d={_fnum(fade_d)}[bgm_base]"
        )
        f.append(
            f"[bgm_base][v_sc]sidechaincompress=threshold=0.015:ratio={_sidechain_ratio(float(bgm.get('duck_db', -10.0))):.2f}:"
            f"attack=30:release=340:level_sc=1.2:makeup=1[bgm_duck]"
        )
        f.append(f"[v_mix][bgm_duck]amix=inputs=2:duration=first:dropout_transition=0:normalize=0{lim},atrim=0:{_fnum(T)},asetpts=PTS-STARTPTS[aout]")
    else:
        f.append(f"[voice]{lim.lstrip(',') + ',' if lim else ''}atrim=0:{_fnum(T)},asetpts=PTS-STARTPTS[aout]")

    graph = ";".join(f)
    script = work_dir / f"filter-{tag}.txt"
    script.write_text(";\n".join(f) + "\n", encoding="utf-8")  # 仅留档便于排查；命令行内联传图
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    tmp_mp4 = out_mp4.with_name(out_mp4.stem + ".part.mp4")
    cmd = [
        util.find_bin("ffmpeg"), "-y", "-hide_banner", "-v", "error", *inputs, "-filter_complex", graph,
        "-map", "[vout]", "-map", "[aout]", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
        "-profile:v", "high", "-r", str(FPS), "-g", str(FPS * 2), "-colorspace", "bt709", "-color_primaries", "bt709",
        "-color_trc", "bt709", "-color_range", "tv", "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-t", _fnum(T), "-movflags", "+faststart", str(tmp_mp4),
    ]
    try:
        util.run(cmd, what=f"{style.aspect} 成片合成", timeout=1800)
    except StudioError as exc:
        raise ComposeError(exc.message, hint=f"可复查滤镜脚本：{script}") from None
    tmp_mp4.replace(out_mp4)
    return {"output": str(out_mp4), "sub_engine": sub_engine, "filter_script": str(script), "bgm_fade_out_s": round(fade_d, 3), "bgm": bgm_idx is not None}
