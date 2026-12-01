# R08：名义数据类与完整实例身份

2026-11-30，普通成员、构造 / 投影、泛型实例及字段所有权已接通。[15 项专项](../../bootstrap/tests/nominal_data.rs)已通过，正例实际编译并执行 C11，与解释器对照。[统一验收](../../build/verification/5c4d767faefe49f7a5452c4b58bc9c24/report.json)八项门槛全部通过，含 297 项 Rust、50 份固定源码裁决及正例实际原生执行。规范见 [§2.4 / L72](../language-design.md)，取舍见 [D026](../design-discussions.md#d026)。

## 源码与类型身份

    class Counter { pub value: usize }
    class Cell<T> { pub value: T }
    class Marker<T> { pub tag: usize }
    fn tag<T>(marker: &Marker<T>) -> usize { return marker.tag; }

    fn exchange<T>(slot: &mut Cell<T>, incoming: T) -> T
    ensures ownership { return <- slot.value; slot.value <- incoming; }
    { return replace(&mut slot.value, incoming); }

类型应用写 Cell<T>，显式构造写 Cell::<T> { value: x }；非泛型类使用 Counter { value: 4 }。当前成员采用逗号分隔。模板和普通函数继续在定义期按不透明参数 / 声明约束检查，不能通过某个实例获得额外运算或复制权限。

class 的定义绑定和完整实参决定类型，不按字段形状等同。class A { value: i32 } 与同字段 B 或 struct 均不同；Marker<i32> 与 Marker<bool> 也不同，即使 T 没存入字段。Marker<Ticket +Live> 不等于 Marker<Ticket>，但前者只存 tag，并不因此拥有一张 Ticket 或承担其线性义务。透明 struct 的 phantom / 同形别名规则保持 D024 的语义。

所有字段为 Copy 也不使类自动 Copy；本子集暂不支持显式 Copy 实现，类默认移动。未定义用户析构器的类按实际成员组合可丢弃性，允许部分移动并追踪剩余线性叶。对象级 +C、封存字段及不变量尚不支持；成员中原有 Ticket +C 的身份和义务仍被完整保留。

## 存储与调用

普通 class 以真实字段布局和普通成员值执行，没有对象头、运行期名义标签或泛型对象表。生成 C 使用现有布局静态断言；VM 的成员值表示不承担额外名义身份，类型区别由静态前端保证。跨模块稳定身份和完整 class ABI 还未冻结，不能由当前单源码单元的名称键推断模块权限。

固定独占存储中的闭合 affine 记录，没有线性子集可以被最低视图隐藏，因此精确完整类型可作为整值 replace 的见证。例如 swap_count(&mut Counter, Counter) 可返回旧 Counter，再安装新值；有线性叶时仍须逐字段公开归宿。此规则不授权经直接不透明资源借用擦除额外能力，不提高泛型空状态摘要的精度。

class Zero { unit: void } 的实例无实际存储，仍不可重复移动；按值传参 / 返回不会虚构一个字节或生成 void 参数。借用该零存储对象仍 E0002，等待地址与来源规则。空非泛型 class Ticket {} 继续是 M0 的实验性宿主票据声明，不能用普通构造式创建；空泛型类仍 E0002。这两项原型边界不是完整语言的空 class 布局定义。

## 验收与边界

[综合输入](../../bootstrap/examples/nominal_data.cappu)固定返回 20，签发身份 0 / 1 并按 0 / 1 核销。它组合泛型 Cell 的线性字段交换、Counter 整值交换、phantom 参数推断及零存储传递。[固定清单](../../bootstrap/acceptance.json)另要求相同字段的两个名义类报 E2001，自定义 drop 声明明确报 E0002；正例还须在脱离源码和工具链后独立执行。预期裁决、值和身份日志不从运行产物生成。

专项还验证字段读取 / 更新、真实内嵌子对象、部分移动剩余义务、无隐含 Copy、phantom 能力实参、名义深度上限及拒绝宿主 issue 冒充构造。深度反例以浅表达式和无环调用逐层构造身份图，不能用解析器递归限额替代实例身份限额。

| 边界 | 当前行为 |
| --- | --- |
| 类方法、priv / pub read、类不变量、继承 / concept 实现 | E0002，按各自规则接入；pub 普通字段及同单元普通成员已可用，不代表模块访问控制已实现 |
| 空泛型类、对象级能力与借用零存储对象 | E0002；不改变声明布局来规避来源义务 |
| 实际 Owned / 堆分配、动态存储、模块授权 | 待实现，见 [析构计划](destruction.md)及 [F0 需求](../compiler/f0-requirements.md) |
| 两份 Coq 源码 profile | 名义数据布局明确范围外；边界验收通过不构成此扩展的语义证明 |
| Rust / VM / C11 正确性 | 本单元有执行与拒绝回归，未建立名义实例 / 单态化或后端的源码模拟 |

该单元是 D025 的布局基础，尚无自定义清理事件、堆释放或实际编译器组件的验收；R08 / R10 / F0 继续未完成。

191 份验收输入哈希在补充证据前逐项复核一致；之后仅更新 roadmap、名义数据说明、原生说明、实现反馈、引用说明和拥有摘要六份文档的验收记录 / 当前范围，规范、源码和固定清单未变。报告、编译器和清单哈希见 [roadmap](../roadmap.md)。

[析构入口](destruction.md#入口检查的当前实现)已另行接通声明、条件资格及部分移动拒绝；解释器和 C11 已执行选定析构场景。

R3G-M2 修正允许完整类型可丢弃的非 Copy 名义值进行整值赋值，不再以是否需要实际清理作为准入条件。旧值仍检查义务和借用，随后按原清理规则处置；非可丢弃且缺少存储归宿支持的替换仍属原范围边界。回归覆盖无析构的普通类，以及标准库 Option / Result 连续切换成员后按值匹配，并对照解释器和实际 C11。

本修正通过格式、严格 Clippy 和[全部 404 项 Rust 测试](../../build/review-m2-gs3yq_e4/checks/report.json)。补充反例验证活借用仍报 E3006，旧拥有值未核销线性义务仍报 E3002；追加断言后重跑相关原生专项、格式与严格 Clippy 均通过。
