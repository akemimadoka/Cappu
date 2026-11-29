# Core-Cap 形式化审查（第 1 轮）

审查后的修复已进入当前模型。F1 由 `CoreDMA.v` 的异步状态与退役证明处理，F2 由 `guard_flow` 的逐操作存储约束处理，F3 增加了嵌套 Trap 的推导与保持性证明，F4 已收窄 L29 的覆盖声明。当前回归位于 [CoreRegression.v](../../formal/coq/theories/CoreRegression.v)，四个原始复现程序的检查结果现为 `(false, false, true, true)`。下文保留修复前的审查观察与旧行号。

审查日期为 2026-11-29。审查对象为当前 `CoreSyntax.v`、`CoreMachine.v`、`CoreTyping.v`、`CoreLemmas.v`、`CoreVal.v`、`CoreSafety.v`、`CoreExamples.v`，以及 [形式化说明](../../formal/coq/README.md)、[路线图](../roadmap.md) 与 [v0.4.3 规范](../language-design.md) 的对应声明。仓库尚无提交，本轮按当前文件核对，使用原 P1 模型作对照。

运行 `python verify.py`，全部 12 个模块均通过 `coqc` 与 `coqchk`。未检出 `Admitted`、`admit`、`Axiom`、`Parameter` 或外部假设声明，主要安全性定理输出 `Closed under the global context`。本轮发现 1 项 P1 和 3 项 P2，涉及模型覆盖范围、检查器与规范的裁决差异，以及验收覆盖说明。

## F1 · P1 · 提交即清零的软件账目不足以证明 DMA 静默销毁

位置为 `formal/coq/theories/CoreMachine.v:200–205` 与 `:307–313`，相关定理为 `CoreSafety.v:1909–1921`，相关声明为 `formal/coq/README.md:196`。

`ring_entry` 只有 `r_live` 和 `r_out`。`OpTrySubmit` 成功即退役票据、将 `r_out` 减一；`SRingTryDestroy` 只检查 `r_out == 0`。机器没有设备持有的槽位、`inflight_hw` 或设备完成步骤。因此刚刚提交成功就可以立刻销毁环。现有 `p2_resealed_sent_run` 已证明这一轨迹，结果包含成功提交历史 `[true]` 和已销毁的 `RingEntry false 0`，其间没有设备完成事件。`SRetry` 的成功分支也采取同样的直接退役语义。

规范 §7.1、§8 要求提交成功把槽位交给硬件、增加 `inflight_hw`，直到观察到设备完成才能回收。若依当前核心直接实现这一异步接口，销毁会允许底层页面在 DMA 仍可能进行时被释放。`core_ring_quiescence` 的实际结论只保证“存在 CPU 活票时软件环保持活跃”，尚未表达硬件静默前提。

应在机器中记录设备在途所有权，加入完成步骤，并将销毁前提改为软件未决票与设备在途量都为零。若本阶段采用同步完成的抽象，则须明确这一额外假设，收窄静默销毁的覆盖声明，并把异步 DMA 的精化证明列为后续义务。

## F2 · P2 · 元素借用只检查块出口，允许规范禁止的中途能力更新

位置为 `formal/coq/theories/CoreTyping.v:291–299`。相应运行语义位于 `CoreMachine.v:301–304`。

`SWithElemMut` 将元素作为普通拥有值放到栈上，检查器只在整块结束后比较 `elem' == elem`。这使下列两类块都能通过。

- 对带校验印章的元素先 `OpWritePayload` 摘除印章，再 `OpSealChecksum` 恢复。
- 对带活票的元素先 `OpAbortPkt`，丢掉空壳，再从同一环预留一个新包放回。预留失败的分支以 Trap 终止。

附录中的 `review_elem_reseal` 与 `review_elem_replace` 均得到 `check_prog = true`。第二个程序的执行还证明了旧票 0 被核销、新票 1 被放回并最终清理。

规范 §3.5 对留在容器中的间接借用要求在每次调用处保持元素类型，并明确在消费、条件改变能力或使必需印章失效的调用处拒绝。这两类程序分别应在写负载、回滚调用处拒绝。当前模型提供了接近按值取出的权限，导致声称覆盖 L21 的检查器接受了该规则禁止的操作。

应给间接借用携带位置限制，并在原子操作或调用处检查元素所需能力是否仍满足。对应的归纳推导规则也须同步收紧，并加入上述两条拒绝用例。现有块出口检查可继续检查正常归还时的类型。

## F3 · P2 · 借用作用域无法传播 Trap 终态

位置为 `formal/coq/theories/CoreTyping.v:263–286`，同类限制也出现在 `SWithElemMut` 与 `SWhilePop`。

`STrap` 的检查结果为 `Some (e, None)`。但 `SWithUnique` 和 `SWithBorrow` 仅接收返回正常栈形状的 `Some (e', Some ...)`，直接拒绝这个合法的终止结果。附录验证了

```coq
check_prog (Prog TUnit (op OpArenaNew ;; SWithUnique STrap)) = false
check_prog (Prog TUnit (op (OpInt 7) ;; SWithBorrow STrap)) = false
```

两个程序在原始机器上均直接进入 `MTrapped`。规范 §4.1 允许持有资源时进入不可捕获、无栈展开的 Trap，未要求终止前归还借用。因此这里拒绝了规范允许的代码，也阻碍将普通算术或边界检查失败路径组合进这些作用域。

应为嵌套体的 Trap 终止结果增加规则，终止时无需构造正常归还的栈。普通返回依旧受 `allow_ret` 和作用域出口规则约束。补充带资源或借用的嵌套 Trap 用例。

## F4 · P2 · L29 的泛型检查尚未建模，覆盖说明过满

位置为 `docs/roadmap.md:13` 与 `formal/coq/README.md:214`。实际测试为 `formal/coq/theories/CoreExamples.v:578–586`。

规范 L29 要求无约束的 `fn ignore<T>(x: T) {}` 在定义处拒绝，有 `T: allow drop` 的定义通过，但以活票实例化时在调用处拒绝，并允许原样返回完整 `T` 的 `relay`。

当前 `cty` 没有类型变量或泛型约束，`stmt` 没有函数定义、调用或类型实例化。`l29_droppable_classification` 只计算六个具体类型的分类结果。因此它没有检查泛型定义期的假设，也没有证明实例化会保留全部线性项。源码翻译若在泛型边界错误地擦除能力，当前核心定理仍可能保持成立，因为这一步尚未进入模型。

应把 L29 标为“具体类型可丢弃性已验证，泛型定义与实例化待验证”，在后续边界中明确列出这一义务。完整标为覆盖前，需增加类型参数上下文、约束检查或已验证的泛型消去过程，以及 L29 的定义与调用正反例。

## 修复前的复现程序

以下程序在修复前曾于隔离临时目录中随七个 Core 模块编译通过。修复后的可运行断言见前述回归文件。最终计算输出为 `(true, true, false, false)`，依次对应元素印章先撤销再恢复、元素票据被替换、独占区域作用域内 Trap、共享借用作用域内 Trap。所有附加断言均由 `reflexivity` 证明，`Print Assumptions` 均输出空公理上下文。

在与 `_CoqProject` 相同的逻辑路径下编译核心模块后，将下列内容保存为 `ReviewProbes.v`，用 `coqc -q -Q theories ResourceCore ReviewProbes.v` 可重现。

```coq
From Coq Require Import List Bool.
From ResourceCore Require Import CoreSafety CoreExamples.
Import ListNotations.

Definition review_elem_reseal : prog :=
  Prog TUnit
    (op OpRingCreate ;;
     op OpReserve ;;
     SBranchOpt
       (op OpSealChecksum ;;
        op (OpVecNew (TPkt 0 (PSLive true))) ;;
        op (OpMove 1) ;;
        op OpVecPush ;;
        SWithElemMut 0 (op OpWritePayload ;; op OpSealChecksum) ;;
        drain_pkt_vec ;;
        destroy_ring_and_ret_unit)
       destroy_ring_and_ret_unit).
Example review_elem_reseal_accepts : check_prog review_elem_reseal = true.
Proof. reflexivity. Qed.

Definition review_elem_replace : prog :=
  Prog TUnit
    (op OpRingCreate ;;
     op OpReserve ;;
     SBranchOpt
       (op (OpVecNew (TPkt 0 (PSLive false))) ;;
        op (OpMove 1) ;;
        op OpVecPush ;;
        SWithElemMut 0
          (op OpAbortPkt ;; op OpDrop ;; op OpReserve ;;
           SBranchOpt SSkip STrap) ;;
        drain_pkt_vec ;;
        destroy_ring_and_ret_unit)
       destroy_ring_and_ret_unit).
Example review_elem_replace_accepts : check_prog review_elem_replace = true.
Proof. reflexivity. Qed.
Example review_elem_replace_runs :
  mdrive 100 [true; true] (minitial review_elem_replace) =
  MReturned VUnit (Heap 2 [1; 0] [] [] [RingEntry false 0] [0] [] []).
Proof. reflexivity. Qed.

Definition review_trap_unique : prog :=
  Prog TUnit (op OpArenaNew ;; SWithUnique STrap).
Example review_trap_unique_rejects : check_prog review_trap_unique = false.
Proof. reflexivity. Qed.
Example review_trap_unique_runs :
  mdrive 20 [] (minitial review_trap_unique) = MTrapped.
Proof. reflexivity. Qed.

Definition review_trap_borrow : prog :=
  Prog TUnit (op (OpInt 7) ;; SWithBorrow STrap).
Example review_trap_borrow_rejects : check_prog review_trap_borrow = false.
Proof. reflexivity. Qed.
Example review_trap_borrow_runs :
  mdrive 20 [] (minitial review_trap_borrow) = MTrapped.
Proof. reflexivity. Qed.

Print Assumptions review_elem_reseal_accepts.
Print Assumptions review_elem_replace_accepts.
Print Assumptions review_trap_unique_rejects.
Print Assumptions review_trap_borrow_rejects.
Compute (check_prog review_elem_reseal, check_prog review_elem_replace,
         check_prog review_trap_unique, check_prog review_trap_borrow).
```
