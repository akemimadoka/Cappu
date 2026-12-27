# Cappu 文档

## 语言与项目

| 文档 | 内容 |
| --- | --- |
| [语言设计规范](language-design.md) | 已采纳基线 v0.4.29、v0.4.30（match 表达式，D054 / §2.6.1 / L94，产值规则分单元实现）、v0.4.31（D056 / §3.7 / L95）、v0.4.32（可变切片，D057 / §3.3 / L96）、v0.4.33（字节串字面量，D058 / §3.3 / §4.1 / L97）、v0.4.34（包源根目录发现，D070 / §2.9.1 / L98，Stage 0 已实现，F0 待做）；v0.4.35（`type` 形状别名，D065 / §2.1 / §2.5 / L99，Stage 0 步骤一已实现，F0 待做）；v0.4.36（聚合引用结果的逐叶来源与 `split_at_mut`，D077 / §3.3 / L100，实现分单元进行） |
| [设计讨论与决策记录](design-discussions.md) | 每项决策的问题、结论、替代方案和重新讨论条件 |
| [开发与验证路线](roadmap.md) | 优先级队列、当前基线、里程碑和证明覆盖 |
| [并行任务与协作计划](workplan.md) | 任务拆分与依赖、车道归属、分支 / PR 与共享文件规则 |
| [验收证据记录](evidence-log.md) | 历史单元的验收报告编号、哈希与输入基线 |
| [统一验收](verification.md) | `verify.py` 的门槛、依赖、报告格式和证据规则 |
| [GitHub CI](ci.md) | 核心 / 全量 workflow、合入门槛、固定工具链和验收 artifact |
| [实现反馈](implementation-findings.md) | 实现过程中发现的规范问题与处理 |
| [Review 跟进](review-followups.md) | 各轮审查发现的处理状态 |
| [审查报告](reviews/) | 历次独立审查全文 |

## Stage 0 实现（[bootstrap/](../bootstrap/)）

| 文档 | 内容 |
| --- | --- |
| [实现概览](bootstrap/implementation.md) | 源码组织与各子集的专项验收 |
| [M0 子集](bootstrap/m0.md) · [M1 子集](bootstrap/m1.md) | 首批资源子集与 M1 冻结范围、综合正反例 |
| [调用摘要](bootstrap/ownership.md) | 聚合归宿、借用存储与逐能力跃迁 |
| [引用](bootstrap/references.md) | R07 调用期共享 / 独占引用与固定来源返回 |
| [普通泛型](bootstrap/generics.md) · [结构模板](bootstrap/generic-records.md) · [名义数据类](bootstrap/nominal-data.md) | R08 泛型与数据类型 |
| [确定性清理](bootstrap/destruction.md) | 析构入口、清理顺序与 Trap 边界 |
| [单元素堆](bootstrap/owned.md) · [连续向量与文件接口](bootstrap/vector.md) · [首批 I/O](bootstrap/io.md) · [分配器句柄](bootstrap/allocator.md) | HeapSlot / Owned、Vec、Stage 0 I/O 与 `std::io`、D056 `Global`、`Block<Global>`、`Arena<@r>` 区域核心与 `ArenaHandle<@r>` 租约 |
| [union 与显式变体](bootstrap/union.md) | 裸 union、有限标签不变量、标准库变体 |
| [封闭模块](bootstrap/module-authority.md) · [模块接口读写](bootstrap/interface.md) | 项目清单、可见性与原语授权；B6 `.cappui` 读写 |
| [C11 后端](bootstrap/native.md) | 本机代码生成与原生验收 |
| [P1 源码投影](bootstrap/coq-projection.md) · [直接调用证明](bootstrap/call-proofs.md) | Rust 前端到 Coq 的对照范围 |

## F0 编译器（[compiler/](../compiler/)）

[match 表达式结果规则与验收计划](compiler/match-expressions.md)列出 S5 / L94 的结果规则、独立场景、Stage 0 产值 match 的实现范围及未实现 / 未证明边界。

| 文档 | 内容 |
| --- | --- |
| [组件需求](compiler/f0-requirements.md) | F0 所需语言子集、库与验收状态 |
| [组件实现与验收](compiler/f0-components.md) | 词法、解析、文件驱动、名称绑定和类型阶段的入口与固定输入 |
| [标量类型化 IR](compiler/f0-typed-ir.md) | B02 的类型检查、指令语义、源码位置与独立验收边界 |
| [分析算法与规模回归](compiler/analysis-algorithms.md) | A0 的并查集、稳定拓扑排序、固定 fuel 场景及当前依赖 |
| [标量 C11 后端](compiler/f0-codegen.md) | A1 的生成规则、独立入口、来源与执行边界、固定 N01–N03 验收 |
| [控制流 IR 与验收](compiler/f0-control-flow.md) | A3 的局部、分支、回边与返回分析，独立数据流核对及实际 C 执行 |
| [聚合与布局实现及验收](compiler/f0-aggregate-layout.md) | A4a 的检查后聚合 C11、大聚合返回修复与其 Full 证据；待更新基线合入 |
| [资源、部分移动与清理](compiler/f0-resource-cleanup.md) | A4b 的完整类型、拥有签名、逐路径移动及原身份 / 能力流检查；清理 IR 与用户程序执行待接通 |
| [清理 IR](compiler/f0-cleanup-ir.md) | A4b 检查后清理 IR 与资源 C11：清理项、运行时标记、能力账本、有限标签及语句级 match 已生成并执行；产值 match 待接通 |
| [Checked 消费接口](compiler/resource-checked-interface.md) | 同 owner 的表 / 真实路径、共用求值步骤、有序 Boundary 事件、显式在途 Checked 与返回状态转发；交错清理待消费 |
| [A4c 变体静态前端与验收](compiler/f0-variants.md) | union / 有限标签、具名匹配、条件原身份路由与 match 结果源码检查；用户匹配执行待接通 |
| [F0 引用实现与参考先验](compiler/f0-references.md) | 调用期引用参考、语法 / 签名及显式类型身份；借用检查与执行待接通 |
| [引用程序接入 Prepared / Checked](compiler/f0-reference-execution.md) | A4c-R → B9 的密封访问见证、所指位置存储、资源检查职责与分片（草案，待复审） |
| [F0 普通泛型与最小容器](compiler/f0-generics.md) | F04 / F06 → B10 的定义期检查、实例化与 `Vec<T>` 分片（草案，待复审） |
| [F0 静态裁决差分](compiler/f0-differential.md) | 固定种子语料、真实本机分析、失败分类与逐场景证据 |
| [后端交付链路](compiler/f0-backend.md) | B01–B06 阶段、固定验收队列与 LLVM 边界 |
| [C 互操作与 LLVM C API](compiler/c-interop-llvm.md) | 已确认的后续顺序、接口闭包、资源包装、实际目标程序验收与分工 |
| [模块依赖图（A5.1）](compiler/module-graph.md) | F0 纯 Cappu 清单解析、稳定规范身份与 Stage 0 差分验收（C1000–C1049） |
| [接口产物读写与核对（A5.2）](compiler/interface-artifacts.md) | F0 纯 Cappu SHA-256、J1 v1 `.cappui` / `.cappui.check` 读写与独立核对（C1050–C1099） |
| [真实多文件构建驱动（A5.3）](compiler/multifile-build.md) | F0 纯 Cappu 多文件检查与 C11 发射、J2 隔离暂存发布与产物保持验收（C1100–C1149） |
| [A6 双模块项目验收输入](compiler/project-priors.md) | Stage 0 工程与单文件对照、J1 接口和线性资源轨迹 |
| [J1 / J2 模块接口与构建契约](compiler/interfaces.md) | `.cappui` 接口产物职责、身份稳定性、叶路径边界与 J2 调度契约（草案） |

## 形式化（[formal/](../formal/)）

| 文档 | 内容 |
| --- | --- |
| [Coq 模型与证明范围](formal/coq-model.md) | 模块结构、推理规则、已证命题与覆盖边界 |
| [聚合调用签名验收](formal/aggregate-signatures.md) | 原始签名导出、固定结构与裁决、生成 Coq 和函数体证明边界 |

## 工具与编辑器（[tools/](../tools/)）

| 文档 | 内容 |
| --- | --- |
| [机器可读诊断接口（JSON v1）](tools/json-diagnostics.md) | `cappu check --format json` 的版本化协议、错误分类、退出码与 UTF-8 字节位置语义（Issue #64 T1） |
| [VS Code 轻量语言扩展](tools/vscode-editor.md) | `.cappu` 文件识别、TextMate 语法高亮、括号 / 注释 / 缩进配置及安装验收（Issue #64 T2） |
| [最小 stdio LSP](tools/minimal-lsp.md) | 零依赖 Python 3 stdio LSP：打开 / 保存诊断、版本快照防陈旧、坐标换算与文档符号（Issue #64 T3） |
