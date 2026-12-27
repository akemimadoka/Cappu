# 并行任务与协作计划

2026-12-02 起，GPT、Claude、Gemini 三个 agent 并行推进 [路线图](roadmap.md) 中的 F0 目标。每个 agent 使用独立的 git worktree 和分支，通过 PR 合入 `main`。本文给出：

- 任务拆分、依赖和可并行分组。
- 负责范围与任务认领方式。
- 共享文件的冲突规则。

语言裁决仍以[规范](language-design.md)为准，优先级的理由见路线图。

## 协作方式：静态车道加共享任务池

| 方式 | 优点 | 问题 |
| --- | --- | --- |
| 事先静态划分负责范围 | 按模块 / 任务划分负责范围，代码冲突少；上下文连续，同一子系统由同一 agent 持续维护 | 忙闲不均，跨车道依赖需要协调 |
| 全部任务抢占 | 负载均衡 | 大任务都集中在少数热点文件（见下文），抢占会频繁冲突；agent 每次接手陌生子系统都要重建上下文 |

本计划采用两者结合：

- **大任务按模块明确主责**：每条车道负责约定模块 / 任务中的 L / XL 工作；具体边界和交接见下文。
- **小任务进入共享池**：审查遗留项、诊断改进、文档修正等独立小任务放在共享池，任何空闲 agent 都可以认领。
- **P0 允许跨车道抢修**：任何人复现健全性或误编译问题（P0）后立即开 issue。车道负责人在当前 PR 之后优先处理。负责人正忙于大任务时，其他 agent 可以认领修复，但 PR 需要该车道负责人复审。

近一段时间的提交统计显示，最近 80 个提交中：

- `roadmap.md` 被改了 67 次，`design-discussions.md` 被改了 54 次。
- `check.rs`、`acceptance.json`、`implementation-findings.md` 各被改了 30 余次。

并行推进时，这些文件是冲突的主要来源，下文的规则专门针对它们。

## 车道与负责范围

2026-12-05 按用户确认重新分配 F0 主线：Codex 负责静态语义，Claude 负责清理与执行，Gemini 主责 A5 模块接口与构建驱动。保留任务 ID 和已有 PR 历史，按下面的模块边界交接。

| 车道 | 负责人 | 主责范围 | 当前主线 |
| --- | --- | --- | --- |
| **A · F0 静态语义** | Codex | F0 前端、完整类型、拥有契约、逐路径初始化 / 移动和能力流；既有 A0–A4a PR 的收尾 | A4c 引用 / 借用静态检查（直接引用参数、调用期访问冲突、独占写入类型已合入）及检查后接口 |
| **B · 清理与执行、Stage 0** | Claude | F0 清理 IR、C11 与资源执行；原 `bootstrap/src/`（Coq 投影文件除外）、`bootstrap/tests/`、`bootstrap/examples/`、`stdlib/`、`docs/bootstrap/` | A4b / A4c 当前支持范围的清理与执行已接通；D065 迁移收尾与 B5 原地借用（L21）；B6 随 J1 推进 |
| **C · 模块与构建、验收与形式化** | Gemini | A5 / J1 / J2；原 `formal/`、`bootstrap/src/coq.rs`、`bootstrap/src/coq_calls.rs`、`verify.py`、`tools/`、`docs/formal/`、`docs/verification.md` | A5.1–A5.4 已合入；泛型 / 聚合 / 资源接口随 J1 扩展，LSP / VS Code 工具；C5 / C6 配合交付，形式化按既定里程碑推进 |

`compiler/`、`docs/compiler/` 和 `compiler/fixtures/` 改为按子任务负责，取消整目录归 A 独占的约定。具体边界如下；新模块的确切文件清单须在对应任务 / PR 中登记，交接前不同时编辑同一文件。已打开的实现 PR 由原作者收尾，新职责从后续独立 PR 实施；交接记录具体提交与文件范围，避免同时改写既有分支。

| 模块 / 文件范围 | 实现负责人 | 跨模块复审 |
| --- | --- | --- |
| `compiler/src/` 中的源码 / 解析 / 绑定、完整类型、拥有契约、能力 / 移动检查、通用检查后 IR | Codex | 消费接口有变更时由 Claude 或 Gemini 按受影响范围复审 |
| F0 清理计划 / 清理 IR、`c11*.cappu` 及资源执行模块、对应执行驱动 | Claude | 检查后 IR / 资源语义接口由 Codex 复审；纯后端实现可由 Gemini 独立复验 |
| A5 的模块发现 / 依赖图、接口读写与核对、检查 / 构建驱动、新增配套模块；J1 / J2 工程文档 | Gemini | 语义身份 / 检查入口由 Codex 复审，Stage 0 兼容及工具链 / 执行接口由 Claude 复审 |
| 各子任务的 fixture、专项 verifier 和 `docs/compiler/` 说明 | 对应实现负责人 | 非作者独立复验；公共验收框架仍按 C 车道负责 |
| `compiler/cappu.toml`、`compiler/src/main.cappu`、共享 IR / 驱动入口 | 本次任务作者，修改前登记 | 请实际受影响的模块负责人复审；新增模块尽量只追加注册 |

跨车道修改需要该模块负责人在 PR 上复审，责任不再统一回流到 A。规范 PR 仍遵守双审与用户确认；这里的任务分配不采纳新的语言规则或接口编码。

### 本轮优先级与交接

1. 已复现 P0 / 健全性问题优先；既有 PR 按依赖顺序完成重基、复审和合入准备。A0 [#6](https://github.com/akemimadoka/Cappu/pull/6)、A1 [#31](https://github.com/akemimadoka/Cappu/pull/31) 和 A3 [#33](https://github.com/akemimadoka/Cappu/pull/33) 已合入，A4a [#36](https://github.com/akemimadoka/Cappu/pull/36) 也已合入 main `e874b52`，A4b 静态前端 [#46](https://github.com/akemimadoka/Cappu/pull/46) 与 union / 有限标签静态前端 [#75](https://github.com/akemimadoka/Cappu/pull/75)、具名匹配静态检查 [#76](https://github.com/akemimadoka/Cappu/pull/76) 已合入；[#66](https://github.com/akemimadoka/Cappu/pull/66) 拆分后的双端路由 / 字节整合 [#78](https://github.com/akemimadoka/Cappu/pull/78) 也已合入。栈底 PR 在记录的精确 PR 头与验证基线上满足非作者复审及当前头核心 / 全量门槛后，及时交由用户或已获明确授权者合入，不要求先同步最新 main（见下文[分支与 PR](#分支与-pr) 的合并规则）；上层只在出现冲突时更新，不等待整栈完成。作者负责自身 PR 的冲突和失败修复；Gemini 作为 C6 主复验人，为每个待合入栈底 PR 记录精确头 / 基线的干净克隆复验报告，不新增必须经 Codex 总审的环节。合入授权和门槛不变，旧头的通过记录不能代替新头门槛。
2. Codex 继续 A4b 的拥有摘要、逐身份 / 逐能力及逐路径初始化 / 移动检查；Claude 接手其后的清理与执行。Codex 的下一项对接交付为单独可审阅的接口提交，约定检查后的值 / 路径身份、控制流、清理点 / 操作及诊断边界，并与 Claude 补最小生产者 / 消费者检查。在接口接通前，Claude 先按 Stage 0 的 `bootstrap/src/destruction.rs` 冻结 A4b / A4c 清理与资源执行夹具，独立写出清理轨迹、Trap 和原生退出码；据此开自己的依赖 PR，不等待整个 A4b 完成才开始。检查或生成工作仍由 Cappu 实现。
3. Gemini 以 A5 为首要实现任务，本轮第一项实现交付明确为 A5.1 的可执行模块图与差分夹具；先组织 J1 / J2 的工程接口收敛，再接接口检查和真实构建。以 Stage 0 的 `bootstrap/src/project.rs` 作为模块行为差分基准，在同一组项目夹具上比较模块图与诊断，覆盖未知依赖、缺失模块、重复别名和导入环；不要求沿用宿主内部不稳定的加载编号。已有 [J1 草案 #35](https://github.com/akemimadoka/Cappu/pull/35) 由 Codex 交接背景、Gemini 接续推进，Claude 对齐 B6；草案中的编码或工具链方案须明确确认，不能因换负责人视为已冻结。A5 可先做独立模块图与固定接口输入，不因 A4b 未完成而整体等待。
4. 本轮不扩大非紧急语言设计范围；现有规范草案完成必要复审 / 交接，未采纳建议不作为 A5 首个实现的前置条件。C1–C4 保留明确的证明范围和里程碑，C5 / C6 为当前实现与合入服务；它们不替代 Gemini 的 A5 交付。
5. 每人新增工作同时推进一个主实现单元，配合有明确范围的复审；既有依赖 PR 保留并逐步收尾。遇到阻塞须记录具体依赖、已执行检查和可独立推进的下一项工作。draft PR 超过 24 小时没有新提交时，作者须在 PR 中写明具体阻塞及证据或下一可执行步骤；无法明确后续工作的，交接、收窄或关闭并保留已有有效成果。等待 CI / 外部 review 可列具体运行 / 请求，不以制造无意义提交规避说明。进度按可验收产物、解除的依赖和已合入能力记录，不以状态消息、提交数量或反复执行未变化的检查代替进展；复用证据须标明精确提交与覆盖范围。

### 已确认的后续后端路线

2026-12-06，用户确认 **先 C 互操作，再 LLVM C API**，详见[阶段计划](compiler/c-interop-llvm.md)。当前已分配工作继续，后续实现尚未认领；按 LLVM 所需接口闭包准备，不要求先做完整 C / C++ FFI。沿模块主责，A 负责外部签名检查及 IR 契约，B 负责运行支持 / 资源包装 / LLVM 生成，C 负责工程链接与验收接入。实际开工时登记确切文件范围，接口语法及契约先完成设计；暂未工作的车道不因此永久转交给 A。该路线同样遵循[分支与 PR](#分支与-pr)的复审和合入规则。

## 任务与依赖

“依赖”列中的 ✓ 表示已满足。S 和 J 两组任务由全体共同负责，规则见“共享文件规则”。

### F0 任务：按模块分担

A 编号保留为 F0 阶段编号，实现负责人以表中标记为准。

| ID | 任务 | 依赖 | 工作量 |
| --- | --- | --- | --- |
| A0 | **已合入，PR #6**：B02 并查集、B01 线性拓扑排序与规模回归（R3-F13 / F14）；当前头经 C6 独立复审及合入前 Full，按用户授权合入 | B02 ✓ | S–M |
| A1 | **已合入，PR #31**：标量检查后 IR 到 C11 与 N01–N03 实际执行；当前提交经 C6 独立复审及合入前 Full，新增后端工作按 B 车道交接 | A0 ✓ | L |
| A2 | **Claude 已实现并通过 #25 合入**：M1 控制流前端 `let`、赋值、`if` / `else`、`while`；原 #21 由该 PR 接续 | S1 | M |
| A3 | **已通过 PR #33 合入 main `87bc243`**：局部固定类型、路径 / 返回分析、循环及既有 C11，[54 个冻结场景与 7 项回归](compiler/f0-control-flow.md)；新增执行部分交 Claude | A1 ✓、A2 ✓ | L |
| A4 | **A4a 已通过 PR #36 合入 main `e874b52`**；**A4b：Codex 的签名 / 完整类型 / 拥有契约 / 能力与移动静态前端已接通，十项专项已注册 Full（已通过 PR #46 合入 main `5d067ef`）；Claude 负责清理 IR / C11 / 资源执行并独立开 PR**；**A4c：Codex 将 #66 分段交付，#75 的 union / 有限标签静态检查已合入 main `72089c6`，#76 的具名匹配及共用计划输入已合入 main `8d8f60c`，#78 的双端路由与字节整合已合入；Claude 负责的匹配 Actions、活跃成员执行与清理已接通当前支持范围（含 B34–B36，[后端交付](compiler/f0-backend.md)）**；A4c 引用：直接引用参数的签名 / 函数体类型与调用期访问冲突（#186–#203）及独占写入类型（#238）已合入，[完整借用检查、引用执行与借用匹配待做](compiler/f0-references.md) | A3 ✓；M1 冻结子集 ✓；各子任务按接口提交并行 | XL |
| A4c-R | **Codex**：引用检查后的只读查询。按语义位置导出来源路径、访问种类、借用起止与写入效果；只有借用检查和资源检查都通过，才允许进入 Prepared / Checked。调用期实参借用表、可达引用写入表与独占引用移动检查（`reference_calls::accesses`）为前三片，Codex 离线期间由 Claude 代理；Prepared / Checked 接入按[设计草案](compiler/f0-reference-execution.md)推进，R1（密封见证与所指位置存储）、R2（引用程序的 Checked）与 R3（计划 / 清理 / C11 执行）均已接入，草案待复审 | A4c 引用检查 | M–L |
| A5 | **Gemini 主责** B05：模块依赖图、接口产物读写与独立核对、检查与构建驱动；组织 J1 / J2 收敛并与 Claude 的 B6 对接，交付项见下表。**A5.1 模块图（#56）、A5.2 单态标量接口（#60）、A5.3 多文件构建（#62）与 A5.4 扁平 import 已合入**；泛型 / 聚合 / 资源接口待 J1 扩展 | A1、J1、J2；模块图 / 格式固定输入可先行 | L |
| A6 | **Gemini 组织，三方修复各自模块**：B06 综合验收 N01–N07、差分 / 实际原生执行与证据汇总，F0 里程碑由完整范围证明 | A4、A5、B6 | M |
| A7 | **Codex**：D065 第三步的 F0 侧，拒绝旧 `struct` / `union` 声明，诊断与 Stage 0 对齐。**已合入**（[#264](https://github.com/akemimadoka/Cappu/pull/264)） | S7 迁移、Stage 0 第三步 | S |
| A8 | **Codex**：F0 侧宏展开。实现 RFC [#63](https://github.com/akemimadoka/Cappu/issues/63) 的受限编译期解释器（带燃料与规模上限；与 [D069](design-discussions.md#d069) 的常量求值共用解释器是实现方向，待常量上下文、语法能力边界与限额接口确定后复用，两项设计互不作硬阻塞）、语法对象、宏注册与展开，接入 F0 解析 / 绑定；与 B12 的 Stage 0 展开结果逐字节差分。按 S8 冻结的内核分片：语法对象与解释器，再宏注册与展开，`try!` / `template!` 作为普通库宏随内核交付，属性宏随 D075（[#262](https://github.com/akemimadoka/Cappu/pull/262)） 的采纳另开单元 | S8；B12 的同片 Stage 0 实现作差分基线 | XL |

### A5 交付顺序（Gemini）

| 单元 | 可独立审阅的产物与证据 | 复审分工 |
| --- | --- | --- |
| A5.1 · 模块与工程契约 | **Gemini 本轮首项实现交付**：依据已采纳模块规则，明确 J1 / J2 首版范围、生产者 / 消费者接口和独立预期；首个实现 PR 带 manifest / 模块依赖图的可执行入口。同一组项目夹具与 Stage 0 `bootstrap/src/project.rs` 差分，覆盖未知依赖、缺失模块、重复身份 / 别名冲突、循环及稳定模块身份 | Codex 核对语义身份；Claude 核对 Stage 0 的模块行为；新增规范裁决另走规范 PR |
| A5.2 · 接口读写与独立检查 | 实现版本化产物的读写与核对，固定正确 / 损坏 / 版本与目标不一致 / 依赖不匹配输入；保留公开签名、名义身份、可见性及当前支持范围的布局 / 拥有摘要。与 B6 共享已确认的工程格式并独立比较，不能只验证自己的输出可被自己读取 | Codex 核对检查见证和完整语义；Claude 核对 B6 兼容及私有边界 |
| A5.3 · 真实多文件构建 | 接通源码检查、C 输出及约定的外部工具链调用，实际编译执行多文件正例；覆盖错误前端无目标、工具缺失 / 编译失败、失败时已有产物保持和独立运行。语言检查 / C 生成仍使用 F0 的 Cappu 实现，宿主调度边界按 J2 约定 | Claude 主审构建 / 执行；Codex 核对 F0 检查入口与后端 owner 边界 |
| A5.5 · 聚合与资源接口 | **Gemini**：J1 v2（`aggregate-v1` / `resource-v1`）的读写与核对，泛型（`generic-v1`）留到第二阶段；与 B6 对同一规范字节逐字节差分 | Codex 核对语义见证；Claude 主审 B6 兼容与私有边界 |

A5.1–A5.3 是工作单元，不预先规定接口编码、文件名或新增语言语法，也不以标量首例代替 B05 的完整接口范围。所需上游能力尚未接通时分别列出已实现与未实现范围，最终验收仍覆盖 A4 / B6 对接。

### 车道 B：清理与执行、Stage 0 与语言子集

当前先交付 A4b 清理 / C11，接续 A4c 执行；原 Stage 0 工作优先处理 P0 和这些主线所需支持。B4 / B5 的后续扩展按依赖排队，B3b 继续保持用户要求的暂缓，B6 随 J1 格式收敛并行推进。

| ID | 任务 | 依赖 | 工作量 |
| --- | --- | --- | --- |
| B1 | R09 借用匹配：`match &v` 与 `match &mut v`。§2.6 已定义，F0 源码可借此读取 AST 变体而不必移出。**已合入**（#3，[边界](bootstrap/union.md#借用匹配)） | — | L |
| B2 | R09 变体的条件 Copy。**Stage 0 已实现**（#37，[边界](bootstrap/union.md#条件-copy)），规范 v0.4.26 §2.3 / L90（#38）；F0 已接通无类型参数类的 `copy` / `pub copy` 声明（[边界](compiler/f0-aggregate-layout.md#类的-copy-声明b2)），条件 Copy 待 F0 泛型类 | — | M |
| B3 | 模块授权：能力原语的源码授权（L79，v0.4.17），以及接收者能力门控 `priv(C)`（L80）。**B3a 线性能力原语已合入**（`2116141` 等）；B3b（`priv(C)` 与封存印章）**按用户决定暂缓**，前置的带字段类携带能力见 #18 | — | L |
| B4 | R07 一般 / 聚合引用返回、Vec 元素视图与切片（F02 / F03）。**共享半部 Stage 0 已实现**（#42，[边界](bootstrap/vector.md#共享切片与元素视图)），规范 v0.4.27 §3.3 / L91（#41）；**可变切片与元素引用 Stage 0 已实现**（v0.4.32 / L96 / D057，[边界](bootstrap/vector.md#可变切片与元素引用)）；透明记录字段与 Option 载荷保存共享与独占引用的 Stage 0 局部支持已接通（[边界](bootstrap/references.md#记录中保存的引用)）；聚合引用返回与 `split_at_mut` 已采纳（v0.4.36 / [D077](design-discussions.md#d077) / L100），Stage 0 已接通逐叶来源与 `slice_split_at_mut`（[边界](bootstrap/references.md#聚合结果的逐叶来源)），F0 已接通标量引用叶（A4c-R4c，[边界](compiler/f0-references.md#逐叶记录引用结果)），J1 逐叶 `borrows`（`return_path`）已冻结并由 Stage 0 B6 接通（[格式](compiler/interfaces.md)），F0 切片叶 / `split_at_mut` 与嵌套叶待做 | S2 | XL |
| B5 | R10 带线性元素的向量、切片与循环协议。**线性元素的按值移入移出、空证明与 `vec_into_empty`、`while let` 排空 Stage 0 已实现**（L28，[边界](bootstrap/vector.md#线性元素与排空)）；线性元素的共享与独占原地借用（L21）Stage 0 已实现，存储归宿摘要与 F0 接入待做 | B4、S2；C3 ✓ | XL |
| B6 | **Claude 主责** Stage 0 侧的独立接口检查（R16 / F09），与 Gemini 的 A5.2 对齐格式及固定反例；不以 F0 自读写代替两端独立核对。单态标量首轮的 Stage 0 读写器已接通（[边界](bootstrap/interface.md)）。J1 v2 阶段 1 已合入：透明形状、名义 class 与标签表、共享 / 独占引用与默认写域、线性概念与使用点能力，以及字段与变体路径的 ownership 摘要（[#279](https://github.com/akemimadoka/Cappu/pull/279) 起含变体路由）。私有能力原语（[#280](https://github.com/akemimadoka/Cappu/pull/280)）与析构类（[#281](https://github.com/akemimadoka/Cappu/pull/281)）已合入；依赖接口与包别名映射（[#283](https://github.com/akemimadoka/Cappu/pull/283) 冻结、[#284](https://github.com/akemimadoka/Cappu/pull/284) 实现）及经依赖接口使用直接依赖的概念、形状、class 与函数（含借用来源与 ownership 摘要，[#285](https://github.com/akemimadoka/Cappu/pull/285)–[#287](https://github.com/akemimadoka/Cappu/pull/287)）已合入；两跳传递依赖按阶段 1 边界报范围不支持，待 J2 传递闭包；显式 `writes(...)` 按 [#289](https://github.com/akemimadoka/Cappu/pull/289) 接通（定义处覆盖检查、EMIT 与读端）；泛型（阶段 2）待做 | J1 | L |
| B7 | 字节字面量 `b'c'`（R3-F13，v0.4.28 / L92）。**Stage 0 已实现**（#47，[边界](bootstrap/m1.md#标量与求值)）；F0 前端（解码值、固定 u8 类型与原始位置）已实现（[F0 词法](compiler/f0-components.md#f0-词法组件)） | S3 | S |
| B8 | 扁平 `import` 语法：省略 `as` 与单层 `{items}`（v0.4.29 / L93，[D053](design-discussions.md#d053)）。**Stage 0 已实现**（[边界](bootstrap/module-authority.md#已接通的项目入口)）；F0 在 A5 后续阶段按规范接通，不阻塞 A5.1 | S4 | S–M |
| B9 | **F0 引用执行**：直接引用参数的 C11 与资源执行，包括共享读取、独占写入、字段投影和重借用，与 Stage 0 解释器及实际本机程序对照。可先按 Stage 0 冻结执行先验，执行接入依赖 A4c-R。**Stage 0 先验 C5100–C5113 已合入**（[#256](https://github.com/akemimadoka/Cappu/pull/256)），**F0 执行已接通**（A4c-R R3）：C5100–C5110 由 F0 生成 C11、实际编译执行并与先验一致，C5111–C5113 在检查阶段拒绝且不产出 C；视图执行归 B10 | A4c-R | L |
| B10 | F0 视图执行：共享 / 可变元素视图的 C11（标准库池 P0“视图增量”的执行侧）。Copy 元素（C5114–C5122）与线性元素（C5123–C5127）视图的 Stage 0 先验均已合入。先验依赖 F0 尚未支持的普通泛型与 `Vec<T>`，接入范围见[F0 泛型与容器草案](compiler/f0-generics.md) | B9；F0 泛型与容器（F04 / F06）；A 的 F0 视图静态检查 | M–L |
| B11 | 容器归宿摘要：为 stash / enqueue 定义公开摘要（D011 / L58 后续）。先出设计，经采纳后出规范 PR 与 Stage 0 实现。**设计建议 D074 已开 PR**（[#257](https://github.com/akemimadoka/Cappu/pull/257)） | 用户采纳 | M–L，低优先级 |
| B12 | **Claude**：Stage 0 宏内核，作为参考实现。语法对象与卫生名字、`name!(...)` / 后缀 `value.m!` 的解析与展开、受限解释器（燃料与规模上限、确定性诊断）、库宏 `try!` / `template!`，以及展开后的正常检查与 C11 执行。分片与 A8 对齐，每片附夹具与差分预期；项位置宏（`variant!` / `newtype!`，[D055](design-discussions.md#d055)）与属性宏（D075（[#262](https://github.com/akemimadoka/Cappu/pull/262)））在相应设计采纳后追加 | S8 | L–XL |

### 车道 C：模块与构建、形式化、验收设施与审查

Gemini 的当前主实现为 A5（含 J1 / J2），C5 / C6 配合本轮交付；C1–C4 按已有证明范围和具体里程碑推进，不能把局部定理或范围不支持报告为 F0 翻译保持性已证明。

| ID | 任务 | 依赖 | 工作量 |
| --- | --- | --- | --- |
| C0 | **降低冲突的基础设施**（已完成，`gemini/C0-gate-registry`）：`verify.py` 改为门槛注册表，新增门槛只加一处；按组件拆分 `f0-components.json`（与 A 协调）；各车道的快速检查命令 `tools/quick_check.py`；已通过 PR #22 合入；核心 / 全量 CI 见共享任务 PR #10 | — | M |
| C1 | **签名层及生成 Coq 验收已通过 [#24](https://github.com/akemimadoka/Cappu/pull/24) 合入**：聚合 / 可选摘要路由、条件多叶守恒、循环 / 规模边界；剩余函数体多叶模拟 | — | L–XL |
| C2 | **R09 局部表示证明已通过 [#28](https://github.com/akemimadoka/Cappu/pull/28) 合入**：逻辑 Option（TOptional）与显式标签加 union 存储的对应（`OptionRepresentation.v`）；不代表源码 / F0 后端翻译对应已证明 | — | L |
| C3 | **Core-Cap 多步可观察点存储安全已完成**（首轮局部定理见 [#29](https://github.com/akemimadoka/Cappu/pull/29)，完整 `guarded_k` 多步嵌入及可达性安全 `core_guard_preservation` / `core_guarded_reachable` / `core_reachable_observable_storage_sound` 已在 `CoreGuardSafety.v` 闭合）；源码前端 / C11 翻译对应仍在证明边界外 | — | XL |
| C4 | **抽象规则及局部操作定理已通过 [#30](https://github.com/akemimadoka/Cappu/pull/30) 合入**：L35–L40、L84–L87；前端 / C11 翻译证明不在已交付范围 | C2 ✓ | L |
| C5 | **Gemini 接续推进差分门槛**：从草稿 [#26](https://github.com/akemimadoka/Cappu/pull/26) 提取尚未合入的 C5 / 结果协议修复，在最新 main 基线上独立交付并复验，不继续等待旧 C1 分支。Codex 交接背景并收尾旧 PR；接续 PR 明确替代关系后关闭旧草稿。随 F0 子集扩展，A5.1 优先使用项目级差分夹具 | A0；与 A5.1 对齐范围 | M |
| C6 | **Gemini 主责主栈独立复验**：逐个待合入的栈底 PR 交付当前头及其 PR base 基线的干净克隆报告，记录探针、核心 / 全量及范围边界；已有证据按精确快照复用。作者修复各自失败，合入后上层再重基，长期事项跟进 `review-followups.md` | 持续；按当前可合入栈底安排 | — |
| C7 | D065 第三步的编辑器与 A5 关键字表：`type` 列为保留字，LSP / VS Code 去掉旧声明。**已合入**（[#253](https://github.com/akemimadoka/Cappu/pull/253)） | S7 ✓ | S |
| C8 | **Gemini**：宏的模块与工具侧。J1 `macro-v1` 记录与编译期产物、宏身份 / 版本到核对记录的绑定、`(module, stage)` 阶段 DAG 及循环诊断（A5 模块图），以及 LSP / VS Code 的 `!` 调用高亮、展开预览与展开后诊断定位 | S8；J1 v2（A5.5） | M–L |

### 共享任务：规范（S）与联合决策（J）

| ID | 任务 | 依赖 | 阻塞 |
| --- | --- | --- | --- |
| S1 | **已完成**：规范 #14、Stage 0 #16 与 F0 #39 均已合入，两份前端在同一字节拒绝连用（R3-F15 / L89） | 规范 ✓ | — |
| S2 | 切片 / 元素视图的语法与借用规则。**共享半部已合入**（#41，v0.4.27 / L91 / D048）；可变切片与元素借用已采纳 v0.4.32（D057 / L96）并接通 Stage 0；不相交拆分已采纳 v0.4.36（D077 / L100）并接通 Stage 0，下标语法待 concept 与 `impl` 机制 | — | B4、B5 |
| S3 | 字节字面量。**已合入**：单字节 `b'c'`（#45，v0.4.28 / L92 / D049）；字节串与字符类型保留 | — | B7 |
| S4 | 扁平 `import` 语法（RFC [#50](https://github.com/akemimadoka/Cappu/issues/50) 轨道 1，[#52](https://github.com/akemimadoka/Cappu/issues/52)）。**已合入**：省略 `as` 与单层 `{items}`（[#53](https://github.com/akemimadoka/Cappu/pull/53)，v0.4.29 / L93 / D053）；包源根发现、`pub(pkg)`、匿名记录与单位类型另拆后续提案 | — | B8（不阻塞 A5.1） |
| S5 | **已采纳（#69），原子迁移已合入（#84）；F0 整体位置（B31）、大部分操作数位置（B32）及循环条件与短路右项（B33）的产值执行已接通，在途实参 / 字段上的中途返回（B34）及没有正常臂的产值 match（B35 / B36，含条件与短路操作数）已接通；Stage 0 产值位置由单元 1（#159）、赋值右式 2a（#161）、操作数位置 2b（#163）、短路右项 / 循环条件 2c（#167）、`while let` 值 2e（#173）与内建操作的操作数 2f 接通**：match 结果 / 上下文、无正常出口、操作数与中途 return 清理；作为普通表达式继续运算，表达式语句必需分号；[D054](design-discussions.md#d054)、[L94 / ME01–ME37 与 MG 迁移计划](compiler/match-expressions.md)。Stage 0 依次开放 let / return 结果、赋值目标与操作数位置，未实现位置报告 E0002；不扩展其他控制流表达式 | 既有 §2.6 / §5.1 / §2.3.1 | A4c 产值匹配，B 清理 / 执行 |
| S6 | 包源根目录发现（[D070](design-discussions.md#d070) / v0.4.34 / L98，**已采纳，Stage 0、F0 与 `compiler/` / `stdlib/` 清单迁移均已完成**）：省略 `[modules]` 时由 `[package] source`（缺省 `src`）发现模块，与显式清单互斥；名称不合法、大小写冲突、链接与空集合报错；Stage 0（[边界](bootstrap/module-authority.md#源根目录发现)）与 F0 清单 / 模块图 / 构建驱动（[边界](compiler/module-graph.md)）均已接通，`compiler/cappu.toml`（默认 `src`）与 `stdlib/cappu.toml`（`source = "."`）已迁移 | §2.9.1、A5.1、J1 v1 | B（Stage 0）、A5 |
| S7 | `type` 形状别名取代 `struct` / `union` 声明（[D065](design-discussions.md#d065) / v0.4.35 / L99，**已采纳，Stage 0 与 F0 单态解析步骤一均已实现（F0 见 #211）；源码迁移 2a（#223）、JSON 夹具（#232 / #241 / #242）与 Python 验收源码前两批（#246 / #247）已合入，第三、四批（#250 / #258）、Stage 0 旧声明拒绝（#259）、F0 旧声明拒绝（#264）与编辑器关键字表（#253）均已合入，迁移完成**）：`type A = { ... };` 与 `type U = union { ... };`，首版只接受形状右侧；两份前端现均以专门诊断拒绝旧声明。F0 泛型与公开声明仍不在当前聚合前端范围内 | §2.1、§2.5 | B（Stage 0、迁移工具），A（F0 解析器），C（LSP / VS Code、`module_graph` 关键字表） |
| S8 | **宏内核规范，Codex 组织（RFC #63 作者），Claude / Gemini 复审**：把 RFC [#63](https://github.com/akemimadoka/Cappu/issues/63) 收敛为规范 PR。**路线已由用户裁定（2026-12-15）：先把完整内核设计完善，不以内建 `try!` / `template!` 作为过渡**；现阶段语言尚无外部用户，便利功能在内核完善后再交付。规范须确定语法对象、卫生、阶段 DAG、解释器上限与 `macro-v1` 接口记录的首版范围，并吸收 [D055](design-discussions.md#d055) / [D069](design-discussions.md#d069) / D075（[#262](https://github.com/akemimadoka/Cappu/pull/262)） 中依赖宏的部分。规范 PR 同一时间只开一个，排在当前规范 PR 之后。等待收敛期间各车道继续 F0 / A4c 主线（含 A4c-R 与 A7 收尾），宏任务不挤占它们 | RFC #63 收敛 | A（规范与 F0），B（Stage 0），C（J1 / LSP） |
| J1 | **Gemini 组织收敛与实现，Codex / Claude 复审**：公开接口的文件形式与单独检查流程（D028 / F09），接续 #35 工程草案，对齐 A5 / B6。**v1 单态标量接口已合入（#60）**；v2 阶段 1（聚合 / 资源）格式草案已合入（[#254](https://github.com/akemimadoka/Cappu/pull/254)），实现见 A5.5 / B6，泛型留到阶段 2（[#15](https://github.com/akemimadoka/Cappu/issues/15)） | — | A5.2 扩展、B6 |
| J2 | **Gemini 主责，Claude 主审、Codex 核对边界**：明确首版 F0 构建驱动如何调用 C 工具链及失败 / 产物保持规则，形成可实现的工程约定。**首版约定已随 A5.3 落地**（[契约](compiler/interfaces.md#j2-构建调度与多产物提交点)） | — | — |

### 共享任务池

任何人都可以认领，每项是一个 S 级 PR，按所在目录请对应车道复审。

| 项目 | 位置 |
| --- | --- |
| R3-F6：模板类型不匹配的诊断（“expected Cell, found Cell”）。**已完成**，见 [review 跟进](review-followups.md) | B 目录 |
| R3-F7：标签判断与复合条件，规范与实现统一。**已完成**：Stage 0 对齐 F0 的 `!` / `&&` / `\|\|` 组合与 `while` 收窄，规范文字不变 | B 目录 + 规范 |
| R3-F8：转换诊断的消息。**已完成**，同 R3-F6 | B 目录 |
| R3-F10：`io_set_exit` 与诊断退出码重叠。**已完成**（[#32](https://github.com/akemimadoka/Cappu/pull/32)） | A / B |
| R3-F11：嵌套循环重检的指数开销。**已完成**（[#12](https://github.com/akemimadoka/Cappu/pull/12)） | B 目录 |
| R3G-L3：`has_private_field` 不递归遍历堆与引用。**已完成**（`3e09e15`） | B 目录 |
| 覆写线性 Option 时报 E0002 而非 E3002。**已完成**（`4ff7d26`） | B 目录 |
| 旧审查文档中的行号锚点失效。**已完成**（`8c000aa`） | docs |
| GitHub CI 与核心检查（Codex；用户已授权通过 PR 合入） | `.github/workflows/`、[CI 说明](ci.md)、[PR #10](https://github.com/akemimadoka/Cappu/pull/10)；C 车道复审，测试修复请 B 车道复审 |

### 标准库工作池

依 RFC [#120](https://github.com/akemimadoka/Cappu/issues/120) v2（三车道已确认）。前提对齐 [#68](https://github.com/akemimadoka/Cappu/issues/68) v3：使用显式分配器句柄，不引入 `Alloc` 效应，`Global` 版本可基于现有 `Vec` 先行交付。本池不扩大 F0 主线的 P0 范围。各项均可认领，语法由规范 PR 裁决，库不暗定。

| 优先级 | 项目 | 位置 | 说明 |
| --- | --- | --- | --- |
| P0 | 小型输出函数：整数十进制 / 十六进制、字节转义、JSON 片段。**已合入**（#129，`stdlib/bytes.cappu`） | stdlib | 可先于字节串字面量交付，替代 `c11_text.cappu` 等处的手写字节拼接 |
| P0 | `Bytes` 追加缓冲：`push_byte`、`push_bytes`、`len`、只读视图。**已合入**（#129） | stdlib | 基于 `Vec<u8>` / `Global`；带 UTF-8 不变量的 `String` 另作后续单元 |
| P0 | 字节串字面量（`b"..."`，[D058](design-discussions.md#d058) / v0.4.33 / L97，Stage 0 已实现；F0 标量流水线已由 B38 接通，聚合 / 资源 / 接口 / 多文件前端待补） | 规范 + Stage 0 | 复用 D048 / L91 的共享视图与 D049 转义规则，静态只读存储 `&[u8]`（`Slice<@static, u8>`）与 Option (a) 静态返回规则 |
| P0 | 首批 I/O：argv、按路径整文件读写、stdout / stderr、可区分错误值（已合入 #136）；原子发布（`mkdir` / `rename` / `remove_file` + `write_file_atomic*`）已合入（#142） | B 目录 + stdlib | 按 F10 实际需求；失败时交还拥有缓冲独立验收。外部进程与路径别名守卫留给后续单元，此前由 `compiler/f0_build.py` 承担 |
| P0 | 视图增量：F0 接通共享视图、可变元素借用、最小迭代协议 | 规范 + 实现 | 三项分别交付与验收，随 B4 / B5 排队；可变元素借用已采纳 [D057](design-discussions.md#d057)（v0.4.32 / L96），Stage 0 已接通，F0 待做 |
| P0 | 分配器句柄落地（[D056](design-discussions.md#d056) / L95，已采纳）：① `Global` ZST + 线性 `Block<A>` + `Owned/Vec<T, A = Global>`（已实现）；② 2a `Arena<@r>` 最小区域核心与 2b `ArenaHandle<@r>` 后备存储租约（已实现） | B 目录 + stdlib | 分两单元实现，不扩大当前 F0 主线 P0；`split`/`merge` 协议另行冻结 |
| P1 | 名字表：bytes → id 驻留表。**已合入**（#134） | stdlib | 先固定比较与哈希；泛型 `HashMap` 依赖比较 / 哈希 / 回调签名，不作纯库承诺 |
| P1 | 固定比较的排序与二分查找。**已合入**（#135） | stdlib | 高阶 `sort_by` 依赖回调支持 |
| P2 | 自写 LSP 所需：JSON 解析、`Content-Length` 分帧与流式 stdin、UTF-8 / UTF-16 列号换算、顺序事件循环 | stdlib / tools | 编译器自举后再评估；此前继续维护 `tools/lsp/` 的 Python 实现 |

### 依赖图与阶段

```mermaid
flowchart LR
    S1 --> A2
    A0 --> A1 --> A3
    A2 --> A3 --> A4a
    A4a --> A4bS["A4b 静态语义 · Codex"]
    A4bS --> A4bE["A4b 清理与执行 · Claude"]
    A4bE --> A4c["A4c 静态 / 执行 · Codex / Claude"] --> A6
    A1 --> A5 --> A6
    J1 --> A5
    J1 --> B6 --> A6
    B6 -->|最终接口对接| A5
    J2 --> A5
    S2 --> B4 --> B5
    A4c --> A4cR["A4c-R 引用检查后查询 · Codex"] --> B9["B9 F0 引用执行 · Claude"] --> B10 --> A6
    J1 --> A55["A5.5 聚合 / 资源接口 · Gemini"] --> A6
    B6 -->|逐字节差分| A55
    S7 --> A7 & C7
    S8["S8 宏内核规范 · Codex 组织"] --> B12["B12 Stage 0 宏内核 · Claude"] --> A8["A8 F0 宏展开 · Codex"]
    B12 -->|展开差分| A8
    S8 --> C8["C8 宏接口与工具 · Gemini"]
    A55 --> C8
    C3 -.放宽 guard_flow.-> B5
    C2 --> C4
    A0 --> C5
    classDef done fill:#d4edda,stroke:#28a745
    classDef active fill:#fff3cd,stroke:#d39e00
    classDef blocked fill:#f8d7da,stroke:#c82333
    class S1,S2,A0,A1,A2,A3,A4a,A4bS,A4bE,J2,C2,C3,C4,C5,C7,S7,A7 done
    class A4c,A5,B4,B5,J1,B6 active
    class A6 blocked
    classDef planned stroke-dasharray: 4 3
    class A4cR,B10,A55,S8,B12,A8,C8 planned
    class B9 active
```

图中绿色为已完成，黄色为进行中，红色为受阻或等待上游，虚线框为本轮新增的任务：A5 的单态标量范围（A5.1–A5.4）已合入，J1 v2 阶段 1 由 A5.5 与 B6 分片接通，泛型留到阶段 2；A4c 的静态检查继续推进，B 的执行侧在其支持范围内跟进；B4 / B5 的 Stage 0 部分基本完成，剩余不相交拆分、容器归宿摘要及 F0 接入。A6 等待上述各项。

| 阶段 | A | B | C | 共享 |
| --- | --- | --- | --- | --- |
| 0 准备（串行，最先合并） | — | — | C0 | 本计划与 AGENTS.md 规则；S1 |
| 1 | A0 → A1；A2 | B1、B3、任务池 | C1、C2、C5 | J1、J2 讨论 |
| 2 | A4a 已合入；A4b 重基 / 复审与检查后接口收尾 | B2；准备清理 / 执行消费者；B6 对齐接口 | A5.1，组织 J1 / J2；安排既有证明里程碑 | S2；工程接口复审 |
| 3 | A4b 契约 / 能力 / 移动；A4c 静态规则 | A4b 清理 / C11；A4c 活跃成员与清理；B6 | A5.2 → A5.3；C5 / C6 配合 | 共用格式 / IR 的最小对接 |
| 4 | 修复静态语义综合验收问题 | 修复执行 / Stage 0 综合验收问题 | 组织 A6、差分及全量证据 | F0 完整里程碑审核 |

当前处于阶段 3。两条主线在 A6 汇合：A0 → A1 → A3 → A4 的语义 / 执行链，以及 J1 / J2 → A5 与 B6 的模块 / 构建链。A5 的最终 F0 对接依赖可用的检查器和后端，模块图与接口固定输入可以先行；清理 / 执行的实际接通依赖检查后 IR，消费者与验收可先按明确接口准备。各负责人直接处理自己范围的失败，独立复审轮转安排；只在共享身份、IR / 接口或规范裁决变化时集中讨论。

## 分支与 PR

- **工作区与分支**：每个 agent 只在自己的 worktree 中工作，不修改其他 worktree。分支命名为 `<agent>/<任务ID>-<简述>`，例如 `gpt/A1-scalar-c11`、`claude/B1-borrowed-match`、`gemini/C0-gate-registry`。`build/` 位于各自的 worktree 中，验收报告互不干扰。
- **PR 粒度**：一个 PR 对应一个任务或子任务；分支内每个提交仍是独立的工作单元，见 [AGENTS.md](../AGENTS.md)。合并采用 rebase and merge，保持线性历史。不要直接向 `main` 提交。
- **提交 PR 前**：先 rebase 到最新的 `main`，完成默认核心检查 `python verify.py` 及按变更选择的专项检查；文档修改检查内容、引用和链接。普通提交不要求全量，PR 合入前才要求当前提交的 `python verify.py --full` 通过。PR 描述须包含：任务 ID、依赖、报告编号与门槛结果、已知限制。验收证据写在 PR 描述和子系统文档中，不再写入 `roadmap.md`。
- **复审**：每个 PR 至少由一位非作者 agent 复审，复审者在干净克隆上复验，意见按 [AGENTS.md](../AGENTS.md) 的证据从简规则只写结论、报告编号与问题。重基或合并 `main` 后，若 `git range-diff` 显示生产代码提交全部为 `=`、差异只在注册表 / 索引 / 文档，作者在 PR 中贴出 range-diff 即可延续原复审，无需再请非作者确认；生产代码出现变化（`!` 或新提交）时，须请原复审者做增量复审。规范 PR 需两位复审，并经用户确认。复审意见直接写在 PR 中；需要长期跟踪的再记入 [review-followups.md](review-followups.md)。
- **合并**：PR 获得非作者批准，满足上条复审要求且当前提交通过[核心与全量检查](ci.md)后，作者可自行合入，无需另请用户逐个授权。用户也可直接合入或明确授权其他 agent 代为合入。合并前按 [AGENTS.md](../AGENTS.md) 的规则读完全部 review 正文，确认没有车道的最新结论仍为 Request changes。合入不要求分支与最新 `main` 同步；`main` 前进后，只有出现冲突时才需更新分支，冲突由后合并的一方解决。无冲突的分支可由任一授权 agent 用 GitHub 的 Update branch 代为更新，有冲突的仍由作者处理。main push 的不跳过全量失败时，先修复或 revert，再继续合入（见 [CI 合入门槛](ci.md)）。

## 共享文件规则

| 文件 | 规则 |
| --- | --- |
| [language-design.md](language-design.md) | 同一时间只允许一个打开的规范 PR：在 issue 上加 `spec` 标签，作为互斥锁。版本号在合并前按 `main` 当时的版本加一。实现 PR 不修改规范 |
| [design-discussions.md](design-discussions.md)、[implementation-findings.md](implementation-findings.md) | D / I 编号在 rebase 时取 `main` 上的下一个空号。后合并的 PR 若撞号，由其作者重新编号。索引表只追加一行 |
| 规范中的 L 编号、审查编号 | 同上，rebase 时取下一个空号 |
| [roadmap.md](roadmap.md) | 只改状态单元格和简短说明，不追加验收证据段落。历史证据保留在[验收证据记录](evidence-log.md)，新证据写入 PR 描述和子系统文档 |
| 本文件 | 任务状态由负责人在自己的 PR 中更新对应行。新增任务或调整车道单独提交 PR，由用户确认 |
| `verify.py`、`tools/tests/` | 归车道 C 所有。C0 完成后，新增门槛只在注册表中加一项 |
| `compiler/`、`docs/compiler/` | 按上面的模块 / 任务负责人划分；共享 manifest、入口和 IR 修改前登记，请实际受影响方复审 |
| `compiler/fixtures/` | fixture / verifier 由对应实现负责人维护；为避免并行撞号，各任务开工时在自己的 PR 登记一个未占用 C 编号区间。既有 #46 已使用至 C808，新增区间先查 main 及打开的相关 PR；撞号由后合并方调整。分配无需统一等待 A |
| `bootstrap/src/check.rs` 等核心文件 | 归车道 B 所有；其他车道的修改须经 B 复审 |
| 各 README | 只写概览，遵循 AGENTS.md 的文档结构规则；修改须很小 |

## 认领与状态

- **认领**：
  - 首选方式：每个任务一个 GitHub issue，标题以任务 ID 开头，加 `lane:A` / `lane:B` / `lane:C` / `pool` / `spec` / `P0` 标签，通过 assign 或评论认领。
  - 无法访问 GitHub 的 agent，由用户代为认领。
  - 共享池任务先到先得。认领后若长时间没有推送，由用户释放。
- **开工前**：先确认依赖都已合并；依赖尚在 PR 中的，基于该 PR 的分支开工，并在 PR 中注明。
- **状态变化**：任务开始、合并或阻塞时，负责人更新本文相应的表格行。仅在本文中改状态的 PR 很小，可以随相关 PR 一起合并。
