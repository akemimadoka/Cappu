# 统一验收与证据

R01 的全量入口是在仓库根目录执行：

```powershell
python verify.py
```

需要 Python、Rust（含 rustfmt / Clippy）、C11 编译器和 Coq 的 coqc / coqchk。Windows 默认 gcc，其他平台默认 cc；CC 环境变量可指定编译器可执行文件路径。C 编译器路径和参数不能拼成同一个 CC 字符串。

每次新建 build/verification/<run-id>/，保留 report.json、逐命令日志、原生二进制和生成 C。也可用 --output 指定一个尚不存在的目录；禁止复用已有证据目录。--timeout 设置每条子命令的超时秒数，默认 600；超时表示验收未完成，不是语言拒绝。

## 完整门槛

所有门槛在 [verify.py](../verify.py) 的 `GATES` 注册表中集中声明，新增门槛只需在该注册表追加一项。运行 `python verify.py --list` 可列出全部注册门槛、所属车道与依赖关系。

| 顺序 | 阶段 | 证据 |
| --- | --- | --- |
| 1 | 验收驱动自身的失败路径测试 | 工具缺失、超时、判定 / 证明失败、已有目录、未执行门槛均不能变绿；真实 Coq 反例另验证未闭合假设和不安全递归不能通过 |
| 2–5 | Rust 格式、严格 Clippy、全部测试和发布构建 | 保留原 M0 的 56 项测试，包含 11 项真实 C11 编译 / 原生执行；后续新增测试继续一起运行 |
| 6 | [M0 / 已增补清单](../bootstrap/acceptance.json)与 [M1 综合清单](../bootstrap/m1-cases.json) | 正例分别与固定预期、解释器及原生输出核对；反例核对静态拒绝且不产生目标；范围外用例单报不支持；另验证复制后 PATH 为空的独立执行 |
| 7 | [F0 词法组件](compiler/f0-components.md#f0-词法组件) | 固定输入逐项核对 token、UTF-8 字节跨度、行列、EOF 及诊断。解释器和独立 C11 程序分别对照预期，保存输入、生成 C、二进制与结构化返回。 |
| 8 | [F0 解析组件](compiler/f0-components.md#f0-解析组件) | 从解释器及独立 C11 的浅层记录重建 AST，对照固定树结构和字节诊断。核对索引范围、重复归属和不可达记录。 |
| 9 | [F0 名称绑定](compiler/f0-components.md#f0-名称与签名绑定) | 固定输入核对签名、参数范围、每个名字的目标和原表达式位置，检测调用环；解释器及独立 C11 产物分别对照预期。 |
| 10 | [F0 标量类型化 IR](compiler/f0-typed-ir.md) | 实际 Cappu 类型检查器分别在解释器及独立本机程序中处理固定输入；核对定型、值域、诊断、指令定义及短路汇合，再按独立预期重放 IR 的结果、调用顺序和 Trap。 |
| 11 | [F0 文件驱动](compiler/f0-components.md#f0-文件驱动) | 真实输入 / 输出路径、完整 AST 文件及带位置的诊断，解释器与复制后的独立本机程序逐项对照；覆盖 I/O、UTF-8 及分配失败并核对进程退出码。 |
| 12 | [Stage 0 与 F0 差分测试](../tools/f0_diff.py) | 固定种子生成 120 份标量正反例加 20 份边界用例，单次构建独立本机 F0 B02 检查器并与 `cappu check` 逐份对照接受 / 拒绝裁决，要求正反例均非空且零分歧。 |
| 13 | [Coq 源码投影对照](bootstrap/coq-projection.md) | 旧 P1 固定正反例 / 目标定理；新增 [直接拥有函数层](bootstrap/call-proofs.md)的源码裁决、履约 / 执行存在性、逐能力 P1 模拟及目标类型化定理；分别保留范围边界并执行 coqchk |
| 14 | [完整 Coq 核心](formal/coq-model.md) | 全部模块、正反例及 coqchk -o 的无假设 / 无不安全检查标记审计 |

发布构建失败时不执行依赖它的原生、F0 组件和源码投影验收，旧二进制不能替代这次构建的证据。其余独立门槛继续运行并分别记录。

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

快速检查将报告写入 `build/quick-check/<run-id>/report.json`，显式标记 `"mode": "quick"` 与 `"complete_acceptance": false`，仅校验所选门槛依赖的工具链。**快速检查不替代全量验收**；提交 PR 或宣称全量通过前仍须运行 `python verify.py`。

## 状态与诊断

- 退出 0 / passed：全部阶段通过。没有跳过 Coq 或 C 编译器的默认成功模式。
- 退出 1 / failed：有已执行门槛失败；按阶段和 kind 查看日志，例如 decision_mismatch、profile_mismatch、proof_failure、outcome_mismatch。
- 退出 2 / incomplete：缺工具、超时、输入变化、无法启动完整验收或证据目录不可用。未执行的依赖阶段也标记 incomplete。
- 清单中预期的源码拒绝或 E0002 不支持不是验收失败；实际裁决偏离固定预期才失败。

单项开发仍可运行原有 cargo / formal 命令。需要宣称全量通过时，使用本入口并保留报告；不得以子项通过代替完整结果。该入口提供回归证据，不扩大 [源码、目标定理和后端的证明范围](bootstrap/coq-projection.md)。

Coq 核心与源码投影共用上下文审计器，拒绝 Axiom / Admitted（包括未使用和传递导入的声明）、不安全递归和未知审计格式；失败标记为 proof_failure。测试实际调用 Coq，不能用模拟退出码代替证明门槛验证。细节见[证明审计](formal/coq-model.md#无假设审计门槛)。
