"""storyboard.json 协议校验、路径解析与默认值归一化（仅依赖标准库）。

所有字段错误都带「字段路径 + 期望类型 + 修复提示」；``scene.id`` 会参与缓存文件名，
因此强制为合法安全标识符，杜绝路径穿越。
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from .errors import StoryboardError

SUPPORTED_ASPECTS = ("16:9", "9:16")
ASPECT_DIMENSIONS: dict[str, tuple[int, int]] = {"16:9": (1920, 1080), "9:16": (1080, 1920)}
ASPECT_TAGS: dict[str, str] = {"16:9": "16x9", "9:16": "9x16"}

SUPPORTED_TTS_PROVIDERS = ("edge-tts", "cosyvoice", "fish-speech", "openai")
SUPPORTED_ACTION_TYPES = ("click", "hover", "scrollIntoView", "wait", "eval", "spotlight", "director")
SELECTOR_ACTIONS = ("click", "hover", "scrollIntoView", "spotlight")

SCENE_ID_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_-]{0,63}$")
OUTPUT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")


# ----------------------------------------------------------------------------
# 数据类
# ----------------------------------------------------------------------------
@dataclass
class MetaConfig:
    title: str
    output_name: str
    version: str = "1.0"
    author: str = ""


@dataclass
class TTSConfig:
    provider: str = "edge-tts"
    voice: str = "zh-CN-YunxiNeural"
    rate: str = "+0%"
    volume: str = "+0%"
    pitch: str = "+0Hz"
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class BGMConfig:
    path: str | None = None
    resolved_path: Path | None = None
    volume_db: float = -20.0
    duck_db: float = -10.0


@dataclass
class SubtitleConfig:
    font_size: int = 42
    outline: int = 3
    color: str = "#F8FAFC"
    highlight_color: str = "#38BDF8"
    box_color: str = "rgba(10, 15, 28, 0.82)"
    safe_margin_bottom_16_9: int = 78
    safe_margin_bottom_9_16: int = 280
    safe_margin_x_16_9: int = 80
    safe_margin_x_9_16: int = 88
    max_chars_per_line_16_9: int = 22
    max_chars_per_line_9_16: int = 13
    font_size_9_16: int | None = None  # 缺省 = round(font_size * 1.2)
    max_lines: int = 2
    min_font_size: int = 26
    top_clearance: int = 24  # 字幕被迫上移时与画面顶边的最小距离
    avoid_gap: int = 16  # 字幕与聚光目标的最小间距

    def safe_margin_bottom(self, aspect: str) -> int:
        return self.safe_margin_bottom_16_9 if aspect == "16:9" else self.safe_margin_bottom_9_16

    def safe_margin_x(self, aspect: str) -> int:
        return self.safe_margin_x_16_9 if aspect == "16:9" else self.safe_margin_x_9_16

    def max_chars_per_line(self, aspect: str) -> int:
        return self.max_chars_per_line_16_9 if aspect == "16:9" else self.max_chars_per_line_9_16

    def font_px(self, aspect: str) -> int:
        if aspect == "16:9":
            return self.font_size
        return self.font_size_9_16 or int(round(self.font_size * 1.2))


@dataclass
class StageConfig:
    """演播舞台参数（全部可选）：滚动舒适带、导演接口超时、页面稳定等待。"""

    scroll_top_px: int = 84  # 舒适带上沿：避开粘性导航栏
    scroll_bottom_reserve_px: int = 180  # 舒适带下沿 = vh - 字幕底边距 - 该值
    settle_ms: int = 700
    ready_timeout_ms: int = 8000
    command_timeout_ms: int = 5000
    hook_timeout_ms: int = 2500
    resolve_timeout_ms: int = 4000


@dataclass
class ActionSpec:
    type: str
    selector: str | None = None
    anchor: str | None = None
    ms: int | None = None
    duration_ms: int | None = None
    script: str | None = None
    command: str | None = None
    args: Any = None
    timeout_ms: int | None = None
    allow_js_click: bool = False
    fallback: list["ActionSpec"] = field(default_factory=list)
    options: dict[str, Any] = field(default_factory=dict)

    def describe(self) -> str:
        if self.type == "wait":
            return f"wait {self.ms}ms"
        if self.type == "eval":
            return "eval " + (self.script or "").strip().replace("\n", " ")[:40]
        if self.type == "director":
            return f"director {self.command}"
        tgt = self.selector or (f"anchor:{self.anchor}" if self.anchor else "?")
        return f"{self.type} {tgt}"


@dataclass
class SceneSpec:
    id: str
    narration: str
    highlight_words: list[str] = field(default_factory=list)
    actions: list[ActionSpec] = field(default_factory=list)
    pad_after_ms: int = 300
    index: int = 0


@dataclass
class Storyboard:
    source_path: Path
    meta: MetaConfig
    target_raw: str
    target_url: str
    target_path: Path | None
    aspect: str
    theme_init: list[ActionSpec]
    tts: TTSConfig
    bgm: BGMConfig
    subtitle: SubtitleConfig
    stage: StageConfig
    scenes: list[SceneSpec]

    def scene(self, scene_id: str) -> SceneSpec:
        for s in self.scenes:
            if s.id == scene_id:
                return s
        raise StoryboardError(
            f"找不到分镜 `{scene_id}`",
            hint="可用分镜 ID: " + ", ".join(s.id for s in self.scenes),
        )


# ----------------------------------------------------------------------------
# 类型校验小工具：错误信息统一带字段路径
# ----------------------------------------------------------------------------
def _bad(path: str, expect: str, got: Any, hint: str | None = None) -> StoryboardError:
    return StoryboardError(
        f"字段 `{path}` 类型/取值错误：期望 {expect}，实际 {got!r}",
        hint=hint or f"请在剧本里把 `{path}` 改为 {expect}",
    )


def _int(raw: dict[str, Any], key: str, default: int, path: str, *, lo: int | None = None, hi: int | None = None) -> int:
    if key not in raw or raw[key] is None:
        return default
    v = raw[key]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or (isinstance(v, float) and v != int(v)):
        raise _bad(f"{path}.{key}", "整数", v)
    v = int(v)
    if (lo is not None and v < lo) or (hi is not None and v > hi):
        raise _bad(f"{path}.{key}", f"范围 [{lo}, {hi}] 内的整数", v)
    return v


def _float(raw: dict[str, Any], key: str, default: float, path: str) -> float:
    if key not in raw or raw[key] is None:
        return default
    v = raw[key]
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        raise _bad(f"{path}.{key}", "数字", v)
    return float(v)


def _str(raw: dict[str, Any], key: str, default: str, path: str) -> str:
    if key not in raw or raw[key] is None:
        return default
    v = raw[key]
    if not isinstance(v, str):
        raise _bad(f"{path}.{key}", "字符串", v)
    return v


# ----------------------------------------------------------------------------
# 路径解析
# ----------------------------------------------------------------------------
def resolve_asset_path(raw_path: str, storyboard_path: Path) -> Path | None:
    """相对资源依次相对：剧本目录 → 剧本上级目录 → 引擎目录(out/) → 当前目录。"""
    p = Path(raw_path).expanduser()
    if p.is_absolute():
        return p if p.exists() else None
    engine_root = Path(__file__).resolve().parent.parent
    sb = storyboard_path.resolve()
    for base in (sb.parent, sb.parent.parent, engine_root, Path.cwd()):
        cand = (base / p).resolve()
        if cand.exists():
            return cand
    return None


def _resolve_target(raw_target: str, storyboard_path: Path) -> tuple[str, Path | None]:
    target = raw_target.strip()
    if not target:
        raise StoryboardError("字段 `target` 不能为空", hint="填写本地 .html 路径或 http(s):// / file:// URL")
    if re.match(r"^https?://", target, flags=re.IGNORECASE):
        return target, None
    if re.match(r"^file://", target, flags=re.IGNORECASE):
        local = Path(unquote(urlparse(target).path))
        return target, (local if local.is_file() else None)
    resolved = resolve_asset_path(target, storyboard_path)
    if resolved is None or not resolved.is_file():
        raise StoryboardError(
            f"`target` 指向的本地文件不存在：{target}",
            hint="确认路径正确（相对路径相对剧本所在目录解析），或改用 http(s):// URL",
        )
    return resolved.as_uri(), resolved


def page_fingerprint(target_path: Path | None, target_url: str) -> dict[str, Any]:
    """页面内容指纹：本地 HTML + 其引用的同目录本地 CSS/JS 的内容哈希。

    引擎目前不跨次复用录屏（每次渲染都会重录），指纹写入 recording-report.json 用于溯源与外部缓存。
    """
    if target_path is None or not target_path.is_file():
        return {"kind": "remote", "url": target_url, "sha256": None, "files": []}
    base = target_path.parent.resolve()
    seen: dict[str, str] = {}

    def add(p: Path) -> str | None:
        try:
            rp = p.resolve()
            rp.relative_to(base)
        except (OSError, ValueError):
            return None
        if not rp.is_file() or str(rp) in seen:
            return None
        data = rp.read_bytes()
        seen[str(rp)] = hashlib.sha256(data).hexdigest()
        return data.decode("utf-8", errors="ignore")

    html = add(target_path) or ""
    refs = re.findall(r"""<script[^>]+src\s*=\s*["']([^"'#?]+)""", html, flags=re.I)
    refs += re.findall(r"""<link[^>]+href\s*=\s*["']([^"'#?]+)""", html, flags=re.I)
    queue = [r for r in refs if not re.match(r"^(?:[a-z][a-z0-9+.-]*:|//)", r, flags=re.I)]
    while queue:
        ref = queue.pop(0)
        text = add(base / unquote(ref))
        if text and ref.lower().endswith(".css"):
            for imp in re.findall(r"""@import\s+(?:url\()?["']?([^"')]+)""", text):
                if not re.match(r"^(?:[a-z][a-z0-9+.-]*:|//)", imp, flags=re.I):
                    queue.append(str((Path(ref).parent / imp).as_posix()))
    digest = hashlib.sha256("\n".join(f"{k}:{v}" for k, v in sorted(seen.items())).encode()).hexdigest()
    return {"kind": "local", "url": target_url, "sha256": digest, "files": [{"path": k, "sha256": v} for k, v in sorted(seen.items())]}


# ----------------------------------------------------------------------------
# 动作
# ----------------------------------------------------------------------------
_ACTION_KNOWN = {
    "type", "selector", "anchor", "ms", "duration_ms", "script", "command", "method", "args",
    "timeout_ms", "allow_js_click", "fallback",
}


def _parse_action(raw: Any, *, label: str, index: int) -> ActionSpec:
    where = f"{label} 第 {index + 1} 个动作"
    if not isinstance(raw, dict):
        raise StoryboardError(f"{where} 必须是 JSON 对象", hint='例：{"type": "click", "selector": "#btn"}')
    atype = raw.get("type")
    if not isinstance(atype, str) or atype not in SUPPORTED_ACTION_TYPES:
        raise StoryboardError(
            f"{where} 的 `type` 无效：{atype!r}",
            hint="支持：" + " / ".join(SUPPORTED_ACTION_TYPES),
        )
    selector = raw.get("selector")
    anchor = raw.get("anchor")
    for key, val in (("selector", selector), ("anchor", anchor)):
        if val is not None and (not isinstance(val, str) or not val.strip()):
            raise StoryboardError(f"{where} ({atype}) 的 `{key}` 必须是非空字符串")
    command = raw.get("command") if raw.get("command") is not None else raw.get("method")
    script = raw.get("script")
    ms = raw.get("ms")
    duration_ms = raw.get("duration_ms")

    if atype in SELECTOR_ACTIONS and not (selector or anchor):
        raise StoryboardError(f"{where} ({atype}) 缺少 `selector`（或页面导演接口的 `anchor`）")
    if atype == "wait":
        wv = ms if ms is not None else duration_ms
        if isinstance(wv, bool) or not isinstance(wv, (int, float)) or wv < 0:
            raise StoryboardError(f"{where} (wait) 需要非负数值 `ms`")
        ms = int(round(wv))
    if atype == "eval" and (not isinstance(script, str) or not script.strip()):
        raise StoryboardError(f"{where} (eval) 缺少非空字符串 `script`")
    if atype == "director" and (not isinstance(command, str) or not command.strip()):
        raise StoryboardError(f"{where} (director) 缺少非空字符串 `command`")
    if duration_ms is not None:
        if isinstance(duration_ms, bool) or not isinstance(duration_ms, (int, float)) or duration_ms < 0:
            raise StoryboardError(f"{where} ({atype}) 的 `duration_ms` 必须为非负数值")
        duration_ms = int(round(duration_ms))
    timeout_ms = raw.get("timeout_ms")
    if timeout_ms is not None:
        if isinstance(timeout_ms, bool) or not isinstance(timeout_ms, (int, float)) or timeout_ms <= 0:
            raise StoryboardError(f"{where} ({atype}) 的 `timeout_ms` 必须为正数")
        timeout_ms = int(timeout_ms)
    allow_js = raw.get("allow_js_click", False)
    if not isinstance(allow_js, bool):
        raise _bad(f"{where}.allow_js_click", "布尔值 true/false", allow_js)

    fallback: list[ActionSpec] = []
    rfb = raw.get("fallback")
    if rfb is not None:
        items = [rfb] if isinstance(rfb, dict) else rfb
        if not isinstance(items, list):
            raise StoryboardError(f"{where} 的 `fallback` 必须是动作对象或动作数组")
        fallback = [_parse_action(x, label=f"{where} fallback", index=i) for i, x in enumerate(items)]

    return ActionSpec(
        type=atype,
        selector=selector.strip() if isinstance(selector, str) else None,
        anchor=anchor.strip() if isinstance(anchor, str) else None,
        ms=ms,
        duration_ms=duration_ms,
        script=script if isinstance(script, str) else None,
        command=command.strip() if isinstance(command, str) else None,
        args=raw.get("args"),
        timeout_ms=timeout_ms,
        allow_js_click=allow_js,
        fallback=fallback,
        options={k: v for k, v in raw.items() if k not in _ACTION_KNOWN},
    )


# ----------------------------------------------------------------------------
# 入口
# ----------------------------------------------------------------------------
def load_storyboard(path: str | Path) -> Storyboard:
    sb_path = Path(path).expanduser().resolve()
    if not sb_path.is_file():
        raise StoryboardError(f"分镜剧本文件不存在：{path}", hint="检查 storyboard.json 路径是否正确")
    try:
        data = json.loads(sb_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise StoryboardError(
            f"剧本 JSON 解析失败（{sb_path.name} 第 {exc.lineno} 行第 {exc.colno} 列）：{exc.msg}",
            hint="检查引号、逗号与括号是否配对",
        ) from exc
    except UnicodeDecodeError as exc:
        raise StoryboardError(f"剧本不是 UTF-8 文本：{sb_path.name}", hint="另存为 UTF-8 编码") from exc
    if not isinstance(data, dict):
        raise StoryboardError("剧本顶层必须是 JSON 对象")

    raw_meta = data.get("meta")
    if not isinstance(raw_meta, dict):
        raise StoryboardError("缺少必需对象字段 `meta`", hint='例：{"title": "...", "output_name": "demo-60s"}')
    title = _str(raw_meta, "title", "", "meta").strip()
    output_name = _str(raw_meta, "output_name", "", "meta").strip()
    if not title:
        raise StoryboardError("`meta.title` 不能为空")
    if not OUTPUT_NAME_RE.match(output_name) or ".." in output_name:
        raise StoryboardError(
            f"`meta.output_name` 无效：{output_name!r}",
            hint="仅允许字母/数字/点/下划线/连字符，且以字母或数字开头，例如 `product-demo-60s`",
        )
    meta = MetaConfig(title, output_name, str(raw_meta.get("version", "1.0")), str(raw_meta.get("author", "")))

    target_raw = data.get("target")
    if not isinstance(target_raw, str):
        raise _bad("target", "字符串（本地 .html 路径或 URL）", target_raw)
    target_url, target_path = _resolve_target(target_raw, sb_path)

    aspect = str(data.get("aspect", "16:9")).strip()
    if aspect not in SUPPORTED_ASPECTS:
        raise StoryboardError(f"不支持的 `aspect`：{aspect!r}", hint="可选：" + " / ".join(SUPPORTED_ASPECTS))

    raw_init = data.get("theme_init") or []
    if not isinstance(raw_init, list):
        raise _bad("theme_init", "动作数组", raw_init)
    theme_init = [_parse_action(a, label="theme_init", index=i) for i, a in enumerate(raw_init)]

    raw_tts = data.get("tts") or {}
    if not isinstance(raw_tts, dict):
        raise _bad("tts", "对象", raw_tts)
    provider = _str(raw_tts, "provider", "edge-tts", "tts").strip().lower()
    if provider not in SUPPORTED_TTS_PROVIDERS:
        raise StoryboardError(f"不支持的 `tts.provider`：{provider!r}", hint="支持：" + " / ".join(SUPPORTED_TTS_PROVIDERS))
    tts_known = {"provider", "voice", "rate", "volume", "pitch"}
    tts = TTSConfig(
        provider=provider,
        voice=_str(raw_tts, "voice", "zh-CN-YunxiNeural", "tts"),
        rate=_str(raw_tts, "rate", "+0%", "tts"),
        volume=_str(raw_tts, "volume", "+0%", "tts"),
        pitch=_str(raw_tts, "pitch", "+0Hz", "tts"),
        extra={k: v for k, v in raw_tts.items() if k not in tts_known},
    )

    raw_bgm = data.get("bgm")
    if raw_bgm is None:
        bgm = BGMConfig()
    elif isinstance(raw_bgm, dict):
        bpath = raw_bgm.get("path")
        resolved: Path | None = None
        if bpath is not None:
            if not isinstance(bpath, str) or not bpath.strip():
                raise _bad("bgm.path", "非空字符串或 null", bpath)
            resolved = resolve_asset_path(bpath.strip(), sb_path)
            if resolved is None:
                raise StoryboardError(
                    f"找不到 BGM 文件：{bpath}",
                    hint="检查 `bgm.path`（相对路径依次相对剧本目录/上级目录/引擎目录/当前目录），或设为 null / 加 --no-bgm",
                )
        bgm = BGMConfig(
            path=bpath.strip() if isinstance(bpath, str) else None,
            resolved_path=resolved,
            volume_db=_float(raw_bgm, "volume_db", -20.0, "bgm"),
            duck_db=_float(raw_bgm, "duck_db", -10.0, "bgm"),
        )
    else:
        raise _bad("bgm", "对象或 null", raw_bgm)

    raw_sub = data.get("subtitle") or {}
    if not isinstance(raw_sub, dict):
        raise _bad("subtitle", "对象", raw_sub)
    d = SubtitleConfig()
    f9 = raw_sub.get("font_size_9_16")
    subtitle = SubtitleConfig(
        font_size=_int(raw_sub, "font_size", d.font_size, "subtitle", lo=12, hi=160),
        outline=_int(raw_sub, "outline", d.outline, "subtitle", lo=0, hi=12),
        color=_str(raw_sub, "color", d.color, "subtitle"),
        highlight_color=_str(raw_sub, "highlight_color", d.highlight_color, "subtitle"),
        box_color=_str(raw_sub, "box_color", d.box_color, "subtitle"),
        safe_margin_bottom_16_9=_int(raw_sub, "safe_margin_bottom_16_9", d.safe_margin_bottom_16_9, "subtitle", lo=0, hi=800),
        safe_margin_bottom_9_16=_int(raw_sub, "safe_margin_bottom_9_16", d.safe_margin_bottom_9_16, "subtitle", lo=0, hi=1200),
        safe_margin_x_16_9=_int(raw_sub, "safe_margin_x_16_9", d.safe_margin_x_16_9, "subtitle", lo=0, hi=600),
        safe_margin_x_9_16=_int(raw_sub, "safe_margin_x_9_16", d.safe_margin_x_9_16, "subtitle", lo=0, hi=400),
        max_chars_per_line_16_9=_int(raw_sub, "max_chars_per_line_16_9", d.max_chars_per_line_16_9, "subtitle", lo=4, hi=80),
        max_chars_per_line_9_16=_int(raw_sub, "max_chars_per_line_9_16", d.max_chars_per_line_9_16, "subtitle", lo=4, hi=60),
        font_size_9_16=None if f9 is None else _int(raw_sub, "font_size_9_16", 0, "subtitle", lo=12, hi=200),
        max_lines=_int(raw_sub, "max_lines", d.max_lines, "subtitle", lo=1, hi=4),
        min_font_size=_int(raw_sub, "min_font_size", d.min_font_size, "subtitle", lo=12, hi=80),
        top_clearance=_int(raw_sub, "top_clearance", d.top_clearance, "subtitle", lo=0, hi=400),
        avoid_gap=_int(raw_sub, "avoid_gap", d.avoid_gap, "subtitle", lo=0, hi=200),
    )

    raw_stage = data.get("stage") or {}
    if not isinstance(raw_stage, dict):
        raise _bad("stage", "对象", raw_stage)
    sd = StageConfig()
    stage = StageConfig(
        scroll_top_px=_int(raw_stage, "scroll_top_px", sd.scroll_top_px, "stage", lo=0, hi=600),
        scroll_bottom_reserve_px=_int(raw_stage, "scroll_bottom_reserve_px", sd.scroll_bottom_reserve_px, "stage", lo=0, hi=800),
        settle_ms=_int(raw_stage, "settle_ms", sd.settle_ms, "stage", lo=0, hi=20000),
        ready_timeout_ms=_int(raw_stage, "ready_timeout_ms", sd.ready_timeout_ms, "stage", lo=100, hi=60000),
        command_timeout_ms=_int(raw_stage, "command_timeout_ms", sd.command_timeout_ms, "stage", lo=100, hi=120000),
        hook_timeout_ms=_int(raw_stage, "hook_timeout_ms", sd.hook_timeout_ms, "stage", lo=100, hi=60000),
        resolve_timeout_ms=_int(raw_stage, "resolve_timeout_ms", sd.resolve_timeout_ms, "stage", lo=100, hi=60000),
    )

    raw_scenes = data.get("scenes")
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise StoryboardError("`scenes` 必须是非空数组")
    scenes: list[SceneSpec] = []
    seen: set[str] = set()
    for idx, rs in enumerate(raw_scenes):
        if not isinstance(rs, dict):
            raise StoryboardError(f"`scenes[{idx}]` 必须是对象")
        sid = rs.get("id")
        if not isinstance(sid, str) or not sid.strip():
            raise StoryboardError(f"`scenes[{idx}]` 缺少非空字符串 `id`")
        sid = sid.strip()
        if not SCENE_ID_RE.match(sid):
            raise StoryboardError(
                f"`scenes[{idx}].id` 不是合法安全标识符：{sid!r}",
                hint="仅允许字母/数字/下划线/连字符（首字符不能是连字符），长度 ≤ 64；禁止 / \\ . 空格等字符（id 会参与缓存文件名）",
            )
        if sid in seen:
            raise StoryboardError(f"分镜 `id` 重复：`{sid}`")
        seen.add(sid)
        narration = rs.get("narration")
        if not isinstance(narration, str) or not narration.strip():
            raise StoryboardError(f"分镜 `{sid}` 的 `narration` 必须是非空字符串")
        hl = rs.get("highlight_words") or []
        if not isinstance(hl, list) or not all(isinstance(w, str) for w in hl):
            raise StoryboardError(f"分镜 `{sid}` 的 `highlight_words` 必须是字符串数组")
        raw_actions = rs.get("actions") or []
        if not isinstance(raw_actions, list):
            raise StoryboardError(f"分镜 `{sid}` 的 `actions` 必须是动作数组")
        actions = [_parse_action(a, label=f"分镜 `{sid}`", index=i) for i, a in enumerate(raw_actions)]
        pad = rs.get("pad_after_ms", 300)
        if isinstance(pad, bool) or not isinstance(pad, (int, float)) or pad < 0:
            raise StoryboardError(f"分镜 `{sid}` 的 `pad_after_ms` 必须为非负数值")
        scenes.append(
            SceneSpec(
                id=sid,
                narration=narration.strip(),
                highlight_words=[w.strip() for w in hl if w.strip()],
                actions=actions,
                pad_after_ms=int(round(pad)),
                index=idx,
            )
        )

    return Storyboard(
        source_path=sb_path, meta=meta, target_raw=target_raw, target_url=target_url, target_path=target_path,
        aspect=aspect, theme_init=theme_init, tts=tts, bgm=bgm, subtitle=subtitle, stage=stage, scenes=scenes,
    )
