# 线性资源、代际区域与能力核心演算（ResourceCore）

[formal/coq/](../../formal/coq/) 包含按 v0.4.3 能力核心建立的两层可执行 Coq 形式化模型及后续 R09 表示对应，现行设计见[语言设计规范](../language-design.md)。逻辑命名空间统一为 `ResourceCore`，工程映射见 [_CoqProject](../../formal/coq/_CoqProject)。在仓库根目录运行 `python formal/verify.py` 可在干净临时目录中编译全部 21 个模块并用 `coqchk` 复核所有定理在空公理上下文下闭合。

## 模块结构

第一层保留 v0.4.1 建立的最小单类票据核心（P1 投影）；第二层 `Core-Cap` 将线性票据、DMA 环归属品牌、封存校验印章、调用步提交结果、代际区域（`Arena<@r>` / `RegionCap<@r>` / `Ptr<@r, T>`）、词法共享借用（`&local`）、动态向量容器（`Vec<T>`）及结构化分支汇合纳入同一套小步机器语义与可执行检查器中。异步 DMA 由 `CoreDMA` 在这个 CPU 所有权投影上增加设备在途计数和完成事件。涉及真实设备销毁前提的执行使用 `dma_initial` / `dma_advance` / `dma_drive`。

| 层级 | 模块 | 内容 |
| --- | --- | --- |
| P1 最小核心 | [Calculus.v](../../formal/coq/theories/Calculus.v) | 无名指令、控制流、按槽位移动 |
| P1 最小核心 | [Typing.v](../../formal/coq/theories/Typing.v) | 指令上下文推导、程序判断与可执行检查器 |
| 源码投影目标桥接 | [BootstrapBridge.v](../../formal/coq/theories/BootstrapBridge.v) | 目标函数集合、逐函数检查与整体类型化的等价定理；不定义源码翻译 |
| P1 最小核心 | [Machine.v](../../formal/coq/theories/Machine.v) | 无类型小步语义与逐票账本 |
| P1 最小核心 | [Safety.v](../../formal/coq/theories/Safety.v) | 进展、保持、正常返回及逐票守恒 |
| P1 最小核心 | [Examples.v](../../formal/coq/theories/Examples.v) | P1 可接受程序与原始机器错误轨迹 |
| Core-Cap 扩展核心 | [CoreSyntax.v](../../formal/coq/theories/CoreSyntax.v) | 品牌化资源类型、`droppable`/`copyable`/`region_storable`/`borrowable`、分支 `join_ctx`、调用步解析 `resolve_ty`、25 条原子操作与 14 类结构化控制流 |
| Core-Cap 扩展核心 | [CoreMachine.v](../../formal/coq/theories/CoreMachine.v) | 含票据/区域/环三账本、代际堆、词法帧槽与调用结果历史的无类型小步机，显式区分 `MTrapped` 与 `MFault` |
| Core-Cap 扩展核心 | [CoreTyping.v](../../formal/coq/theories/CoreTyping.v) | 拥有值检查 `check_stmt`、间接存储来源检查 `guard_flow`，以及同时要求两者通过的 `check_prog` 与反射定理 |
| Core-Cap 扩展核心 | [CoreLemmas.v](../../formal/coq/theories/CoreLemmas.v) | 栈与续体帧资源质量恒等式、向量拆分重组引理、静态品牌环境单调性与良构性保持 |
| Core-Cap 扩展核心 | [CoreVal.v](../../formal/coq/theories/CoreVal.v) | 基于单调幽灵区域表（`g_store`）与品牌赋值（`valuation`）的结构递归值类型关系，以及堆增长与区域/环/借用帧定向退役引理 |
| Core-Cap 扩展核心 | [CoreSafety.v](../../formal/coq/theories/CoreSafety.v) | 续体类型系统 `typed_k`、全局堆与借用帧不变量 `heap_wf`、保持性、进展性、无故障、CPU 活票阻止环退役的保证及三维精确守恒定理 |
| Core-Cap 扩展核心 | [CoreExamples.v](../../formal/coq/theories/CoreExamples.v) | 硬件非确定性轨迹驱动器 `mdrive` 及覆盖 P1–P3 与 L1/L6/L8/L10/L14/L16/L17/L21/L22/L28/L30 的正反例及 L29 的具体类型分类 |
| 异步设备状态 | [CoreDMA.v](../../formal/coq/theories/CoreDMA.v) | 在途计数、完成事件、硬件未完成时的销毁忙分支，以及组合执行的无故障、守恒与退役前提证明 |
| 修复回归 | [CoreRegression.v](../../formal/coq/theories/CoreRegression.v) | 间接借用撤销再恢复、换票、栈重排、嵌套 Trap 和异步销毁正反例 |
| L21 可观察点 | [CoreGuardSafety.v](../../formal/coq/theories/CoreGuardSafety.v) | `guard_flow` 可观察点存储不变量 `guards_val_ok`、容器重建定型、局部原子操作及部分入口 / 分支引理，以及 L21 必要性与源身份边界分离定理 |
| R06 源码调用 | [CallContracts.v](../../formal/coq/theories/CallContracts.v) | 直接拥有输入、逐能力摘要、调用者 frame、无环源码体的模块化履约 / 执行存在性及守恒 |
| R06 聚合路由 | [CallAggregateContracts.v](../../formal/coq/theories/CallAggregateContracts.v) | 多叶聚合 struct 与 `Option<T>` 可选载荷的叶级路由摘要判定（`check_agg_signature_spec`）与多叶多重集守恒定理（`agg_contract_conservation`） |
| R09 表示关系 | [OptionRepresentation.v](../../formal/coq/theories/OptionRepresentation.v) | 逻辑 `TAbsent`/`TPresent`/`TOptional` 与 §2.6 显式 `tag: u8` 加裸 `union { none: void, some: T }` 的双射、谓词 / 汇合等价、分支模拟、六维资源守恒等价与 L40 布局对应 |
| R09 变体规则 | [UnionVariantRules.v](../../formal/coq/theories/UnionVariantRules.v) | 一般多成员裸 union 与显式标签变体规则机械化，覆盖 L35–L40、L84–L87 的通用健全性定理与正反例回归 |
| R06 核心模拟 | [CallSimulation.v](../../formal/coq/theories/CallSimulation.v) | 实际源码体的逐能力 P1 CPS 投影、结果 / 日志 / frame 模拟、目标类型检查、无故障及无 Trap；不验证 Rust / C11 |

在配置好逻辑路径的 Coq 环境中打开 `CoreExamples.v`，可直接计算静态裁决与原始机器轨迹：

```coq
Compute check_prog p2_bad_prog.                                  (* false: write_payload 摘除校验印章 *)
Compute mdrive 30 (true :: true :: nil) (minitial p2_bad_prog).  (* MFault *)
Compute check_prog p3_bad_stale_ptr_prog.                        (* false: reset 刷新代际后旧 Ptr 失效 *)
Compute check_prog l6_3_stale_res_replay_bad.                    (* false: 旧调用步 Busy 枚举不重放能力 *)
Compute check_prog l28_vec_while_pop_two_good.                   (* true: while_pop 核销后 into_empty 消费 *)
```

## 验证命题

v0.4.1 §2.2、§2.3 与 §9.2 P1 要求，一次成功预留引入一项义务，包装和移动传递义务，正常离开作用域时必须能交代它的去向。本模型从空栈、空账本开始，对检查通过的程序证明以下等式。它在**每一个可达的运行状态和正常返回状态**成立。对任意票号 $i$，设 $N$ 为下一个新票号，则

$$
\operatorname{held}(i)+\operatorname{retired}(i)=
\begin{cases}
1 & i<N,\\
0 & i\ge N.
\end{cases}
$$

$\operatorname{held}$ 递归计入包裹内的活票，$\operatorname{retired}$ 逐次统计日志中的核销事件。两项都是自然数，所以一张已签发的票只能有一个活持有者，或者有一次核销记录。正常返回时，机器唯一保留的值是返回值，此时仍活的票一定能在返回值中找到。进程级 Trap 是独立终态，允许带未决票据终止。

## 抽象边界

核心只认识资源类型、容器变体、绑定位置和协议的分支结果。[bootstrap M0](../../bootstrap/README.md) 已有独立的 Rust 源码前端与 IR 解释器，并增加了 [受限 P1 源码投影](../bootstrap/coq-projection.md)。该投影只覆盖单种单能力资源、可选签发和 void 源码调用等共同范围，不是完整 M0 或 Core-Cap 翻译。旧 Rust P1 导出器尚未证明源码与目标执行的模拟；新增直接调用层的 Coq 内逐能力 P1 模拟单列于下文。M0 源码测试和运行账本不能直接计入下述核心定理的证明范围。

| v0.4.1 操作或事实 | 核心表示 | 模型含义 |
| --- | --- | --- |
| 预留可能成功或失败 | `Issue` | 成功时签发新票并装包，失败时产生空变体 |
| 移动局部绑定，构造或解构可选值 | `Move n`、`Wrap`、`Branch p e` | 移动抽走原绑定，解构消费容器并在有值分支引入负载 |
| 授权的无条件核销，如回滚 | `Discharge` | 核销栈顶活票，留下可丢弃的空壳 |
| 尝试提交 | `TryDischarge s k` | 成功时核销，其他结果进入仍持有原票的分支 |
| 作用域结束，返回一个值 | `Return` | 移出栈顶结果，检查余下所有局部绑定能否丢弃 |

建模时将“是否核销”相同的提交结果合并。表中提交操作只投影其线性效果。v0.4.1 对实际提交另外要求校验印章、归属环和借用状态。当前把发行与核销操作视为受信协议原语。后续的模块系统需要控制谁能实现它们。

## M0 源码投影的机检范围

在仓库根目录运行 `python formal/verify_bootstrap.py`，按 [固定清单](../../formal/bootstrap-cases.json) 分别检查 Rust 与 Coq 的预期裁决。导出器位于 Rust 所有权检查之前，错误资源程序也会进入 Coq 目标判定；不支持的投影范围另报 E0002。

`check_bundle_spec` 证明目标函数集合的布尔检查成功当且仅当每个函数满足已有的 typed 判断。脚本为每个生成文件证明清单中的布尔结果，随后导出目标集合可类型化或不可整体类型化的闭合定理，并用 coqchk 复核。当前有 17 份源码对照与 18 项范围边界；新增[共享 / 独占及局部引用](../bootstrap/references.md)在源码前端接受，两个现有源码 profile 均明确报告范围不支持，不据此宣称已建立共享存储模拟。

这不证明投影器正确，也不证明所有 Cappu / M0 源码程序与 Coq 等价。特别是返回值的私有实现事实不能替代模块化签名，因此源码调用目前只展开 void 结果；多个能力、必成功签发和更一般的身份关系仍不在此投影范围。

## 类型和上下文

$\Gamma$ 是有序的活绑定列表，$A::\Gamma$ 表示栈顶类型为 $A$。$1$ 是单位，$L$ 是活票，$S$ 是已核销的空壳。$0_o$ 表示已知空变体，$J(A)$ 表示已知有负载 $A$，$O(A)$ 表示空和有负载两个变体都可达。包装可以任意嵌套。票号存在于动态所有权与证明中，类型检查器无需猜测下一张票的编号。

记 $D(A)$ 为“可以隐式丢弃”，$C(A)$ 为“可以复制”。规则由可达变体递归决定。

| $A$ | $1$ | $L$ | $S$ | $0_o$ | $J(B)$ | $O(B)$ |
| --- | --- | --- | --- | --- | --- | --- |
| $D(A)$ | 真 | 假 | 真 | 真 | $D(B)$ | $D(B)$ |
| $C(A)$ | 真 | 假 | 假 | 真 | $C(B)$ | $C(B)$ |

空壳可以丢弃、移动、包装和返回。其基底在本核心中未声明可复制。写 $D(\Gamma)$ 表示所有绑定均满足 $D$。$A\preceq R$ 表示返回结果的变体范围可以放宽至 $R$。基本类型匹配自身，$0_o\preceq O(B)$ 对任意 $B$ 成立。若 $A\preceq B$，可推出 $J(A)\preceq J(B)$、$J(A)\preceq O(B)$ 和 $O(A)\preceq O(B)$。对应的可执行函数是 `droppable`、`copyable` 与 `fits`。

## 静态推理规则

$\Gamma\vdash o\Rightarrow\Delta$ 读作“在输入上下文 $\Gamma$ 执行指令 $o$，推得输出上下文 $\Delta$”。Coq 的 `transfer o g = Some d` 实现这个判断。缺少前提时该指令无法推导。

$$
\frac{}{\Gamma\vdash\mathsf{unit}\Rightarrow 1::\Gamma}
\qquad
\frac{}{\Gamma\vdash\mathsf{none}\Rightarrow 0_o::\Gamma}
$$

$$
\frac{}{\Gamma\vdash\mathsf{issue}\Rightarrow O(L)::\Gamma}
\qquad
\frac{}{A::\Gamma\vdash\mathsf{wrap}\Rightarrow J(A)::\Gamma}
$$

$$
\frac{\Gamma=\Gamma_1\,{+\!+}\,[A]\,{+\!+}\,\Gamma_2\qquad |\Gamma_1|=n}
     {\Gamma\vdash\mathsf{move}(n)\Rightarrow A::(\Gamma_1\,{+\!+}\,\Gamma_2)}
$$

$$
\frac{C(A)}{A::\Gamma\vdash\mathsf{copy}\Rightarrow A::A::\Gamma}
\qquad
\frac{D(A)}{A::\Gamma\vdash\mathsf{drop}\Rightarrow\Gamma}
\qquad
\frac{}{L::\Gamma\vdash\mathsf{discharge}\Rightarrow S::\Gamma}
$$

$\Gamma\vdash c\Leftarrow R$ 读作“在 $\Gamma$ 下检查程序 $c$，其正常返回值应符合 $R$”。对应 `typed r g c`。检查器从指令推导中间上下文，调用者给定返回类型。该判断不做全程序主类型推断。

$$
\frac{\Gamma\vdash o\Rightarrow\Delta\qquad\Delta\vdash k\Leftarrow R}
     {\Gamma\vdash o\,;\,k\Leftarrow R}
\qquad
\frac{A\preceq R\qquad D(\Gamma)}
     {A::\Gamma\vdash\mathsf{return}\Leftarrow R}
$$

$$
\frac{A::\Gamma\vdash p\Leftarrow R\qquad\Gamma\vdash e\Leftarrow R}
     {O(A)::\Gamma\vdash\mathsf{case}(p,e)\Leftarrow R}
$$

$$
\frac{A::\Gamma\vdash p\Leftarrow R}
     {J(A)::\Gamma\vdash\mathsf{case}(p,e)\Leftarrow R}
\qquad
\frac{\Gamma\vdash e\Leftarrow R}
     {0_o::\Gamma\vdash\mathsf{case}(p,e)\Leftarrow R}
$$

$$
\frac{S::\Gamma\vdash s\Leftarrow R\qquad L::\Gamma\vdash k\Leftarrow R}
     {L::\Gamma\vdash\mathsf{try}(s,k)\Leftarrow R}
\qquad
\frac{}{\Gamma\vdash\mathsf{trap}\Leftarrow R}
$$

已知变体的规则只检查动态可达的分支。尝试核销则需检查成功和保留两个分支。无条件核销后的空壳类型 $S$ 无法满足下一次核销所需的 $L$。

## P1 的一次推导

在 `p1_bad` 中，预留后直接返回单位，返回点的栈是 $1::O(L)::[]$。顶端结果符合 $1$，可返回规则还需要 $D(O(L))=D(L)$。该前提为假，故检查器在作用域出口拒绝程序。动态预留恰好失败时，单次执行可以平安返回；静态裁决覆盖成功和失败两种执行。

在 `p1_good` 中，`case` 先移除预留结果，两个分支各自返回单位。下表给出两条推导的中间上下文。

| 分支 | 进入 | 核销后 | 放入返回值后 | 返回规则要检查的局部值 |
| --- | --- | --- | --- | --- |
| 有票 | $[L]$ | $[S]$ | $[1,S]$ | $D(S)$ 为真 |
| 空 | $[]$ | 无核销步骤 | $[1]$ | 空上下文满足 $D$ |

另一个合法出口是直接返回未拆开的 $O(L)$。此时返回规则将整个包移给调用者。结果中的活票仍计入守恒等式。

## 动态语义与机器证明

机器状态含剩余程序、值栈、下一个新票号和已核销票号列表。每一步给一个外部选择位 $b$；仅发行与尝试核销会使用它。定理对**所有选择序列**量化。下面取 $H$ 为栈，$K$ 为核销日志，给出改变账本的两类步骤。

$$
\frac{b=1}
 {\langle\mathsf{issue};k,H,N,K\rangle\longrightarrow_b
  \langle k,J(\mathsf{live}(N))::H,N+1,K\rangle}
$$

$$
\frac{}
 {\langle\mathsf{discharge};k,\mathsf{live}(i)::H,N,K\rangle\longrightarrow_b
  \langle k,\mathsf{spent}(i)::H,N,i::K\rangle}
$$

发行失败只压入空变体。尝试核销成功时采用相同的记账更新并进入成功分支，失败时保留原栈和账本。移动、包装、解构维持每张票的身份。原始机器允许复制和遗弃任意值，也允许返回时清空其余局部；若指令形状不匹配则进入 `Fault`。测试中，相同程序可以分别交给 `check` 和 `replay`。

| Coq 定理 | 结论 |
| --- | --- |
| `check_spec` | 布尔检查成功当且仅当程序判断 `typed` 可推导，两者共用指令判断 `transfer` |
| `preservation`、`progress` | 两种外部选择下，良类型且账目平衡的运行状态都能前进一步并维持安全性 |
| `checked_reachable`、`no_fault` | 从初始空状态出发的任意有限执行前缀均安全，无法到达 `Fault` |
| `live_accounting`、`return_accounting` | 逐票等式在每个运行状态和正常返回处成立，返回值符合所检查的结果类型 |
| `issued_exactly_once` | 等式推出每张已发行票恰有一个持有者，或恰有一条核销记录 |

[可执行用例](../../formal/coq/theories/Examples.v)还演示了三种不同的错误观测。未拆包的义务可以随返回丢失，直接对空壳再次核销会到达 `Fault`，复制活票后分别核销两个副本则能正常返回、却留下同一票号的两条核销记录。最后一种情形说明为何需要单独证明账本守恒。

## Core-Cap 扩展演算与多维守恒证明

`Core-Cap`（`CoreSyntax.v`–`CoreExamples.v`）在保留全部 P1 性质的基础上，将 v0.4.3 规范的核心能力机制整合为单一小步语义模型：

1. **代际区域与幽灵存储表（P3、L8、L17、L30）**：`OpArenaNew` 与 `OpArenaReset` 在静态环境中推进区域品牌计数，在动态堆中退役旧代际并追加新代际；`TPtr r A` 对照单调增长的幽灵区域类型表 `ga` 校验偏移，而 `OpPtrRead` / `OpPtrWrite` 要求栈上同时提供同品牌的活跃 `RegionCap r`（由 `SWithUnique` 词法作用域借出并加锁底层 `Arena`）。`region_storable` 静态排除线性票据、需析构的 `Vec` 以及词法借用 `TRef`，从根源上阻断 `Arena.reset` 抹除线性义务（L17）或逃逸悬垂局部引用（L30）。
2. **DMA 环归属、封存校验印章与一等调用步结果（P2 协议核、L1、L6①②③、L10、L16）**：每张票据携带归属环品牌 `r` 与状态 `PSLive csum | PSSpent | PSPending step csum`。`OpWritePayload` 保留活票所有权但强制将 `csum` 置为 `false`（P2）；`OpTrySubmit` 要求 `PSLive true` 与同品牌 `TRing r`，分配全新的调用步标记 `step`，压入可复制的 `TRes step` 并将该票据置为 `PSPending step true`。仅当 `SMatchRes` 匹配**同一步标记**的 `TRes step` 时，栈上挂起的票据才按当步动态结果 `outcomes[dstep]` 解析为 `PSSpent`（`Sent`）或恢复 `PSLive true`（`Busy`），从而静态拒绝保存旧 `Busy` 枚举跨次重放能力（L6③）以及 `Sent` 后访问帧头/负载（L16）。
3. **动态向量容器与分支汇合（L21、L22、L28，以及 L29 的具体类型分类）**：`TVec elem known_empty` 仅在 `droppable elem = true` 时允许隐式丢弃；装载活票的 `Vec` 必须经 `SWhilePop` 或 `SPopBranch` 逐项移出核销，从空分支获得 `known_empty = true` 后由 `OpVecIntoEmpty` 消费（L28）。`SWithElemMut` 将目标槽位前后的元素暂存于续体帧 `KEndElemMut before after` 中，检查器在块出口核对元素类型，并由 `guard_flow` 沿每次栈重排保留该元素的固定存储类型。在每个原子操作后核对所需能力，消费、装入其他拥有值或使必需印章失效都会拒绝，即使后续代码试图恢复类型（L21）。结构化分支通过 `join_ctx` 合并可选变体并求非线性印章交集，拒绝不对称消耗线性资源的分支汇合（L22）。

**L21 的证明层次。** `check_prog` 将 `ownership_check_prog` 与 `storage_checked` 合取。`CoreSafety.v` 的 `core_checked_reachable` 只使用 `typed_prog` 证明主线无故障与多维资源守恒；`CoreGuardSafety.v` 进一步将 `guard_flow` / `guards_val_ok` 完整嵌入多步续体归纳（`guarded_k` / `guarded_mstate`），由 `core_guard_preservation`、`core_guarded_reachable` 与 `core_reachable_observable_storage_sound` 证明通过完整 `check_prog` 的程序在从 `minitial` 出发的任意可达运行状态上都维持受保护存储槽位的固定类型，同时用独立反例定理区分“可观察点类型安全”与“源身份保持”。详情见下文 [L21 / R10 固定存储的可观察点语义（C3）](#l21--r10-固定存储的可观察点语义c3)。

CoreRegression.v 的 review_elem_replace_rejects 证明加强检查器拒绝换票；review_elem_replace_runs 同时证明同一原始程序可正常返回并配平账本。l21_raw_elem_mut_consumption_causes_fault 是另一个真实出错反例，不能拿它证明 guard_flow 所有额外拒绝都对应机器错误。R10 放宽或复用规则前须先加入能观察借用期间存储类型的语义和不变量；当前保留规范规则，不以原始机器能运行便放宽。

### Core-Cap 核心定理（`CoreTyping.v`、`CoreSafety.v`）

下表分别列出判定对应、局部静态属性和机器语义定理。CoreSafety 的机器性质适用于 check_prog 通过后从 minitial 出发的任意小步前缀（量化所有外部非确定性选择），但不额外推出 storage_checked 的完整可观察点不变量：

| Coq 定理 | 结论 |
| --- | --- |
| `check_stmt_spec`、`check_prog_spec` | `check_stmt` 与 `typed_stmt` 等价；完整 `check_prog` 通过当且仅当 `typed_prog` 成立且 `storage_checked` 为真 |
| `guard_flow_op_storage`、`guard_op_preserves_count` | 检查器局部静态性质：受保护位置数量及输出固定类型；尚非借用期间所有可观察点的机器语义不变量 |
| `core_preservation`、`core_progress` | 任意良构运行状态在所有外部选择位下均可前进一步，维持全局堆与续体不变量且永不踏入 `MFault` |
| `core_checked_reachable`、`core_no_fault` | 从 `minitial p` 可达的一切状态均安全，非法解引用、跨环归还、篡改后提交或重复核销对应的 `MFault` 不可达 |
| `core_ticket_conservation` | 栈、活跃续体帧（含 `KEndElemMut` 暂存元素）与核销日志对每张已签发票据精确加和为 $1$ |
| `core_arena_conservation`、`core_ring_conservation` | 区域句柄与 DMA 环所有权在栈、续体帧与退役日志之间精确守恒 |
| `core_ring_quiescence` | 只要任意栈槽或容器元素仍持有归属某环的活票，该环必处于活跃态且未决计数 `r_out >= 1`。异步设备的销毁前提由下节的组合定理提供 |
| `core_return_accounting`、`core_issued_once` | 正常返回时唯一保留的值符合返回类型且完整接管未退役资源；每张已签发票据恰有一个活持有者或恰有一条核销记录 |

### 已验证的验收场景对照（`CoreExamples.v`、`CoreRegression.v`）

| 规范编号 | 场景要点 | `check_prog` 裁决 | 原始机器行为证明 |
| --- | --- | --- | --- |
| **P1** | 丢弃 `Option<Pkt>` vs 拆包显式 `abort` | `false` / `true` | 未检查丢弃导致 `~ pkts_balanced` 泄漏；合规路径精确核销 |
| **P2** | `seal_checksum` 后 `write_payload` 再 `try_submit` vs 重封存 | `false` / `true` | 未重封存直接提交到达 `MFault`；重封存正常发送核销 |
| **P3** | `Arena.reset` 后持新代际 `RegionCap` 读取旧代际 `Ptr` vs 同代读取 | `false` / `true` | 跨代读取到达 `MFault`；同代读取返回 `VInt 42` |
| **L1 / L10** | 跨环 `abort`；同环两包仅封存 `a` 却提交 `b` | `false` | 原始机器执行均到达 `MFault` |
| **L6①②③** | 有界重试循环；`Sent` 后重提；保存旧步 `Busy` 枚举在 `Sent` 后重放 | `true` / `false` / `false` | ① 两种硬件轨迹均守恒；②③ 原始机器均到达 `MFault` |
| **L8** | 复制 `Ptr<@r, Int>` 形成同槽位别名后顺序写入再读取 | `true` | 顺序执行精确读回新值 `VInt 99` |
| **L14** | 持有未决活票期间触发 `STrap` | `true` | 立即进入独立终态 `MTrapped` |
| **L16** | `Sent` 分支内继续调用 `OpReadHeader` 访问报文槽 | `false` | 原始机器到达 `MFault` |
| **L17 / L30** | 向 `Arena` 存入含活票 `Option` 或局部借用 `&local` | `false` | L17 `reset` 后破坏 `pkts_balanced`；L30 出作用域解引用到达 `MFault` |
| **L21** | 经 `SWithElemMut` 核销 / 换票 / 失印章后恢复 vs 保持元素类型 | `false` / `true` | `CoreGuardSafety.v` 已证多步可达可观察点存储类型安全（`core_reachable_observable_storage_sound`）及失印章/核销破坏不变量；换票反例同时分离纯类型可观察安全与源身份保持 |
| **L22** | 分支不对称消耗活票 vs 包装为 `Present`/`Absent` 汇合为 `Optional` | `false` / `true` | 合规汇合后统一拆包清理并正常返回 |
| **L28** | 隐式丢弃 `Vec<Pkt>` vs `SWhilePop` 逐个回滚后 `OpVecIntoEmpty` | `false` / `true` | 合规路径按 LIFO 顺序核销全部入队票据并释放软件环 |

### 异步 DMA 的组合执行与退役前提

`dma_state` 保存 CPU 状态及每个环的 `dma_inflight`。`CpuStep` 执行一次 CPU 转移，成功的 `OpTrySubmit` 或 `SRetry` 向该环增加一项设备在途义务。`DeviceComplete rid` 表示平台已经观察到该环有一项 DMA 完成，将在途量减一；零计数下的重复通知无状态变化。该事件的真实性、缓存同步和物理页保留仍由规范 §7.1 的可信驱动保证。

在执行任何新增环退役之前，`retirement_allowed` 检查对应环的设备计数。尚有在途项时，`SRingTryDestroy` 进入原有忙分支，环映射继续存活。设备完成事件可以任意穿插 CPU 步，模型不假定提交会同步完成。Trap 终止 CPU 执行后，设备计数仍保存在 `dma_state` 中；终止域的实际映射由平台按规范 §4.1 保留直至静默。

| 定理 | 保证 |
| --- | --- |
| `dma_checked_reachable`、`dma_no_fault` | 对检查通过程序的任意 CPU/设备事件前缀，CPU 状态满足核心安全不变量，无法进入 `MFault` |
| `dma_resource_conservation`、`dma_return_accounting` | 组合执行在每个运行状态及正常返回处保持原有票据、区域与环账目 |
| `dma_submit_adds_one`、`dma_completion_consumes_one` | 成功提交的设备计数增加一，完成事件逐项减少计数 |
| `dma_retirement_quiescent` | 每次实际新增环退役的设备计数在该步开始前为零 |
| `dma_destroy_requires_both_zero` | `SRingTryDestroy` 实际退役时，软件未决量与设备在途量同时为零 |

**DMA 的观察范围。** CoreDMA 的退役判断在组合层显式检查软件未决量与设备计数，相关定理证明该销毁门控。模型没有具体槽位、容量或复用状态，不证明槽位复用安全或真实缓存 / 设备内存序；DeviceComplete 仍是抽象外部事件。平台对真实完成及复用的义务继续属于 §7.1 的可信边界。

**L29 的覆盖范围。** `l29_droppable_classification` 只验证具体类型分类。泛型函数的定义期约束、调用实例化，以及完整类型参数的保留仍待机械化。

## v0.4.4–v0.4.6 新增设计的覆盖状态

union、标准库变体表示、有限类型参数包、usize 值参数及 `ValueRepr` 方向已写入规范。当前 TOptional / TPresent / TAbsent 等构造验证逻辑变体的所有权与控制流。裸 union 的 active member 与初始化、库标签不变量、显式布局及泛型展开仍需新增表示与翻译证明，L35–L42 目前属于待实现的规范场景。

v0.4.5 §5.3 增加只读 active pattern。完整模式返回有限库变体视图，部分模式返回 Option，共享输入和 Copy / 共享借用载荷服从纯函数契约与来源锁。其解析、顺序展开、读取域与源版本对应、视图引用存活及穷尽检查尚未在当前模型中实现或证明，L43–L48 为待实现规范场景。

v0.4.6 §2.1 / §2.9 明确精确结构引用、名称类别、class 双重视角、参数位置的 `&..A` 静态行视图及真实子对象投影，L49–L54 为新增规范场景。现有模型没有通用名称解析或开放行，也没有证明完整类型见证、字段布局特化及来源借用保持；既有 L11 / L12 的结构行场景同样仍待机械化。静态视图不引入运行期字段表，`&dyn ..A` 及动态字段 ABI 列为后续扩展。讨论理由见 [D001–D003](../design-discussions.md#d001)。

## 适用范围与后续边界

当前核心与设备状态层覆盖单线程顺序控制流、词法共享借用帧、代际区域、DMA 环/票据状态机、调用步提交历史枚举及动态向量容器。下一阶段（`Core-Liquid` 与效应/表面层）仍需分别建立证明的部分包括：数值精化算术与按字段版本解释的 `pure fn` 读取域/对象不变量重封闭（L2–L4、L9、L13、L18–L20、L25、L27）、切片描述符重借用存活（L5）、循环头私有身份泛化与一等存在包拆封（L23、L24）、词法效应与 `suspend` 挂起帧限制及固定字段印章恢复（L15、L26、L31–L33）、结构行布局单态化与类覆写写域上界（L7、L11、L12、L34），泛型定义与实例化（L29），以及从表面语法到核心演算的翻译与后端代码生成正确性。

## 无假设审计门槛

两条验证入口均执行 coqchk -silent -o，并解析完整 CONTEXT SUMMARY。Axiom、Admitted、依赖模块中的假设、type-in-type、未经检查的递归 / 余递归以及假定正性均不能通过。任何缺失、重复或未知格式的审计类别也不能当作闭合证明。当前解析器对应已验收的 Coq 8.20 上下文报告；工具格式变化时须明确调整并重新验证，不静默忽略新类别。

[真实 Coq 反例测试](../../tools/tests/test_coq_assumptions.py)验证无假设模块可通过，而未使用的 Axiom / Admitted、传递导入假设和关闭 Guard Checking 的递归均被拒绝。只打印部分定理的 Print Assumptions、只观察 coqchk 退出 0，均不足以替代本门槛。该审计提高证明产物的闭合性要求，不扩大模型、源码模拟或后端的语义覆盖。

## v0.4.7 拥有聚合摘要的覆盖边界

[规范](../language-design.md) §3.5 / L55–L58 增加固定字段身份归宿、条件载荷核销和逐能力履约。现有核心的票据守恒不能替代这些源签名规则；聚合精确返回位置及条件路径尚未机械化；[R06 直接拥有子集](../bootstrap/call-proofs.md)已证明单输入部分跃迁、源码函数层的模块化履约 / 守恒与逐能力 P1 模拟；更广源码范围仍未覆盖。R05 的执行验收和 R06 的源码模拟分别推进，既有受限导出器继续显式排除新增摘要。

L59 的普通类型 / 可达性分离已有 Rust / 原生回归；普通类型不一致源码在受限投影外，另对类型正确的不可达拥有转移导出目标定理。现有核心没有完整源码普通类型系统，不以新增目标用例替代 R06 的模拟证明。

## 区域指针派生引用的覆盖边界

[D013](../design-discussions.md#d013) / L60 规定共享凭证只读、写入须独占再借用，以及派生引用锁定凭证和 Arena。现有 TRegionCap 在机器栈中按值使用；OpPtrRead 仅复制值，未产生安全引用，OpPtrWrite 也未建模共享 / 独占引用模式。现有区域与品牌定理不覆盖“派生共享引用存活时禁止别名写入”或回调引用不逃逸。R07 纳入这些源码接口前须新增凭证借用帧、冲突 / 来源不变量及对应证明；当前 bootstrap 仍明确不支持这类接口。

R06 新增 [直接拥有源码函数层](../bootstrap/call-proofs.md)，由七项源码裁决 / 十项边界对照。它与旧 P1 投影是不同入口和模型；普通源码契约由 check_program 推出，受信原语、Rust 导出器和真实后端仍有明确边界，所有模块默认经统一无假设审计。

## v0.4.8 引用返回固定来源的覆盖边界

§3.3 / L61 的 ensures borrows { return <- p.field; } 已接入 bootstrap 的定义处检查、调用者来源替换、解释器与 C11 来源守卫，并有静态正反例及实际原生故障注入；两份源码 profile 均明确报告范围不支持。现有抽象 TRef、区域或逐能力调用模拟没有证明该路径关系、退栈存活和真实返回地址保持。源码对应、一般来源 / 聚合引用及后端证明仍待补，不能把固定清单边界检查计作 L61 已机械化。取舍见 [D021](../design-discussions.md#d021)。

## v0.4.9 固定借用存储的覆盖边界

§3.5 / L62–L63 的入口 / 出口存储路径、完整类型边界和原子 replace 已接入 bootstrap 及 18 项专项验收，含四条可选轨迹与原生故障注入。现有两份源码 profile 均明确不支持借用存储：直接拥有 CallContracts / CallSimulation 没有位置状态、交换或出口存储，Core-Cap 的容器规则也不提供此 Rust / C11 表示关系。固定接口的源码模拟、动态 / 泛型存储及后端证明仍待完成；不能从旧逐能力守恒或本轮边界裁决推定 L62–L63 已机械化。见 [D022](../design-discussions.md#d022)。

## v0.4.10 普通泛型函数的覆盖边界

§2.7 / L64 的定义期不透明性、Copy / allow drop、完整实例及独占存储见证已有 Rust / 原生专项。两份源码 profile 均报告泛型不支持；Coq 模型中的具体类型分类没有量化、替换或特化关系，直接拥有模拟也没证明一项未知整值义务与多个具体叶的对应。不能把 L29 的具体分类、单态化后二次检查或范围边界通过视作泛型模拟。类型模板、真实析构和端到端正确性仍待完成，见 [D023](../design-discussions.md#d023)。

## v0.4.11 透明结构模板的覆盖边界

§2.7 / L65 的结构模板、字段替换、完整形状、布局和 phantom 参数已有 Rust / 实际原生专项，两份 Coq profile 明确不支持，即使模板未被使用。现有具体类型分类和直接拥有模拟没有证明符号结构替换、规范化图共享、布局实例化或 phantom 参数的对应；源投影边界通过仍不是泛型语义定理。动态容器、真实析构、名义模板和端到端验证继续另行推进，见 [D024](../design-discussions.md#d024)。

## v0.4.12 确定性清理的覆盖边界

§2.3.1 / L66–L71 已定义析构声明、资格、顺序、部分移动及 Trap / 最终不变量。14 份源码均 planned，bootstrap 仍报不支持；Coq 模型没有用户本体、隐式调度、析构借用使用、堆释放或生命周期终结关系。具体类型 droppable 分类、资源守恒和 Trap 终态定理不能替代这些义务，旧 17 个模块通过不代表新增析构已机械化。实现与证明按[析构计划](../bootstrap/destruction.md)分别推进。

## v0.4.13 名义数据类的覆盖边界

[名义数据类源码子集](../bootstrap/nominal-data.md)已接通普通成员、完整类型实参身份及真实布局，但两份源码 profile 继续明确排除，分别保留固定范围边界。17 个核心模块未因此增加名义数据布局、phantom 替换或单态化的语义关系；现有类型分类 / 守恒定理不证明 L72。L66–L71 的析构调度、实际堆释放及一般模块权限也仍未机械化。

Rust 的[析构入口检查](../bootstrap/destruction.md#入口检查的当前实现)现已包含条件资格与部分移动拒绝，但有效析构源码仍报告清理 lowering 不支持，两份源码 profile 也未扩展。本轮没有修改 Coq 理论；静态反例通过不证明 L66–L71 的清理执行、来源、Trap 或实际释放。

解释器已执行一组 D025 清理轨迹。两份 Coq 源码 profile 仍排除这些析构形式，清理调度、析构 Trap 与实际分配清理的源码模拟仍待建立。

C11 和解释器已对照执行 D025 的受支持清理轨迹。新增固定析构示例在两份源码 profile 中均列为超出证明范围，当前清理执行、析构 Trap 和实际释放均未机械化。[析构证据](../bootstrap/destruction.md)

§3.6 的 [Owned 单元素堆所有权契约](../bootstrap/owned.md)与 L73–L76 已定义。实际分配、失败时原值归宿、后备存储释放及其借用关系尚未纳入 Coq 模型。

空槽、初始化堆载荷及派生载荷借用均列入两份源码 profile 的范围边界。Coq 尚未覆盖真实分配、失败、未初始化槽、堆中的身份转移、堆借用或后备存储释放。[单元素堆验收](../bootstrap/owned.md)


### 封闭模块、受信原语和库表示（L77–L82）

[v0.4.15 的模块与授权子集](../bootstrap/module-authority.md)已区分封闭定义身份、能力变化原语及受检包装。现有模型从已经授权的协议操作和已知签名开始。项目入口可检查封闭模块图、顶层及普通类字段权限。两个单文件 Coq 源码 profile 将项目作为范围边界。模块与接口身份、字段权限、外部实现绑定和实际协议配对仍需建立源码到模型的对应。两份源码 profile 将[裸 union](../bootstrap/union.md)列为明确边界。Stage 0 现检查显式标签与 active member 的有限关系。两套源码 profile 仍排除这些项目。标签表示、分支精化和原生翻译的对应关系仍待机械化。

### 首批整数转换（L83）

u8 和整数 as 由解释器及实际 C11 二进制对照验收。两份源码 profile 对一字节标签和数值转换样例报告范围不支持。整数表示、定义域检查和 Trap 的执行对应仍需独立证明。[标量验收](../../bootstrap/tests/scalars.rs)

### 活跃成员清理（L84）

C11 依据显式标签和初始化标志清理，解释器依据实际活跃成员执行。固定样例和专项事件对照覆盖置换、部分移出与 Trap。源码到清理计划的模拟、线性载荷归宿和原生清理对应仍待机械化。[清理验收](../bootstrap/union.md#带标签载荷的清理)

### 标签条件归宿（L85）

Stage 0 支持有限标签路径及泛型往返。L85 的单文件样例在两个 Coq 源码轮廓均作为范围边界。现有逻辑 Option 与固定归宿定理尚未模拟显式标签、分支替换、真实背后存储和逐出口原身份验证。[条件摘要](../bootstrap/ownership.md#有限标签路径)

### 公开具名按值匹配（L86）

两个源码 profile 保留逻辑 Option 的匹配。Stage 0 的显式标签类已能按公开成员表选臂并转交实际载荷。[标准库 Option / Either / Result](../../stdlib/README.md)沿用这一机制且经普通项目依赖导入。两套源码轮廓继续以逻辑 Option 为输入，显式库类型的表示、载荷转交和残余清理尚待模拟。[匹配验收](../bootstrap/union.md#拥有值的公开匹配)

### 返回成员契约（L87）

Stage 0 检查公开返回成员的承诺，并用它缩小调用结果的标签候选。两套 Coq 源码轮廓将此后置条件列为范围边界。源码轮廓中的逻辑 Option 区分已知和未知构造器，但尚未对应显式库变体的此项调用契约。[验收](../bootstrap/union.md#返回成员契约)

### 连续向量存储（L88）

Core-Cap 的逻辑向量已有逐项转移和排空回归。目标地址范围、容量、真实分配失败、移动初始化前缀、清理和实际释放需要新的对应。已接通的 [R10 连续存储](../bootstrap/vector.md)独立对照解释器与实际 C11，源码轮廓仍列为范围边界。L21 的元素借用观察点定理继续是扩展动态位置借用的前置工作。


## 调用投影的独立签名与直接路由检查

R3G-M3 修正让源码导出跳过 Rust 的拥有摘要验证，从类型、核销子句和路由数量构造原始数据。CallContracts 的 check_signature 独立检查能力分割，check_direct_routes / check_source_routes 及其等价定理核对显式直接路由和函数表的对应。既有程序履约 / 总性和 CallSimulation 定理继续从原 check_program 证明使用；导出裁决还须通过路由检查。非法签名与非法路由分别具有固定反例和计算定理，Rust 导出器、更多源码形状以及 C11 仍在证明边界之外。[源码范围与验收](../bootstrap/call-proofs.md#r3g-m3-独立签名复核)

## R06 聚合与可选摘要路由扩展（C1）

[CallAggregateContracts.v](../../formal/coq/theories/CallAggregateContracts.v) 与 [coq_calls.rs](../../bootstrap/src/coq_calls.rs) 中的 `emit_agg_call_coq` 将 R06 调用层从单直接拥有参数扩展到多叶 `struct` 聚合与 `Option<T>` 可选资源载荷，全部定理无公理闭合并通过 `coqchk -o` 审计：

- **可判定摘要检查与等价定理**：`check_agg_signature_spec` 证明 `check_agg_signature` 当且仅当 `valid_agg_signature` 成立——检查每条路由的类型类一致、可选性单调（可选输入叶不得无条件填充非可选输出叶）、输入叶无线性复制（最多路由到一个输出叶）、每叶入口能力与“路由输出能力 ++ 核销能力”的多重集等价，以及每个输出叶恰有一条输入路由填充。
- **单叶与多叶守恒**：`agg_leaf_conservation` 与 `agg_contract_conservation` 证明当各输入叶满足 `leaf_accepts` 与 `leaf_honors` 时（含可选叶取 `None` 时输出与日志均为空），整个签名的输入原子足迹与“输出原子足迹 ++ 核销原子日志”满足 `Permutation` 守恒。
- **Rust 原始签名导出**：`emit_agg_call_coq` 在 Rust 所有权检查之前解析原始源码，将非泛型 `struct` 与 `Option<T>` 递归展平为 `LeafSlot`，导出显式 `ensures ownership` 路由与核销列表供 Coq 独立裁决（含重复路由、可选到必选路由等非法反例），同时保持原 `emit_call_coq` 直接拥有 profile 的范围边界不变。

**导出范围与实现边界**：原始签名导出显式拒绝自循环、互循环及通过 `Option` 的循环聚合；每个函数最多访问 4096 个展开类型节点，投影路径最多 128 段（含形参 / `return` 根）。超限返回 `Unsupported`，不作为 Coq 拒绝或证明失败；沿当前展开路径检测循环，重复使用的无环类型仍可接受。该上限也约束零资源字段的指数展开，避免依赖宿主栈大小。

**生成源码验收**：[聚合签名验收](aggregate-signatures.md)固定 15 个独立场景，分别核对 Rust 前端裁决、实际导出的叶结构与路由，以及 Coq 签名裁决。每份可投影源码均实际编译生成的 Coq，并对正例证明 `Forall valid_agg_signature`、对反例证明其否定；最后执行 `coqchk -o`。默认路由按原始类型、剩余能力与唯一返回叶确定，包含 `~A +B` 的部分核销，不调用 Rust 所有权验证器决定 Coq 结果。

**证明边界**：本扩展覆盖签名级聚合 / 可选路由检查与条件多叶守恒定理，不含函数体到 P1 的多叶 CPS 模拟、借用存储路由或 C11 后端翻译证明。固定场景明确保留“签名有效、函数体违反原身份归还”的反例，前端拒绝而签名检查通过；因此签名通过不构成函数体证明，也不把其他语言的全部 `Option` 行为纳入证明范围。


## R09 逻辑 Option 与显式标签 + union 表示关系（C2）

[OptionRepresentation.v](../../formal/coq/theories/OptionRepresentation.v) 在 `CoreSafety` 之上建立了 Core-Cap 逻辑可选类型（`TAbsent` / `TPresent` / `TOptional`、`VNone` / `VSome`）与 §2.6 标准库显式表示（`tag: u8` 后接 `union { none: void, some: T }`，含 `UUninit` 未初始化态与幽灵活跃成员）之间的机检对应，全部定理无公理闭合并通过 `coqchk -o` 审计：

- **双射与类型等价**：`encode_decode_inv`、`decode_encode_inv`、`tagged_has_type_iff_logical`、`logical_has_type_iff_tagged` 证明闭合不变量 `opt_invariant` 下的显式标签对象与逻辑 Option 一一对应；另证 L38① 反例（标签与活跃成员不符、越界标签 `t >= 2`、未初始化联合体 `UUninit` 均无法满足 `opt_invariant`）。
- **静态谓词与汇合等价**：`tagged_predicates_agree_with_logical`、`tagged_join_agrees_with_logical`、`tagged_resolve_agrees_with_logical` 证明逐成员定义的 `droppable` / `copyable` / `region_storable` / `can_move` / `borrowable`、候选集汇合与调用步解析与 Core-Cap 逻辑版本逐比特一致。
- **操作模拟与清理**：证明 `tagged_none` / `tagged_some` / 展宽、标签判断精化（`tagged_tag_zero_refines_none` / `tagged_tag_one_refines_some` / `tagged_is_some_spec`，L38②）、移出 `some` 后留下 `UUninit`、按标签分派的 `tagged_branch` 与 Core-Cap `SBranchOpt` 一步模拟且无故障（`tagged_branch_simulates_sbranch_opt`、`tagged_branch_never_faults`），以及 `CandNone` 跳过载荷清理（L84 / L87）。
- **六维资源守恒与布局对应**：`opt_rep_preserves_all_resources` 与 `tagged_droppable_zero_obligations` 证明活跃成员计数在 `pkt`、`ring_out`、`arena`、`ring_own`、`cap`、`locked` 六维上与 Core-Cap 完全相等；`option_layout_invariants` 与 L40 具体定理核对 `Option<u32>`（tag 偏移 0、payload 偏移 4、总大小 8、对齐 4）及 `Word` union 布局（大小 4、对齐 4）。

**证明边界**：本模块覆盖二成员 `Option<T>` 的逻辑-显式表示对应；一般多成员裸 union 与显式变体规则由下节 `UnionVariantRules.v`（C4）补充，Rust 前端与 C11 后端代码生成的翻译正确性仍不在本证明范围内。


## L21 / R10 固定存储的可观察点语义（C3）

[CoreGuardSafety.v](../../formal/coq/theories/CoreGuardSafety.v) 与 [CoreSafety.v](../../formal/coq/theories/CoreSafety.v) 中的泛化原语后置定理 `exec_op_post` 为 `CoreTyping.v` 中的 `guard_flow` / `storage_checked` 建立了完整的 Core-Cap 多步可观察点语义与边界分离定理，全部定理无公理闭合并通过 `coqchk -o` 审计：

- **可观察点存储不变量与容器重建**：`guards_fit_implies_val_ok` 证明当 `ctx_matches ga rho h vs g` 且 `guards_fit g gs = true` 时，每个受保护槽位 `Some req` 在运行时均满足 `val_has_type ga rho h v req`；`observable_vec_reconstruct_typed` 证明在 `SWithElemMut` 的任意中间可观察点将受保护元素放回 `KEndElemMut before after` 重建的 `VVec (before ++ v_elem :: after)` 恒满足 `TVec elem false`。
- **完整多步 `guarded_k` 续体嵌入与可达性安全**：在 `CoreSafety.v` 抽象单步原语后置条件 `exec_op_post`（参数化于满足单调/扩展/堆增长/区域退役封闭性的任意续体谓词 `k_closed`）之上，`CoreGuardSafety.v` 定义了含守卫的续体类型判断 `guarded_k` 与运行态不变量 `guarded_mstate`（同步维护 `guards_wf`、`guards_no_pending`、`weak_guards_fit`、`guard_stmt_ok` 与 `guards_val_ok`，并用一般计数守恒引理 `guard_flow_preserves_gcount` 证明 `SWithBorrow` 退帧时所有受保护槽位均不逃逸内层帧）。`step_skip_guarded`、`exec_op_guarded` 与 `core_guard_preservation` 证明全部 19 条 Core-Cap 语句规则及 25 条原语操作保持 `guarded_mstate`；`core_guarded_reachable` 与 `core_reachable_observable_storage_sound` 进一步证明：任何通过完整 `check_prog` 的程序，在从 `minitial p` 出发的任意可达运行状态 `MRunning s k vs h` 下均存在良构环境与守卫上下文满足 `ctx_matches` 与 `guards_val_ok`。
- **必要性与 R10 / B5 放宽判据**：`l21_write_payload_violates_observable_storage` 与 `l21_abort_pkt_violates_observable_storage` 证明在 `SWithElemMut` 内执行 `OpWritePayload` 摘除印章或 `OpAbortPkt` 核销活票会立即破坏可观察点存储类型不变量；`l21_same_type_swap_separates_type_obs_from_identity` 进一步证明以同类型另一张活票替换仍满足纯类型级可观察不变量，而 `guard_op` 拒绝 `OpDrop`/`OpVecPush` 源于其同时强制了源身份保持——为 R10 / B5 的受控整值替换与动态容器协议提供明确的语义边界。

**证明边界**：本模块在 Core-Cap 完整小步语义上闭合了 `guard_flow` / `storage_checked` 的多步可观察点存储类型安全定理；源码前端（Rust / F0）与 C11 后端翻译的端到端对应仍列在后续范围。


## R09 union 与显式变体规则机械化（C4）

[UnionVariantRules.v](../../formal/coq/theories/UnionVariantRules.v) 在 `OptionRepresentation` 之上机械化 §2.5–§2.6 的一般多成员裸 union 与显式标签变体规则，覆盖 L35–L40 与 L84–L87，全部定理无公理闭合并通过 `coqchk -o` 审计：

- **L35–L37（活跃成员读、线性切换与重叠借用锁）**：`union_read_sound` / `union_read_wrong_member_rejected` 证明读取要求静态活跃成员相等；`union_take_sound` 证明移出后留下未初始化态 `GUUninit`；`union_switch_sound` / `union_switch_rejects_live_borrow` / `union_switch_rejects_linear_active_member` 证明切换必须无活借用且旧活跃成员满足 `droppable`（零线性义务）。
- **L38（带版本号有限标签不变量）**：`valid_tag_obs_proves_active_member` 在封闭标签不变量、身份 / 版本检查以及显式的“观察标签等于当前标签”前提下，证明标签唯一确定活跃成员；身份 / 版本相等本身不推出该标签等式。`replace_invalidates_stale_tag_obs` 与 `foreign_obj_tag_obs_rejected` 证明抽象整值替换递增版本号使旧标签观察失效，且跨对象观察检查拒绝复用。尚未给出源码中读取、别名更新与版本追踪之间的完整模拟。
- **L39–L40（成员选择与一般布局）**：`select_by_name` / `select_by_index` / `duplicate_type_selection_ambiguous` 区分具名 / 索引选择与重复类型的歧义拒绝；`union_n_layout_invariants` / `tagged_variant_layout_invariants` 证明一般 $n$ 成员 union 与显式标签变体的偏移、对齐与总大小不变量。
- **L84–L87（清理与 Trap、条件归宿、公开匹配与返回成员契约）**：`moved_out_member_skips_cleanup`、`inactive_member_never_cleaned`、`cleanup_trap_aborts_remaining` 机械化按活跃成员清理与 Trap 中止；`cond_routes_valid_spec` 核对跨分支原线性身份一致归宿；`pub_match_table_valid`、`match_missing_candidate_rejected`、`match_wildcard_rejects_linear_payload` 机械化公开匹配双射、穷尽性与通配臂不得丢弃线性载荷；`ensures_case_sound` 与 `l87_ensures_none_droppable_and_single_arm` 核对 `ensures case C` 及其对 `Option<Ticket +Live>` 的单臂 / 可丢弃传播。

**复审加固**：`check_match_arms` 先检查每个候选索引在 shape 范围内；`checked_match_candidates_in_bounds` 证明通过时的候选合法性，空 shape 上把索引 0 写为已覆盖也会拒绝。清理的新入口 `checked_active_cleanup` 对缺失的活跃成员动作返回 `None`，区别于已移出存储的 `Some []`；有效活跃选择必定有实际表项，且与旧纯选择器的结果相同。正反例及对应定理进入 Coq 审计。

**证明边界**：本模块在 Core-Cap 值与类型语义之上给出静态规则与抽象操作语义的机械化定理及正反例回归，不替代 Rust 前端导出器或 C11 后端翻译的端到端模拟证明。`exec_union_read` 是纯观察函数，不能把其返回值当作额外的线性所有权；模型中的按值移出使用留下未初始化态的 `exec_union_take`。候选生成、清理表对所有成员的完备性及其与运行标签 / 幽灵活跃状态的完整连接仍需外层证明；旧 `active_cleanup_action` 仅在已知表项存在时作纯观察使用。布局定理针对自然数布局公式，尚未建立目标 ABI 的合法对齐集合及实际成员布局的兼容性对应。
