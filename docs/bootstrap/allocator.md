# Stage 0 分配器句柄与线性拥有块（D056 单元 1）

本文件记录 Stage 0（[bootstrap/](../../bootstrap/)）与 [stdlib/alloc.cappu](../../stdlib/alloc.cappu) 对 [D056](../design-discussions.md#d056) / [§3.7](../language-design.md#37-显式分配器句柄线性拥有块与默认全局来源d056) 的单元 1 实现范围、与规范签名的具体差异及验收边界。

## 当前支持范围（单元 1）

- **默认全局句柄 `Global`**：0 字节 ZST（`Copy`、`has_storage() == false`），由 `alloc_global()` / `std::alloc::global()` 构造；作为结构体 / 类字段时在 C11 中完全擦除，不产生空结构填充。
- **内建容器默认实参展开**：`Owned<T>` 与 `Owned<T, Global>` 统一展开为同一 `Ty::Owned(T)`（C11 内部 ABI `1 * usize`）；`Vec<T>` 与 `Vec<T, Global>` 统一展开为同一 `Ty::Vector(T)`（C11 内部 ABI `3 * usize`）。对 `Owned`、`Vec` 或 `Block` 传入非 `AllocHandle` 类型实参在编译期报 `E2012`。
- **公开线性拥有块 `Block<Global>`**：真实线性不可丢弃类型（`3 * usize`），隐式丢弃报 `E3002`，重复释放报 `E3001`，存活借用期间 `grow` 或 `dealloc` 报 `E3006`。
- **任意 2 的幂对齐与跨零转换**：`layout_valid` 校验 `align >= 1` 为 2 的幂且向上对齐不溢出 `isize::MAX`。C11 运行时（`native_runtime.c`）通过超额 `malloc` + 前置原指针实现任意 2 的幂对齐（含 32 / 64 / 4096 等超过 `_Alignof(max_align_t)` 的高对齐），与 Rust 解释器逐行一致。实际零大小操作（`alloc(0)`、`0 -> 0`、`dealloc(0)`）不产生堆事件；`0 -> N` 与 `N -> 0` 分别触发真实申请与释放。

## 与 §3.7 规范签名的当前差异与边界

1. **底层原语与标准库包装分层**：Stage 0 底层原语提供 `block_alloc(h, size, align) -> Option<Block<Global>>`（不区分错误种类）与原地修改的 `block_try_grow(&mut Block<Global>, new_size, new_align) -> u8`（`0=Ok`、`1=OutOfMemory`、`2=InvalidLayout`）；[stdlib/alloc.cappu](../../stdlib/alloc.cappu) 再通过前置 `block_layout_valid` 检查与 `GrowFailure { block, error }` 将其包装为 `alloc -> Result<Block<Global>, u8>` 与 `grow -> Result<Block<Global>, GrowFailure>`。
2. **尚无 `Block` 内容读写与地址观测接口**：本单元未向安全代码暴露裸字节读写或地址查询，因此 L95 ② 中“失败时原地址与已初始化内容保持不变”当前仅通过元数据（`size`/`align`）与 `--trace-heap` 轨迹核验，待后续容器/受检读写接通后再补齐内容与地址保持观测。
3. **尚未开放的组合**：`Vec<Block<Global>>` 与经 `&mut Block<Global>` 的整值替换暂报范围不支持（`E0002`）；`ArenaHandle<@r>` 后备存储租约（单元 2）、`PoolHandle`、`DynAlloc`、`split`/`merge` 协议及 F0 前端接通均不在本单元范围内。

## 运行方式

```powershell
cargo test --offline --test allocator_global
```
