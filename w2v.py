#!/usr/bin/env python3
"""Web-to-Video Studio —— 把任意网页按分镜剧本演播并配音成片。

    python out/w2v.py check
    python out/w2v.py render storyboard.json --aspect both
    python out/w2v.py render storyboard.json --dry-run --aspect both
    python out/w2v.py render storyboard.json --retry-scene s3 --no-bgm
    python out/w2v.py validate storyboard.json

本入口只依赖标准库：缺第三方包时 ``check`` 会列清单与修复命令（退出码 1），不会吐 Traceback。
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from studio import util  # noqa: E402  仅标准库
from studio.errors import ActionError, GateError, StudioError  # noqa: E402


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="w2v", description="Web-to-Video Studio：网页 → 配音成片")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="环境自检（缺什么、怎么装；缺依赖时退出码 1）")
    v = sub.add_parser("validate", help="只校验分镜剧本格式")
    v.add_argument("storyboard")
    r = sub.add_parser("render", help="渲染成片（或 --dry-run 预演动作）")
    r.add_argument("storyboard")
    r.add_argument("--aspect", choices=["16:9", "9:16", "both"], default=None, help="画幅；缺省取剧本里的 aspect")
    r.add_argument("--dry-run", action="store_true", help="只预演全部动作：选择器 / 禁用按钮 / 遮挡 / 导演接口，不合成语音、不录屏")
    r.add_argument("--no-bgm", action="store_true", help="不混入背景音乐（停顿为纯静音）")
    r.add_argument("--retry-scene", action="append", default=[], metavar="ID", help="强制重新合成指定分镜的语音（可重复）；其余分镜走缓存")
    r.add_argument("--output-dir", default=None, help="成片输出目录，缺省 ./outputs")
    r.add_argument("--work-dir", default=None, help="中间文件目录，缺省 ./.w2v-work/<output_name>")
    r.add_argument(
        "--sub-engine",
        choices=["rgba", "ass", "none"],
        default="rgba",
        help="字幕压制方式：rgba=圆角硬字幕烧录进画面（默认，.ass 存入 subtitles/ 子目录防播放器重影）/ ass=libass 烧录 / none=画面不烧录硬字幕，仅生成同名外挂 .ass",
    )
    r.add_argument("--no-burn-subtitles", action="store_true", help="等同 --sub-engine none：成片不压制硬字幕，仅输出纯净画面 MP4 + 外挂 .ass")
    r.add_argument("-v", "--verbose", action="store_true", help="详细输出")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.cmd == "check":
            from studio.checkenv import run_check

            return run_check()
        util.setup_env()
        if args.cmd == "validate":
            from studio.schema import load_storyboard

            sb = load_storyboard(args.storyboard)
            util.ok(f"剧本合法：{sb.meta.title} · {len(sb.scenes)} 个分镜 · 目标 {sb.target_url}")
            return 0
        from studio import pipeline

        sub_eng = "none" if args.no_burn_subtitles else args.sub_engine
        opts = pipeline.Options(
            storyboard=args.storyboard, aspect=args.aspect, dry_run=args.dry_run, no_bgm=args.no_bgm,
            retry_scenes=set(args.retry_scene), output_dir=Path(args.output_dir) if args.output_dir else None,
            work_dir=Path(args.work_dir) if args.work_dir else None, sub_engine=sub_eng, verbose=args.verbose,
        )
        return pipeline.run_dry(opts) if args.dry_run else pipeline.run_render(opts)
    except GateError as exc:
        util.fail(f"[错误] {exc.message}")
        for pr in exc.problems:
            util.log(f"      - {pr}")
        if exc.hint:
            util.log(f"  [建议] {exc.hint}")
        return 1
    except ActionError as exc:
        util.fail(f"[错误] {exc.message}")
        if exc.hint:
            util.log(f"  [建议] {exc.hint}")
        return 1
    except StudioError as exc:
        util.fail(f"[错误] {exc.message}")
        if exc.hint:
            util.log(f"  [建议] {exc.hint}")
        return 1
    except KeyboardInterrupt:
        util.fail("已中断")
        return 130


if __name__ == "__main__":
    sys.exit(main())
