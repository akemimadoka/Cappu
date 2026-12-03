# Cappu 标准库的显式变体

在使用方的 `cappu.toml` 中将 `std` 指向本目录的 [包清单](cappu.toml)。依赖项的路径相对于使用方的清单。

```toml
[dependencies]
std = "../stdlib/cappu.toml"
```

```rust
import std::option as option;
import std::result as result;

fn number(value: option::Option<u32>) -> result::Result<u32, bool> {
    match value {
        Some(n) => { return result::ok::<u32, bool>(n); },
        None => { return result::err::<u32, bool>(false); },
    }
}
```

| 模块 | 类型 | 入口与匹配成员 |
| --- | --- | --- |
| [option](option.cappu) | `option::Option<T>` | `some`、`none`、共享查询 `is_some`。拥有匹配用 `Some(value)` 与 `None`。 |
| [either](either.cappu) | `either::Either<L, R>` | `left`、`right`。拥有匹配用 `Left(value)` 与 `Right(value)`。 |
| [result](result.cappu) | `result::Result<T, E>` | `ok`、`err`、`try_own`。拥有匹配用 `Ok(value)` 与 `Err(value)`。 |

`result::try_own(value)` 返回 `Result<Owned<T>, T>`。成功时把原值交给堆所有者，失败时把原值直接交回。三个库类的布局均为显式 `u8` 标签和私有 union。正常编译走与其他项目依赖相同的模块与类型检查流程。

当前 Stage 0 调用方可显式导入库的 `Option`，并可在同一模块使用 M0 的非限定 `Option<T>` 与 `Option.Some` / `Option.None`。这两种类型保持独立的名义身份。单分支构造器用 `ensures case` 公开保证，`none::<T>()` 因此可以在调用方直接清理，即使 T 带线性义务。`is_some` 返回布尔值，跨调用的版本事实仍待接通。三个库类均支持 `match &value` 与 `match &mut value` 的[借用匹配](../docs/bootstrap/union.md#借用匹配)。三者均声明了[条件 Copy](../docs/bootstrap/union.md#条件-copy)：载荷全部可复制时整值可复制。形式化表示对应仍待接通。

[跨包验收样例](../bootstrap/examples/stdlib_variants/cappu.toml)覆盖同型 Either 载荷、显式和逻辑 Option 共存，以及 try_own 的分配成功与失败。[设计与实现边界](../docs/bootstrap/union.md#标准库变体)
