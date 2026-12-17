# F0 引用程序进入 Prepared / Checked 的接入设计（A4c-R → B9）

状态：**设计草案**，Codex 离线期间由 Claude 起草，待 Codex 复审。R1（密封见证与所指位置存储）、R2（引用程序的 Checked）与 R3（计划、清理与 C11 执行）均已接入。
本文不新增语言裁决，
语义沿用 [D018 / D019](../design-discussions.md#d018)、[Stage 0 引用子集](../bootstrap/references.md)
及 [F0 引用实现与参考先验](f0-references.md)。

## 现状与目标

当前 F0 有两条互不相连的路径：

- 资源路径：`bind::Types` → `resource_typed::check` → `resource_storage::prepare` → `resource_contracts` →
  `resource_moves` → `resource_flow::Checked` → `resource_plan` / `resource_cleanup` → C11。
  `resource_storage::build` 遇到引用类型即以 `typed::reference_boundary` 报 6/10（不支持）。
- 引用路径：`resource_typed::check_reference_types` → `reference_paths::Paths`（持有 `BodyTypes`）→
  `reference_calls::accesses`（实参冲突、可达写入、独占引用移动）。产物只供验收器读取，不能进入 Prepared。

目标是让引用程序在**访问检查与资源检查都通过**后得到 Checked，并在同一 Checked 上生成 C11，
用 [C5100–C5113](../../compiler/fixtures/references/execution.json) 做 B9 差分。视图（C5114–C5127）依赖 F0 切片支持，归 B10。

## 守门：密封的访问见证

1. `reference_calls` 新增 `seal(paths: Paths) -> Result<Sealed, Diagnostic>`：在**自己持有**的 Paths 上运行 `accesses`，
   把 Paths 与 Accesses 一起封入 `Sealed`。Accesses 不能单独构造，也不能与别的 Paths 拼接。
2. `reference_paths` 提供仅供 `Sealed` 使用的拆分接口，交出 `BodyTypes` 与路径表。路径表随 Sealed 进入 Prepared，
   不复制、不重新推导。
3. `resource_storage` 新增 `prepare_references(sealed: Sealed)`。普通 `prepare` 不变，仍拒绝引用类型，
   保证现有资源路径的输入与诊断不受影响。
4. `resource_contracts` 新增对应工厂，按 `check_reference_types` → `paths::resolve` → `seal` → `prepare_references` 的顺序组装。
   任一步失败都原样返回该步的阶段与代码。访问检查先于资源检查，两者都通过才得到 Contracts。

Checked 的含义随之扩展为“资源检查通过，且若含引用则访问检查也通过”。消费者用 `Checked` 上的查询区分两类程序，
不能把只有 Paths 或 Accesses 的结果当成 Checked。

## Prepared：描述符与所指位置

- **描述符**（引用类型的参数、局部和临时值）按普通 Copy 值登记存储：共享引用可复制，
  独占引用的移动已由 `accesses`（代码 13）检查，资源阶段不再为其建立状态单元。
- 新增 Place 种类 6，表示**经描述符到达的所指位置**：`root` 是描述符所在的 Place，`path` 是所指对象内的真实字段路径。
  解引用（节点 16）与经引用的投影都落在种类 6 上。种类 6 的路径按现有规则驻留，同一描述符、同一路径得到同一 Place。
- 显式借用实参（节点 17 / 18）的值是描述符临时值，它的来源是被借用的现有 Place，不新建所指存储。
- `expression()` 的子节点遍历补上节点 16、17、18，否则这些节点会在“全部访问”检查中报 6/9。
- 不同描述符的所指位置不能推断为互不相交，这一点与 `reference_paths::Place` 的注释一致。
  相交裁决只来自 `accesses` 的借用表。

## Contracts 与 Moves

- 引用参数不携带线性义务，也不转移能力：被调者只借用所指对象，契约表对引用参数既不签发也不核销。
- 所指位置（种类 6）在函数入口即为完全初始化，不记初始化效果，因而不会被本函数清理。
  经共享引用移出非 Copy 值报 E3005（phase 9 / code 14，单独运行移动分析时为 phase 8 / code 14）；
  经独占引用移出需要借用存储摘要与恢复，同 Stage 0 报不支持（code 10）。
- 读取描述符本身不移动它：独占描述符的移动与隐式重借用已由 `accesses` 裁决。
- 所指类型含 union 时暂报不支持（phase 8 / code 10），所指位置尚无自己的成员事实。
- 对拥有位置的借用（节点 17 / 18）是一次**读取整体**：被借用的 Place 在所有路径上必须完全初始化（状态 2）。
  部分移动后再借用整体按 E3001 拒绝，对应 C5113。
- 借用不改变被借用位置的状态，调用结束后原位置仍完全初始化。

## Checked：写入与能力流

- `accesses` 的可达写入表是经引用写入的唯一来源。写入目标是 Copy 类型时，按 D019 原地更新：
  宿主的原身份与线性义务不变，对应 C5102、C5105。
- 目标为非 Copy 类型时，带线性义务的目标报 E3002（phase 9 / code 2，C5112）；
  其余非 Copy 目标暂报不支持（phase 9 / code 10）。
- 线性宿主被独占借用期间，其能力账本保持不变，调用前后核销次数一致。

## 计划、清理与 C11

- 描述符没有清理项，所指对象由其拥有者清理，借用实参不产生在途（Inflight）位置。
- 计划与旧类型化 IR 共用节点编号（那里节点 16 是内建目标），因此 `evaluation_input` 在边界处翻译：
  解引用改为描述符的空路径投影，借用实参改为一元运算 4（共享）/ 5（独占），其操作数只指明存储、不求值。
  计划的 Place 新增种类 4 / 5，分别为参数 / 局部描述符的所指位置。
- C11 把引用类型声明为指向所指类型的 `typedef`，值槽按类型存放指针；借用实参写入 `&place`，
  所指位置写为 `(*p)` 加字段路径。局部存放在帧槽中，地址在调用期间稳定。
- 描述符没有在途（Inflight）位置，`with_inflight` 跳过引用类型。
- 陷入（C5110）沿用现有的陷入出口，在被调者写入之后发生，调用方不执行后续清理。

## 分片与验收

| 片 | 内容 | 验收 |
| --- | --- | --- |
| R1（已接入） | Sealed 见证、`prepare_references`、Place 种类 6 与节点 16–18 的存储 | [存储专项](../../compiler/verify_reference_prepared.py)：C5100–C5113 及 C5171–C5172 的所指位置、借用与写入计数，普通 `prepare` 仍拒绝 |
| R2（已接入） | `resource_contracts::analyze_references`；Moves / Flow 接入所指位置、借用前的整体初始化检查、E3001 / E3002 / E3005 | [Checked 专项](../../compiler/verify_reference_checked.py)：C5100–C5113 与 C5171–C5175 正常用例得到 Checked，拒绝用例的诊断与源码位置均与 Stage 0 一致 |
| R3（已接入） | `resource_cleanup::analyze_references`；计划、清理与 C11 指针降级 | [执行专项](../../compiler/verify_reference_native.py)：C5100–C5110 由 F0 生成 C、以 `-Wall -Wextra -Werror` 编译并在空 PATH 下执行，返回值、事件、账本及陷入位置与先验一致；C5111–C5113 在检查阶段拒绝且不产出 C；C5100 / C5105 另核对 VM 与本机发射器产出相同的 C |

R1 的 [夹具](../../compiler/fixtures/references/prepared.json) 复用执行先验的源码，计数按源码手算后写入。
C5171 为局部描述符的所指位置，C5172 核对 `p.x` 与 `(*p).x` 驻留为同一位置。
R1 的 Prepared 只是存储；R2 的 [夹具](../../compiler/fixtures/references/checked.json) 新增
经共享 / 独占引用移出线性字段（C5173 / C5175）及整体移动后借用（C5174）。R2 的 Checked 尚未进入计划、清理与 C11。

每片都保持资源路径现有夹具不变。资源发射器的默认入口已改为 `resource_cleanup::analyze_references`，切换后资源路径全部专项不变。Stage 0 参考专项仍标记 `f0_references_verified=false`，F0 引用执行的结论以执行专项为准。
局部借用与最后使用见 [F0 引用](f0-references.md#局部借用与最后使用)，直接引用返回与标量逐叶记录结果见[同文](f0-references.md#直接引用返回)；视图（C5114–C5127）、切片叶与 `split_at_mut`、嵌套叶及非 Copy 所指写入仍未接通。

## 待 Codex 复审的问题

1. Sealed 放在 `reference_calls` 还是新模块中。前者改动小，后者更明确地把它与只读验收接口分开。
2. 描述符是否需要独立的 Place 种类，而不是复用临时值种类 3 再加类型标记。
3. 借用实参读取整体的初始化检查放在 Moves 还是由 `accesses` 预先完成。R2 暂放在 Moves，复用现有逐路径状态，诊断位置取借用表达式。
4. 非 Copy、非线性所指目标的整体写入，是等 Stage 0 先验补齐后再接，还是在 R2 中直接按 Stage 0 行为实现。
