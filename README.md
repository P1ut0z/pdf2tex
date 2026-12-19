# pdf2tex-layout

把有文字层的 PDF、扫描 PDF 以及两者混合的文件，转换成可在本地编辑和编译的 XeLaTeX 工程。按原页尺寸和行坐标排版，支持同一文件中的不同纸张、裁切和页面旋转；默认 OCR 识别简体中文和英文，转换在本机完成。

## 1. 基本介绍

- 支持 Windows 10/11 x64 与 macOS（Apple Silicon）；macOS Intel 可源码运行，需在 x86_64 环境自行打包。
- 每个 PDF 生成一个 XeLaTeX 工程：`main.tex` 用于选取、复制和修改正文；`faithful.tex` 优先保留原貌，适合只改少量文字。
- 两种模式：默认保真复刻（按原页坐标叠字）；`--mode semantic` 为实验性语义重建，面向试卷/教培场景，先理解版面再生成结构化 LaTeX。
- 转换需要 Python 3.10–3.12（推荐 3.12）；编译需要 XeLaTeX、xeCJK、fontspec、graphicx、xcolor、TeX Gyre 和 Fandol 字体，完整版 TeX Live 或 MacTeX 已包含。
- 工程中的 `report.json` 记录每页尺寸、原生行数、OCR 行数和保留原图行数；`assets/source.pdf` 是原文件副本，分享前请确认有权分发其内容。

## 2. 使用说明

从 [Releases](https://github.com/P1ut0z/pdf2tex/releases) 下载：

- **Windows**：`pdf2tex-windows-x64.exe`，单文件直接运行。未签名，首次运行出现 SmartScreen 提示时选择「更多信息 → 仍要运行」。
- **macOS**：`pdf2tex-macos-arm64.dmg`，将 `pdf2tex.app` 拖入 Applications。未公证，首次打开需右键「打开」，或执行 `xattr -dr com.apple.quarantine /Applications/pdf2tex.app`。

### 图形界面

打开 `pdf2tex.exe`（Windows）或 `pdf2tex.app` / 命令行 `pdf2tex-gui`（macOS）：

1. 把 PDF 拖进窗口或点击选择，窗口会显示页数与大小；默认输出到 PDF 旁的 `<文件名>-tex`，可点「更改」另选位置。
2. 需要时展开「高级选项」调整识别模式（自动 / 始终 / 仅原生文字）和分辨率（150 / 216 / 300 / 600 DPI），设置会被记住。
3. 点击「开始转换」，可查看逐页进度、用时与预计剩余时间，并随时取消。
4. 完成后显示页数、识别行数和保留原图行数，可直接「打开 main.tex」或「打开文件夹」。

快捷键：`Ctrl/Cmd+O` 选择 PDF，`Enter` 开始转换或打开 `main.tex`，`Esc` 取消。

### 命令行

在 Python 3.12 环境中安装后使用：

~~~bash
python -m pip install .
pdf2tex "示例.pdf" -o "试题-tex"
cd "试题-tex"
xelatex main.tex        # 可编辑正文
xelatex faithful.tex    # 保真入口
~~~

不带参数运行 `pdf2tex` 进入交互模式，可直接把 PDF 拖入终端。常用选项：

| 选项 | 说明 |
| --- | --- |
| `-o 目录` | 指定输出目录，默认 `<文件名>-tex`；目录已存在会退出 |
| `--ocr auto` | 默认，按页补充识别缺少文字或含大图的页面 |
| `--ocr always` | 忽略原文字层，整页重新识别 |
| `--ocr never` | 只提取原生文字，纯图像页保留原貌 |
| `--dpi 216` | OCR 与位图分辨率，范围 72–600 |
| `--mode semantic` | 语义重建模式（面向试卷）；默认 `facsimile` 保真复刻 |
| `--llm` | 语义模式下启用 LLM，理解版面、段落、公式、表格与图形 |
| `--llm-model` / `--llm-base-url` / `--llm-api-key` | 覆盖 LLM 配置；也可用环境变量或保存的设置 |

### 语义重建（面向试卷）

~~~bash
pdf2tex --mode semantic "示例.pdf" -o "示例-语义"
cd "示例-语义"
xelatex semantic.tex
~~~

语义模式会先分析版面与试卷结构，再生成可编辑的语义化 LaTeX，输出目录包含：

- `semantic.tex`：按标题、大题、注意事项、题干、选项、公式、表格、图形等块生成的正文，可直接改文字或宏参数。
- `document.json`：结构化文档模型（页面、分栏、块类型、行坐标、置信度、样式）。
- `quality.json`：编译结果、自动布局调参记录与逐页校验指标（页数、SSIM、文本相似度）；使用 LLM 时含模型与 token 用量。
- `assets/`：从原页裁剪出的图形；`preview/`：原始页、生成页与差异图。
- `semantic.pdf`：本机有 XeLaTeX 时的编译结果。

默认使用规则引擎，支持单栏/双栏阅读顺序、标题/大题/题干/选项分组。加 `--llm` 后改用 OpenAI 兼容的多模态对话模型理解整页：

- 合并断行成段落，按试卷语义区分标题、大题、注意事项、题干、选项，并修正明显 OCR 错字。
- 行内公式转为 `$...$`，独立公式转为 `\[ ... \]`；表格生成 `tabular`；图形按版面自动裁剪并插入 `\includegraphics`。
- 若生成页数超过原始页数，会自动缩小图形并切换到紧凑字号重新编译，直到页数对齐。
- 模型配置优先级：命令行参数 > 环境变量 `PDF2TEX_LLM_BASE_URL` / `PDF2TEX_LLM_API_KEY` / `PDF2TEX_LLM_MODEL` > 设置文件（`settings.json` 的 `llm_base_url` / `llm_api_key` / `llm_model`）。默认模型为 DeepSeek `deepseek-chat`，开发时也可指向任意 OpenAI 兼容的本地或内网服务。
- 图形裁剪依赖版面墨迹检测（OpenCV）；复杂公式、表格和图形仍建议对照 `preview/` 校对，低置信内容会在 `semantic.tex` 行尾以 `low-confidence` 注释标出。

示例实测（LLM 模式）：3 页双栏试卷生成 3 页，文本相似度 0.94；8 页单栏试卷生成 8 页，文本相似度 0.96。

### 编辑与编译

在 `main.tex` 中保留行号，编辑每个 `\Line` 的第二个参数：

~~~tex
\Line{12}{物体静止时，支持力为 $F_{\mathrm{N}}=mg$。}
~~~

清空某行写 `\Line{12}{}`，替换文字会自动缩放到原行框。大幅增删、跨行重排或重建表格需要进一步编辑版面；公式、上下标和手写笔迹建议对照原件校对。整个结果目录可直接发给只需编辑的人，对方用 XeLaTeX 即可编译。

## 3. 本地构建

需要 Python 3.12（建议使用独立虚拟环境）。在仓库根目录安装：

~~~bash
python -m pip install .
python -m pip install "pyinstaller>=6.10,<7"
~~~

Windows（PowerShell）打包为单文件 exe；脚本会自动选用 `.venv`、`py -3.12` 或 `python` 中兼容的 3.10–3.12 解释器，也可用 `-Python` 指定：

~~~powershell
powershell -ExecutionPolicy Bypass -File scripts\build_windows.ps1
# 产物：dist\pdf2tex.exe
~~~

macOS 打包为 `.app` 并做 ad-hoc 签名：

~~~bash
PYTHON=python3.12 ./scripts/build_macos.sh
# 产物：dist/pdf2tex.app
~~~

也可以使用 GitHub Actions 云端构建（`.github/workflows/build.yml`）：在 Actions 页面手动运行 `build`，从该次运行的 Artifacts 下载两端产物（保留 90 天）；推送 `v*` 标签（如 `git tag v0.2.0 && git push origin v0.2.0`）会自动创建 GitHub Release，附带 `pdf2tex-windows-x64.exe` 和 `pdf2tex-macos-arm64.dmg`。`macos-latest` 为 arm64 运行器；正式对外分发需配置 Windows 代码签名证书和 Apple Developer ID 签名与公证。

生成 Python 分发包：

~~~bash
uv build --out-dir distribution
~~~

## 4. 开源声明

本工具基于以下开源组件实现：

- [pypdfium2](https://github.com/pypdfium2-team/pypdfium2)：原生文字坐标、页面渲染和矢量图形提取
- [RapidOCR](https://github.com/RapidAI/RapidOCR)：PP-OCRv4 中英文模型与 ONNX Runtime 推理
- [customtkinter](https://github.com/TomSchimansky/CustomTkinter) 与 [tkinterdnd2](https://github.com/Eliav2/tkinterdnd2)：桌面界面与文件拖拽

Python 工具包只含程序和模板；PDFium、OCR 模型、ONNX Runtime 等依赖按各自上游许可安装与分发。选型时也参考了 [MinerU](https://github.com/opendatalab/MinerU/blob/master/docs/en/reference/output_files.md) 与 [Pix2Text](https://github.com/breezedeus/Pix2Text)。
