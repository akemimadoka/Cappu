# 工程综合独立复审（第 3 轮补充）

- **审查人 / 署名**：Antigravity (Google DeepMind)
- **审查日期**：2026-12-01
- **审查基线**：`7df0619`（`docs(reviews): record third follow-up of round-3 review`，紧接 `81fe4d7`）。所有编译、运行与探针复现均在仓库外通过 `git archive 7df0619` 导出的干净快照上执行，未触碰当前工作树中尚未提交的 `io_set_exit` WIP 改动。
- **审查范围**：[语言规范 v0.4.24](../language-design.md) 近期新增条款；`bootstrap/src/` 检查器、所有权与借用分析、泛型单态化、多模块可见性、解释器与 C11 后端；`stdlib/` 标签变体；`compiler/src/` 自举 F0 词法/语法前端；`formal/coq/theories/{CallContracts,CallSimulation}.v` 与 `formal/verify_bootstrap.py`、`verify.py`。
- **与第 3 轮主报告的去重说明**：本报告严格排除了已在 [project-review-r3.md](project-review-r3.md)（含三次复核，`R3-H1`–`R3-F9`）中记录的问题，仅报告新发现且已在 `7df0619` 实测复现的缺陷与边界。
- **结论**：核心所有权模型、标签不变量防绕过机制、解释器与 C11 清理顺序及 Coq `CallContracts`/`CallSimulation` 证明整体扎实；本轮独立复审未在 `7df0619` 上发现可导致内存安全破坏、线性票据逃逸或双后端静默分歧的高危漏洞，共确认 **3 项中优先级、3 项低优先级**新问题（编号 `R3G-M1`–`M3`、`R3G-L1`–`L3`）。

---

## 验证摘要

以下检查均在 `git archive 7df0619` 导出的独立快照上执行：

| 检查项 | 结果 | 备注 |
| --- | --- | --- |
| `cargo build --offline --bin cappu`（快照） | 通过 | dev 构造正常，未修改工作树 |
| `cargo test --workspace --offline`（快照） | 仅 1 项失败 | `owned_summaries::tagged_routes_reject_missing_duplicate_and_replacement_identities` 因 CRLF 行尾触发已有问题 [R3-F9](project-review-r3.md#r3-f9--中--在-windows-新克隆上-rust-tests-失败测试依赖-lf-行尾)，其余测试通过 |
| 专项对抗探针（`cappu check` / `run` / `build` + 本机 `-std=c11 -O2 -Wall -Wextra -Werror -pedantic`） | 30+ 组对照 | 复现全部 6 项新问题；同时验证了多组高风险交叉场景的双后端一致性（见[第四节](#四已核查并确认稳固的高风险交叉区域)） |

---

## 一、中优先级发现

### R3G-M1 · 中 · 非 `Copy` 的 `Option<T>` 与带 `ensures case` 的标准库标签类在 `if` / `while` 中误报 `E3003`

- **位置**：[value_info.rs](../../bootstrap/src/value_info.rs) 第 365–405 行（`forget_facts`）、第 458–518 行（`join_slot`）；[check.rs](../../bootstrap/src/check.rs) 第 1973–2003 行（`7df0619` 行号）。
- **现象与复现**：
  1. 对内建 `Option<Vec<u8>>`、`Option<Owned<i32>>` 等非 `Copy` 的可变局部：
     ```cappu
     fn main() -> usize {
         let mut opt: Option<Vec<u8>> = None;
         let flag: bool = true;
         if flag {
             opt = Some(vec_new::<u8>());
         }
         match opt {
             Some(v) => { return vec_len(&v); },
             None => { return 99usize; },
         }
     }
     ```
     在 `7df0619` 上 `cappu check` 报 `E3003: branches disagree about ownership of 'opt'`。将赋值改为 `let _ = replace(&mut opt, Some(vec_new::<u8>()));`、或改写为 `while` 循环、或将元素换为 `Owned<i32>` 均触发 `E3003`；而将元素换为 `Copy` 的 `i32` 时正常通过并运行。
  2. 对带 `ensures case` 的标准库标签类（如 `std::option::Option<Vec<u8>>`）：
     ```cappu
     import std::option as opt;
     pub fn main() -> usize {
         let mut o = opt::none::<Vec<u8>>();
         let mut i: i32 = 0;
         while i < 2 {
             o = opt::some::<Vec<u8>>(vec_new::<u8>());
             i = i + 1;
         }
         match o {
             Some(v) => { return vec_len(&v); },
             None => { return 99usize; },
         }
     }
     ```
     在 `7df0619` 上 `cappu check` 报 `E3003: loop backedge changes ownership or an input consumption obligation`。
- **根因**：
  1. `ValueInfo::forget_facts` 第 394 行仅在 `self.ty.copyable()` 为真时才执行 `*self = Self::new(self.ty.widened())`。对非 `Copy` 的 `Option<T>`，`let mut` 与 `StmtKind::Assign` 调用的 `forget_copy_facts()` 不会把 `Cases::NONE` / `Cases::SOME` 放宽为 `Cases::BOTH`。
  2. `ValueInfo::join_slot` 第 464–467 行仅处理 `Ty::Record`，完全没有处理 `Ty::Option`；当分支两侧分别携带 `Cases::NONE` 与 `Cases::SOME` 时，`a.ty == b.ty` 为假，直接返回 `None`。
  3. 对标准库标签类，`forget_facts` 第 368 行仅在 `opaque_write && !self.ty.has_linear()` 时将 `Content::Union` 重置为 `Content::Declared`；`let mut` 与 `Assign` 调用 `forget_copy_facts()`（`opaque_write == false`）保留了 `ensures case None` / `Some` 产生的单成员窄化，导致 `while` 回边判定 `self.env != header`。（Claude 的 [R3-F5](project-review-r3.md#r3-f5--低--条件切换-copy-union-成员的循环被当作所有权变化拒绝) 仅记录了 `Copy` 裸 union 的循环回边，未覆盖上述两类更常见的仿射 `Option` 与标准库变体。））
- **建议**：
  - 在 `let mut` 初始化、赋值与 `forget_copy_facts` 中，对不含线性义务（`!has_linear()`）的 `Ty::Option` 放宽 `Cases` 并对无线性成员的 `Content::Union` 归一到 `Content::Declared`；
  - 在 `ValueInfo::join_slot` 中补充 `Ty::Option` 分支：当 `a.ty.same_shape(&b.ty)` 且 `a.origin == b.origin` 时，合并 `Cases` 位掩码并按需合并 `Some` 载荷。

### R3G-M2 · 中 · `StmtKind::Assign` 以 `needs_cleanup` 代替可丢弃判定，阻断无析构仿射 `class`（含 `std::option::Option<i32>`、`std::result::Result<i32, u8>`）的普通赋值

- **位置**：[check.rs](../../bootstrap/src/check.rs) 第 1986–2003 行（`7df0619` 第 1990 行）。
- **现象与复现**：
  `StmtKind::Assign` 的前置守卫写为：
  ```rust
  if !storage.copyable() && !crate::destruction::needs_cleanup(&storage) {
      return Err(Diagnostic::unsupported(
          stmt.span,
          "non-Copy replacement requires owned storage summaries",
      ));
  }
  ```
  由于名义 `class` 默认非 `Copy`，所有**不含自定义 `drop` 且不含堆成员**的仿射 `class` 都同时满足 `!copyable() && !needs_cleanup()`，导致：
  - `let mut o = opt::none::<i32>(); o = opt::some::<i32>(42);`（使用 [stdlib/option.cappu](../../stdlib/option.cappu)）→ `E0002`；
  - `let mut r = res::err::<i32, u8>(1u8); r = res::ok::<i32, u8>(42);`（使用 [stdlib/result.cappu](../../stdlib/result.cappu)）→ `E0002`；
  - `fn work<T: allow drop>(x: T)` 内给 `let mut o: Option<T>` 赋值（定义期 `T` 既不 `copyable` 也不 `needs_cleanup`）→ `E0002`；
  - `class Box { pub x: i32 }` 执行 `b = Box { x: 2 };` 报 `E0002`，但等价的 `let _ = replace(&mut b, Box { x: 2 });` 却可以通过并正确执行；
  - 反观 `std::option::Option<Vec<u8>>` 却允许赋值（仅因为 `Vec<u8>` 让 `needs_cleanup` 返回 `true`）。
- **影响**：标准库变体在载荷为标量或普通 `struct` 时反而不能做 `let mut` 覆写，且与泛型 `T: allow drop` 和 `replace` 的行为明显不一致。
- **建议**：将守卫条件改为基于所有权可覆写性判断（如 `!storage.copyable() && !(storage.droppable() && !storage.has_linear())`，若需要保留对部分移出后含线性字段结构体的重赋值支持，可保留 `|| needs_cleanup(&storage)`），并继续依赖紧随其后的 `self.drop_value(old, ...)` 防止覆盖未核销线性义务。

### R3G-M3 · 中 · `emit-coq-calls` 提前执行 Rust `ownership::resolve`，使签名非法负例无法到达 Coq `CallContracts.check_signature`

- **位置**：[coq_calls.rs](../../bootstrap/src/coq_calls.rs) 第 1–2、61 行；[resolve.rs](../../bootstrap/src/resolve.rs) 第 547 行；[call-cases.json](../../formal/call-cases.json)。
- **现象与复现**：
  `coq_calls.rs` 文件头注明不依赖 Rust 所有权检查器导出语法与签名，但 `emit_inner` 第 61 行直接调用了 `resolve::resolve(&mut program)?`，而 `resolve::resolve` 第 547 行会执行 `ownership::resolve`。实测两个签名本身非法的程序：
  - `fn bad_sig(t: Ticket +A +B) -> Ticket +B { return t; }`（遗漏 `~A`）；
  - `fn drop_linear(t: Ticket +A) -> void { return (); }`（`void` 返回未消费线性输入）。
  执行 `cappu emit-coq-calls` 均直接以 `rc=1` 报错 `E2009: owned inputs need unique return leaves; write an explicit ownership summary`，完全未输出 Coq 模块。
- **影响**：[call-cases.json](../../formal/call-cases.json) 中现有 4 个负例（`fake_partial`、`fake_full`、`wrong_callee_shape`、`forgot_remaining`）全部属于“签名合法、函数体非法”的情形；`CallContracts.check_signature` 在 `verify_bootstrap.py` 的跨前端负例对照中实际上处于未被演练状态。
- **建议**：在 `resolve` 中拆出跳过 `ownership::resolve` 的解析入口供 `coq_calls.rs` 使用，直接从参数 `ty`、`consumed` 与返回 `result` 导出 Coq `Signature`，并在 `formal/call-cases.json` 中补齐签名非法负例。

---

## 二、低优先级发现

### R3G-L1 · 低 · 一元负号常量折叠放过无符号零字面量 `-0u8` / `-0u32` / `-0usize`（含 `-(0u8)`）

- **位置**：[syntax.rs](../../bootstrap/src/syntax.rs) 第 1359–1381 行、第 1436–1452 行。
- **现象与复现**：`expr_prefix` 在折叠 `UnaryOp::Neg` 与非负字面量时检查 `if literal >= 0`，未校验字面量后缀，且 `expr_group` 拆掉了括号。结果：
  - `let z: u8 = 0u8; return -z;` → 正确报 `E2005: invalid unary operand type`；
  - `return -0u8;`、`return -(0u8);`、`let b: u32 = -0u32;`、`let c: usize = -0usize;` → 均通过 `check`、`run` 与 `build` 并返回 `0`。
- **建议**：在字面量负号折叠处限定 `matches!(suffix, None | Some(IntTy::I32))`，让带无符号后缀的 `-0u8` 等走正常 `UnaryOp::Neg` 检查并报 `E2005`。

### R3G-L2 · 低 · 自举词法器 `compiler/src/lexer.cappu` 与引导前端对垂直制表符 `\x0b`（VT）裁决不一致

- **位置**：[lexer.cappu](../../compiler/src/lexer.cappu) 第 58 行 vs [syntax.rs](../../bootstrap/src/syntax.rs) 第 604 行。
- **现象与复现**：`lexer.cappu:58` 判定空白为 `byte == 32 || (byte >= 9 && byte <= 13)`，将 `11`（`\x0b`, VT）视为空白跳过；而引导前端使用 Rust `u8::is_ascii_whitespace()`，仅接受 `9, 10, 12, 13, 32`（不含 `11`）。
  - 实测含 `\x0b` 的源码：`cappu check` 报 `E0001: unexpected character`；
  - `compiler/src/lexer.cappu` 对字节序列 `fn\va` 正常返回 2 个 token。
- **建议**：将 `lexer.cappu:58` 收紧为 `byte == 32 || byte == 9 || byte == 10 || byte == 12 || byte == 13`，与引导词法器对齐。

### R3G-L3 · 低 · `visibility::has_private_field` 未递归遍历堆容器与引用类型（防御性缺口）

- **位置**：[visibility.rs](../../bootstrap/src/visibility.rs) 第 98–109 行。
- **说明**：`has_private_field` 当前仅递归 `Ty::Record` 和 `Ty::Option`，未处理 `Ty::Owned`、`Ty::HeapSlot`、`Ty::Vector`、`Ty::SharedRef`、`Ty::MutRef`。目前其唯一调用点 [runtime.rs](../../bootstrap/src/runtime.rs) 第 2156 行（`check_entry_result`）之前已由 `heap::owns_heap` 拦住了堆句柄（且入口返回不允许引用），因此当前无实际越权；但若后续将该辅助函数复用到其他接口边界检查，容易漏检嵌套在堆/引用内的私有字段。建议顺手补全递归分支。

---

## 三、对当前工作树未提交 WIP 的提示（不计入 `7df0619` 缺陷）

审查期间注意到工作树存在未提交改动（`bootstrap/src/{vector,check,c11}.rs`、`bootstrap/src/native_runtime.c`、`compiler/cappu.toml`、`compiler/src/main.cappu`），正在引入 `io_set_exit` 原语。目前该原语仅接入了检查器与 C11 后端，尚未接入 `runtime.rs` 与 `ir.rs`；后续提交前请补齐解释器/IR 与 C11 的退出码对照测试。

---

## 四、已核查并确认稳固的高风险交叉区域

以下交叉路径在 `7df0619` 上均经源码核查及“解释器 vs C11 本机二进制（`-std=c11 -O2 -Wall -Wextra -Werror -pedantic`）”实测对照，未发现越权、泄漏、UB 或语义分歧：

1. **标签不变量与部分写入防护**：[visibility.rs](../../bootstrap/src/visibility.rs) 第 82–92 行正确阻止模块内对受不变量约束的 `tag`/`payload` 字段进行原地赋值或 `&mut` 借用；[tagged.rs](../../bootstrap/src/tagged.rs) 第 61–66 行正确禁止同时声明 `drop(&mut self)` 与 `pub match`。
2. **清理顺序与 drop flag 一致性**：嵌套标签类（`Outer<Inner<Drop>>`）、带 `invariant + drop` 的类、零存储带 `drop` 的类放入 `Vec<Z>` / `Owned<Z>`、自赋值 `v = v` / `z = z`、含线性 `Ticket` 与 `Vec<u8>` 结构体的部分移出后重赋值、以及标签类部分移出活跃成员后的余项清理，解释器与 C11 的返回值及 `observe` 事件序列完全一致。
3. **泛型单态化后的二次检查**：[lib.rs](../../bootstrap/src/lib.rs) 第 111 行在 `generics::monomorphize` 后再次运行 `check::check`，实测可拦住借泛型裸 `union BareU<T>` 注入 `Owned<i32>` 绕过 `check_cleanup_shape` 的路径。
4. **Coq 证明与审计链路**：[CallContracts.v](../../formal/coq/theories/CallContracts.v) 与 [CallSimulation.v](../../formal/coq/theories/CallSimulation.v) 结构清晰、无公理逃逸，[formal/verify.py](../../formal/verify.py) 的 `coqchk` 上下文审计完整。

---

## 附录：探针复现方式

所有探针均在仓库外临时目录执行（保留工作区干净）：

```pwsh
git archive 7df0619 | tar -x -C <临时目录>
$env:CARGO_TARGET_DIR = "<临时target目录>"
cargo build --manifest-path "<临时目录>\Cargo.toml" --offline --bin cappu
& "<临时target目录>\debug\cappu.exe" check <probe>.cappu
```

---

*签署：Antigravity (Google DeepMind) · 2026-12-01*
