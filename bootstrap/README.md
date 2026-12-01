# Bootstrap 编译器（M0）

当前实现采用 Rust 标准库，M1 的标量 / 控制流、闭合字段布局 / 部分移动、公开归宿摘要及逐能力跃迁已通过综合验收；完成 `.cappu` 源码的词法 / 语法解析、名称和类别检查、线性资源检查、核心 IR、解释执行与 C11 原生代码生成。支持范围和调用摘要限制见 [M0 子集](../docs/bootstrap-m0.md)，完整语言规则见 [设计规范](../docs/language-design.md)。[M1 规格与综合正反例](../docs/bootstrap-m1.md)记录冻结范围；当前 R07 已接入[调用期精确共享引用](../docs/bootstrap-references.md)，独占引用与 Copy 字段更新已接通，直接局部引用及最后使用已接通，固定来源返回已接通，固定存储交换已接通，一般 / 聚合来源及动态存储仍待推进。

该原型已可从 Cappu 源码构建独立本机程序，使用与实验性表示见 [原生后端说明](../docs/bootstrap-native.md)。完整自托管仍未完成，尚未完成将 [compiler/](../compiler/) 编译成 stage 1 的任务。已增加 [受限 P1 投影与 Coq 判定对照](../docs/bootstrap-coq-projection.md)，完整库 Option 表示的证明、通用拥有参数转发、完整引用 / 借用、其他泛型形式、数值精化及源码翻译保持性仍待实现与证明。

## 构建与测试

全量入口为 `python verify.py`，包含原生固定轨迹及 Coq 门槛；详见 [统一验收与证据](../docs/verification.md)。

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

同目录保留生成的 .c 文件，二进制不需要源码或 Cappu 解释器即可运行。[native_pipeline.cappu](examples/native_pipeline.cappu) 展示两种资源、多个能力、源码辅助函数和返回票据，四条轨迹及完整构建命令见 [原生验收](../docs/bootstrap-native.md)。后端表示限于不透明测试票据及显式标签 Option，不冻结完整语言 ABI。

## 命令与诊断

- `check <file>` 检查整个程序，不执行宿主操作。
- `emit-ir <file>` 输出检查后的实验性文本 IR，可见解析后的调用、局部编号、移动 / 复制及不可达臂。该文本用于审阅，尚非可独立加载的稳定字节码格式。
- `emit-c <file> --bind ...` 完成前端检查并输出完整 C11 翻译单元，支持 `--entry`。
- `build <file> -o <executable> --bind ...` 调用 C11 工具链，支持 `--entry`、`--cc` 和重复 `--cc-arg`。Windows 默认 gcc，其他平台默认 cc，亦可设置 CC 环境变量。
- `emit-coq <file> --bind ...` 在 Rust 所有权检查之前导出受限 P1 栈指令，供 Coq 独立判定。它允许导出错误资源程序，成功生成文件不表示接受源码；超出投影范围会给出 `E0002`。
- `run <file>` 检查后解释执行，支持 `--entry`、重复的 `--bind`、`--choices` 和 `--fuel`。所有 extern 声明均须提供显式且签名匹配的宿主绑定。
- 退出码 0 表示成功，1 表示无效源码，2 表示 M0 未实现的特性或命令行 / I/O 错误，3 表示宿主配置或执行失败，4 表示 C 工具链或产物发布失败（E5001）。源码和运行诊断包含文件、行、列及错误码。

能力 / 类型名称和外部函数名均由源码决定。签发、核销与单位操作由命令显式绑定；宿主签名真实性、解释器及前端实现均在当前可信基内。测试和运行账本断言不等于 Coq 证明。

## 与 Coq 对照

```sh
python formal/verify_bootstrap.py
```

该命令验证旧 P1 的 17 份源码投影与 18 项范围边界，并默认执行新增 [R06 直接拥有调用](../docs/bootstrap-call-proofs.md)的七项源码裁决 / 十一项范围边界，并机检生成目标的类型化 / 拒绝定理。普通 M0 运行不依赖 Coq；对照脚本需要 Python 和 Coq。投影目前限制为同一种单能力资源、可选签发及 void 返回的源码调用，范围更小于 M0。旧 Rust 投影器尚未证明翻译保持性；新增直接调用层在 Coq 内已有逐能力 P1 模拟，仍不验证 Rust 导出器或 C11 后端。

## 代码入口

| 文件 | 职责 |
| --- | --- |
| [syntax.rs](src/syntax.rs) | 带位置的 token、源码结构和解析器 |
| [resolve.rs](src/resolve.rs) | 类型 / 能力类别、词法局部、函数调用解析与调用图检查 |
| [ownership.rs](src/ownership.rs) | 公开字段 / 可选路径、规范归宿与逐资源叶调用摘要 |
| [coq_calls.rs](src/coq_calls.rs) | R06 直接拥有源码函数、签名及无环调用环境导出；不调用 Rust 所有权裁决 |
| [value_info.rs](src/value_info.rs) | 按需字段状态、部分移动、构造 / 可选载荷与逐字段汇合 |
| [check.rs](src/check.rs) | 全部普通类型、可达移动 / 清理、分支汇合和公开输入履约 |
| [ir.rs](src/ir.rs) | 已检查程序与可审阅 IR；emit_ir 返回 Result，保留工具失败诊断 |
| [records.rs](src/records.rs) | 透明别名、共享规范形状、子对象与字段路径 |
| [layout.rs](src/layout.rs) | 宿主布局及 checked size / align / offset |
| [c11_types.rs](src/c11_types.rs) | C 存储类型、零存储擦除与布局复核 |
| [compiler_stack.rs](src/compiler_stack.rs) | 有界递归编译阶段的独立工作栈 |
| [coq.rs](src/coq.rs) | 独立于 Rust 所有权裁决的受限 P1 目标投影 |
| [runtime.rs](src/runtime.rs) | 显式任务 / 调用帧解释器、宿主绑定和资源账本 |
| [scalar.rs](src/scalar.rs) | 标量类型、整数定义域和解释器运算 |
| [native_scalar.c](src/native_scalar.c) | 在执行危险运算前检查边界的 C11 整数操作 |
| [c11.rs](src/c11.rs) | 带类型的直接 C11 生成、标签与载荷分支、单位擦除 |
| [native_runtime.c](src/native_runtime.c) | 原生测试宿主票据、账本与 JSON 输出 |
| [native.rs](src/native.rs) | 外部工具链调用、临时产物及发布 |
| [main.rs](src/main.rs) | 命令行与诊断 |
| [m0.rs](tests/m0.rs) | 源码正反例、全选择轨迹、账本和 CLI 验收 |
| [coq_projection.rs](tests/coq_projection.rs) | 投影命令、未过滤的错误程序与范围边界 |
| [native.rs](tests/native.rs) | 真实 C11 编译与执行、解释器对照、独立产物及失败路径 |

标量验收见 [scalars.rs](tests/scalars.rs)，覆盖解释器和原生的整数边界、除零、MIN / -1、短路效果与条件资源核销反例。u8 和带检查的 as 另有[标签布局样例](examples/byte_tags.cappu)。可构建 [scalar_checks.cappu](examples/scalar_checks.cappu)，无需宿主绑定；返回 JSON 的 value 为 true。控制流及资源循环见 [control_flow.rs](tests/control_flow.rs)；拥有 / 可选参数保持已实现，见 [owned_calls.rs](tests/owned_calls.rs)；闭合结构与真实子对象布局已接入，见 [records.rs](tests/records.rs)；带资源字段的部分移动、剩余字段清理及 M1 综合轨迹见 [partial_records.rs](tests/partial_records.rs)。聚合输入归宿与嵌套核销已实现，见 [摘要子集](../docs/bootstrap-ownership.md)；逐能力跃迁与 [12 项专项验收](tests/partial_capabilities.rs)已接通。运行 JSON 新增 capabilities_consumed 记录按身份 / 能力的实际核销事件，consumed 仅表示初始能力已全部核销的身份；Rust API 的 Outcome 增加同名字段。Rust API 的 Value::Record 字段现为 Option<Value>，None 表示内部已移动槽；正常返回的记录必须全部初始化，JSON 形状保持普通字段对象。

不可达路径的普通类型检查及运行期隔离见 [unreachable_types.rs](tests/unreachable_types.rs)；全函数类型检查先于可达所有权检查，不跳过错误返回或无上下文 None。

R07 的[16 项共享引用验收](tests/shared_references.rs)实际编译并执行标量 / 结构 / 资源借用、真实子对象及深调用转发；覆盖重叠移动拒绝、部分移动、引用逃逸和燃料诊断。另有[16 项独占引用验收](tests/exclusive_references.rs)接通可变参数、真实字段写入与父引用恢复。[18 项局部引用验收](tests/local_references.rs)另覆盖命名 / 复制 / 移动、来源与最后使用、分支及循环回边。当前不开放可重新赋值的引用绑定、聚合 / 一般返回引用和动态借用存储转移；[18 项存储验收](tests/borrowed_storage.rs)已接通固定双向摘要和 replace。[17 项引用返回验收](tests/returned_references.rs)已接通公开固定来源和执行守卫。这些边界与零存储引用均报告 E0002。

R08 [普通泛型函数](../docs/bootstrap-generics.md)已接通推断 / 显式实参、定义期不透明约束及具体实例；[21 项专项](tests/generic_functions.rs)实际核对原生 / 解释器身份、布局、缓存、限额和燃料。[透明结构模板](../docs/bootstrap-generic-records.md)已接通，[名义数据类](../docs/bootstrap-nominal-data.md)已接通，真实析构和含引用实参待做，两份 Coq profile 明确报告范围不支持。

[17 项结构模板验收](tests/generic_records.rs)覆盖定义期字段约束、完整实例、同形别名、嵌套 / 内嵌字段、原身份、phantom / 零存储和有限共享图；正例实际构建 / 执行 C11 并与 VM 对照。泛型类型位置写 Cell<T>，构造暂显式写 Cell::<T> {...}。

[15 项名义数据类验收](tests/nominal_data.rs)覆盖默认移动、独立类型身份、泛型 / phantom 参数、真实字段 / 子对象、线性路由、固定 affine 交换、深度及零存储。普通成员可跨模块按字段可见性访问。方法、一般不变量、继承及对象级能力仍待接通。空非泛型 class 的旧宿主票据接口继续隔离，不代表普通数据对象或最终空类 ABI。

[析构入口检查](../docs/bootstrap-destruction.md#入口检查的当前实现)已接通声明、条件类型约束、字段可丢弃性及非 Copy 部分移动限制，[9 项专项](tests/destructor_contracts.rs)包含未使用 / 死路径本体、空值反例、类型见证及名称遮蔽。解释器和 C11 已执行析构本体、逆序清理及 Trap 轨迹。命令行测试观察者可用 --bind observe=observe，事件写到 stderr。

[单元素堆所有权](../docs/bootstrap-owned.md)已支持实际分配、装入、整值取出、自动清理与受控失败。先用 heap_reserve::<T>() 得到 Option<HeapSlot<T>>，再用 heap_init(slot, value) 得到 Owned<T>。可用 owned_into_inner(owner) 取出原值，或用 owned_borrow(&owner) 与 owned_borrow_mut(&mut owner) 重借用载荷。解释器及生成的程序接受 --heap-budget N 与 --trace-heap yes，默认不注入分配失败。公开 try_own / Result 接口待接通。

[裸 union 子集](../docs/bootstrap-union.md)接通重叠布局、活跃成员、移动与重建、重叠借用及泛型类型。原生采用不含标签的 C union。项目中的有限标签不变量已支持构造、直接分支和整值替换。已接通活跃成员的清理。已接通拥有值的固定条件归宿及公开具名按值匹配。[标准库变体](../stdlib/README.md)可经普通依赖导入，借用匹配待接通。[线性分配往返](examples/linear_try_own.cappu)[双模块样例](examples/tagged_result/cappu.toml) · [清理样例](examples/tagged_cleanup/cappu.toml)

`check`、`emit-ir`、`run`、`emit-c` 与 `build` 可接收项目清单 `cappu.toml`。根包 `main` 模块提供运行入口。项目支持明确导入、公开顶层声明和封闭文件身份。类字段支持 `pub`、`pub read` 和显式或默认的 `priv`。接收者能力门控和受信原语仍待实现。[项目示例与范围](../docs/bootstrap-module-authority.md#已接通的项目入口)

[R10 连续向量](../docs/bootstrap-vector.md)支持可丢弃元素的创建、可失败插入、弹出、长度和受检复制。真实扩容先申请再移交初始化前缀，失败保留旧分配并退还原值。[固定样例](examples/vector_storage.cappu)覆盖循环增长和索引。

为文件程序提供 `--input path` 和 `--output path`，在程序中通过字节向量传输数据。输出独占创建，读取失败保留目标缓冲。[Stage 0 文件接口](../docs/bootstrap-vector.md#stage-0-文件字节接口)
