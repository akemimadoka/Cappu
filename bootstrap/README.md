# Bootstrap 编译器（stage 0）

Rust 编写的 stage 0 种子编译器，只用 Rust 标准库，没有第三方 crate。它解析 `.cappu` 源码或 `cappu.toml` 项目，完成名称、类型、线性资源与所有权检查。之后可以解释执行，也可以生成 C11 并构建独立的本机程序。

- **已接通**：M0 / M1 资源子集，以及以下子集：
  - 调用期引用
  - 普通泛型与结构模板
  - 名义数据类与确定性清理
  - 单元素堆与连续向量
  - union 与有限标签变体
  - 封闭模块与字段可见性
  - Stage 0 文件 I/O 端点
- **未完成**：
  - 接收者能力门控与受信原语授权
  - 完整借用规则
  - 带线性元素的向量
  - 源码翻译保持性证明

各子集的范围与专项验收见[实现概览](../docs/bootstrap/implementation.md)和 [文档索引](../docs/README.md)，语言规则以[设计规范](../docs/language-design.md)为准。

## 构建与测试

默认核心检查为 `python verify.py`；合入前全量入口为 `python verify.py --full`，包含原生固定轨迹及 Coq 门槛；详见 [统一验收与证据](../docs/verification.md)。

需要 Rust 及 GCC 或兼容 C11 编译器；原生测试会真实编译和运行产物，不在缺少工具链时跳过。在仓库根目录执行以下命令，Rust 产物位于 `build/stage0/`。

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

## 构建本机程序

```powershell
cargo run --bin cappu -- build bootstrap/examples/p1_cleanup.cappu -o build/native/p1_cleanup.exe --bind acquire=issue --bind release=consume
& ./build/native/p1_cleanup.exe --choices 1
& ./build/native/p1_cleanup.exe --choices 0
```

同目录保留生成的 .c 文件，二进制不需要源码或 Cappu 解释器即可运行。[native_pipeline.cappu](examples/native_pipeline.cappu) 展示两种资源、多个能力、源码辅助函数和返回票据，四条轨迹及完整构建命令见 [原生验收](../docs/bootstrap/native.md)。后端表示限于不透明测试票据及显式标签 Option，不冻结完整语言 ABI。

## 命令与诊断

- `check <file>` 检查整个程序，不执行宿主操作。
- `emit-ir <file>` 输出检查后的实验性文本 IR，可见解析后的调用、局部编号、移动 / 复制及不可达臂。该文本用于审阅，尚非可独立加载的稳定字节码格式。
- `emit-c <file> --bind ...` 完成前端检查并输出完整 C11 翻译单元，支持 `--entry`。
- `build <file> -o <executable> --bind ...` 调用 C11 工具链，支持 `--entry`、`--cc`、`--opt-level` 和重复 `--cc-arg`。Windows 默认 gcc，其他平台默认 cc，亦可设置 CC 环境变量。
- `emit-coq <file> --bind ...` 在 Rust 所有权检查之前导出受限 P1 栈指令，供 Coq 独立判定。它允许导出错误资源程序，成功生成文件不表示接受源码；超出投影范围会给出 `E0002`。
- `emit-coq-calls <file> --bind ...` 导出直接拥有调用层的签名、路由与函数体，供 Coq 独立检查签名和调用。
- `run <file>` 检查后解释执行，支持 `--entry`、重复的 `--bind`、`--choices` 和 `--fuel`。所有 extern 声明均须提供显式且签名匹配的宿主绑定。
- `run-batch <file> <cases>` 只检查一次，再在各自独立的解释器中逐个执行用例，供验收批量调用。`cases` 每行一个用例，写该用例的 `run` 选项，以制表符分隔；空行表示不带选项。每个用例依次输出一行 `CAPPU-BATCH-CASE <序号> <退出码> <stdout 字节数> <stderr 字节数>`，随后是单独执行 `run <file> <选项>` 时的 stdout 与 stderr 原样字节。命令退出码 0 只表示各用例结果已完整输出，各用例成败看各自的退出码。所有用例共用开始时检查的程序，批次执行期间程序源码与清单须保持不变；用例改写程序输入时，结果不保证等同逐个重新检查。
- 退出码 0 表示成功，1 表示无效源码，2 表示 M0 未实现的特性或命令行 / I/O 错误，3 表示宿主配置或执行失败，4 表示 C 工具链或产物发布失败（E5001）。源码和运行诊断包含文件、行、列及错误码。
- 项目入口：`check`、`emit-ir`、`run`、`emit-c` 与 `build` 也接受 `cappu.toml`，运行入口为根包的 `main` 模块。
- 运行选项：
  - 解释器与生成的程序都接受 `--heap-budget N`、`--trace-heap yes`、`--input path` 和 `--output path`。
  - 程序调用 `io_set_exit` 时，进程以该值退出。

能力 / 类型名称和外部函数名均由源码决定。签发、核销与单位操作由命令显式绑定；宿主签名真实性、解释器及前端实现均在当前可信基内。测试和运行账本断言不等于 Coq 证明。

## 与 Coq 对照

```sh
python formal/verify_bootstrap.py
```

这条命令用 Coq 独立判定 Rust 前端导出的受限源码投影：旧 P1 投影见 [P1 源码投影](../docs/bootstrap/coq-projection.md)，直接拥有调用层见[直接调用证明](../docs/bootstrap/call-proofs.md)。投影范围小于 M0，结果分为三类：范围不支持、判定不一致、证明失败。Rust 导出器与 C11 后端仍在可信基内。
