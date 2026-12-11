# WAV 音量工具 · WAV Volume Tool

给游戏模组素材批量调音量的小工具。**只改采样数值，不改格式** —— 采样率、位深、声道数、块对齐、文件长度全部保持原样，`fmt` / `fact` / `smpl` / `cue` / `LIST` 等所有块原封不动。

A tiny batch volume tool for game-mod assets. It rewrites **only** the sample data inside the `data` chunk: sample rate, bit depth, channel count, block alignment and file length stay byte-for-byte identical, so any pipeline that accepted the original asset still accepts the processed one.

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB.svg)](https://www.python.org/)
[![Platform](https://img.shields.io/badge/Platform-Windows-lightgrey.svg)](#)

![界面](docs/screenshot.png)

---

## 特性

- **三种调法**：固定增益（dB）、峰值归一化（dBFS）、RMS 响度归一化（dBFS）
- **软限幅保护**：推过头时平滑压峰，而不是硬削波（可关掉，允许精确超限）
- **格式零改动**：只重写 `data` 块，其余字节一个不动，处理完自动回读校验
- **批量**：拖一个文件夹进来，连子目录一起处理
- **界面 + 命令行**：界面带试听对比；命令行适合写脚本、跑批
- **免装 Python**：Release 里附了打包好的 exe

## 下载

到 [Releases](../../releases/latest) 下载 `WAV-Volume-Tool.zip`，解压后双击 `WavVolumeTool\WavVolumeTool.exe`，不需要安装 Python。

也可以直接跑源码（需要 Python 3.9+ 和 numpy）：

```bash
pip install numpy
python wav_gain_gui.py
```

## 快速上手

1. 点「添加文件夹」选中素材目录
2. 选模式、填数值：固定增益填 `6`；峰值归一化填 `-1`；RMS 归一化填 `-18`
3. 点「开始处理」，默认在素材同目录生成 `_vol.wav` 副本，不动原件
4. 选中某行点「试听原素材 / 试听处理后」比对

处理前可以先点「分析」，只读不改。

### 该加多少

| 现状 | 建议 |
|---|---|
| 峰值 -20 ~ -15 dBFS，明显偏小 | 固定增益 `+6` 起，不够再 `+10` |
| 素材来源杂、音量参差 | 峰值归一化到 `-1` dBFS |
| 一组同类音效（脚步、枪声、UI）响度不齐 | RMS 归一化到 `-18` ~ `-14` dBFS |

听感参考：`+3 dB` 能听出变大，`+6 dB` 明显大一级，`+10 dB` 已经很激进。百分比换算：`dB = 20 × log10(倍数)`，150% = +3.52 dB，200% = +6.02 dB。

## 命令行

```bash
# 单个文件 +6 dB
python wav_gain.py boom.wav --gain +6

# 整个目录（含子目录）峰值归一到 -1 dBFS
python wav_gain.py assets -r --peak -1

# 一组音效统一响度，输出到另一个目录
python wav_gain.py assets -r --rms -18 --out out

# 只体检，不改文件
python wav_gain.py assets -r --analyze
```

| 参数 | 说明 |
|---|---|
| `--gain +6` | 固定增益，单位 dB，可负 |
| `--peak -1` | 峰值归一化到该 dBFS |
| `--rms -18` | RMS 响度归一化到该 dBFS |
| `--ceiling -1` | 限幅上限，默认 -1 dBFS |
| `--policy limit` | 超过上限：`limit` 软限幅（默认）/ `warn` 只警告 / `allow` 允许削波 |
| `--out DIR` | 输出目录；不给就原地生成 `_vol` 副本 |
| `--suffix _vol` | 副本后缀 |
| `--overwrite` | 直接覆盖原文件（自动留 `.bak`） |
| `--analyze` | 只分析不写盘 |
| `--csv report.csv` | 导出结果表 |
| `-r` | 递归子目录 |

界面也接受参数，会自动套好设置再开跑：

```bat
WavVolumeTool\WavVolumeTool.exe assets --auto=peak:-1
WavVolumeTool\WavVolumeTool.exe assets --auto=gain:6 --out=out
```

## 为什么它安全

模组管线的校验通常盯格式指纹和 `data` 块大小。用音频软件「另存为」往往会顺手改采样率/位深、重写 `fmt`、加元数据，管线就不认了。

这个工具的做法是：把整个文件读进内存，只把 `data` 块里的采样数值换成新的，其余字节原样拼回去，长度不变。落盘后会再做一次校验，三项任一不满足就报错不写：

1. 输出文件长度与原文件一致
2. `data` 块之外的所有字节与原文件逐字节相同
3. 回读后格式描述（采样率 / 位深 / 声道 / 对齐）与原来一致

自检脚本 `test_wav_gain.py` 覆盖了这些断言，可以自己跑一遍验证。

## 支持格式

- PCM 8 / 16 / 24 / 32 bit
- IEEE 浮点 32 / 64 bit
- `WAVE_FORMAT_EXTENSIBLE`

A-law / μ-law、IMA / MS ADPCM、RF64 会给出明确提示，不会静默处理。

## 自己编译

```powershell
python test_wav_gain.py          # 先跑自检
.\build\build_exe.ps1            # 生成 dist\WavVolumeTool\ 和 zip
```

详细步骤（含发布流程、GitHub Actions）见 [docs/BUILD.md](docs/BUILD.md)。

## 常见问题

**加完变闷 / 变糙了？** 推太狠触发了软限幅，把目标降到 `-2` ~ `-3`，或改用峰值归一化。

**能推到 0 dBFS 吗？** 不建议。游戏内还会叠加混音和距离衰减，留 1~3 dB 余量更安全，所以默认上限 `-1`。

**会改采样率 / 位深吗？** 不会，完全不碰。需要转格式请先用别的工具转，再用它调音量。

**素材本来削波了怎么办？** 列表里会标 ⚠。这种素材加音量救不回来，建议重新导出干净的。

**支持哪些平台？** 核心是纯 Python + numpy，跨平台；GUI 用 tkinter，Windows 上体验最好。

## 许可

[MIT](LICENSE) © WAV Volume Tool contributors
