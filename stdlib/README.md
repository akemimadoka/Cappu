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
| [alloc](alloc.cappu) | `Layout`、`GrowFailure`、`Global`、`Block<Global>` | D056 / §3.7 默认全局分配器句柄（0 字节 ZST `Global`）与公开线性拥有块 `Block<Global>`：`global`、`layout` / `layout_valid`、`alloc`、`grow`（失败经 `GrowFailure` 归还原块与错误码 `1=OutOfMemory` / `2=InvalidLayout`）、`dealloc`、`size` / `align`。 |
| [bytes](bytes.cappu) | `bytes::Bytes` | 基于 `Vec<u8>`（`Global`）的任意字节追加缓冲（不强制 UTF-8）：`new` / `from_vec` / `into_vec` / `view`（`ensures borrows` 返回 `&Vec<u8>`，可直接 `vec_as_slice`）、`len` / `is_empty` / `get` / `get_copy`、`eq_bytes` / `eq_slice`、`push_byte` / `push_slice` / `push_bytes` / `push_range` / `clear`，以及整数十进制/十六进制（含零填充）格式化、C11 安全三位八进制字节转义与 JSON 片段写出（多字节写出遇 OOM 自动回滚至原长度并返回 `false`）。 |
| [option](option.cappu) | `option::Option<T>` | `some`、`none`、共享查询 `is_some`。拥有匹配用 `Some(value)` 与 `None`。 |
| [either](either.cappu) | `either::Either<L, R>` | `left`、`right`。拥有匹配用 `Left(value)` 与 `Right(value)`。 |
| [intern](intern.cappu) | `intern::Interner` | RFC #120 P1 名字表（bytes → `usize` 驻留表，基于 `Vec` / `Global`）：`new`、`len` / `is_empty`、`intern_slice` / `intern_bytes`、`lookup_slice` / `lookup_bytes`、`entry_start` / `entry_len` / `pool_view`（零拷贝只读视图）、`eq_slice`、`copy_to_bytes`；OOM 时原子回滚并返回 `Option.None`。 |
| [io](io.cappu) | `io::IoError`、`io::BufferError` | RFC #120 首批 I/O 与原子发布：`arg_count` / `arg` / `arg_into`（`--` 后的程序参数）、按路径整文件读写 `read_file` / `read_file_into` / `write_file` / `write_file_owned`（`create_new` 语义，失败保留已有文件并通过 `BufferError` 交还拥有缓冲）、`mkdir` / `remove_file` / `rename` 与 `write_file_atomic` / `write_file_atomic_owned`（独立临时文件 + 同文件系统原子替换，`rename` 失败尝试删除临时文件并归还拥有缓冲，不含 `fsync`）、`write_stdout` / `write_stderr`（含拥有缓冲变体）、`set_exit` 与可区分 `IoError`。 |
| [result](result.cappu) | `result::Result<T, E>` | `ok`、`err`、`try_own`。拥有匹配用 `Ok(value)` 与 `Err(value)`。 |
| [utf8](utf8.cappu) | `utf8::String`、`utf8::Scalar`、`utf8::Utf8Error`、`utf8::SliceError`、`utf8::DecodeError` | D066 文本首版（纯库，偏移按字节）：`valid_up_to` / `is_valid`（RFC 3629 严格校验），`scalar` / `code` / `scalar_len`，`next_scalar`（`Ok(None)` 为末尾，错误不移动游标），`new` / `from_utf8`（失败经 `Utf8Error` 交还原 `Vec`）/ `from_slice`（区分非法与分配失败），`as_bytes` / `into_bytes` / `len` / `is_empty` / `eq_slice`，`push_scalar` / `push_str`（分配失败保持原内容），`truncate_at`（须落在标量边界）/ `clear`。`Str<@s>` 与无前缀字面量待后续阶段。 |
| [sort](sort.cappu) | — | RFC #120 P1 固定比较原地排序与二分查找（无堆分配、非递归迭代堆排序，最坏 $O(n \log n)$）：`sort_u32` / `sort_usize` / `sort_i32`、`is_sorted_*`、`lower_bound_*`、`binary_search_*`（命中返回 `Ok(index)`，未命中返回 `Err(insert_pos)`）。 |

`result::try_own(value)` 返回 `Result<Owned<T>, T>`。成功时把原值交给堆所有者，失败时把原值直接交回。三个库类的布局均为显式 `u8` 标签和私有 union。正常编译走与其他项目依赖相同的模块与类型检查流程。

当前 Stage 0 调用方可显式导入库的 `Option`，并可在同一模块使用 M0 的非限定 `Option<T>` 与 `Option.Some` / `Option.None`。这两种类型保持独立的名义身份。单分支构造器用 `ensures case` 公开保证，`none::<T>()` 因此可以在调用方直接清理，即使 T 带线性义务。`is_some` 返回布尔值，跨调用的版本事实仍待接通。三个库类均支持 `match &value` 与 `match &mut value` 的[借用匹配](../docs/bootstrap/union.md#借用匹配)。三者均声明了[条件 Copy](../docs/bootstrap/union.md#条件-copy)：载荷全部可复制时整值可复制。形式化表示对应仍待接通。

[跨包验收样例](../bootstrap/examples/stdlib_variants/cappu.toml)覆盖同型 Either 载荷、显式和逻辑 Option 共存，以及 try_own 的分配成功与失败。[设计与实现边界](../docs/bootstrap/union.md#标准库变体)
