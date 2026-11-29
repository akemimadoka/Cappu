# Cappu

Cappu 探索一门面向内核和基础设施的系统编程语言。它保留可预测的数据布局，让类型检查器追踪资源的状态。例如，成功预留一个发送槽后，程序可以提交、回滚，或把票据交给调用者。即使票据包在可选值里，直接离开作用域也会被拒绝。

目前可运行的是 Rust 编写的 [M0 bootstrap 编译器](bootstrap/README.md)，以及 Coq 核心模型和可执行类型检查器。M0 已支持源码解析、线性资源检查、核心 IR、解释执行与 C11 原生代码生成，范围见 [M0 子集](docs/bootstrap-m0.md)。v0.4.6 规范已合入 union、标准库变体分层方案、只读 active pattern，以及名称解析和静态行视图边界，处于复审阶段，表面语法仍可调整。形式化验证包含两层模型：最小票据演算覆盖 P1 的线性守恒；扩展的 Core-Cap 模型进一步机械化验证了代际区域（P3）、封存校验印章失效与门控（P2 协议核）、跨环品牌隔离、一等调用步提交结果（L6①②③）、动态向量容器守恒与间接存储约束（L21、L28）、分支上下文汇合（L22）及区域无借用准入（L17、L30）。设备状态层进一步验证了异步 DMA 的在途计数与销毁前提。L29 已验证具体类型分类，泛型定义与实例化仍待机械化。[语言设计规范](docs/language-design.md) · [设计讨论与决策记录](docs/design-discussions.md) · [推理规则与证明范围](formal/coq/README.md)

## 运行验证

bootstrap 使用 Rust 标准库，无第三方 crate 依赖；原生构建与端到端测试还需要 GCC 或兼容的 C11 编译器。在仓库根目录运行以下命令。

```sh
cargo test --workspace --offline
cargo run --bin cappu -- run bootstrap/examples/p1_cleanup.cappu --bind acquire=issue --bind release=consume --choices 1
```

M0 已能从 Cappu 源码构建可独立运行的本机二进制，见 [C11 后端与原生验收](docs/bootstrap-native.md)。例如在 Windows 上运行：

```powershell
cargo run --bin cappu -- build bootstrap/examples/p1_cleanup.cappu -o build/native/p1_cleanup.exe --bind acquire=issue --bind release=consume
& ./build/native/p1_cleanup.exe --choices 1
```

当前完成资源子集的编译可行性验证，完整自托管与源码翻译证明仍待完成。已实现 [受限 P1 源码投影与 Coq 对照](docs/bootstrap-coq-projection.md)，可运行 `python formal/verify_bootstrap.py` 验证生成目标；范围不支持会单独诊断。完整 Coq 模型验证如下。

需要 Python 3 和提供 `coqc`、`coqchk` 的 Coq 环境。已在 Coq 8.20.1 上验证。在仓库根目录执行：

```sh
python formal/verify.py
```

脚本在临时目录编译全部 15 个模块和正反例，再调用 `coqchk` 复核无公理证明。要看既可计算又有机器证明的例子，可以从最小票据模型或扩展能力模型的验收轨迹读起：[P1 最小用例](formal/coq/theories/Examples.v) · [Core-Cap 综合用例](formal/coq/theories/CoreExamples.v) · [修复与 DMA 回归用例](formal/coq/theories/CoreRegression.v)

## 仓库布局

| 位置 | 内容 | 状态 |
| --- | --- | --- |
| [docs/](docs/) | v0.4.6 语言规范、讨论决策与开发路线 | 规范可供审阅 |
| [formal/coq/](formal/coq/) | P1 最小演算、Core-Cap 扩展演算、可执行检查器与 `coqchk` 证明 | P1–P3 核心已验证 |
| [bootstrap/](bootstrap/) | Rust M0 前端、线性检查、解释器、C11 后端与原生验收 | M0 种子编译器可运行，自托管子集待实现 |
| [compiler/](compiler/) | 用目标语言编写、可编译自身的编译器源码 | 规划中 |

后续验证将先扩展 union 的 active member 与初始化状态，再验证显式标签的标准库变体、有限类型包和 usize 值参数。只读 active pattern 已定义共享输入、有限视图、顺序求值与公开契约规则，解析、展开及借用证明仍待实现。`ValueRepresentation` 已记录性质接口方向，自动 niche 选择与 NaN boxing 留待后续。数值精化读取域版本（Core-Liquid）与词法效应挂起规则仍按路线图推进。静态行匹配保留完整实参类型与布局，`&..A` 仅为参数位置简写；动态字段视图与完整 mixin 展开暂缓。新增名称解析和视图规则尚待实现与机械化。两个编译器会共用规范中的验收用例。[验证与自举路线](docs/roadmap.md)
