"""阶段 1：可插拔 TTS 适配器 + 逐镜合成 + 毫秒级 timing-manifest.json。

* 适配器只负责把文案写成 **原始文件**（``<id>.raw.<ext>``），可选返回词级时间戳；
* 引擎统一用 FFmpeg 转成 48kHz 单声道 PCM（``<id>.norm.wav``），探测通过后再原子提交为
  ``<id>.wav`` 并写入元数据——原始下载文件与标准化输出永远是不同文件名（杜绝 ``same as Input #0``）；
* 缓存同时校验「参数 + 文案指纹」与「落盘音频 SHA-256 / 时长」，任何一项不符自动重生成；
* edge-tts 的 WordBoundary 原样保存，供字幕按真实词起点对齐。

仅依赖标准库；``edge_tts`` 在真正合成时才延迟导入。
"""

from __future__ import annotations

import abc
import asyncio
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
import wave
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import util
from .errors import StudioError, TTSError
from .schema import SceneSpec, Storyboard, TTSConfig

MANIFEST_SCHEMA = "w2v.timing-manifest/1"
CACHE_REVISION = "norm-v2"  # 标准化流程变化时递增，自动淘汰旧缓存


@dataclass
class WordTiming:
    text: str
    start_ms: float
    end_ms: float


# ----------------------------------------------------------------------------
# 适配器
# ----------------------------------------------------------------------------
class TTSAdapter(abc.ABC):
    """一句话合成一个原始音频文件（任意 ffmpeg 可解码格式）。"""

    name = "base"
    raw_ext = "mp3"  # 适配器原始输出后缀

    def __init__(self, config: TTSConfig):
        self.config = config

    @abc.abstractmethod
    def synthesize(self, text: str, raw_path: Path) -> list[WordTiming] | None:
        """把 text 合成到 raw_path；有词级时间戳则返回，否则返回 None。"""

    def check(self) -> list[str]:
        """配置缺失/问题清单（空 = 可用），由 `w2v.py check` 展示。"""
        return []

    def cache_signature(self) -> dict[str, Any]:
        c = self.config
        sig: dict[str, Any] = {
            "provider": c.provider, "voice": c.voice, "rate": c.rate, "volume": c.volume, "pitch": c.pitch,
            "extra": c.extra,
        }
        sig.update(self.env_signature())
        return sig

    def env_signature(self) -> dict[str, Any]:
        """会改变音色/语速的环境变量（端点、模型、音色）也要进缓存键。"""
        return {}


def parse_rate_percent(rate: Any, default: float = 0.0) -> float:
    """'+14%' → 0.14；'-10%' → -0.10。"""
    m = re.match(r"^\s*([+-]?\d+(?:\.\d+)?)\s*%\s*$", str(rate or ""))
    return float(m.group(1)) / 100.0 if m else default


def speed_from_rate(rate: Any) -> float:
    return max(0.25, min(4.0, round(1.0 + parse_rate_percent(rate), 3)))


def _http_post(url: str, *, body: bytes, headers: dict[str, str], timeout: float = 120, label: str = "TTS") -> tuple[bytes, str]:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            ctype = resp.headers.get("Content-Type", "")
    except urllib.error.HTTPError as exc:
        detail = exc.read()[:200].decode("utf-8", "ignore")
        raise TTSError(f"{label} 服务返回 HTTP {exc.code}：{detail}", hint=f"检查端点/密钥/模型配置：{url}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TTSError(f"无法连接 {label} 服务 {url}：{exc}", hint=f"确认 {label} 服务已启动且端点环境变量配置正确") from exc
    if not data:
        raise TTSError(f"{label} 接口返回空响应体", hint=f"检查 {label} 服务日志与请求参数")
    return data, ctype


class EdgeTTSAdapter(TTSAdapter):
    """微软 Edge 在线神经语音（免费，无需密钥），带网络重试与词级时间戳。"""

    name = "edge-tts"
    raw_ext = "mp3"
    retries = 4

    def check(self) -> list[str]:
        found, _ = util.pkg_status("edge_tts", "edge-tts")
        return [] if found else [f"缺少 Python 包 edge-tts：{util.VENV_PY} -m pip install edge-tts"]

    async def _once(self, text: str, raw_path: Path) -> list[WordTiming] | None:
        import edge_tts  # 延迟导入

        c = self.config
        comm = edge_tts.Communicate(text, c.voice, rate=c.rate, volume=c.volume, pitch=c.pitch, boundary="WordBoundary")
        words: list[WordTiming] = []
        part = raw_path.with_name(raw_path.name + ".part")
        part.parent.mkdir(parents=True, exist_ok=True)
        size = 0
        with open(part, "wb") as f:
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    f.write(chunk["data"])
                    size += len(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    st = chunk["offset"] / 10000.0  # 100ns → ms
                    words.append(WordTiming(str(chunk["text"]), st, st + chunk["duration"] / 10000.0))
        if size < 800:
            part.unlink(missing_ok=True)
            raise TTSError(f"edge-tts 返回了空音频（voice={c.voice}）")
        os.replace(part, raw_path)
        return words or None

    def synthesize(self, text: str, raw_path: Path) -> list[WordTiming] | None:
        util.require_pkg("edge_tts", "edge-tts")
        last: Exception | None = None
        for attempt in range(1, self.retries + 1):
            try:
                return asyncio.run(self._once(text, raw_path))
            except Exception as exc:  # noqa: BLE001  网络抖动 / 限流：退避重试
                last = exc
                if attempt < self.retries:
                    time.sleep(1.2 * attempt)
        raise TTSError(
            f"edge-tts 合成失败（已重试 {self.retries} 次）：{last}",
            hint="检查网络能否访问微软语音服务、代理设置，或 `tts.voice` 是否有效；离线时改用其它适配器",
        ) from last


class CosyVoiceAdapter(TTSAdapter):
    """CosyVoice HTTP 服务。

    环境变量：COSYVOICE_API_URL（默认 http://127.0.0.1:50000/inference_sft）、COSYVOICE_API_KEY、
    COSYVOICE_SPEAKER（缺省取 tts.voice）、COSYVOICE_SAMPLE_RATE（服务端返回裸 PCM 时的采样率，默认 22050）。
    响应若是 RIFF/WAV 原样落盘；若是裸 16bit 单声道 PCM 则封装为 WAV。
    """

    name = "cosyvoice"
    raw_ext = "wav"

    def env_signature(self) -> dict[str, Any]:
        return {"url": os.environ.get("COSYVOICE_API_URL", ""), "speaker": os.environ.get("COSYVOICE_SPEAKER", "")}

    def synthesize(self, text: str, raw_path: Path) -> list[WordTiming] | None:
        c = self.config
        url = os.environ.get("COSYVOICE_API_URL", "http://127.0.0.1:50000/inference_sft")
        headers = {"Content-Type": "application/json", "Accept": "audio/*"}
        if os.environ.get("COSYVOICE_API_KEY", "").strip():
            headers["Authorization"] = "Bearer " + os.environ["COSYVOICE_API_KEY"].strip()
        payload: dict[str, Any] = {
            "text": text,
            "tts_text": text,
            "spk_id": os.environ.get("COSYVOICE_SPEAKER", "").strip() or c.voice,
            "speed": speed_from_rate(c.rate),
        }
        if c.extra.get("prompt_text"):
            payload["prompt_text"] = c.extra["prompt_text"]
        data, _ = _http_post(url, body=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers=headers, label="CosyVoice")
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        if data[:4] == b"RIFF":
            raw_path.write_bytes(data)
        else:  # 裸 PCM s16le 单声道
            rate = int(os.environ.get("COSYVOICE_SAMPLE_RATE", "22050"))
            with wave.open(str(raw_path), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(data[: len(data) - (len(data) % 2)])
        return None


class FishSpeechAdapter(TTSAdapter):
    """Fish Speech API（POST JSON，返回 wav）。

    环境变量：FISH_SPEECH_API_URL（默认 http://127.0.0.1:8080/v1/tts）、FISH_SPEECH_API_KEY、
    FISH_SPEECH_REFERENCE_ID（缺省取 tts.extra.reference_id 或 tts.voice）。
    """

    name = "fish-speech"
    raw_ext = "wav"

    def env_signature(self) -> dict[str, Any]:
        return {"url": os.environ.get("FISH_SPEECH_API_URL", ""), "ref": os.environ.get("FISH_SPEECH_REFERENCE_ID", "")}

    def synthesize(self, text: str, raw_path: Path) -> list[WordTiming] | None:
        c = self.config
        url = os.environ.get("FISH_SPEECH_API_URL", "http://127.0.0.1:8080/v1/tts")
        headers = {"Content-Type": "application/json", "Accept": "audio/*"}
        if os.environ.get("FISH_SPEECH_API_KEY", "").strip():
            headers["Authorization"] = "Bearer " + os.environ["FISH_SPEECH_API_KEY"].strip()
        ref = os.environ.get("FISH_SPEECH_REFERENCE_ID", "").strip() or str(c.extra.get("reference_id") or "").strip() or c.voice
        payload: dict[str, Any] = {
            "text": text, "reference_id": ref, "format": "wav", "streaming": False, "normalize": True,
            "prosody": {"speed": speed_from_rate(c.rate), "volume": 0},
        }
        data, _ = _http_post(url, body=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers=headers, label="Fish Speech")
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_bytes(data)
        return None


class OpenAITTSAdapter(TTSAdapter):
    """OpenAI 兼容的 /audio/speech 接口（也适用于任何兼容网关）。

    环境变量：OPENAI_API_KEY（必填）、OPENAI_BASE_URL（默认 https://api.openai.com/v1）、
    OPENAI_TTS_MODEL（默认 tts-1，tts.extra.model 优先于环境变量）。
    """

    name = "openai"
    raw_ext = "mp3"

    def check(self) -> list[str]:
        return [] if os.environ.get("OPENAI_API_KEY", "").strip() else ["未设置 OPENAI_API_KEY（使用 openai 适配器时必填）"]

    def env_signature(self) -> dict[str, Any]:
        return {"base": os.environ.get("OPENAI_BASE_URL", ""), "model": os.environ.get("OPENAI_TTS_MODEL", "")}

    def synthesize(self, text: str, raw_path: Path) -> list[WordTiming] | None:
        c = self.config
        key = os.environ.get("OPENAI_API_KEY", "").strip()
        if not key:
            raise TTSError("openai 适配器缺少环境变量 OPENAI_API_KEY", hint="export OPENAI_API_KEY=...（可选 OPENAI_BASE_URL）")
        base = os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/")
        payload = {
            "model": c.extra.get("model") or os.environ.get("OPENAI_TTS_MODEL", "tts-1"),
            "input": text,
            "voice": c.voice or "alloy",
            "response_format": "mp3",
            "speed": speed_from_rate(c.rate),
        }
        data, _ = _http_post(
            f"{base}/audio/speech",
            body=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
            label="OpenAI TTS",
        )
        raw_path.parent.mkdir(parents=True, exist_ok=True)
        raw_path.write_bytes(data)
        return None


ADAPTERS: dict[str, type[TTSAdapter]] = {
    "edge-tts": EdgeTTSAdapter,
    "cosyvoice": CosyVoiceAdapter,
    "fish-speech": FishSpeechAdapter,
    "openai": OpenAITTSAdapter,
}


def register_adapter(name: str, cls: type[TTSAdapter]) -> None:
    ADAPTERS[name] = cls


def make_adapter(config: TTSConfig) -> TTSAdapter:
    cls = ADAPTERS.get(config.provider.lower())
    if cls is None:
        raise TTSError(f"未知 TTS 适配器 {config.provider!r}", hint="可用：" + ", ".join(ADAPTERS))
    return cls(config)


# ----------------------------------------------------------------------------
# 缓存 / 标准化 / 原子提交
# ----------------------------------------------------------------------------
def scene_cache_key(adapter: TTSAdapter, narration: str) -> str:
    payload = json.dumps(
        {"rev": CACHE_REVISION, "sig": adapter.cache_signature(), "narration": narration},
        ensure_ascii=False, sort_keys=True, default=str,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


@dataclass
class SceneAudio:
    scene: SceneSpec
    wav_path: Path
    speech_ms: int
    words: list[WordTiming] | None
    cached: bool
    sha256: str
    note: str = ""


def _load_cache(wav: Path, meta: Path, key: str) -> tuple[SceneAudio | None, str]:
    """返回 (命中结果, 未命中原因)。"""
    if not (wav.is_file() and meta.is_file()):
        return None, "无缓存"
    try:
        data = json.loads(meta.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "元数据损坏"
    if not isinstance(data, dict):
        return None, "元数据格式损坏"
    if data.get("cache_key") != key:
        return None, "文案/音色/语速参数已变化"
    try:
        if util.file_sha256(wav) != data.get("audio_sha256"):
            return None, "落盘音频 SHA-256 与元数据不符（文件损坏或被替换）"
        dur = util.probe_duration_ms(wav)
    except StudioError:
        return None, "音频无法解码"
    try:
        meta_speech_ms = int(data["speech_ms"])
        raw_words = data.get("words")
        if raw_words is not None and not isinstance(raw_words, list):
            return None, "词边界元数据损坏"
        words = [WordTiming(str(w["text"]), float(w["start_ms"]), float(w["end_ms"])) for w in (raw_words or [])] or None
    except (KeyError, TypeError, ValueError):
        return None, "元数据字段损坏"
    if abs(dur - meta_speech_ms) > 2:
        return None, "音频时长与元数据不符"
    return SceneAudio(SceneSpec(id=str(data.get("scene_id", "")), narration=""), wav, dur, words, True, str(data["audio_sha256"])), ""


def synth_scene(adapter: TTSAdapter, scene: SceneSpec, tts_dir: Path, *, force: bool) -> SceneAudio:
    key = scene_cache_key(adapter, scene.narration)
    wav = tts_dir / f"{scene.id}.wav"
    meta = tts_dir / f"{scene.id}.meta.json"
    why = "--retry-scene 强制重做" if force else ""
    if not force:
        hit, why = _load_cache(wav, meta, key)
        if hit is not None:
            hit.scene = scene
            return hit
    raw = tts_dir / f"{scene.id}.raw.{adapter.raw_ext}"
    norm = tts_dir / f"{scene.id}.norm.wav"
    for stale in (raw, norm):
        stale.unlink(missing_ok=True)
    try:
        words = adapter.synthesize(scene.narration, raw)
        if not raw.is_file() or raw.stat().st_size == 0:
            raise TTSError(f"分镜 `{scene.id}` 适配器没有产出原始音频文件")
        # 原始文件 → 标准化输出，两者必然不同名
        util.run(
            [util.find_bin("ffmpeg"), "-y", "-v", "error", "-i", raw, "-vn", "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", norm],
            what=f"分镜 `{scene.id}` 音频标准化",
            timeout=120,
        )
        dur = util.probe_duration_ms(norm)  # 探测通过才提交
        if dur < 100:
            raise TTSError(f"分镜 `{scene.id}` 合成音频过短（{dur}ms），疑似服务返回了空语音")
        sha = util.file_sha256(norm)
        os.replace(norm, wav)
        util.write_json(
            meta,
            {
                "scene_id": scene.id, "cache_key": key, "narration": scene.narration, "signature": adapter.cache_signature(),
                "speech_ms": dur, "audio_sha256": sha,
                "words": [{"text": w.text, "start_ms": w.start_ms, "end_ms": w.end_ms} for w in words] if words else None,
            },
        )
    finally:
        raw.unlink(missing_ok=True)
        norm.unlink(missing_ok=True)
    return SceneAudio(scene, wav, dur, words, False, sha, note=why)


def synthesize_all(
    sb: Storyboard,
    work_dir: Path,
    *,
    retry_scenes: set[str] | None = None,
    log: Callable[[str], None] | None = None,
) -> list[SceneAudio]:
    retry = set(retry_scenes or ())
    unknown = sorted(retry - {s.id for s in sb.scenes})
    if unknown:
        raise TTSError(
            f"`--retry-scene` 指定了不存在的分镜 ID：{', '.join(unknown)}",
            hint="可用分镜 ID：" + ", ".join(s.id for s in sb.scenes),
        )
    adapter = make_adapter(sb.tts)
    hard = [p for p in adapter.check() if "必填" in p or "缺少" in p]
    if hard:
        raise TTSError("TTS 适配器配置不完整：" + "；".join(hard), hint="按提示配置环境变量/依赖后重试")
    tts_dir = work_dir / "tts"
    tts_dir.mkdir(parents=True, exist_ok=True)
    out: list[SceneAudio] = []
    for i, scene in enumerate(sb.scenes, start=1):
        t0 = time.monotonic()
        res = synth_scene(adapter, scene, tts_dir, force=scene.id in retry)
        if log:
            if res.cached:
                log(f"  [{i}/{len(sb.scenes)}] {scene.id:<22} {res.speech_ms / 1000:6.2f}s  缓存命中")
            else:
                reason = f"（{res.note}）" if res.note else ""
                log(f"  [{i}/{len(sb.scenes)}] {scene.id:<22} {res.speech_ms / 1000:6.2f}s  合成 {time.monotonic() - t0:.1f}s{reason}")
        out.append(res)
    return out


# ----------------------------------------------------------------------------
# timing-manifest.json
# ----------------------------------------------------------------------------
def build_manifest(sb: Storyboard, audios: list[SceneAudio]) -> dict[str, Any]:
    from .subtitles import neutral_scene_cues  # 延迟导入，避免循环依赖

    cursor = 0
    scenes: list[dict[str, Any]] = []
    for a in audios:
        s = a.scene
        duration = a.speech_ms + s.pad_after_ms
        cues = neutral_scene_cues(s, speech_ms=a.speech_ms, words=a.words, start_ms=cursor, duration_ms=duration)
        scenes.append(
            {
                "id": s.id,
                "index": s.index,
                "narration": s.narration,
                "highlight_words": list(s.highlight_words),
                "start_ms": cursor,
                "speech_ms": a.speech_ms,
                "pad_after_ms": s.pad_after_ms,
                "duration_ms": duration,
                "end_ms": cursor + duration,
                "audio_path": str(a.wav_path.resolve()),
                "audio_sha256": a.sha256,
                "cached": a.cached,
                "word_timings": bool(a.words),
                "words": [{"text": w.text, "start_ms": round(w.start_ms, 1), "end_ms": round(w.end_ms, 1)} for w in (a.words or [])],
                "cues": cues,
            }
        )
        cursor += duration
    return {
        "schema": MANIFEST_SCHEMA,
        "storyboard_title": sb.meta.title,
        "output_name": sb.meta.output_name,
        "tts": {"provider": sb.tts.provider, "voice": sb.tts.voice, "rate": sb.tts.rate, "volume": sb.tts.volume, "pitch": sb.tts.pitch},
        "total_duration_ms": cursor,
        "scene_count": len(scenes),
        "scenes": scenes,
    }
