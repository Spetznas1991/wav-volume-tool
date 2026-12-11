#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
wav_gain.py —— WAV 素材音量工具（模组素材适用）

设计原则：只替换 data 块里的采样数据，其余所有 chunk（fmt/fact/smpl/cue/LIST...）
以及 RIFF 头部、文件长度全部原样保留。采样率、声道数、位深、块对齐、"文件的
格式指纹" 一个字节都不会变 —— 引擎侧不会因为格式变化而不认这份素材。

功能：
  * 固定增益        --gain +6.5        （单位 dB，可为负）
  * 峰值归一化      --peak -1.0        （把最高点推到指定 dBFS）
  * RMS 响度归一化  --rms -18.0        （把整体响度推到指定 dBFS，更适合一组音效统一音量）
  * 超限保护        --policy limit     （软限幅，默认）/ warn（只警告）/ allow（允许削波）
  * 批量目录 --recursive、只分析不写 --analyze、报告 --csv

示例：
    python wav_gain.py boom.wav --gain +6
    python wav_gain.py 素材目录 -r --peak -1.0
    python wav_gain.py 素材目录 -r --rms -18 --out 输出
    python wav_gain.py 素材目录 -r --analyze

依赖：Python 3.9+ 与 numpy。
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import struct
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np

__version__ = "1.0.0"

# ---------------------------------------------------------------- 常量

FMT_PCM = 0x0001
FMT_MS_ADPCM = 0x0002
FMT_FLOAT = 0x0003
FMT_ALAW = 0x0006
FMT_MULAW = 0x0007
FMT_IMA_ADPCM = 0x0011
FMT_EXTENSIBLE = 0xFFFE

UNSUPPORTED_TAGS = {
    FMT_ALAW: "A-law 压缩",
    FMT_MULAW: "μ-law 压缩",
    FMT_IMA_ADPCM: "IMA ADPCM 压缩",
    FMT_MS_ADPCM: "MS ADPCM 压缩",
}

DB_FLOOR = -200.0


class WavError(Exception):
    """素材无法处理时抛出，消息直接给用户看。"""


def fix_console_encoding() -> None:
    """让控制台不会因为编不出中文而崩溃。

    Windows 英文区域的控制台默认是 cp1252，`print("中文")` 会直接抛
    UnicodeEncodeError（CI 的 Windows runner 就是这种情况）。这里把编码错误
    降级成替换字符：中文区域照常显示，英文区域显示 ?，但不会中断处理。
    """
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and hasattr(stream, "reconfigure"):
                stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


# ---------------------------------------------------------------- 数据结构


@dataclass(frozen=True)
class Fmt:
    tag: int            # 实际采样格式：1=PCM 整数，3=IEEE 浮点
    orig_tag: int       # 文件里写的 wFormatTag（可能是 0xFFFE EXTENSIBLE）
    channels: int
    rate: int
    bits: int           # 容器位深（wBitsPerSample）
    block_align: int
    byte_rate: int
    valid_bits: int     # wValidBitsPerSample，普通文件等于 bits

    @property
    def kind(self) -> str:
        if self.tag == FMT_FLOAT:
            return f"float{self.bits}"
        return f"pcm{self.bits}"

    def describe(self) -> str:
        layout = "单声道" if self.channels == 1 else f"{self.channels} 声道"
        name = "PCM 整数" if self.tag == FMT_PCM else "IEEE 浮点"
        return f"{name} {self.bits}bit · {self.rate} Hz · {layout}"

    def short(self) -> str:
        """紧凑格式串，给表格用：PCM16 · 48kHz · 2ch"""
        name = "PCM" if self.tag == FMT_PCM else "Float"
        khz = f"{self.rate / 1000:g}kHz"
        return f"{name}{self.bits} · {khz} · {self.channels}ch"


@dataclass
class Chunk:
    cid: bytes
    start: int          # chunk 头部（ID 字段）在文件中的偏移
    size: int           # 声明的 payload 字节数
    payload: int        # payload 起始偏移


@dataclass
class Opts:
    mode: str = "gain"          # gain | peak | rms
    amount: float = 0.0         # dB：增益值 / 目标峰值 / 目标 RMS
    ceiling_db: float = -1.0    # 软限幅上限
    policy: str = "limit"       # limit | warn | allow
    knee_db: float = 6.0        # 软限幅拐点距上限的距离
    dither: bool = False        # 16bit 及以下加 TPDF 抖动
    dry_run: bool = False       # 只分析不写盘
    overwrite: bool = False     # 覆盖原始素材
    backup: bool = True         # 覆盖时留 .bak
    out_dir: str | None = None  # 输出目录（None=原地生成副本）
    suffix: str = "_vol"        # 副本后缀
    verify: bool = True         # 写完后回读校验

    @property
    def ceiling_lin(self) -> float:
        return 10.0 ** (self.ceiling_db / 20.0)


@dataclass
class Report:
    path: str = ""
    out_path: str = ""
    ok: bool = True
    error: str = ""
    fmt_text: str = ""
    fmt_short: str = ""
    channels: int = 0
    rate: int = 0
    bits: int = 0
    duration: float = 0.0
    peak_in_db: float = DB_FLOOR
    rms_in_db: float = DB_FLOOR
    gain_db: float = 0.0
    peak_out_db: float = DB_FLOOR
    rms_out_db: float = DB_FLOOR
    limited: bool = False
    clipped_in: int = 0          # 输入里顶到满刻度的采样数
    notes: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    def add_warning(self, text: str) -> None:
        if text not in self.warnings:
            self.warnings.append(text)

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "out_path": self.out_path,
            "ok": self.ok,
            "error": self.error,
            "format": self.fmt_text,
            "channels": self.channels,
            "rate": self.rate,
            "bits": self.bits,
            "duration": round(self.duration, 4),
            "peak_in_db": round(self.peak_in_db, 2),
            "rms_in_db": round(self.rms_in_db, 2),
            "gain_db": round(self.gain_db, 2),
            "peak_out_db": round(self.peak_out_db, 2),
            "rms_out_db": round(self.rms_out_db, 2),
            "limited": self.limited,
            "clipped_in": self.clipped_in,
            "notes": list(self.notes),
            "warnings": list(self.warnings),
        }


# ---------------------------------------------------------------- 解析


def _u16(buf: bytes, off: int) -> int:
    return struct.unpack_from("<H", buf, off)[0]


def _u32(buf: bytes, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def _parse_fmt(buf: bytes, off: int, size: int) -> Fmt:
    if size < 16:
        raise WavError("fmt 块长度异常，文件可能已损坏")
    tag, ch, rate, byte_rate, align, bits = struct.unpack_from("<HHIIHH", buf, off)
    if tag == FMT_EXTENSIBLE and size >= 40:
        sub = _u16(buf, off + 24)
        valid = _u16(buf, off + 18) or bits
        tag = sub
    else:
        valid = bits
    if tag in UNSUPPORTED_TAGS:
        raise WavError(f"{UNSUPPORTED_TAGS[tag]}格式无法直接修改音量，请先用音频软件转成 PCM WAV")
    if tag not in (FMT_PCM, FMT_FLOAT):
        raise WavError(f"不支持的采样格式标签 0x{tag:04X}")
    if ch < 1:
        raise WavError("声道数为 0")
    if rate < 1:
        raise WavError("采样率为 0")
    if align < 1 or align % ch:
        raise WavError("块对齐字段异常")
    if tag == FMT_PCM and bits not in (8, 16, 24, 32):
        raise WavError(f"不支持的整数位深 {bits}bit")
    if tag == FMT_FLOAT and bits not in (32, 64):
        raise WavError(f"不支持的浮点位深 {bits}bit")
    return Fmt(tag, _u16(buf, off) if size >= 2 else tag, ch, rate, bits, align, byte_rate, valid)


def parse_wav(buf: bytes) -> tuple[Fmt, list[Chunk]]:
    if len(buf) < 12:
        raise WavError("文件太小，不是有效的 WAV")
    head = buf[0:4]
    if head == b"RF64":
        raise WavError("不支持 RF64（超过 4GB 的 WAV）")
    if head != b"RIFF" or buf[8:12] != b"WAVE":
        raise WavError("不是 RIFF/WAV 文件（可能需要先解包/转换）")

    chunks: list[Chunk] = []
    fmt: Fmt | None = None
    pos = 12
    total = len(buf)
    while pos + 8 <= total:
        cid = buf[pos:pos + 4]
        size = _u32(buf, pos + 4)
        payload = pos + 8
        avail = total - payload
        if size > avail:            # 流式写入时 size 可能写 0xFFFFFFFF 或超长
            size = max(0, avail)
        chunks.append(Chunk(cid, pos, size, payload))
        if cid == b"fmt ":
            fmt = _parse_fmt(buf, payload, size)
        nxt = payload + size + (size & 1)
        if nxt <= pos:              # 防御：空块导致死循环
            break
        pos = nxt

    if fmt is None:
        raise WavError("缺少 fmt 块")
    return fmt, chunks


# ---------------------------------------------------------------- 采样编解码


def _decode(raw: bytes, fmt: Fmt) -> np.ndarray:
    bits = fmt.bits
    if fmt.tag == FMT_FLOAT:
        dtype = "<f4" if bits == 32 else "<f8"
        return np.frombuffer(raw, dtype=dtype).astype(np.float64)
    if bits == 8:
        u = np.frombuffer(raw, dtype=np.uint8)
        return (u.astype(np.float64) - 128.0) / 128.0
    if bits == 16:
        return np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    if bits == 24:
        u = np.frombuffer(raw, dtype=np.uint8)
        u = u[: (u.size // 3) * 3].reshape(-1, 3).astype(np.int32)
        v = u[:, 0] | (u[:, 1] << 8) | (u[:, 2] << 16)
        v = (v ^ 0x800000) - 0x800000            # 24bit 符号扩展
        return v.astype(np.float64) / 8388608.0
    return np.frombuffer(raw, dtype="<i4").astype(np.float64) / 2147483648.0


def _encode(x: np.ndarray, fmt: Fmt, dither: bool = False) -> bytes:
    bits = fmt.bits
    if fmt.tag == FMT_FLOAT:
        # 浮点素材允许超过 1.0（headroom 用法），不夹取，只如实写回
        return x.astype("<f4" if bits == 32 else "<f8").tobytes()

    if dither and bits <= 16:
        # TPDF 抖动：两个独立均匀分布相减，幅度 ±1 LSB
        rng = np.random.default_rng(12345)
        x = x + (rng.random(x.size) - rng.random(x.size)) / (2 ** bits)

    if bits == 8:
        q = np.clip(np.rint(x * 128.0 + 128.0), 0, 255).astype(np.uint8)
        return q.tobytes()
    if bits == 16:
        return np.clip(np.rint(x * 32768.0), -32768, 32767).astype("<i2").tobytes()
    if bits == 24:
        q = np.clip(np.rint(x * 8388608.0), -8388608, 8388607).astype(np.int32)
        b = np.empty((q.size, 3), dtype=np.uint8)
        b[:, 0] = (q & 0xFF).astype(np.uint8)
        b[:, 1] = ((q >> 8) & 0xFF).astype(np.uint8)
        b[:, 2] = ((q >> 16) & 0xFF).astype(np.uint8)
        return b.tobytes()
    return np.clip(np.rint(x * 2147483648.0), -2147483648, 2147483647).astype("<i4").tobytes()


# ---------------------------------------------------------------- 分析 / 处理


def to_db(lin: float) -> float:
    if lin <= 0.0 or not math.isfinite(lin):
        return DB_FLOOR
    return 20.0 * math.log10(lin)


def soft_limit(x: np.ndarray, ceiling: float, knee_db: float = 6.0) -> np.ndarray:
    """软膝限幅：拐点以下完全透明，以上按 tanh 平滑压到 ceiling。

    比硬削波（clamp）温和得多，听感上是"压住了"而不是"破音"。
    """
    knee = ceiling * (10.0 ** (-knee_db / 20.0))
    if not (0.0 < knee < ceiling):
        return np.clip(x, -ceiling, ceiling)
    a = np.abs(x)
    over = a > knee
    if not over.any():
        return x
    span = ceiling - knee
    out = x.copy()
    out[over] = np.sign(x[over]) * (knee + span * np.tanh((a[over] - knee) / span))
    return np.minimum(np.maximum(out, -ceiling), ceiling)


def _plan_gain(report: Report, opts: Opts) -> float:
    """根据模式算出要施加的增益（dB）。"""
    if opts.mode == "gain":
        return float(opts.amount)
    if opts.mode == "peak":
        if report.peak_in_db <= DB_FLOOR + 1:
            return 0.0
        return float(opts.amount) - report.peak_in_db
    if opts.mode == "rms":
        if report.rms_in_db <= DB_FLOOR + 1:
            return 0.0
        return float(opts.amount) - report.rms_in_db
    raise WavError(f"未知模式 {opts.mode}")


def plan_gain(report: Report, opts: Opts) -> float:
    """按给定设置算这个素材会施加多少 dB 增益——不读文件、不写盘（给界面预览用）。"""
    return _plan_gain(report, opts)


def _output_path(src: Path, opts: Opts) -> Path:
    if opts.overwrite:
        return src
    if opts.out_dir:
        return Path(opts.out_dir) / src.name
    return src.with_name(f"{src.stem}{opts.suffix}{src.suffix}")


def analyze(path: str | Path) -> Report:
    """只读分析：格式、时长、峰值、RMS、是否已削波。"""
    p = Path(path)
    rep = Report(path=str(p))
    try:
        buf = p.read_bytes()
        fmt, chunks = parse_wav(buf)
        datas = [c for c in chunks if c.cid == b"data" and c.size > 0]
        if not datas:
            raise WavError("没有 data 块（空音频？）")
        rep.fmt_text, rep.channels, rep.rate, rep.bits = fmt.describe(), fmt.channels, fmt.rate, fmt.bits
        rep.fmt_short = fmt.short()
        peak, sumsq, frames, count, clipped = 0.0, 0.0, 0, 0, 0
        for c in datas:
            n = c.size // fmt.block_align
            raw = buf[c.payload:c.payload + n * fmt.block_align]
            x = _decode(raw, fmt)
            if x.size:
                peak = max(peak, float(np.max(np.abs(x))))
                sumsq += float(np.dot(x, x))
                count += x.size
                clipped += int(np.count_nonzero(np.abs(x) >= 1.0 - 1e-7))
            frames += n
        rep.duration = frames / fmt.rate if fmt.rate else 0.0
        rep.peak_in_db = to_db(peak)
        rep.clipped_in = clipped
        if sumsq > 0 and count:
            rep.rms_in_db = to_db(math.sqrt(sumsq / count))
        if clipped > 0:
            rep.add_warning(f"素材本身已有 {clipped} 个采样顶到满刻度（原素材就削波了）")
        if peak > 1.0 + 1e-9:
            rep.add_warning(f"输入峰值超过 0 dBFS（{rep.peak_in_db:.1f} dB），播放/解码器可能会削波")
    except (WavError, OSError, ValueError) as exc:
        rep.ok, rep.error = False, str(exc)
    return rep


def process_file(path: str | Path, opts: Opts) -> Report:
    """处理单个文件：算增益 →（可选）限幅 → 就地替换 data 块 → 校验。"""
    src = Path(path)
    rep = analyze(src)
    if not rep.ok:
        return rep

    if opts.dry_run:
        # 干跑：只推测结果，不写盘
        gain = _plan_gain(rep, opts)
        est = rep.peak_in_db + gain
        if est > opts.ceiling_db and opts.policy == "limit":
            rep.limited = True
        rep.gain_db = gain
        rep.peak_out_db = min(est, opts.ceiling_db) if opts.policy == "limit" else est
        rep.rms_out_db = rep.rms_in_db + gain
        return rep

    try:
        buf = src.read_bytes()
        fmt, chunks = parse_wav(buf)
        datas = [c for c in chunks if c.cid == b"data" and c.size > 0]
        if not datas:
            raise WavError("没有 data 块")

        pieces: list[tuple[Chunk, np.ndarray, bytes]] = []
        peak, sumsq = 0.0, 0.0
        for c in datas:
            n = c.size // fmt.block_align
            body = n * fmt.block_align
            raw = buf[c.payload:c.payload + body]
            x = _decode(raw, fmt)
            pieces.append((c, x, buf[c.payload + body:c.payload + c.size]))
            if x.size:
                peak = max(peak, float(np.max(np.abs(x))))
                sumsq += float(np.dot(x, x))

        rep.gain_db = _plan_gain(rep, opts)
        g = 10.0 ** (rep.gain_db / 20.0)
        ceiling = opts.ceiling_lin
        limited_any = False

        target_peak = peak * g
        if target_peak > ceiling + 1e-9:
            if opts.policy == "allow":
                pass  # 用户明确允许削波
            elif rep.gain_db > 0 and opts.policy == "limit":
                limited_any = True
            elif rep.gain_db > 0:
                rep.add_warning(f"增益后峰值 {to_db(target_peak):.1f} dBFS 会超过上限，会产生削波")
            else:
                rep.add_warning(f"素材本身峰值 {to_db(peak):.1f} dBFS 已超过上限，未做压缩")

        new_peak, new_sumsq, over_ceiling = 0.0, 0.0, False
        out_buf = bytearray(buf)
        for c, x, tail in pieces:
            if x.size:
                x = x * g
                if limited_any:
                    x = soft_limit(x, ceiling, opts.knee_db)
                new_peak = max(new_peak, float(np.max(np.abs(x))))
                new_sumsq += float(np.dot(x, x))
                if float(np.max(np.abs(x))) > ceiling + 1e-9:
                    over_ceiling = True
            enc = _encode(x, fmt, opts.dither)
            if len(enc) != c.size - len(tail):
                raise WavError("内部错误：编码长度与原数据块不一致，已放弃写入")
            out_buf[c.payload:c.payload + len(enc)] = enc
            out_buf[c.payload + len(enc):c.payload + c.size] = tail

        rep.limited = limited_any
        rep.peak_out_db = to_db(new_peak)
        total_samples = sum(x.size for _, x, _ in pieces)
        rep.rms_out_db = to_db(math.sqrt(new_sumsq / total_samples)) if total_samples else DB_FLOOR
        if over_ceiling:
            rep.add_warning(f"处理后仍有采样超过 {opts.ceiling_db:g} dBFS 上限")

        dst = _output_path(src, opts)
        dst.parent.mkdir(parents=True, exist_ok=True)
        # 兜底：万一算出来的输出路径就是原件（例如 --suffix "" 且同目录），按覆盖处理并备份
        same_file = dst.exists() and src.exists() and os.path.samefile(dst, src)
        if same_file and not opts.overwrite:
            opts.overwrite = True
        if opts.overwrite and opts.backup:
            bak = src.with_name(src.name + ".bak")
            if not bak.exists():
                bak.write_bytes(buf)
                rep.notes.append(f"原文件已备份为 {bak.name}")

        tmp = dst.with_name(dst.name + ".tmp")
        try:
            tmp.write_bytes(bytes(out_buf))
            os.replace(tmp, dst)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        rep.out_path = str(dst)

        if opts.verify:
            _verify(buf, bytes(out_buf), dst, fmt, datas)
    except (WavError, OSError, ValueError) as exc:
        rep.ok, rep.error = False, str(exc)
    return rep


def _outside_data(buf: bytes, datas: list[Chunk]) -> list[bytes]:
    """把 data 块之外的字节按顺序切出来（用于快速比对）。"""
    parts: list[bytes] = []
    last = 0
    for c in sorted(datas, key=lambda c: c.payload):
        parts.append(buf[last:c.payload])
        last = min(len(buf), c.payload + c.size)
    parts.append(buf[last:])
    return parts


def _verify(orig: bytes, new: bytes, dst: Path, fmt: Fmt, datas: list[Chunk]) -> None:
    """回读校验：除 data 块内容外，其余字节必须完全一致。"""
    if len(new) != len(orig):
        raise WavError("校验失败：输出文件长度发生变化")
    left, right = _outside_data(orig, datas), _outside_data(new, datas)
    if left != right:
        bad = sum(len(a) - len(b) for a, b in zip(left, right) if a != b)
        raise WavError(f"校验失败：音频数据之外的字节被改动（{bad} 字节受影响）")
    disk = dst.read_bytes()
    if len(disk) != len(new):
        raise WavError("校验失败：落盘文件长度不符")
    fmt2, chunks2 = parse_wav(disk)
    if fmt2.describe() != fmt.describe():
        raise WavError("校验失败：格式描述发生变化")


def _iter_targets(paths: Sequence[str], recursive: bool) -> list[Path]:
    found: list[Path] = []
    for item in paths:
        p = Path(item)
        if p.is_dir():
            pattern = "**/*" if recursive else "*"
            for f in sorted(p.glob(pattern)):
                if f.is_file() and f.suffix.lower() == ".wav":
                    found.append(f)
        elif p.is_file():
            found.append(p)
        else:
            found.append(p)  # 交给 process_file 报错
    # 去重但保持顺序
    seen, uniq = set(), []
    for f in found:
        key = str(f.resolve()).lower()
        if key not in seen:
            seen.add(key)
            uniq.append(f)
    return uniq


# ---------------------------------------------------------------- 命令行


def _fmt_row(r: Report) -> str:
    name = Path(r.path).name
    if not r.ok:
        return f"  [失败] {name}: {r.error}"
    head = f"  {r.peak_in_db:6.1f} → {r.peak_out_db:6.1f} dBFS"
    g = f"{r.gain_db:+5.1f} dB"
    flags = " [限幅]" if r.limited else ""
    if not r.limited and r.peak_out_db > -0.05:
        flags += " [接近满刻度]"
    return f"  {head}  {g}{flags}  {name}"


def main(argv: Sequence[str] | None = None) -> int:
    fix_console_encoding()
    ap = argparse.ArgumentParser(
        prog="wav_gain",
        description="批量调节 WAV 音量：只改采样数据，格式/头部/其他 chunk 完全不变。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  wav_gain.py boom.wav --gain +6\n"
            "  wav_gain.py 素材 -r --peak -1\n"
            "  wav_gain.py 素材 -r --rms -18 --out 输出\n"
            "  wav_gain.py 素材 -r --analyze\n"
        ),
    )
    ap.add_argument("paths", nargs="+", help="WAV 文件或目录（可多个）")
    ap.add_argument("-r", "--recursive", action="store_true", help="递归处理子目录")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--gain", type=float, metavar="DB", help="固定增益（dB，可为负）")
    mode.add_argument("--peak", type=float, metavar="DBFS", help="峰值归一化到该值")
    mode.add_argument("--rms", type=float, metavar="DBFS", help="RMS 响度归一化到该值")
    ap.add_argument("--ceiling", type=float, default=-1.0, metavar="DBFS",
                    help="限幅上限，默认 -1.0 dBFS")
    ap.add_argument("--policy", choices=["limit", "warn", "allow"], default="limit",
                    help="超过上限时怎么办：limit=软限幅（默认） warn=仅警告 allow=允许削波")
    ap.add_argument("--knee", type=float, default=6.0, metavar="DB",
                    help="软限幅拐点距离，默认 6 dB")
    ap.add_argument("--out", metavar="DIR", help="输出到指定目录（默认原地生成副本）")
    ap.add_argument("--suffix", default="_vol", help="副本后缀，默认 _vol")
    ap.add_argument("--overwrite", action="store_true", help="直接覆盖原文件（默认保留原文件）")
    ap.add_argument("--no-backup", action="store_true", help="覆盖时不生成 .bak 备份")
    ap.add_argument("--dither", action="store_true", help="16bit 及以下加 TPDF 抖动")
    ap.add_argument("--analyze", action="store_true", help="只分析，不写任何文件")
    ap.add_argument("--csv", metavar="FILE", help="把结果表写成 CSV")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出结果")
    ap.add_argument("--quiet", action="store_true", help="只打印错误")
    ap.add_argument("--version", action="version", version=f"wav_gain {__version__}")
    args = ap.parse_args(argv)

    if args.gain is not None:
        opts_mode, amount = "gain", args.gain
    elif args.peak is not None:
        opts_mode, amount = "peak", args.peak
    elif args.rms is not None:
        opts_mode, amount = "rms", args.rms
    else:
        opts_mode, amount = "gain", 0.0

    only_analyze = args.analyze or (args.gain is None and args.peak is None and args.rms is None)
    if only_analyze and not args.analyze and not args.json:
        args.analyze = True      # 没给任何增益参数 → 只分析，不动文件

    opts = Opts(
        mode=opts_mode,
        amount=amount,
        ceiling_db=args.ceiling,
        policy=args.policy,
        knee_db=args.knee,
        dither=args.dither,
        dry_run=args.analyze,
        overwrite=args.overwrite,
        backup=not args.no_backup,
        out_dir=args.out,
        suffix=args.suffix,
    )

    targets = _iter_targets(args.paths, args.recursive)
    if not targets:
        print("没有找到 .wav 文件", file=sys.stderr)
        return 2

    if not args.quiet and not args.json:
        action = "分析" if args.analyze else {
            "gain": f"增益 {amount:+.1f} dB",
            "peak": f"峰值归一化 → {amount:g} dBFS",
            "rms": f"RMS 归一化 → {amount:g} dBFS",
        }[opts_mode]
        print(f"共 {len(targets)} 个文件 · {action} · 上限 {args.ceiling:g} dBFS · 策略 {args.policy}")

    reports: list[Report] = []
    failures = 0
    for i, path in enumerate(targets, 1):
        rep = process_file(path, opts)
        reports.append(rep)
        if not args.quiet and not args.json:
            print(f"[{i}/{len(targets)}]{_fmt_row(rep)}")
            for w in rep.warnings:
                print(f"          注意：{w}")
        if not rep.ok:
            failures += 1

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.DictWriter(fh, fieldnames=list(reports[0].to_dict().keys()) if reports else ["path"])
            w.writeheader()
            for r in reports:
                row = r.to_dict()
                row["notes"] = " | ".join(row["notes"])
                row["warnings"] = " | ".join(row["warnings"])
                w.writerow(row)

    if args.json:
        print(json.dumps([r.to_dict() for r in reports], ensure_ascii=False, indent=2))
    elif not args.quiet:
        good = [r for r in reports if r.ok]
        if good:
            avg_in = sum(r.rms_in_db for r in good) / len(good)
            avg_out = sum(r.rms_out_db for r in good) / len(good)
            print("-" * 64)
            print(f"完成 {len(good)} 个 · 平均 RMS {avg_in:.1f} → {avg_out:.1f} dBFS"
                  f" · 限幅 {sum(1 for r in good if r.limited)} 个 · 失败 {failures} 个")
            if not args.analyze:
                outdirs = sorted({str(Path(r.out_path).parent.resolve()) for r in good if r.out_path})
                if outdirs:
                    print(f"输出位置：{outdirs[0]}" + (" 等" if len(outdirs) > 1 else ""))

    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
