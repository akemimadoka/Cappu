# 并行任务与协作计划

2026-12-02 起，GPT、Claude、Gemini 三个 agent 并行推进 [路线图](roadmap.md) 中的 F0 目标。每个 agent 使用独立的 git worktree 和分支，通过 PR 合入 `main`。本文给出：

- 任务拆分、依赖和可并行分组。
- 负责范围与任务认领方式。
- 共享文件的冲突规则。

语言裁决仍以[规范](language-design.md)为准，优先级的理由见路线图。

## 协作方式：静态车道加共享任务池

| 方式 | 优点 | 问题 |
| --- | --- | --- |
| 事先静态划分负责范围 | 各车道独占目录，代码冲突少；上下文连续，同一子系统由同一 agent 持续维护 | 忙闲不均，跨车道依赖需要协调 |
| 全部任务抢占 | 负载均衡 | 大任务都集中在少数热点文件（见下文），抢占会频繁冲突；agent 每次接手陌生子系统都要重建上下文 |

本计划采用两者结合：

- **大任务按车道静态归属**：每条车道独占一组目录，负责其中的 L / XL 任务。
- **小任务进入共享池**：审查遗留项、诊断改进、文档修正等独立小任务放在共享池，任何空闲 agent 都可以认领。
- **P0 允许跨车道抢修**：任何人复现健全性或误编译问题（P0）后立即开 issue。车道负责人在当前 PR 之后优先处理。负责人正忙于大任务时，其他 agent 可以认领修复，但 PR 需要该车道负责人复审。

近一段时间的提交统计显示，最近 80 个提交中：

- `roadmap.md` 被改了 67 次，`design-discussions.md` 被改了 54 次。
- `check.rs`、`acceptance.json`、`implementation-findings.md` 各被改了 30 余次。

并行推进时，这些文件是冲突的主要来源，下文的规则专门针对它们。

## 车道与负责范围

负责人一列是建议，可以由用户调整。

| 车道 | 建议负责人 | 独占目录 | 理由 |
| --- | --- | --- | --- |
| **A · F0 编译器** | GPT | `compiler/`、`docs/compiler/`、`compiler/fixtures/` | 已实现 Source 至 B02，上下文最完整。A 是 F0 的关键路径 |
| **B · Stage 0 与语言子集** | Claude | `bootstrap/src/`（`coq.rs`、`coq_calls.rs` 除外）、`bootstrap/tests/`、`bootstrap/examples/`、`stdlib/`、`docs/bootstrap/` | 五轮审查覆盖了检查器、解释器与 C11 后端，有现成的探针和差分测试方法 |
| **C · 形式化、验收设施与独立审查** | Gemini | `formal/`、`bootstrap/src/coq.rs`、`bootstrap/src/coq_calls.rs`、`verify.py`、`tools/`、`docs/formal/`、`docs/verification.md` | 已做过独立复审；Coq 工作与另外两条车道的代码几乎不重叠 |

跨车道修改需要该车道负责人在 PR 上复审。典型情形：

- A 需要 stage 0 增加运行端点。
- B 新增门槛时需要修改 `verify.py`。

## 任务与依赖

“依赖”列中的 ✓ 表示已满足。S 和 J 两组任务由全体共同负责，规则见“共享文件规则”。

### 车道 A：F0 编译器

| ID | 任务 | 依赖 | 工作量 |
| --- | --- | --- | --- |
| A0 | **Codex：实现与门槛已接通，待复审合入，[PR #6](https://github.com/akemimadoka/Cappu/pull/6)**。并查集、拓扑排序与固定 fuel 规模回归（R3-F13 / F14） | B02 ✓；Copy 索引写入和 C0 已在 main，规模门槛仅进入合入前全量 | S–M |
| A1 | **已实现并通过专项，待重基、复审及全量合入（PR #31）**：从显式 IR 生成函数、临时值、短路和整数 Trap；实际编译运行，对照固定 N01–N03。见 [B03 说明](compiler/f0-codegen.md) | A0（基于 PR #6） | L |
| A2 | 前端扩展 M1 控制流子集：`let`、赋值、`if` / `else`、`while`，延伸到解析与 B01。**已实现，待车道 A 复审**（Claude，#21，`claude/A2-control-flow-frontend`） | S1 | M |
| A3 | **Codex 已实现，正在验收（PR #33）**：局部固定类型、分支 / 循环 IR、路径和返回分析、C11 输出及 [54 个冻结场景](compiler/f0-control-flow.md) | A1（PR #31）、A2（PR #25，已合入 main） | L |
| A4 | B04 资源与聚合，拆成三个 PR：**Codex 的 [A4a](compiler/f0-aggregate-layout.md) 聚合 C11 已接通，大聚合返回修复快照通过专项复审及 Full，待最新 main 基线的合入验收（PR #36）**；[A4b](compiler/f0-resource-cleanup.md) 已接通先验场景、Stage 0 预检、F0 资源签名 / 名称绑定及完整类型身份图，函数体类型 / 能力流 / 清理待做（PR #46）；A4c 为 Option / 显式变体 | A3（基于 PR #33）；M1 冻结子集 ✓ | XL |
| A5 | B05 多文件接口与构建驱动 | A1、J1、J2 | L |
| A6 | B06 综合验收 N01–N07，F0 里程碑 | A4、A5、B6 | M |

### 车道 B：Stage 0 与语言子集

| ID | 任务 | 依赖 | 工作量 |
| --- | --- | --- | --- |
| B1 | R09 借用匹配：`match &v` 与 `match &mut v`。§2.6 已定义，F0 源码可借此读取 AST 变体而不必移出。**已合入**（#3，[边界](bootstrap/union.md#借用匹配)） | — | L |
| B2 | R09 变体的条件 Copy。**Stage 0 已实现**（#37，[边界](bootstrap/union.md#条件-copy)），规范 v0.4.26 §2.3 / L90（#38）；F0 待做 | — | M |
| B3 | 模块授权：能力原语的源码授权（L79，v0.4.17），以及接收者能力门控 `priv(C)`（L80）。**B3a 线性能力原语已实现，待合并**（`claude/B3-trusted-primitives`）；B3b（`priv(C)` 与封存印章）**按用户决定暂缓**，前置的带字段类携带能力见 #18 | — | L |
| B4 | R07 一般 / 聚合引用返回、Vec 元素视图与切片（F02 / F03） | S2 | XL |
| B5 | R10 带线性元素的向量、切片与循环协议 | B4、S2；放宽 `guard_flow` 前依赖 C3 | XL |
| B6 | Stage 0 侧的独立接口检查（R16 / F09） | J1 | L |
| B7 | 字节 / 字符字面量（R3-F13） | S3（若采纳） | S–M |

### 车道 C：形式化、验收设施与审查

| ID | 任务 | 依赖 | 工作量 |
| --- | --- | --- | --- |
| C0 | **降低冲突的基础设施**（已完成，`gemini/C0-gate-registry`）：`verify.py` 改为门槛注册表，新增门槛只加一处；按组件拆分 `f0-components.json`（与 A 协调）；各车道的快速检查命令 `tools/quick_check.py`；已通过 PR #22 合入；核心 / 全量 CI 见共享任务 PR #10 | — | M |
| C1 | R06 扩展（签名层与生成 Coq 验收已实现，待复审合入；[PR #24](https://github.com/akemimadoka/Cappu/pull/24)）：聚合 / 可选摘要路由、条件多叶守恒、循环 / 规模边界；函数体多叶模拟仍待完成 | — | L–XL |
| C2 | R09 表示关系（已实现，待复审合入，`gemini/C2-option-representation`）：逻辑 Option（TOptional）与显式标签加 union 存储的对应证明（`OptionRepresentation.v`） | — | L |
| C3 | L21 / R10 固定存储可观察点语义（局部定理已实现，复审中）：槽位类型不变量、元素借用入口与部分单步边界；完整 typed_k 多步嵌入仍待完成 | — | XL |
| C4 | union 与显式变体规则机械化（已实现，待复审合入）：L35–L40、L84–L87 的抽象检查与局部操作定理；不含前端 / C11 翻译证明 | C2 | L |
| C5 | stage 0 与 F0 的差分测试门槛：随机程序裁决对照，第五次复核的做法；随 A 的子集扩展 | A0 | M |
| C6 | 合并区间的独立审查：探针、干净克隆验收、`review-followups.md` 跟进 | 持续 | — |

### 共享任务：规范（S）与联合决策（J）

| ID | 任务 | 依赖 | 阻塞 |
| --- | --- | --- | --- |
| S1 | **已完成**：规范 #14、Stage 0 #16 与 F0 #39 均已合入，两份前端在同一字节拒绝连用（R3-F15 / L89） | 规范 ✓ | — |
| S2 | 切片 / 元素视图的语法与借用规则 | — | B4、B5 |
| S3 | 字节与字符字面量（可选） | — | B7 |
| J1 | 公开接口的文件形式与单独检查流程（D028 / F09），由 A、B 联合设计 | — | A5、B6 |
| J2 | F0 构建驱动如何调用 C 工具链：宿主脚本，还是新增运行端点 | — | A5 |

### 共享任务池

任何人都可以认领，每项是一个 S 级 PR，按所在目录请对应车道复审。

| 项目 | 位置 |
| --- | --- |
| R3-F6：模板类型不匹配的诊断（“expected Cell, found Cell”） | B 目录 |
| R3-F7：标签判断与复合条件，规范与实现统一 | B 目录 + 规范 |
| R3-F8：转换诊断的消息 | B 目录 |
| R3-F10：`io_set_exit` 与诊断退出码重叠 | A / B |
| R3-F11：嵌套循环重检的指数开销 | B 目录 |
| R3G-L3：`has_private_field` 不递归遍历堆与引用 | B 目录 |
| 覆写线性 Option 时报 E0002 而非 E3002 | B 目录 |
| 旧审查文档中的行号锚点失效 | docs |
| GitHub CI 与核心检查（Codex；用户已授权通过 PR 合入） | `.github/workflows/`、[CI 说明](ci.md)、[PR #10](https://github.com/akemimadoka/Cappu/pull/10)；C 车道复审，测试修复请 B 车道复审 |

### 依赖图与阶段

```mermaid
flowchart LR
    S1 --> A2
    A0 --> A1 --> A3
    A2 --> A3 --> A4 --> A6
    A1 --> A5 --> A6
    J1 --> A5
    J1 --> B6 --> A6
    J2 --> A5
    S2 --> B4 --> B5
    C3 -.放宽 guard_flow.-> B5
    C2 --> C4
    A0 --> C5
```

| 阶段 | A | B | C | 共享 |
| --- | --- | --- | --- | --- |
| 0 准备（串行，最先合并） | — | — | C0 | 本计划与 AGENTS.md 规则；S1 |
| 1 | A0 → A1；A2 | B1、B3、任务池 | C1、C2、C5 | J1、J2 讨论 |
| 2 | A3、A4a | B2、B6；S2 合并后开始 B4 | C3、C4 | S2 |
| 3 | A4b、A4c、A5 | B4、B5 | C3 续、C6 | — |
| 4 | A6 → F0 里程碑 | 支援 A 的验收缺口 | 全量审查 | — |

关键路径是 A0 → A1 → A3 → A4 → A6。B 和 C 应优先完成能解除 A 阻塞的任务：S1、J1、J2、B6、C5，以及能让 F0 源码更简洁的 B1。A 车道排满时，前端扩展 A2 可以交给空闲的 agent。A2 只改 `parser.cappu` 和 `bind.cappu`，与 A1 的文件基本不重叠，但仍需 A 车道负责人复审。

## 分支与 PR

- **工作区与分支**：每个 agent 只在自己的 worktree 中工作，不修改其他 worktree。分支命名为 `<agent>/<任务ID>-<简述>`，例如 `gpt/A1-scalar-c11`、`claude/B1-borrowed-match`、`gemini/C0-gate-registry`。`build/` 位于各自的 worktree 中，验收报告互不干扰。
- **PR 粒度**：一个 PR 对应一个任务或子任务；分支内每个提交仍是独立的工作单元，见 [AGENTS.md](../AGENTS.md)。合并采用 rebase and merge，保持线性历史。不要直接向 `main` 提交。
- **提交 PR 前**：先 rebase 到最新的 `main`，完成默认核心检查 `python verify.py` 及按变更选择的专项检查；文档修改检查内容、引用和链接。普通提交不要求全量，PR 合入前才要求当前提交的 `python verify.py --full` 通过。PR 描述须包含：任务 ID、依赖、报告编号与门槛结果、已知限制。验收证据写在 PR 描述和子系统文档中，不再写入 `roadmap.md`。
- **复审**：每个 PR 至少由一位非作者 agent 复审，复审者在干净克隆上复验。规范 PR 需两位复审，并经用户确认。复审意见直接写在 PR 中；需要长期跟踪的再记入 [review-followups.md](review-followups.md)。
- **合并**：由用户或用户明确授权的 agent 通过 PR 合并，要求当前提交核心与全量检查通过（见 [CI 合入门槛](ci.md)）。`main` 前进后，其他分支尽快 rebase。冲突由后合并的一方解决。

## 共享文件规则

| 文件 | 规则 |
| --- | --- |
| [language-design.md](language-design.md) | 同一时间只允许一个打开的规范 PR：在 issue 上加 `spec` 标签，作为互斥锁。版本号在合并前按 `main` 当时的版本加一。实现 PR 不修改规范 |
| [design-discussions.md](design-discussions.md)、[implementation-findings.md](implementation-findings.md) | D / I 编号在 rebase 时取 `main` 上的下一个空号。后合并的 PR 若撞号，由其作者重新编号。索引表只追加一行 |
| 规范中的 L 编号、审查编号 | 同上，rebase 时取下一个空号 |
| [roadmap.md](roadmap.md) | 只改状态单元格和简短说明，不追加验收证据段落。历史证据保留在[验收证据记录](evidence-log.md)，新证据写入 PR 描述和子系统文档 |
| 本文件 | 任务状态由负责人在自己的 PR 中更新对应行。新增任务或调整车道单独提交 PR，由用户确认 |
| `verify.py`、`tools/tests/` | 归车道 C 所有。C0 完成后，新增门槛只在注册表中加一项 |
| `compiler/fixtures/` | 归车道 A 所有，C 编号只由 A 分配 |
| `bootstrap/src/check.rs` 等核心文件 | 归车道 B 所有；其他车道的修改须经 B 复审 |
| 各 README | 只写概览，遵循 AGENTS.md 的文档结构规则；修改须很小 |

## 认领与状态

- **认领**：
  - 首选方式：每个任务一个 GitHub issue，标题以任务 ID 开头，加 `lane:A` / `lane:B` / `lane:C` / `pool` / `spec` / `P0` 标签，通过 assign 或评论认领。
  - 无法访问 GitHub 的 agent，由用户代为认领。
  - 共享池任务先到先得。认领后若长时间没有推送，由用户释放。
- **开工前**：先确认依赖都已合并；依赖尚在 PR 中的，基于该 PR 的分支开工，并在 PR 中注明。
- **状态变化**：任务开始、合并或阻塞时，负责人更新本文相应的表格行。仅在本文中改状态的 PR 很小，可以随相关 PR 一起合并。
