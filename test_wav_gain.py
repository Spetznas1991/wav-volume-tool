#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""wav_gain.py 的自检脚本：造各种格式素材 → 处理 → 断言格式与电平正确。"""

import math
import struct
import sys
import tempfile
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import wav_gain as wg

FAILS = []


def check(cond, msg):
    if cond:
        print(f"  PASS  {msg}")
    else:
        print(f"  FAIL  {msg}")
        FAILS.append(msg)


def chunk(cid: bytes, payload: bytes) -> bytes:
    return cid + struct.pack("<I", len(payload)) + payload + (b"\x00" if len(payload) % 2 else b"")


def make_wav(path: Path, data: bytes, *, tag, channels, rate, bits, extra_chunks=()):
    align = channels * bits // 8
    fmt = struct.pack("<HHIIHH", tag, channels, rate, rate * align, align, bits)
    body = chunk(b"fmt ", fmt)
    for cid, payload in extra_chunks:
        body += chunk(cid, payload)
    body += chunk(b"data", data)
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body) + 4) + b"WAVE" + body)


def pcm16(x, channels):
    q = np.clip(np.rint(x * 32768.0), -32768, 32767).astype("<i2")
    return q.tobytes()


def pcm24(x):
    q = np.clip(np.rint(x * 8388608.0), -8388608, 8388607).astype(np.int32)
    b = np.empty((q.size, 3), np.uint8)
    b[:, 0] = q & 0xFF
    b[:, 1] = (q >> 8) & 0xFF
    b[:, 2] = (q >> 16) & 0xFF
    return b.tobytes()


def tone(n, amp, rate=48000, ch=1, freq=440.0):
    t = np.arange(n) / rate
    s = amp * np.sin(2 * np.pi * freq * t)
    return np.repeat(s, ch) if ch > 1 else s


def test_case(name, path, expect_peak, **fmt_kwargs):
    print(f"\n[{name}]")
    original = path.read_bytes()
    rep0 = wg.analyze(path)
    check(rep0.ok, f"能解析：{rep0.fmt_text}")
    check(abs(rep0.peak_in_db - expect_peak) < 0.15,
          f"输入峰值 {rep0.peak_in_db:.2f} dBFS ≈ 期望 {expect_peak:.2f}")

    # 1) 0 dB 增益必须逐字节不变（连 data 块也要一致）
    probe_dir = path.parent / "_probe"
    probe_dir.mkdir(exist_ok=True)
    out0 = wg.process_file(path, wg.Opts(mode="gain", amount=0.0, out_dir=str(probe_dir)))
    check(out0.ok, "0 dB 处理成功")
    check(Path(out0.out_path).read_bytes() == original, "0 dB 输出与原始文件逐字节相同")

    # 2) +6 dB 增益（上限设 0 dBFS，避免限幅干扰本项断言）
    out1 = wg.process_file(path, wg.Opts(mode="gain", amount=6.0, ceiling_db=0.0, overwrite=True))
    check(out1.ok, f"+6 dB 处理成功 {out1.error}")
    rep_b = wg.analyze(path)
    delta = rep_b.peak_in_db - rep0.peak_in_db
    check(out1.limited is False, "6 dB 以内不触发限幅")
    check(abs(delta - 6.0) < 0.05 or rep_b.peak_in_db > -0.05,
          f"+6 dB 实际变化 {delta:+.2f} dB")
    path.write_bytes(original)
    return rep0


def test_structure_preserved(path: Path, opts: wg.Opts):
    """逐块比对：处理前后 chunk 序列与 fmt 内容完全一致。"""
    before = path.read_bytes()
    fmt_b, chunks_b = wg.parse_wav(before)
    rep = wg.process_file(path, opts)
    after_path = Path(rep.out_path) if rep.out_path else path
    after = after_path.read_bytes()
    fmt_a, chunks_a = wg.parse_wav(after)
    same_layout = [c.cid for c in chunks_b] == [c.cid for c in chunks_a]
    same_sizes = [c.size for c in chunks_b] == [c.size for c in chunks_a]
    check(same_layout, "chunk 顺序不变")
    check(same_sizes, "chunk 大小不变")
    check(fmt_b == fmt_a, "fmt 字段完全一致（采样率/位深/声道/对齐）")
    check(len(before) == len(after), "文件总长度不变")
    # 非 data 字节必须一字不差
    mask = [True] * len(before)
    for c in chunks_b:
        if c.cid == b"data":
            for i in range(c.payload, c.payload + c.size):
                mask[i] = False
    diff = [i for i in range(len(before)) if mask[i] and before[i] != after[i]]
    check(not diff, f"音频之外的字节零改动（差异 {len(diff)}）")
    return rep


def main():
    wg.fix_console_encoding()   # Windows 英文区域控制台编不出中文，避免自检假失败
    tmp = Path(__file__).resolve().parent / "_testtmp"
    if tmp.exists():
        import shutil
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    print(f"测试目录：{tmp}")

    # 16bit 立体声 48k，带 LIST/INFO 和奇数长度的自定义 chunk
    p16 = tmp / "pcm16_stereo.wav"
    sig = tone(48000, 0.25, ch=2)
    make_wav(p16, pcm16(sig, 2), tag=1, channels=2, rate=48000, bits=16,
             extra_chunks=[(b"LIST", b"INFOISFT" + struct.pack("<I", 6) + b"test\x00\x00"),
                           (b"junk", b"abc")])
    test_case("PCM16 立体声 48k（含 LIST/junk 块）", p16, wg.to_db(0.25))
    test_structure_preserved(p16, wg.Opts(mode="gain", amount=3.0))

    # 24bit 单声道 44.1k
    p24 = tmp / "pcm24_mono.wav"
    make_wav(p24, pcm24(tone(44100, 0.1, rate=44100)), tag=1, channels=1, rate=44100, bits=24)
    test_case("PCM24 单声道 44.1k", p24, wg.to_db(0.1))
    test_structure_preserved(p24, wg.Opts(mode="peak", amount=-1.0))

    # float32 立体声
    pf = tmp / "float32.wav"
    make_wav(pf, tone(48000, 0.4, ch=2).astype("<f4").tobytes(), tag=3,
             channels=2, rate=48000, bits=32,
             extra_chunks=[(b"fact", struct.pack("<I", 48000))])
    test_case("Float32 立体声（含 fact 块）", pf, wg.to_db(0.4))
    test_structure_preserved(pf, wg.Opts(mode="gain", amount=-3.0))

    # 8bit 单声道 22.05k
    p8 = tmp / "pcm8_mono.wav"
    sig8 = tone(22050, 0.3, rate=22050)
    make_wav(p8, np.clip(np.rint(sig8 * 128 + 128), 0, 255).astype(np.uint8).tobytes(),
             tag=1, channels=1, rate=22050, bits=8)
    test_case("PCM8 单声道 22.05k", p8, wg.to_db(0.3))

    # 峰值归一化精度
    print("\n[峰值归一化精度]")
    pnorm = tmp / "norm.wav"
    make_wav(pnorm, pcm16(tone(96000, 0.05), 1), tag=1, channels=1, rate=48000, bits=16)
    rep = wg.process_file(pnorm, wg.Opts(mode="peak", amount=-1.0))
    check(rep.ok, "归一化成功")
    check(abs(rep.peak_out_db - (-1.0)) < 0.08, f"处理后峰值 {rep.peak_out_db:.2f} dBFS ≈ -1.00")

    # 限幅：+30 dB 猛推，必须不超上限
    print("\n[限幅保护]")
    pc = tmp / "clip.wav"
    make_wav(pc, pcm16(tone(48000, 0.5), 1), tag=1, channels=1, rate=48000, bits=16)
    rep = wg.process_file(pc, wg.Opts(mode="gain", amount=30.0, ceiling_db=-1.0, policy="limit"))
    check(rep.ok, "限幅处理成功")
    check(rep.limited, "标记为已限幅")
    check(rep.peak_out_db <= -0.9, f"峰值未越界：{rep.peak_out_db:.2f} ≤ -0.90 dBFS")
    rep_allow = wg.process_file(pc, wg.Opts(mode="gain", amount=30.0, policy="allow"))
    check(any("削波" in w or "上限" in w for w in rep_allow.warnings) or not rep_allow.ok,
          "allow 策略会警告削波")

    # RMS 归一化：不同原始音量的两个素材，处理后响度应基本一致
    print("\n[RMS 响度归一化一致性]")
    pa, pb = tmp / "rms_a.wav", tmp / "rms_b.wav"
    make_wav(pa, pcm16(tone(48000, 0.03), 1), tag=1, channels=1, rate=48000, bits=16)
    make_wav(pb, pcm16(tone(48000, 0.3), 1), tag=1, channels=1, rate=48000, bits=16)
    ra = wg.process_file(pa, wg.Opts(mode="rms", amount=-20.0, overwrite=True))
    rb = wg.process_file(pb, wg.Opts(mode="rms", amount=-20.0, overwrite=True))
    check(abs(ra.rms_out_db - rb.rms_out_db) < 0.1,
          f"两段素材处理后 RMS 一致：{ra.rms_out_db:.2f} vs {rb.rms_out_db:.2f} dBFS")

    # 异常输入
    print("\n[异常输入]")
    bad = tmp / "bad.wav"
    bad.write_bytes(b"not a wav at all")
    check(not wg.analyze(bad).ok, "非 WAV 文件被拒绝且不崩溃")
    empty = tmp / "empty.wav"
    empty.write_bytes(b"")
    check(not wg.analyze(empty).ok, "空文件被拒绝且不崩溃")
    adpcm = tmp / "adpcm.wav"
    make_wav(adpcm, b"\x00" * 64, tag=0x0011, channels=1, rate=8000, bits=4,
             extra_chunks=[(b"fact", struct.pack("<I", 16))])
    r = wg.analyze(adpcm)
    check(not r.ok and "ADPCM" in r.error, "ADPCM 给出明确提示")

    # 批量 + 输出目录
    print("\n[批量与输出目录]")
    batch = tmp / "batch"
    (batch / "sub").mkdir(parents=True)
    for i, amp in enumerate([0.1, 0.2, 0.3]):
        make_wav(batch / f"a{i}.wav", pcm16(tone(4800, amp), 1), tag=1, channels=1, rate=48000, bits=16)
    make_wav(batch / "sub" / "b.wav", pcm16(tone(4800, 0.1), 1), tag=1, channels=1, rate=48000, bits=16)
    outdir = tmp / "out"
    reports = [wg.process_file(p, wg.Opts(mode="peak", amount=-2.0, out_dir=str(outdir)))
               for p in sorted(batch.glob("*.wav"))]
    check(len(reports) == 3 and all(r.ok for r in reports), "批量 3 个文件全部成功")
    check(all(Path(r.out_path).parent == outdir for r in reports), "输出落在指定目录")
    check(all(abs(r.peak_out_db - (-2.0)) < 0.1 for r in reports), "每个文件都归一到 -2 dBFS")

    print("\n" + "=" * 60)
    if FAILS:
        print(f"{len(FAILS)} 项失败：")
        for f in FAILS:
            print("  -", f)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
