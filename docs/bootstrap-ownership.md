# 拥有聚合的调用摘要

R05 的接口子集规格，2026-11-30。规范裁决见 [§3.5 与 L55–L58](language-design.md)，背景见 [D011](design-discussions.md#d011)。本文列出实现工作及验收边界，写入规格不表示代码或证明已经完成。

## 固定路径与身份转交

```rust
linear concept Live {}
class Ticket {}
struct Pair { left: Ticket +Live, right: Ticket +Live }

fn combine(first: Ticket +Live, second: Ticket +Live) -> Pair
    ensures ownership {
        return.left <- first;
        return.right <- second;
    }
{
    return Pair { left: first, right: second };
}
```

源为形参名加字段 / Some 路径，目标以 return 开始。路径终点必须是资源叶；字段提升按真实子对象路径去重。首批输出归宿精确到一处返回叶，不用“返回中某处包含该类型”代替。多个相同类型叶需要显式消除歧义。每条保持承诺在输入存在时生效；可选入口缺失不要求输出也缺失。调用者只应用已检查的公开摘要，不能推断私有实现的常量标签或对返回 Some 作错误的逆向推理。

## 条件消费与能力集合

```rust
fn clean(pending: Option<Ticket +Live>)
    ensures ownership { consume pending.Some ~Live; }
{
    match pending {
        Some(ticket) => { release(ticket); },
        None => {},
    }
}
```

每个输入资源叶有独立身份，不能以形参编号代表多个字段。Some 分支核销、None 分支证为空后可汇合；存在的载荷仍需逐项交代。嵌套 Option / 结构按路径递归，不给普通表达式新增未经证明的载荷读取。

部分消费目标为输入 ~A +B、核销 A 后将原对象及 B 返回；剩余集合须精确相等。第一实现单元先接通聚合转交与全部能力消费，部分能力的账本 / 宿主跃迁另行接通并显式报告范围不支持，不能仅解析接受后静默丢掉 A 或 B。

## 实施与验收

1. 解析、名称 / 路径规范化及公开签名检查；冲突、重复、非法路径、未知能力与缺失归宿拒绝。
2. 检查器按资源叶分配来源，保留字段 / 可选载荷状态；逐出口检查消费与返回位置，调用只使用摘要。
3. 解释器和 C11 分别核对实际输入身份、可选路径存在性、消费及精确返回位置；实际编译并执行本机二进制。
4. 正例含同类型双输入、聚合拆装、字段 / 内嵌路径、条件清理、嵌套可选值、可选空路径补发；反例含交换 / 替换、丢失剩余字段、重复路径、两入一出、标签缺失和假核销。
5. 独立接通部分能力跃迁，验证逐能力账本与原身份，覆盖 L57，不能把第 1–4 项完成报告为整个 R05 完成。

原有单一载荷接口在归宿唯一时沿用，不改 M0 票据存储 ABI。固定路径不等同于完整 contract / pure / ghost 实现。有限源码的展开必须有明确资源限额，不能把共享类型 DAG 无界展开；超出原型限额报 E0002，不伪称语言拒绝。Coq 投影暂不纳入显式 ownership 摘要，须单独检查范围边界；R06 仍需源码操作语义和模拟证明。
