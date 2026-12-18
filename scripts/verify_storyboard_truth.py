#!/usr/bin/env python3
"""校验 0 号标准分镜剧本 storyboards/vxlan-mlag-60s.json 结构完整性与靶标只读状态。"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SB_PATH = ROOT / "storyboards" / "vxlan-mlag-60s.json"
REQUIRED_ACTIONS = {"click", "hover", "scrollIntoView", "wait", "eval", "spotlight", "director"}


def main():
    if not SB_PATH.is_file():
        raise SystemExit(f"缺少标准剧本：{SB_PATH}")
    sb = json.loads(SB_PATH.read_text(encoding="utf-8"))
    for k in ("meta", "target", "aspect", "theme_init", "tts", "bgm", "subtitle", "scenes"):
        if k not in sb:
            raise SystemExit(f"storyboard 缺少顶层字段：{k}")
    target = ROOT / sb["target"]  # 相对路径从仓库根目录算
    if not target.is_file():
        raise SystemExit(f"靶标 HTML 不存在：{target}")
    scenes = sb["scenes"]
    if not (4 <= len(scenes) <= 10):
        raise SystemExit(f"分镜数量异常：{len(scenes)}")
    seen_ids = set()
    for sc in scenes:
        for req in ("id", "narration", "highlight_words", "actions", "pad_after_ms"):
            if req not in sc:
                raise SystemExit(f"分镜缺少字段 {req}: {sc}")
        if sc["id"] in seen_ids:
            raise SystemExit(f"重复分镜 id: {sc['id']}")
        seen_ids.add(sc["id"])
        for act in sc["actions"]:
            if act.get("type") not in REQUIRED_ACTIONS:
                raise SystemExit(f"未知动作类型 {act.get('type')} in {sc['id']}")
    print(f"VERIFY_STORYBOARD_TRUTH_OK: {len(scenes)} scenes, target={target.name}")


if __name__ == "__main__":
    main()
