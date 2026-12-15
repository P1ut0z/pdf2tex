# pdf2tex-layout

把有文字层的 PDF、扫描 PDF，以及两者混合的文件，转换成可在本地编辑和编译的 XeLaTeX 工程。按原页尺寸和行坐标排版，支持同一文件中的不同纸张、裁切和页面旋转。默认 OCR 识别简体中文和英文，模型随依赖安装，转换时在本机运行。项目同时支持 Windows 与 macOS。

## 支持平台

Windows 与 macOS 共用同一套转换核心和桌面窗口，系统差异集中在 `src/pdf2tex/platforms.py` 的平台适配层。

| 平台 | 支持方式 | 图形界面 | 打包产物 |
| --- | --- | --- | --- |
| Windows 10/11 x64 | 原生支持 | 双击 `pdf2tex.exe` 或运行 `pdf2tex-gui` | 单文件 `dist\pdf2tex.exe` |
| macOS（Apple Silicon） | 原生支持 | 运行 `pdf2tex-gui` 或 `python -m pdf2tex.gui` | `dist/pdf2tex.app` |
| macOS（Intel） | 可用源码运行 | 同上 | 需在 x86_64 环境单独打包 |

## 图形界面

双击 `pdf2tex.exe`（Windows）或运行 `pdf2tex-gui`（macOS）打开窗口。把 PDF 拖进窗口，或点击选择文件；窗口会显示页数和文件大小。默认在 PDF 旁生成 `<文件名>-tex` 目录，也可以点击「更改」另选保存位置；已有同名目录时自动在目录名后添加数字。

点击「开始转换」后显示逐页进度、用时和预计剩余时间，可随时点击「取消」。完成后显示页数、识别行数和保留原图行数，可直接「打开 main.tex」或「打开文件夹」，也可继续转换下一份 PDF。点击「高级选项」可调整识别模式（自动 / 始终 / 仅原生文字）和分辨率（150 / 216 / 300 / 600 DPI），选择会被记住。

快捷键：Ctrl+O（macOS 为 Cmd+O）选择 PDF，Enter 开始转换或打开 `main.tex`，Esc 取消转换。要用终端批处理，可安装下文的 Python 命令行版本。

### Windows

支持把文件拖入窗口，界面使用微软雅黑 UI 字体，`pdf2tex-gui` 不附带控制台窗口。设置保存在 `%APPDATA%\pdf2tex\settings.json`。

### macOS

支持从 Finder 拖入文件，界面优先使用苹方字体，「打开文件夹」调用 Finder，Cmd+Q 与关闭窗口一样会先确认当前转换是否结束。设置保存在 `~/Library/Application Support/pdf2tex/settings.json`。

### 重新打包桌面程序

Windows 的 Python 3.12 环境中，从项目目录运行：

~~~powershell
powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1
~~~

脚本等价于以下命令，生成的 `dist\pdf2tex.exe` 可单独运行：

~~~powershell
python -m pip install . "pyinstaller>=6.10,<7"
python -m PyInstaller --noconfirm --onefile --windowed --name pdf2tex --paths src `
    --add-data "src/pdf2tex/layout.tex:pdf2tex" --collect-data pypdfium2 `
    --collect-all pypdfium2_raw --collect-data rapidocr_onnxruntime `
    --collect-all customtkinter --collect-all tkinterdnd2 src/pdf2tex/gui.py
~~~

macOS 的 Python 3.12 环境中，从项目目录运行：

~~~bash
PYTHON=python3.12 ./scripts/build_macos.sh
~~~

脚本调用 PyInstaller 的 `--windowed` 生成 `dist/pdf2tex.app`，并做 ad-hoc 签名供本机使用。onnxruntime 没有 universal2 wheel，Apple Silicon 与 Intel 需各自在本机架构上打包。分发给其他 Mac 时需要 Developer ID 签名与公证；未公证的 `.app` 首次打开需右键「打开」，或执行 `xattr -dr com.apple.quarantine dist/pdf2tex.app`。

### 云端构建与发布（GitHub Actions）

仓库包含 `.github/workflows/build.yml`，在 GitHub 的 Actions 页面手动运行 `build` 工作流，即可在本次运行的 Artifacts 中下载两端产物（默认保留 90 天）。推送 `v*` 标签时会自动创建 GitHub Release 并附带：

- `pdf2tex-windows-x64.exe`：Windows 单文件程序
- `pdf2tex-macos-<架构>.dmg`：macOS 磁盘映像（架构由 `macos-latest` 运行器决定，当前为 arm64）

~~~bash
git tag v0.2.0
git push origin v0.2.0
~~~

Windows 版未签名，首次运行会出现 SmartScreen 提示；macOS 版为 ad-hoc 签名，从网络下载后首次打开需右键「打开」，或执行 `xattr -dr com.apple.quarantine pdf2tex.app`。正式公开分发需配置代码签名证书和 Apple 公证。

## 安装与分发

使用 Python 3.10–3.12，推荐 3.12。在仓库根目录运行 `python -m pip install .` 可直接安装。运行 `uv build --out-dir distribution` 可生成 wheel 和源码包。首次安装需要下载当前平台的 PDFium、OCR 模型和推理运行库。已安装 uv 的用户可在 wheel 所在目录运行以下命令。

~~~
uv tool install --python 3.12 ./pdf2tex_layout-0.2.0-py3-none-any.whl
pdf2tex --help
pdf2tex-gui
~~~

使用 pip 时，在对应 Python 虚拟环境中运行以下命令。

~~~
python -m pip install ./pdf2tex_layout-0.2.0-py3-none-any.whl
~~~

wheel 是纯 Python 包，同一份文件可在 Windows 和 macOS 上安装，平台相关依赖由 pip 或 uv 按当前系统下载。安装后 `pdf2tex` 是命令行入口，`pdf2tex-gui` 打开桌面窗口（Windows 上不会附带控制台窗口）。Python 工具包只含程序和模板，模型和其他依赖按各自的上游许可安装。

## 转换与编译

~~~
pdf2tex "示例.pdf" -o "试题-tex"
cd "试题-tex"
xelatex main.tex
~~~

转换只需要 Python 环境。编译需要 XeLaTeX、xeCJK、fontspec、graphicx、xcolor、TeX Gyre 和 Fandol 字体，完整版 TeX Live（Windows）或 MacTeX（macOS）包含这些组件，macOS 也可用 BasicTeX 补装缺失宏包和字体。把整个结果目录发给只需要编辑的人，对方可直接用 XeLaTeX 编译。

| 入口 | 适用情形 | 编译效果 |
| --- | --- | --- |
| `faithful.tex` | 原貌优先，只改题干中的几行字 | 普通未改页直接嵌入原 PDF。改过的页以原页渲染图为背景，只在编辑过的行框内替换文字。含 PDF 注释的页使用带注释的渲染图。 |
| `main.tex` | 需要选取、复制和修改正文 | 原生文字和较可信的 OCR 行由 LaTeX 实际排印。一般原生页可保留矢量图形，扫描页、复杂页面以渲染图保留插图和版面。低置信度、倾斜或复杂背景的 OCR 行默认保留原图，可手工改写。 |

打开 `main.tex` 即可看到所有页面的正文，每页以中文注释标明。保留行号，编辑对应行的第二个参数。例如将题干改写为以下内容。

~~~tex
\Line{12}{物体静止时，支持力为 $F_{\mathrm{N}}=mg$。}
~~~

重新编译任一入口即可看到修改。要清空某一行，可写为 `\Line{12}{}`。排版会把替换文字缩放到原来的行框，适合校对和局部修改。页内大幅增删、跨行重排或重建整张语义化表格，需要进一步编辑版面。保留原图的 OCR 行上方标有识别置信度。密集公式、分式、上下标和手写笔迹需要校对，保真入口可查看原貌。扫描页的一处修改会覆盖该行框内原有的笔迹或图线。

## 转换选项

| 选项 | 用途 |
| --- | --- |
| `-o 目录` | 默认在输入文件旁生成同名加 `-tex` 的新目录。输出目录已存在会退出，以保护编辑内容。 |
| `--ocr auto` | 默认设置。读取 PDF 字符坐标，在缺少文字或含较大图片的页面补识别，并过滤和原生文字重叠的 OCR 结果。 |
| `--ocr always` | 原文件文字层乱码或错位时，按页面图像重新识别。 |
| `--ocr never` | 只提取原生文字，纯图像页保留整页原貌。 |
| `--dpi 300` | 调整 OCR 输入及位图背景的分辨率。默认 216，可选 72–600。大幅面页会限制像素总量。 |

`report.json` 记录每一页的物理尺寸、原生行数、OCR 行数和保留原图的行数。工程内的 `assets/source.pdf` 是原文件的完整副本，页面素材和 TeX 正文也可能保留原文。分享前请确认有权分发其内容，再连同素材打包整个工程。

## 项目结构与跨平台适配

~~~text
src/pdf2tex/
  cli.py        命令行与交互模式
  gui.py        Windows / macOS 共用的桌面窗口（customtkinter）
  platforms.py  平台适配层：打开文件与文件夹、配置目录、界面字体、退出快捷键、终端路径解析
  settings.py   图形界面偏好设置读写
  project.py    逐页转换与 TeX 工程生成
  extract.py    PDFium 原生文字与 RapidOCR 扫描识别
  layout.tex    XeLaTeX 模板
scripts/        各平台打包脚本（build_windows.ps1、build_macos.sh）
~~~

转换与排版代码不感知操作系统。新增平台或调整平台行为时，在 `platforms.py` 中继承 `Platform` 并注册到 `_BACKENDS`，再在 `scripts/` 增加对应打包脚本即可，界面和命令行入口无需改动。转换过程支持按页取消（`convert(..., should_cancel=...)` 抛出 `ConversionCancelled` 并自动清理临时目录）。

## 开源组件

原生文字坐标、页面渲染和矢量图形提取使用 PDFium 的 Python 绑定。扫描文字复用 RapidOCR 的 PP-OCRv4 中英文模型及 ONNX Runtime。桌面窗口使用 customtkinter，文件拖拽使用 tkinterdnd2。这里补充了混合页去重、固定坐标的 XeLaTeX 输出，以及两种入口共用的逐行编辑逻辑。[pypdfium2](https://github.com/pypdfium2-team/pypdfium2) · [RapidOCR](https://github.com/RapidAI/RapidOCR) · [customtkinter](https://github.com/TomSchimansky/CustomTkinter) · [tkinterdnd2](https://github.com/Eliav2/tkinterdnd2)

选型时也查阅了 MinerU 和 Pix2Text。MinerU 提供 LaTeX 导出，并在 PDF 渲染接口中提供原始块布局选项。Pix2Text 能识别公式，整页转换面向 Markdown。本工具优先保留试卷的印刷版面。[MinerU 输出格式](https://github.com/opendatalab/MinerU/blob/master/docs/en/reference/output_files.md) · [Pix2Text](https://github.com/breezedeus/Pix2Text)
