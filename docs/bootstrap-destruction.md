# R08 / R10：析构与确定性清理

2026-11-30，v0.4.12 / §2.3.1 与 L66–L71 已定义首轮规则，取舍见 [D025](design-discussions.md#d025)。**本文是实施计划，不是已执行的清理子集。** 当前 bootstrap 已接通[普通 class 成员](bootstrap-nominal-data.md)，析构声明 / 条件资格已检查，清理调度与实际 Owned 分配仍待实现，既有可丢弃性分类 / 票据核销不能替代这些能力。

## 声明与资格

    class Note {
        pub tag: usize,
        drop(&mut self) { observe(self.tag); }
    }
    class Guard<T> {
        pub value: T,
        drop(&mut self) where T: allow drop { observe(10); }
    }
    fn discard<T: allow drop>(value: T) {}

observe 仅为未来测试记录本体调用，不是生产分配 / 释放接口。discard 是普通泛型函数，标准库 drop 同样按参数正常退出清理；用户不直接调用析构本体。名义析构不随透明别名或 using 改变。

定义期先在类型前提下证明拥有字段可丢弃，再决定自动清理资格。Guard<usize> 可清理，Guard<Option<Ticket +Live>> 不因本次为空就满足 T: allow drop；条件失败也不能静默绕过本体。入口 linear 项不能靠本体将来执行 release 变成可丢弃。

有限库变体采用验证过的成员 / 标签关系组合清理，底层是 class 不代表声明了自定义 drop。Option 按值匹配仍可移交载荷，Vec.pop 等原子移除按位置、长度和身份契约处理，不是普通字段移出。Vec 的 into_empty / 受控存储终结接口仍待 R10。

## 调度与边界

- 局部按初始化逆序，参数在函数局部之后逆序。同名新绑定不移交旧绑定所有权。
- 完整表达式结束时清理未移交临时值；完整对象成员按声明逆序，不按具名构造实参的书写顺序。按值 match 先转交所选臂负载 / 余项。
- 返回先把结果移入独立返回位置，再清理当前帧；不能返回将被清理的局部来源。
- 赋值先求新值，再清理可丢弃旧值；replace 交出旧值，不隐式析构。
- 自定义本体先执行，正常结束后成员逆序、真实基类最后。普通聚合可清理部分移动后的剩余字段；声明自定义析构的类型禁止非 Copy 字段 / 基类部分移出，Copy 读取、完整移动和原子字段交换保留。

本体返回 void，词法效应行为空，不能 exit / suspend 或调用有这些控制转移的代码；可以有普通控制流和 Trap，确定次序不代表保证终止。Trap 无展开，不开始后续析构，也不继续当前本体的成员清理。平台义务仍按 §4.1 / §7.1。

入口不变量须封闭，打开后重入方法 / 外部回调仍须重封闭；最终销毁不交还对象，不必恢复已结束整体的不变量，但剩余字段须完整有效、可清理。该例外不放宽普通返回、效应跳出或门控访问。隐式清理中的借用读取是真实使用，零存储也不能擦除有动作的析构；未支持地址 / 来源时只能明确报不支持。

## 独立计划场景

[清单](../bootstrap/tests/planned/destruction/cases.json)独立手写源码与预期。D04–D06 的拒绝检查已接通并进入[固定验收](../bootstrap/acceptance.json)，其他 11 份场景仍 planned；所有析构事件与正常 / Trap 执行轨迹均未执行，不能由入口检查推出清理次序。

| ID | 场景 | 规范预期 | 当前状态 |
| --- | --- | --- | --- |
| D01 | [scope_order](../bootstrap/tests/planned/destruction/scope_order.cappu)（L67） | 正常返回；析构事件 [4, 5, 3, 2, 1] | planned，未执行 |
| D02 | [return_parameters](../bootstrap/tests/planned/destruction/return_parameters.cappu)（L67） | 正常返回；析构事件 [3, 2, 1] | planned，未执行 |
| D03 | [partial_struct](../bootstrap/tests/planned/destruction/partial_struct.cappu)（L68） | 正常返回；析构事件 [1, 2] | planned，未执行 |
| D04 | [partial_custom](../bootstrap/tests/planned/destruction/partial_custom.cappu)（L68） | 拒绝：partial_move_from_type_with_custom_destructor | static_checked，拒绝 E3012 |
| D05 | [conditional_empty](../bootstrap/tests/planned/destruction/conditional_empty.cappu)（L66） | 拒绝：conditional_destructor_requires_a_type_bound_even_for_a_known_empty_value | static_checked，拒绝 E3002 |
| D06 | [linear_destructor](../bootstrap/tests/planned/destruction/linear_destructor.cappu)（L66） | 拒绝：destructor_declaration_cannot_assume_linear_fields_are_droppable | static_checked，拒绝 E2014 |
| D07 | [trap_expression](../bootstrap/tests/planned/destruction/trap_expression.cappu)（L69） | Trap；析构事件 [] | planned，未执行 |
| D08 | [trap_destructor](../bootstrap/tests/planned/destruction/trap_destructor.cappu)（L69） | Trap；析构事件 [9] | planned，未执行 |
| D09 | [temporaries_assignment](../bootstrap/tests/planned/destruction/temporaries_assignment.cappu)（L67） | 正常返回；析构事件 [1, 2, 8, 3] | planned，未执行 |
| D10 | [invariant_finalization](../bootstrap/tests/planned/destruction/invariant_finalization.cappu)（L70） | 正常返回；析构事件 [] | planned，未执行 |
| D11 | [invariant_reentry](../bootstrap/tests/planned/destruction/invariant_reentry.cappu)（L70） | 拒绝：destructor_cannot_reenter_a_method_with_an_open_invariant | planned，未执行 |
| D12 | [zero_storage](../bootstrap/tests/planned/destruction/zero_storage.cappu)（L71） | 正常返回；析构事件 [0] | planned，未执行 |
| D13 | [variant_decomposition](../bootstrap/tests/planned/destruction/variant_decomposition.cappu)（L68） | 正常返回；析构事件 [1] | planned，未执行 |
| D14 | [conditional_enabled](../bootstrap/tests/planned/destruction/conditional_enabled.cappu)（L66） | 正常返回；析构事件 [10] | planned，未执行 |

L70 的隐式析构借用使用、L71 的继承 / 借用视图仍须随来源 / 继承接口补充具体源码。现有清单只覆盖明示子场景，不能代表整条 litmus 完成。

## 实施与验证顺序

1. 普通名义 class 布局已由 [D026](bootstrap-nominal-data.md)接通，与旧不透明测试票据分开并保留透明 struct 等价性；析构声明及条件元数据已接通，执行仍待接入。
2. 检查本体并生成显式清理调度，将返回、临时值、分支 / 循环退出、移出和借用最后使用一起验证。
3. VM 用显式任务 / 帧执行，C11 用实际类型 / 字段和本体执行；核对错序、漏调、重调及 Trap 后误清理，不能让宿主记录释放标签代替真实 Owned 释放。
4. 接通堆存储、动态初始化元素、失败返回和释放，冻结公开摘要与受信原语，Source / Vec 的算法留在源码。
5. 按范围执行 Rust、格式、Clippy、真实原生和必要形式化检查；全量运行 python verify.py，新输入哈希逐项复核，未加入清理关系前不把 Coq 分类当作调度证明。

目前没有析构事件执行报告、源码清理模拟、C11 对应或实际分配器证明。R08 / R10、F08、R09 能力操作及 R16 模块授权均未完成。

2026-11-30 的[首轮前端范围探针](../build/destruction-plan-boundary-19bea4a6c0b2424e890a14fe0023b29c/report.json)逐份检查 14 份源码，全部返回 E0002。该报告只确认尚不支持，不执行、也不判定清理语义；所有场景的 planned 状态保持不变。

## 入口检查的当前实现

[9 项专项](../bootstrap/tests/destructor_contracts.rs)检查唯一 drop(&mut self) 声明、已绑定参数的 Copy / allow drop 条件、定义期字段可丢弃性、普通本体类型及静态部分移动。多个条件采用 where T: allow drop && U: Copy；不能新增类型参数、弱化原类约束、声明运行期前提或返回类型。透明 struct 不能声明自定义析构。

条件析构以加强后的独立类型见证检查本体，不能复用未加强约束的类实例缓存，也不能以某次具体实例替代定义期检查。接收者绑定原类定义，即使同名类型参数遮蔽了类名。完整实例保留析构是否存在及条件是否满足；当前值为 None，或字段本身可丢弃，都不能满足额外的 Copy 条件或跳过用户本体。

| 诊断 | 当前检查 |
| --- | --- |
| E2014 | 重复 / 不合法析构声明、条件不合法，或定义期无法证明拥有字段可丢弃 |
| E3012 | 从声明自定义析构的类型移出非 Copy 字段，包括条件不满足的实例、借用 / 临时值 / 内嵌路径及死路径 |
| E3002 / E2013 | 条件不满足的拥有值不能离开作用域或冒充满足 allow drop；当前为空也不例外 |
| 原有类型诊断 | 未调用析构体及死代码仍检查返回、字段和普通运算；Copy 投影、完整移动及固定 replace 保留 |
| E0002 | 有效入口完成上述检查后仍报告清理 lowering 未实现，不发布会漏掉析构的程序 |

零存储类的编译器接收者可供本体静态检查，但没有为源程序开放零存储地址，也不增加虚构字节。源码方法 / 不变量、所有控制效应规则、实际清理表示、VM / C11 事件及释放仍待接通；部分场景会先触发这些已有范围边界，不能把全部 E0002 都称为本体已检查。

[当前 CLI 探针](../build/destructor-contract-boundary-9f91d90a60a0489e863d0133dcd13b43/report.json)在 14 份原始源码中得到 3 份预期静态拒绝和 11 份不支持；它不执行源码、不记录析构事件。[统一验收](../build/verification/d99479af5eae453d981147a8b3f2804e/report.json)八项通过，包含 306 项 Rust 测试、53 份固定源码裁决及既有正例的实际原生执行。下一步实现显式清理计划，再接入真正执行本体的 VM / C11 路径，现有 E0002 不能作为完成标志。
