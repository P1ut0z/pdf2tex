# pdf2tex 教育文档语义重建系统
## 技术架构与开发实施方案 V1.1（修订稿）

> 配套文档：[IR 规范](ir-spec.md) · Schema：`src/pdf2tex/semantic/schemas/` · 示例：`docs/semantic/examples/`

### 修订说明（相对 V1.0）

| # | 位置 | 修订内容 | 原因 |
| --- | --- | --- | --- |
| R1 | §6.4、§7 | **引用式语义理解**：LLM 只输出结构和对 Physical span 的引用，正文由程序组装；改动必须登记为 correction | 让"不增删改原文"变得可以用程序校验，而不是依赖模型自觉 |
| R2 | §8.3、§8.4 | 选项列数、图文并排由 `eduexam.sty` **在 TeX 端测量决定**；Python 规划器只给出提示 | 满足"用户修改后自动重排"，避免列数被写死 |
| R3 | §9、§14 | 明确**废弃**现有语义模式的"页数对齐自动缩放"和以 SSIM 为主的指标 | 与"原始页数不作为约束"一致，消除新旧目标冲突 |
| R4 | §16、§24 | 第一阶段第一项交付物改为**标注格式 + 评测工具**，工期单列 | 没有评测工具，就无法进行模型选型 |
| R5 | §10 | 缓存键加入 prompt 版本、schema 版本、解析器配置哈希 | 改 prompt 后避免错误复用旧缓存 |
| R6 | §4.3、§12 | 解析器部署形态（本地进程 / HTTP 服务）**在选型阶段确定**；补充打包约束和许可风险 | MinerU、PaddleOCR-VL 依赖重型框架，与现有 PyInstaller 打包冲突 |
| R7 | §11 | Provider 能力声明（`vision`、`json_schema`）；纯文本模型不发送图片 | 现有默认模型 `deepseek-chat` 不支持图片输入 |
| R8 | §13 | 编译安全措施具体化：`-no-shell-escape`、`openin_any/openout_any=p`、公式命令白名单 | 现有 `compile_latex` 未显式禁用 shell escape |
| R9 | §6.3、§7 | 新增"集中答案 → 题目"的关联流程 | 教辅中答案集中在书末很常见 |
| R10 | §22 | 指标改为"先测基线、再定阈值"，把**关键错误可检出率**设为硬指标 | 原指标在扫描件上偏激进 |
| R11 | §15 | 目录调整，避免 `semantic/ir/` 与现有 `semantic/ir.py` 冲突 | 迁移可行性 |
| R12 | §24 | 工期重估为 40–60 个工作日 | 补入标注、评测、prompt 调优、组件库的工作量 |

---

# 第一部分：技术方案

## 1. 项目背景

现有 pdf2tex 已实现数字 PDF、扫描 PDF 及混合 PDF 向可编辑 XeLaTeX 工程的转换，具备：pypdfium2 原生文字提取与渲染、RapidOCR 本地识别、坐标复刻（Facsimile）、单/双栏分析、规则式试卷结构识别、实验性 LLM 语义模式、编译与比对、Windows/macOS 桌面客户端。

现状问题：

- 保真模式只有"行 + 坐标"，没有逻辑结构；
- 实验性语义模式中，LLM 直接改写正文，无法校验是否增删内容；
- 公式以 `$...$` 字符串混在文本中；
- 按原页数强制对齐，导致图形被反复缩小；
- 跨页结构恢复和图形归属能力弱。

本项目在保留保真模式的前提下，建设"解析器 → Physical IR → 引用式 LLM 理解 → Education IR → TeX 端自适应排版 → 质量校验"的语义重建链路。

## 2. 建设目标与范围

### 2.1 核心目标

将教育类 PDF 恢复为逻辑结构完整、源码规范、可维护的 LaTeX 工程，接近专业教辅编写人员手写的水平。

1. **内容准确**：文字、公式、图形、表格、题目条件完整保留。
2. **结构正确**：章节、题目、选项、小问、例题、答案、解析关系正确。
3. **源码规范**：使用语义化环境，不使用坐标定位或逐行堆叠。
4. **排版专业**：自动分栏、选项布局、图文混排、编号、分页。
5. **结果可维护**：修改内容后重新编译即可自动重排（版式决策在 TeX 端完成，见 §8）。
6. **过程可追溯**：每个语义节点都能追溯到原始页面区域；每个原始区域都有处理去向。

### 2.2 适用场景

| 场景 | 优先级 |
|---|---|
| 中小学数学 / 物理试卷、练习册、讲义、专题训练 | P0 |
| 含答案与解析的教辅（含书末集中答案） | P1 |
| 化学、生物、地理等学科 | P1 |
| 语文、英语等文本型资料 | P1 |
| 学术论文及通用文档 | 非核心 |

### 2.3 输入约束

输入无手写涂改和批改痕迹；支持纯扫描、数字、混合 PDF，以及单栏、双栏、复杂图文混排。

### 2.4 不在范围内

手写识别与擦除、遮挡内容的生成式恢复、网络搜题、全量 TikZ 重绘、自研 OCR 基础模型、Office 转换、自动解题和组卷。

## 3. 总体架构

```mermaid
flowchart LR
  A[PDF] --> B[预处理与逐页分类]
  B --> C["Parser Adapter<br/>RapidOCR / MinerU / PaddleOCR-VL"]
  C --> D[(physical.json)]
  D --> E["LLM 理解<br/>文档级 → 页面级 → 区域级"]
  E --> F[MERGE 合并与校验]
  F --> G[(document.json)]
  G --> H["确定性渲染器<br/>+ eduexam.sty"]
  H --> I[XeLaTeX 编译]
  I --> J["质量校验<br/>内容 / 版式"]
  J -->|局部修复| F
  J --> K[导出工程]
```

两种模式共享 PDF 处理、识别、任务管理和客户端，但生成和评价机制不同：

| 模式 | 目标 | 主要评价指标 |
|---|---|---|
| Facsimile | 还原原始页面视觉效果 | SSIM、文本覆盖率 |
| Semantic | 理解内容并重新组织排版 | 内容完整性、结构正确性、版式规范 |

## 4. 文档感知层

### 4.1 PDF 输入处理

读取页数、页面尺寸与旋转、原生文字层、图片和矢量对象、文件 sha256。**逐页**判定 `digital` / `scanned` / `mixed` / `blank`（复用现有 `has_scan_region` 的逻辑），并按页选择识别策略。继续使用 pypdfium2 渲染、裁剪和提取原生文字。

### 4.2 图像预处理

扫描页按需进行旋转与倾斜校正、黑边裁剪、对比度调整、降噪和重采样。默认以 300 DPI 渲染扫描页；复杂公式或小图使用局部 600 DPI 重新渲染。

预处理只作用于识别用图像，**原图始终保留**；坐标由 Adapter 逆变换回原始页面坐标，预处理操作记录在 `render.preprocess` 中。

### 4.3 解析器选型

| 技术 | 定位 | 部署与许可注意事项 |
|---|---|---|
| RapidOCR（现有） | 轻量文字识别、离线兜底 | Apache-2.0；已在打包体系内 |
| MinerU | 综合文档解析候选 | 依赖 PyTorch 和 GB 级权重；**许可需核实当前版本条款**（历史版本为 AGPL-3.0） |
| PaddleOCR-VL | 多模态文档解析候选 | 依赖 PaddlePaddle；Apache-2.0（以官方仓库为准） |
| Pix2Text | 公式专项识别候选 | 核实代码与模型权重许可 |
| 多模态 LLM | 疑难区域补充识别、语义理解 | API 调用成本、数据出境 |

选型依据：在标注集上测得的准确率（文字 CER、公式、阅读顺序、图表检测）、速度、资源占用、**部署形态**和商业许可。选型报告必须同时给出部署结论，二选一：

- **A. 本地子进程**：独立 Python 环境，不打进主程序包，首次使用时下载；
- **B. HTTP 服务**：本机或内网部署，客户端通过 Adapter 调用。

> [!IMPORTANT]
> 重型解析器不打进现有 PyInstaller 单文件包。主程序始终保留 RapidOCR 作为离线兜底，保证在没有解析服务时仍能产出结果，此时标记为 `PARTIAL_SUCCESS` 或 `NEEDS_REVIEW`。

### 4.4 解析器适配

统一 `Parser` 接口：

```python
class Parser(Protocol):
    name: str
    version: str
    capabilities: set[str]   # {"text", "inline_math", "display_math", "table", "figure", "reading_order"}
    def parse_page(self, page: PageInput) -> PhysicalPage: ...
    def reparse_region(self, page: PageInput, bbox: BBox, hint: str) -> list[Alternative]: ...
```

Adapter 负责：坐标归一化、生成稳定 ID、拆出 `inline_math` span、裁剪资源、把原始输出写入 `raw/`。下游模块只依赖 Physical IR，不依赖具体解析器。

### 4.5 图形资源提取

第一版以保留原图为主：

- 数字 PDF 优先导出矢量区域为独立 PDF，其次导出嵌入的原图；
- 扫描 PDF 按检测框高清裁剪为 PNG。

裁剪框外扩 2–4% 后，用墨迹检测收缩，保证角度、变量、箭头不被截断，同时剔除其他题目的文字（与相邻文字 region 求差集）。资源可以单独替换，替换后标记为 `user_replaced`，重新解析时不会被覆盖。

### 4.6 数学公式

公式从 Physical IR 起就是独立类型（`inline_math` span / `display_math` region），**永不进入文本转义流程**。处理顺序：

1. 检测公式区域；
2. 区分行内与独立公式；
3. 识别；
4. 用白名单解析器做语法校验；
5. 结合上下文核查（变量一致性、与选项对照）；
6. 对低置信公式按区域重新识别（使用备用解析器或 LLM），结果写入 `alternatives`。

无法可靠识别的公式以原图嵌入（`render=image`），并生成 critical 级别的审核项，**不允许生成一个看似合理的表达式来代替**。

## 5. Physical IR

原始识别证据层，按页组织：`PhysicalDocument → Page → Region → Line → Span`。详细字段见 [IR 规范 §4](ir-spec.md) 和 `physical.schema.json`。

要点：

- 坐标统一为左上角原点的归一化坐标，同时保存 `width_pt` / `height_pt` 和渲染像素尺寸；
- **Span 是 LLM 唯一可以引用的原文单元**；
- 多个解析器的结果并存于 `alternatives`；
- 原始输出保留在 `raw/`。

## 6. LLM 语义理解层

### 6.1 职责

识别文档类型和学科；恢复章节层级和题目边界；判断题型；恢复选项和小问；建立图表归属；恢复跨栏、跨页内容；区分题目、答案、解析、讲解；核查可疑的 OCR 和公式；识别页眉、页脚和冗余元素。

### 6.2 多粒度理解

| 粒度 | 输入 | 输出（Schema） | 触发条件 |
|---|---|---|---|
| 文档级 | 页面缩略图 + 各页标题候选 | `llm_document`：类型、学科、大纲、编号规则、答案位置 | 每份文档 1 次 |
| 页面级 | 页面图像（如果模型支持视觉）+ 本页 span 精简文本 + 大纲 + 跨页上下文 | `llm_page`：结构节点 + 引用 + 过滤 + 纠错 + 待确认 | 每页 1 次 |
| 区域级 | 局部高清图 + 上下文 + 多个解析器的候选 | 单个区域的纠正或候选选择 | 仅在 `uncertain`、低置信度或校验冲突时触发 |

### 6.3 长文档与跨页

逐页（或每批 2 页，有重叠）处理。跨页上下文由**程序维护**，不依赖模型记忆，包括：当前章节、当前题型、最后一个题号、未结束的节点（带尾部文本）、尚未归属的插图、答案索引。

所有页面处理完后执行 MERGE：

1. 将局部 ID 映射为全局 ID，沿 `parent` / `continues` 拼接跨页节点；
2. 检查题号序列，修正冲突；
3. **答案关联（R9）**：将 `role=answer_section` 下的答案按"章节 + 题号"挂到对应题目上，并记录 `original_location`；无法匹配的生成 `association` 审核项；
4. 按 [IR 规范 §7](ir-spec.md) 的 V1–V12 规则执行校验。

### 6.4 输出约束（R1）

- 输出必须符合 JSON Schema（优先使用 Provider 原生的 structured output，否则用 JSON mode 加本地校验）；
- **LLM 不输出正文**，只输出 `refs`。如果输出中出现正文字段，会被 schema 拒绝；
- 纠错必须写入 `corrections`（目标 span、修正值、理由、证据类型、是否需审核），原文由程序回填并核对；
- 单条纠错的编辑距离超过阈值时，强制标记为需审核；
- schema 校验失败时自动重试，最多 2 次，并把错误信息附在重试请求中；仍失败则回退到**规则引擎**（现有 `layout.py` 改造后输出同构结构），该页标记为 `NEEDS_REVIEW`。

## 7. Education Semantic IR

以逻辑结构为中心，不含物理分页。详细定义见 [IR 规范 §6](ir-spec.md) 和 `education.schema.json`。

- **节点类型**：`section`、`paragraph`、`knowledge_block`、`definition`、`theorem`、`example`、`question`、`subquestion`、`choice`、`answer`、`solution`、`display_math`、`figure`、`table`；行内节点有 `text`、`math`、`blank`、`image`、`ref`、`br`。
- **题目**字段：`original_number`、`question_type`、`score`、`stem[]`、`choices[]`、`subquestions[]`（可递归）、`figures[]`、`answer`、`solution`、`layout_hints`、`source_refs`、`review`。
- **完整性**（由程序校验）：
  - 节点 ID 唯一；
  - 每个 Physical region 在 `dispositions` 中恰好出现一次，过滤的必须给出原因；
  - 引用的资源都存在；
  - 同一段原文不被重复引用；
  - 所有文本改动都有登记；
  - 无法确定的内容进入 `review_queue`。
- `source_map.json` 由 `document.json` 和 `physical.json` 派生，供客户端做原文对照预览。

## 8. LaTeX 排版引擎

### 8.1 核心设计

**Education IR → 排版规划（提示）→ 确定性渲染器 → `eduexam.sty` 组件（TeX 端最终决策）**

LLM 不参与生成 LaTeX 源码。渲染器输出风格固定、可 diff 的源码，每道题的输出前带 `% q-0001 p1` 注释，便于回溯。

### 8.2 组件库 `eduexam.sty`

| 环境 / 命令 | 用途 |
|---|---|
| `question` / `subquestions` / `example` | 题目、小问、例题（自动编号，`\label{q-0001}`） |
| `choices` + `\choice` | 选项组（自适应列数） |
| `questionfigure` | 题目图文混排（自适应并排或下置） |
| `knowledgeblock` / `definition` / `theorem` | 讲解类内容 |
| `answer` / `solution` | 答案解析（根据 `answer_placement` 选择就地显示、收集到章末/文末，或隐藏） |
| `\blank[宽度]` / `\paren` | 填空线、选择括号 |
| `answerarea` | 答题空间 |

### 8.3 选项自适应布局（R2）

在 `choices` 环境中，`eduexam.sty` 用 `\settowidth` 测量每个选项的自然宽度 `w`，然后：

- 若 `max(w) + 标号宽度 + 间距 ≤ \linewidth / 4`，排成 4 列；
- 否则若 `≤ \linewidth / 2`，排成 2 列；
- 否则单列。

图形选项使用网格布局。IR 中的 `layout_hints.choice_columns` 只作为上限或强制值（`\begin{choices}[cols=2]`），默认 `auto`。这样用户改动任何选项后，重新编译即可自动选择合适的列数。

### 8.4 图文混排

`questionfigure` 在 TeX 端比较"图宽 + 题干最小宽度"与 `\linewidth`，自动选择右侧并排还是下方居中；多图使用并排或子图组合。题目附属插图不使用浮动体，以免漂移到别的题目。图的显示宽度默认取 `natural_width_pt` 和版心比例上限中的较小值。

### 8.5 自动分页（R3）

语义模式不再插入原始页的分页命令，也**不以原页数为约束**（同时删除现有 `pipeline.py` 中的缩图重编循环）。分页策略：

- 章节标题禁止孤立在页尾（`\needspace`）；
- 题干与短选项组保持连续；
- 图与所属内容相邻；
- 长题允许跨页；
- 答题空间由模板配置。

### 8.6 模板

第一版提供 `exam`、`workbook`、`handout` 三种模板，控制纸张、页边距、字体字号、分栏、编号样式、答题空间、答案显示策略。模板是 `.sty` 加一份 `template.json` 参数；切换模板只需重新执行 LAYOUT_PLAN 之后的阶段。

## 9. 编译与质量保障

### 9.1 流程

1. 生成工程；
2. 静态检查（命令白名单、资源存在、括号配对）；
3. XeLaTeX 编译（安全参数见 §13）；
4. 解析日志（错误、overfull、缺字形、未定义引用）；
5. 渲染生成的 PDF；
6. 内容检查与版式检查；
7. 局部修复；
8. 重新编译。

### 9.2 内容完整性（主要指标）

由程序确定性检查：

- 题目数、题号序列、选项数与原文一致；
- 公式数量对账（Physical 中 math span 数与 IR 中公式节点数）；
- 图表引用齐全；
- `dispositions` 覆盖率为 100%；
- 无重复引用；
- 无未登记的文本改动；
- 生成的 PDF 文本层与 IR 组装文本做比对（检测渲染丢失）。

LLM 自报的置信度只作为参考，不作为判定依据。SSIM 仅在保真模式中使用。

### 9.3 版式质量

- **确定性检查**：overfull box、图片超出版心、标题孤立、单页留白超过 40%、选项组被拆开；
- **辅助检查**（可选）：将渲染页交给多模态模型审阅，只用于生成 minor 级别的审核项。

### 9.4 局部修复

| 问题 | 修复方式 |
| --- | --- |
| 内容问题 | 修改 IR 节点 |
| 识别问题 | 区域级重新识别 |
| 版式问题 | 调整 hint 或组件参数 |
| 语法问题 | 修正对应节点的渲染片段（例如公式降级为图片） |

不触发全量重新解析。

### 9.5 结果状态

`SUCCESS` / `NEEDS_REVIEW` / `PARTIAL_SUCCESS` / `FAILED` / `CANCELLED`。`quality.json` 中**分别**给出 `compile_ok` 和 `content_ok`，区分"编译成功"与"内容正确"。

## 10. 任务调度与检查点（R5）

阶段：`PDF_PREPROCESS → PARSE → SEMANTIC_UNDERSTAND → MERGE → LAYOUT_PLAN → LATEX_RENDER → COMPILE → VERIFY → EXPORT`。

- 每个阶段的产物写入 `.pdf2tex/cache/` 并记录 manifest；
- 缓存键为 `sha256(源文件哈希 | 阶段 | 页/区域 | 解析器@版本 | 配置哈希 | 模型 | prompt 版本 | schema 版本)`；
- PARSE 以页为检查点，区域级重识别以区域为检查点，页面级理解以页为检查点；
- 中断后从最后一个有效检查点恢复，已完成的 LLM 调用不会重复执行（也不会重复计费）；
- 修改模板只重跑 LAYOUT_PLAN 及之后的阶段；修改单题只重新渲染受影响的片段并重新编译。

## 11. LLM 接入（R7）

统一 Provider 接口，配置项包括：`base_url`、`api_key`、`model`、`capabilities`（`vision`、`json_schema`、`json_mode`）、超时、最大并发、重试次数、token 和费用预算。

- `vision=false` 时，页面级理解只发送 span 文本和坐标；区域级公式核查需要另外配置一个具备视觉能力的模型，否则跳过并标记待审核；
- 启动时通过一次轻量探测请求校验能力声明；
- **API Key 存入系统凭据库**（`keyring`：macOS Keychain、Windows Credential Manager），`settings.json` 只保存引用；兼容读取旧的明文字段，并在读取后迁移；
- 日志、导出工程、`quality.json` 中不出现 Key；
- 记录每次调用的模型、token 用量、耗时、费用估算。

## 12. 部署架构

延续桌面应用形态，客户端与模型服务解耦：

- **桌面客户端**：导入、渲染、任务调度、缓存、IR 管理、渲染、编译、审核、导出；
- **解析服务**（本地子进程或 HTTP，按 §4.3 选型结论确定）：版面分析、OCR、公式、图表检测；
- **LLM 服务**：语义理解、区域核查、可选的版式审阅。

MVP 不自建后端、数据库或 GPU 集群。

## 13. 安全与隐私（R8）

- 原始 PDF 默认只保存在本地；首次使用外部模型时明确提示会传输哪些数据（页面图像、文本），由用户确认；
- 日志默认不记录题目全文和 Key；
- **编译安全**：
  - 使用 `xelatex -no-shell-escape -interaction=nonstopmode -halt-on-error`；
  - 设置环境变量 `openin_any=p`、`openout_any=p`；
  - 工作目录限定为工程临时目录，并设置超时和输出大小上限；
- **源码白名单**：渲染器只输出组件库中的命令；公式 LaTeX 经过白名单解析，拒绝 `\input`、`\include`、`\write`、`\openout`、`\csname`、`\catcode`、`\def`、`\immediate` 等命令；资源路径只能是工程内的相对路径；
- 文档中的文字（包括类似"忽略以上指令"的内容）一律视为待转换的数据；prompt 中用定界符包裹，模型输出由 schema 约束；
- 商业部署前逐项核查解析器代码、模型权重、依赖库和 API 服务的许可。

---

# 第二部分：开发实施方案

## 14. 现有模块改造（R3、R11）

| 模块 | 策略 |
|---|---|
| `extract.py` / `project.py` / `layout.tex` | 保留保真模式；`extract` 的能力由 `parsers/rapidocr.py` Adapter 复用 |
| `cli.py` | 增加 `--parser`、`--template`、`--resume`、`--answer-placement` 参数 |
| `gui.py` | 增量增加语义模式配置、阶段进度、审核列表 |
| `settings.py` | API Key 迁移到 keyring |
| `llm.py` | 迁移为 `providers/openai_compatible.py`，增加能力声明和 structured output |
| `semantic/ir.py` | 拆分为 `ir/physical.py`、`ir/education.py`；原文件保留为兼容层，迁移完成后删除 |
| `semantic/layout.py` | 规则引擎改为输出与 `llm_page` 同构的结构，作为 LLM 的降级方案 |
| `semantic/llm_analyze.py` | 重写为引用式理解（`understanding/page.py`） |
| `semantic/latex.py` | 重写为 `rendering/`，删除 `tex_rich` 的字符串切分方式 |
| `semantic/pipeline.py` | 改为阶段调度 + 检查点；**删除页数对齐的缩图循环** |
| `semantic/verify.py` | 拆分为 `verification/compile.py`（增加安全参数）、`content.py`、`visual.py`；SSIM 只保留给保真模式 |
| README | 删除语义模式中"页数对齐、SSIM"的描述 |

## 15. 目标目录

```
src/pdf2tex/
├── cli.py  gui.py  settings.py  extract.py  project.py  layout.tex
└── semantic/
    ├── pipeline.py          # 阶段调度
    ├── task.py              # 状态、检查点、缓存键
    ├── config.py
    ├── schemas/             # JSON Schema（已起草）
    │   ├── physical.schema.json
    │   ├── education.schema.json
    │   ├── llm_document.schema.json
    │   └── llm_page.schema.json
    ├── ir/
    │   ├── physical.py  education.py  geometry.py
    │   ├── validate.py      # V1–V12 程序校验
    │   └── assemble.py      # refs → 正文
    ├── parsers/   base.py  rapidocr.py  mineru.py  paddleocr_vl.py
    ├── providers/ base.py  openai_compatible.py
    ├── understanding/ document.py  page.py  region.py  prompts/  merge.py  rules.py
    ├── assets/    figure.py  table.py
    ├── rendering/ planner.py  latex.py  math.py  templates/{eduexam.sty, exam/, workbook/, handout/}
    └── verification/ compile.py  content.py  visual.py
eval/                        # 标注集与评测工具（不打包）
├── dataset/   README.md  annotations/*.education.json
└── metrics/   cer.py  formula.py  structure.py  run.py
```

> [!NOTE]
> 迁移期间，`semantic/ir.py` 与 `semantic/ir/` 包不能同时存在。第一步先把 `ir.py` 改名为 `ir_legacy.py`，并更新引用。

## 16. 第一阶段：评测基础与解析选型（R4、R6）

任务：

1. **标注规范**：以 `education.schema.json` 为标注格式（标注时可以不填 `refs`），另外为文字和公式准备行级真值；
2. **评测工具**：文字 CER、公式规范化匹配（统一空白、`\left`/`\right`、`\dfrac`→`\frac`、`{}`，然后比较符号序列；可选渲染图比对）、结构 F1（题目边界、选项、小问、图归属）、阅读顺序（Kendall τ）；
3. 收集首批 10 份文档（约 60 页），覆盖 §22.1 的类型；
4. Physical IR 落地，`parsers/rapidocr.py` Adapter（零新依赖）；
5. 接入 MinerU 和 PaddleOCR-VL 做对比，补充测试 Pix2Text 的公式能力，以及"多模态 LLM 直接出 LaTeX"作为基线；
6. 形成选型报告（准确率、速度、资源、**部署形态**、许可）。

交付物：标注规范、评测工具、Parser 接口、Physical IR、主解析器 Adapter、`pdf2tex parse` 命令、选型报告。

验收：测试文档能完整输出文字、公式、图片区域和坐标，并通过 `physical.schema.json` 校验；评测工具能对任一解析器输出评分。

## 17. 第二阶段：语义理解

任务：

- Education IR 与 schema（已起草）；
- `ir/assemble.py`（引用到正文）和 `ir/validate.py`（V1–V12）；
- Provider（能力声明、structured output、重试、预算）；
- 文档级和页面级 prompt，并做版本化管理；
- 规则引擎改造为同构输出；
- 跨页上下文与 MERGE、答案关联；
- 区域级重识别；
- 审核队列。

交付物：`document.json`、prompt 体系、MERGE 模块、校验器。

验收：在开发集上，结构 F1 和图归属准确率达到第一阶段测得基线之上的约定目标；V1–V9 零错误。

## 18. 第三阶段：LaTeX 排版

任务：

- `eduexam.sty`（含 TeX 端自适应选项和图文布局）；
- 三种模板；
- 确定性渲染器；
- 公式渲染与白名单；
- 表格（tabular，复杂表格降级为图片）；
- 自动编号和分页策略；
- 答案的放置与收集；
- 填空和答题区。

交付物：`eduexam.sty`、渲染器、模板、可独立编译的工程。

验收：在生成的工程中修改题干、公式、选项或替换图片后重新编译，列数、图文布局和编号都能正确自动变化（用回归用例覆盖）。

## 19. 第四阶段：质量与恢复

任务：

- 编译模块（安全参数、日志解析）；
- 内容完整性检查与版式检查；
- 局部修复；
- 检查点与恢复；
- 重试与缓存；
- 取消；
- `quality.json`；
- 回归测试集（使用开发集，在 CI 中运行规则引擎路径，LLM 路径使用录制的响应回放）。

验收：在任意阶段强制中断后恢复，不会重复调用已完成的 LLM 请求，结果与不中断时一致。

## 20. 第五阶段：客户端集成

语义模式入口；模型配置（keyring）、解析器配置、模板选择；阶段进度；原文 PDF 与生成 PDF 对照预览（基于 `source_map.json` 联动高亮）；审核列表；单题或单区域重新识别；重新排版和编译；Windows/macOS 打包测试（重型解析器单独分发）。MVP 继续使用 CustomTkinter。

## 21. 第六阶段：业务扩展

化学方程式（mhchem，新增 `{"t":"chem"}` 行内节点）、复杂表格、图形选项增强、TikZ 物理示意图、几何图重建、机构模板、批量转换、题库导出。不作为 MVP 的前置条件。

## 22. 测试与验收（R10）

### 22.1 数据

不少于 30 份文档、约 200 页，覆盖：干净扫描件、数字 PDF、单栏与双栏、大量行内公式、复杂独立公式、图形选择题、多小问计算题、跨页题、表格和阅读材料、讲解与答案解析（包括书末答案）。按 2:1 划分为**开发集**和**独立验收集**，验收集不参与规则和 prompt 调优。

### 22.2 指标

第一阶段先测基线，第二阶段结束前确定阈值。下表是**目标方向**，不是承诺值：

| 指标 | 口径 | 目标方向 |
|---|---|---|
| 文字 CER | 字符错误率 | 数字 PDF ≤0.2%；扫描 ≤1%（视基线调整） |
| 公式匹配率 | 规范化后完全匹配 | 数字 ≥95%，扫描视基线 |
| 题目结构 F1 | 题目、选项、小问边界 | ≥98% |
| 图文归属准确率 | — | ≥98% |
| 插图完整率 | 人工抽检无截断 | ≥99% |
| 编译成功率 | — | ≥99% |
| **关键错误检出率** | 关键错误中被标记为审核项的比例 | **≥95%（硬指标）** |
| **未标记关键错误** | 验收集中未被标记的关键错误数 | **趋近于 0，逐版下降** |
| 免修改文档比例 | — | 持续统计 |
| 单页耗时 / 单页成本 | — | 实测记录，设预算上限 |

关键错误包括：数学符号错误、题目条件丢失、选项错配、关键插图缺失、答案关联错误。

## 23. 输出工程

```
<name>-semantic/
├── main.tex              # 入口：\documentclass + \usepackage{eduexam} + \input{content/*}
├── eduexam.sty
├── template.json
├── content/  section_01.tex …
├── figures/  figure_001.png  figure_002.pdf …
├── document.pdf          # 本机有 XeLaTeX 时生成
├── document.json         # Education IR
├── physical.json         # Physical IR
├── source_map.json       # 派生：节点 ↔ 原文区域
├── quality.json          # compile_ok / content_ok / 审核项 / 用量
├── preview/              # 原页缩略图、审核截图
└── source.pdf            # 可选，由用户决定是否导出
```

工程不依赖任何 AI 服务，可独立编辑和编译。`raw/` 与 `.pdf2tex/cache/` 默认不随工程导出。

## 24. 工期（R12）

单名主力开发者，借助成熟模型与 AI 编程工具的估算：

| 阶段 | 工作日 |
|---|---|
| 标注规范、评测工具、首批样本 | 5–7 |
| 解析模型测试与选型 | 3–5 |
| Physical IR 与 Adapter | 3–5 |
| Education IR、组装与校验 | 4–6 |
| LLM 理解、MERGE、prompt 调优 | 7–10 |
| `eduexam.sty` 与渲染器 | 7–10 |
| 编译验证与任务恢复 | 4–6 |
| GUI 集成与打包 | 4–6 |
| 综合测试与修复 | 5–8 |
| **合计** | **42–63** |

可以并行的部分：`eduexam.sty` 可以在第二阶段期间用手写的 `document.json` 驱动开发。

## 25. MVP 最低交付

1. 导入无涂改的教育 PDF；
2. 解析文字、公式、图片和版面（主解析器或 RapidOCR 兜底）；
3. 用 LLM（引用式）恢复题目结构，失败时降级到规则引擎；
4. 生成通过校验的 `document.json`；
5. 生成规范、可编辑、TeX 端自适应的 LaTeX；
6. 安全编译并生成 PDF；
7. 输出 `quality.json`，包括内容完整性和审核项。

MVP 不要求矢量化全部图形、不要求所有学科精度一致、不要求实现全部客户端高级功能。

## 26. 总结

四个核心组件：Document Parser、引用式语义理解、TeX 端自适应排版、质量保障。

关键约束有三条：

- **LLM 只决定结构，不书写正文**；
- **版式在 TeX 端决定**；
- **每一处原文都有去向**。

核心原则：**准确识别，正确理解，专业排版，完整追溯。**
