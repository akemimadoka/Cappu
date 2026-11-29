# Bootstrap 前端原型（M0）

当前实现采用 Rust 标准库，完成 `.cappu` 源码的词法 / 语法解析、名称和类别检查、线性资源检查、核心 IR 生成与解释执行。支持范围和调用摘要限制见 [M0 子集](../docs/bootstrap-m0.md)，完整语言规则见 [设计规范](../docs/language-design.md)。

该原型尚不生成本机代码，也没有完成将 [compiler/](../compiler/) 编译成 stage 1 的任务。已增加 [受限 P1 投影与 Coq 判定对照](../docs/bootstrap-coq-projection.md)，物理 Option 布局、通用拥有参数转发、引用、泛型、数值精化及源码翻译保持性仍待实现与证明。

## 构建与测试

在仓库根目录执行以下命令，产物位于 `build/stage0/`。

```sh
cargo test --workspace --offline
cargo build --release --offline
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --offline -- -D warnings
```

没有第三方 crate 依赖。命令行程序名为 `cappu`，Windows 发布产物为 `build/stage0/release/cappu.exe`。

## 运行 P1

```sh
cargo run --bin cappu -- check bootstrap/examples/p1_cleanup.cappu
cargo run --bin cappu -- emit-ir bootstrap/examples/p1_cleanup.cappu
cargo run --bin cappu -- run bootstrap/examples/p1_cleanup.cappu --bind acquire=issue --bind release=consume --choices 1
cargo run --bin cappu -- run bootstrap/examples/p1_cleanup.cappu --bind acquire=issue --bind release=consume --choices 0
```

成功选择签发一张票并核销；空选择不签发票。运行结果为 JSON，列出返回值、签发记录、核销记录及实际使用的选择位数量。`p1_return.cappu` 展示把带资源的 Option 交给调用者，运行时只需 `--bind acquire=issue`。`multiple_capabilities.cappu` 展示同一资源上的两个线性能力，绑定为 `--bind reserve=issue --bind reclaim=consume`。

```sh
cargo run --bin cappu -- check bootstrap/examples/p1_leak.cappu
cargo run --bin cappu -- check bootstrap/examples/p1_double_consume.cappu
```

这两项应分别以 `E3002` 和 `E3001` 拒绝，进程退出码为 1。运行前会检查所有源码函数，不能用某次成功轨迹跳过失败分支的所有权检查。

## 命令与诊断

- `check <file>` 检查整个程序，不执行宿主操作。
- `emit-ir <file>` 输出检查后的实验性文本 IR，可见解析后的调用、局部编号、移动 / 复制及不可达臂。该文本用于审阅，尚非可独立加载的稳定字节码格式。
- `emit-coq <file> --bind ...` 在 Rust 所有权检查之前导出受限 P1 栈指令，供 Coq 独立判定。它允许导出错误资源程序，成功生成文件不表示接受源码；超出投影范围会给出 `E0002`。
- `run <file>` 检查后解释执行，支持 `--entry`、重复的 `--bind`、`--choices` 和 `--fuel`。所有 extern 声明均须提供显式且签名匹配的宿主绑定。
- 退出码 0 表示成功，1 表示无效源码，2 表示 M0 未实现的特性或命令行 / I/O 错误，3 表示宿主配置或执行失败。源码和运行诊断包含文件、行、列及错误码。

能力 / 类型名称和外部函数名均由源码决定。签发、核销与单位操作由命令显式绑定；宿主签名真实性、解释器及前端实现均在当前可信基内。测试和运行账本断言不等于 Coq 证明。

## 与 Coq 对照

```sh
python formal/verify_bootstrap.py
```

该命令验证 16 份源码投影与 3 项范围边界，并机检生成目标的类型化 / 拒绝定理。普通 M0 运行不依赖 Coq；对照脚本需要 Python 和 Coq。投影目前限制为同一种单能力资源、可选签发及 void 返回的源码调用，范围更小于 M0。它尚未证明源码翻译保持性。

## 代码入口

| 文件 | 职责 |
| --- | --- |
| [syntax.rs](src/syntax.rs) | 带位置的 token、源码结构和解析器 |
| [resolve.rs](src/resolve.rs) | 类型 / 能力类别、词法局部、函数调用解析与调用图检查 |
| [check.rs](src/check.rs) | 移动、清理、变体可达性、分支汇合和输入核销承诺 |
| [ir.rs](src/ir.rs) | 已检查程序与可审阅 IR |
| [coq.rs](src/coq.rs) | 独立于 Rust 所有权裁决的受限 P1 目标投影 |
| [runtime.rs](src/runtime.rs) | 核心解释器、显式宿主绑定和资源账本 |
| [main.rs](src/main.rs) | 命令行与诊断 |
| [m0.rs](tests/m0.rs) | 源码正反例、全选择轨迹、账本和 CLI 验收 |
| [coq_projection.rs](tests/coq_projection.rs) | 投影命令、未过滤的错误程序与范围边界 |
