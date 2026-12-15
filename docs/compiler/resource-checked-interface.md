# A4b Checked 与清理消费者接口

状态：单文件静态检查后 owner 的只读接口、共用求值计划及查询消费者；当前支持范围的清理 IR / 用户资源 C11 见 [清理与执行](f0-cleanup-ir.md)，在途操作数的中途返回由其 B34 执行。生产者为 [resource_flow.cappu](../../compiler/src/resource_flow.cappu)，职责沿 [workplan](../workplan.md)：Codex 提供静态前端与本接口，Claude 实现清理 / 执行并复审消费约定。上游阶段和验收历史见 [A4b 说明](f0-resource-cleanup.md)。本文不新增语言规则。

## 在途操作数与中途返回：待交付边界

较早实参或构造字段的 Value 已求值、但外层调用或对象尚未接收时，仍须有可检查的拥有位置。普通输入仍在非 Copy 值在途且臂内可能 return 的操作数 match 处报 10/10；下述在途输入交付了在途值的初始化 / 移动、原身份与逐能力状态，以及它与实际词法 / 求值帧的关系，计划据此对有在途记录的值解除守门。返回清理必须交错处理内层臂局部、内层在途值、外层臂局部与外层在途值，不能把全部临时值和全部局部分组；部分构造不调用完整对象的析构器，未求值的较晚实参不产生义务，Trap 后不继续清理。

[C4700–C4716](../../compiler/fixtures/variants/inflight-values.json)冻结正常移交、嵌套 return、非声明顺序的部分构造、短路与较晚线性实参、四个 Trap 位置及两个静态边界的独立先验。部分子构造逐层按实际初始化逆序退出，构造作为较晚实参时先于外层早期实参清理；return 边上的臂局部析构 Trap 不交付函数结果，也不继续清理在途值。局部读取移入在途位置后按求值位置退出，不能仍按旧局部的声明顺序清理。[参考专项](../../compiler/verify_inflight_values.py)实际运行 Stage 0 解释器和空 PATH 本机程序，并接入 resource-flow 的 Full 子套件；报告始终为 `reference-only` / `f0_inflight_verified=false`，不证明上述 F0 接口或清理已完成。后续生产交接须另核对同一 Checked 的真实位置及状态，不能以这些参考执行替代。C4712 的 E0002 是当前 Stage 0 范围边界；将来 F0 接通该形状时应验收轨迹 `[2]`、返回值 7，不能沿用 E0002 作为执行预期。

```powershell
python -m compiler.verify_inflight_values --cappu <Stage0> --output <隔离目录>
```

### 显式准备在途位置

`resource_storage::with_inflight(Prepared)` 消耗并返回同一输入 owner，为可正常完成的非 Copy 调用实参和构造字段准备位置。默认 `prepare` / `analyze` 不启用此模式。`inflight_count/inflight/inflight_for_value` 返回 Value、消费者 Value、源码求值序号、构造的真实字段、目标 Place 与词法 Scope；序号保留 Copy 实参 / 字段占据的位置，不按字段声明顺序重排，也不承诺表中不同消费者的记录就是动态执行顺序。

完整临时值复用其自身 kind=3 根位置；参数、局部和投影读取使用独立的新根位置，原 Value.place 继续表示读取来源。位置关联表达式的实际词法 Scope，因此读取外层局部的 arm 实参仍归 arm 的求值帧。再次启用保持位置与记录数量不变。表中包含尚未做可达性 / 移动检查的静态位置，不能把存在一条记录视作已初始化或已转移。

单独的 Prepared 位置不发布 Moves / Checked 见证。存在在途记录时，直接逐路径 `check` 显式报 phase=8 / code=10，位置为首个记录的 Value.origin；没有记录的 Copy 输入继续使用既有路径。只有下述显式 owner 工厂才将位置、初始化 / 移动和身份 / 能力检查封装在一起，不能直接以新位置替代旧来源。

[C4720–C4728](../../compiler/fixtures/variants/inflight-storage.json)冻结临时值复用、参数 / 局部 / 字段读取、非声明顺序构造、重复来源尚未证明、arm 作用域、Copy 零位置及含 return 的 match 实参。[位置专项](../../compiler/verify_inflight_storage.py)在解释器及空 PATH 本机查询中核对位置、反查、幂等和阶段拒绝，并接入 resource-flow 子套件。报告范围为 `prepared-positions-only`，不宣称初始化 / 移动或用户资源执行已接通。

### 在途位置的逐路径状态查询

`resource_path_state::check_inflight(&Prepared)` 仅接受显式启用的位置模式，计算普通初始化 / 移动与活跃成员状态，返回仅对该输入有效的查询数据 `Data`。Data 本身不持有 Prepared owner，不创建 Moves / Checked，也不能代替这些 owner 的工厂。直接 `check` 对有在途记录的输入继续报 8/10。

较早非 Copy 值完成时，读取来源被移出，独立在途目标初始化；完整临时根则保持已初始化。只有实际完成的外层调用 / 构造才移出这些目标。调用 / 构造未完成时，其较早实参 / 字段保留在中途 return 的 Boundary 快照里，尚未求值的字段和未完成的完整对象不被标为初始化。Value 的效果记录发布来源移出与目标初始化；消费者 Value 的效果记录发布在途目标移出。match 结果仍在既有 B14 处初始化，不伪造额外的 Value 初始化事件。

独立目标也保留完整的活跃成员事实，并参与分支恢复与循环定点快照；不能沿用“读取只产生逻辑缓存”的优化而漏存它们。跨函数位置在另一个函数的 Boundary 中返回无状态（`None`），不能把默认零解释为该函数拥有它。

[C4730–C4743](../../compiler/fixtures/variants/inflight-state.json)与[状态专项](../../compiler/verify_inflight_state.py)核对上述状态和真实 Cell 效果，包括嵌套部分构造、构造作为较晚实参、未执行短路、重复移动 / 移交后读取拒绝及分支 / 循环中的活跃成员事实。专项在 VM / 空 PATH 本机查询中执行，并接入 resource-flow 子套件；报告为 `inflight-path-state-only`。单独查询不是身份 / 逐能力证明或用户资源执行验收；同 owner 的身份 / 能力封装见下节。

### 显式 Checked 交接与计划输入

`resource_contracts::with_inflight(Contracts)` 消耗同一 owner，启用位置并丢弃旧的路径缓存；即使旧缓存已成功，也必须针对新增位置重新计算。缓存由该 owner 内部调用 `check_inflight` 生成，不接受外部 Data。`resource_flow::check_inflight(Contracts, &grants)` 与 `analyze_inflight(Source, bits, &grants)` 使用此路径，再完成既有原身份 / 逐能力检查与 Moves 封装，成功才返回 Checked。普通 `analyze` 仍不主动启用在途模式。

`inflight_mode/count/inflight/inflight_for_value` 经 Contracts → Moves → Checked 只读转发；`Checked.inflight_root` 给同一 owner 中的逻辑 Root。工厂核对目标 Place 与该 Value 的 kind=3 逻辑根及类型一致。读取的原 `Value.place` 仍指来源，不能拿它当作在途归宿。既有能力流把来源的原身份 / 剩余能力转入 Value 根，再由实际消费者接收；可达 return 之前仍有线性义务时拒绝，未执行的较晚实参不产生义务，已消费的来源不恢复。

`evaluation_input::from_checked` 复制位置记录，以及可达 B3 上的非空在途状态：`inflight_return` 给 Boundary 与 live 范围，`inflight_live` 给原记录 ID 和原始状态 flag（1 为部分 / 条件初始化，2 为完全初始化）。只列同一函数中的记录，保留原 ID 和 `Scope + consumer + ordinal`，不将全部临时值集中清理，也不新增父帧推导规则。按函数分组后复制，避免每个 return 扫描全文件的记录。无输入 owner 的 Data 或复制后的 Input 都不能作为 Checked 或 Moves 工厂参数。

这些位置是逻辑状态键，不规定独立 alloca 或额外内存复制；消费者可在创建和移交间没有 return 点时直接移交，但须保持相同的抽象状态与效果。B 的清理 owner 直接读取同一 Checked 的 Cell 状态与 Value 求值 Scope，生成[交错清理链](f0-cleanup-ir.md#c11-生成)（B34）；`inflight_return` 是同一状态的计划侧视图，不另行规定次序。计划对有在途记录的实参 / 字段解除 10/10，没有在途记录的较早非 Copy 操作数仍报 10/10；Copy 投影的拥有者余项继续保持既有范围拒绝（B12 报 11/10），不因没有在途记录而放行。

[C4750–C4767](../../compiler/fixtures/variants/inflight-checked.json)与[Checked 专项](../../compiler/verify_inflight_checked.py)在显式 / 正常源码工厂、VM / 空 PATH 本机查询中对照 Cell / Root、线性叶 / 能力数量、刚性 / 新建来源、返回状态转发、精确拒绝和计划结果（C4760 / C4761 在 B34 后规划成功）；显式工厂先填充旧缓存，以核对启用后重新计算。专项还检查 Data / Input 不能升级 owner，接入 resource-flow 子套件，报告为 `checked-inflight-owner` / `user_execution_verified=false`。

## 创建与身份

`analyze(Source, 64, &grants)` 或 `check(Contracts, &grants)` 成功才产生 `Checked`。它私有持有同一输入的 `Moves` 和能力流数据；失败只返回原 phase / code / Source 位置。`Prepared`、`Contracts`、`Moves` 不能传给要求 `&Checked` 的消费者，外部不能构造其字段或按布尔标志升级阶段。

消费者借用 `&Checked`，所有返回记录和 usize ID 只对这个 owner 有效，不能与另一个文件 / 重建后的 owner 混用。普通 Copy 记录只是观察数据，不携带创建另一个 Checked 的权限。函数、参数、局部、表达式、真实字段与 Cell 的身份不互换。

| 数据 | 只读入口与关联 |
| --- | --- |
| 签名与宿主操作 | `function_count/signature/external`；Primitive 和 Call 查询沿原接口，`Call.primitive` 指向同一 owner 的已验证宿主操作 |
| 普通完整类型 | `type_count/type_info`、`field_count/field`、`capability`；类型记录的能力范围以既有 capability arena 解释 |
| 函数体 | `parameter_count/parameter`、`local_count/local`、`value_count/value/node`、`constructor_count/constructor`、`initializer_count/initializer` |
| 控制流 | `signature.body` → `scope_statements` → `link` → `statement`；`scope_count/scope` 保存词法父子关系，语句种类与分支块沿原 AST |
| 词法归属 | `scope.members` → `member` 得到本块局部的 Place，按源码声明顺序排列；不包含参数或子块局部，不把声明顺序等同于全程序退出次序 |
| 存储 | `place_count/place_info/place_cell`；`place_depth/place_step/same_place` 读取完整真实字段路径和别名关系 |
| 初始化 / 移动 | `cell_count/cell`、`function_cells`、`boundary_count/boundary/anchor`、`state_count/state_at`；每个 Boundary 只存所属函数的 Cell 状态，`boundary_state(boundary, cell)` 接收全局 Cell ID 并检查函数归属 |
| union 成员状态 | `member_root_count/member_root`、`union_count/union_info`、`union_path_count/union_path_at`；`presence_at/selection_at/member_possible` 读取同一 Boundary 的存在性和候选成员 |
| 拥有摘要 | `contract/leaf`、`leaf_count`、`contract_path_count/contract_path`、`discharged_count/discharged`；`conditional_input/conditional_output(leaf)` 区分条件入口 / 输出，`output_may_be_fresh(leaf)` 描述路由的新建分支；`exclusive_inputs` 核对入口互斥路径，`route_count/route_info` 保留完整归宿表；`leaf_routes/leaf_route_id` 按输入叶查询及逐能力许可 |
| 来源 | `source_byte/position`、Value.origin 与原始 Node / Statement 位置；不是从生成代码位置反推 |
| 字节字面量 | `byte_literal(&Checked, start)` 解码已验证的 `b'…'` token，`start` 必须来自同一 owner 的原 Node；Node 仍为 kind 1，类型固定为 u8（ID 3），跨度保留整个原始拼写。普通整数字面量不调用此接口 |

记录和计数入口只读且不改变阶段裁决；表索引遵循各自计数 / Range，不承诺任意越界访问安全。唯一有界逐步入口 `place_step(place, step)` 在 step 超出真实路径长度时返回 None，前提是 Place ID 本身有效。

## 完整归宿表

`route_count/route_info` 在同一 Checked 上返回 Route 记录 `{function, input, output, at}`：function 是函数 ID，input / output 是该函数契约中的全局 Leaf ID，at 是原拥有子句起始 token 的 Source 字节位置。隐式普通单归宿使用原函数名位置。每条路径仍由对应 Leaf 的 `path` 读取，不将 Route 索引当作路径或状态索引。

`leaf_routes(leaf) -> Option<Range>` 为同 owner 的输入叶返回索引范围。Some 的 count 可以为零，表示合法输入没有输出归宿；输出叶或越界 Leaf ID 返回 None，不能混为已核销。范围指向私有 Route ID 索引表，不是原 Route 表，也不是字段 / 状态 arena；逐项调用 `leaf_route_id(index) -> Option<usize>` 后，再用原 `route_info(id)` 读取记录。越界索引（含 usize 最大值）返回 None。

索引按全局 Leaf ID 的顺序分组，组内保持原 Route ID 的相对顺序。构造阶段使用计数 / 前缀范围及一次稳定填充，不重排 Leaf 或 Route 表，不修改 Source 锚点；索引总长度等于 route_count，每个 Route 恰出现一次。索引只保存在私有 Contracts 数据中，沿 Moves / Checked 共享借用转发；从资源计划消费时使用 `&program.checked`。公开 Range / Route 记录不能制造 Checked，也不能把来自另一 owner 的相同整数当作归宿见证。

一个普通输入可按有限标签关系具有多个互斥输出；消费者须枚举完整表，并按实际活跃成员执行转交。`Leaf.destination` 只在恰有一个归宿时为 Some；None 还可能表示多归宿，不能解释成已核销或无转交。一个入口身份出现在多个互斥候选中不增加其运行期实例。当前支持输入和输出各一层有限标签选择；多个条件输入指向同一普通输出时仍须互斥，并保持独立 Origin。缺席的输入没有原身份义务，此时普通输出可由授权来源新建；输入存在时仍须转交该原身份和剩余能力。[原身份变体输出与验收](f0-variants.md#原身份到互斥变体输出的归宿)

`conditional_input(leaf)` 对多成员选择下的入口叶返回 true；非入口或单成员叶为 false。`output_may_be_fresh(leaf)` 由同一 Contracts 经 Moves 转发，在有路由的普通 / 条件输出上表示某些合法入口下可使用新建来源，不表示当前运行时一定缺席或新建。无路由普通输出维持既有 false 查询值，其调用结果另按无条件新建处理。`exclusive_inputs(a,b)` 只接受同 owner 的 Leaf ID，并区分完整入口参数 / 子对象前缀：不同参数、同一成员的两个字段及两个独立内嵌变体不互斥。一个普通输出可承接多个互斥输入候选，消费者保留其不同 Origin；运行时只转交实际存在的成员。Route.at 的 Source 字节位置现有独立查询验收，不能按字符索引读取UTF-8源码。见 [条件输入与验收](f0-variants.md#条件输入的独立身份归宿与核销)。

条件入口依赖成功的路径见证。路径见证失败时先核对宿主授权，再报告原路径错误；失败结果不进入消费侧。没有条件入口的程序继续使用原能力优先的诊断顺序。该约定避免把后续函数的移动错误误报到前面的合法条件入口函数。

## 各类路径不可混读

- `Place.path` 是上游类型投影 arena 的局部片段，并且可能还有 parent 路径。消费者使用 `place_depth` 和 `place_step` 取得从存储根开始的完整真实字段 ID；不直接把该 Range 送给 `path_at`。
- `Slot.path` 属于能力流私有的线性叶路径 arena，使用 `path_count/path_at`。Root / Slot 描述拥有位置，不是 C 字节偏移。
- 契约 Leaf 的路径属于契约 arena，使用 `contract_path_count/contract_path`。
- union 成员状态路径属于独立的成员 arena，使用 `union_path_count/union_path_at`。member_root 的 unions 范围索引 union_info，不是资源 Root.slots；即使两个根编号当前排列相同，也不混读其记录 / Range。

字段提升 `w.x` 和显式 `w.P.x` 可以归一到同一真实路径；两个不同参数的同名字段保持不同 Place。`same_place` 检查真实根及完整路径，不按字段名称或单个 field ID 判等。Origin.kind=2 只标记签发调用站点，同一站点在循环多次运行不产生相同运行期票据。

## 清理边界与操作约定

存储层的 [九种 Boundary](f0-resource-cleanup.md#存储身份词法作用域与清理边界准备) 保留原语句、作用域和 Value / Place。向量按准备遍历追加，不能用其全局正序 / 逆序代替控制流或析构顺序。消费者按实际语句 / 分支 / 回边连接锚点。

| 锚点 | 检查后状态与消费要求 |
| --- | --- |
| 表达式结束（1） | 尚待退出的临时状态；先按表达式实际求值顺序追踪，再处理未转移的残余临时值 |
| 作用域退出（2） | 作用域局部退役前的状态；仅处理实际可达出口，作用域内按声明逆序及各对象剩余字段处理 |
| 返回（3） | 返回结果先移交，状态保留其他残余位置；随后处理临时、退出作用域及参数，不能清理已经转出的返回载荷 |
| 覆盖旧目标（4） | RHS 已求值，旧目的值尚未退役；读取旧目标的部分 / 完整状态，不提前清理 RHS 或仍未覆盖的旧目标 |
| 存入（5） | 新目标已经初始化；与覆盖锚点属于同一真实目的位置，运行期初始化标志由执行侧更新 |
| 分支 / 循环（6–9） | 合流与回边后的静态近似；执行侧仍按实际前驱 / 迭代维护标志，不把状态近似当作运行期事实 |

Cell 状态 0 表示任何前驱上都没有初始化部分；2 表示所有前驱上完整初始化；1 表示条件或部分。1 不能无条件清理整个对象，也不能全部跳过。对已拆分 Cell 结合直接 children 和运行期标志处理；直接 children 保持真实字段声明顺序，清理时须在每层逆序处理，不能将整个 arena 的逆序视为对象清理顺序。未投影的子树保持稀疏原子，不展开巨大的 Copy DAG。`reachable=false` 的候选保留供源码查询，不生成正常清理动作。

`function_cells(f)` 返回该函数的连续全局 Cell 范围，包含参数、局部、临时和已拆分子 Cell。不同函数的范围互不重叠，空函数可有零宽范围。分组不会改变 Place / 字段身份或兄弟顺序；Cell ID 只在当前 owner 内有效，不保证与旧版本或另一 owner 数值相同。extern 的参数仍有 Cell，但没有正常清理边界。

设锚点所属函数的范围为 `cells`，其快照为 `snapshot`；`snapshot.states.count == cells.count`，全局 Cell `c` 的状态位于 `snapshot.states.start + c - cells.start`，前提是 `c` 在该范围内。优先使用 `boundary_state(boundary, c)`：合法归属返回 Some(0 / 1 / 2)，其他函数的 Cell、越界 Cell 或不存在的 Boundary 返回 None；这与合法但不可达的边界不同，后者仍返回状态并由 `reachable` 区分。原始 `state_at` 只接收状态 arena 索引，不能直接加全局 Cell ID。

状态总量为各函数的 `Cell 数 × Boundary 数` 之和，仍保留 1,048,576 单元的显式实现上限；超限报告 phase 8 / code 10，不截断。分支快照、恢复、合并、临时退役和后代状态更新也限制到当前函数。这个表示避免保存其他函数的状态，不构成整个检查器时间复杂度的保证。

返回锚点 3 的 `value` 指向返回表达式 Value，锚点的 `place` 为 None。应通过该 Value 查询同 owner 的来源 Place；构造或调用结果可能没有 Place，不能因此忽略返回转交。先转交结果，再清理残余临时、作用域局部和参数。锚点本身仍非可执行清理；下面的共用求值计划将锚点绑定到明确的步骤位置。

共享变体路径模块也按所属函数保存存在性、union 选择与成员候选。Root / Union / 成员 ID 及路径范围保持原身份和次序；私有索引将这些全局 ID 映射到各函数的紧凑额外状态行，不通过改写类型、字段或来源来缩小状态。`extra_state_count` 返回已发布额外状态的总单元数，`function_extra_width(f)` 返回该函数每个边界的额外宽度。没有 union 的程序额外宽度为零；在含 union 的程序中，存在性仍覆盖本函数的 Cell，包括普通字段。

`presence_at`、`selection_at`、`member_possible` 继续接收各自的全局 Cell / Union / 成员索引，但只读取该 Boundary 所属函数的数据。不同函数或无效索引返回 0 / false，这些值不构成“源位置为空”的证明；需要区分归属时先查询 `function_cells` / `boundary_state`。普通状态与额外状态的已发布总量共同受 1,048,576 单元上限约束，在分配边界行前计算总量。分支、短路、标签精化和循环保存 / 恢复 / 合并只复制本函数的数据，别名结果恒为空的候选行继续省略快照复制。检查后 owner、来源绑定、标签事实失效和刚性资源身份规则不因紧凑表示而放宽。

Checked 已拒绝正常退出时未转交 / 核销的线性义务；它不等于已经生成清理计划。当前已接通普通 / 局部带票 union 和新建条件输出，潜在成员槽位不表示同时存在，完整成员覆盖检查整个旧 union 的残余义务。`conditional_output` 为 false 的输出须确定存在；为 true 也不授予无证明读取或消费许可，运行期仍依据成员 / 存在性见证处理。共享 Cell / 成员见证保留候选、存在性与部分负载；不按每个候选无条件清理全部成员。普通原身份到有限标签输出、条件输入汇入普通输出及条件核销已通过完整归宿表公开；双端标签和条件入口缺席时的新建普通输出已有静态摘要，消费侧仍须独立核对其存在性与来源；自定义析构、借用、库变体和容器按各自范围扩展见证与消费者。Trap 直接停止，不沿正常退出锚点发射清理。旧标量 / 聚合后端继续拒绝 Checked 和下面的资源计划 owner，清理端须建立自己的私有可执行 IR owner 后再生成用户程序。

宿主 Grant 仍为单文件显式测试配置，Primitive 逐项验证 issue / consume / unit / observe 的签名；不是项目 unsafe extern / 模块授权，也不能按函数名重新猜操作。前端原诊断保持：类型 / 移动 / 能力失败不进入消费者；分配失败、执行侧表示不支持和内部一致性须分别报告，不能伪装成源程序已通过或已运行。

## union 成员事实与清理分派

`selection_at` 的 0 / 1 / 2 表示选择状态的确定性，**不是成员编号**。例如两条路径分别构造 `U{x:7}` 和 `U{y:7}`，汇合后的完整值可以是初始化 2、存在性 2、选择状态 2，同时 `member_possible` 对 x 和 y 都为 true。这不提供任何在运行时选择 x 或 y 的判别值。成员同型、尺寸相同或载荷字节相同均不能代替 active 证明；不得选择第一个候选或清理所有候选。

只读消费者可以在属于该边界的可达状态中，要求选择状态为 2 且恰好一个候选，得到静态确定的成员；随后仍须单独检查初始化和存在性。已知成员的载荷可能被部分移出，不能因成员唯一就复制或清理整个载荷。反之，0 候选也不是通用的“空位置”证明：其他函数的查询会返回 0 / false，须先核对 `boundary_state` 的归属。实际清理还要检查逐路径剩余所有权及线性义务。

这些是 §2.5 / §2.6 与 [D032](../design-discussions.md#d032) 的既有边界。裸 union 没有可验证判别路径且确需不同成员清理时，清理端必须明确报告其表示 / 证明范围未支持，不能把静态候选当作运行时标签或伪造正常执行。无副作用的 Copy 载荷不因候选未知而需要标签；本边界不新增一条拒绝所有未知裸 union 的语言规则。有限标签对象须读取待清理对象自己的显式标签。当前 F0 尚不支持用户析构器，不能用静态观察器的成功宣称这类用户程序已执行。

[C2700–C2716](../../compiler/fixtures/variants/union-cleanup-witness.json)将只读观察和 Stage 0 清理参考分开。观察器从同一 `resource_plan::Program` 借用 Checked，并核对 Boundary 对应的原 Action；其中 `static_member` / `whole_member_ready` 仅为专项观察字段，不是新增公共 API 或可执行清理计划。参考组另行保留裸 union 的 E0002 范围，以及显式标签跳过 / 执行会 Trap 的析构器，验证时须实际生成并执行 Stage 0 原生程序。三个空 class 构造的 E1003 参考范围与有字段类的移动对照单列，不能把这些范围差异写成 F0 拒绝。

## 共用求值计划

[共用算法](../../compiler/src/evaluation_plan.cappu)同时服务旧 [ir::Program](../../compiler/src/ir.cappu) 和新的 [resource_plan::Program](../../compiler/src/resource_plan.cappu)。旧聚合端继续查询原 op 1–12 的 Step 视图；资源端查询交错的 Action 序列，将清理插在同一求值顺序中。两端没有各自从 AST 重新选择实参、构造字段、短路或分支的求值顺序。

[evaluation_input](../../compiler/src/evaluation_input.cappu)仅由 `from_moves(&moves::Program)` 或 `from_checked(&Checked)` 创建私有字段的不可变输入，保留节点、函数、局部、字段、链接及 Boundary 的原身份。它复制计划所需的记录，不重新解析 Source，不把普通 Copy 记录当成检查见证。`resource_plan::lower` 消费 Checked，在模块内从这个 owner 构造计划并私有持有两者；没有外部传入 `(Checked, Plan)` 的拼接入口。`pub read checked` 仅允许共享借用，消费者不能移动、替换或独占借用该字段。

`from_checked` 还复制匹配输入：`match_info` 的 expression / operand / storage / tag 及 B10 / B13 保留原 ID；arms 范围指向本输入单独的 `match_link` 表，元素仍为原 Arm ID；cases 范围保留原 MatchCase ID。`match_arm` 保留所属匹配、真实 scope、所选 member / binding、B11 / B12 和原 pattern / arrow 字节位置；`match_case` 保留 case ID、首个覆盖臂、真实字段、标签值的绝对值 / 符号及路径见证的汇总可达性。`reachable` / `normal` 分别来自 B10 / B13 的可达状态，不把一个存在的 join 锚点当作正常后继证明。边界表的物理顺序不是执行顺序，循环体匹配尤其不能靠表序安排动作。

`source_place_count/source_place` 按原 Place ID 发布 kind / root / parent / 完整类型。其 `SourcePlace.path` 是从根开始的**完整真实字段路径**，只索引独立 `source_path_count/source_path`，不索引投影、Slot 或 union 的路径 arena，也不再次连接 parent 路径。parent 仅保留原位置身份。原 Value / Local 的 Place ID 及 match 判别 / 标签 / 绑定 / 所选成员均可引用此表；类型仍按原 Checked 查询，不变成字节偏移。旧 `from_moves` 没有这组 Checked 位置及匹配数据，相关计数为零，原投影 / Core Step 流保持。

这些记录是共用匹配 Actions 的输入（见下文[匹配 Actions](#匹配-actions)），不能单独升级为 Checked 或资源 Program。[C3300–C3319](../../compiler/fixtures/variants/match-evaluation-input.json)与[独立消费者](../../compiler/verify_match_evaluation_input.py)核对同 owner 的所有位置完整路径、类型 / ID、匹配 / 臂 / case / 边界接线，并分别验证 VM 与空 PATH 实际本机观察；另有负标签与反序臂、共用通配臂、70 个函数 / 匹配、旧 from_moves、无 match、私有字段 / 错误阶段及错误资源 owner 控制。不将输入归一化或拒绝边界当作 Action / 用户执行完成。

| 查询 / 记录 | 约定 |
|---|---|
| `target_bits` | 从同 owner 的 BodyTypes 逐层转发；Checked 和资源计划均可查询 |
| `step_count` / `instruction` | 原 Core Step；过滤全部 kind 1 Action 后必须逐项相同 |
| `Action { kind, index, function, byte_offset }`，kind 1 | `index` 是 Core Step ID |
| kind 2 | `index` 是返回表达式 Value ID；先预留 / 转交结果，再到 kind 3 返回边界；Core return 随后使用预留结果 |
| kind 3 | `index` 是原 Checked Boundary ID；字节偏移、函数、Scope / Statement 均来自同 owner 的 anchor |
| `boundary_action(b)` | 返回该候选对应的静态 Action ID；每个 reachable 边界必须有位置，源代码中不可达的候选允许没有位置 |
| `function_steps(f)` / `function_actions(f)` | 连续范围，保留原函数 ID；extern 的两个范围均为零宽 |
| `place` / `path_step` | 计划用的投影描述及相对真实字段路径；`source_place` 映射到同 Checked 的存储 Place，`local_place` 映射到原局部根 |

返回的运行期预留槽由 B 的清理消费者实现；kind 2 不是一次新的源码求值。void 返回表达式仍先执行，之后进入返回边界，无须预留普通值。边界清理修改拥有存储及其初始化标志，已经求出的条件等寄存器值须保留到相应 Core Step 使用。Core 标签仍由 label Step 定义；分支跳到该 Step 在 Action 流中的位置，不能用 Step ID 直接索引 Action。

普通表达式先求值并结束 discard，再进入 expression-end 1。声明先求 RHS、store，再到 initialize 5 和 expression-end 1。覆盖先求 RHS，再到 overwrite 4、store、initialize 5 和 expression-end 1。返回先求表达式、预留值、进入 return 3，再发 Core return。正常 Scope exit 2 只位于有正常后继的块末；显式返回不重复经过这些块末。

未知 if 在条件求值后、Core branch 前经过 expression-end 1；每条分支按自身的 Scope 规则退出，if-join 6 位于 Core 汇合点。常量条件只规划所选分支，仍保留条件求值。循环 header 7 位于头部 label 后、条件求值前；expression-end 1 位于条件求值后；backedge 8 位于正常体退出后、跳回前；exit 9 位于假分支出口。已知 false 的循环没有体或回边，已知 true 的循环没有正常 exit。循环中的一个静态 Action 可随回边执行多次。

投影描述复用 Core op 11 / 12。旧 ir 子集的 op 11 只读 Copy 字段；资源消费者须按 Checked 的类型及来源决定 Copy 或移动，保持部分移动及剩余字段的初始化标志。不要因相同 opcode 假设非 Copy 字段也可以复制。原生资源清理及用户程序生成仍由 B 实现，本接口不宣称它们已经通过。

计划内部的分配失败为 phase 10 / code 7，一致性失败为 phase 10 / code 9；此前各阶段的源程序诊断保持原 phase / code / Source 位置。Prepared、Contracts、Moves 不能直接进入资源计划。公开的 Step、Action 和 Place 记录不能构造计划 owner，旧 C11 emit 也不能接收它。

[专项](../../compiler/verify_evaluation_plan.py)编译独立消费者，在 VM 与空 PATH 原生环境中核对 [30 份手写动作序列](../../compiler/fixtures/resource-cleanup/evaluation-plan.json)、真实路径和函数范围；同时执行 owner 负例、观察变异及原有的 22 份上游拒绝诊断。规模沿用此前冻结的 1 / 120 / 300 函数 Source，分别要求每函数 24 Actions、14 Core Steps、10 候选 Boundary、4 局部、13 Cells 和 130 状态；summary 消费者仍先完成真实规划，再核对函数范围完整覆盖步骤与事件。该专项由原资源流门槛调用，不增加核心检查依赖。旧端另运行原 IR 语义重放及 C11 用户程序验收；冻结的旧查询输出仅作兼容对照，不反推新预期。

### 匹配 Actions

`resource_plan::lower` 接受含具名按值匹配的 Checked：无尾值的语句匹配，以及产值匹配（范围见本节末段）。B10–B13 没有语句位置，计划器不经语句站点表，而是按 `match_info` / `match_arm` 记录中的 Boundary ID 直接放置；每个可达候选仍恰有一个 Action，不可达臂的 B11 / B12 可以没有位置。一次匹配的执行顺序如下：

1. 求值操作数，然后 B10：消费者把操作数结果转入 `MatchInput.storage`。
2. 每个可达 case 一条 Core op 13：`node` 是 `evaluation_input` 的 case ID（**不是** Node ID），`label` 是其首个覆盖臂的标签；存储对象自身的显式标签等于该 case 的值时跳转。通配臂可收到多条 op 13。
3. Core op 14（`node` 为 match Node）：没有 case 命中，属于不变式违例，消费者应 Trap。
4. 每个入口可达的臂：label，B11（有绑定时把所选成员载荷转入绑定 Place），B12（清理残余 owner 并退役存储），臂体（含其块末 B2）；臂体可正常落出时跳到结束标签。
5. 至少一臂可落出时：结束标签，然后 B13。这一点与 Checked 的 `normal` 交叉核对，不一致报 phase 10 / code 9。判别对象不正常完成时只规划判别对象，其后的 1–5 均不规划（B35）。

每个匹配预留 `臂数 + 1` 个标签，不可达臂的标签不使用。循环体内的匹配仍是一段静态序列，可随回边多次执行；臂体内可以嵌套匹配。op 13 / 14 只出现在资源计划中；旧 `from_moves` 输入没有匹配记录，旧 IR / 聚合端的 Step 流不变。

[C3600–C3608](../../compiler/fixtures/variants/match-plan.json)以手写动作序列覆盖：已知标签只规划可达臂、未知标签逐 case 测试、全部返回无汇合、单臂返回保留汇合、相邻匹配的标签互不重叠、臂内分支、循环体内匹配，以及通配臂接收多个 case。它们由共用计划专项与原 30 份序列同一消费者核对（VM / 空 PATH 原生）。消费者另导出 Checked 的 case / 臂 / 匹配表：每条 op 13 记为 `C<标签>=<标签值>`，标签值取自它所指的 case 条目，由夹具手写；还要求该 case 属于其后 op 14 所在的匹配、跳转标签开启的正是该 case 所属臂（其 B11），且每个可达 case 恰测试一次。每个匹配用例另有三项变异控制：改写跳转目标、换成另一个合法 case ID、越界 case ID，均须被拒绝。`verify_match_evaluation_input` 与 `verify_named_match_capabilities` 原先断言的 10 / 10 关闭改为要求计划成功。运行期执行（标签读取、绑定转移、残余清理）仍由 B 的清理消费者实现，本单元不宣称用户资源程序已生成或执行。

**产值匹配（B31–B33）。** 程序带结果槽（`result_feature_at` 有值）时，`ArmInput` 另带臂尾 Value 与 B14 预留，每个可达且可正常落出的臂都有 B14。这样的臂体在语句之后求值尾值，接 Core op 15（`node` 为 match Node，`label` 为尾值 Node：尾值成为匹配结果，存入 match Value 自己的值槽），再依次是 B14（清理尾值表达式的临时余项）和臂作用域的 B2，然后跳到结束标签；B13 之后，Core op 16（`node` 为 match Node）完成 match Value。尾值本身是匹配时，该臂能否落出取决于内层匹配。B14 与 B10–B13 一样不经语句站点表。计划为 let / 赋值 / return / 表达式语句的整体值、臂尾，以及实参、运算子项、一元运算、构造字段、if / while 条件、短路右项、判别对象等操作数位置规划产值匹配。计划为此按求值次序遍历每个语句与臂尾的表达式，记录每个匹配外层较早求值的非 Copy 操作数（`evaluation_input::copyable`），并沿“块 → 所属语句 / 臂 → 外层匹配”找出臂内（任意深度）含 return 的匹配。没有在途记录的较早非 Copy 值在途且臂内可能 return 的匹配，在该 match 关键字处报 phase 10 / code 10，原因见 [F0 清理 IR](f0-cleanup-ir.md)。不正常完成的 Value 结束其路径：其消费者、语句余下步骤与块中后续语句均不规划（B35）；if / while 条件与 `&&` / `||` / `!` 操作数中也一样（B36）。

```powershell
python compiler/verify_evaluation_plan.py --cappu <stage0-cappu.exe>
python compiler/verify_resource_target.py --cappu <stage0-cappu.exe>
python compiler/verify_ir.py --cappu <stage0-cappu.exe>
python compiler/verify_aggregate_c11.py --cappu <stage0-cappu.exe>
```

## 最小生产者 / 消费者验证

[C1700–C1712](../../compiler/fixtures/resource-cleanup/handoff.json) 固定 13 份源码和 78 个公开消费观察，登记区间 C1700–C1749。覆盖表边界、extern 与源码函数、提升别名及不同存储根、同名局部、源控制流与 arena 顺序不同、部分覆盖 / 存入、返回后的残余局部、条件状态、不可达源码和阶段失败。

[专项](../../compiler/verify_resource_handoff.py) 实际构建只接收 `&Checked` 的 Cappu 查询消费者，VM / 隔离空 PATH 本机分别核对手写预期；坏标量 / 协议控制不能把观察出错变成通过。三个真实 check / build 反例拒绝 Prepared / Contracts / Moves 调用同一消费者。它还由原 `verify_resource_flow.py` 的 accept 调用，因此现有 Full 的资源流门槛包含此消费边界，不另增核心工具依赖。

```powershell
python compiler/verify_resource_handoff.py --cappu <stage0-cappu.exe>
python compiler/verify_resource_flow.py --cappu <stage0-cappu.exe>
```

报告区分 `checked_consumer_verified`、`cleanup_verified=false` 和 `user_codegen_verified=false`。本机程序是实际前端 / 查询消费者，不是用户资源程序或 Claude 的清理实现；B 车道的实际消费侧复审和最小清理 IR 集成仍待完成。

## 本单元验收证据

`a4b-handoff-consumer-width` 的 13 项 / 78 观察通过，645 个标量变异和 26 个实际协议控制全部拒绝，Prepared / Contracts / Moves 三组真实 check / build 不能进入 `&Checked` 消费者。查询程序实际由 Cappu 生成 C，经 GCC 编译并复制到隔离目录，以空 PATH 执行，与 VM 分别对照手写预期。

`a4b-handoff-flow-regression` 在原能力流入口重跑 40 主场景、6 探针、17 重叠 / 显式边界和原控制，再运行同一最小消费者，全部通过。六项核心也通过。三份报告记录 480 个相同输入，221 条命令的日志 / 预期退出码及 121 项输入 / JSON / C / 二进制哈希已实际复核。

| 报告 | 命令数 | SHA-256 |
| --- | --- | --- |
| `a4b-handoff-consumer-width` | 37 | `320fc5903a682bb805b24f3e763f5cb0775a01d0769c3f0491bf12d75e09e668` |
| `a4b-handoff-core` | 10 | `45c695d609416f840367a3786e811d6c34a2ecbf7b18c7c76db6d519faec4f4d` |
| `a4b-handoff-flow-regression` | 174 | `d44390fb3c004bad94d8fb5884da14044611259839ab2afdd5034b89e288886a` |

报告对应父提交 `635852c` 加本生产 / 验收快照，期间未编辑输入；之后仅追加本文证据。首次 `a4b-handoff-first` 因消费者局部名使用保留字 state 而失败，第二次 `a4b-handoff-consumer-ident` 因比较 u8 / usize 而失败，均保留。改为 snapshot 并显式转换边界种类后得到上表结果，没有修改源程序裁决或按观察结果改写手写预期。

本轮为 core / scoped，`complete_acceptance=false`；非作者复审、当前头 Full 和真实清理消费者 / 用户资源执行仍待完成。

## 函数内状态范围与规模回归（2026-12-06）

按 Claude 对 `02e3b43` 的 P1 复审，将状态矩阵改为本页所述的函数内范围。24 个 A4b 提交先重基到 A4a `1c3b055`，重基头为 `4358d673fefb89f3fdfb1be682aec438fbeb569a`；冲突仅为验收表格，保留最新聚合移动接线及资源门槛。重基前后的资源生产模块一致，本轮在此基础上增加稳定分组及新查询接口，不修改语言裁决。

修复前独立冻结 1 / 120 / 300 函数的原样源码和结构预期：每个函数有四个 `let aK=C{x:K}` 与返回零，产生 13 个 Cell、10 个边界，所需状态数应为 130。300 函数的源码为 24,506 字节，SHA-256 `da6fb6d037739117403341784c37e61536046c079c3659b2f8959727b5895ef9`（D065 迁移为 `type` 形状后为 24,508 字节，SHA-256 `07990578bcccac8697dd3a81110e237947265d532429bf548ca2d2e55d59bf4e`）。在固定 20 亿 fuel 下，旧消费者接受单函数，但 120 / 300 函数均报 phase 8 / code 10。最初 5,000 万 fuel 的基线探针在更早的契约阶段耗尽燃料，另行保留，不把该次耗尽解释为状态上限或语言非法；20 亿预算在修复前确定。

修复后的 VM 与空 PATH 原生消费者检查同一源码，逐项得到以下结果，并核对首个、中间、末个函数的 Cell 范围与边界宽度，以及其他函数 Cell 没有状态的结果。这里执行的是 Cappu 检查消费者，不是用户资源程序的 C11 生成。

| 函数数 | Cell | Boundary | 状态单元 |
| --- | --- | --- | --- |
| 1 | 13 | 10 | 130 |
| 120 | 1,560 | 1,200 | 15,600 |
| 300 | 3,900 | 3,000 | 39,000 |

原 13 项 / 78 个观察继续保留。C1712 的总状态数由 16 改为 12：extern 参数不再占用 main 的四个边界，而 main 仅有三个 Cell；C1201 的原参数观察由全局偏移 4 改为函数内偏移 0，源码、移动状态与语言预期不变。新增 C1713–C1719 覆盖零宽函数、参数 / 局部 / 临时重新编号、兄弟字段次序、部分移动、跨函数查询、分支 / 循环快照及规模。最终 20 项 / 119 个观察、988 项元数据变异、40 项协议控制和三类未检查 owner 负例通过。

验证报告如下，均为 core / scoped，`complete_acceptance=false`：

| 报告 | 命令数 | SHA-256 |
| --- | --- | --- |
| `a4b-function-cells-v2-core` | 10 | `da143d89480fff825b38bdef3d902ba2b14bee0f936d36d1d210e79acc75e37b` |
| `a4b-function-cells-final-moves` | 77 | `4b38db1b78c8882ebe3a237747ee3a39783864f55a27e9e4c569f751cc482b19` |
| `a4b-function-cells-handoff-v2` | 58 | `fa83a64277f49fd60a2821def426c64d5fdedb288beae069bcbdafe4d8022444` |
| `a4b-function-cells-v2-flow` | 195 | `808ef34b96329c91a091ce29808be21115419cdec08bb0037e16b31d88f8e39a` |

六项核心通过。移动专项的 30 项、原单函数容量边界、815 项变异和五类 owner 控制通过；总状态超过上限仍在分配快照前报告 code 10。能力流组合入口通过 40 项、六项探针、17 项重叠检查及同一新增消费者回归；原能力流的 2,342 项变异、46 项协议控制和五类 owner 控制继续通过。尚在范围之外的重叠源码边界仍单独记录，不因本轮通过而扩大已实现语言范围。

四份报告的 340 条命令 / 日志、480 项输入及 182 项记录的 C / 二进制 / 输入 / 观察哈希已审计。核心、最终消费者及最终能力流的输入快照完全相同；移动专项之后仅修订了它不读取的 handoff 夹具，生产模块及其自己的输入、预期均与该报告一致，未为此重复运行已通过的移动专项。所有检查运行期间无输入改动，随后仅追加本证据段。

失败记录保留：首个消费者报告因 C1715 的手写 AST 编号按打开而非闭合次序计算而失败，修正范围仅为观察编号；后一次能力流报告在新增 Stage 0 对照中发现 C1715 / C1716 使用其不支持的无字段类直接构造。改为经 Stage 0 接受的普通带字段类，按新增的一个字面量 Cell 重新推导状态数及 Source 字节锚点，再冻结预期后运行 v2；这些是夹具问题，不计作生产算法修复或原样程序双端通过。

Stage 0 复用二进制的 SHA-256 为 `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`，其 bootstrap tree 与本分支相同；没有修改 Rust 源码。精确提交的增量非作者复审、最新 main 基线及 Full 仍待完成。共享求值计划 / 清理动作 / 资源用户程序执行，以及 #66 提取后的变体状态模块对应修复，均不由本轮验收完成。


## 共用计划接通证据

本轮以 `4c8cc69` 为增量基线，抽出同一个求值算法；未修改旧 C11 emit 或用户 C 编译命令。以下报告均为 core / scoped，不代表当前头在最新 main 基线上的 Full，也不证明资源清理或用户资源程序执行。

| 报告 | 结果 | 命令 | SHA-256 |
|---|---|---|---|
| shared-plan-core-final | 六项核心通过 | 10 | cc9e080875b9a4e37cc583184e0e4a1193282f48bc8aaf73ae1eda1e397c8843 |
| shared-plan-ir | 44 份 Source 的 VM / 原生查询、独立语义重放及旧 owner 边界通过 | 95 | 2dd4ee473ef3e65a0d8658b06e94bd3d60c94dc28f3641d1799b810fdf57c775 |
| shared-plan-c11 | 187 项输入、33 项移动检查及 13 项控制通过；144 个用户本机程序实际以 C11 / O2 编译运行 | 980 | 3c00443b052228e74553b9b31f8998e4ae7e5d213315a5a8572b86d0337080b5 |
| shared-plan-flow-final | 原 40 场景 / 六探针 / 17 重叠及 20 项 handoff；新增 30 顺序 / 150 变异 / 十类 owner 反例 / 22 上游诊断 / 三种规模全部通过 | 356 | 994526f5942188607f7b58b551be44a0b95be2e5953611e539c665aa55389bac |

44 项原生查询与修改前冻结输出逐字节一致，仍另行运行独立语义检查，没有用旧输出生成新预期。与 A4a 已通过的 `a4a-moves-reference-aggregate` 报告对照，141 份相同 Source 的 C 文本哈希全部一致；C571 的 C SHA 仍为 `431bb5af2d897f34fb42653107929d30501730682e5f7dde5c9e7fda350dba6d`。其余实际编译执行的程序按当前专项预期核对，不冒称都在旧报告中存在。

规模保持预先冻结的源码形状及 20 亿 fuel；D065 迁移后 300 函数为 24,508 B，Source SHA `07990578bcccac8697dd3a81110e237947265d532429bf548ca2d2e55d59bf4e`；实际产生 7,200 Actions、4,200 Core Steps、3,000 候选 Boundary，仍仅有 39,000 个函数内状态。VM 和空 PATH 原生 summary 消费者均核对通过。

四份报告的 1,441 条命令 / 日志、485 项输入及 852 项哈希字段已审计。IR / C11 之后仅完善新计划专项的精确 E1012 控制、编译器哈希记录和文档说明，未修改其读取的 Cappu 算法、旧验收夹具或预期；最终 flow 和 core 已读取这些更新。所有运行期间冻结输入。本段为验收后的证据追加。复用 Stage 0 SHA `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`，未改 Rust。

失败记录保留：`shared-plan-first` 在查询展示层把 Call 的原始左括号范围误当函数名，七项通过后停止。修正展示为从原 Source 读取该括号前的标识符，原字节锚点、手写调用顺序及生产算法保持不变；随后初始 24 项、扩展 30 项及最终集成均重新执行通过。这不是源程序或生产求值算法的修复。

后续只读补充已沿 storage / contracts / moves / flow 转发 BodyTypes 保存的 `target_bits`，资源计划也从自己持有的同一个 Checked 查询。清理 / 执行消费者必须据此核对目标 ABI，不能用可替换的旁路参数猜测。当前 BodyTypes 明确只允许 64 位；32、16、0、128 位请求仍在创建 Checked 前报告 phase 5 / code 9。这不构成 32 位资源支持或资源执行通过。


[目标元数据专项](../../compiler/verify_resource_target.py)分别走 `Checked::analyze → resource_plan::lower` 和 `resource_plan::analyze`，读取 lower 前后的同 owner 位宽。两份固定 Source（含 UTF-8 / CRLF 及 usize 的 64 位最大值）交叉五种位宽和两个入口，共 20 项 VM / 空 PATH 原生查询；四种非 64 位请求保留原上游拒绝，而非静默改为 64。该专项由 handoff 调用，仍沿原 flow 门槛进入 Full。


目标元数据补充的验收：`resource-target-core` 六项核心通过，10 命令，报告 SHA `91dd2b2e00df854e10789fbb30a4c2de14dec293005b6a0fc08185dbd58c146f`；`resource-target-handoff` 的原 20 项 handoff、三类 owner 负例，以及新增 20 项位宽双端查询 / 20 项伪造观察控制通过，99 命令，报告 SHA `15cbc2393f0b878716ae3075322230a67ffec19b5663391000d84dccc670655c`。两份运行冻结的 486 项输入一致；109 条日志完整。64 位两个入口均保留 owner 位宽，其他四种请求均保留 5/9 拒绝；报告明确 `target_32_supported=false`。本段只追加验收记录，沿用同一 Stage 0。此单元仅新增只读转发和验收接线；上一共用计划提交的 IR / C11 结果保留其原提交范围，不冒称重新运行了全部用户程序。


## 输入叶分组查询验收

[分组专项](../../compiler/verify_leaf_routes.py)对 [十组先验](../../compiler/fixtures/variants/leaf-routes.json)构建只读资源计划消费者。预期在实现前冻结，独立列出原 Leaf / Route ID、Source 字节锚点、分组范围和索引顺序，分别覆盖隐式单归宿、已核销输入的合法空组、新建结果的非输入域、全局 Route 顺序与 Leaf 顺序交错、跨函数、UTF-8 / CRLF、互斥输出 / 输入、部分核销及 70 输出 / 70 输入的最高索引。

专项必须分别核对 VM 与空 PATH 原生结果，并实际执行 Contracts / Moves 不能进入 Checked 消费者、私有索引不可读取及 Route 记录不能伪造 owner 的 check / build 反例。它由原 `verify_variant_routes.accept` 调用，沿原 flow / Full 门槛传递执行，不重复增加注册门槛。它验证同 owner 的查询接口，不代表清理 / 用户资源代码生成或 Full 已通过。

```powershell
python compiler/verify_leaf_routes.py --cappu <stage0-cappu.exe>
```


### 分组接口的运行证据

本单元基于 `1e26cf3`。十组 Source / 原 Route ID / 索引顺序及字节锚点在实现前冻结；实际 64 位 VM / 空 PATH 原生消费者全部核对通过。包括交错原 Route 顺序的 `[1, 2, 0, 3]` 分组索引、合法空组、输出叶 None、末尾 / usize 最大值越界、70 输出候选和 70 独立输入的全部索引。60 项查询 / 协议变异和四类真实 check / build owner 反例通过；旧 Route 表和 `Leaf.destination` 也逐字段核对，没有靠重排原表实现分组。

| 报告 | 范围 | 命令 | SHA-256 |
|---|---|---|---|
| a4c-leaf-routes-core | 初始六项核心通过 | 10 | 611f7cb3d19609f471c2d34348218f781932895578b83f3c99a2d50451b4d065 |
| a4c-leaf-routes-first | 十组先验 / 60 变异 / 四 owner 控制通过 | 33 | 349fcc50e913e7e62b58d7fe62c47554f1088efdd712d62c84ca68a5ca04c121 |
| a4c-leaf-routes-contracts | 40 契约场景 / 七探针及原控制通过 | 111 | b576afba0cd04f9a713b78d16c79a0ab7ab3bf19fef298590d36e3e31208f52a |
| a4c-leaf-routes-routes | 44 原身份场景 / 70 输出探针及新增分组专项实际集成通过 | 183 | 34b796970928dcb60e7af752b018868caba53ba22ad557f64b19b06144658a21 |
| a4c-leaf-routes-inputs | 46 条件输入场景 / 70 输入探针及原控制通过 | 150 | 32b4baa872cc5782b463e85d34e1a37a929d68bf4ca960e1161389941c54dfeb |

首次分组查询通过后，仅在 verifier 增加独立 Stage 0 Source 裁决对照，未修改生产者或先验；最终 routes 集成入口已实际重跑这一版本。九份参考 Source 接受，一份 C2614 沿原清单保留 E0002 范围不支持，未把该参考边界改写为接受或普通类型错误。三份最终专项使用同一 538 项输入；初始 core / first 的差异仅为此 verifier 的对照接线。五报告共 487 条命令退出码 / 日志和 417 项哈希字段已审计；本段是验收后追加，随后另跑最终核心 / 文档检查。

新索引在契约工厂内以 O(Leaf + Route) 的计数 / 前缀 / 稳定填充构造；额外存储为 O(Leaf + Route)，不是整个检查器的复杂度保证。新增分配失败沿 phase 7 / code 7，内部一致性错误沿 phase 7 / code 9，不创建未完成的 Contracts owner。原语义判定和 C11 emit 未改；当前用户程序 C11 证据仍属于 `1e26cf3` 的原范围，本单元没有重新运行全部 C11 程序，也不声称当前头 Full / 清理执行已通过。复用同一 Stage 0 SHA `14e400991d0b511acab8e087d30e9c6f3afa1d2a49556526ba85584092bb386b`；未改 Rust / Coq。


裸 union 成员见证的独立回归已通过 `a4c-union-witness-corrected` 与 `a4c-union-witness-flow-corrected`：13 项静态观察、208 项变异控制、4 项 Stage 0 清理参考，以及集成入口原 33 项场景。两个参考用户程序实际经 C11 编译并空 PATH 执行，分别跳过非活跃析构和触发活跃析构 Trap；不证明 F0 清理已实现。报告哈希、原先验的两类修正及参考范围见[变体证据](f0-variants.md#裸-union-清理边界回归证据)。
