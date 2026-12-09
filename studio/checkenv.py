"""环境自检 ``w2v.py check``：仅依赖标准库，在缺失任何第三方包的解释器里也能完整跑完。

退出码：0 = 全部就绪；1 = 有必需项缺失（列出缺什么 + 一行修复命令，绝不吐堆栈）。
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from . import util

REQUIRED_FILTERS = ("loudnorm", "sidechaincompress", "amix", "overlay", "apad", "concat", "afade")
OPTIONAL_FILTERS = ("alimiter", "ass")


def run_check() -> int:
    util.setup_env()
    problems: list[tuple[str, str]] = []  # (缺什么, 修复命令)
    py = sys.executable or "python"
    util.log(f"Web-to-Video Studio 环境自检  (python {sys.version.split()[0]} @ {py})")

    def row(ok: bool, name: str, detail: str, fix: str | None = None, required: bool = True) -> None:
        mark = "✓" if ok else ("✗" if required else "·")
        util.log(f"  {mark} {name:<18} {detail}")
        if not ok and required and fix:
            problems.append((name, fix))

    if sys.version_info < (3, 9):
        row(False, "Python", f"{sys.version.split()[0]}（需要 ≥ 3.9）", f"{util.VENV_PY} out/w2v.py check")
    else:
        row(True, "Python", sys.version.split()[0])

    pip = f"{util.VENV_PY} -m pip install"
    for mod, dist, why in (
        ("playwright", "playwright", "无头演播与录屏"),
        ("edge_tts", "edge-tts", "默认 TTS（词边界时间戳）"),
        ("PIL", "pillow", "字幕卡片渲染"),
    ):
        found, ver = util.pkg_status(mod, dist)
        row(found, dist, f"{ver}  ({why})" if found else f"{ver}  ({why})", f"{pip} {dist}")

    ff = None
    try:
        ff = util.find_bin("ffmpeg")
        fp = util.find_bin("ffprobe")
        row(True, "ffmpeg/ffprobe", f"{ff}")
    except Exception:  # noqa: BLE001
        row(False, "ffmpeg/ffprobe", "未找到", "brew install ffmpeg")
    if ff:
        filters = util.ffmpeg_filters()
        miss = [f for f in REQUIRED_FILTERS if f not in filters]
        row(not miss, "ffmpeg 滤镜", "齐全" if not miss else "缺 " + ", ".join(miss), "brew reinstall ffmpeg（需要包含 loudnorm / sidechaincompress 的完整构建）")
        for f in OPTIONAL_FILTERS:
            row(f in filters, f"滤镜 {f}", "可用" if f in filters else ("缺失（可选：仅 --sub-engine ass 需要；默认 PNG 叠加不依赖它）" if f == "ass" else "缺失（可选：缺少时跳过限幅器）"), required=False)
        enc = util.ffmpeg_encoders()
        miss_e = [e for e in ("libx264", "aac") if e not in enc]
        row(not miss_e, "编码器", "libx264 + aac" if not miss_e else "缺 " + ", ".join(miss_e), "brew reinstall ffmpeg（需要 libx264）")

    pwp = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    import glob

    chrome = bool(glob.glob("/Applications/*Chrome*.app") or glob.glob("/Applications/Microsoft Edge*.app")) or any(
        Path(p).exists() for p in ("/usr/bin/microsoft-edge", "/usr/bin/chromium", "/usr/bin/chromium-browser")
    ) or bool(shutil.which("chromium") or shutil.which("microsoft-edge"))
    bundled = bool(pwp and Path(pwp).is_dir() and any(Path(pwp).glob("chromium*")))
    row(
        chrome or bundled, "Chromium 浏览器",
        ("系统 Chrome/Edge" if chrome else "") + (" + " if chrome and bundled else "") + (f"Playwright 自带 ({pwp})" if bundled else ""),
        f"PLAYWRIGHT_BROWSERS_PATH={pwp or '<目录>'} {util.VENV_PY} -m playwright install chromium",
    )
    fonts = util.font_candidates()
    row(bool(fonts), "中文字体", f"{fonts[0][0]}#{fonts[0][1]}" if fonts else "未找到", "设置 W2V_FONT_PATH=/path/to/中文字体.ttc（macOS 自带 Hiragino/PingFang）")
    util.log("")
    if problems:
        util.log(f"✗ 缺少 {len(problems)} 项必需依赖，请逐条修复：")
        for name, fix in problems:
            util.log(f"    [{name}]  {fix}")
        util.log("")
        util.log(f"  提示：推荐直接使用项目虚拟环境运行：{util.VENV_PY} out/w2v.py check")
        return 1
    util.log("✓ 环境就绪，可以渲染。")
    return 0
