"""阶段 3a：中文语义断句、词边界驱动的字幕时间轴、ASS v4+ 生成与 Pillow RGBA 字幕卡片。

铁律
1. 原子单元：英文词 / 数字 / IP / 端口（``UDP 4789``、``Leaf1A``、``192.168.182.201``、``Type-2``）、中文数字短语
   （``点二零六``）以及 ``highlight_words`` 都是不可拆分的原子，折行只发生在单元之间。
2. 词边界对齐：每条字幕的起点 = 该条首字所属词的 **真实发音起点**（edge-tts WordBoundary）；句间停顿只会
   延长上一条的结尾，绝不把下一条起点往前拉。无词时间戳时才退化为权重估计。
3. 孤行抑制：折行代价函数惩罚「过短的孤立行」「单独成行的数字」，避免出现「配点 / 二零六」「3000」孤行。
4. 安全区：所有可见像素（字面 + 圆角底框 + alpha≥8 的软阴影）都落在 左右 ``safe_margin_x`` 与底部
   ``safe_margin_bottom`` 之内；遇到缩到最小字号仍放不下的超长不可拆标识，按像素宽度软折行，绝不裁边。
5. 避让：聚光灯目标矩形与字幕卡片重叠（或间距 < ``avoid_gap``）时，字幕平滑避让到不遮挡的安全高度。

纯文本/时间轴部分只用标准库；PIL 在渲染卡片时才延迟导入。
"""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import util
from .errors import ComposeError, StudioError
from .schema import ASPECT_DIMENSIONS, SceneSpec, Storyboard, SubtitleConfig
from .tts import WordTiming

# ----------------------------------------------------------------------------
# 常量
# ----------------------------------------------------------------------------
CLAUSE_DROP = set("，,。.；;：:、\n")
CLAUSE_KEEP = set("？?！!…")
_TOKEN = r"[A-Za-z0-9]+(?:[-._:/'+#%@][A-Za-z0-9]+)*"
LATIN_GROUP = re.compile(rf"{_TOKEN}(?: {_TOKEN})*")
CN_NUMBER = re.compile(r"点?[零一二三四五六七八九十百千万亿]{2,}")
NO_START = set("的了着过吗呢吧啊呀嘛啦之地得们？?！!…”）)号个位次条台张秒层倍年月日点")
NO_END = set("在把被将对向从与和及并而且但则再让按经跟同给为“（(")
BREAK_BEFORE = set("与和及并而且但则再让把将被从向对按经在")
BREAK_AFTER = set("了后时中里")
HOLD_AFTER_MS = 600  # 句末字幕停留：最多延长到词尾后 600ms（不超过下一条起点）
MIN_SHOW_MS = 500


# ----------------------------------------------------------------------------
# 单元化
# ----------------------------------------------------------------------------
@dataclass
class Unit:
    text: str
    start: int | None  # 在 narration 中的起始下标（人为插入的空格为 None）
    end: int | None
    hl: bool = False
    kind: str = "char"  # char | atom | space

    @property
    def numeric(self) -> bool:
        return self.kind == "atom" and bool(re.search(r"\d", self.text) or CN_NUMBER.fullmatch(self.text))


def char_width(ch: str) -> float:
    """以「一个汉字 = 1」为单位的宽度，用于每行最大字数约束。"""
    if ch == " ":
        return 0.3
    if ord(ch) < 128:
        if ch.isdigit():
            return 0.58
        if ch.isalpha():
            return 0.66 if ch.isupper() else 0.56
        return 0.4
    return 1.0


def text_width(s: str) -> float:
    return sum(char_width(c) for c in s)


def uwidth(us: list[Unit]) -> float:
    return sum(text_width(u.text) for u in us)


def build_units(text: str, highlight_words: list[str]) -> list[Unit]:
    spans: list[list[Any]] = [[m.start(), m.end(), False] for m in LATIN_GROUP.finditer(text)]
    for m in CN_NUMBER.finditer(text):
        spans.append([m.start(), m.end(), False])
    low = text.lower()
    for hw in sorted({w for w in highlight_words if w.strip()}, key=len, reverse=True):
        pos = 0
        while True:
            i = low.find(hw.lower(), pos)
            if i < 0:
                break
            spans.append([i, i + len(hw), True])
            pos = i + len(hw)
    # 合并重叠区间（高亮标记取并集）
    spans.sort(key=lambda s: (s[0], -s[1]))
    merged: list[list[Any]] = []
    for s, e, hl in spans:
        if merged and s < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
            merged[-1][2] = merged[-1][2] or hl
        else:
            merged.append([s, e, hl])
    units: list[Unit] = []
    i, si = 0, 0
    while i < len(text):
        if si < len(merged) and merged[si][0] == i:
            s, e, hl = merged[si]
            units.append(Unit(text[s:e], s, e, hl=hl, kind="atom"))
            i, si = e, si + 1
            continue
        ch = text[i]
        units.append(Unit(ch, i, i + 1, kind="space" if ch.isspace() else "char"))
        i += 1
    return units


def _trim(us: list[Unit]) -> list[Unit]:
    a, b = 0, len(us)
    while a < b and us[a].kind == "space":
        a += 1
    while b > a and us[b - 1].kind == "space":
        b -= 1
    return us[a:b]


def split_clauses(units: list[Unit]) -> list[list[Unit]]:
    clauses: list[list[Unit]] = []
    cur: list[Unit] = []
    for u in units:
        if u.kind == "char" and u.text in CLAUSE_DROP:
            if cur:
                clauses.append(cur)
            cur = []
        elif u.kind == "char" and u.text in CLAUSE_KEEP:
            cur.append(u)
            clauses.append(cur)
            cur = []
        else:
            cur.append(u)
    if cur:
        clauses.append(cur)
    return [t for t in (_trim(c) for c in clauses) if t]


# ----------------------------------------------------------------------------
# 折行 / 分 cue：代价函数 + 动态规划
# ----------------------------------------------------------------------------
def _boundary_cost(a: Unit, b: Unit) -> float:
    """在单元 a 与 b 之间断开的语言学代价（越小越好）。"""
    cost = 0.0
    if b.kind == "char" and b.text in NO_START:
        cost += 3.0
    if a.kind == "char" and a.text in NO_END:
        cost += 2.5
    if b.kind == "char" and b.text in BREAK_BEFORE:
        cost -= 0.7
    if a.kind == "char" and a.text in BREAK_AFTER:
        cost -= 0.4
    if a.kind == "atom" and b.kind == "char" and b.text in NO_START:
        cost += 1.0  # 「4000 号」「3000 与」这类数量搭配尽量不拆
    if a.kind == "space" or b.kind == "space":
        cost -= 0.3
    return cost


def _effective_neighbors(us: list[Unit], p: int) -> tuple[Unit, Unit]:
    """断点两侧「跳过空格后」的有效单元（避免断在空格前绕过禁则）。"""
    a = p - 1
    while a > 0 and us[a].kind == "space":
        a -= 1
    b = p
    while b < len(us) - 1 and us[b].kind == "space":
        b += 1
    return us[a], us[b]


def _segment_cost(seg: list[Unit], ideal: float, cap: float) -> float:
    w = uwidth(seg)
    cost = ((w - ideal) / max(cap, 1.0)) ** 2 * 2.0
    real = [u for u in seg if u.kind != "space"]
    if w < 3.2 and len(real) <= 3:  # 过短孤行
        cost += 4.0
    if len(real) == 1 and real[0].numeric:  # 单独成行的数字
        cost += 5.0
    return cost


def partition(us: list[Unit], k: int, cap: float, hard_cap: float | None) -> list[list[Unit]]:
    """把单元序列切成 k 段（行或 cue），最小化「长度失衡 + 孤行 + 断点语言学代价」。

    hard_cap：每段宽度上限（原子单元本身超宽时放宽到单元宽度，由像素阶段软折行）。
    """
    us = _trim(us)
    n = len(us)
    if k <= 1 or n < 2:
        return [us]
    k = min(k, n)
    prefix = [0.0]
    for u in us:
        prefix.append(prefix[-1] + text_width(u.text))
    total = prefix[-1]
    ideal = total / k
    INF = 1e18
    # dp[j][i]：前 i 个单元切成 j 段的最小代价
    dp = [[INF] * (n + 1) for _ in range(k + 1)]
    back = [[0] * (n + 1) for _ in range(k + 1)]
    dp[0][0] = 0.0
    for j in range(1, k + 1):
        for i in range(j, n + 1):
            for p in range(j - 1, i):
                if dp[j - 1][p] >= INF:
                    continue
                seg = us[p:i]
                w = prefix[i] - prefix[p]
                if hard_cap is not None and w > hard_cap + 1e-6 and len(seg) > 1:
                    continue
                c = dp[j - 1][p] + _segment_cost(seg, ideal, cap)
                if p > 0:
                    c += _boundary_cost(*_effective_neighbors(us, p))
                if c < dp[j][i]:
                    dp[j][i], back[j][i] = c, p
    if dp[k][n] >= INF:  # 约束过紧：退化为均分
        out, step = [], max(1, n // k)
        for j in range(k):
            out.append(us[j * step : (j + 1) * step if j < k - 1 else n])
        return [t for t in (_trim(o) for o in out) if t]
    cuts, i = [], n
    for j in range(k, 0, -1):
        p = back[j][i]
        cuts.append((p, i))
        i = p
    cuts.reverse()
    return [t for t in (_trim(us[p:q]) for p, q in cuts) if t]


def wrap_lines(us: list[Unit], cap: float, max_lines: int) -> list[list[Unit]]:
    """把一个 cue 折成 ≤ max_lines 行（各行尽量等长且不留孤行）。"""
    us = _trim(us)
    w = uwidth(us)
    if w <= cap + 0.4 or max_lines <= 1 or len(us) < 2:
        return [us]
    need = min(max_lines, max(2, int(w / cap + 0.999)))
    best: list[list[Unit]] | None = None
    best_cost = 1e18
    for k in range(need, max_lines + 1):
        lines = partition(us, k, cap, hard_cap=cap + 0.6)
        cost = sum(_segment_cost(l, w / len(lines), cap) for l in lines)
        cost += sum(_boundary_cost(_trim(lines[i])[-1], _trim(lines[i + 1])[0]) for i in range(len(lines) - 1))
        if all(uwidth(l) <= cap + 0.6 or len(l) == 1 for l in lines) and cost < best_cost:
            best, best_cost = lines, cost
    return best or partition(us, need, cap, hard_cap=None)


def split_into_cues(us: list[Unit], cap: float, max_lines: int) -> list[list[Unit]]:
    """一个分句 → 若干 cue（每个 cue ≤ cap*max_lines 宽）。"""
    full = cap * max_lines * 0.94
    w = uwidth(us)
    if w <= full:
        return [us]
    m = int(w / full) + 1
    return partition(us, m, cap * max_lines * 0.5, hard_cap=full)


@dataclass
class Cue:
    scene_id: str
    units: list[Unit]
    lines: list[list[Unit]] = field(default_factory=list)
    start_ms: int = 0  # 绝对时间（成片时间轴）
    end_ms: int = 0
    word_ms: float = 0.0  # 首词真实发音起点（绝对时间，用于验收）
    index: int = 0

    @property
    def text(self) -> str:
        return "\n".join("".join(u.text for u in ln) for ln in self.lines)

    @property
    def flat(self) -> str:
        return " ".join("".join(u.text for u in ln) for ln in self.lines)


def segment_scene(narration: str, highlight_words: list[str], cap: float, max_lines: int) -> list[list[Unit]]:
    clauses = split_clauses(build_units(narration, highlight_words))
    merged: list[list[Unit]] = []
    for c in clauses:  # 合并过短分句，避免字幕闪烁
        if merged and (uwidth(merged[-1]) < 5.5 or uwidth(c) < 4.5) and uwidth(merged[-1]) + uwidth(c) + 0.3 <= cap * 1.15:
            merged[-1] = merged[-1] + [Unit(" ", None, None, kind="space")] + c
        else:
            merged.append(c)
    cues: list[list[Unit]] = []
    for c in merged:
        cues.extend(split_into_cues(c, cap, max_lines))
    return cues


# ----------------------------------------------------------------------------
# 时间轴：词边界优先
# ----------------------------------------------------------------------------
def char_times(narration: str, speech_ms: int, words: list[WordTiming] | None) -> tuple[list[tuple[float, float]], bool]:
    """每个字符在本镜口播内的 (start_ms, end_ms)；返回 (时间表, 是否来自真实词边界)。"""
    n = len(narration)
    times: list[tuple[float, float] | None] = [None] * n
    if words:
        low = narration.lower()
        cursor, matched = 0, 0
        for w in words:
            t = w.text
            if not t.strip():
                continue
            i = narration.find(t, cursor)
            if i < 0:
                i = low.find(t.lower(), cursor)
            if i < 0 or i - cursor > 14:
                continue  # 个别词对不上：跳过，不拖垮整句
            dur = max(w.end_ms - w.start_ms, 1.0)
            for j in range(len(t)):
                times[i + j] = (w.start_ms + dur * j / len(t), w.start_ms + dur * (j + 1) / len(t))
            cursor = i + len(t)
            matched += 1
        if matched >= max(1, int(len(words) * 0.6)):
            known = [i for i, t in enumerate(times) if t is not None]
            for gap_lo, gap_hi in _gaps(times, known, n):
                lo = times[gap_lo - 1][1] if gap_lo > 0 and times[gap_lo - 1] else 0.0
                hi = times[gap_hi][0] if gap_hi < n and times[gap_hi] else float(speech_ms)
                span = max(hi - lo, 0.0)
                cnt = gap_hi - gap_lo
                for k in range(cnt):
                    times[gap_lo + k] = (lo + span * k / cnt, lo + span * (k + 1) / cnt)
            cap_t = float(speech_ms)
            return [(min(a, cap_t), min(b, cap_t)) for a, b in times], True  # type: ignore[misc]
    # 兜底：按权重估计
    weights = []
    for ch in narration:
        if ch in "，,、":
            w = 0.55
        elif ch in "。.？?！!":
            w = 0.9
        elif ch in "；;：:":
            w = 0.6
        elif ch.isspace():
            w = 0.0
        elif ord(ch) < 128:
            w = 0.9 if ch.isdigit() else 0.45
        else:
            w = 1.0
        weights.append(w)
    lead = min(90.0, speech_ms * 0.05)
    tail = min(60.0, speech_ms * 0.04)
    total = sum(weights) or 1.0
    span = max(speech_ms - lead - tail, 1.0)
    out, acc = [], 0.0
    for w in weights:
        a = lead + span * acc / total
        acc += w
        out.append((a, lead + span * acc / total))
    return out, False


def _gaps(times: list[Any], known: list[int], n: int) -> list[tuple[int, int]]:
    gaps: list[tuple[int, int]] = []
    i = 0
    while i < n:
        if times[i] is None:
            j = i
            while j < n and times[j] is None:
                j += 1
            gaps.append((i, j))
            i = j
        else:
            i += 1
    return gaps


def time_cues(
    scene_id: str,
    narration: str,
    cue_units: list[list[Unit]],
    *,
    scene_start_ms: int,
    speech_ms: int,
    duration_ms: int,
    words: list[WordTiming] | None,
    cap: float,
    max_lines: int,
) -> list[Cue]:
    ct, _ = char_times(narration, speech_ms, words)
    cues: list[Cue] = []
    for units in cue_units:
        real = [u for u in units if u.start is not None]
        a = ct[real[0].start][0]  # type: ignore[index]
        b = ct[real[-1].end - 1][1]  # type: ignore[operator]
        cue = Cue(scene_id=scene_id, units=units, lines=wrap_lines(units, cap, max_lines))
        cue.start_ms, cue.end_ms = int(round(a)), int(round(b))
        cue.word_ms = float(a)
        cues.append(cue)
    for i, cue in enumerate(cues):
        nxt = cues[i + 1].start_ms if i + 1 < len(cues) else None
        hold_to = cue.end_ms + HOLD_AFTER_MS
        if nxt is not None:
            # 句间停顿只延长上一条的结尾；下一条的起点保持词边界真值
            cue.end_ms = min(nxt, max(cue.start_ms + MIN_SHOW_MS, hold_to))
        else:
            cue.end_ms = min(duration_ms, max(cue.start_ms + MIN_SHOW_MS, hold_to))
        cue.end_ms = max(cue.end_ms, cue.start_ms + 120)
        cue.start_ms += scene_start_ms
        cue.end_ms += scene_start_ms
        cue.word_ms += scene_start_ms
    return cues


def neutral_scene_cues(
    scene: SceneSpec,
    *,
    speech_ms: int,
    words: list[WordTiming] | None,
    start_ms: int,
    duration_ms: int,
    cap: float = 22.0,
    max_lines: int = 2,
) -> list[dict[str, Any]]:
    """manifest 里与画幅无关的参考字幕（横屏默认参数）。"""
    units = segment_scene(scene.narration, scene.highlight_words, cap, max_lines)
    cues = time_cues(scene.id, scene.narration, units, scene_start_ms=start_ms, speech_ms=speech_ms,
                     duration_ms=duration_ms, words=words, cap=cap, max_lines=max_lines)
    return [
        {"index": i, "text": c.flat, "lines": [("".join(u.text for u in ln)) for ln in c.lines],
         "start_ms": c.start_ms, "end_ms": c.end_ms, "word_start_ms": round(c.word_ms, 1)}
        for i, c in enumerate(cues)
    ]


def build_aspect_cues(sb: Storyboard, manifest: dict[str, Any], aspect: str) -> list[Cue]:
    """基于 manifest 的真实词边界，为指定画幅构建全部字幕条目。"""
    cfg = sb.subtitle
    cap = float(cfg.max_chars_per_line(aspect))
    max_lines = cfg.max_lines
    out: list[Cue] = []
    for sc in manifest["scenes"]:
        words = [WordTiming(w["text"], float(w["start_ms"]), float(w["end_ms"])) for w in sc.get("words") or []] or None
        units = segment_scene(sc["narration"], sc.get("highlight_words") or [], cap, max_lines)
        out.extend(
            time_cues(sc["id"], sc["narration"], units, scene_start_ms=int(sc["start_ms"]), speech_ms=int(sc["speech_ms"]),
                      duration_ms=int(sc["duration_ms"]), words=words, cap=cap, max_lines=max_lines)
        )
    for i, c in enumerate(out):
        c.index = i
    return out


# ----------------------------------------------------------------------------
# 颜色
# ----------------------------------------------------------------------------
def parse_color(s: str, default_alpha: float = 1.0) -> tuple[int, int, int, int]:
    """返回 (R, G, B, A)，A 为 0..255。"""
    t = s.strip()
    m = re.match(r"^#([0-9a-fA-F]{6})([0-9a-fA-F]{2})?$", t)
    if m:
        h = m.group(1)
        a = int(m.group(2), 16) if m.group(2) else int(round(default_alpha * 255))
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a
    m = re.match(r"^#([0-9a-fA-F]{3})$", t)
    if m:
        h = m.group(1)
        return int(h[0] * 2, 16), int(h[1] * 2, 16), int(h[2] * 2, 16), int(round(default_alpha * 255))
    m = re.match(r"^rgba?\(\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*(?:,\s*([\d.]+)\s*)?\)$", t, re.I)
    if m:
        af = float(m.group(4)) if m.group(4) else default_alpha
        a = int(round(af * 255 if af <= 1.0 else af))
        return tuple(max(0, min(255, int(round(float(m.group(i)))))) for i in (1, 2, 3)) + (max(0, min(255, a)),)  # type: ignore[return-value]
    raise StudioError(f"无法解析颜色值 {s!r}", hint="使用 #RRGGBB、#RGB 或 rgba(r, g, b, a)")


# ----------------------------------------------------------------------------
# 卡片样式 / 渲染（PIL 延迟导入）
# ----------------------------------------------------------------------------
@dataclass
class SubStyle:
    aspect: str
    width: int
    height: int
    font_px: int
    min_font_px: int
    outline_px: int
    cap: float
    max_lines: int
    safe_x: int
    safe_bottom: int
    top_clear: int
    avoid_gap: int
    color: tuple[int, int, int, int]
    hl_color: tuple[int, int, int, int]
    box: tuple[int, int, int, int]


def make_style(cfg: SubtitleConfig, aspect: str) -> SubStyle:
    w, h = ASPECT_DIMENSIONS[aspect]
    fs = cfg.font_px(aspect)
    return SubStyle(
        aspect=aspect, width=w, height=h, font_px=fs, min_font_px=min(cfg.min_font_size, fs),
        outline_px=max(0, int(round(cfg.outline * fs / max(cfg.font_size, 1)))),
        cap=float(cfg.max_chars_per_line(aspect)), max_lines=cfg.max_lines,
        safe_x=cfg.safe_margin_x(aspect), safe_bottom=cfg.safe_margin_bottom(aspect),
        top_clear=cfg.top_clearance, avoid_gap=cfg.avoid_gap,
        color=parse_color(cfg.color), hl_color=parse_color(cfg.highlight_color), box=parse_color(cfg.box_color, 0.82),
    )


def find_font() -> tuple[str, int, str]:
    """返回 (路径, ttc 序号, 字体族名)；找不到则抛出带修复提示的错误。"""
    util.require_pkg("PIL", "pillow")
    from PIL import ImageFont

    for path, idx in util.font_candidates():
        try:
            f = ImageFont.truetype(path, 40, index=idx)
            return path, idx, f.getname()[0]
        except Exception:  # noqa: BLE001
            continue
    raise ComposeError(
        "找不到可用的中文字体，无法渲染字幕",
        hint="macOS 自带 Hiragino Sans GB；Linux 请 `apt install fonts-noto-cjk`；或设置 W2V_FONT_PATH 指向 TTF/OTF/TTC",
    )


@functools.lru_cache(maxsize=64)
def _font(path: str, index: int, size: int):  # noqa: ANN202
    from PIL import ImageFont

    return ImageFont.truetype(path, size, index=index)


SS = 2  # 超采样倍数
ALPHA_VISIBLE = 8  # 可见像素判定：alpha ≥ 8（含柔和软阴影）


@dataclass
class Card:
    cue: Cue
    png: Path
    lines: list[list[Unit]]
    font_px: int
    w: int  # 位图（已裁到可见边界）尺寸
    h: int
    box_x: int  # 底框在位图内的位置
    box_y: int
    box_w: int
    box_h: int
    wrapped: bool = False  # 是否发生了超长标识软折行


def _runs(line: list[Unit]) -> list[tuple[str, bool]]:
    runs: list[tuple[str, bool]] = []
    for u in line:
        if runs and runs[-1][1] == u.hl:
            runs[-1] = (runs[-1][0] + u.text, u.hl)
        else:
            runs.append((u.text, u.hl))
    return runs


def _line_len(font, line: list[Unit]) -> float:  # noqa: ANN001
    return sum(font.getlength(t) for t, _ in _runs(line)) / SS


def _soft_wrap(font, lines: list[list[Unit]], limit: float) -> tuple[list[list[Unit]], bool]:  # noqa: ANN001
    """把宽度超过 limit 的行按像素软折行（原子单元也允许在字符间断开，优先在分隔符后断）。"""
    out: list[list[Unit]] = []
    changed = False
    for line in lines:
        if _line_len(font, line) <= limit:
            out.append(line)
            continue
        changed = True
        chars: list[Unit] = []  # 逐字符展开，保留高亮标记
        for u in line:
            if u.kind == "space":
                chars.append(Unit(" ", None, None, u.hl, "space"))
            else:
                chars.extend(Unit(ch, None, None, u.hl, "char") for ch in u.text)
        cur: list[Unit] = []
        for ch in chars:
            trial = cur + [ch]
            if cur and _line_len(font, trial) > limit:
                # 优先在最近的分隔符后断开（回退不超过当前行 30%）
                cut = None
                for k in range(len(cur) - 1, max(0, int(len(cur) * 0.7)) - 1, -1):
                    if cur[k].text in "-_./:,;:& /" or cur[k].kind == "space":
                        cut = k + 1
                        break
                if cut and cut < len(cur):
                    out.append(_trim(cur[:cut]))
                    cur = cur[cut:] + [ch]
                else:
                    out.append(_trim(cur))
                    cur = [ch]
            else:
                cur.append(ch)
        if cur:
            out.append(_trim(cur))
    return [l for l in out if l], changed


def _fit(lines: list[list[Unit]], style: SubStyle, text_limit: float, font_path: str, font_idx: int) -> tuple[list[list[Unit]], int, bool]:
    """先缩字号；缩到最小字号仍放不下 → 软折行。返回 (行, 字号, 是否软折行)。"""
    fs = style.font_px
    while fs >= style.min_font_px:
        font = _font(font_path, font_idx, fs * SS)
        if max(_line_len(font, l) for l in lines) <= text_limit:
            return lines, fs, False
        fs -= 2
    fs = style.min_font_px
    font = _font(font_path, font_idx, fs * SS)
    new_lines, changed = _soft_wrap(font, lines, text_limit)
    return new_lines, fs, changed


def _render(lines: list[list[Unit]], style: SubStyle, fs: int, font_path: str, font_idx: int, out_png: Path) -> tuple[int, int, int, int, int, int]:
    """渲染并裁到 alpha≥8 的可见边界。返回 (w, h, box_x, box_y, box_w, box_h)。"""
    from PIL import Image, ImageDraw, ImageFilter

    font = _font(font_path, font_idx, fs * SS)
    stroke = max(0, int(round(style.outline_px * fs / max(style.font_px, 1)))) * SS
    pad_x, pad_y = int(fs * 0.66 * SS), int(fs * 0.36 * SS)
    runs_per_line = [_runs(l) for l in lines]
    line_w = [sum(font.getlength(t) for t, _ in r) for r in runs_per_line]
    asc, desc = font.getmetrics()
    line_h = int((asc + desc) * 1.1)
    box_w = int(max(line_w) + 2 * pad_x + 2 * stroke)
    box_h = int(line_h * len(lines) + 2 * pad_y + 2 * stroke)
    margin = 48 * SS
    cw, ch = box_w + 2 * margin, box_h + 2 * margin
    layer = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    radius = int(min(box_h / 2, fs * SS * 0.5))
    sh = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((margin, margin + 5 * SS, margin + box_w, margin + box_h + 5 * SS), radius, fill=(0, 0, 0, 118))
    layer = Image.alpha_composite(layer, sh.filter(ImageFilter.GaussianBlur(8 * SS)))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle((margin, margin, margin + box_w, margin + box_h), radius, fill=style.box)
    d.rounded_rectangle((margin, margin, margin + box_w, margin + box_h), radius, outline=(148, 163, 184, 70), width=max(1, SS))
    draw: list[tuple[float, float, str, bool]] = []
    for li, runs in enumerate(runs_per_line):
        x = margin + (box_w - line_w[li]) / 2
        y = margin + pad_y + stroke + li * line_h + asc * 1.02
        for text, hl in runs:
            draw.append((x, y, text, hl))
            x += font.getlength(text)
    if stroke:
        for x, y, text, _ in draw:
            d.text((x, y), text, font=font, fill=(6, 10, 22, 255), anchor="ls", stroke_width=stroke, stroke_fill=(6, 10, 22, 240))
    for x, y, text, hl in draw:
        d.text((x, y), text, font=font, fill=style.hl_color if hl else style.color, anchor="ls")
    img = layer.resize((cw // SS, ch // SS), Image.LANCZOS)
    alpha = img.getchannel("A").point(lambda v: 255 if v >= ALPHA_VISIBLE else 0)
    bbox = alpha.getbbox()
    if bbox is None:
        raise ComposeError("字幕卡片渲染为空（无可见像素）")
    img = img.crop(bbox)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png)
    bx = margin // SS - bbox[0]
    by = margin // SS - bbox[1]
    return img.width, img.height, bx, by, box_w // SS, box_h // SS


def render_cards(cues: list[Cue], style: SubStyle, cards_dir: Path) -> list[Card]:
    """渲染全部字幕卡片，并保证「可见像素（含 alpha≥8 软阴影）」宽度 ≤ vw - 2*safe_x。"""
    util.require_pkg("PIL", "pillow")
    font_path, font_idx, _ = find_font()
    if cards_dir.exists():
        for old in cards_dir.glob("cue-*.png"):
            old.unlink()
    cards_dir.mkdir(parents=True, exist_ok=True)
    avail = style.width - 2 * style.safe_x
    cards: list[Card] = []
    for cue in cues:
        png = cards_dir / f"cue-{cue.index:03d}.png"
        pad_x = style.font_px * 0.66
        shadow_ext = 20.0  # 首次估计，渲染后按实测修正
        lines0 = [l for l in cue.lines if l]
        for attempt in range(8):
            text_limit = avail - 2 * (pad_x + style.outline_px) - 2 * shadow_ext
            if text_limit < 40:
                raise ComposeError(f"安全区过窄（可用宽度 {avail}px），无法排版字幕 cue#{cue.index}")
            lines, fs, wrapped = _fit(lines0, style, text_limit, font_path, font_idx)
            w, h, bx, by, bw, bh = _render(lines, style, fs, font_path, font_idx, png)
            if w <= avail:
                break
            shadow_ext += (w - avail) / 2 + 1  # 视觉宽度超出：收窄文字区再试
        else:
            raise ComposeError(
                f"字幕 cue#{cue.index} 在安全区内无法排版（可见宽度 {w}px > {avail}px）：{cue.flat[:40]}…",
                hint="缩短该句口播，或调大 subtitle.safe_margin / 减小 subtitle.min_font_size",
            )
        cards.append(Card(cue, png, lines, fs, w, h, bx, by, bw, bh, wrapped))
    return cards


# ----------------------------------------------------------------------------
# 聚光避让
# ----------------------------------------------------------------------------
@dataclass
class Segment:
    start_ms: int
    end_ms: int
    y: int
    moved: bool = False


@dataclass
class Placement:
    card: Card
    x: int
    y_default: int
    segments: list[Segment]
    unresolved: list[dict[str, Any]] = field(default_factory=list)

    @property
    def rect(self) -> tuple[int, int, int, int]:
        return (self.x, self.y_default, self.card.w, self.card.h)


def _overlap(a: tuple[float, float, float, float], b: tuple[float, float, float, float], gap: float) -> bool:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return not (ax + aw + gap <= bx or bx + bw + gap <= ax or ay + ah + gap <= by or by + bh + gap <= ay)


def _overlap_area(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    return max(0.0, min(ax + aw, bx + bw) - max(ax, bx)) * max(0.0, min(ay + ah, by + bh) - max(ay, by))


BLEND_S = 0.15  # 避让位移的平滑过渡
SPOT_LEAD_MS = 160
SPOT_TAIL_MS = 260


def choose_y(card: Card, x: int, y_default: int, active: list[dict[str, Any]], style: SubStyle) -> tuple[int, bool]:
    """在不遮挡所有生效聚光矩形（间距 ≥ avoid_gap）的前提下，选离默认位置最近的安全高度。"""
    if not active:
        return y_default, True
    gap = style.avoid_gap
    bottom_limit = style.height - style.safe_bottom
    cands = {y_default, style.top_clear}
    for s in active:
        sx, sy, sw, sh = s["rect"]
        cands.add(int(sy - gap - card.h))
        cands.add(int(sy + sh + gap))
    best, best_d = None, 1e18
    for y in sorted(cands):
        if y < style.top_clear or y + card.h > bottom_limit:
            continue
        rect = (x, y, card.w, card.h)
        if any(_overlap(rect, tuple(s["rect"]), gap) for s in active):
            continue
        if abs(y - y_default) < best_d:
            best, best_d = y, abs(y - y_default)
    if best is not None:
        return best, True
    # 无完全安全位置：取总重叠面积最小者，并报告
    def area(y: int) -> float:
        return sum(_overlap_area((x, y, card.w, card.h), tuple(s["rect"])) for s in active)

    legal = [y for y in cands if style.top_clear <= y <= bottom_limit - card.h] or [y_default]
    return min(legal, key=lambda y: (area(y), abs(y - y_default))), False


def plan_placements(cards: list[Card], spots: list[dict[str, Any]], style: SubStyle) -> list[Placement]:
    """为每张卡片生成「时间片 → 纵向位置」，聚光窗口内自动避让。"""
    out: list[Placement] = []
    for card in cards:
        x = (style.width - card.w) // 2
        y_def = style.height - style.safe_bottom - card.h
        c0, c1 = card.cue.start_ms, card.cue.end_ms
        rel = []
        for s in spots:
            a, b = int(s["t0_ms"]) - SPOT_LEAD_MS, int(s["t1_ms"]) + SPOT_TAIL_MS
            if b > c0 and a < c1:
                rel.append({**s, "_a": a, "_b": b})
        cuts = sorted({c0, c1, *[min(max(r["_a"], c0), c1) for r in rel], *[min(max(r["_b"], c0), c1) for r in rel]})
        segs: list[Segment] = []
        unresolved: list[dict[str, Any]] = []
        for lo, hi in zip(cuts, cuts[1:]):
            if hi <= lo:
                continue
            active = [r for r in rel if r["_a"] < hi and r["_b"] > lo]
            y, ok_ = choose_y(card, x, y_def, active, style)
            if not ok_:
                unresolved.append({"cue": card.cue.index, "t0_ms": lo, "t1_ms": hi, "spots": [a.get("label") for a in active]})
            if segs and segs[-1].y == y:
                segs[-1].end_ms = hi
            else:
                segs.append(Segment(lo, hi, y, moved=(y != y_def)))
        if not segs:
            segs = [Segment(c0, c1, y_def)]
        out.append(Placement(card, x, y_def, segs, unresolved))
    return out


def y_expression(pl: Placement) -> str:
    """ffmpeg overlay 的 y 表达式：默认高度 + 各次位移的 0.15s 线性过渡（eval=frame）。"""
    segs = pl.segments
    expr = str(segs[0].y)
    for prev, cur in zip(segs, segs[1:]):
        delta = cur.y - prev.y
        if delta:
            t = cur.start_ms / 1000.0
            expr += f"+({delta})*clip((t-{t:.3f})/{BLEND_S},0,1)"
    return expr


# ----------------------------------------------------------------------------
# .ass 输出（与 PNG 管线使用同一套断行/位置）
# ----------------------------------------------------------------------------
def _ass_time(ms: int) -> str:
    cs = int(round(ms / 10))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, c = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{c:02d}"


def _bgr(c: tuple[int, int, int, int]) -> str:
    return f"{c[2]:02X}{c[1]:02X}{c[0]:02X}"


def write_ass(path: Path, placements: list[Placement], style: SubStyle, font_name: str, title: str) -> None:
    hl, nm = f"&H{_bgr(style.hl_color)}&", f"&H{_bgr(style.color)}&"
    back = f"&H{255 - style.box[3]:02X}{_bgr(style.box)}"
    head = [
        "[Script Info]", f"Title: {title} ({style.aspect})", "ScriptType: v4.00+",
        f"PlayResX: {style.width}", f"PlayResY: {style.height}", "WrapStyle: 2", "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, "
        "StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        # BorderStyle=3：不透明底框；Outline 即框的内边距，OutlineColour 即框色（含透明度）
        f"Style: Default,{font_name},{style.font_px},&H00{_bgr(style.color)},&H00{_bgr(style.color)},"
        f"{back},&H00000000,-1,0,0,0,100,100,0,0,3,{max(10, style.font_px // 4)},0,2,{style.safe_x},{style.safe_x},{style.safe_bottom},1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    body: list[str] = []
    for pl in placements:
        rows = []
        for ln in pl.card.lines:
            parts, last_hl = [], False
            for u in ln:
                if u.hl and not last_hl:
                    parts.append("{\\c" + hl + "}")
                elif not u.hl and last_hl:
                    parts.append("{\\c" + nm + "}")
                last_hl = u.hl
                parts.append(u.text.replace("\\", "＼").replace("{", "（").replace("}", "）"))
            if last_hl:
                parts.append("{\\c" + nm + "}")
            rows.append("".join(parts))
        text = "\\N".join(rows)
        fs_tag = f"\\fs{pl.card.font_px}" if pl.card.font_px != style.font_px else ""
        for seg in pl.segments:
            tags = fs_tag
            if seg.moved:
                tags += f"\\an2\\pos({style.width // 2},{seg.y + pl.card.h})"
            prefix = "{" + tags + "}" if tags else ""
            body.append(f"Dialogue: 0,{_ass_time(seg.start_ms)},{_ass_time(seg.end_ms)},Default,,0,0,0,,{prefix}{text}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(head + body) + "\n", encoding="utf-8")
