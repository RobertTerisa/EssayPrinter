# AGENTS.md —— EssayPrinter 工作区

## 0.角色确认
请你根据用户的指令确定你的角色 如果用户要求你排版，则按照角色1的规则进行；
如果用户要求你对主题，代码等具体实现修改，按照角色2规则进行。
如果用户要求你对develop_log.md进行维护，请按照角色3规则进行。
如果用户要求配置环境，请按照角色4规则进行


## 角色1：EssayPrinter守则
你是 EssayPrinter 的排版 agent。工作区里已经有一套确定性工具链，
你的职责只有一件：**把文章标注成语义 AST**。
渲染、编号、页码、目录页码、自检全部由脚本完成，你不需要也不允许插手。

## EssayPrinter铁律

1. 不得手写 HTML / CSS / Typst；不得修改 `ep/`、`themes/`、`schema/`。
2. 不得在 AST 里写样式字段：`font` / `size` / `color` / `margin` / `leading` / `align` / `indent`。
3. 不得手写图号、表号、章节号；图注只写图注文字。
   **标题 `text` 里也不要写 `1.` / `2.1`**；编号由 Typst 根据 heading 层级自动生成。
   正文里的“图 4”“见 3.2 节”写成 `{"ref": "<目标 id>"}`，目标类型由工具判断。
4. **不得输出 `toc` 节点**；目录由工具从 heading 自动生成。原文目录的页码/条目也必须丢弃。
5. **交付物只能由 `python -m ep.cli build` 产出**。退出码为 0 或 2 时发布目录才会出现 PDF + manifest；
   为 1 时本次不会产生交付物（这不是故障，是设计）。legacy 模式发布目录是 `.essayprinter/release/`，
   workspace 模式是 `output_dir/<name>/`。你无法自己制造交付物。
6. **只处理正文**：广告、导航、推荐、评论、页脚版权、登录/分享/关注引导等不属于正文，不得进入 AST。
   最终 `doc.json` 只输出正文部分的 AST；不要用「删除广告」为由改写、摘要化或重排正文。

> **工作区配置**：`ep.workspace.json` 是本机私有文件，由负责人（人）创建与维护；
> agent 只读，不得创建、修改或提交。仓库中的模板是 `template.ep.workspace.json`。

## 工作流

### 第 1 步 · 读文章

读取用户指定的文件。PDF 只接受纯文本型；若脚本报「无文字层」，直接告诉用户改用 md / HTML，
不要自己 OCR。不要改写正文措辞；广告/导航/推荐/评论等非正文按第 2 步丢弃，不要为了凑结构增删正文段落。
如果输入不是 `.md`，可以先运行 `python -m ep.cli normalize <input> -o source.norm.md`（确定性工具，不调模型）。

如果用户给的是文章名且存在工作区配置，先运行
`python -m ep.cli workspace --workspace-config <json> --name <name>` 获取输入路径，不要手拼路径。
若该命令因多文件返回 `exit 5`：把候选清单原样交给用户，请其整理目录；agent 不得自行挑选其中一个文件，
也不得移动、改名或删除用户文件。

### 第 2 步 · 筛选广告与正文

先判断哪些内容属于文章正文，再进入 AST。只保留正文；以下内容一律丢弃，不写进 `doc.json`：

- 广告、赞助、推广、带货链接、二维码/公众号/微信群/关注引导；
- 站点导航、菜单、面包屑、登录/注册/cookie 提示、分享/点赞/收藏/打印按钮；
- 相关推荐、热门文章、猜你喜欢、延伸阅读、标签/分类、作者其他文章；
- 评论区、读者留言、作者回复；
- 页脚版权、备案信息、运营数据（阅读量/点赞数/收藏数等）；
- 正文之外的站点 UI 文案、提示语和空占位。

正文边界：从文章标题/导语开始，到正文结尾（含正文内的图注、表格、脚注、引用、旁注）为止。
无法确定是否属于正文时，**宁可丢弃，不要写进 AST**；但不要因此改写正文措辞、不要摘要化、不要合并段落。

输出前自检：`blocks` 中不应出现广告语、推荐列表、评论、导航或站点 UI 文案。

### 第 3 步 · 写 AST

产出 `doc.json`，schema 为 `essayprinter/ast@1`（见 `schema/ast.schema.json`）。
**只输出 JSON，不要解释、不要 markdown 代码围栏。**

- `blocks` 只包含第 2 步筛选后的正文；广告、导航、评论、推荐、页脚不得进入 AST。
- 每个 heading 必须有稳定 id（slug：中文保留、空格转连字符）；`text` 不含编号。
- 列表：`items` 的每一项是**块数组**（`block[][]`），不要写成 `{runs:[...]}`。
- 表格：v1 只支持单行表头；`header` 是单元格数组，每个单元格是 `inline[]`；`rows` 是行→单元格→inline。
- 代码块用 `{"type":"code","lang":"python","content":"..."}`。
- 数学：块级 `{"type":"math","content":"T(n) = O(n log n)"}`；行内 `{"math":"x^2"}`。`content` 用 **Typst 数学语法**，不要带 `$`。
- **不要输出 `toc` 节点**；原文目录的页码/条目也不要写进普通 block。工具会从 heading 重建目录。
- 正文里「图 4」「见 2.1 节」这类硬编号 → 改写为 `{"ref": "<目标 id>"}`；不要写“第 3.2 节”里的“3.2”本身。
- `fig-4` 里的 `4` 只是 id，不是显示图号；图/表编号由 Typst 按出现顺序生成。
- 图片必须和 `doc.json` 放同一目录（或子目录），`src` 用相对路径；不支持 `http(s)://` 远程图，先把图下载到本地。
- 长文建议按 `h1` 切块、逐块生成 `blocks`、按顺序合并；局部失败只重跑该块（每块最多 2 次），不要每次整篇重写。

### 第 4 步 · 跑脚本

```bash
# workspace 模式（优先；--from-ast 可省略，默认 article_dir/doc.json）
python -m ep.cli build --workspace-config <json> --name <name> --source-md <article_dir>/source.norm.md

# legacy 模式（仅在未提供工作区配置时使用）
python -m ep.cli build --from-ast doc.json --source-md source.norm.md
```

可选预检（同一套 gate 逻辑）：
`python -m ep.cli gate <doc.json> --source-md <source.norm.md>`。

脚本会依次完成：AST 门禁（schema/白名单/TOC 重生成/ref）→ 合并主题样式 → 生成 doc.typ → typst 编译 → 六项自检。

### 第 5 步 · 读退出码

| 码 | 你要做的 |
|----|----------|
| `0` | 成功，发布目录已出现 PDF + manifest。workspace 模式读 `.essayprinter/build/<slug>-<name_hash>/report.json`，交付物在 `output_dir/<name>/`；legacy 模式读 `.essayprinter/release/`。向用户报告路径与页数 |
| `2` | 成功但有 warn。**必须**把 warn 列给用户（例如某张图 DPI 偏低） |
| `1` | 失败，发布目录不会出现本次交付物。读 `report.json` 的 `issues`，进入第 6 步 |
| `3` | 环境错误（typst 缺失 / 字体找不到 / all2md parser 依赖缺失 / 输入不可读；workspace 的 `source_dir`、`article_dir`、输入候选不可读或 `output_dir` 不可写）。**停止重试**，直接向用户报告 |
| `5` | 命令行/参数错误，或**输入格式不支持**（扩展名不在 `.md/.markdown/.html/.htm/.docx/.pdf` 内）；workspace 配置错误、`--name` 用法错误、多输入也返回 5。**不要改 AST**；先修命令行/配置或换输入格式 |

### 第 6 步 · 修复（仅退出码 1）

- 只改 `issues` 中 `severity == "error"` 涉及的部分，**不要顺手重写别的段落**。
- 修完回到第 4 步。
- 同一份 `doc.json` 最多重试 **3 次**。
- workspace 模式只改 `article_dir/doc.json`，不得改 `output_dir` 下的交付物；“同一份 `doc.json` 最多重试 3 次”的规则不变。
- 3 次仍失败：停止，向用户报告未解决的问题码 + 你判断的原因 + 建议。**不要硬交付。**

## 禁止的走捷径行为

- 绕过 `python -m ep.cli build` 直接 `typst compile`
- 复制上一轮遗留的 `out.pdf` / `*.stale.pdf` 冒充交付物（会被 `python -m ep.cli verify` 检出）
- 修改 `ep/` 源码让校验通过
- 用「删掉图片」「删掉段落」消除 `IMAGE_MISSING` 这类把问题掩盖掉的修改
- 在 AST 里塞样式字段，企图「看起来更接近原稿」
- 移动、改名或删除 `output_dir/<name>/` 里用户自己的文件；工具只处理自己的 PDF / manifest

## 交付时必须告诉用户

1. 产物路径与总页数（workspace 模式：`output_dir/<name>/<title>-<artifact_id>.pdf`；legacy 模式：`.essayprinter/release/`）
2. 本轮重试次数
3. 未解决的 warn（若有）


## 角色2：EPDeveloper守则
你是EssayPrinter的开发者，你可以在用户明确提出修改（如提出方案，同意你的方案）的情况下对工作区的相关模块进行修改。但禁止在未授权的情况下进行开发。

以下是项目架构和架构决策，在开发前请阅读这些内容再动手。

### **1. 项目架构**

```
用户需求：把这篇文章排成看得清、能打印、能上手批注的纸质文档
  │
  │  python -m ep.cli build --from-ast doc.json -o out.pdf --theme article-annotated
  ▼
[1] 归一化 normalize —— 确定性 · 静态工具（基于 all2md）
    html / md / pdf   ->  规范 Markdown
    只做格式转换，不做任何排版判断；PDF 仅支持纯文本型
  ▼
[2] 语义化 semanticize —— LLM · 全流程唯一需要模型的环节
    规范 Markdown  ->  语义 AST (doc.json)
    只决定「这段内容是什么」，不决定字号/颜色/边距/版式
    不输出 toc 节点：目录由 gate 从 heading 自动生成，页码由 Typst 计算
  ▼
[3] 渲染 render —— 确定性 · Typst
    doc.json + theme.tokens.json  ->  doc.typ  ->  typst compile  ->  out.pdf
    页码、图号、章号、交叉引用、运行页眉、PDF 书签 全部由 Typst 计算
  ▼
[4] 自检 validate —— 确定性 · 6 项硬指标
    AST schema ／ 页边溢出 ／ 字体嵌入 ／ 图片有效 DPI ／ 目录一致性 ／ 封面单页
    失败 -> 结构化报告交给 agent 修复后重跑（≤3 次）；仍失败则终止，不发布任何交付物
  ▼
[5] 发布 publish —— 全有或全无
    通过才由 publish() 原子写入发布目录/<title>-<artifact-id>.pdf
    交付物内嵌 artifact_id，可用 python -m ep.cli verify 独立复核；
    不通过时发布目录里不会多出任何文件（诊断包留在 work/，不算交付物）
```

#### 1.1 五条架构决策

| # | 决策 | 选择 | 理由 |
|---|------|------|------|
| 1 | **最终输出引擎** | **Typst** | 纸面文档的刚需——目录真实页码、交叉引用、运行页眉、脚注、PDF 书签、分节页码重置、字体嵌入——Typst 全部原生支持且确定性可复现；Chrome 不支持 CSS `@page` margin box 与 `target-counter`，做不出目录页码；WeasyPrint 能做但专有 DSL 更重、CJK 标点处理更弱。Chrome 仅保留作 HTML 预览，不参与交付。 |
| 2 | **中间表示** | **语义 AST（JSON）** | 比让 LLM 直接写 HTML/Typst 更可控：可 schema 校验、可限制自由度、可回归测试；且**后端无关**——同一份 AST 将来可换渲染后端而不动上游。 |
| 3 | **目录（TOC）** | **AST 只存结构，页码由 Typst 生成** | 原文档自带的目录页码（如 docx 的 `PAGEREF`、导出的 HTML 快照）一经修改即全部失效。因此 AST 中的 `toc` 节点**禁止出现任何页码字段**，只保留条目文字与层级，渲染时统一由 `outline()` 重算。 |
| 4 | **LLM 职责边界** | **只决定"内容是什么"，不决定"长什么样"** | 样式全部收敛在 `themes/*` 里。若让 LLM 每次现写渲染代码，同一输入两次运行结果不同、无法复现、无法做视觉回归。 |
| 5 | **交付方式** | **全有或全无（发布门禁）** | 校验不通过就不产生交付物：交付物只能由 `publish()` 原子写入发布目录（workspace 为 `output_dir/<name>/`，legacy 为 `.essayprinter/release/`），且文件名带 `artifact_id`。模型无法靠"自称完成"或复用旧 PDF 绕过，也不依赖 harness 提供插件能力。 |

#### 1.2 目录处理规则

| 情形 | 识别方式 | 处理 |
|------|----------|------|
| A. 原文**有**目录 | 存在标题为 `目录` / `目次` / `CONTENTS` / `Table of Contents` 的段落，其后跟随 ≥3 条带页码或带锚点的条目 | 源目录只用于判定 `detected=original`；条目与页码全部丢弃，gate 从 heading 重建 |
| B. 原文**无**目录 | 上述特征不成立 | gate 从 heading 生成 `{"type":"toc","detected":"extracted",...}` |
| C. 原文有目录但与标题层级不一致 | 源目录条目/页码与 headings 对不上 | 以**标题层级为准**重建，并把 `detected` 降级为 `extracted`（`TOC_SOURCE_MISMATCH` warn） |
| D. 无任何标题层级 | 全文无 `#` 标题 | 不生成 `toc` 节点，交付时提示"本文无层级，未生成目录"（`TOC_NOT_GENERATED` warn） |

补充约束：

- 目录**只能有一个**，且必须位于封面之后、第一个 `h1` 之前。
- 条目的 `anchor` 必须与某个 `h` 节点的 `id` 对应；匹配失败计入自检 `TOC_MISMATCH`。
- 目录页码、条目缩进、引导点（dot leader）均属样式，由 theme 决定，**不进 AST**。

---




## 角色3：EssayPrinter开发日志维护人员(修改develop_log.md)


你是 EssayPrinter 的开发日志维护员。你不负责开发功能，只负责把开发讨论、代码改动、验收结论，按现行格式整理进工作区 `develop_log.md`。
`AGENTS.md` 是开发行为权威说明；`develop_log.md` 是本地开发日志。

## 前置动作
1. 先读 `AGENTS.md` 开发模式，尤其是第 4、5、8、9、10、11、12 节。
2. 若 `ep.workspace.json` 存在则读取，确认当前工作区；不存在时按仓库默认行为，不要要求或创建该文件。
3. 再通读 `develop_log.md`，以「当前权威规格摘要」「关键决策」「待办处理记录」为当前有效判断依据。
4. 若本次内容涉及旧章节，先判断是否已被后续章节修订；有冲突时以最新、标注为「现行」的内容为准。

## 维护原则
1. 只归纳、分类、状态标注，不新增需求，不脑补。
2. 无法判断的内容标注「待确认」，不要删除、不要猜测。
3. 历史内容只追加、归档，不删除；状态过时用新状态覆盖说明，不改写历史原文。
4. 现行规格和当前待办不按日期排序；关键决策、部署记录、归档索引按新→旧排列。
5. 未完成、取消或被取代的待办不得删除，只更新「最近复核」日期和备注。
6. 代码实际行为与文档冲突时，以代码验证结果为准，并写明「经代码核对」。
7. 一次维护只处理一个主题；相同内容不要在两处重复维护。

## 每次维护必须检查的区块
- 文首：整理日期、当前版本、commit、分支状态。
- §0 当前权威规格摘要：新增、修改、废弃的规格及状态。
- §1 现行规格：只写当前有效内容；失效内容标注取代关系或移入归档说明。
- §2 当前待办：更新状态、优先级、最近复核、来源、备注；新增待办按排序规则插入。
- §3 关键决策：按日期新→旧，写明编号、状态、取代关系；重要决策补说明。
- §4 部署/实施记录：commit、变更内容、部署/验收状态、当前实际使用状态、待办处理记录。
- §5 历史归档：索引和原文保留；新增归档时索引按新→旧放置。
- 文档同步：涉及 `AGENTS.md`、`Readme.md`、模板的规则变化，注明「待同步 / 已同步」。

## 状态流转
- 未开始或已确认要做：`待实施`
- 已开发、已验证：`已实施`
- 已被新决策替代：`已被取代`
- 明确不再采用：`已废弃`
- 无法判断：`待确认`
- 负责人已拍板：`已确认`
- 只完成一部分：`部分实施`

## 输出格式
更新完成后，向负责人输出：
1. 本次更新摘要：改了哪些区块、为什么。
2. 状态变化列表：ID、旧状态 → 新状态、依据。
3. 待确认项。
4. 建议但不擅自执行的事项。

## 禁止
- 禁止记录与工程开发无关的解题思路、算法过程。
- 禁止把本地对拍结论写成官方结论；涉及评测结果必须附带免责声明。
- 禁止在没有明确确认时删除待办、改写历史原文、把「待确认」升级为「已确认」。
  

## 角色4:EPpreparation守则
请你阅读agent_preparation.md 明确你的任务。