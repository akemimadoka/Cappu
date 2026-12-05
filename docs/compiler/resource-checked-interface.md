# A4b Checked 与清理消费者接口

状态：单文件静态检查后 owner 的只读接口及最小查询消费者；实际清理 IR / 用户资源 C11 未接通。生产者为 [resource_flow.cappu](../../compiler/src/resource_flow.cappu)，职责沿 [workplan](../workplan.md)：Codex 提供静态前端与本接口，Claude 实现清理 / 执行并复审消费约定。上游阶段和验收历史见 [A4b 说明](f0-resource-cleanup.md)。本文不新增语言规则。

## 创建与身份

`analyze(Source, 64, &grants)` 或 `check(Contracts, &grants)` 成功才产生 `Checked`。它私有持有同一输入的 `Moves` 和能力流数据；失败只返回原 phase / code / Source 位置。`Prepared`、`Contracts`、`Moves` 不能传给要求 `&Checked` 的消费者，外部不能构造其字段或按布尔标志升级阶段。

消费者借用 `&Checked`，所有返回记录和 usize ID 只对这个 owner 有效，不能与另一个文件 / 重建后的 owner 混用。普通 Copy 记录只是观察数据，不携带创建另一个 Checked 的权限。函数、参数、局部、表达式、真实字段与 Cell 的身份不互换。

| 数据 | 只读入口与关联 |
| --- | --- |
| 签名与宿主操作 | `function_count/signature/external`；Primitive 和 Call 查询沿原接口，`Call.primitive` 指向同一 owner 的已验证宿主操作 |
| 普通完整类型 | `type_count/type_info`、`field_count/field`、`capability`；类型记录的能力范围以既有 capability arena 解释 |
| 函数体 | `parameter_count/parameter`、`local_count/local`、`value_count/value/node`、`constructor_count/constructor`、`initializer_count/initializer` |
| 控制流 | `signature.body` → `scope_statements` → `link` → `statement`；`scope_count/scope` 保存词法父子关系，语句种类与分支块沿原 AST |
| 词法归属 | `scope.members` → `member` 得到 Place；`member_count` 是范围上界，不把声明顺序等同于全程序退出次序 |
| 存储 | `place_count/place_info/place_cell`；`place_depth/place_step/same_place` 读取完整真实字段路径和别名关系 |
| 初始化 / 移动 | `cell_count/cell`、`boundary_count/boundary/anchor`、`state_count/state_at`；每个 Boundary 的状态范围按全局 Cell ID 索引 |
| union 成员状态 | `member_root_count/member_root`、`union_count/union_info`、`union_path_count/union_path_at`；`presence_at/selection_at/member_possible` 读取同一 Boundary 的存在性和候选成员 |
| 拥有摘要 | `contract/leaf`、`leaf_count`、`contract_path_count/contract_path`、`discharged_count/discharged`；`conditional_output(leaf)` 区分多成员 union 下的潜在输出与无条件输出；沿原公开路由和逐能力许可解释 |
| 来源 | `source_byte/position`、Value.origin 与原始 Node / Statement 位置；不是从生成代码位置反推 |

记录和计数入口只读且不改变阶段裁决；表索引遵循各自计数 / Range，不承诺任意越界访问安全。唯一有界逐步入口 `place_step(place, step)` 在 step 超出真实路径长度时返回 None，前提是 Place ID 本身有效。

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

Cell 状态 0 表示任何前驱上都没有初始化部分；2 表示所有前驱上完整初始化；1 表示条件或部分。1 不能无条件清理整个对象，也不能全部跳过。对已拆分 Cell 结合直接 children 和运行期标志处理；未投影的子树保持稀疏原子，不展开巨大的 Copy DAG。`reachable=false` 的候选保留供源码查询，不生成正常清理动作。

Checked 已拒绝正常退出时未转交 / 核销的线性义务；它不等于已经生成清理计划。当前已接通普通 / 局部带票 union 和新建条件输出，潜在成员槽位不表示同时存在，完整成员覆盖检查整个旧 union 的残余义务。`conditional_output` 为 false 的输出须确定存在；为 true 也不授予无证明读取或消费许可，运行期仍依据成员 / 存在性见证处理。共享 Cell / 成员见证保留候选、存在性与部分负载；不按每个候选无条件清理全部成员。公开原身份变体归宿、自定义析构、借用、库变体和容器仍须扩展见证与消费者。Trap 直接停止，不沿正常退出锚点发射清理。旧标量 / 聚合后端继续拒绝 Checked，清理端须建立自己的私有 IR owner 后再生成用户程序。

宿主 Grant 仍为单文件显式测试配置，Primitive 逐项验证 issue / consume / unit / observe 的签名；不是项目 unsafe extern / 模块授权，也不能按函数名重新猜操作。前端原诊断保持：类型 / 移动 / 能力失败不进入消费者；分配失败、执行侧表示不支持和内部一致性须分别报告，不能伪装成源程序已通过或已运行。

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
