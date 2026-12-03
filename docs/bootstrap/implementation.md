# Bootstrap 实现概览

本文记录 Rust stage 0 的源码组织、各子集的专项验收与当前接通范围。构建、运行和命令说明见 [bootstrap 说明](../../bootstrap/README.md)。

## 代码入口

| 文件 | 职责 |
| --- | --- |
| [syntax.rs](../../bootstrap/src/syntax.rs) | 带位置的 token、源码结构和解析器 |
| [resolve.rs](../../bootstrap/src/resolve.rs) | 类型 / 能力类别、词法局部、函数调用解析与调用图检查 |
| [ownership.rs](../../bootstrap/src/ownership.rs) | 公开字段 / 可选路径、规范归宿与逐资源叶调用摘要 |
| [coq_calls.rs](../../bootstrap/src/coq_calls.rs) | R06 直接拥有源码函数、签名及无环调用环境导出；不调用 Rust 所有权裁决 |
| [value_info.rs](../../bootstrap/src/value_info.rs) | 按需字段状态、部分移动、构造 / 可选载荷与逐字段汇合 |
| [check.rs](../../bootstrap/src/check.rs) | 全部普通类型、可达移动 / 清理、分支汇合和公开输入履约 |
| [ir.rs](../../bootstrap/src/ir.rs) | 已检查程序与可审阅 IR；emit_ir 返回 Result，保留工具失败诊断 |
| [records.rs](../../bootstrap/src/records.rs) | 透明别名、共享规范形状、子对象与字段路径 |
| [layout.rs](../../bootstrap/src/layout.rs) | 宿主布局及 checked size / align / offset |
| [c11_types.rs](../../bootstrap/src/c11_types.rs) | C 存储类型、零存储擦除与布局复核 |
| [compiler_stack.rs](../../bootstrap/src/compiler_stack.rs) | 有界递归编译阶段的独立工作栈 |
| [coq.rs](../../bootstrap/src/coq.rs) | 独立于 Rust 所有权裁决的受限 P1 目标投影 |
| [runtime.rs](../../bootstrap/src/runtime.rs) | 显式任务 / 调用帧解释器、宿主绑定和资源账本 |
| [scalar.rs](../../bootstrap/src/scalar.rs) | 标量类型、整数定义域和解释器运算 |
| [native_scalar.c](../../bootstrap/src/native_scalar.c) | 在执行危险运算前检查边界的 C11 整数操作 |
| [c11.rs](../../bootstrap/src/c11.rs) | 带类型的直接 C11 生成、标签与载荷分支、单位擦除 |
| [native_runtime.c](../../bootstrap/src/native_runtime.c) | 原生测试宿主票据、账本与 JSON 输出 |
| [native.rs](../../bootstrap/src/native.rs) | 外部工具链调用、临时产物及发布 |
| [main.rs](../../bootstrap/src/main.rs) | 命令行与诊断 |
| [m0.rs](../../bootstrap/tests/m0.rs) | 源码正反例、全选择轨迹、账本和 CLI 验收 |
| [coq_projection.rs](../../bootstrap/tests/coq_projection.rs) | 投影命令、未过滤的错误程序与范围边界 |
| [native.rs](../../bootstrap/tests/native.rs) | 真实 C11 编译与执行、解释器对照、独立产物及失败路径 |

## 专项验收与已接通范围

标量验收见 [scalars.rs](../../bootstrap/tests/scalars.rs)，覆盖解释器和原生的整数边界、除零、MIN / -1、短路效果与条件资源核销反例。u8 和带检查的 as 另有[标签布局样例](../../bootstrap/examples/byte_tags.cappu)。可构建 [scalar_checks.cappu](../../bootstrap/examples/scalar_checks.cappu)，无需宿主绑定；返回 JSON 的 value 为 true。控制流及资源循环见 [control_flow.rs](../../bootstrap/tests/control_flow.rs)；拥有 / 可选参数保持已实现，见 [owned_calls.rs](../../bootstrap/tests/owned_calls.rs)；闭合结构与真实子对象布局已接入，见 [records.rs](../../bootstrap/tests/records.rs)；带资源字段的部分移动、剩余字段清理及 M1 综合轨迹见 [partial_records.rs](../../bootstrap/tests/partial_records.rs)。聚合输入归宿与嵌套核销已实现，见 [摘要子集](ownership.md)；逐能力跃迁与 [12 项专项验收](../../bootstrap/tests/partial_capabilities.rs)已接通。运行 JSON 新增 capabilities_consumed 记录按身份 / 能力的实际核销事件，consumed 仅表示初始能力已全部核销的身份；Rust API 的 Outcome 增加同名字段。Rust API 的 Value::Record 字段现为 Option<Value>，None 表示内部已移动槽；正常返回的记录必须全部初始化，JSON 形状保持普通字段对象。

不可达路径的普通类型检查及运行期隔离见 [unreachable_types.rs](../../bootstrap/tests/unreachable_types.rs)；全函数类型检查先于可达所有权检查，不跳过错误返回或无上下文 None。

R07 的[16 项共享引用验收](../../bootstrap/tests/shared_references.rs)实际编译并执行标量 / 结构 / 资源借用、真实子对象及深调用转发；覆盖重叠移动拒绝、部分移动、引用逃逸和燃料诊断。另有[16 项独占引用验收](../../bootstrap/tests/exclusive_references.rs)接通可变参数、真实字段写入与父引用恢复。[18 项局部引用验收](../../bootstrap/tests/local_references.rs)另覆盖命名 / 复制 / 移动、来源与最后使用、分支及循环回边。当前不开放可重新赋值的引用绑定、聚合 / 一般返回引用和动态借用存储转移；[18 项存储验收](../../bootstrap/tests/borrowed_storage.rs)已接通固定双向摘要和 replace。[17 项引用返回验收](../../bootstrap/tests/returned_references.rs)已接通公开固定来源和执行守卫。这些边界与零存储引用均报告 E0002。

R08 [普通泛型函数](generics.md)已接通推断 / 显式实参、定义期不透明约束及具体实例；[21 项专项](../../bootstrap/tests/generic_functions.rs)实际核对原生 / 解释器身份、布局、缓存、限额和燃料。[透明结构模板](generic-records.md)已接通，[名义数据类](nominal-data.md)已接通，真实析构和含引用实参待做，两份 Coq profile 明确报告范围不支持。

[17 项结构模板验收](../../bootstrap/tests/generic_records.rs)覆盖定义期字段约束、完整实例、同形别名、嵌套 / 内嵌字段、原身份、phantom / 零存储和有限共享图；正例实际构建 / 执行 C11 并与 VM 对照。泛型类型位置写 Cell<T>，构造暂显式写 Cell::<T> {...}。

[15 项名义数据类验收](../../bootstrap/tests/nominal_data.rs)覆盖默认移动、独立类型身份、泛型 / phantom 参数、真实字段 / 子对象、线性路由、固定 affine 交换、深度及零存储。普通成员可跨模块按字段可见性访问。方法、一般不变量、继承及对象级能力仍待接通。空非泛型 class 的旧宿主票据接口继续隔离，不代表普通数据对象或最终空类 ABI。

[析构入口检查](destruction.md#入口检查的当前实现)已接通声明、条件类型约束、字段可丢弃性及非 Copy 部分移动限制，[9 项专项](../../bootstrap/tests/destructor_contracts.rs)包含未使用 / 死路径本体、空值反例、类型见证及名称遮蔽。解释器和 C11 已执行析构本体、逆序清理及 Trap 轨迹。命令行测试观察者可用 --bind observe=observe，事件写到 stderr。

[单元素堆所有权](owned.md)已支持实际分配、装入、整值取出、自动清理与受控失败。先用 heap_reserve::<T>() 得到 Option<HeapSlot<T>>，再用 heap_init(slot, value) 得到 Owned<T>。可用 owned_into_inner(owner) 取出原值，或用 owned_borrow(&owner) 与 owned_borrow_mut(&mut owner) 重借用载荷。解释器及生成的程序接受 --heap-budget N 与 --trace-heap yes，默认不注入分配失败。公开 try_own / Result 接口待接通。

[裸 union 子集](union.md)接通重叠布局、活跃成员、移动与重建、重叠借用及泛型类型。原生采用不含标签的 C union。项目中的有限标签不变量已支持构造、直接分支和整值替换。已接通活跃成员的清理。已接通拥有值的固定条件归宿及公开具名按值匹配。[标准库变体](../../stdlib/README.md)可经普通依赖导入，[借用匹配](union.md#借用匹配)已在两端接通。[线性分配往返](../../bootstrap/examples/linear_try_own.cappu)[双模块样例](../../bootstrap/examples/tagged_result/cappu.toml) · [清理样例](../../bootstrap/examples/tagged_cleanup/cappu.toml)

`check`、`emit-ir`、`run`、`emit-c` 与 `build` 可接收项目清单 `cappu.toml`。根包 `main` 模块提供运行入口。项目支持明确导入、公开顶层声明和封闭文件身份。类字段支持 `pub`、`pub read` 和显式或默认的 `priv`。接收者能力门控和受信原语仍待实现。[项目示例与范围](module-authority.md#已接通的项目入口)

[R10 连续向量](vector.md)支持可丢弃元素的创建、可失败插入、弹出、长度和受检复制。真实扩容先申请再移交初始化前缀，失败保留旧分配并退还原值。[固定样例](../../bootstrap/examples/vector_storage.cappu)覆盖循环增长和索引。

为文件程序提供 `--input path` 和 `--output path`，在程序中通过字节向量传输数据。输出独占创建，读取失败保留目标缓冲。[Stage 0 文件接口](vector.md#stage-0-文件字节接口)
