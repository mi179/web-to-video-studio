#!/usr/bin/env python3
"""收集两间独立盲写房间产出，校验零身份泄露与真值剧本一致性，加密随机抽签为候选 X / Y 并初始化盲评房间。"""
import hashlib
import json
import re
import secrets
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SB_TRUTH = ROOT / "storyboards" / "vxlan-mlag-60s.json"
BGM_TRUTH = ROOT / "assets" / "ambient-tech-bgm.wav"
RUBRIC = ROOT / "spec" / "BLIND_RUBRIC.md"
ROOMS = ROOT / "arena-run" / "rooms"
VAULT = ROOT / ".vault"

# 允许标准 TTS 接口名 openai，但严禁任何作者/评审模型身份词
FORBIDDEN_RE = re.compile(
    r"\b(claude|gemini|chatgpt|codex|anthropic|antigravity|sonnet|opus|haiku)\b",
    re.IGNORECASE,
)


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def verify_room(slot: str, room_dir: Path):
    done = room_dir / "DONE"
    if not done.exists():
        raise RuntimeError(f"房间 {slot} 尚未完成（缺少 DONE）")
    out = room_dir / "out"
    required = [
        "w2v.py",
        "docs/director-contract.md",
        "storyboards/vxlan-mlag-60s.json",
        "assets/ambient-tech-bgm.wav",
        "README.md",
    ]
    for rel in required:
        p = out / rel
        if not p.is_file() or p.stat().st_size == 0:
            raise RuntimeError(f"房间 {slot} 缺少非空交付文件 out/{rel}")

    if (out / "storyboards" / "vxlan-mlag-60s.json").read_bytes() != SB_TRUTH.read_bytes():
        raise RuntimeError(f"房间 {slot} 的 storyboards/vxlan-mlag-60s.json 与真值不一致！")

    # Python 语法检查 + 身份字样扫描
    py_files = list(out.rglob("*.py"))
    if not py_files:
        raise RuntimeError(f"房间 {slot} 未找到 Python 源码")
    subprocess.run(
        [str(ROOT / ".venv" / "bin" / "python"), "-m", "py_compile", *[str(p) for p in py_files]],
        check=True,
    )

    for p in sorted(out.rglob("*")):
        if not p.is_file():
            continue
        if p.suffix.lower() in {".py", ".js", ".css", ".html", ".md", ".json", ".toml", ".txt"}:
            txt = p.read_text(encoding="utf-8", errors="ignore")
            m = FORBIDDEN_RE.search(txt)
            if m:
                raise RuntimeError(f"房间 {slot} 文件 {p.relative_to(out)} 检出身份泄露词: {m.group(0)!r}")


def main():
    sources = {
        "claude": ROOMS / "impl-claude",
        "gemini": ROOMS / "impl-gemini",
    }
    for author, rdir in sources.items():
        verify_room(author, rdir)

    authors = ["claude", "gemini"]
    if secrets.randbelow(2) == 1:
        authors.reverse()
    mapping = {"X": authors[0], "Y": authors[1]}

    VAULT.mkdir(parents=True, exist_ok=True)
    vault_record = {
        "created_at": datetime.now().isoformat(timespec="seconds"),
        "mapping": mapping,
        "candidate_digests": {},
    }

    review_room = ROOMS / "blind-review-r1"
    if review_room.exists():
        shutil.rmtree(review_room)
    (review_room / "candidates").mkdir(parents=True)
    (review_room / "out").mkdir(parents=True)
    shutil.copy2(RUBRIC, review_room / "BLIND_RUBRIC.md")
    shutil.copy2(SB_TRUTH, review_room / "vxlan-mlag-60s-truth.json")

    # 拷贝脱敏代码资产（排除大体积临时渲染缓存，让盲评裁判用同一环境现场实跑出片！）
    ignore_patterns = shutil.ignore_patterns(
        "__pycache__", "*.pyc", ".DS_Store", "outputs", "work", "build", "*.mp4", "*.webm"
    )
    for label, author in mapping.items():
        src_out = sources[author] / "out"
        dst_cand = review_room / "candidates" / label
        shutil.copytree(src_out, dst_cand, ignore=ignore_patterns)
        hashes = []
        for p in sorted(dst_cand.rglob("*")):
            if p.is_file():
                hashes.append(p.relative_to(dst_cand).as_posix() + ":" + sha256_bytes(p.read_bytes()))
        vault_record["candidate_digests"][label] = sha256_bytes("\n".join(hashes).encode("utf-8"))

    (VAULT / "mapping.json").write_text(
        json.dumps(vault_record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=str(review_room), check=True)
    subprocess.run(
        ["git", "-c", "user.name=Blind Arena", "-c", "user.email=arena@localhost", "add", "-A"],
        cwd=str(review_room),
        check=True,
    )
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Blind Arena",
            "-c",
            "user.email=arena@localhost",
            "commit",
            "-q",
            "-m",
            "Initialize blind review room",
        ],
        cwd=str(review_room),
        check=True,
    )

    print(
        json.dumps(
            {
                "status": "BLIND_ROOM_READY",
                "review_room": str(review_room),
                "candidates": ["X", "Y"],
                "digests": vault_record["candidate_digests"],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
