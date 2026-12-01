# R09 裸 union

首个实现接通命名成员的重叠存储、构造、对活跃成员的投影、移动、重建和借用冲突。规范见 [§2.5](language-design.md#25-无隐藏标签的-union-与-active-member)，验收见 L35–L37 与 L40 的已支持部分。

```rust
union Word { integer: u32, code: u32 }
fn main() -> u32 {
    let mut word = Word { integer: 7 };
    let view = &word.integer;
    let original = *view;
    word.code = original + 5;
    return word.code;
}
```

类型形状包含成员名字、完整类型和声明顺序。普通结构和 union 各自规范化，泛型替换保留区分。构造要求恰好一个成员。读、借用及继续投影要求当前可证明为该成员且所选存储初始化。同尺寸或同类型的另一个成员不能访问。非 Copy 的成员移出后原存储必须重建才可当作完整值使用。完整成员更新先求新值，再确认旧活载荷可以丢弃或已移出。线性载荷只能按自己的协议核销。

控制流汇合记录可能成员及各自所有权。所有到达路径同一成员时可保持已知状态；不同成员时要先重建，或在后续有可验证的条件来源时再投影。当前循环要求回边保留检查器中的成员状态，跨函数的普通完整 union 类型也不公开选定成员。函数可在自身独占形参上完成写入并建立活跃事实。对于不包含线性成员的联合体，调用者经不透明的独占调用后失去已知活跃成员事实；只借某一已证明成员的调用保留外层活跃事实。派生锁覆盖整个重叠存储，包括同一成员中的不同字段。活借用结束后可重新选择成员。

解释器在内部值中保存已选成员，C11 只保存 C union 的成员重叠存储。C11 生成大小、对齐和每个存储成员偏移为零的静态断言。无存储成员不占空间。零存储成员的构造和更新仍参与解释器与检查器的活跃状态；原生可以沿既有联合体类型擦除无字节操作。

含活票的局部 union 已能移出原票、显式核销并重建。需要运行时清理的成员、带线性 union 的公开拥有输入 / 归宿和跨函数的活跃后置契约仍报告范围不支持，等待可验证的清理分支和标签映射。JSON 入口拒绝直接展示没有判别契约的 union。库 Option / Either / Result 的私有表示、借用匹配与通用 Variant 后续按 [D028](bootstrap-module-authority.md)及 R09 / R11 接入，两套 Coq 当前仍把裸 union 列为范围边界。

[固定原生样例](../bootstrap/examples/untagged_union.cappu)同时验证不同成员、活借用结束后的覆盖、原票移出和重建。[专项](../bootstrap/tests/untagged_unions.rs)另对照布局、泛型类型、分支 / 循环、别名冲突及受限边界。固定负例包括[错误成员](../bootstrap/tests/acceptance/union_wrong_member.cappu)和[活引用跨越切换](../bootstrap/tests/acceptance/union_switch_live_borrow.cappu)。

[统一验收](../build/verification/06e878f4a36b41ea88055bb5b1a2afd5/report.json)八项通过，含 351 项 Rust 测试、64 份固定源码的裁决及正例的实际原生执行。两份 Coq profile 分别通过 17 / 23 与 7 / 16 项裁决和范围检查，17 个核心模块的公理和不安全标记审计为空。

[一字节标签样例](../bootstrap/examples/byte_tags.cappu)使用普通结构放置 u8 标签和裸 union。C11 的静态断言核对标签在偏移 0、载荷在偏移 4、整体大小 8、对齐 4。样例把 ASCII 数字转换成 usize，并读取构造时已知的活跃成员。标签分支本身未提供活跃成员证明，L38 的不变量和 L82 的公开归宿仍待实现。

[统一验收](../build/verification/4d25a15492564754916f31d95f0fcf77/report.json)八项门槛通过，覆盖 368 项 Rust 测试和 67 个固定用例。两套 Coq 源码轮廓分别通过 17 / 24 和 7 / 17 项裁决及范围检查，17 个核心模块的假设与不安全检查标记审计为空。
