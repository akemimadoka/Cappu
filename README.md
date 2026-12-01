# Cappu

Cappu 是一门面向内核与基础设施的系统编程语言实验。它保留可预测的数据布局，并让类型检查器追踪资源状态：成功预留一个发送槽后，程序必须提交、回滚，或把票据交给调用者；即使票据包在可选值里，直接离开作用域也会被拒绝。

## 当前状态

- **语言规范**：[v0.4.24](docs/language-design.md) 处于复审阶段，表面语法仍可调整。设计取舍记录在[设计讨论](docs/design-discussions.md)中。
- **Stage 0 编译器**：位于 [bootstrap/](bootstrap/)，用 Rust 编写。
  - 已实现解析、线性资源与所有权检查、解释执行和 C11 本机代码生成。
  - 已覆盖 M1 子集，以及引用、泛型、名义数据类、union / 显式变体、单元素堆、连续向量和封闭模块的选定子集。
- **形式化模型**：位于 [formal/](formal/)，由 17 个 Coq 模块组成，用 `coqchk` 做无假设审计。
  - 已机器证明 P1 的线性守恒和 Core-Cap 扩展演算。
  - Rust 前端的受限源码投影在 Coq 中有独立判定对照。
- **F0 编译器**：位于 [compiler/](compiler/)，用 Cappu 编写。
  - 词法、解析、文件驱动和名称绑定已能由 Stage 0 编译成本机程序。
  - 类型化 IR 与 C11 代码生成尚未实现。

进度与优先级见[开发路线](docs/roadmap.md)。

## 快速开始

需要 Rust、GCC 或兼容的 C11 编译器、Python 3，以及提供 `coqc` 和 `coqchk` 的 Coq（已在 8.20.1 上验证）。以下命令均在仓库根目录运行。

```sh
python verify.py                    # 全量验收：Rust、本机执行、F0 组件、Coq
cargo test --workspace --offline    # 只跑 bootstrap 测试
python formal/verify.py             # 只跑 Coq 核心证明
```

检查并解释执行一个资源程序，再构建成独立的本机程序：

```sh
cargo run --bin cappu -- run bootstrap/examples/p1_cleanup.cappu --bind acquire=issue --bind release=consume --choices 1
cargo run --bin cappu -- build bootstrap/examples/p1_cleanup.cappu -o build/native/p1_cleanup.exe --bind acquire=issue --bind release=consume
```

## 仓库布局

| 位置 | 内容 |
| --- | --- |
| [docs/](docs/README.md) | 语言规范、设计讨论、路线图、各子系统实现说明与审查记录 |
| [bootstrap/](bootstrap/) | Rust stage 0：前端、检查器、解释器、C11 后端与测试 |
| [compiler/](compiler/) | 用 Cappu 编写的 F0 编译器源码与组件验收脚本 |
| [stdlib/](stdlib/) | 标准库显式变体：Option、Either、Result |
| [formal/](formal/) | Coq 模型、证明审计和源码投影对照脚本 |
| [tools/](tools/) | 验收脚本的测试 |
| [verify.py](verify.py) | 统一验收入口，报告写入 `build/verification/` |

参与开发前请阅读 [AGENTS.md](AGENTS.md) 中的提交与验收纪律。
