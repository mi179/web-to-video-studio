"""阶段 2：Playwright 无头演播层（零靶标硬编码）。

* ``Stage.dry_run``：瞬时跑完 theme_init + 全部动作，逐动作输出 ok/warn/fail，并做「可信交互」校验：
  disabled / 被遮挡无法真实点击 → 失败（精确定位 scene.id、动作序号、选择器、原因）；
  固定栏遮挡时先滚动换点再真实点击；仅当动作声明 ``"allow_js_click": true`` 才降级为 DOM click() 并记入报告。
* ``Stage.record``：CDP screencast 采帧 → 以显式起拍时刻为原点按 1/30s 网格采样保持 → 管道喂给 ffmpeg 编码。
  起拍相对屏幕流起点的偏移 ``lead_in_ms``、首帧新鲜度、逐镜实际起止/动作起止都写入报告；
  每镜按「必需动作预算」调度：负载高时按比例压缩 wait / 光标飞行 / 聚光驻留，超出预算则指名具体动作。
* window.__DIRECTOR__：hello/ready 握手、命令、生命周期钩子、getAnchor 全部有界超时，
  缺方法/失败/异常/超时 → ``fallback`` 保证且仅执行一次。
* 每次 spotlight 的屏幕像素矩形与时间区间写入 ``spotlights``，阶段 3 据此做字幕避让。
"""

from __future__ import annotations

import asyncio
import base64
import math
import queue
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from . import util
from .errors import ActionError, StudioError
from .schema import ASPECT_DIMENSIONS, ActionSpec, SceneSpec, Storyboard
from .util import FPS

OVERLAY_JS = Path(__file__).with_name("overlay.js")
END_RESERVE_MS = 200  # 每镜末尾保留，避免动作恰好压线
MAX_GAP_MS = 1500
FIRST_GAP_MS = 600
PREFOCUS_RESERVE = (500.0, 120.0)  # 动作间隙的前瞻构图滚动：(标称, 最低) 耗时
BROWSER_ARGS = [
    "--hide-scrollbars", "--force-device-scale-factor=1", "--disable-renderer-backgrounding",
    "--disable-background-timer-throttling", "--disable-backgrounding-occluded-windows",
    "--autoplay-policy=no-user-gesture-required", "--disable-features=TranslateUI",
]
HOOKS_SCENE_ENTER = ["onSceneEnter", "onStageEnter", "onSceneStart"]
HOOKS_SCENE_EXIT = ["onSceneExit", "onStageExit", "onSceneEnd"]
HOOKS_REC_START = ["onRecordStart"]
HOOKS_REC_STOP = ["onRecordStop", "onRecordEnd"]


# ----------------------------------------------------------------------------
# 浏览器
# ----------------------------------------------------------------------------
async def launch_browser(pw: Any, headless: bool = True) -> tuple[Any, str]:
    """优先 chrome → 回退 msedge → 默认 chromium。返回 (browser, 通道名)。"""
    errors: list[str] = []
    for channel in ("chrome", "msedge", None):
        try:
            kwargs: dict[str, Any] = {"headless": headless, "args": BROWSER_ARGS}
            if channel:
                kwargs["channel"] = channel
            return await pw.chromium.launch(**kwargs), (channel or "chromium")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{channel or 'chromium'}: {str(exc).strip().splitlines()[0][:120]}")
    raise StudioError(
        "无法启动任何 Chromium 内核浏览器：\n    " + "\n    ".join(errors),
        hint="安装 Chrome 或 Edge；或执行 `python -m playwright install chromium`（先 export PLAYWRIGHT_BROWSERS_PATH）",
    )


# ----------------------------------------------------------------------------
# 调度：每个动作的 (标称耗时, 最低耗时)，用于预算压缩
# ----------------------------------------------------------------------------
def action_cost(a: ActionSpec) -> tuple[float, float]:
    t = a.type
    if t == "click":
        return 950.0, 330.0
    if t == "hover":
        return 1050.0, 260.0
    if t == "scrollIntoView":
        return 800.0, 120.0
    if t == "wait":
        ms = float(a.ms or 0)
        return ms, min(ms, 80.0)
    if t == "eval":
        return 120.0, 60.0
    if t == "spotlight":
        d = float(a.duration_ms if a.duration_ms is not None else 1500)
        return d + 550.0, min(d, 450.0) + 300.0
    if t == "director":
        return 800.0, 200.0
    return 300.0, 100.0


@dataclass
class Pace:
    """scale=1 标称节奏；0 最低耗时；instant=True 瞬时（dry-run / theme_init）。"""

    scale: float = 1.0
    visuals: bool = True
    instant: bool = False

    def ms(self, nominal: float, minimum: float = 0.0) -> float:
        if self.instant:
            return 0.0
        minimum = min(minimum, nominal)
        return minimum + (nominal - minimum) * max(0.0, min(1.0, self.scale))


# ----------------------------------------------------------------------------
# 屏幕流 → 30fps 恒定帧率（显式起拍标零）
# ----------------------------------------------------------------------------
class ScreencastRecorder:
    """CDP screencast 采帧 → 以 t0 为原点按 1/fps 网格「采样保持」→ 管道喂给 ffmpeg 编码。"""

    def __init__(self, cdp: Any, out_path: Path, width: int, height: int, fps: int = FPS):
        self.cdp, self.out_path, self.w, self.h, self.fps = cdp, out_path, width, height, fps
        self.t0: float | None = None
        self.prev: tuple[float, bytes] | None = None
        self.first_ts: float | None = None
        self.last_ts: float | None = None
        self.zero_frame_ts: float | None = None
        self.k = 0
        self.max_ticks = 10**9
        self.frames_seen = 0
        self._q: queue.Queue = queue.Queue(maxsize=1800)
        self._proc: subprocess.Popen | None = None
        self._writer: threading.Thread | None = None
        self._first = asyncio.Event()
        self._err: Exception | None = None

    async def start(self) -> None:
        vf = "format=rgb24,scale=out_color_matrix=bt709:out_range=tv:flags=accurate_rnd+full_chroma_int,format=yuv420p"
        cmd = [
            util.find_bin("ffmpeg"), "-y", "-v", "error", "-f", "image2pipe", "-framerate", str(self.fps), "-c:v", "mjpeg",
            "-i", "-", "-an", "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-g", str(self.fps),
            "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-color_range", "tv", "-r", str(self.fps), "-movflags", "+faststart", str(self.out_path),
        ]
        self._proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE)
        self._writer = threading.Thread(target=self._write_loop, daemon=True)
        self._writer.start()
        self.cdp.on("Page.screencastFrame", lambda ev: asyncio.ensure_future(self._on_frame(ev)))
        await self.cdp.send(
            "Page.startScreencast",
            {"format": "jpeg", "quality": 92, "everyNthFrame": 2, "maxWidth": self.w, "maxHeight": self.h},
        )
        try:
            await asyncio.wait_for(self._first.wait(), 8)
        except asyncio.TimeoutError as exc:
            raise StudioError("浏览器 8 秒内没有产出任何屏幕帧（screencast 未启动）", hint="检查浏览器是否 headless 且页面已加载") from exc

    def _write_loop(self) -> None:
        assert self._proc and self._proc.stdin
        try:
            while True:
                data = self._q.get()
                if data is None:
                    break
                self._proc.stdin.write(data)
        except Exception as exc:  # noqa: BLE001  管道断了（ffmpeg 异常退出）
            self._err = exc
        finally:
            try:
                self._proc.stdin.close()
            except Exception:  # noqa: BLE001
                pass

    async def _on_frame(self, ev: dict) -> None:
        try:
            await self.cdp.send("Page.screencastFrameAck", {"sessionId": ev["sessionId"]})
        except Exception:  # noqa: BLE001
            return
        ts = float(ev["metadata"]["timestamp"])
        data = base64.b64decode(ev["data"])
        self.frames_seen += 1
        self.last_ts = ts
        if self.first_ts is None:
            self.first_ts = ts
            self._first.set()
        if self.t0 is not None:
            self._emit_until(ts)
        self.prev = (ts, data)

    def _emit_until(self, ts: float) -> None:
        """补齐所有时间点 < ts 的网格帧（用上一帧保持）。"""
        if self.prev is None or self.t0 is None:
            return
        while self.k < self.max_ticks and self.t0 + self.k / self.fps < ts:
            self._q.put(self.prev[1])
            self.k += 1

    def mark_zero(self, t0_wall: float, total_ms: int) -> None:
        """★ 显式起拍标零：此刻起的第 0 个网格帧就是成片第 0 毫秒。"""
        self.t0 = t0_wall
        self.zero_frame_ts = self.prev[0] if self.prev else None
        self.max_ticks = int(math.ceil(total_ms / 1000 * self.fps))

    async def finish(self) -> dict[str, Any]:
        await asyncio.sleep(0.2)  # 等最后几帧到达
        try:
            await self.cdp.send("Page.stopScreencast")
        except Exception:  # noqa: BLE001
            pass
        if self.prev is not None:
            while self.k < self.max_ticks:
                self._q.put(self.prev[1])
                self.k += 1
        self._q.put(None)
        await asyncio.to_thread(self._writer.join)  # type: ignore[union-attr]
        assert self._proc
        stderr = await asyncio.to_thread(lambda: self._proc.stderr.read().decode("utf-8", "ignore"))  # type: ignore[union-attr]
        rc = await asyncio.to_thread(self._proc.wait)
        if rc != 0 or self._err:
            raise StudioError(f"录屏编码失败（ffmpeg 退出码 {rc}）：{stderr.strip()[-300:] or self._err}")
        return {"ticks": self.k, "frames_seen": self.frames_seen}

    def abort(self) -> None:
        try:
            self._q.put_nowait(None)
        except queue.Full:
            pass
        if self._proc and self._proc.poll() is None:
            self._proc.kill()


# ----------------------------------------------------------------------------
# 舞台
# ----------------------------------------------------------------------------
@dataclass
class Target:
    handle: Any = None  # ElementHandle
    rect: dict[str, float] | None = None  # 锚点矩形 {x,y,width,height}（视口坐标）
    note: str = ""


class Stage:
    def __init__(self, sb: Storyboard, aspect: str, *, mode: str = "dry", verbose: bool = False, log: Callable[[str], None] | None = None):
        util.setup_env()
        self.sb = sb
        self.aspect = aspect
        self.vw, self.vh = ASPECT_DIMENSIONS[aspect]
        self.verbose = verbose
        self.log = log or util.info
        self.pw = self.browser = self.ctx = self.page = self.cdp = None
        self.channel = ""
        self.cx, self.cy = self.vw * 0.8, self.vh * 0.7
        self.page_errors: list[str] = []
        self.director_state = "absent"
        self.handshake: dict[str, Any] = {"status": "absent"}
        self.director_calls: list[dict[str, Any]] = []
        self.hook_log: list[dict[str, Any]] = []
        self.js_clicks: list[dict[str, Any]] = []
        self.warnings: list[str] = []
        self.notes: list[str] = []
        self.spots: list[dict[str, Any]] = []
        self.action_log: list[dict[str, Any]] = []
        self.mode = mode
        self.t0_mono = 0.0
        self.deadline_mono: float | None = None  # 当前分镜的硬截止（record 模式），动作据此自我截短
        self.scene_id = "theme_init"
        self.resolve_timeout_ms = float(sb.stage.resolve_timeout_ms)
        self.scroll_cfg = {
            "top": sb.stage.scroll_top_px,
            "bottomReserve": sb.subtitle.safe_margin_bottom(aspect) + sb.stage.scroll_bottom_reserve_px,
        }

    # -- 生命周期 -------------------------------------------------------------
    async def open(self) -> None:
        util.require_pkg("playwright", "playwright")
        from playwright.async_api import async_playwright

        self.pw = await async_playwright().start()
        self.browser, self.channel = await launch_browser(self.pw)
        self.ctx = await self.browser.new_context(
            viewport={"width": self.vw, "height": self.vh}, device_scale_factor=1, locale="zh-CN",
            bypass_csp=True, ignore_https_errors=True,
        )
        await self.ctx.add_init_script(path=str(OVERLAY_JS))
        self.page = await self.ctx.new_page()
        self.page.on("pageerror", lambda e: self.page_errors.append(str(e)[:200]))
        self.page.on("dialog", lambda d: asyncio.ensure_future(d.accept()))
        try:
            await self.page.goto(self.sb.target_url, wait_until="load", timeout=45000)
        except Exception as exc:  # noqa: BLE001
            raise StudioError(
                f"打开目标页面失败：{self.sb.target_url}\n    {str(exc).strip().splitlines()[0]}",
                hint="检查 `target` 路径/URL 是否可访问",
            ) from exc
        if not await self.page.evaluate("!!(window.__W2V__ && window.__W2V__.installed)"):
            await self.page.evaluate(OVERLAY_JS.read_text(encoding="utf-8"))
        await self.page.evaluate("window.__W2V__.install()")
        await self.page.evaluate("document.fonts ? document.fonts.ready.then(() => true) : true")
        await asyncio.sleep(self.sb.stage.settle_ms / 1000)
        present = await self.page.evaluate("!!window.__DIRECTOR__ && typeof window.__DIRECTOR__ === 'object'")
        self.director_state = "present" if present else "absent"
        if present:  # 能力协商 + 等待页面声明 ready（有界）
            ready_ms = self.sb.stage.ready_timeout_ms
            ctx = {
                "engine": "w2v", "contract": 1, "mode": "record" if self.mode == "record" else "dry-run", "aspect": self.aspect,
                "viewport": {"width": self.vw, "height": self.vh}, "fps": FPS, "timeScale": 1,
            }
            try:
                self.handshake = await asyncio.wait_for(
                    self.page.evaluate("([c, t]) => window.__W2V__.handshake(c, t)", [ctx, ready_ms]), ready_ms / 1000 + 2.0
                )
            except asyncio.TimeoutError:
                self.handshake = {"status": "timeout", "message": f"握手超过 {ready_ms}ms"}
            if self.handshake.get("status") != "ok":
                self._warn_global(f"页面导演接口握手未通过（{self.handshake.get('status')}: {self.handshake.get('message')}），按降级继续")

    async def close(self) -> None:
        for closer in (getattr(self.browser, "close", None), getattr(self.pw, "stop", None)):
            if closer:
                try:
                    await closer()
                except Exception:  # noqa: BLE001
                    pass

    # -- 小工具 ---------------------------------------------------------------
    def _warn_global(self, msg: str) -> None:
        self.warnings.append(msg)
        util.warn(msg)

    def _warn(self, act: ActionSpec, idx: int, msg: str) -> None:
        text = f"scene.id=`{self.scene_id}` 第 {idx + 1} 个动作 ({act.type}): {msg}"
        self.warnings.append(text)
        if self.verbose or self.mode == "record":
            util.warn(text)

    def _err(self, act: ActionSpec, idx: int, reason: str, *, selector: str | None = None, hint: str | None = None) -> ActionError:
        return ActionError(
            reason, scene_id=self.scene_id, action_index=idx, action_type=act.type,
            selector=selector if selector is not None else (act.selector or (f"anchor:{act.anchor}" if act.anchor else None)), hint=hint,
        )

    async def _frames(self, n: int = 2) -> None:
        await self.page.evaluate(
            "n => new Promise(r => { const k = () => (--n <= 0 ? r() : requestAnimationFrame(k)); requestAnimationFrame(k); })", n
        )

    async def _sleep(self, ms: float) -> None:
        if ms > 0:
            await asyncio.sleep(ms / 1000)

    def _left_ms(self) -> float:
        """距本镜截止还能用的毫秒数（已扣除收尾保留）；dry-run / theme_init 没有截止，返回无穷大。"""
        if self.deadline_mono is None:
            return math.inf
        return (self.deadline_mono - time.monotonic()) * 1000 - END_RESERVE_MS

    async def _sleep_until(self, deadline_mono: float) -> None:
        while True:
            rem = deadline_mono - time.monotonic()
            if rem <= 0:
                return
            await asyncio.sleep(min(rem, 0.04) if rem > 0.05 else rem)

    async def _diagnose(self, selector: str) -> tuple[str, str | None]:
        try:
            total = await self.page.locator(selector).count()
            vis = await self.page.locator(selector).filter(visible=True).count()
        except Exception as exc:  # noqa: BLE001
            return f"选择器无法解析：{str(exc).strip().splitlines()[0][:140]}", "检查 CSS 选择器语法（引号、方括号是否配对）"
        if total == 0:
            return "页面里找不到任何匹配元素（0 个）", "检查选择器拼写；若元素需要前一步点击后才出现，确认前面的动作已触发它"
        if vis == 0:
            return f"匹配到 {total} 个元素但全部不可见（display:none / 尺寸为 0 / 在折叠区内）", "先用前置动作展开/切换到该元素所在的面板"
        return "元素存在但未能在超时内稳定下来", None

    async def _resolve(self, act: ActionSpec, idx: int, selector: str) -> Any:
        """返回 Locator（而非 ElementHandle）：页面重渲染替换节点后，每次调用都会重新定位，不会拿到失效引用。"""
        timeout = float(act.options.get("timeout_ms", act.timeout_ms or self.resolve_timeout_ms))
        loc = self.page.locator(selector).filter(visible=True)
        nth = act.options.get("nth")
        loc = loc.nth(int(nth)) if nth is not None else loc.first
        try:
            h = await loc.element_handle(timeout=timeout)
        except Exception as exc:  # noqa: BLE001
            reason, hint = await self._diagnose(selector)
            if "Timeout" in type(exc).__name__ or "Timeout" in str(exc)[:40]:
                reason = f"{reason}，已等待 {int(timeout)}ms"
            raise self._err(act, idx, reason, selector=selector, hint=hint) from None
        if h is None:
            reason, hint = await self._diagnose(selector)
            raise self._err(act, idx, reason, selector=selector, hint=hint)
        await h.dispose()
        return loc

    async def _ev(self, loc: Any, js: str, arg: Any = None) -> Any:
        """在目标元素上执行页面脚本；元素在操作中消失时给出可读错误。"""
        try:
            return await loc.evaluate(js, arg, timeout=5000) if arg is not None else await loc.evaluate(js, timeout=5000)
        except Exception as exc:  # noqa: BLE001
            raise StudioError(
                f"目标元素在操作过程中消失或不可用：{str(exc).strip().splitlines()[0][:160]}",
                hint="页面在动作之间重新渲染了该区域；在该动作前加一个 wait，或改选更稳定的选择器",
            ) from None

    async def _bounded_call(self, js: str, arg: Any, timeout_ms: float) -> dict[str, Any]:
        """页面端已有界超时；Python 侧再加一层兜底，防止页面彻底卡死。"""
        try:
            return await asyncio.wait_for(self.page.evaluate(js, arg), timeout_ms / 1000 + 1.5)
        except asyncio.TimeoutError:
            return {"status": "timeout", "message": f"页面 {timeout_ms:.0f}ms 内无响应"}
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "message": str(exc).strip().splitlines()[0][:200]}

    # -- 目标获取：选择器 / 语义锚点 --------------------------------------------
    async def _acquire(self, act: ActionSpec, idx: int) -> Target:
        selector = act.selector
        note = ""
        if act.anchor:
            if self.director_state != "present":
                note = f"锚点 {act.anchor!r} 不可用：页面未挂载 window.__DIRECTOR__"
            else:
                timeout = float(act.timeout_ms or self.sb.stage.command_timeout_ms)
                res = await self._bounded_call("([n, t]) => window.__W2V__.anchor(n, t)", [act.anchor, timeout], timeout)
                if res.get("status") == "ok" and res.get("selector"):
                    selector = res["selector"]
                    note = f"锚点 {act.anchor!r} → selector {selector!r}"
                elif res.get("status") == "ok" and res.get("rect"):
                    self.notes.append(f"scene.id=`{self.scene_id}` 第 {idx + 1} 个动作: 锚点 {act.anchor!r} → 矩形")
                    return Target(rect=res["rect"], note=f"锚点 {act.anchor!r} → 矩形")
                else:
                    detail = f"：{res['message']}" if res.get("message") else ""
                    note = f"锚点 {act.anchor!r} 不可用（{res.get('status')}{detail}）"
            if selector is act.selector and act.selector:
                note += "，已改用动作自带 selector 兜底"
            self.notes.append(f"scene.id=`{self.scene_id}` 第 {idx + 1} 个动作: {note}")
        if not selector:
            raise self._err(act, idx, note or "锚点无法解析且未提供 selector 兜底",
                            hint="让页面实现 getAnchor(name)，或给该动作补一个 `selector` 作为兜底")
        h = await self._resolve(act, idx, selector)
        return Target(handle=h, note=note)

    # -- 舒适滚动 ---------------------------------------------------------------
    async def _scroll_comfort(self, h: Any, pace: Pace) -> float:
        plan = await self._ev(h, "(el, c) => window.__W2V__.scrollPlan(el, c)", self.scroll_cfg)
        if not plan.get("need"):
            return 0.0
        dist = abs(plan["to"] - plan["from"])
        dur = pace.ms(min(950, 420 + dist * 0.28), 120) if pace.visuals else 0
        await self._ev(h, "(el, a) => window.__W2V__.scrollComfort(el, a[0], a[1])", [dur, self.scroll_cfg])
        await self._frames(2)
        return dist

    async def _aim_with_retry(self, h: Any, act: ActionSpec, idx: int, pace: Pace) -> dict[str, Any]:
        """滚到舒适带 → 命中检测；被固定栏等遮挡时换滚动位置重试；全部失败返回最后一次 aim。"""
        cap1, cap2 = (1200.0, 800.0) if pace.instant else (pace.ms(1200, 120), pace.ms(800, 90))  # 负载高、预算紧时缩短稳定等待
        await self._ev(h, "(el, m) => window.__W2V__.settle(el, m)", cap1)  # 先等页面自己的平滑滚动/过渡结束
        await self._scroll_comfort(h, pace)
        await self._ev(h, "(el, m) => window.__W2V__.settle(el, m)", cap2)
        aim = await self._ev(h, "el => window.__W2V__.aim(el)")
        if aim.get("ok"):
            return aim
        top, reserve = self.scroll_cfg["top"], self.scroll_cfg["bottomReserve"]
        variants = [
            "el => { el.scrollIntoView({block: 'center', inline: 'nearest', behavior: 'instant'}); }",
            f"el => {{ el.scrollIntoView({{block: 'start', inline: 'nearest', behavior: 'instant'}}); window.scrollBy(0, -{top + 24}); }}",
            f"el => {{ el.scrollIntoView({{block: 'end', inline: 'nearest', behavior: 'instant'}}); window.scrollBy(0, {reserve // 2}); }}",
        ]
        for js in variants:
            await self._ev(h, js)
            await self._ev(h, "(el, m) => window.__W2V__.settle(el, m)", 800)
            aim = await self._ev(h, "el => window.__W2V__.aim(el)")
            if aim.get("ok"):
                aim["scroll_retry"] = True
                return aim
        return aim

    async def _prefocus(self, acts: list[ActionSpec], i: int, pace: Pace) -> None:
        """前瞻构图：本镜后面有 spotlight 时，先等页面自身的平滑滚动稳定，再把目标滚进舒适带，
        保证口播讲到它的时候（含聚光之前）重要读数不会被字幕压住。"""
        nxt = next((a for a in acts[i + 1:] if a.type == "spotlight" and a.selector), None)
        if nxt is None:
            return
        try:
            loc = self.page.locator(nxt.selector).filter(visible=True)
            loc = loc.nth(int(nxt.options["nth"])) if nxt.options.get("nth") is not None else loc.first
            if i == 0:
                await loc.evaluate("(el, m) => window.__W2V__.settle(el, m)", 900 if pace.instant else pace.ms(500, 80), timeout=2000)
            plan = await loc.evaluate("(el, c) => { const r = el.getBoundingClientRect(); return {top: r.top, bottom: r.bottom, vh: innerHeight, plan: window.__W2V__.scrollPlan(el, c)}; }", self.scroll_cfg, timeout=800)
        except Exception:  # noqa: BLE001  目标还没出现 / 页面在重渲染：留给聚光动作自己处理
            return
        pl = plan["plan"]
        if not pl.get("need") or plan["bottom"] <= 0:
            return  # 已在舒适带 / 固定元素
        try:
            dur = pace.ms(min(900, 360 + abs(pl["to"] - pl["from"]) * 0.28), 120) if pace.visuals else 0
            await loc.evaluate("(el, a) => window.__W2V__.scrollComfort(el, a[0], a[1])", [dur, self.scroll_cfg], timeout=4000)
            await self._frames(2)
            self.notes.append(f"scene.id=`{self.scene_id}` 第 {i + 1} 个动作后：前瞻构图，把后续聚光目标 `{nxt.selector}` 滚入舒适带（字幕避让）")
        except Exception:  # noqa: BLE001
            return

    async def _sample_scene_spot_rects(self, spot_acts: list[tuple[int, ActionSpec]]) -> dict[str, list[float]]:
        """采样本镜中处于 fixed 固定层且高度紧凑（≤ 45% 视口）的聚光目标矩形，
        使固定底部信息栏（如全屏演播 HUD）在聚光点亮前后同镜内持续获得字幕避让，同时不对高大可滚动容器误判。"""
        out: dict[str, list[float]] = {}
        for _, sp in spot_acts:
            if not sp.selector:
                continue
            pad = int(sp.options.get("padding", 10))
            try:
                loc = self.page.locator(sp.selector).filter(visible=True)
                loc = loc.nth(int(sp.options["nth"])) if sp.options.get("nth") is not None else loc.first
                r = await loc.evaluate(
                    "(el, pad) => { "
                    "let fixed = false; "
                    "for (let p = el; p && p.nodeType === 1; p = p.parentElement) { if (getComputedStyle(p).position === 'fixed') { fixed = true; break; } } "
                    "if (!fixed) return null; "
                    "const b = el.getBoundingClientRect(); "
                    "if (b.width < 4 || b.height < 4 || b.height > innerHeight * 0.45 || b.bottom <= 0 || b.top >= innerHeight) return null; "
                    "const x1 = Math.max(8, Math.min(innerWidth - 16, b.left - pad)); "
                    "const y1 = Math.max(8, Math.min(innerHeight - 16, b.top - pad)); "
                    "const x2 = Math.max(x1 + 12, Math.min(innerWidth - 8, b.right + pad)); "
                    "const y2 = Math.max(y1 + 12, Math.min(innerHeight - 8, b.bottom + pad)); "
                    "return [Math.round((x1 - 6) * 10) / 10, Math.round((y1 - 6) * 10) / 10, "
                    "Math.round((x2 - x1 + 12) * 10) / 10, Math.round((y2 - y1 + 12) * 10) / 10]; }",
                    pad,
                    timeout=500,
                )
                if r:
                    out[sp.selector] = r
            except Exception:  # noqa: BLE001
                continue
        return out

    # -- 光标 -------------------------------------------------------------------
    async def _move(self, x: float, y: float, pace: Pace) -> None:
        dist = math.hypot(x - self.cx, y - self.cy)
        if pace.visuals and not pace.instant:
            await self.page.evaluate(
                "([x, y, d]) => window.__W2V__.moveTo(x, y, d)", [x, y, pace.ms(min(800, 300 + dist * 0.45), 110)]
            )
        elif pace.visuals:
            await self.page.evaluate("([x, y]) => window.__W2V__.setCursor(x, y, true)", [x, y])
        self.cx, self.cy = x, y

    # -- 动作 -------------------------------------------------------------------
    async def a_click(self, act: ActionSpec, idx: int, pace: Pace) -> str:
        tgt = await self._acquire(act, idx)
        note = tgt.note
        if tgt.rect is not None:
            x = tgt.rect["x"] + tgt.rect["width"] / 2
            y = tgt.rect["y"] + tgt.rect["height"] / 2
            x, y = min(max(x, 4), self.vw - 4), min(max(y, 4), self.vh - 4)
            probe = await self.page.evaluate("([x, y]) => window.__W2V__.aimPoint(x, y)", [x, y])
            if not probe.get("ok"):
                raise self._err(act, idx, f"锚点矩形中心 ({x:.0f},{y:.0f}) 处没有可点击元素", hint="检查 getAnchor 返回的矩形是否为视口坐标")
            aim = {"ok": True, "x": x, "y": y}
            h = None
        else:
            h = tgt.handle
            dis = await self._ev(h, "el => window.__W2V__.describe(el)")
            if dis.get("disabled"):
                raise self._err(act, idx, "目标处于 disabled 状态，真实用户无法点击", hint="先用前置动作启用该控件，或改选可点击的元素；不要让剧本点一个点不动的按钮")
            if dis.get("pointerEvents") == "none":
                raise self._err(act, idx, "目标 pointer-events:none，真实用户无法点击", hint="改选其可点击的父/子元素")
            aim = await self._aim_with_retry(h, act, idx, pace)
        if not aim.get("ok"):
            reason = f"无法真实点击：{aim.get('reason')}（已滚动换点重试仍被遮挡）"
            if not act.allow_js_click:
                raise self._err(
                    act, idx, reason,
                    hint="确认没有弹窗/遮罩盖住它；若这次点击确实只能由脚本触发，请在该动作里显式声明 \"allow_js_click\": true",
                )
            await self._ev(h, "el => el.click()")
            rec = {"scene": self.scene_id, "index": idx + 1, "selector": act.selector, "reason": aim.get("reason")}
            self.js_clicks.append(rec)
            note = (note + "; " if note else "") + f"JS click() 降级（剧本显式允许）：{aim.get('reason')}"
            self._warn(act, idx, note)
            await self._sleep(pace.ms(200, 40))
            return note
        await self._move(aim["x"], aim["y"], pace)
        if h is not None:  # 飞行期间布局可能漂移：落点前再校准一次
            aim2 = await self._ev(h, "el => window.__W2V__.aim(el)")
            if aim2.get("ok") and math.hypot(aim2["x"] - aim["x"], aim2["y"] - aim["y"]) > 4:
                await self._move(aim2["x"], aim2["y"], Pace(0.0, pace.visuals, pace.instant))
                aim = aim2
            elif not aim2.get("ok"):
                aim = await self._aim_with_retry(h, act, idx, pace)
                if aim.get("ok"):
                    await self._move(aim["x"], aim["y"], Pace(0.0, pace.visuals, pace.instant))
        if not aim.get("ok"):
            raise self._err(act, idx, f"无法真实点击：{aim.get('reason')}（飞行途中布局变化后仍被遮挡）")
        if pace.visuals:
            await self.page.evaluate("([x, y]) => { window.__W2V__.ripple(x, y); window.__W2V__.press(true); }", [aim["x"], aim["y"]])
        await self.page.mouse.move(aim["x"], aim["y"])
        await self.page.mouse.down()
        await self._sleep(pace.ms(70, 20))
        await self.page.mouse.up()
        if pace.visuals:
            await self.page.evaluate("() => window.__W2V__.press(false)")
        await self._sleep(pace.ms(200, 40))
        if aim.get("scroll_retry"):
            note = (note + "; " if note else "") + "固定栏遮挡，已滚动换点后真实点击"
        return note

    async def a_hover(self, act: ActionSpec, idx: int, pace: Pace) -> str:
        tgt = await self._acquire(act, idx)
        note = tgt.note
        if tgt.rect is not None:
            x = min(max(tgt.rect["x"] + tgt.rect["width"] / 2, 4), self.vw - 4)
            y = min(max(tgt.rect["y"] + tgt.rect["height"] / 2, 4), self.vh - 4)
            aim: dict[str, Any] = {"ok": True, "x": x, "y": y}
        else:
            aim = await self._aim_with_retry(tgt.handle, act, idx, pace)
            if not aim.get("ok"):
                raise self._err(act, idx, f"无法悬停：{aim.get('reason')}", hint="确认没有弹窗/遮罩盖住它")
        await self._move(aim["x"], aim["y"], pace)
        await self.page.mouse.move(aim["x"], aim["y"])
        hold = float(act.duration_ms or act.options.get("hold_ms") or 450)
        await self._sleep(pace.ms(hold, min(hold, 80)))
        return note

    async def a_scroll(self, act: ActionSpec, idx: int, pace: Pace) -> str:
        tgt = await self._acquire(act, idx)
        if tgt.handle is None:
            return tgt.note
        dist = await self._scroll_comfort(tgt.handle, Pace(pace.scale, True, pace.instant))
        await self._sleep(pace.ms(180, 40))
        return tgt.note or ("已在舒适带内，无需滚动" if dist == 0 else "")

    async def a_wait(self, act: ActionSpec, idx: int, pace: Pace) -> str:
        ms = float(act.ms or 0)
        if pace.instant:
            await self._sleep(min(ms, 300))
        else:
            await self._sleep(max(0.0, min(pace.ms(ms, min(ms, 80)), self._left_ms())))  # 不会把本镜拖过截止
        return ""

    async def a_eval(self, act: ActionSpec, idx: int, pace: Pace) -> str:
        try:
            await self.page.evaluate("async () => {\n" + (act.script or "") + "\n}")
        except Exception as exc:  # noqa: BLE001
            raise self._err(act, idx, "脚本执行出错：" + str(exc).strip().splitlines()[0][:200], selector="", hint="在浏览器控制台里单独调试这段脚本") from None
        await self._sleep(pace.ms(120, 40) if not pace.instant else 40)
        return ""

    async def a_spotlight(self, act: ActionSpec, idx: int, pace: Pace) -> str:
        tgt = await self._acquire(act, idx)
        note = tgt.note
        padding = int(act.options.get("padding", 10))
        opts = {"padding": padding}
        label = act.selector or f"anchor:{act.anchor}"
        if tgt.handle is not None:
            await self._scroll_comfort(tgt.handle, pace)
            size = await self._ev(tgt.handle, "el => { const b = el.getBoundingClientRect(); return [b.width, b.height]; }")
            if size[0] < 4 or size[1] < 4:
                raise self._err(act, idx, f"目标尺寸过小（{size[0]:.0f}×{size[1]:.0f}px），无法聚光", hint="换一个有实际面积的容器元素")
        dur = float(act.duration_ms if act.duration_ms is not None else 1500)
        if not pace.visuals or pace.instant:
            if tgt.handle is not None:
                r = await self._ev(tgt.handle, "el => window.__W2V__.rectOf(el)")
                note = note or f"聚光目标 {r['w']:.0f}×{r['h']:.0f}px 可见"
            await self._sleep(30)
            return note
        t_show = time.monotonic()
        if tgt.handle is not None:
            ring = await self._ev(tgt.handle, "(el, o) => window.__W2V__.spotlightIn(el, o)", opts)
        else:
            r = tgt.rect or {}
            ring = await self.page.evaluate(
                "([r, o]) => window.__W2V__.spotlightIn({left: r.x, top: r.y, width: r.width, height: r.height}, o)", [r, opts]
            )
        if not ring:
            raise self._err(act, idx, "无法为目标绘制聚光灯（边界框无效）")
        hold = pace.ms(dur, min(dur, 450))
        hold = max(60.0, min(hold, self._left_ms() - 280))  # 聚光驻留：给淡出留 280ms，其余不超过本镜截止
        await self._sleep(hold)
        ring_end = await self.page.evaluate("() => window.__W2V__.spotRectNow()") or ring
        await self.page.evaluate("() => window.__W2V__.spotlightOut()")
        await self._sleep(max(40.0, min(pace.ms(250, 120), self._left_ms())))  # 淡出
        t_hide = time.monotonic()
        x0, y0 = min(ring["x"], ring_end["x"]), min(ring["y"], ring_end["y"])
        x1 = max(ring["x"] + ring["w"], ring_end["x"] + ring_end["w"])
        y1 = max(ring["y"] + ring["h"], ring_end["y"] + ring_end["h"])
        self.spots.append(
            {
                "scene_id": self.scene_id, "action_index": idx + 1, "label": label,
                "rect": [round(x0 - 6, 1), round(y0 - 6, 1), round(x1 - x0 + 12, 1), round(y1 - y0 + 12, 1)],  # 含发光描边余量
                "t0_ms": round((t_show - self.t0_mono) * 1000), "t1_ms": round((t_hide - self.t0_mono) * 1000),
            }
        )
        return note

    async def a_director(self, act: ActionSpec, idx: int, pace: Pace) -> str:
        timeout = float(act.timeout_ms or self.sb.stage.command_timeout_ms)
        t0 = time.monotonic()
        if self.director_state != "present":
            res: dict[str, Any] = {"status": "absent"}
        else:
            res = await self._bounded_call(
                "([c, a, t]) => window.__W2V__.director(c, a, t)", [act.command, act.args if act.args is not None else {}, timeout], timeout
            )
        status = res.get("status", "error")
        rec = {
            "scene": self.scene_id, "index": idx + 1, "command": act.command, "status": status, "via": res.get("via"),
            "message": res.get("message"), "ms": round((time.monotonic() - t0) * 1000), "fallback_runs": 0,
        }
        self.director_calls.append(rec)
        if status == "ok":
            await self._sleep(pace.ms(250, 60))
            return ""
        why = {
            "absent": "页面未挂载 window.__DIRECTOR__", "unsupported": "导演接口不支持该指令", "timeout": f"超过 {timeout:.0f}ms 超时",
            "error": "指令抛出异常", "failed": "指令显式返回失败",
        }.get(status, status)
        msg = f"director {act.command!r} 已降级（{why}{'：' + str(res['message']) if res.get('message') else ''}）"
        if act.fallback:  # ★ 降级动作：只执行这一次
            rec["fallback_runs"] = 1
            msg += f"，执行 fallback ×{len(act.fallback)}"
            for k, sub in enumerate(act.fallback):
                try:
                    await self._exec(sub, idx, pace)
                except ActionError as exc:
                    raise ActionError(
                        exc.reason, scene_id=self.scene_id, action_index=idx, action_type=f"director→fallback#{k + 1}({sub.type})",
                        selector=exc.selector, hint=exc.hint,
                    ) from None
        if status in ("error", "timeout", "failed"):
            self._warn(act, idx, msg)
        else:
            self.notes.append(f"scene.id=`{self.scene_id}` 第 {idx + 1} 个动作: {msg}")
        return msg

    async def _exec(self, act: ActionSpec, idx: int, pace: Pace) -> str:
        fn = {
            "click": self.a_click, "hover": self.a_hover, "scrollIntoView": self.a_scroll, "wait": self.a_wait,
            "eval": self.a_eval, "spotlight": self.a_spotlight, "director": self.a_director,
        }[act.type]
        return await fn(act, idx, pace)

    # -- 导演生命周期钩子（有界） --------------------------------------------------
    async def _hook(self, names: list[str], payload: dict[str, Any]) -> dict[str, Any]:
        if self.director_state != "present":
            return {"status": "absent"}
        timeout = float(self.sb.stage.hook_timeout_ms)
        res = await self._bounded_call("([n, p, t]) => window.__W2V__.hook(n, p, t)", [names, payload, timeout], timeout)
        res["hook"] = names[0]
        res["scene"] = self.scene_id
        if res.get("status") not in ("absent",):
            self.hook_log.append(res)
        if res.get("status") in ("error", "timeout"):
            self._warn_global(f"导演钩子 {res.get('name') or names[0]} {res.get('status')}：{res.get('message')}（已忽略，继续演播）")
        return res

    # -- theme_init / dry-run / record ------------------------------------------
    async def run_theme_init(self) -> None:
        self.scene_id = "theme_init"
        pace = Pace(1.0, False, True)
        for i, act in enumerate(self.sb.theme_init):
            await self._exec(act, i, pace)
        await self._sleep(150)

    async def dry_run(self) -> dict[str, Any]:
        """顺序执行 theme_init + 全部动作（瞬时），逐动作产出 ok/warn/fail 报告；失败时继续检查下一镜。"""
        pace = Pace(1.0, False, True)
        t_all = time.monotonic()
        rows: list[dict[str, Any]] = []
        failures: list[dict[str, Any]] = []
        groups: list[tuple[str, list[ActionSpec]]] = [("theme_init", self.sb.theme_init)] + [(s.id, s.actions) for s in self.sb.scenes]
        for sid, acts in groups:
            self.scene_id = sid
            for i, act in enumerate(acts):
                n_warn = len(self.warnings)
                t0 = time.monotonic()
                row: dict[str, Any] = {"scene": sid, "index": i + 1, "type": act.type, "target": act.describe(), "status": "ok", "message": ""}
                try:
                    row["message"] = await self._exec(act, i, pace) or ""
                    if act.type != "spotlight" and sid != "theme_init":
                        await self._prefocus(acts, i, pace)
                    if len(self.warnings) > n_warn:
                        row["status"] = "warn"
                except ActionError as exc:
                    row.update(status="fail", message=exc.reason, hint=exc.hint)
                    failures.append(exc.locate())
                except Exception as exc:  # noqa: BLE001
                    row.update(status="fail", message=str(exc).strip().splitlines()[0][:200])
                    failures.append({"scene_id": sid, "action_index": i + 1, "action_type": act.type, "selector": act.selector, "reason": row["message"], "hint": None})
                row["ms"] = round((time.monotonic() - t0) * 1000)
                rows.append(row)
                if row["status"] == "fail":
                    break  # 该镜后续动作依赖前序状态，改查下一镜
        return {
            "aspect": self.aspect, "viewport": [self.vw, self.vh], "browser": self.channel, "director": self.director_state,
            "handshake": self.handshake, "actions": len(rows), "fail": len(failures), "warn": sum(r["status"] == "warn" for r in rows),
            "failures": failures, "js_clicks": self.js_clicks, "notes": self.notes, "page_errors": self.page_errors[:5],
            "elapsed_s": round(time.monotonic() - t_all, 1), "rows": rows,
        }

    def _scene_ctx(self, scene: SceneSpec, sc: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": scene.id, "sceneId": scene.id, "index": scene.index, "duration_ms": int(sc["duration_ms"]),
            "targetDurationMs": int(sc["duration_ms"]), "aspect": self.aspect, "viewport": {"width": self.vw, "height": self.vh},
        }

    async def run_scene(self, scene: SceneSpec, sc: dict[str, Any]) -> dict[str, Any]:
        self.scene_id = scene.id
        start_ms, end_ms = int(sc["start_ms"]), int(sc["end_ms"])
        deadline = self.t0_mono + end_ms / 1000
        actual_start = round((time.monotonic() - self.t0_mono) * 1000)
        self.deadline_mono = deadline
        await self._hook(HOOKS_SCENE_ENTER, self._scene_ctx(scene, sc))
        acts = scene.actions
        spot_acts = [(idx0, a0) for idx0, a0 in enumerate(acts) if a0.type == "spotlight" and a0.selector]
        active_avoid: dict[str, dict[str, Any]] = {}

        def _flush_avoid(sel: str, t_ms: int) -> None:
            seg = active_avoid.pop(sel, None)
            if seg and t_ms - seg["t0_ms"] >= 80:
                seg["t1_ms"] = t_ms
                self.spots.append(seg)

        def _sync_avoid(rects: dict[str, list[float]], t_ms: int) -> None:
            for sel in list(active_avoid.keys()):
                if sel not in rects:
                    _flush_avoid(sel, t_ms)
            for sel, rc in rects.items():
                cur = active_avoid.get(sel)
                if cur and all(abs(cur["rect"][k] - rc[k]) <= 14 for k in range(4)):
                    cur["t1_ms"] = t_ms
                else:
                    _flush_avoid(sel, t_ms)
                    act_idx = next((idx0 + 1 for idx0, a0 in spot_acts if a0.selector == sel), 0)
                    active_avoid[sel] = {
                        "scene_id": scene.id, "action_index": act_idx, "label": sel,
                        "rect": rc, "t0_ms": t_ms, "t1_ms": t_ms, "kind": "scene_focus_guard",
                    }

        compressed, overruns, rows = 0, [], []
        if spot_acts:
            _sync_avoid(await self._sample_scene_spot_rects(spot_acts), round((time.monotonic() - self.t0_mono) * 1000))
        for i, act in enumerate(acts):
            now = time.monotonic()
            budget = (deadline - now) * 1000 - END_RESERVE_MS
            rem = acts[i:]
            nominal = sum(action_cost(a)[0] for a in rem)
            minimum = sum(action_cost(a)[1] for a in rem)
            if any(a.type == "spotlight" and a.selector for a in rem[1:]):
                nominal += PREFOCUS_RESERVE[0]  # 前瞻构图的滚动也要占预算
                minimum += PREFOCUS_RESERVE[1]
            gap = 0.0
            if budget >= nominal:
                pace = Pace(1.0, True)
                gap = min((budget - nominal) / (len(rem) + 0.8), FIRST_GAP_MS if i == 0 else MAX_GAP_MS)
            elif budget > minimum:
                pace = Pace((budget - minimum) / max(nominal - minimum, 1.0), True)
                compressed += 1
            else:
                pace = Pace(0.0, True)
                compressed += 1
                overruns.append({"index": i + 1, "type": act.type, "target": act.describe(), "over_ms": round(minimum - budget)})
            if gap > 40:
                await self._sleep_until(now + gap / 1000)
            if act.type == "spotlight" and act.selector:
                _flush_avoid(act.selector, round((time.monotonic() - self.t0_mono) * 1000))
            t_a = time.monotonic()
            msg = await self._exec(act, i, pace)
            if act.type != "spotlight":
                await self._prefocus(acts, i, pace)
            t_done_ms = round((time.monotonic() - self.t0_mono) * 1000)
            if spot_acts:
                _sync_avoid(await self._sample_scene_spot_rects(spot_acts), t_done_ms)
            rows.append(
                {
                    "scene": scene.id, "index": i + 1, "type": act.type, "target": act.describe(),
                    "start_ms": round((t_a - self.t0_mono) * 1000), "end_ms": t_done_ms,
                    "scale": round(pace.scale, 3), "gap_ms": round(gap), "note": msg,
                }
            )
        self.action_log.extend(rows)
        self.deadline_mono = None
        await self.page.evaluate("() => window.__W2V__.spotlightOut()")
        # 钩子在截止前一点点触发，避免钩子耗时把下一镜起点往后拖
        await self._sleep_until(deadline - 0.12)
        await self._hook(HOOKS_SCENE_EXIT, self._scene_ctx(scene, sc))
        await self._sleep_until(deadline)
        actual_end = round((time.monotonic() - self.t0_mono) * 1000)
        for sel in list(active_avoid.keys()):
            _flush_avoid(sel, actual_end)
        return {
            "id": scene.id, "target_start_ms": start_ms, "actual_start_ms": actual_start, "start_drift_ms": actual_start - start_ms,
            "target_end_ms": end_ms, "actual_end_ms": actual_end, "end_drift_ms": actual_end - end_ms,
            "actions": len(acts), "compressed_actions": compressed, "overruns": overruns,
        }

    async def record(self, manifest: dict[str, Any], out_path: Path) -> dict[str, Any]:
        total_ms = int(manifest["total_duration_ms"])
        await self.run_theme_init()
        await self.page.evaluate("() => window.__W2V__.spotlightOut()")
        await self._frames(3)
        self.cdp = await self.ctx.new_cdp_session(self.page)
        rec = ScreencastRecorder(self.cdp, out_path, self.vw, self.vh)
        started_wall = time.time()
        scene_reports: list[dict[str, Any]] = []
        try:
            await rec.start()
            await self._frames(2)
            await self._hook(HOOKS_REC_START, {"fps": FPS, "aspect": self.aspect, "total_duration_ms": total_ms})
            await self._frames(2)
            # 首帧就绪：保证起拍前最近一帧足够新（心跳每帧都会重绘）
            seen = rec.frames_seen
            for _ in range(40):
                if rec.frames_seen > seen:
                    break
                await asyncio.sleep(0.01)
            # ★ 此刻就是成片第 0 毫秒
            t0_wall, self.t0_mono = time.time(), time.monotonic()
            rec.mark_zero(t0_wall, total_ms)
            first_ts = rec.first_ts or started_wall
            zero_age_ms = round((t0_wall - rec.zero_frame_ts) * 1000) if rec.zero_frame_ts else None
            for sc in manifest["scenes"]:
                scene = self.sb.scene(sc["id"])
                rep = await self.run_scene(scene, sc)
                scene_reports.append(rep)
                flag = ""
                if rep["overruns"]:
                    flag = "  ⚠ 预算不足：" + "；".join(f"第{o['index']}个动作({o['type']})超 {o['over_ms']}ms" for o in rep["overruns"])
                elif rep["compressed_actions"]:
                    flag = "  （动作已按镜头预算压缩）"
                util.info(
                    f"{scene.id:<22} {rep['target_start_ms'] / 1000:6.2f}→{rep['target_end_ms'] / 1000:6.2f}s  "
                    f"{rep['actions']} 个动作  收尾偏差 {rep['end_drift_ms']:+d}ms{flag}"
                )
            await self._hook(HOOKS_REC_STOP, {"total_duration_ms": total_ms})
            stats = await rec.finish()
        except BaseException:
            rec.abort()
            raise
        return {
            "aspect": self.aspect, "video": str(out_path), "browser": self.channel,
            "zero_mark": {
                "t0_wall": t0_wall, "first_frame_ts": first_ts, "lead_in_ms": round((t0_wall - first_ts) * 1000),
                "zero_frame_age_ms": zero_age_ms, "method": "CDP screencast + 显式 t0 标零 + 30fps 网格采样保持",
            },
            "director": {
                "state": self.director_state, "handshake": self.handshake, "calls": self.director_calls, "hooks": self.hook_log,
                "notes": self.notes,
            },
            "scenes": scene_reports, "actions": self.action_log, "spotlights": self.spots, "js_clicks": self.js_clicks,
            "frames": stats, "page_errors": self.page_errors[:5], "warnings": self.warnings,
            "max_end_drift_ms": max((abs(s["end_drift_ms"]) for s in scene_reports), default=0),
        }
