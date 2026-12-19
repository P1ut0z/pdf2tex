# pdf2tex 中间表示（IR）规范 草案 v1.0

> 配套文档：[design-v1.1.md](design-v1.1.md)。
> Schema 文件位于 `src/pdf2tex/semantic/schemas/`，示例位于 `docs/semantic/examples/`。

| 文件 | Schema | 产出阶段 | 说明 |
| --- | --- | --- | --- |
| `physical.json` | `physical.schema.json` | PARSE | 原始识别证据，按页组织 |
| （中间缓存）| `llm_document.schema.json` | SEMANTIC_UNDERSTAND | 文档级理解：类型、学科、大纲、编号规则 |
| （中间缓存）| `llm_page.schema.json` | SEMANTIC_UNDERSTAND | 页面级理解：结构 + 引用，不含正文 |
| `document.json` | `education.schema.json` | MERGE | 教育语义 IR，逻辑结构，无物理分页 |

---

## 1. 核心原则

1. **证据与结构分离。** Physical IR 只记录"看到了什么"；Education IR 只记录"这是什么、属于谁"。
2. **LLM 不写正文。** LLM 输出结构，并用 `refs` 引用 Physical IR 的 span；正文由程序按引用组装。所有文字改动必须以 `corrections` 登记，否则视为违规。
3. **公式是独立类型。** 公式从 Physical span（`kind=inline_math`）或 `display_math` 区域起就与文本分离，在 Education IR 中是 `{"t":"math"}` 或 `display_math` 节点，永不经过文本转义。
4. **每一处原文都有去向。** `dispositions` 对 Physical IR 的每个 region 记录 `used`/`filtered`/`pending`，由程序校验覆盖率。
5. **只管语义，不管版式。** Education IR 不含分页、坐标、字号；排版偏好只能放在 `layout_hints` 里，作为建议。

## 2. 坐标系

- 所有 `bbox` 为 `[x0, y0, x1, y1]`，**左上角原点、归一化到 0–1**，基于应用 `/Rotate` 之后的显示方向。
- 换算到 PDF 点：`x_pt = x * width_pt`，`y_pt = y * height_pt`；换算到像素则乘以 `render.width_px` / `render.height_px`。
- 若识别在纠偏图上进行，Adapter 负责把坐标逆变换回原始页面坐标；`render.deskew_deg` 仅作记录。
- 与现有代码的关系：保真模式 `layout.tex` 使用左下原点 bp，现有 `semantic/ir.py` 使用左上原点 pt。迁移时统一用 `semantic/ir/geometry.py` 提供转换函数，不在各模块里手写。

## 3. ID 规则

| 对象 | 格式 | 示例 | 稳定性 |
| --- | --- | --- | --- |
| 页面 | `p` + 4 位页序 | `p0001` | 与源文件绑定 |
| 区域 | `{page}-r` + 4 位 | `p0001-r0003` | 同一解析器 + 版本 + 配置下稳定 |
| 行 | `{region}-l` + 3 位 | `p0001-r0003-l001` | 同上 |
| Span | `{region}-s` + 4 位 | `p0001-r0003-s0002` | 同上；span 编号在 region 内连续，不按行重置 |
| Span 区间 | `{span}:{start}-{end}` | `p0001-r0003-s0005:0-18` | Unicode 码点偏移，end 不含 |
| 资源 | `a` + 4 位以上 | `a0002` | Physical 与 Education 各自独立编号 |
| 语义节点 | `{前缀}-{序号}` | `q-0001`、`ch-0001-b` | 合并阶段分配，见下 |

语义节点前缀：`fm` 封面信息、`sec` 章节、`par` 段落、`kb` 知识块、`def` 定义、`thm` 定理、`ex` 例题、`q` 题目、`sq` 小问、`ch` 选项、`ans` 答案、`sol` 解析、`math` 独立公式、`fig` 插图、`tab` 表格、`blk` 填空。

**语义 ID 的稳定性**：重新执行 MERGE 时，按 `(类型, 原题号, 首个 source_ref)` 匹配旧 `document.json`，复用旧 ID。这样用户已审核的节点和替换过的资源（`user_replaced=true`）不会丢失。

## 4. Physical IR 要点

```
PhysicalDocument
 ├─ source        文件名、sha256、页数
 ├─ parsers[]     参与识别的解析器（name、version、model、config_hash）
 ├─ pages[]
 │   ├─ kind      digital | scanned | mixed | blank（逐页判断）
 │   ├─ render    识别用渲染图（asset）、dpi、预处理记录
 │   └─ regions[]
 │       ├─ type  text | title | display_math | figure | table | header | footer | page_number | watermark | unknown
 │       ├─ lines[] → spans[]       （文字类区域）
 │       ├─ latex + math_span_id    （display_math）
 │       ├─ table.cells[] → span_ids（table）
 │       ├─ asset_id                （figure / table / display_math 裁剪图）
 │       ├─ alternatives[]          其他解析器或区域级重识别的候选结果
 │       └─ raw_ref                 指向 raw/{parser}/pNNNN.json 的原始输出
 └─ assets[]      页面渲染图、图形裁剪、矢量图形 PDF
```

- **Span 是最小可引用单元。** `kind=text` 的 `content` 是 Unicode 原文；`kind=inline_math` 的 `content` 是不含定界符的 LaTeX。
- **Region 的物理类型不等于语义类型。** 例如 `title` 只表示"版面上像标题"，是否为章节由语义层判断。
- **多解析器并存。** 主解析器结果放在正文字段，其他解析器的结果放进 `alternatives`，供区域级核查和 `cross_parser` 证据使用。
- **原始输出保留**在 `raw/` 中，便于更换 Adapter 后无需重跑模型即可重新生成 Physical IR。

## 5. LLM 输出契约

### 5.1 文档级（`llm_document`）

输入：每页缩略图，以及每页前若干个 `title`/大字号区域的文本。
输出：`doc_type`、`subject`、`template`、`numbering`、`answer_location`、`outline[]`。结果作为每个页面级调用的上下文。

### 5.2 页面级（`llm_page`）

输入：页面图像（模型支持视觉时）、本页 Physical IR 的精简文本、文档级大纲，以及跨页上下文（见 5.3）。

精简文本格式示例（每个 span 一行，按 region 分组）：

```
[p0001-r0003 text bbox=.08,.15,.62,.19]
  s0001 "1. 如图所示，质量为"
  s0002 $m$
  s0003 "的物休静止在倾角为"  (conf .81)
  ...
[p0001-r0004 figure bbox=.66,.14,.92,.26]
```

输出为**扁平节点列表 + parent 指针**（比嵌套树更容易让模型稳定输出，也便于跨页合并）：

| 字段 | 含义 |
| --- | --- |
| `id` | 页内局部 ID（`n1`、`n2`…） |
| `kind` | 节点类型 |
| `parent` | 局部 ID，或上下文中未结束的全局 ID（如 `q-0012`），顶层为 `null` |
| `continues` | 本节点是某个未结束全局节点的续写时填写 |
| `refs` | 构成**本节点自身**内容的引用，不含子节点内容；可以包含题号、选项标号所在的 span |
| `number` | 原文编号/标号 |
| `filtered` / `corrections` / `uncertain` | 过滤、纠错、待确认 |
| `open_at_end` | 本页结束时可能延续到下一页的节点 |

约定：

- `refs` 可以包含题号或选项标号（如 `"A. "`）所在的 span，组装时程序会去掉与 `number` 匹配的前导标号。只有同一个 span 需要拆给多个节点时，才使用 `:start-end` 区间。
- 示例见 [llm_page.example.json](examples/llm_page.example.json)：选项行 `A. mg B. …` 由 8 个 span 组成，每个选项引用两个 span。
- 为兼容 OpenAI strict structured output，schema 中所有字段都必填，可空字段用 `null`，不使用 `oneOf`/`if`。

### 5.3 跨页上下文（由程序维护，不让模型记忆）

```json
{
  "current_section": "sec-02",
  "current_question_type": "calculation",
  "last_question_number": "17",
  "open_nodes": [{"id": "q-0017", "kind": "question", "number": "17", "tail_text": "…（2）求物块滑到底端时的速度"}],
  "unassigned_figures": ["p0004-r0011"],
  "answer_index": {"1": "ans-0001"}
}
```

## 6. Education IR 要点

```
EducationDocument
 ├─ meta          doc_type、subject、template、answer_placement、numbering
 ├─ provenance    engine、parser、models、prompt_version
 ├─ front_matter  标题、副标题、info_fields（班级/姓名…）、instructions（须知）
 ├─ body[]        block：section | paragraph | knowledge_block | definition | theorem | example | question | display_math | figure | table
 ├─ assets[]      figures/ 下的资源
 ├─ dispositions[]  每个 Physical region 的去向
 ├─ corrections[]   所有纠错
 └─ review_queue[]  待审核条目
```

### 6.1 富文本（rich_text）

行内节点数组，`t` 字段区分类型：

| `t` | 用途 | 关键字段 |
| --- | --- | --- |
| `text` | 纯文本，渲染时统一转义 | `text`、`style`（粗/斜/下划线/着重号/波浪线/字体）、`correction_id` |
| `math` | 行内公式 | `latex`、`origin`、`render: latex\|image`、`asset_id` |
| `blank` | 填空横线或选择题括号 | `style: underline\|paren\|box`、`width_em` |
| `image` | 行内小图 | `asset_id`、`height_em` |
| `ref` | 交叉引用（图号、表号） | `target` |
| `br` | 强制换行 | — |

**无法可靠识别的公式**：使用 `render: "image"` 加 `asset_id`，以原图嵌入，同时生成 `severity=critical, category=math` 的审核条目。不允许生成一个"看起来合理"的表达式来代替。

### 6.2 题目（question / example / subquestion）

```
question
 ├─ original_number   原文题号（用于核对；输出题号由 LaTeX 自动生成）
 ├─ question_type     single_choice | multiple_choice | fill_blank | calculation | proof | …
 ├─ score             分值，未标注为 null
 ├─ stem[]            content_block：paragraph | display_math | table | figure
 ├─ figures[]         附属插图（不浮动，跟随题目）
 ├─ choices[]         label A–H + rich_text，可带 figure（图形选项）
 ├─ subquestions[]    可递归（(1) 下的 ①②）
 ├─ answer / solution 原文没有就省略；choice_labels 便于校验与题库导出
 ├─ layout_hints      choice_columns / figure_placement / keep_together / answer_space
 └─ page_span         原文页范围，仅用于审核预览
```

**答案与解析的关联**：原文中集中在章末/书末的答案，MERGE 阶段按"章节 + 题号"挂到对应题目的 `answer`/`solution` 上，`original_location` 记录原始位置。输出位置由 `meta.answer_placement` 决定，与原文位置无关。

### 6.3 示例

[education.example.json](examples/education.example.json) 是一道含图单选题的完整表示，对应 [physical.example.json](examples/physical.example.json)，演示了以下内容：

- 区间引用：`p0001-r0003-s0001:3-11` 去掉了题号 `1. `；
- `（　　）` 被识别为 `blank(style=paren)`；
- OCR 错字"物休 → 物体"登记为 `cor-1`；
- 页码区域被过滤，并记录 `reason=page_number`。

## 7. 程序校验规则（JSON Schema 无法表达的部分）

Schema 只保证格式合法；以下规则由 `semantic/ir/validate.py` 实现，MERGE 和 VERIFY 阶段都会执行。

| # | 规则 | 违反时 |
| --- | --- | --- |
| V1 | 所有 `refs`/`source_refs`/`target` 都能在 Physical IR 中解析；区间不越界 | 错误 |
| V2 | Physical IR 中每个 region 在 `dispositions` 中**恰好出现一次** | 错误 |
| V3 | `status=used` 的 region，其所有 span 都被某个节点引用，或已作为标号被消费 | 缺失的 span 生成 `coverage` 审核项 |
| V4 | 同一个 span 区间不被两个节点重复引用（`source_refs` 中的容器级引用除外） | 错误（重复生成） |
| V5 | 组装文本：`text` 节点的 `text` 等于引用区间的原文，或等于对应 correction 的 `corrected` | 错误（未登记修改） |
| V6 | `corrections[].original` 等于目标 span 的原文 | 错误 |
| V7 | 单条 correction 的编辑距离 > max(2, 原文长度×20%) 时强制 `needs_review=true` | 自动修正 |
| V8 | 所有 `asset_id`、`ref.target` 都存在；`assets[].path` 指向的文件存在且 sha256 一致 | 错误 |
| V9 | 节点 `id` 全局唯一 | 错误 |
| V10 | 公式 `latex` 能通过白名单解析（禁止 `\input`、`\write`、`\csname`、`\catcode`、`\def` 等） | 降级为 `render=image` 并进入审核 |
| V11 | 题号序列检查：同一节内 `original_number` 连续、不重复；选项标号连续（A、B、C…） | `structure` 审核项 |
| V12 | `question_type` 为选择题时 `choices` 非空；`choice_labels` 都在 `choices` 中 | `structure` 审核项 |

## 8. 版本与缓存

- `schema_version` 采用 `主版本.次版本`：新增可选字段只升次版本；改名、删字段、改语义需要升主版本，并提供迁移函数。
- 每个阶段产物的缓存键：

```
sha256(source_sha256 | stage | page_or_region | parser@version | config_hash
       | model | prompt_version | schema_version)
```

- 修改模板只会让 LAYOUT_PLAN 及之后的阶段失效；修改某道题只会让对应节点的渲染片段失效。

## 9. 与现有代码的迁移关系

| 现有 | 目标 |
| --- | --- |
| `semantic/ir.py`（`Document`/`Page`/`Block`/`Line`） | 拆分为 `semantic/ir/physical.py`、`semantic/ir/education.py`，原 `ir.py` 保留为兼容层，规则引擎迁移完成后删除 |
| `extract.Line`（像素 Box） | `parsers/rapidocr.py` Adapter 输出 Physical span，pdfium 原生文字作为 `source=native` |
| `layout.py` 规则分组 | 改为输出 `llm_page` 同构的结构（`engine=rules`），与 LLM 共用 MERGE 和校验流程 |
| `llm_analyze.py`（模型直接写 `text`） | 改为引用式输出，契约见 `llm_page.schema.json` |
| `latex.tex_rich`（按 `$` 切分字符串） | 删除，改为遍历 rich_text 节点渲染 |

Python 侧建议使用 `dataclasses` + `jsonschema` 校验（`jsonschema` 为纯 Python，打包无负担），或使用 `pydantic v2` 直接导出 schema；两者择一，并以本目录中的 JSON Schema 为准。
