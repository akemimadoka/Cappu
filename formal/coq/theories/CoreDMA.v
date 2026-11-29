From Coq Require Import List Arith.PeanoNat Bool Lia.
From ResourceCore Require Export CoreSafety.
Import ListNotations.

(** The CPU machine is the software ownership projection. This refinement
    adds asynchronous device ownership and gates actual ring retirement. *)
Record dma_state := DmaState {
  dma_cpu : mstate;
  dma_inflight : nat -> nat
}.

Inductive dma_input :=
| CpuStep (choice : bool)
| DeviceComplete (ring : nat).

Definition state_heap (st : mstate) : option mheap :=
  match st with
  | MRunning _ _ _ h | MReturned _ h => Some h
  | _ => None
  end.

Definition set_inflight (pending : nat -> nat) (rid count : nat) : nat -> nat :=
  fun r => if r =? rid then count else pending r.

Definition submitted_ring (b : bool) (st : mstate) : option nat :=
  if b then
    match st with
    | MRunning (SOp OpTrySubmit) _ (VPkt _ rid true true :: VRing rrid true :: _) _
    | MRunning (SRetry (S _) _ _) _ (VPkt _ rid true true :: VRing rrid true :: _) _ =>
        if rid =? rrid then Some rid else None
    | _ => None
    end
  else None.

Definition retirement_allowed (pending : nat -> nat) (before after : mstate) : bool :=
  match state_heap before, state_heap after with
  | Some h, Some h' =>
      let old := retired_rings h in
      let new := retired_rings h' in
      if list_eq_dec Nat.eq_dec new old then true
      else match new with
           | rid :: rest =>
               if list_eq_dec Nat.eq_dec rest old then pending rid =? 0 else false
           | [] => false
           end
  | _, _ => true
  end.

Definition dma_busy (st : mstate) : mstate :=
  match st with
  | MRunning (SRingTryDestroy _ busy) k vs h => MRunning busy k vs h
  | _ => st
  end.

Definition dma_advance (input : dma_input) (st : dma_state) : dma_state :=
  match input with
  | DeviceComplete rid =>
      DmaState (dma_cpu st)
        (set_inflight (dma_inflight st) rid (Nat.pred (dma_inflight st rid)))
  | CpuStep b =>
      let before := dma_cpu st in
      match before with
      | MRunning s k vs h =>
          let next := madvance b s k vs h in
          if retirement_allowed (dma_inflight st) before next then
            let pending :=
              match submitted_ring b before with
              | Some rid =>
                  set_inflight (dma_inflight st) rid (S (dma_inflight st rid))
              | None => dma_inflight st
              end in
            DmaState next pending
          else DmaState (dma_busy before) (dma_inflight st)
      | _ => st
      end
  end.

Definition dma_initial (p : prog) : dma_state :=
  DmaState (minitial p) (fun _ => 0).

Inductive dma_reaches (start : dma_state) : dma_state -> Prop :=
| DmaHere : dma_reaches start start
| DmaMore st input :
    dma_reaches start st ->
    dma_reaches start (dma_advance input st).

Lemma core_busy_safe ret good busy k vs h :
  safe_mstate ret (MRunning (SRingTryDestroy good busy) k vs h) ->
  safe_mstate ret (MRunning busy k vs h).
Proof.
  intros (ga & rho & ar & e & g & e' & out & W & TS & M & HK & HW).
  inversion TS; subst.
  assert (WS1 : forallb (wf_ty e) (TRingSpent :: rest) = true).
  { cbn [forallb wf_ty] in W. apply andb_true_iff in W as [_ WR].
    cbn [forallb wf_ty]; exact WR. }
  destruct (typed_stmt_wf _ _ _ _ _ _ _ H1 WS1) as (_ & F1 & _).
  destruct (typed_stmt_wf _ _ _ _ _ _ _ H4 W) as (_ & F2 & _).
  exists ga, rho, ar, e, (TRing r :: rest), e2, o2.
  split; [exact W |]. split; [exact H4 |].
  split; [exact M |]. split; [|exact HW].
  eapply (typed_k_join_right ret ga rho h e ar e1 e2 o1 o2 out k);
    [congruence | exact H7 | exact HK].
Qed.

Lemma dma_busy_safe ret st :
  safe_mstate ret st -> safe_mstate ret (dma_busy st).
Proof.
  intros SAFE. destruct st as [s k vs h| | |]; try exact SAFE.
  destruct s; try exact SAFE. eapply core_busy_safe; exact SAFE.
Qed.

Theorem dma_preservation ret input st :
  safe_mstate ret (dma_cpu st) ->
  safe_mstate ret (dma_cpu (dma_advance input st)).
Proof.
  destruct st as [cpu pending], input; cbn [dma_advance dma_cpu dma_inflight]; intros SAFE; auto.
  destruct cpu as [s k vs h| | |]; cbn [dma_cpu dma_inflight]; auto.
  destruct (retirement_allowed pending (MRunning s k vs h) (madvance choice s k vs h)).
  - destruct (submitted_ring choice (MRunning s k vs h)); cbn [dma_cpu];
      (eapply core_preservation; [exact SAFE | constructor]).
  - cbn [dma_cpu]. now apply dma_busy_safe.
Qed.

Theorem dma_checked_reachable p st :
  check_prog p = true ->
  dma_reaches (dma_initial p) st ->
  safe_mstate (ret_ty p) (dma_cpu st).
Proof.
  intros CP R. induction R.
  - apply (core_checked_reachable p _ CP), MHere.
  - now apply dma_preservation.
Qed.

Corollary dma_no_fault p st :
  check_prog p = true ->
  dma_reaches (dma_initial p) st ->
  dma_cpu st <> MFault.
Proof.
  intros CP R E. pose proof (dma_checked_reachable p st CP R) as H.
  rewrite E in H. exact H.
Qed.

Definition retires_quiet (pending : nat -> nat) (before after : mstate) : Prop :=
  forall h h' rid,
    state_heap before = Some h ->
    state_heap after = Some h' ->
    In rid (retired_rings h') ->
    ~ In rid (retired_rings h) ->
    pending rid = 0.

Lemma retirement_allowed_sound pending before after :
  retirement_allowed pending before after = true ->
  retires_quiet pending before after.
Proof.
  unfold retirement_allowed, retires_quiet.
  destruct (state_heap before) as [h|] eqn:HB;
    destruct (state_heap after) as [h'|] eqn:HA;
    intros OK h0 h1 rid B A IN NOT; try discriminate.
  injection B as B; injection A as A. subst h0 h1.
  destruct (list_eq_dec Nat.eq_dec (retired_rings h') (retired_rings h)) as [E|NE].
  - rewrite E in IN. contradiction.
  - destruct (retired_rings h') as [|r rest]; try discriminate.
    destruct (list_eq_dec Nat.eq_dec rest (retired_rings h)) as [E|NE2]; try discriminate.
    cbn in IN. destruct IN as [<-|IN].
    + now apply Nat.eqb_eq.
    + rewrite E in IN. contradiction.
Qed.

Lemma same_heap_quiet pending before after :
  state_heap before = state_heap after -> retires_quiet pending before after.
Proof.
  unfold retires_quiet. intros E h h' rid HB HA IN NOT.
  rewrite HB, HA in E. inversion E; subst. contradiction.
Qed.

Lemma dma_busy_heap st : state_heap (dma_busy st) = state_heap st.
Proof.
  destruct st as [s k vs h| | |]; cbn; auto.
  destruct s; reflexivity.
Qed.

(** Every actual CPU ring retirement, including after arbitrarily interleaved
    completions, requires the device count to be zero BEFORE the step. *)
Theorem dma_retirement_quiescent input st :
  retires_quiet (dma_inflight st) (dma_cpu st)
    (dma_cpu (dma_advance input st)).
Proof.
  destruct st as [cpu pending], input; cbn [dma_advance dma_cpu dma_inflight].
  - destruct cpu as [s k vs h| | |]; cbn [dma_cpu];
      try (apply same_heap_quiet; reflexivity).
    destruct (retirement_allowed pending (MRunning s k vs h) (madvance choice s k vs h)) eqn:E.
    + destruct (submitted_ring choice (MRunning s k vs h)); cbn [dma_cpu];
        now apply retirement_allowed_sound.
    + cbn [dma_cpu]. apply same_heap_quiet. symmetry. apply dma_busy_heap.
  - cbn [dma_cpu]. apply same_heap_quiet; reflexivity.
Qed.

Theorem dma_completion_consumes_one st rid :
  dma_inflight (dma_advance (DeviceComplete rid) st) rid =
  Nat.pred (dma_inflight st rid).
Proof.
  destruct st as [cpu pending].
  change (set_inflight pending rid (Nat.pred (pending rid)) rid = Nat.pred (pending rid)).
  unfold set_inflight. now rewrite Nat.eqb_refl.
Qed.

Theorem dma_submit_adds_one b s k vs h pending rid :
  submitted_ring b (MRunning s k vs h) = Some rid ->
  retirement_allowed pending (MRunning s k vs h) (madvance b s k vs h) = true ->
  dma_inflight (dma_advance (CpuStep b) (DmaState (MRunning s k vs h) pending)) rid =
  S (pending rid).
Proof.
  intros SUB OK. cbn [dma_advance dma_cpu dma_inflight].
  rewrite OK, SUB. change (set_inflight pending rid (S (pending rid)) rid = S (pending rid)).
  unfold set_inflight. now rewrite Nat.eqb_refl.
Qed.

Fixpoint dma_drive (inputs : list dma_input) (st : dma_state) : dma_state :=
  match inputs with
  | [] => st
  | input :: rest => dma_drive rest (dma_advance input st)
  end.

Lemma dma_drive_reachable inputs st : dma_reaches st (dma_drive inputs st).
Proof.
  assert (EXT : forall xs start cur, dma_reaches start cur ->
            dma_reaches start (dma_drive xs cur)).
  { induction xs; cbn; intros; auto. apply IHxs. now constructor. }
  apply EXT, DmaHere.
Qed.

Print Assumptions dma_checked_reachable.
Print Assumptions dma_no_fault.
Print Assumptions dma_retirement_quiescent.
Print Assumptions dma_submit_adds_one.

Corollary dma_resource_conservation p st s k vs h :
  check_prog p = true ->
  dma_reaches (dma_initial p) st ->
  dma_cpu st = MRunning s k vs h ->
  pkts_balanced vs k h /\ arenas_balanced vs k h /\ rings_balanced vs k h.
Proof.
  intros CP R E. pose proof (dma_checked_reachable p st CP R) as SAFE.
  rewrite E in SAFE.
  destruct SAFE as (? & ? & ? & ? & ? & ? & ? & _ & _ & _ & _ & HW).
  split; [exact (hwf_pkts _ _ _ _ _ _ HW) |].
  split; [exact (hwf_arenas _ _ _ _ _ _ HW) | exact (hwf_rings _ _ _ _ _ _ HW)].
Qed.

Corollary dma_return_accounting p st v h :
  check_prog p = true ->
  dma_reaches (dma_initial p) st ->
  dma_cpu st = MReturned v h ->
  (exists ga rho, val_has_type ga rho h v (ret_ty p)) /\
  pkts_balanced [v] [] h /\ arenas_balanced [v] [] h /\ rings_balanced [v] [] h.
Proof.
  intros CP R E. pose proof (dma_checked_reachable p st CP R) as SAFE.
  rewrite E in SAFE. destruct SAFE as (ga & rho & HV & HP & HA & HR).
  split; [exists ga, rho; exact HV | auto].
Qed.

Theorem dma_destroy_requires_both_zero b good busy k rest h pending rid out h' :
  nth_error (rings h) rid = Some (RingEntry true out) ->
  state_heap (dma_cpu (dma_advance (CpuStep b)
    (DmaState (MRunning (SRingTryDestroy good busy) k (VRing rid true :: rest) h) pending))) =
    Some h' ->
  In rid (retired_rings h') ->
  ~ In rid (retired_rings h) ->
  out = 0 /\ pending rid = 0.
Proof.
  intros R HA IN NOT.
  assert (HW : pending rid = 0).
  { pose proof (dma_retirement_quiescent (CpuStep b)
      (DmaState (MRunning (SRingTryDestroy good busy) k (VRing rid true :: rest) h) pending)) as Q.
    exact (Q h h' rid eq_refl HA IN NOT). }
  split; [|exact HW].
  destruct out as [|out]; [reflexivity|].
  cbn [dma_advance dma_cpu dma_inflight madvance] in HA.
  rewrite R in HA.
  cbn [retirement_allowed state_heap] in HA.
  destruct (list_eq_dec Nat.eq_dec (retired_rings h) (retired_rings h));
    [|contradiction].
  cbn [dma_cpu state_heap] in HA. inversion HA; subst h'. contradiction.
Qed.

Print Assumptions dma_resource_conservation.
Print Assumptions dma_return_accounting.
Print Assumptions dma_destroy_requires_both_zero.
