#!/usr/bin/env python3
"""生成一段柔和、无版权风险的科技感环境合成器背景音乐 assets/ambient-tech-bgm.wav（75秒，44.1kHz 双声道 16-bit）。"""
import math
import struct
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "ambient-tech-bgm.wav"


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    sr = 44100
    dur = 75.0
    n_samples = int(sr * dur)
    # Cmaj9 / Am9 温暖科技感慢速交替和弦
    chords = [
        (130.81, 196.00, 246.94, 293.66, 329.63),  # C3 G3 B3 D4 E4
        (110.00, 164.81, 220.00, 246.94, 329.63),  # A2 E3 A3 B3 E4
        (174.61, 220.00, 261.63, 329.63, 392.00),  # F3 A3 C4 E4 G4
        (146.83, 220.00, 261.63, 293.66, 392.00),  # D3 A3 C4 D4 G4
    ]
    bar_len = 8.0
    buf = bytearray(n_samples * 4)
    two_pi = 2.0 * math.pi

    for i in range(n_samples):
        t = i / sr
        idx = int(t / bar_len) % len(chords)
        nxt = (idx + 1) % len(chords)
        frac = (t % bar_len) / bar_len
        # 平滑跨小节交叉淡入淡出
        mix = 0.5 - 0.5 * math.cos(math.pi * max(0.0, (frac - 0.75) / 0.25)) if frac > 0.75 else 0.0
        c1 = chords[idx]
        c2 = chords[nxt]
        lfo = 0.85 + 0.15 * math.sin(two_pi * 0.18 * t)
        env = min(1.0, t / 2.0) * min(1.0, (dur - t) / 2.5)
        sl = 0.0
        sr_val = 0.0
        for k in range(5):
            f1 = c1[k]
            f2 = c2[k]
            pan = 0.35 + 0.15 * k
            v1 = math.sin(two_pi * f1 * t + 0.3 * math.sin(two_pi * 0.5 * t + k))
            v2 = math.sin(two_pi * f2 * t + 0.3 * math.sin(two_pi * 0.5 * t + k))
            v = (1.0 - mix) * v1 + mix * v2
            sl += v * (1.0 - pan * 0.4)
            sr_val += v * (0.6 + pan * 0.4)
        gain = 0.08 * lfo * env
        li = max(-32767, min(32767, int(sl * gain * 32767)))
        ri = max(-32767, min(32767, int(sr_val * gain * 32767)))
        struct.pack_into("<hh", buf, i * 4, li, ri)

    with wave.open(str(OUT), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(bytes(buf))
    print(f"GENERATED_BGM_OK: {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
