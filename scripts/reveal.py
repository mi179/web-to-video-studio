#!/usr/bin/env python3
"""结案核验与安全揭盲脚本：仅在人工填写 decision.md 接受并合入 main 后展示 X/Y 作者对照。"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
VAULT_MAP = ROOT / ".vault" / "mapping.json"


def git(*args):
    return subprocess.run(["git", *args], cwd=str(ROOT), capture_output=True, text=True, check=True).stdout.strip()


def main():
    if not VAULT_MAP.is_file():
        print("错误：未找到 .vault/mapping.json 对照记录。", file=sys.stderr)
        sys.exit(1)

    rc = subprocess.run(["git", "cat-file", "-e", "refs/heads/main:decision.md"], cwd=str(ROOT)).returncode
    normal_closed = False
    if rc == 0:
        dec = git("show", "refs/heads/main:decision.md")
        if "已拍板（接受" in dec or "[x] 通过：接受合成版并揭盲" in dec or "[X] 通过：接受合成版并揭盲" in dec:
            normal_closed = True

    if not normal_closed:
        print("当前尚未完成人工合并结案（main 分支上未检测到已勾选通过的 decision.md）。")
        print("请先在 run/001 分支勾选 decision.md 中的『[x] 通过：接受合成版并揭盲』并提交，再执行：")
        print("  git checkout main && git merge --no-ff run/001 -m '人工拍板接受合成版'")
        sys.exit(2)

    rec = json.loads(VAULT_MAP.read_text(encoding="utf-8"))
    print("=== 正常结案 · 盲评候选作者揭晓 ===")
    print(f"抽签时间：{rec['created_at']}")
    for k in ("X", "Y"):
        print(f"  候选 {k}  ->  {rec['mapping'][k]}  (sha256: {rec['candidate_digests'][k][:16]}…)")


if __name__ == "__main__":
    main()
