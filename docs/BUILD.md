# 开发与发布

## 环境要求

- Windows 10/11
- Python 3.9+（打包建议 3.12）
- `numpy`（运行时唯一依赖，界面需要 tkinter，Windows 官方 Python 自带）

```powershell
pip install numpy
```

## 目录结构

```
wav_gain.py            核心引擎 + 命令行（不依赖 tkinter，可跨平台）
wav_gain_gui.py        tkinter 图形界面
test_wav_gain.py       自检脚本：造各种格式素材 → 处理 → 断言格式与电平
启动界面.bat           启动器（优先用 exe，没有则用 Python 跑源码）
demo/                  示例素材
build/
  app.ico              应用图标
  make_icon.py         图标生成脚本
  build_exe.ps1        一键打包
docs/screenshot.png    界面截图
.github/workflows/    自动打包发布
```

## 跑自检

```powershell
python test_wav_gain.py
```

会造出 16/24/8bit、float32、带 `LIST` / `fact` / 奇数长度块等各种素材，验证：

- 0 dB 输出与原始文件逐字节相同
- +6 dB 精确 +6.00 dB
- 峰值归一化精度
- 限幅后峰值不越界
- 非 `data` 字节零改动、chunk 顺序与大小不变
- 异常输入（非 WAV、空文件、ADPCM）给出明确错误而不是崩溃

## 本地打包

```powershell
.\build\build_exe.ps1
```

产物：

- `dist\WavVolumeTool\WavVolumeTool.exe` —— 可直接运行
- `dist\WAV-Volume-Tool.zip` —— 发给别人用

> 用 `--onedir` 而不是 `--onefile`：单文件模式每次启动都要往临时目录解包，冷启动慢，而且遇到写临时目录受限的环境会直接起不来。`onedir` 启动快、更稳，代价是必须整个文件夹一起分发。

跳过自检：`.\build\build_exe.ps1 -SkipTests`

## 发布新版本

### 方式 A：手动（最直观）

1. 改版本号（需要的话），提交改动
2. 打 tag 并推送：
   ```powershell
   git tag v1.0.0
   git push origin v1.0.0
   ```
3. 打开仓库 → Releases → **Draft a new release** → 选刚推的 tag
4. 标题写 `v1.0.0`，把 `dist\WAV-Volume-Tool.zip` 拖进附件区
5. 发布

### 方式 B：GitHub Actions 自动（推荐）

仓库里已经配好 `.github/workflows/release.yml`：推送 `v*` 标签时，自动在 Windows runner 上跑自检、打包、上传 zip 并创建 Release。

```powershell
git tag v1.0.0
git push origin v1.0.0
```

到 Actions 页面看进度，结束后 Releases 里就会多一个带 zip 的版本。

也可以手动触发：Actions → Build and Release → Run workflow（只跑构建，不发布）。

## 注意事项

- **不要提交 `dist/`、`*.zip`、`_testtmp/`**：exe 走 Release 附件，仓库里只放源码。`.gitignore` 已经挡住。
- 改了 `wav_gain.py` 记得 `test_wav_gain.py` 也跑一遍再发。
- 界面和行为改动建议在 README 的「快速上手」里同步。
- 素材版权：仓库里的 `demo/` 是程序生成的测试音，可以放心开源；不要把自己的游戏原声素材提交上来。
