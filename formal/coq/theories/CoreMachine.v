From Coq Require Import List Arith.PeanoNat Bool.
From ResourceCore Require Export CoreSyntax.
Import ListNotations.

(** Untyped operational machine for Core-Cap with explicit Fault vs Trapped
    states and exact conservation ledgers for tickets, arenas, and rings. *)

Inductive mval :=
| VUnit
| VInt (n : nat)
| VRef (fid : nat)
| VBorrowed (fid : nat) (orig : mval)
| VArena (gid : nat) (unlocked : bool)
| VRegionCap (gid : nat)
| VPtr (gid : nat) (ofs : nat)
| VRing (rid : nat) (live : bool)
| VPkt (tid : nat) (rid : nat) (live : bool) (csum : bool)
| VRes (dstep : nat) (sent : bool)
| VNone
| VSome (v : mval)
| VVec (elems : list mval).

Record ring_entry := RingEntry { r_live : bool; r_out : nat }.

Record mheap := Heap {
  next_pkt : nat;
  retired_pkts : list nat;
  arenas : list (option (list mval));
  retired_arenas : list nat;
  rings : list ring_entry;
  retired_rings : list nat;
  frames : list (option mval);
  outcomes : list bool
}.

Definition empty_heap : mheap :=
  Heap 0 [] [] [] [] [] [] [].

Fixpoint update_nth {A} (n : nat) (x : A) (xs : list A) : list A :=
  match n, xs with
  | 0, _ :: rest => x :: rest
  | S n', y :: rest => y :: update_nth n' x rest
  | _, [] => []
  end.

Inductive kframe :=
| KSeq (next : stmt)
| KEndUnique (gid : nat)
| KEndBorrow (fid : nat)
| KEndElemMut (before after : list mval)
| KWhilePop (body : stmt).

Definition is_kseq (f : kframe) : bool :=
  match f with KSeq _ => true | _ => false end.

Inductive mstate :=
| MRunning (s : stmt) (k : list kframe) (stack : list mval) (h : mheap)
| MReturned (v : mval) (h : mheap)
| MTrapped
| MFault.

Definition exec_op (b : bool) (o : cop) (k : list kframe)
                   (vs : list mval) (h : mheap) : mstate :=
  match o, vs with
  | OpUnit, _ => MRunning SSkip k (VUnit :: vs) h
  | OpInt n, _ => MRunning SSkip k (VInt n :: vs) h
  | OpNone, _ => MRunning SSkip k (VNone :: vs) h
  | OpWrap, v :: rest => MRunning SSkip k (VSome v :: rest) h
  | OpWiden _, v :: rest => MRunning SSkip k (v :: rest) h
  | OpMove slot, _ =>
      match take_nth slot vs with
      | Some (v, rest) => MRunning SSkip k (v :: rest) h
      | None => MFault
      end
  | OpCopy, v :: rest => MRunning SSkip k (v :: v :: rest) h
  | OpDrop, _ :: rest => MRunning SSkip k rest h
  | OpReadRef, VRef fid :: rest =>
      match nth_error (frames h) fid with
      | Some (Some v) => MRunning SSkip k (v :: VRef fid :: rest) h
      | _ => MFault
      end
  | OpArenaNew, _ =>
      let gid := length (arenas h) in
      let h' := Heap (next_pkt h) (retired_pkts h) (arenas h ++ [Some []])
                     (retired_arenas h) (rings h) (retired_rings h)
                     (frames h) (outcomes h) in
      MRunning SSkip k (VArena gid true :: vs) h'
  | OpArenaAlloc, v :: VArena gid true :: rest =>
      match nth_error (arenas h) gid with
      | Some (Some cells) =>
          let ofs := length cells in
          let h' := Heap (next_pkt h) (retired_pkts h)
                         (update_nth gid (Some (cells ++ [v])) (arenas h))
                         (retired_arenas h) (rings h) (retired_rings h)
                         (frames h) (outcomes h) in
          MRunning SSkip k (VPtr gid ofs :: VArena gid true :: rest) h'
      | _ => MFault
      end
  | OpArenaReset, VArena gid true :: rest =>
      match nth_error (arenas h) gid with
      | Some (Some _) =>
          let ar1 := update_nth gid None (arenas h) in
          let gid' := length ar1 in
          let h' := Heap (next_pkt h) (retired_pkts h) (ar1 ++ [Some []])
                         (gid :: retired_arenas h) (rings h) (retired_rings h)
                         (frames h) (outcomes h) in
          MRunning SSkip k (VArena gid' true :: rest) h'
      | _ => MFault
      end
  | OpArenaDestroy, VArena gid true :: rest =>
      match nth_error (arenas h) gid with
      | Some (Some _) =>
          let h' := Heap (next_pkt h) (retired_pkts h)
                         (update_nth gid None (arenas h))
                         (gid :: retired_arenas h) (rings h) (retired_rings h)
                         (frames h) (outcomes h) in
          MRunning SSkip k (VUnit :: rest) h'
      | _ => MFault
      end
  | OpPtrRead, VPtr gid ofs :: VRegionCap cgid :: rest =>
      if gid =? cgid then
        match nth_error (arenas h) gid with
        | Some (Some cells) =>
            match nth_error cells ofs with
            | Some v => MRunning SSkip k (v :: VPtr gid ofs :: VRegionCap cgid :: rest) h
            | None => MFault
            end
        | _ => MFault
        end
      else MFault
  | OpPtrWrite, v :: VPtr gid ofs :: VRegionCap cgid :: rest =>
      if gid =? cgid then
        match nth_error (arenas h) gid with
        | Some (Some cells) =>
            if ofs <? length cells then
              let h' := Heap (next_pkt h) (retired_pkts h)
                             (update_nth gid (Some (update_nth ofs v cells)) (arenas h))
                             (retired_arenas h) (rings h) (retired_rings h)
                             (frames h) (outcomes h) in
              MRunning SSkip k (VPtr gid ofs :: VRegionCap cgid :: rest) h'
            else MFault
        | _ => MFault
        end
      else MFault
  | OpRingCreate, _ =>
      let rid := length (rings h) in
      let h' := Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
                     (rings h ++ [RingEntry true 0]) (retired_rings h)
                     (frames h) (outcomes h) in
      MRunning SSkip k (VRing rid true :: vs) h'
  | OpReserve, VRing rid true :: rest =>
      match nth_error (rings h) rid with
      | Some (RingEntry true outc) =>
          if b then
            let tid := next_pkt h in
            let h' := Heap (S tid) (retired_pkts h) (arenas h) (retired_arenas h)
                           (update_nth rid (RingEntry true (S outc)) (rings h))
                           (retired_rings h) (frames h) (outcomes h) in
            MRunning SSkip k (VSome (VPkt tid rid true false) :: VRing rid true :: rest) h'
          else
            MRunning SSkip k (VNone :: VRing rid true :: rest) h
      | _ => MFault
      end
  | OpReadHeader, VPkt tid rid true csum :: rest =>
      match nth_error (rings h) rid with
      | Some (RingEntry true _) =>
          MRunning SSkip k (VInt 1 :: VPkt tid rid true csum :: rest) h
      | _ => MFault
      end
  | OpWritePayload, VPkt tid rid true _ :: rest =>
      match nth_error (rings h) rid with
      | Some (RingEntry true _) =>
          MRunning SSkip k (VPkt tid rid true false :: rest) h
      | _ => MFault
      end
  | OpSealChecksum, VPkt tid rid true _ :: rest =>
      match nth_error (rings h) rid with
      | Some (RingEntry true _) =>
          MRunning SSkip k (VPkt tid rid true true :: rest) h
      | _ => MFault
      end
  | OpAbortPkt, VPkt tid prid true _ :: VRing rrid true :: rest =>
      if prid =? rrid then
        match nth_error (rings h) rrid with
        | Some (RingEntry true (S outc)) =>
            let h' := Heap (next_pkt h) (tid :: retired_pkts h)
                           (arenas h) (retired_arenas h)
                           (update_nth rrid (RingEntry true outc) (rings h))
                           (retired_rings h) (frames h) (outcomes h) in
            MRunning SSkip k (VPkt tid prid false false :: VRing rrid true :: rest) h'
        | _ => MFault
        end
      else MFault
  | OpTrySubmit, VPkt tid prid true true :: VRing rrid true :: rest =>
      if prid =? rrid then
        match nth_error (rings h) rrid with
        | Some (RingEntry true (S outc)) =>
            let dstep := length (outcomes h) in
            if b then
              let h' := Heap (next_pkt h) (tid :: retired_pkts h)
                             (arenas h) (retired_arenas h)
                             (update_nth rrid (RingEntry true outc) (rings h))
                             (retired_rings h) (frames h) (outcomes h ++ [true]) in
              MRunning SSkip k
                (VRes dstep true :: VPkt tid prid false false :: VRing rrid true :: rest) h'
            else
              let h' := Heap (next_pkt h) (retired_pkts h)
                             (arenas h) (retired_arenas h)
                             (rings h) (retired_rings h)
                             (frames h) (outcomes h ++ [false]) in
              MRunning SSkip k
                (VRes dstep false :: VPkt tid prid true true :: VRing rrid true :: rest) h'
        | _ => MFault
        end
      else MFault
  | OpVecNew _, _ => MRunning SSkip k (VVec [] :: vs) h
  | OpVecPush, v :: VVec elems :: rest =>
      MRunning SSkip k (VVec (v :: elems) :: rest) h
  | OpVecIntoEmpty, VVec [] :: rest =>
      MRunning SSkip k rest h
  | _, _ => MFault
  end.

Definition step_skip (k : list kframe) (vs : list mval) (h : mheap) : mstate :=
  match k, vs with
  | [], v :: _ => MReturned v h
  | KSeq s2 :: k', _ => MRunning s2 k' vs h
  | KEndUnique gid :: k', VRegionCap cgid :: VArena agid false :: rest =>
      if (gid =? cgid) && (gid =? agid) then
        MRunning SSkip k' (VArena gid true :: rest) h
      else MFault
  | KEndBorrow fid :: k', VBorrowed bfid orig :: rest =>
      if fid =? bfid then
        let h' := Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
                       (rings h) (retired_rings h)
                       (update_nth fid None (frames h)) (outcomes h) in
        MRunning SSkip k' (orig :: rest) h'
      else MFault
  | KEndElemMut before after :: k', e' :: rest =>
      MRunning SSkip k' (VVec (before ++ e' :: after) :: rest) h
  | KWhilePop body :: k', VVec elems :: rest =>
      MRunning (SWhilePop body) k' (VVec elems :: rest) h
  | _, _ => MFault
  end.

Definition madvance (b : bool) (s : stmt) (k : list kframe)
                    (vs : list mval) (h : mheap) : mstate :=
  match s, vs with
  | SSkip, _ => step_skip k vs h
  | SOp o, _ => exec_op b o k vs h
  | SSeq s1 s2, _ => MRunning s1 (KSeq s2 :: k) vs h
  | SReturn, v :: _ =>
      if forallb is_kseq k then MReturned v h else MFault
  | STrap, _ => MTrapped
  | SBranchOpt s_some _, VSome v :: rest => MRunning s_some k (v :: rest) h
  | SBranchOpt _ s_none, VNone :: rest => MRunning s_none k rest h
  | SMatchRes s_sent _, VRes _ true :: rest => MRunning s_sent k rest h
  | SMatchRes _ s_busy, VRes _ false :: rest => MRunning s_busy k rest h
  | SPopBranch s_some _, VVec (x :: rest_e) :: rest =>
      MRunning s_some k (x :: VVec rest_e :: rest) h
  | SPopBranch _ s_none, VVec [] :: rest =>
      MRunning s_none k (VVec [] :: rest) h
  | SWhilePop body, VVec (x :: rest_e) :: rest =>
      MRunning body (KWhilePop body :: k) (x :: VVec rest_e :: rest) h
  | SWhilePop _, VVec [] :: rest =>
      MRunning SSkip k (VVec [] :: rest) h
  | SRetry 0 _ s_ex, VPkt _ prid true true :: VRing rrid true :: _ =>
      if prid =? rrid then
        match nth_error (rings h) rrid with
        | Some (RingEntry true (S _)) => MRunning s_ex k vs h
        | _ => MFault
        end
      else MFault
  | SRetry (S lim) s_sent s_ex, VPkt tid prid true true :: VRing rrid true :: rest =>
      if prid =? rrid then
        match nth_error (rings h) rrid with
        | Some (RingEntry true (S outc)) =>
            if b then
              let h' := Heap (next_pkt h) (tid :: retired_pkts h)
                             (arenas h) (retired_arenas h)
                             (update_nth rrid (RingEntry true outc) (rings h))
                             (retired_rings h) (frames h) (outcomes h) in
              MRunning s_sent k (VPkt tid prid false false :: VRing rrid true :: rest) h'
            else
              MRunning (SRetry lim s_sent s_ex) k vs h
        | _ => MFault
        end
      else MFault
  | SWithUnique body, VArena gid true :: rest =>
      match nth_error (arenas h) gid with
      | Some (Some _) =>
          MRunning body (KEndUnique gid :: k)
            (VRegionCap gid :: VArena gid false :: rest) h
      | _ => MFault
      end
  | SWithBorrow body, v :: rest =>
      let fid := length (frames h) in
      let h' := Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
                     (rings h) (retired_rings h) (frames h ++ [Some v]) (outcomes h) in
      MRunning body (KEndBorrow fid :: k) (VRef fid :: VBorrowed fid v :: rest) h'
  | SWithElemMut idx body, VVec elems :: rest =>
      match split_nth idx elems with
      | Some (before, e, after) =>
          MRunning body (KEndElemMut before after :: k) (e :: rest) h
      | None => MTrapped
      end
  | SRingTryDestroy s_ok s_busy, VRing rid true :: rest =>
      match nth_error (rings h) rid with
      | Some (RingEntry true 0) =>
          let h' := Heap (next_pkt h) (retired_pkts h) (arenas h) (retired_arenas h)
                         (update_nth rid (RingEntry false 0) (rings h))
                         (rid :: retired_rings h) (frames h) (outcomes h) in
          MRunning s_ok k (VRing rid false :: rest) h'
      | Some (RingEntry true (S _)) =>
          MRunning s_busy k vs h
      | _ => MFault
      end
  | _, _ => MFault
  end.

Inductive mstep : mstate -> mstate -> Prop :=
| MStep b s k vs h : mstep (MRunning s k vs h) (madvance b s k vs h).

Inductive mreaches (start : mstate) : mstate -> Prop :=
| MHere : mreaches start start
| MMore x y : mreaches start x -> mstep x y -> mreaches start y.

Definition minitial (p : prog) : mstate :=
  MRunning (body p) [] [] empty_heap.

(** Exact resource accounting across nested values and active frames. *)
Definition mhit (id i : nat) : nat := if id =? i then 1 else 0.

Fixpoint count_uses (ids : list nat) (i : nat) : nat :=
  match ids with [] => 0 | id :: rest => mhit id i + count_uses rest i end.

Fixpoint val_pkt (v : mval) (i : nat) : nat :=
  let fix list_pkt (vs : list mval) : nat :=
    match vs with [] => 0 | w :: rest => val_pkt w i + list_pkt rest end in
  match v with
  | VPkt tid _ true _ => mhit tid i
  | VSome w | VBorrowed _ w => val_pkt w i
  | VVec elems => list_pkt elems
  | _ => 0
  end.

Fixpoint stack_pkt (vs : list mval) (i : nat) : nat :=
  match vs with [] => 0 | v :: rest => val_pkt v i + stack_pkt rest i end.

Fixpoint k_pkt (k : list kframe) (i : nat) : nat :=
  match k with
  | [] => 0
  | KEndElemMut before after :: rest =>
      stack_pkt before i + stack_pkt after i + k_pkt rest i
  | _ :: rest => k_pkt rest i
  end.

Fixpoint val_ring_out (v : mval) (rid : nat) : nat :=
  let fix list_ro (vs : list mval) : nat :=
    match vs with [] => 0 | w :: rest => val_ring_out w rid + list_ro rest end in
  match v with
  | VPkt _ prid true _ => mhit prid rid
  | VSome w | VBorrowed _ w => val_ring_out w rid
  | VVec elems => list_ro elems
  | _ => 0
  end.

Fixpoint stack_ring_out (vs : list mval) (rid : nat) : nat :=
  match vs with [] => 0 | v :: rest => val_ring_out v rid + stack_ring_out rest rid end.

Fixpoint k_ring_out (k : list kframe) (rid : nat) : nat :=
  match k with
  | [] => 0
  | KEndElemMut before after :: rest =>
      stack_ring_out before rid + stack_ring_out after rid + k_ring_out rest rid
  | _ :: rest => k_ring_out rest rid
  end.

Fixpoint val_arena (v : mval) (gid : nat) : nat :=
  let fix list_ar (vs : list mval) : nat :=
    match vs with [] => 0 | w :: rest => val_arena w gid + list_ar rest end in
  match v with
  | VArena agid _ => mhit agid gid
  | VSome w | VBorrowed _ w => val_arena w gid
  | VVec elems => list_ar elems
  | _ => 0
  end.

Fixpoint stack_arena (vs : list mval) (gid : nat) : nat :=
  match vs with [] => 0 | v :: rest => val_arena v gid + stack_arena rest gid end.

Fixpoint k_arena (k : list kframe) (gid : nat) : nat :=
  match k with
  | [] => 0
  | KEndElemMut before after :: rest =>
      stack_arena before gid + stack_arena after gid + k_arena rest gid
  | _ :: rest => k_arena rest gid
  end.

Fixpoint val_ring_own (v : mval) (rid : nat) : nat :=
  let fix list_rn (vs : list mval) : nat :=
    match vs with [] => 0 | w :: rest => val_ring_own w rid + list_rn rest end in
  match v with
  | VRing rrid true => mhit rrid rid
  | VSome w | VBorrowed _ w => val_ring_own w rid
  | VVec elems => list_rn elems
  | _ => 0
  end.

Fixpoint stack_ring_own (vs : list mval) (rid : nat) : nat :=
  match vs with [] => 0 | v :: rest => val_ring_own v rid + stack_ring_own rest rid end.

Fixpoint k_ring_own (k : list kframe) (rid : nat) : nat :=
  match k with
  | [] => 0
  | KEndElemMut before after :: rest =>
      stack_ring_own before rid + stack_ring_own after rid + k_ring_own rest rid
  | _ :: rest => k_ring_own rest rid
  end.

Definition pkts_balanced (vs : list mval) (k : list kframe) (h : mheap) : Prop :=
  forall i, stack_pkt vs i + k_pkt k i + count_uses (retired_pkts h) i =
            if i <? next_pkt h then 1 else 0.

Definition arenas_balanced (vs : list mval) (k : list kframe) (h : mheap) : Prop :=
  forall gid, stack_arena vs gid + k_arena k gid + count_uses (retired_arenas h) gid =
              if gid <? length (arenas h) then 1 else 0.

Definition rings_balanced (vs : list mval) (k : list kframe) (h : mheap) : Prop :=
  forall rid, stack_ring_own vs rid + k_ring_own k rid + count_uses (retired_rings h) rid =
              if rid <? length (rings h) then 1 else 0.
