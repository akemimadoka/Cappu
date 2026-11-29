From Coq Require Import List Arith.PeanoNat Bool.
From ResourceCore Require Import CoreSafety.
Import ListNotations.

(** Concise combinators for constructing Core-Cap litmus programs. *)
Definition op (o : cop) : stmt := SOp o.
Infix ";;" := SSeq (at level 60, right associativity).

Definition ret_unit : stmt := op OpUnit ;; SReturn.

Definition destroy_ring_and_ret_unit : stmt :=
  SRingTryDestroy (op OpDrop ;; ret_unit) STrap.

(** Non-deterministic hardware oracle driver: consumes a boolean from [nd]
    only at instructions that query external ring/DMA state ([OpReserve],
    [OpTrySubmit], [SRetry (S _)]), defaulting to [true] when [nd] is empty.
    Every step is a genuine [mstep] transition of the untyped machine. *)
Definition uses_choice (s : stmt) : bool :=
  match s with
  | SOp OpReserve | SOp OpTrySubmit | SRetry (S _) _ _ => true
  | _ => false
  end.

Fixpoint mdrive (fuel : nat) (nd : list bool) (st : mstate) : mstate :=
  match fuel, st with
  | S fuel', MRunning s k vs h =>
      let '(b, nd') :=
        if uses_choice s then
          match nd with b0 :: rest => (b0, rest) | [] => (true, []) end
        else (true, nd) in
      mdrive fuel' nd' (madvance b s k vs h)
  | _, _ => st
  end.

Lemma mdrive_reachable fuel nd st : mreaches st (mdrive fuel nd st).
Proof.
  assert (Hext : forall f choices start cur,
            mreaches start cur -> mreaches start (mdrive f choices cur)).
  { induction f as [|f' IH]; intros choices start cur R; [exact R|].
    destruct cur as [s k vs h | | |]; cbn [mdrive]; auto.
    destruct (uses_choice s).
    - destruct choices as [|b0 rest].
      + apply IH. eapply MMore; [exact R | constructor].
      + apply IH. eapply MMore; [exact R | constructor].
    - apply IH. eapply MMore; [exact R | constructor]. }
  apply Hext, MHere.
Qed.

(* ========================================================================= *)
(* 1. P1: Packet obligation linearity & no silent drop of Option<Pkt>        *)
(* ========================================================================= *)

Definition p1_bad_prog : prog :=
  Prog (TRing 0) (op OpRingCreate ;; op OpReserve ;; op OpDrop ;; SReturn).

Definition p1_good_prog : prog :=
  Prog TUnit
    (op OpRingCreate ;;
     op OpReserve ;;
     SBranchOpt
       (op OpAbortPkt ;; op OpDrop)
       SSkip ;;
     destroy_ring_and_ret_unit).

Example p1_rejects_dropping_optional_pkt :
  check_prog p1_bad_prog = false.
Proof. reflexivity. Qed.

Example p1_accepts_explicit_abort_cleanup :
  check_prog p1_good_prog = true.
Proof. reflexivity. Qed.

Example p1_good_reserved_run :
  mdrive 40 [true] (minitial p1_good_prog) =
  MReturned VUnit (Heap 1 [0] [] [] [RingEntry false 0] [0] [] []).
Proof. reflexivity. Qed.

Example p1_good_empty_run :
  mdrive 40 [false] (minitial p1_good_prog) =
  MReturned VUnit (Heap 0 [] [] [] [RingEntry false 0] [0] [] []).
Proof. reflexivity. Qed.

Example p1_unchecked_drop_leaks_ticket :
  exists h,
    mreaches (minitial p1_bad_prog) (MReturned (VRing 0 true) h) /\
    ~ pkts_balanced [VRing 0 true] [] h.
Proof.
  eexists. split.
  - exact (mdrive_reachable 20 [true] (minitial p1_bad_prog)).
  - intros H. specialize (H 0). discriminate.
Qed.

(* ========================================================================= *)
(* 2. P2: ChecksumValid invalidation on write_payload before try_submit      *)
(* ========================================================================= *)

Definition p2_bad_prog : prog :=
  Prog TUnit
    (op OpRingCreate ;;
     op OpReserve ;;
     SBranchOpt
       (op OpSealChecksum ;;
        op OpWritePayload ;;
        op OpTrySubmit ;;
        STrap)
       STrap).

Definition p2_good_prog : prog :=
  Prog TUnit
    (op OpRingCreate ;;
     op OpReserve ;;
     SBranchOpt
       (op OpSealChecksum ;;
        op OpWritePayload ;;
        op OpSealChecksum ;;
        op OpTrySubmit ;;
        SMatchRes
          (op OpDrop)
          (op OpAbortPkt ;; op OpDrop) ;;
        destroy_ring_and_ret_unit)
       destroy_ring_and_ret_unit).

Example p2_rejects_invalidated_checksum :
  check_prog p2_bad_prog = false.
Proof. reflexivity. Qed.

Example p2_raw_invalidated_submit_faults :
  mdrive 30 [true; true] (minitial p2_bad_prog) = MFault.
Proof. reflexivity. Qed.

Example p2_accepts_resealed_checksum :
  check_prog p2_good_prog = true.
Proof. reflexivity. Qed.

Example p2_resealed_sent_run :
  mdrive 50 [true; true] (minitial p2_good_prog) =
  MReturned VUnit (Heap 1 [0] [] [] [RingEntry false 0] [0] [] [true]).
Proof. reflexivity. Qed.

(* ========================================================================= *)
(* 3. P3: Arena.reset generational safety & RegionCap<@r> gating             *)
(* ========================================================================= *)

Definition p3_good_prog : prog :=
  Prog TInt
    (op OpArenaNew ;;
     op (OpInt 42) ;;
     op OpArenaAlloc ;;
     op (OpMove 1) ;;
     SWithUnique
       (op (OpMove 2) ;;
        op OpPtrRead ;;
        op (OpMove 1) ;;
        op OpDrop ;;
        op (OpMove 2) ;;
        op (OpMove 2)) ;;
     op OpArenaDestroy ;;
     op OpDrop ;;
     SReturn).

Definition p3_bad_stale_ptr_prog : prog :=
  Prog TInt
    (op OpArenaNew ;;
     op (OpInt 42) ;;
     op OpArenaAlloc ;;
     op (OpMove 1) ;;
     op OpArenaReset ;;
     SWithUnique
       (op (OpMove 2) ;;
        op OpPtrRead ;;
        STrap) ;;
     STrap).

Example p3_accepts_same_generation_read :
  check_prog p3_good_prog = true.
Proof. reflexivity. Qed.

Example p3_same_generation_reads_42 :
  mdrive 40 [] (minitial p3_good_prog) =
  MReturned (VInt 42) (Heap 0 [] [None] [0] [] [] [] []).
Proof. reflexivity. Qed.

Example p3_rejects_stale_ptr_after_reset :
  check_prog p3_bad_stale_ptr_prog = false.
Proof. reflexivity. Qed.

Example p3_raw_stale_ptr_after_reset_faults :
  mdrive 40 [] (minitial p3_bad_stale_ptr_prog) = MFault.
Proof. reflexivity. Qed.

(* ========================================================================= *)
(* 4. L1 & L10: Cross-ring brand isolation & distinct-packet stamp isolation *)
(* ========================================================================= *)

Definition l1_cross_ring_bad : prog :=
  Prog TUnit
    (op OpRingCreate ;;
     op OpRingCreate ;;
     op OpReserve ;;
     SBranchOpt
       (op (OpMove 2) ;;
        op (OpMove 1) ;;
        op OpAbortPkt ;;
        STrap)
       STrap).

Example l1_rejects_cross_ring_abort :
  check_prog l1_cross_ring_bad = false.
Proof. reflexivity. Qed.

Example l1_raw_cross_ring_abort_faults :
  mdrive 30 [true] (minitial l1_cross_ring_bad) = MFault.
Proof. reflexivity. Qed.

Definition l10_distinct_pkt_bad : prog :=
  Prog TUnit
    (op OpRingCreate ;;
     op OpReserve ;;
     SBranchOpt
       (op OpSealChecksum ;;
        op (OpMove 1) ;;
        op OpReserve ;;
        SBranchOpt
          (op OpTrySubmit ;; STrap)
          STrap)
       STrap).

Example l10_rejects_unsealed_second_packet :
  check_prog l10_distinct_pkt_bad = false.
Proof. reflexivity. Qed.

Example l10_raw_unsealed_second_packet_faults :
  mdrive 30 [true; true] (minitial l10_distinct_pkt_bad) = MFault.
Proof. reflexivity. Qed.

(* ========================================================================= *)
(* 5. L6(1)(2)(3) & L16: Bounded retry, double submit, stale SubmitRes, UAF  *)
(* ========================================================================= *)

Definition l6_bounded_retry_good : prog :=
  Prog TUnit
    (op OpRingCreate ;;
     op OpReserve ;;
     SBranchOpt
       (op OpSealChecksum ;;
        SRetry 2
          (op OpDrop)
          (op OpAbortPkt ;; op OpDrop) ;;
        destroy_ring_and_ret_unit)
       destroy_ring_and_ret_unit).

Example l6_1_accepts_bounded_retry :
  check_prog l6_bounded_retry_good = true.
Proof. reflexivity. Qed.

Example l6_1_busy_then_sent_conserves_pkt :
  mdrive 50 [true; false; true] (minitial l6_bounded_retry_good) =
  MReturned VUnit (Heap 1 [0] [] [] [RingEntry false 0] [0] [] []).
Proof. reflexivity. Qed.

Example l6_1_exhausted_then_aborted_conserves_pkt :
  mdrive 50 [true; false; false] (minitial l6_bounded_retry_good) =
  MReturned VUnit (Heap 1 [0] [] [] [RingEntry false 0] [0] [] []).
Proof. reflexivity. Qed.

Definition l6_2_double_submit_bad : prog :=
  Prog TUnit
    (op OpRingCreate ;;
     op OpReserve ;;
     SBranchOpt
       (op OpSealChecksum ;;
        op OpTrySubmit ;;
        SMatchRes
          (op OpTrySubmit ;; STrap)
          STrap)
       STrap).

Example l6_2_rejects_post_sent_submit :
  check_prog l6_2_double_submit_bad = false.
Proof. reflexivity. Qed.

Example l6_2_raw_post_sent_submit_faults :
  mdrive 30 [true; true; true] (minitial l6_2_double_submit_bad) = MFault.
Proof. reflexivity. Qed.

(** L6(3): Saving a Copy SubmitRes (#0 = Busy) across a second TrySubmit
    (#1 = Sent) and matching the stale #0 Busy result cannot unlock the
    already-sent packet in the typechecker, and faults on the raw machine. *)
Definition l6_3_stale_res_replay_bad : prog :=
  Prog TUnit
    (op OpRingCreate ;;
     op OpReserve ;;
     SBranchOpt
       (op OpSealChecksum ;;
        op OpTrySubmit ;;
        op OpCopy ;;
        SMatchRes
          STrap
          (op (OpMove 2) ;;
           op (OpMove 2) ;;
           op OpTrySubmit ;;
           op OpDrop ;;
           op (OpMove 2) ;;
           SMatchRes
             STrap
             (op OpTrySubmit ;; STrap)))
       STrap).

Example l6_3_rejects_stale_submit_res_replay :
  check_prog l6_3_stale_res_replay_bad = false.
Proof. reflexivity. Qed.

Example l6_3_raw_stale_submit_res_replay_faults :
  mdrive 60 [true; false; true; true] (minitial l6_3_stale_res_replay_bad) = MFault.
Proof. reflexivity. Qed.

Definition l16_use_after_submit_bad : prog :=
  Prog TUnit
    (op OpRingCreate ;;
     op OpReserve ;;
     SBranchOpt
       (op OpSealChecksum ;;
        op OpTrySubmit ;;
        SMatchRes
          (op OpReadHeader ;; STrap)
          STrap)
       STrap).

Example l16_rejects_read_after_sent :
  check_prog l16_use_after_submit_bad = false.
Proof. reflexivity. Qed.

Example l16_raw_read_after_sent_faults :
  mdrive 30 [true; true] (minitial l16_use_after_submit_bad) = MFault.
Proof. reflexivity. Qed.

(* ========================================================================= *)
(* 6. L8, L17 & L30: Aliased Ptr<@r,Int>, RegionStorable, &local escape      *)
(* ========================================================================= *)

Definition l8_aliased_ptr_good : prog :=
  Prog TInt
    (op OpArenaNew ;;
     op (OpInt 10) ;;
     op OpArenaAlloc ;;
     op OpCopy ;;
     op (OpMove 2) ;;
     SWithUnique
       (op (OpMove 2) ;;
        op (OpInt 99) ;;
        op OpPtrWrite ;;
        op OpDrop ;;
        op (OpMove 2) ;;
        op OpPtrRead ;;
        op (OpMove 1) ;;
        op OpDrop ;;
        op (OpMove 2) ;;
        op (OpMove 2)) ;;
     op OpArenaDestroy ;;
     op OpDrop ;;
     SReturn).

Example l8_accepts_aliased_ptr_mutation :
  check_prog l8_aliased_ptr_good = true.
Proof. reflexivity. Qed.

Example l8_aliased_ptr_reads_updated_99 :
  mdrive 120 [] (minitial l8_aliased_ptr_good) =
  MReturned (VInt 99) (Heap 0 [] [None] [0] [] [] [] []).
Proof. reflexivity. Qed.

Definition l17_arena_linear_leak_bad : prog :=
  Prog (TRing 0)
    (op OpArenaNew ;;
     op OpRingCreate ;;
     op OpReserve ;;
     op (OpMove 2) ;;
     op (OpMove 1) ;;
     op OpArenaAlloc ;;
     op OpDrop ;;
     op OpArenaReset ;;
     op OpArenaDestroy ;;
     op OpDrop ;;
     SReturn).

Example l17_rejects_storing_pkt_in_arena :
  check_prog l17_arena_linear_leak_bad = false.
Proof. reflexivity. Qed.

Example l17_raw_arena_reset_leaks_pkt :
  exists h,
    mreaches (minitial l17_arena_linear_leak_bad) (MReturned (VRing 0 true) h) /\
    ~ pkts_balanced [VRing 0 true] [] h.
Proof.
  eexists. split.
  - exact (mdrive_reachable 40 [true] (minitial l17_arena_linear_leak_bad)).
  - intros H. specialize (H 0). discriminate.
Qed.

(** L30: Attempting to stash a lexical borrow [&local] inside an [Arena<@r>],
    exiting the borrow scope, reading the escaped [VRef] back from the arena,
    and dereferencing the dangling frame slot. *)
Definition l30_borrow_arena_escape_bad : prog :=
  Prog TInt
    (op OpArenaNew ;;
     op (OpInt 7) ;;
     SWithBorrow
       (op (OpMove 2) ;;
        op (OpMove 1) ;;
        op OpArenaAlloc ;;
        op (OpMove 2)) ;;
     op OpDrop ;;
     op (OpMove 1) ;;
     SWithUnique
       (op (OpMove 2) ;;
        op OpPtrRead ;;
        op OpReadRef ;;
        STrap) ;;
     STrap).

Example l30_rejects_stashing_borrow_in_arena :
  check_prog l30_borrow_arena_escape_bad = false.
Proof. reflexivity. Qed.

Example l30_raw_escaped_borrow_deref_faults :
  mdrive 50 [] (minitial l30_borrow_arena_escape_bad) = MFault.
Proof. reflexivity. Qed.

(* ========================================================================= *)
(* 7. L14, L21, L22, L28 & L29: Trap, Vec<Pkt> protocols, branch join, drop  *)
(* ========================================================================= *)

Definition l14_trap_with_live_pkt : prog :=
  Prog TUnit (op OpRingCreate ;; op OpReserve ;; STrap).

Example l14_accepts_trap_holding_live_pkt :
  check_prog l14_trap_with_live_pkt = true.
Proof. reflexivity. Qed.

Example l14_trap_terminates_as_mtrapped :
  mdrive 20 [true] (minitial l14_trap_with_live_pkt) = MTrapped.
Proof. reflexivity. Qed.

Definition l21_elem_mut_consume_bad : prog :=
  Prog TUnit
    (op OpRingCreate ;;
     op OpReserve ;;
     SBranchOpt
       (op (OpVecNew (TPkt 0 (PSLive false))) ;;
        op (OpMove 1) ;;
        op OpVecPush ;;
        SWithElemMut 0 (op OpAbortPkt) ;;
        SPopBranch
          (op (OpMove 2) ;; op (OpMove 1) ;; op OpAbortPkt ;; STrap)
          STrap)
       STrap).

Example l21_rejects_consuming_pkt_through_elem_mut :
  check_prog l21_elem_mut_consume_bad = false.
Proof. reflexivity. Qed.

Example l21_raw_elem_mut_consumption_causes_fault :
  mdrive 50 [true] (minitial l21_elem_mut_consume_bad) = MFault.
Proof. reflexivity. Qed.

Definition drain_pkt_vec : stmt :=
  SWhilePop
    (op (OpMove 2) ;;
     op (OpMove 1) ;;
     op OpAbortPkt ;;
     op OpDrop ;;
     op (OpMove 1)) ;;
  op OpVecIntoEmpty.

Definition l21_elem_mut_preserve_good : prog :=
  Prog TUnit
    (op OpRingCreate ;;
     op OpReserve ;;
     SBranchOpt
       (op (OpVecNew (TPkt 0 (PSLive false))) ;;
        op (OpMove 1) ;;
        op OpVecPush ;;
        SWithElemMut 0 (op OpWritePayload) ;;
        drain_pkt_vec ;;
        destroy_ring_and_ret_unit)
       destroy_ring_and_ret_unit).

Example l21_accepts_type_preserving_elem_mut :
  check_prog l21_elem_mut_preserve_good = true.
Proof. reflexivity. Qed.

Example l21_elem_mut_preserve_run :
  mdrive 60 [true] (minitial l21_elem_mut_preserve_good) =
  MReturned VUnit (Heap 1 [0] [] [] [RingEntry false 0] [0] [] []).
Proof. reflexivity. Qed.

Definition l22_asymmetric_branch_bad : prog :=
  Prog TUnit
    (op OpRingCreate ;;
     op OpReserve ;;
     SBranchOpt
       (op OpNone ;;
        op (OpWiden (TOptional TUnit)) ;;
        SBranchOpt
          (op OpDrop ;; op OpAbortPkt)
          SSkip ;;
        op OpAbortPkt ;;
        op OpDrop ;;
        destroy_ring_and_ret_unit)
       destroy_ring_and_ret_unit).

Example l22_rejects_asymmetric_linear_consumption :
  check_prog l22_asymmetric_branch_bad = false.
Proof. reflexivity. Qed.

Definition l22_option_join_good : prog :=
  Prog TUnit
    (op OpRingCreate ;;
     op OpReserve ;;
     SBranchOpt
       (op OpSealChecksum ;; op OpWrap)
       (op OpNone) ;;
     SBranchOpt
       (op OpAbortPkt ;; op OpDrop)
       SSkip ;;
     destroy_ring_and_ret_unit).

Example l22_accepts_present_absent_join_to_optional :
  check_prog l22_option_join_good = true.
Proof. reflexivity. Qed.

Example l22_option_join_some_run :
  mdrive 50 [true] (minitial l22_option_join_good) =
  MReturned VUnit (Heap 1 [0] [] [] [RingEntry false 0] [0] [] []).
Proof. reflexivity. Qed.

Definition l28_vec_drop_bad : prog :=
  Prog (TRing 0)
    (op OpRingCreate ;;
     op (OpVecNew (TPkt 0 (PSLive false))) ;;
     op OpDrop ;;
     SReturn).

Example l28_rejects_implicit_drop_of_pkt_vec :
  check_prog l28_vec_drop_bad = false.
Proof. reflexivity. Qed.

Definition l28_vec_while_pop_two_good : prog :=
  Prog TUnit
    (op OpRingCreate ;;
     op (OpVecNew (TPkt 0 (PSLive false))) ;;
     op (OpMove 1) ;;
     op OpReserve ;;
     SBranchOpt
       (op (OpMove 2) ;;
        op (OpMove 1) ;;
        op OpVecPush ;;
        op (OpMove 1) ;;
        op OpReserve ;;
        SBranchOpt
          (op (OpMove 2) ;; op (OpMove 1) ;; op OpVecPush)
          (op (OpMove 1)) ;;
        drain_pkt_vec ;;
        destroy_ring_and_ret_unit)
       (op (OpMove 1) ;;
        op OpVecIntoEmpty ;;
        destroy_ring_and_ret_unit)).

Example l28_accepts_while_pop_then_into_empty :
  check_prog l28_vec_while_pop_two_good = true.
Proof. reflexivity. Qed.

Example l28_drains_both_packets_in_lifo_order :
  mdrive 150 [true; true] (minitial l28_vec_while_pop_two_good) =
  MReturned VUnit (Heap 2 [0; 1] [] [] [RingEntry false 0] [0] [] []).
Proof. reflexivity. Qed.

Example l29_droppable_classification :
  (droppable (TVec TInt false),
   droppable (TPkt 0 PSSpent),
   droppable (TPkt 0 (PSLive false)),
   droppable (TVec (TPkt 0 (PSLive false)) true),
   droppable (TArena 0 false),
   droppable (TRing 0)) =
  (true, true, false, false, false, false).
Proof. reflexivity. Qed.

