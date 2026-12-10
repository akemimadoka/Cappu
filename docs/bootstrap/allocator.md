# Stage 0 分配器句柄、线性拥有块与区域（D056 单元 1、2a、2b）

本文件记录 Stage 0（[bootstrap/](../../bootstrap/)）与 [stdlib/alloc.cappu](../../stdlib/alloc.cappu) 对 [D056](../design-discussions.md#d056) / [§3.7](../language-design.md#37-显式分配器句柄线性拥有块与默认全局来源d056) 的实现范围、与规范签名的具体差异及验收边界。单元 2 拆为 2a 最小区域核心与 2b `ArenaHandle<@r>` 后备存储租约，见下文两节。

## 当前支持范围（单元 1）

- **默认全局句柄 `Global`**：0 字节 ZST（`Copy`、`has_storage() == false`），由 `alloc_global()` / `std::alloc::global()` 构造；作为结构体 / 类字段时在 C11 中完全擦除，不产生空结构填充。
- **内建容器默认实参展开**：`Owned<T>` 与 `Owned<T, Global>` 统一展开为同一 `Ty::Owned(T)`（C11 内部 ABI `1 * usize`）；`Vec<T>` 与 `Vec<T, Global>` 统一展开为同一 `Ty::Vector(T)`（C11 内部 ABI `3 * usize`）。对 `Owned`、`Vec` 或 `Block` 传入非 `AllocHandle` 类型实参在编译期报 `E2012`。
- **公开线性拥有块 `Block<Global>`**：真实线性不可丢弃类型（`3 * usize`），隐式丢弃报 `E3002`，重复释放报 `E3001`，存活借用期间 `grow` 或 `dealloc` 报 `E3006`。
- **任意 2 的幂对齐与跨零转换**：`layout_valid` 校验 `align >= 1` 为 2 的幂且向上对齐不溢出 `isize::MAX`。C11 运行时（`native_runtime.c`）通过超额 `malloc` + 前置原指针实现任意 2 的幂对齐（含 32 / 64 / 4096 等超过 `_Alignof(max_align_t)` 的高对齐），与 Rust 解释器逐行一致。实际零大小操作（`alloc(0)`、`0 -> 0`、`dealloc(0)`）不产生堆事件；`0 -> N` 与 `N -> 0` 分别触发真实申请与释放。

## 与 §3.7 规范签名的当前差异与边界

1. **底层原语与标准库包装分层**：Stage 0 底层原语提供 `block_alloc(h, size, align) -> Option<Block<Global>>`（不区分错误种类）与原地修改的 `block_try_grow(&mut Block<Global>, new_size, new_align) -> u8`（`0=Ok`、`1=OutOfMemory`、`2=InvalidLayout`）；[stdlib/alloc.cappu](../../stdlib/alloc.cappu) 再通过前置 `block_layout_valid` 检查与 `GrowFailure { block, error }` 将其包装为 `alloc -> Result<Block<Global>, u8>` 与 `grow -> Result<Block<Global>, GrowFailure>`。
2. **尚无 `Block` 内容读写与地址观测接口**：本单元未向安全代码暴露裸字节读写或地址查询，因此 L95 ② 中“失败时原地址与已初始化内容保持不变”当前仅通过元数据（`size`/`align`）与 `--trace-heap` 轨迹核验，待后续容器/受检读写接通后再补齐内容与地址保持观测。
3. **尚未开放的组合**：`Vec<Block<Global>>` 与经 `&mut Block<Global>` 的整值替换暂报范围不支持（`E0002`）；`PoolHandle`、`DynAlloc`、`split`/`merge` 协议及 F0 前端接通均不在本单元范围内。

## 单元 2a：最小区域核心

只实现 §3.2 / §3.7 中租约直接依赖的子集，不提供 `arena.alloc` / `Ptr<@r, T>`、`RegionStorable`、`pack` / `open`、区域借用凭证或存在包装容器。

- **品牌与类型**：词法单元 `@r` 是刚性区域品牌。函数可声明品牌形参 `fn f<@r, T>(...)`，可与类型形参混排；类型声明上的品牌形参报 `E2018`。`Arena<@r>` 是内联区域拥有者，不可复制、可丢弃，C11 内部表示为一个块链表头（`1 * usize`，生成代码带静态断言）。
- **构造与代际**：内建 `arena_new()` 与 `arena_reset(a)` 在各自源码位置打开一个匿名新身份。局部绑定时隐式打开，Stage 0 不提供命名语法。`arena_reset` 消费旧拥有者并释放其全部后备块，旧品牌与新品牌互不相容。同一源码位置在循环中每次产生新的运行期区域；匿名品牌无法写出，也不能存放在任何外层位置，所以按源码位置取身份是安全的。
- **调用处合一**：调用带品牌形参的函数时，按实参类型绑定每个 `@r`，嵌套调用的结果先按其自身实参绑定品牌；同一 `@r` 绑定到两个不同身份，或无法推断，报 `E2018`。函数体内的品牌形参是刚性的，互不相等，也不等于任何新身份。
- **逃逸与伪造拒绝（`E2018`）**：
  - 签名中只出现在返回类型的品牌（由调用方选择身份）被拒绝；
  - 未声明的品牌名被拒绝；
  - 用不同身份的值替换（赋值、返回、传参）被拒绝；
  - `Arena<@r>` 只能直接或经一层引用出现在局部、形参与返回值中。放入字段、`Option`、`Vec`、`Owned` / `HeapSlot` 载荷或用作类型实参（包括不存储该形参的 phantom 模板实参，无论写在类型中还是显式构造中），均被拒绝，包括由推断产生的这些类型。
- **销毁**：隐式清理与 `arena_reset` 按分配逆序逐个释放区域内的块，不对区域内的值执行析构器。块由单元 2b 的 `Vec<T, ArenaHandle<@r>>` 申请。
- **接口边界**：同一项目内的模块可以公开并调用带品牌的函数。J1 `scalar-v1` 接口对区域类型继续报 `E0002`。

验收见 [arena_core](../../bootstrap/tests/arena_core.rs)：跨模块、循环、重置、嵌套调用、类型与品牌混合泛型的程序在解释器与实际 C11 本机程序中输出与堆轨迹一致，另有 27 个拒绝用例覆盖上述规则、phantom 实参及移出后使用。

## 单元 2b：`ArenaHandle<@r>` 后备存储租约

- **句柄与容器**：`arena_handle(&a)` 产出 `ArenaHandle<@r>`，是指向内联 `Arena<@r>` 的 Copy 指针（`1 * usize`）。`vec_new_in::<T>(h)` 产出 `Vec<T, ArenaHandle<@r>>`，内部为 Global 向量的三个字段加句柄，共 `4 * usize`，C11 静态断言核对。现有向量操作（`vec_try_push`、`vec_pop`、`vec_len`、`vec_get_copy`、`vec_set_copy`、`vec_as_slice`）都可用；字节 I/O 只接受 Global 向量，`Owned<T, ArenaHandle<@r>>` 尚未实现（均报 `E0002`）。
- **存储**：扩容向区域申请新块并复制已有元素，旧块留在区域中，`dealloc` 为 no-op。块头保存链表指针，`--heap-budget` 与 `--trace-heap` 按载荷请求计数，两个后端逐行一致；扩容失败时向量不变，待插元素经 `Some` 交还。向量清理只逆序析构元素，不产生释放事件；元素无需清理时整个向量无清理项。
- **租约（`E3006`）**：区域在以下时刻须保持原位，否则拒绝。
  - **移出或重置**（`let b = a`、传参、`arena_reset(a)`、`return a`）：同品牌的句柄或向量之后仍被使用，或仍有待执行的隐式清理；区域向量的存活借用（含 `vec_as_slice` 切片和 `slice_get` 元素引用）也计入。
  - **作用域结束销毁**：比它晚销毁的同品牌值（更早绑定的局部或外层局部）仍已初始化。
  - **函数返回时销毁**：比它晚销毁的同品牌值仍有待执行的清理，或返回值本身使用该区域。
  
  - **同一调用**：按值传入 `Arena<@r>` 的调用中，其他实参（句柄、区域向量或对它们的引用）不能使用该区域的后备存储。
  
  经 `&mut Arena<@r>` 不能重置或替换区域（新身份的品牌不同）。
- **品牌**：句柄、区域向量与 `Arena<@r>` 适用同一套调用处合一与逃逸规则；它们不能放进字段、`Option` 或其他容器，区域向量的元素也不能带品牌。

验收见 [arena_handle](../../bootstrap/tests/arena_handle.rs)：
- 分块扩容、元素逆序析构且无释放事件、重置与退出时按分配逆序释放、预算耗尽时的失败归还，在解释器与实际 C11 本机程序中输出、观测事件和堆轨迹逐行一致；
- 4 × usize / 1 × usize 静态断言；
- 19 个拒绝用例覆盖租约（含跨重置的切片 / 元素引用和同一调用中的句柄、向量、切片）、品牌混用与范围边界；
- 句柄和元素无需清理的向量在最后一次使用后不再锁住区域。

## 运行方式

```powershell
cargo test --offline --test allocator_global
cargo test --offline --test arena_core
cargo test --offline --test arena_handle
```
