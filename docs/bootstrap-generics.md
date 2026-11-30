# R08：普通泛型函数与完整类型

2026-11-30，定义期检查、推断 / 显式实参和单态化已接通，后续已加入空状态精度及透明结构模板。[21 项函数专项](../bootstrap/tests/generic_functions.rs)、[17 项结构专项](../bootstrap/tests/generic_records.rs)和[统一验收](../build/verification/46ce75571c3e4be5b80dfcb03a5d4556/report.json)八项门槛全部通过，含 282 项 Rust 与实际原生执行。规范见 [§2.3 / §2.7、L29 / L64](language-design.md)，取舍见 [D023](design-discussions.md#d023)。[透明结构模板](bootstrap-generic-records.md)已由下一单元接通；[名义数据类](bootstrap-nominal-data.md)已另行接通；析构器、动态容器和完整 R08 / F0 未完成。

## 源码接口

```rust
fn relay<T>(value: T) -> T { return value; }
fn discard<T: allow drop>(value: T) {}
fn read<T: Copy>(value: &T) -> T { return *value; }
fn exchange<T>(slot: &mut T, incoming: T) -> T
ensures ownership { return <- slot; slot <- incoming; }
{ return replace(slot, incoming); }

fn main() -> usize {
    let mut value: usize = relay(4);
    let previous = exchange(&mut value, 9);
    discard(relay(()));
    return read(&previous) + relay::<usize>(3) + value;
}
```

main 返回 16。类型由参数 / 结果上下文推断，或写 ::<...>；信息不足或显式实参数量不符报 E2012；后者由所有入口共用的名称解析拒绝。无后缀整数无更强上下文时默认 i32，不为 None 猜载荷。重复类型实参须一致，不能擦掉能力来满足 T。

无约束 T 不能复制、丢弃、构造、运算或访问未声明字段；可以完整移动、借用、经 Option 装包 / 拆分、转发及返回。所有定义及死路径普通类型均检查；不可达性只免除相应线性运行义务。跨泛型调用也按声明前提验证 Copy / allow drop。约束不满足为 E2013，未知字段 / 运算仍使用现有类型诊断。

## 完整存储与身份

含类型参数的独占根保留完整实参见证，纳入固定存储检查；无显式转移的借入线性叶默认原位保持。exchange 明确返回旧值、移入 incoming，支持标量、无能力空壳、可选值和含多项资源的结构。普通最低能力视图不能为整值覆盖制造完整见证，显式 T、缩窄结果及转发都不能擦掉隐藏能力。

**调用后的空状态精度。** 当前泛型 &mut T 自动进入完整存储接口，调用者按条件叶摘要重建出口；即使某次函数体为空，也不据此保留入口 None。具体类型显式参与同一存储摘要时同样保守。相对地，未进入存储摘要的具体最低能力接口不能在原型中整体交换非 Copy 值，所以可以保留相应空事实。这是实现的接口 / 精度边界，不是全语言规定泛型必须更不精确。

默认原位身份保持也不能推导空状态保持：p.Some <- p.Some 在输入存在时要求该原身份仍在原处；输入为空时，可在定义处用合法操作补入新 Some。专项覆盖这类补入及清理，调用者不能因自路由忽略新资源。更精确的“不修改 / 保持为空”接口待公开状态契约接入，不能窥探私有函数体。新增对照后 [21 项专项](../bootstrap/tests/generic_functions.rs)已通过实际原生 / 解释器及静态检查；这是针对性验收，不改写此前全量报告的输入范围。

T: allow drop 检查整个类型容许的所有值；已核销能力的空壳可满足，但 Option<Ticket +Live> 不因本次恰为 None 就满足。真实析构资源尚未接入，当前分类不表示通用清理已实现。

## 实现与验收

定义期以不透明类型见证检查，私有整值义务表示未知拥有值，不是宿主资源，不开放字段 / 构造 / 大小 / 对齐。实例化用公开摘要将整值路由展开为实际叶，再重检具体类型及拥有状态。缓存键保留完整能力和规范化有序类型；同形同序别名共享实例，字段重排 / 额外能力分别生成。执行只有具体真实布局和普通调用，无泛型对象表。

[综合源码](../bootstrap/examples/generic_functions.cappu)固定返回 16，签发 0 / 1 / 2，按 1 / 0 / 2 核销；包含聚合、Option、泛型交换、Copy 读取和单位实例。[清单](../bootstrap/acceptance.json)另有未使用错误定义、约束不满足及泛型结构边界。专项实际构建 / 执行 C11 并与解释器核对身份日志、可选两轨迹、缓存、零存储和全部燃料位置。

每程序最多 1024 个泛型函数实例，类型深度 / 输入叶保留 128 / 256 限额，超限报 E0002。源码调用图仍无环，类型变化的递归也不支持。

| 边界 | 当前行为 |
| --- | --- |
| 透明 struct 模板 | 已接通，见[结构子集](bootstrap-generic-records.md)；[名义数据类模板](bootstrap-nominal-data.md)已接通；空泛型类仍 E0002 |
| 类型包、值参数、概念 / 实现见证 | E0002；按 R08 / R11 分开接入 |
| 含引用的类型实参、引用聚合 | E0002；需生命周期和来源摘要。&T 中 T 为普通非引用类型不在此限 |
| 泛型 extern | E0002；不通过宿主假造通用库 |
| 析构器 / Owned / 实际堆资源 | [§2.3.1 / 析构计划](bootstrap-destruction.md)已定义规则，声明 / 条件资格及解释器调度已接通，C11 调度和实际释放尚待接入 |
| 源码 / 单态化模拟 | 两份 Coq profile 明确不支持；既有具体类型分类和核心守恒未证明此扩展 |

Rust 导出器、实际 VM / C11 和宿主仍有未验证边界，函数子集通过不代表 R08–R10 或 F0 完成。

普通函数首轮报告的 164 份输入哈希在补充验收证据前全部复核一致；之后只更新本文、roadmap、原生说明及实现反馈四份文档的验收记录 / 当前覆盖计数，规范、源码和固定清单未变。报告、编译器和清单哈希见 [roadmap](roadmap.md)。两份 Coq profile 的范围边界通过不证明泛型语义。
