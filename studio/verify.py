"""成片门禁 ``verify_output``：渲染结束自动运行，任何一项失败都以非零码退出。

检查项（全部只读成片 / 字幕卡片，不依赖渲染过程的内部状态）：

1. ``faststart``：顶层 box 顺序 moov 在 mdat 之前；
2. 编码：视频 h264 + yuv420p，音频 aac，分辨率与目标画幅一致，帧率≈30；
3. 时长：视频流 / 音频流 / 容器与 manifest 总时长互差 < 150ms；
4. 非静音：整体 mean_volume 高于 -45dB，并报告 ebur128 综合响度与真峰值；
5. 片尾 BGM：开启 BGM 时，末镜呼吸停顿内仍有 BGM 且结尾已淡出；``--no-bgm`` 时停顿为静音；
6. 无整屏闪烁：64×36 灰度、10fps 抽样，出现“单帧突变又恢复”或整屏纯白/纯黑帧即判失败；
7. 字幕零溢出：重新读取每张 PNG 的 alpha≥8 可见包围盒，叠加到成片坐标后必须落在安全边距内；
8. 字幕避让：任何字幕与聚光矩形的间距 < avoid_gap 且无法避让，判失败。
"""

from __future__ import annotations

import re
import struct
from pathlib import Path
from typing import Any

from . import util
from .errors import GateError, StudioError

TOL_MS = 150


# ----------------------------------------------------------------------------
# MP4 顶层 box
# ----------------------------------------------------------------------------
def top_level_boxes(path: Path) -> list[tuple[str, int, int]]:
    """返回 [(类型, 偏移, 大小)]：只读 8/16 字节头，跳过载荷。"""
    out: list[tuple[str, int, int]] = []
    size_total = path.stat().st_size
    with open(path, "rb") as f:
        pos = 0
        while pos + 8 <= size_total:
            f.seek(pos)
            hdr = f.read(16)
            size, typ = struct.unpack(">I4s", hdr[:8])
            if size == 1:
                size = struct.unpack(">Q", hdr[8:16])[0]
            elif size == 0:
                size = size_total - pos
            if size < 8:
                break
            out.append((typ.decode("latin1"), pos, size))
            pos += size
    return out


def _ratio(s: str) -> float:
    try:
        a, b = s.split("/")
        return float(a) / float(b) if float(b) else 0.0
    except (ValueError, ZeroDivisionError):
        return 0.0


# ----------------------------------------------------------------------------
# 音频 / 视频度量
# ----------------------------------------------------------------------------
def _volume(path: Path, ss: float | None = None, t: float | None = None) -> dict[str, float | None]:
    cmd: list[Any] = [util.find_bin("ffmpeg"), "-hide_banner", "-nostats"]
    if ss is not None:
        cmd += ["-ss", f"{max(ss, 0):.3f}"]
    if t is not None:
        cmd += ["-t", f"{t:.3f}"]
    cmd += ["-i", path, "-vn", "-af", "volumedetect", "-f", "null", "-"]
    err = util.run(cmd, what="音量检测", timeout=300).stderr
    mean = re.findall(r"mean_volume:\s*(-?[\d.]+|-inf) dB", err)
    peak = re.findall(r"max_volume:\s*(-?[\d.]+|-inf) dB", err)

    def f(v: list[str]) -> float | None:
        if not v or v[-1] == "-inf":
            return None
        return float(v[-1])

    return {"mean_db": f(mean), "max_db": f(peak)}


def loudness(path: Path) -> dict[str, float | None]:
    cmd = [util.find_bin("ffmpeg"), "-hide_banner", "-nostats", "-i", path, "-vn", "-af", "ebur128=peak=true", "-f", "null", "-"]
    err = util.run(cmd, what="响度测量", timeout=300).stderr
    tail = err[err.rfind("Summary:"):] if "Summary:" in err else err
    i = re.search(r"I:\s*(-?[\d.]+)\s*LUFS", tail)
    lra = re.search(r"LRA:\s*(-?[\d.]+)\s*LU", tail)
    pk = re.search(r"Peak:\s*(-?[\d.]+)\s*dBFS", tail)
    return {
        "integrated_lufs": float(i.group(1)) if i else None,
        "lra": float(lra.group(1)) if lra else None,
        "true_peak_dbfs": float(pk.group(1)) if pk else None,
    }


def window_loudness(path: Path, ss: float, t: float) -> float | None:
    return _volume(path, ss, t)["mean_db"]


def luma_series(path: Path, fps: int = 10, w: int = 64, h: int = 36) -> list[float]:
    """整片按 fps 抽样、缩成 w×h 灰度，返回每帧平均亮度(0-255)。"""
    cmd = [
        util.find_bin("ffmpeg"), "-v", "error", "-i", str(path), "-an", "-vf", f"fps={fps},scale={w}:{h}:flags=area,format=gray",
        "-f", "rawvideo", "-",
    ]
    import subprocess

    proc = subprocess.run(cmd, capture_output=True, timeout=600)
    if proc.returncode != 0:
        raise StudioError("抽帧检测失败：" + proc.stderr.decode("utf-8", "ignore")[-200:])
    buf = proc.stdout
    n = w * h
    return [sum(buf[i:i + n]) / n for i in range(0, len(buf) - n + 1, n)]


def flash_events(series: list[float], fps: int = 10) -> list[dict[str, Any]]:
    """“单帧（或两帧）亮度突变后又恢复”或整屏纯白/纯黑帧。"""
    ev: list[dict[str, Any]] = []
    n = len(series)
    for i in range(1, n - 1):
        a, b, c = series[i - 1], series[i], series[i + 1]
        if abs(b - a) > 55 and abs(b - c) > 55 and abs(a - c) < 25:
            ev.append({"t_s": round(i / fps, 2), "kind": "单帧亮度突变", "luma": [round(a), round(b), round(c)]})
    for i, v in enumerate(series):
        if (v > 250 or v < 3) and 0 < i < n - 1:
            ev.append({"t_s": round(i / fps, 2), "kind": "整屏纯白/纯黑", "luma": [round(v)]})
    return ev


# ----------------------------------------------------------------------------
# 字幕几何
# ----------------------------------------------------------------------------
def card_visible_bbox(png: Path) -> tuple[int, int, int, int]:
    util.require_pkg("PIL", "pillow")
    from PIL import Image

    im = Image.open(png).convert("RGBA")
    a = im.getchannel("A").point(lambda v: 255 if v >= 8 else 0)
    bb = a.getbbox()
    if bb is None:
        raise StudioError(f"字幕卡片 {png.name} 没有可见像素")
    return bb


def subtitle_geometry(placements: list[Any], style: Any) -> dict[str, Any]:
    """用 PNG 实测的可见包围盒检查每个 cue 在其所有纵向位置上都不越过安全边距。"""
    worst_left = worst_right = worst_bottom = 10**9
    worst_top = 10**9
    bad: list[dict[str, Any]] = []
    gap_bad: list[dict[str, Any]] = []
    min_gap_to_spot = 10**9
    for pl in placements:
        x0, y0, x1, y1 = card_visible_bbox(pl.card.png)
        for seg in pl.segments:
            left = pl.x + x0
            right = style.width - (pl.x + x1)
            top = seg.y + y0
            bottom = style.height - (seg.y + y1)
            worst_left, worst_right = min(worst_left, left), min(worst_right, right)
            worst_bottom, worst_top = min(worst_bottom, bottom), min(worst_top, top)
            probs = []
            if left < style.safe_x:
                probs.append(f"左边距 {left}px < {style.safe_x}")
            if right < style.safe_x:
                probs.append(f"右边距 {right}px < {style.safe_x}")
            if bottom < style.safe_bottom:
                probs.append(f"下边距 {bottom}px < {style.safe_bottom}")
            if top < 0:
                probs.append(f"上沿越界 {top}px")
            if probs:
                bad.append({"cue": pl.card.cue.index, "t0_ms": seg.start_ms, "problems": probs})
    for pl in placements:
        for u in pl.unresolved:
            gap_bad.append(u)
    return {
        "min_margin_left": worst_left, "min_margin_right": worst_right, "min_margin_bottom": worst_bottom, "min_margin_top": worst_top,
        "required": {"x": style.safe_x, "bottom": style.safe_bottom}, "overflow": bad, "unresolved_overlaps": gap_bad,
    }


# ----------------------------------------------------------------------------
# 总门禁
# ----------------------------------------------------------------------------
def verify_output(
    mp4: Path,
    *,
    expected_ms: int,
    width: int,
    height: int,
    bgm: bool,
    last_pad_ms: int,
    placements: list[Any] | None = None,
    style: Any = None,
    raise_on_fail: bool = True,
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, data: Any = None) -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail, **({"data": data} if data is not None else {})})

    if not mp4.is_file():
        raise GateError(f"成片不存在：{mp4}")
    boxes = top_level_boxes(mp4)
    order = [b[0] for b in boxes]
    moov = order.index("moov") if "moov" in order else -1
    mdat = order.index("mdat") if "mdat" in order else -1
    add("faststart", 0 <= moov < mdat, f"顶层 box 顺序 {order}")

    info = util.probe_json(mp4)
    v = next((s for s in info["streams"] if s.get("codec_type") == "video"), None)
    a = next((s for s in info["streams"] if s.get("codec_type") == "audio"), None)
    add("video-codec", bool(v) and v["codec_name"] == "h264" and v.get("pix_fmt") == "yuv420p", f"{v and v.get('codec_name')}/{v and v.get('pix_fmt')}")
    add("audio-codec", bool(a) and a["codec_name"] == "aac", f"{a and a.get('codec_name')} {a and a.get('sample_rate')}Hz {a and a.get('channels')}ch")
    add("resolution", bool(v) and (v["width"], v["height"]) == (width, height), f"{v and v['width']}x{v and v['height']} (期望 {width}x{height})")
    fps = _ratio(v.get("avg_frame_rate", "0/1")) if v else 0.0
    add("frame-rate", abs(fps - util.FPS) < 0.5, f"{fps:.2f}fps")

    def sdur(s: dict[str, Any] | None) -> float:
        try:
            return float(s["duration"]) * 1000 if s and s.get("duration") else 0.0
        except (KeyError, TypeError, ValueError):
            return 0.0

    def sstart(s: dict[str, Any] | None) -> float:
        try:
            return max(0.0, float(s.get("start_time", 0.0)) * 1000) if s else 0.0
        except (TypeError, ValueError):
            return 0.0

    dv, da = sdur(v), sdur(a)
    sv, sa = sstart(v), sstart(a)
    fmt = float(info["format"]["duration"]) * 1000
    spread = max(
        abs(dv - da),
        abs(dv - expected_ms),
        abs(da - expected_ms),
        abs(fmt - expected_ms),
        abs(fmt - dv),
        abs(fmt - da),
        sv,
        sa,
    )
    add("duration", spread < TOL_MS, f"视频 {dv:.0f}ms(start {sv:.0f}ms) / 音频 {da:.0f}ms(start {sa:.0f}ms) / 容器 {fmt:.0f}ms / 期望 {expected_ms}ms（最大偏差 {spread:.0f}ms，阈值 {TOL_MS}ms）",
        {"video_ms": round(dv), "audio_ms": round(da), "video_start_ms": round(sv), "audio_start_ms": round(sa), "container_ms": round(fmt), "expected_ms": expected_ms})

    whole = _volume(mp4)
    ld = loudness(mp4)
    add("non-silent", whole["mean_db"] is not None and whole["mean_db"] > -45, f"mean {whole['mean_db']} dB / max {whole['max_db']} dB")
    lufs = ld["integrated_lufs"]
    add("loudness", lufs is not None and -21.0 <= lufs <= -13.0, f"综合响度 {lufs} LUFS，真峰值 {ld['true_peak_dbfs']} dBFS（目标约 -16~-18）", ld)

    # 片尾 BGM / 静音
    pad_s = max(last_pad_ms, 0) / 1000.0
    T = expected_ms / 1000.0
    if pad_s >= 0.8:
        head = window_loudness(mp4, T - pad_s + 0.05, min(0.6, pad_s * 0.4))
        last = window_loudness(mp4, T - 0.18, 0.18)
        if bgm:
            ok_t = head is not None and head > -50 and (last is None or head - last >= 6)
            add("tail-bgm", ok_t, f"末镜停顿 {pad_s:.2f}s：起始段 {head} dB → 末 0.18s {last} dB（BGM 持续并已淡出）", {"head_db": head, "last_db": last})
        else:
            add("tail-silence", head is None or head < -60, f"--no-bgm：末镜停顿起始段 {head} dB（应为静音）", {"head_db": head})
    else:
        add("tail-bgm", True, f"末镜停顿仅 {pad_s:.2f}s，跳过尾部 BGM 检查")

    series = luma_series(mp4)
    ev = flash_events(series)
    add("no-flash", not ev, "未发现整屏闪烁" if not ev else f"发现 {len(ev)} 处：{ev[:3]}", ev[:10])

    geo = None
    if placements is not None and style is not None:
        geo = subtitle_geometry(placements, style)
        add(
            "subtitle-safe-margin", not geo["overflow"],
            f"可见（alpha≥8）边距 左 {geo['min_margin_left']} / 右 {geo['min_margin_right']} / 下 {geo['min_margin_bottom']}px，"
            f"要求 x≥{style.safe_x}、bottom≥{style.safe_bottom}；溢出 {len(geo['overflow'])} 处",
            geo,
        )
        add("subtitle-avoid-spotlight", not geo["unresolved_overlaps"], f"无法避让的字幕/聚光重叠 {len(geo['unresolved_overlaps'])} 处")

    failed = [c for c in checks if not c["ok"]]
    report = {"passed": not failed, "file": str(mp4), "checks": checks, "failed": [c["name"] for c in failed]}
    if failed and raise_on_fail:
        raise GateError(
            f"成片门禁未通过：{mp4.name}",
            hint="逐项详情见 render-report.json → verify",
            problems=[f"{c['name']}: {c['detail']}" for c in failed],
        )
    return report
