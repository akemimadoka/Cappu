# 统一验收与证据

日常本地与普通提交 CI 默认运行最小核心检查；仅 PR 准备合入时要求全量验收：

```powershell
python verify.py                 # 默认 core；不需要 C 编译器或 Coq
python verify.py --full          # 所有门槛；合入前必须通过
python verify.py --profile full  # 等价写法
```

核心检查包含六个必过门槛：`verifier-core`（验证器失败路径和 CI 报告边界）、`docs-check`（本地 Markdown 链接、标题锚点与禁止链接 `build/` 审计）、`compiler-tests`（无需工具链的编译器验收控制）、`rust-format`、`rust-clippy`、`rust-core-tests`（Rust 库测试及七项前端 / 解释器回归，含 F0 项目类型检查）。需要 Python 与 Rust（含 rustfmt / Clippy）。它覆盖代表性语义回归，不包含真实本机对照、全部 F0 场景或 Coq 证明。

本地单项提交按影响范围检查：文档检查内容与链接；Rust 修改补充相关测试、格式与 Clippy；Coq 修改运行 `python formal/verify.py`；P1、调用接口或投影修改另运行 `python formal/verify_bootstrap.py`；C11 后端修改必须实际编译执行并对照解释器。可用下文按门槛入口执行专项检查。无需每次提交或开 PR 都全量运行。

全量还需要 C11 编译器和 Coq 的 coqc / coqchk。Windows 默认 gcc，其他平台默认 cc；CC 环境变量可指定编译器可执行文件路径，不能混入参数。所有全量门槛继续保留，核心通过不能替代全量。[GitHub CI](ci.md)说明普通提交与合入前的触发方式和保护规则。

每次新建 build/verification/<run-id>/，保留 report.json、逐命令日志、原生二进制和生成 C。也可用 --output 指定一个尚不存在的目录；禁止复用已有证据目录。--timeout 设置每条子命令的超时秒数，默认 600；超时表示验收未完成，不是语言拒绝。互相独立的逐用例原生构建（F0 组件与规模门槛）并行执行，默认使用全部 CPU，可用环境变量 `CAPPU_VERIFY_JOBS` 指定，须为正整数，设为 1 即顺序执行（失败时同样把未启动的命令记为 `not_run`）；报告的 `jobs` 记录实际值。这些门槛先按用例顺序准备全部用例，再并行构建，最后逐例运行和对照；并行构建的命令记录与日志编号按用例顺序预先分配，同一输入的报告命令序列确定（耗时除外）。任一构建失败时报告用例顺序中最早的失败，尚未启动的构建记为 `not_run`，不会被当作通过。

门槛本身按依赖图并发：依赖全部通过后即可启动，被其他门槛依赖的（如 `release`）优先。共用 cargo 目标目录的门槛之间、可能编译同一证明文件的 Coq 门槛之间仍逐个执行。资源检查的十组套件，以及 flow 套件自身用例与其下各子套件，同样并发执行。门槛、套件与构建共用同一个子进程上限（即 `jobs`），命令耗时只计实际执行，不含排队。每个门槛和套件把命令记在各自前缀的日志里（如 `f0-lexer-command-000.log`），报告按注册顺序列出阶段与命令，与完成先后无关。依赖未通过的门槛记为 `dependency_not_passed`，不会被当作通过；资源检查中任一套件未完成，在全部套件结束后报告为不完整。

## 完整门槛

所有门槛在 [verify.py](../verify.py) 的 `GATES` 注册表中集中声明，新增门槛只需在该注册表追加一项。运行 `python verify.py --list` 可列出全部注册门槛、所属车道与依赖关系。下表使用稳定门槛名称，实际执行顺序以注册表为准。

| 注册门槛 | 阶段 | 证据 |
| --- | --- | --- |
| `verifier-core` / `docs-check` / `verifier-tests` / `compiler-tests` | 核心验证器 / 编译器控制测试、文档链接 / 锚点审计及完整失败路径 / 实际 Coq 审计测试 | 工具缺失、超时、判定 / 证明失败、已有目录、未执行门槛均不能变绿；真实 Coq 反例另验证未闭合假设和不安全递归不能通过 |
| `rust-format` / `rust-clippy` / `rust-core-tests` / `rust-tests` / `release` | Rust 格式、严格 Clippy、核心 / 全部测试和发布构建 | 保留原 M0 的 56 项测试，包含 11 项真实 C11 编译 / 原生执行；后续新增测试继续一起运行 |
| `native-fixtures` | [M0 / 已增补清单](../bootstrap/acceptance.json)与 [M1 综合清单](../bootstrap/m1-cases.json) | 正例分别与固定预期、解释器及原生输出核对；反例核对静态拒绝且不产生目标；范围外用例单报不支持；另验证复制后 PATH 为空的独立执行 |
| `f0-lexer` | [F0 词法组件](compiler/f0-components.md#f0-词法组件) | 固定输入逐项核对 token、UTF-8 字节跨度、行列、EOF 及诊断。解释器和独立 C11 程序分别对照预期，保存输入、生成 C、二进制与结构化返回。 |
| `f0-parser` | [F0 解析组件](compiler/f0-components.md#f0-解析组件) | 从解释器及独立 C11 的浅层记录重建 AST，对照固定树结构和字节诊断。核对索引范围、重复归属和不可达记录。 |
| `f0-binding` | [F0 名称绑定](compiler/f0-components.md#f0-名称与签名绑定) | 固定输入核对签名、参数范围、每个名字的目标和原表达式位置，检测调用环；解释器及独立 C11 产物分别对照预期。 |
| `f0-typed` | [F0 标量类型化 IR](compiler/f0-typed-ir.md) | 实际 Cappu 类型检查器分别在解释器及独立本机程序中处理固定输入；核对定型、值域、诊断、指令定义及短路汇合，再按独立预期重放 IR 的结果、调用顺序和 Trap。 |
| `f0-analysis-scale` | [F0 分析规模](compiler/analysis-algorithms.md) | 固定输入、fuel、类型 / 节点 / 指令计数、依赖顺序和诊断；解释器及实际独立本机执行逐项核对 |
| `f0-driver` | [F0 文件驱动](compiler/f0-components.md#f0-文件驱动) | 真实输入 / 输出路径、完整 AST 文件及带位置的诊断，解释器与复制后的独立本机程序逐项对照；覆盖 I/O、UTF-8 及分配失败并核对进程退出码。 |
| `f0-origins` | [表达式来源](compiler/f0-codegen.md) | 全部来源字节、原始执行结果及 Trap 位置；实际 Cappu 查询与用户程序分别进行解释器 / 独立本机对照 |
| `f0-c11` | [Cappu 标量 C11 后端](compiler/f0-codegen.md) | VM / 本机 Cappu 生成器输出相同 C，实际编译并独立运行用户程序，对照固定 N01–N03 及种子解释器；前端失败不写文件，I/O、燃料和字节缓冲失败另核对 |
| `f0-control` | [控制流 IR 与 C11](compiler/f0-control-flow.md) | 固定局部类型、分支 / 回边 / 返回路径，独立 IR 数据流与重放；双端 Cappu 生成相同 C，实际用户二进制、种子裁决及静态 / 整数 / 资源分类对照 |
| `f0-aggregate-c11` | [普通聚合 C11 后端](compiler/f0-aggregate-layout.md#检查后聚合-ir-到-c11) | 158 项固定聚合、标量与控制流场景；另含 33 项独立种子裁决与移动观察。双端 Cappu 生成相同 C，真实 O2 编译及空 PATH 用户程序执行；明确区分静态拒绝、E4010 与 E4004；B9 后 C554 / C561 均按当前种子接受结果对照；入口 / I/O / 对象上限及 owner 负控制 |
| `f0-module-graph` | [F0 模块依赖图（A5.1）](compiler/module-graph.md) | 27 项多模块 / 多包夹具（C1000–C1026）三方对照 Stage 0 `cappu check`、F0 解释器与隔离本机二进制；核对硬链接、越界、Unicode 空白、环检测、规范包身份及加载顺序置换不变性。 |
| `f0-resource-frontend` | [资源静态前端](compiler/f0-resource-cleanup.md) | 资源语法、所有权语法、签名、绑定与模型，以及裸 union 的语法、布局、参考执行和完整类型模型九项专项；其中 `variant-parser` / `variant-types` / `variant-reference` / `variant-model` 独立运行，包含 guard、实际 VM / 独立本机对照和严格观察变异，保留各自未验证范围 |
| `f0-resource-analysis` | [资源分析与清理](compiler/f0-resource-cleanup.md) | 资源类型、存储、契约、移动、析构、清理 IR 与资源 C11 七项专项（`typing` / `storage` / `contracts` / `moves` / `destructors` / `cleanup-ir` / `resource-c11`）；实际 VM / 独立本机查询与 owner 负控制 |
| `f0-resource-flow` | [资源能力流](compiler/f0-resource-cleanup.md) | 资源能力流与重叠检查专项（`flow`），含实际 VM / 独立本机查询、严格观察变异与 owner 负控制；独立分片以均衡全量 CI 墙钟耗时 |
| `f0-interface` | [F0 接口产物读写与核对（A5.2）](compiler/interface-artifacts.md) | 43 项正反例夹具（C1300–C1342）校验纯 Cappu FIPS 180-4 SHA-256、全函数体静态检查、J1 v1 规范 JSON Lines `.cappui` 与含 `source_sha256` 绑定的 `.cappui.check` 完整黄金字节、可打印 ASCII 域及来源核对；在 Stage 0、独立参考校验器、F0 解释器与隔离本机二进制间逐字节对照，覆盖四类错误与往返不变性。 |
| `stage0-interface` | [Stage 0 接口读写（B6）](bootstrap/interface.md) | 在共用的 C1300–C1342 黄金夹具上运行独立的 Rust 实现：EMIT 逐字节对照黄金 `.cappui` / `.cappui.check` 并由 Stage 0 读回，反例对照类别与错误码；另含过期检查记录、三项损坏控制、八项 scalar-v1 范围探针和三项与真实工程 `cappu check` 对照的模块身份用例。 |
| `f0-diff` | [F0 差分裁决](compiler/f0-differential.md) | 固定种子生成程序，对照 Stage 0 与真实本机 F0 静态裁决，保留严格返回协议、逐场景日志及燃料 / 分配失败对照。 |
| `f0-multifile-build` | [F0 真实多文件构建（A5.3）](compiler/multifile-build.md) | 22 项端到端场景（C1350–C1371）实际经 F0 纯 Cappu 构建器检查并生成 C11、调用本机 C 工具链编译并在 `PATH=""` 隔离运行，与 Stage 0 `cappu run` 对照；验证多包菱形无冲突、嵌套与下划线模块身份（`root::lib::util` 与 `root::lib__util`）接口文件无碰撞且各自绑定完整模块身份、Trap 退出码 3、私有本体改动不改 `.cappui`、目标 `u8` 上下文与必返控制流、前端/工具缺失/C 失败/发布失败回滚/硬链接与接口目标别名均区分报告且逐字节保持旧 `.c` 与旧可执行文件。 |
| `coq-projection` | [Coq 源码投影对照](bootstrap/coq-projection.md) | 旧 P1 固定正反例 / 目标定理；新增 [直接拥有函数层](bootstrap/call-proofs.md)的源码裁决、履约 / 执行存在性、逐能力 P1 模拟及目标类型化定理；分别保留范围边界并执行 coqchk |
| `coq-aggregate` | [聚合调用签名](formal/aggregate-signatures.md) | 独立固定的前端 / 范围 / 签名结构与布尔预期；实际生成 Coq 的有效 / 拒绝命题及 coqchk 闭合审计；不构成函数体模拟 |
| `coq-core` | [完整 Coq 核心](formal/coq-model.md) | 全部模块、正反例及 coqchk -o 的无假设 / 无不安全检查标记审计 |

发布构建失败时不执行依赖它的原生、F0 组件和源码投影验收，旧二进制不能替代这次构建的证据。其余独立门槛继续运行并分别记录。

## 按改动范围的全量

需要 Coq 的四个门槛声明了触发路径（`--list` 显示为 `runs when changed`）：

| 门槛 | 触发路径 |
| --- | --- |
| `verifier-tests`、`coq-core` | `formal/` |
| `coq-projection`、`coq-aggregate` | `formal/`、`bootstrap/`、`Cargo.toml`、`Cargo.lock`、`.cargo/`（两者从 stage 0 源码与清单生成 Coq，改 Rust 也可能使其失败） |

`python verify.py --full --changed-since <base>` 取与 `<base>` 合并基之后的提交改动、未提交改动和未跟踪文件。改动集合关闭重命名识别，移出某目录的文件同时记录旧路径。当改动集合非空且全部属于纯文档白名单（`docs/**/*.md`、`README.md`、`AGENTS.md`、`LICENSE` 及非 `tools/` / `.github/` 下的顶层 `*/README.md`）时，跳过全部需要 Rust / C / Coq 外部工具的门槛，仅运行无工具依赖的门槛（`verifier-core`、`docs-check` 与 `compiler-tests`）；其余情况下上述 Coq 门槛只在有路径匹配时运行，非 Coq 门槛照常全部运行。改动 `verify.py`、`tools/` 或 `.github/` 等验收机制本身时，所有门槛都运行；git 无法给出改动集合时也全部运行。今后若新增读取 Markdown 文档内容的门槛，须保持无外部工具依赖或显式声明不适用纯文档跳过。`docs-check` 同时扫描已跟踪与未跟踪（未被忽略）的 Markdown 文件，校验行内链接（含 `<...>` 目标）、引用式链接定义 `[id]: target`、ATX 标题锚点及禁止链接 `build/`（不含 HTML `<a id>` 锚点）。

未运行的门槛在报告中记为 `skipped`，`kind` 为 `unaffected`，不需要相应工具。报告 `scope` 记录 base、改动文件和跳过的门槛，并逐门槛记录 `seconds`。按范围的运行即使全部通过，`complete_acceptance` 仍为 false，另记 `affected_acceptance: true`。PR 的全量 CI 采用这一模式（见 [GitHub CI](ci.md)）；本地宣称全量通过仍运行不带 `--changed-since` 的 `--full`。`--plan` 只打印将运行和跳过的门槛及所需工具，不执行验收。

`f0-aggregate-c11` 与其他原生门槛一样只进入 Full，依赖 release 与 C 编译器；不按路径跳过，不增加日常核心检查的工具需求。报告的 `f0_aggregate_c11_manifests` 分别记录聚合、IR、移动、新后端、标量及控制流清单哈希。聚合门槛中的 `moves` 子记录保留独立种子分类与移动专项结果，不能用用户程序执行结果替代这组检查。

固定预期不从解释器或生成二进制反向推导。bootstrap 的两个清单及 F0 各组件清单（`compiler/fixtures/<component>.json`）分别保留 SHA-256，跨 bootstrap 清单用例名称必须唯一，跨 F0 组件清单的 `C` 编号也必须全局唯一。M1 的 fixtures_integrated 表示列出的用例进入门槛，不表示全部 M1 语言范围完成。清单内每份源码、最终编译器、生成 C 和二进制均有 SHA-256；报告另保留工具路径 / 版本、实际命令、Git 基线与工作区状态，以及运行开始时的仓库文件哈希。已记录输入在运行中被修改会使总结果转为未完成。报告描述当次输入，不自动成为后续提交的通过证据。

## 各车道快速检查

日常开发可运行 [tools/quick_check.py](../tools/quick_check.py)，复用同一份 `GATES` 注册表按车道或单个门槛执行子集（自动补齐前置依赖）：

```powershell
python tools/quick_check.py --lane a          # F0 编译器组件（含 release 构建）
python tools/quick_check.py --lane b          # Stage 0 格式、Clippy、Rust 测试与原生固定用例
python tools/quick_check.py --lane c          # 验收驱动测试、Coq 源码投影与完整 Coq 核心
python tools/quick_check.py --gate f0-typed   # 仅运行单个门槛及其前置依赖
python tools/quick_check.py --list            # 查看全部注册门槛
```

快速检查将报告写入 `build/quick-check/<run-id>/report.json`，显式标记 `"mode": "quick"` 与 `"complete_acceptance": false`，仅校验所选门槛依赖的工具链。快速检查只覆盖所选范围。开 PR 不要求全量；合入 PR 或宣称全量通过前须运行 `python verify.py --full`。

## 状态与诊断

- 退出 0 / passed：所选 profile 的全部阶段通过。报告显式记录 `profile: core/full/scoped`；核心和专项报告始终 `complete_acceptance: false`，只有全量全部通过才为 true。CI 同时核对 profile、Git 提交、工作区及完整门槛列表，拒绝以核心或残缺报告替代全量。
- 退出 1 / failed：有已执行门槛失败；按阶段和 kind 查看日志，例如 decision_mismatch、profile_mismatch、proof_failure、outcome_mismatch。
- 退出 2 / incomplete：缺工具、超时、输入变化、无法启动完整验收或证据目录不可用。未执行的依赖阶段也标记 incomplete。
- skipped / unaffected：仅出现在 `--changed-since` 运行中，表示该门槛的触发路径没有改动。它不是通过；CI 按报告记录的改动文件重新判定每一项跳过。
- 清单中预期的源码拒绝或 E0002 不支持不是验收失败；实际裁决偏离固定预期才失败。

单项开发仍可运行原有 cargo / formal 命令。需要宣称全量通过时，使用本入口并保留报告；不得以子项通过代替完整结果。该入口提供回归证据，不扩大 [源码、目标定理和后端的证明范围](bootstrap/coq-projection.md)。

Coq 核心与源码投影共用上下文审计器，拒绝 Axiom / Admitted（包括未使用和传递导入的声明）、不安全递归和未知审计格式；失败标记为 proof_failure。测试实际调用 Coq，不能用模拟退出码代替证明门槛验证。细节见[证明审计](formal/coq-model.md#无假设审计门槛)。
