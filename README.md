# Cappu

Cappu 是一门面向内核与基础设施的系统编程语言实验：数据布局可预测，资源状态由类型检查器追踪。下面的示例都能用当前的 Rust stage 0 编译器检查、解释执行或构建为本机程序，源码位于 [bootstrap/examples/tour/](bootstrap/examples/tour/)。

## 语言速览

### 资源必须有去处

`linear concept` 声明一种必须被处理的能力。`+Reserved` 表示值携带这项能力，`~Reserved` 表示函数会消耗它。成功预留的发送槽必须提交或回滚，即使它包在 `Option` 里也不能悄悄丢掉。

```rust
linear concept Reserved {}
class Slot {}

extern fn reserve() -> Option<Slot +Reserved>;
extern fn commit(slot: Slot ~Reserved);
extern fn rollback(slot: Slot ~Reserved);

fn send(ready: bool) {
    match reserve() {
        Some(slot) => {
            if ready { commit(slot); } else { rollback(slot); }
        },
        None => {},
    }
}
```

删掉 `else` 分支后，`ready` 为假的路径会遗失这个槽，编译器拒绝：

```text
send_leak.cappu:11:13: error[E3003]: branches disagree about ownership of 'slot'
```

重复提交同一个槽同样会被拒绝（E3001）。

### 一个资源，多项能力

同一个对象可以同时携带多项能力，函数签名写明它消耗哪些、保留哪些：

```rust
linear concept Reserved {}
linear concept Live {}
class Ticket {}

extern fn issue() -> Ticket +Live +Reserved;
extern fn activate(ticket: Ticket +Live ~Reserved) -> Ticket +Live;
extern fn release(ticket: Ticket ~Live);

fn main() {
    let ticket = activate(issue());   // 消耗 Reserved，保留 Live
    release(ticket);                  // 消耗 Live
}
```

漏掉 `release` 时报 E3002：`Ticket +Live still carries a linear obligation`。把 `issue()` 的结果直接交给 `release`，会因为多出的 `Reserved` 而类型不匹配。

### 失败时交回原值

可能失败的操作不会吞掉参数。`vec_try_push` 在扩容失败时把原值放在 `Some` 中交回，向量保持原状：

```rust
fn main() -> u32 {
    let mut values = vec_new::<u32>();
    match vec_try_push(&mut values, 7) {
        Some(original) => { return original; },
        None => { return vec_get_copy(&values, 0) + 100; },
    }
}
```

正常运行返回 107；用 `--heap-budget 0` 模拟分配失败时返回 7。单元素堆的做法相同：先用 `heap_reserve` 预留空间，预留成功后才用 `heap_init` 交出值。

### 整数不会静默回绕

整数运算和 `as` 转换都带检查，越界时 Trap，不会回绕或截断：

```rust
fn main() -> u8 {
    let a: u8 = 200;
    let b: u8 = 100;
    return a + b;    // error[E4010]: integer operation is outside its defined domain
}
```

`300usize as u8` 同样会 Trap。解释器与生成的本机程序在同一位置报告同一错误。

### 共享与独占引用

`&mut` 在使用期间独占目标，活跃的共享引用不能与之重叠：

```rust
type Counter = { hits: u32 };

fn bump(counter: &mut Counter) {
    counter.hits = counter.hits + 1;
}

fn main() -> u32 {
    let mut c = Counter { hits: 0 };
    let view = &c;
    bump(&mut c);       // error[E3006]: access conflicts with an active borrow or reborrow
    return view.hits;
}
```

其他已实现的特性还有：结构体字段的部分移动、泛型函数与结构模板、带析构的名义数据类、union 与有限标签变体、`ensures ownership` 拥有摘要，以及带 `pub` / `pub read` 字段可见性的封闭模块。标准库变体见 [stdlib/](stdlib/)，完整规则见[语言规范](docs/language-design.md)。

## 运行示例

需要 Rust 和 GCC（或兼容的 C11 编译器），在仓库根目录运行：

```sh
# 检查：被拒绝的程序以退出码 1 结束并给出源码位置
cargo run --bin cappu -- check bootstrap/examples/tour/send_leak.cappu

# 解释执行：外部函数由命令行绑定为签发 / 核销，结果以 JSON 输出资源账本
cargo run --bin cappu -- run bootstrap/examples/tour/send.cappu \
    --bind reserve=issue --bind commit=consume --bind rollback=consume --choices 1

# 构建独立的本机程序
cargo run --bin cappu -- build bootstrap/examples/tour/send.cappu -o build/native/send.exe \
    --bind reserve=issue --bind commit=consume --bind rollback=consume
```

默认核心检查为 `python verify.py`；合入前全量验收为 `python verify.py --full`，覆盖 Rust 测试、本机执行对照、F0 组件和 Coq 证明，另需 Python 3 与 Coq 8.20。说明见[统一验收](docs/verification.md)。

## 项目状态

| 部分 | 状态 |
| --- | --- |
| [语言规范](docs/language-design.md) | v0.4.29，复审中，表面语法仍可能调整 |
| [bootstrap/](bootstrap/) | Rust stage 0 编译器：检查、解释执行、C11 本机代码生成 |
| [formal/](formal/) | 17 个 Coq 模块：P1 线性守恒与 Core-Cap 扩展演算的机器证明，以及与前端的投影对照 |
| [compiler/](compiler/) | 用 Cappu 编写的 F0 编译器：词法、解析、名称绑定和标量类型化 IR 已运行，C11 代码生成待实现 |
| [stdlib/](stdlib/) | 显式标签的 Option、Either、Result |

进度见[开发路线](docs/roadmap.md)，全部文档见[文档索引](docs/README.md)。参与开发前请阅读 [AGENTS.md](AGENTS.md)。
