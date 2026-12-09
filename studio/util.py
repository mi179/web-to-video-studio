"""通用工具（仅依赖标准库）：日志、外部命令、媒体探测、哈希、字体路径、浏览器路径。

``w2v.py check`` 在缺失第三方依赖的解释器里也要能跑，所以本模块与 ``errors`` /
``checkenv`` 严禁在顶层导入 PIL / playwright / edge_tts。
"""

from __future__ import annotations

import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from .errors import StudioError

ENGINE_ROOT = Path(__file__).resolve().parent.parent  # 即 out/
DEFAULT_PW_BROWSERS = str(ENGINE_ROOT / ".pw-browsers")
FPS = 30
VENV_PY = str(ENGINE_ROOT / ".venv/bin/python")

# ----------------------------------------------------------------------------
# 日志
# ----------------------------------------------------------------------------
_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None
_T0 = time.monotonic()


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


def log(msg: str = "") -> None:
    print(msg, flush=True)


def stage(idx: int, total: int, title: str) -> None:
    log(_c("1;36", f"\n[{idx}/{total}] {title}") + _c("2", f"  (+{time.monotonic() - _T0:.0f}s)"))


def info(msg: str) -> None:
    log(f"  {msg}")


def ok(msg: str) -> None:
    log("  " + _c("32", "✓") + f" {msg}")


def warn(msg: str) -> None:
    log("  " + _c("33", "⚠") + f" {msg}")


def fail(msg: str) -> None:
    log("  " + _c("31", "✗") + f" {msg}")


def dim(msg: str) -> str:
    return _c("2", msg)


# ----------------------------------------------------------------------------
# 环境
# ----------------------------------------------------------------------------
def setup_env() -> str | None:
    """若约定的 Playwright 浏览器目录存在，则自动 setdefault，免去手敲环境变量。"""
    existing = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if existing and Path(existing).is_dir():
        return existing
    candidates: list[Path] = []
    cur = ENGINE_ROOT
    for _ in range(6):
        candidates.append(cur / ".pw-browsers")
        if cur.parent == cur:
            break
        cur = cur.parent
    candidates.append(Path.cwd() / ".pw-browsers")
    candidates.append(Path(DEFAULT_PW_BROWSERS))
    for p in candidates:
        if p.is_dir():
            os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(p.resolve()))
            return os.environ["PLAYWRIGHT_BROWSERS_PATH"]
    return existing


@functools.lru_cache(maxsize=None)
def find_bin(name: str) -> str:
    found = shutil.which(name)
    if not found:
        for base in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"):
            cand = Path(base) / name
            if cand.exists():
                found = str(cand)
                break
    if not found:
        raise StudioError(
            f"找不到可执行文件 {name}",
            hint="macOS 请执行 `brew install ffmpeg`；Linux 请用包管理器安装 ffmpeg（含 ffprobe）",
        )
    return found


def run(cmd: list[Any], *, check: bool = True, timeout: float | None = None, what: str = "外部命令") -> subprocess.CompletedProcess:
    try:
        proc = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise StudioError(f"{what}超时（>{timeout}s）：{Path(str(cmd[0])).name}") from exc
    if check and proc.returncode != 0:
        tail = "\n".join((proc.stderr or proc.stdout or "").strip().splitlines()[-12:])
        raise StudioError(f"{what}执行失败（退出码 {proc.returncode}）：{Path(str(cmd[0])).name}\n{tail}")
    return proc


@functools.lru_cache(maxsize=None)
def ffmpeg_filters() -> frozenset[str]:
    out = run([find_bin("ffmpeg"), "-hide_banner", "-filters"], check=False).stdout
    names: set[str] = set()
    for line in out.splitlines():
        m = re.match(r"\s*[TSC.]{2,3}\s+(\S+)\s+[AVN|]+->[AVN|]+", line)
        if m:
            names.add(m.group(1))
    return frozenset(names)


@functools.lru_cache(maxsize=None)
def ffmpeg_encoders() -> frozenset[str]:
    out = run([find_bin("ffmpeg"), "-hide_banner", "-encoders"], check=False).stdout
    names: set[str] = set()
    for line in out.splitlines():
        m = re.match(r"\s*[VAS][F.][S.][X.][B.][D.]\s+(\S+)", line)
        if m:
            names.add(m.group(1))
    return frozenset(names)


def ffmpeg_version() -> str:
    out = run([find_bin("ffmpeg"), "-version"], check=False).stdout.splitlines()
    return out[0] if out else "unknown"


def probe_json(path: Path) -> dict[str, Any]:
    proc = run(
        [find_bin("ffprobe"), "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
        what="ffprobe 探测",
        timeout=60,
    )
    return json.loads(proc.stdout)


def probe_duration_ms(path: Path) -> int:
    proc = run(
        [find_bin("ffprobe"), "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)],
        what="ffprobe 读取时长",
        timeout=60,
    )
    try:
        return int(round(float(proc.stdout.strip()) * 1000))
    except ValueError as exc:
        raise StudioError(f"无法读取 {path} 的时长（文件为空或已损坏）") from exc


# ----------------------------------------------------------------------------
# 哈希与落盘
# ----------------------------------------------------------------------------
def sha1(*parts: Any, length: int = 12) -> str:
    h = hashlib.sha1()
    for p in parts:
        if not isinstance(p, (str, bytes)):
            p = json.dumps(p, sort_keys=True, ensure_ascii=False, default=str)
        h.update(p.encode("utf-8") if isinstance(p, str) else p)
        h.update(b"\x1f")
    return h.hexdigest()[:length]


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


# ----------------------------------------------------------------------------
# 字体（仅按路径探测；真正加载由 subtitles 延迟导入 PIL 完成）
# ----------------------------------------------------------------------------
FONT_CANDIDATES: tuple[tuple[str, int], ...] = (
    ("/System/Library/Fonts/Hiragino Sans GB.ttc", 2),  # W6 粗体
    ("/System/Library/Fonts/Hiragino Sans GB.ttc", 0),
    ("/System/Library/Fonts/STHeiti Medium.ttc", 1),
    ("/System/Library/Fonts/STHeiti Medium.ttc", 0),
    ("/System/Library/Fonts/PingFang.ttc", 0),
    ("/Library/Fonts/Arial Unicode.ttf", 0),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", 0),
    ("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc", 0),
    ("/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc", 0),
    ("/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc", 0),
    ("/usr/share/fonts/truetype/wqy/wqy-microhei.ttc", 0),
)


def font_candidates() -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    env_font = os.environ.get("W2V_FONT_PATH")
    if env_font and Path(env_font).is_file():
        out.append((env_font, int(os.environ.get("W2V_FONT_INDEX", "0"))))
    out.extend((p, i) for p, i in FONT_CANDIDATES if Path(p).is_file())
    return out


def pkg_status(module: str, dist: str) -> tuple[bool, str]:
    """不导入模块地检测第三方包是否可用（find_spec + importlib.metadata）。"""
    import importlib.metadata as md
    import importlib.util

    try:
        spec = importlib.util.find_spec(module)
    except (ImportError, ValueError):
        spec = None
    if spec is None:
        return False, "未安装"
    try:
        return True, md.version(dist)
    except Exception:  # noqa: BLE001
        return True, "已安装"


def require_pkg(module: str, dist: str) -> None:
    """按需延迟导入前的统一缺失提示（避免 ModuleNotFoundError 裸堆栈）。"""
    found, _ = pkg_status(module, dist)
    if not found:
        raise StudioError(
            f"缺少 Python 依赖 `{dist}`（当前解释器 {sys.executable}）",
            hint=f"请用项目虚拟环境运行：{VENV_PY} out/w2v.py ...；或执行 `{VENV_PY} -m pip install {dist}`",
        )
