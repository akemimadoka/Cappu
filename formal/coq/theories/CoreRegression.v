From Coq Require Import List Bool.
From ResourceCore Require Import CoreDMA CoreExamples.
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
Example review_elem_reseal_rejects : check_prog review_elem_reseal = false.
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
Example review_elem_replace_rejects : check_prog review_elem_replace = false.
Proof. reflexivity. Qed.
Example review_elem_replace_runs :
  mdrive 100 [true; true] (minitial review_elem_replace) =
  MReturned VUnit (Heap 2 [1; 0] [] [] [RingEntry false 0] [0] [] []).
Proof. reflexivity. Qed.

Definition review_trap_unique : prog :=
  Prog TUnit (op OpArenaNew ;; SWithUnique STrap).
Example review_trap_unique_accepts : check_prog review_trap_unique = true.
Proof. reflexivity. Qed.
Example review_trap_unique_runs :
  mdrive 20 [] (minitial review_trap_unique) = MTrapped.
Proof. reflexivity. Qed.

Definition review_trap_borrow : prog :=
  Prog TUnit (op (OpInt 7) ;; SWithBorrow STrap).
Example review_trap_borrow_accepts : check_prog review_trap_borrow = true.
Proof. reflexivity. Qed.
Example review_trap_borrow_runs :
  mdrive 20 [] (minitial review_trap_borrow) = MTrapped.
Proof. reflexivity. Qed.


(** Reordering cannot turn a borrowed slot into an owned packet. *)
Definition borrowed_reordered_reseal : prog :=
  Prog TUnit
    (op OpRingCreate ;; op OpReserve ;;
     SBranchOpt
       (op OpSealChecksum ;;
        op (OpVecNew (TPkt 0 (PSLive true))) ;;
        op (OpMove 1) ;; op OpVecPush ;;
        SWithElemMut 0
          (op (OpMove 1) ;; op (OpMove 1) ;;
           op OpWritePayload ;; op OpSealChecksum) ;;
        drain_pkt_vec ;; destroy_ring_and_ret_unit)
       destroy_ring_and_ret_unit).
Example rejects_reordered_borrowed_reseal :
  check_prog borrowed_reordered_reseal = false.
Proof. reflexivity. Qed.

Definition borrowed_header_read : prog :=
  Prog TUnit
    (op OpRingCreate ;; op OpReserve ;;
     SBranchOpt
       (op OpSealChecksum ;;
        op (OpVecNew (TPkt 0 (PSLive true))) ;;
        op (OpMove 1) ;; op OpVecPush ;;
        SWithElemMut 0 (op OpReadHeader ;; op OpDrop) ;;
        drain_pkt_vec ;; destroy_ring_and_ret_unit)
       destroy_ring_and_ret_unit).
Example accepts_reading_borrowed_header :
  check_prog borrowed_header_read = true.
Proof. reflexivity. Qed.

Definition trap_in_element : prog :=
  Prog TUnit (op (OpVecNew TInt) ;; op (OpInt 7) ;; op OpVecPush ;;
              SWithElemMut 0 STrap).
Example accepts_trap_in_element : check_prog trap_in_element = true.
Proof. reflexivity. Qed.
Example trap_in_element_terminates :
  mdrive 30 [] (minitial trap_in_element) = MTrapped.
Proof. reflexivity. Qed.

Definition trap_in_pop_loop : prog :=
  Prog TUnit (op (OpVecNew TInt) ;; op (OpInt 7) ;; op OpVecPush ;;
              SWhilePop (op OpRingCreate ;; STrap) ;;
              op OpVecIntoEmpty ;; ret_unit).
Example accepts_allocating_then_trapping_in_pop_loop :
  check_prog trap_in_pop_loop = true.
Proof. reflexivity. Qed.
Example trap_in_pop_loop_terminates :
  mdrive 30 [] (minitial trap_in_pop_loop) = MTrapped.
Proof. reflexivity. Qed.

Example still_rejects_return_across_borrow_scope :
  check_prog (Prog TUnit (op OpArenaNew ;; SWithUnique ret_unit)) = false.
Proof. reflexivity. Qed.

(** A submitted packet is held by the device until a completion event. *)
Definition after_submit_heap : mheap :=
  Heap 1 [0] [] [] [RingEntry true 0] [] [] [true].
Definition awaiting_destroy : dma_state :=
  DmaState (MRunning destroy_ring_and_ret_unit [] [VRing 0 true] after_submit_heap)
           (set_inflight (fun _ => 0) 0 1).

Example hardware_inflight_blocks_destroy :
  dma_cpu (dma_advance (CpuStep true) awaiting_destroy) =
  MRunning STrap [] [VRing 0 true] after_submit_heap.
Proof. reflexivity. Qed.

Example completion_allows_destroy :
  dma_cpu (dma_advance (CpuStep true)
    (dma_advance (DeviceComplete 0) awaiting_destroy)) =
  MRunning (op OpDrop ;; ret_unit) [] [VRing 0 false]
    (Heap 1 [0] [] [] [RingEntry false 0] [0] [] [true]).
Proof. reflexivity. Qed.

Example spurious_completion_does_not_underflow :
  dma_inflight (dma_advance (DeviceComplete 0)
    (dma_advance (DeviceComplete 0) awaiting_destroy)) 0 = 0.
Proof. reflexivity. Qed.

Example completion_preserves_other_rings :
  dma_inflight (dma_advance (DeviceComplete 1) awaiting_destroy) 0 = 1.
Proof. reflexivity. Qed.

Definition no_completion_inputs := repeat (CpuStep true) 80.
Definition completing_inputs :=
  flat_map (fun _ => [CpuStep true; DeviceComplete 0]) (seq 0 80).
Definition p2_dma_blocked := dma_drive no_completion_inputs (dma_initial p2_good_prog).
Definition p2_dma_completed := dma_drive completing_inputs (dma_initial p2_good_prog).

Example checked_sender_waits_for_hardware :
  check_prog p2_good_prog = true /\
  dma_cpu p2_dma_blocked = MTrapped /\
  dma_inflight p2_dma_blocked 0 = 1.
Proof. repeat split; reflexivity. Qed.

Example checked_sender_returns_after_completion :
  dma_cpu p2_dma_completed =
    MReturned VUnit (Heap 1 [0] [] [] [RingEntry false 0] [0] [] [true]) /\
  dma_inflight p2_dma_completed 0 = 0.
Proof. split; reflexivity. Qed.

Example retry_success_also_belongs_to_hardware :
  let st := dma_drive (repeat (CpuStep true) 80) (dma_initial l6_bounded_retry_good) in
  dma_cpu st = MTrapped /\ dma_inflight st 0 = 1.
Proof. split; reflexivity. Qed.

Print Assumptions accepts_reading_borrowed_header.
Print Assumptions accepts_allocating_then_trapping_in_pop_loop.
Print Assumptions checked_sender_returns_after_completion.
