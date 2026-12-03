From Coq Require Import List Arith.PeanoNat Bool Lia.
From ResourceCore Require Export CoreSafety.
Import ListNotations.

(** R09 Representation Relation (C2):
    Correspondence between Core-Cap's logical Option types
    (TAbsent / TPresent / TOptional, values VNone / VSome) and Cappu SS2.6's
    explicit tag + untagged union representation:
      union OptionPayload<T> { none: void, some: T }
      class Option<T> { priv tag: u8, priv payload: OptionPayload<T>,
        invariant((self.tag == 0 && active(self.payload.none))
               || (self.tag == 1 && active(self.payload.some))) }

    All theorems are proved without axioms or Admitted and audited by coqchk. *)

(** * 1. Explicit Tag + Untagged Union Representation (SS2.5-SS2.6) *)

Inductive opt_member :=
| MNone
| MSome.

Definition tag_of_member (m : opt_member) : nat :=
  match m with
  | MNone => 0
  | MSome => 1
  end.

Inductive union_cell :=
| UUninit
| UActive (m : opt_member) (payload : mval).

Record tagged_opt := TaggedOpt {
  to_tag : nat;
  to_payload : union_cell
}.

(** Static candidate-member set tracked by the SS2.5-SS2.6 checker. *)
Inductive opt_candidates :=
| CandNone
| CandSome
| CandBoth.

Definition logical_opt_ty (c : opt_candidates) (a : cty) : cty :=
  match c with
  | CandNone => TAbsent
  | CandSome => TPresent a
  | CandBoth => TOptional a
  end.

(** Closed SS2.6 Option invariant for payload type [a]. *)
Definition opt_invariant (ga : g_store) (rho : valuation) (h : mheap)
                         (a : cty) (o : tagged_opt) : Prop :=
  (to_tag o = 0 /\ to_payload o = UActive MNone VUnit) \/
  (to_tag o = 1 /\ exists w, to_payload o = UActive MSome w /\
                             val_has_type ga rho h w a).

(** Candidate-refined typing judgment for explicit tagged-union Option. *)
Definition tagged_has_type (ga : g_store) (rho : valuation) (h : mheap)
                           (o : tagged_opt) (c : opt_candidates) (a : cty) : Prop :=
  match c with
  | CandNone =>
      to_tag o = 0 /\ to_payload o = UActive MNone VUnit
  | CandSome =>
      to_tag o = 1 /\ exists w, to_payload o = UActive MSome w /\
                                val_has_type ga rho h w a
  | CandBoth =>
      opt_invariant ga rho h a o
  end.

Lemma tagged_has_type_implies_invariant ga rho h o c a :
  tagged_has_type ga rho h o c a -> opt_invariant ga rho h a o.
Proof.
  unfold opt_invariant; destruct c; cbn; intro H; auto.
Qed.

(** * 2. Exact Representation Relation, Encoding, and Decoding *)

Inductive opt_rep : mval -> tagged_opt -> Prop :=
| RepNone : opt_rep VNone (TaggedOpt 0 (UActive MNone VUnit))
| RepSome w : opt_rep (VSome w) (TaggedOpt 1 (UActive MSome w)).

Definition encode_opt (v : mval) : option tagged_opt :=
  match v with
  | VNone => Some (TaggedOpt 0 (UActive MNone VUnit))
  | VSome w => Some (TaggedOpt 1 (UActive MSome w))
  | _ => None
  end.

Definition decode_opt (o : tagged_opt) : option mval :=
  match o with
  | TaggedOpt 0 (UActive MNone VUnit) => Some VNone
  | TaggedOpt 1 (UActive MSome w) => Some (VSome w)
  | _ => None
  end.

Lemma opt_rep_iff_encode v o :
  opt_rep v o <-> encode_opt v = Some o.
Proof.
  split.
  - intro H; inversion H; reflexivity.
  - destruct v; cbn; intro H; try discriminate;
      inversion H; subst; constructor.
Qed.

Lemma opt_rep_iff_decode v o :
  opt_rep v o <-> decode_opt o = Some v.
Proof.
  split.
  - intro H; inversion H; reflexivity.
  - destruct o as [t cell].
    destruct t as [| [| t']]; cbn; intro H; try discriminate.
    + destruct cell as [| m p]; try discriminate.
      destruct m, p; try discriminate.
      inversion H; subst; constructor.
    + destruct cell as [| m p]; try discriminate.
      destruct m; try discriminate.
      inversion H; subst; constructor.
Qed.

Lemma opt_rep_unique_r v o1 o2 :
  opt_rep v o1 -> opt_rep v o2 -> o1 = o2.
Proof.
  intros H1 H2.
  apply opt_rep_iff_encode in H1.
  apply opt_rep_iff_encode in H2.
  congruence.
Qed.

Lemma opt_rep_unique_l v1 v2 o :
  opt_rep v1 o -> opt_rep v2 o -> v1 = v2.
Proof.
  intros H1 H2.
  apply opt_rep_iff_decode in H1.
  apply opt_rep_iff_decode in H2.
  congruence.
Qed.

Theorem encode_decode_inv ga rho h v c a :
  val_has_type ga rho h v (logical_opt_ty c a) ->
  exists o, encode_opt v = Some o /\ decode_opt o = Some v /\ opt_rep v o.
Proof.
  destruct c; cbn; intro Hv.
  - subst. exists (TaggedOpt 0 (UActive MNone VUnit)).
    repeat split; constructor.
  - destruct Hv as [w [-> _]].
    exists (TaggedOpt 1 (UActive MSome w)).
    repeat split; constructor.
  - destruct Hv as [-> | [w [-> _]]].
    + exists (TaggedOpt 0 (UActive MNone VUnit)).
      repeat split; constructor.
    + exists (TaggedOpt 1 (UActive MSome w)).
      repeat split; constructor.
Qed.

Theorem decode_encode_inv ga rho h o c a :
  tagged_has_type ga rho h o c a ->
  exists v, decode_opt o = Some v /\ encode_opt v = Some o /\ opt_rep v o.
Proof.
  destruct o as [t cell].
  destruct c; unfold tagged_has_type, opt_invariant; cbn; intro Ho.
  - destruct Ho as [-> ->].
    exists VNone; repeat split; constructor.
  - destruct Ho as [-> [w [-> _]]].
    exists (VSome w); repeat split; constructor.
  - destruct Ho as [[-> ->] | [-> [w [-> _]]]].
    + exists VNone; repeat split; constructor.
    + exists (VSome w); repeat split; constructor.
Qed.

Theorem tagged_has_type_iff_logical ga rho h o c a :
  tagged_has_type ga rho h o c a <->
  exists v, opt_rep v o /\ val_has_type ga rho h v (logical_opt_ty c a).
Proof.
  destruct o as [t cell].
  destruct c; unfold tagged_has_type, opt_invariant; cbn; split; intro H.
  - destruct H as [-> ->].
    exists VNone; split; [constructor | reflexivity].
  - destruct H as [v [Hrep Hv]]. subst.
    inversion Hrep; subst; auto.
  - destruct H as [-> [w [-> Hw]]].
    exists (VSome w); split; [constructor | exists w; auto].
  - destruct H as [v [Hrep [w [-> Hw]]]].
    inversion Hrep; subst. split; [reflexivity | exists w; auto].
  - destruct H as [[-> ->] | [-> [w [-> Hw]]]].
    + exists VNone; split; [constructor | left; reflexivity].
    + exists (VSome w); split; [constructor | right; exists w; auto].
  - destruct H as [v [Hrep [-> | [w [-> Hw]]]]].
    + inversion Hrep; subst; left; auto.
    + inversion Hrep; subst; right; split; [reflexivity | exists w; auto].
Qed.

Theorem logical_has_type_iff_tagged ga rho h v c a :
  val_has_type ga rho h v (logical_opt_ty c a) <->
  exists o, opt_rep v o /\ tagged_has_type ga rho h o c a.
Proof.
  split; intro H.
  - destruct (encode_decode_inv ga rho h v c a H) as [o [_ [_ Hrep]]].
    exists o; split; [exact Hrep |].
    apply tagged_has_type_iff_logical.
    exists v; auto.
  - destruct H as [o [Hrep Ho]].
    apply tagged_has_type_iff_logical in Ho as [v' [Hrep' Hv']].
    assert (v = v') by (eapply opt_rep_unique_l; eauto).
    subst; exact Hv'.
Qed.

(** Negative / L38(1) counterexamples: ill-formed tag/member pairs, out-of-range
    tags, and uninitialized union storage never satisfy the closed invariant. *)

Lemma mismatched_tag_zero_some_rejected ga rho h a w :
  ~ opt_invariant ga rho h a (TaggedOpt 0 (UActive MSome w)).
Proof.
  unfold opt_invariant; cbn.
  intros [[_ H] | [H _]]; discriminate.
Qed.

Lemma mismatched_tag_one_none_rejected ga rho h a :
  ~ opt_invariant ga rho h a (TaggedOpt 1 (UActive MNone VUnit)).
Proof.
  unfold opt_invariant; cbn.
  intros [[H _] | [_ [w [H _]]]]; discriminate.
Qed.

Lemma out_of_range_tag_rejected ga rho h a t cell :
  2 <= t -> ~ opt_invariant ga rho h a (TaggedOpt t cell).
Proof.
  unfold opt_invariant; cbn.
  intros Hge [[Ht _] | [Ht _]]; lia.
Qed.

Lemma uninitialized_union_rejected ga rho h a t :
  ~ opt_invariant ga rho h a (TaggedOpt t UUninit).
Proof.
  unfold opt_invariant; cbn.
  intros [[_ H] | [_ [w [H _]]]]; discriminate.
Qed.

(** * 3. Static Predicate and Join-Lattice Equivalence *)

(** Concrete SS2.5/SS2.6 member-wise predicates for tagged-union Option.
    The [none: void] member is always droppable/copyable/region_storable/
    can_move/borrowable; the [some: T] member contributes T's predicate iff
    MSome is statically reachable. *)

Definition tagged_droppable (c : opt_candidates) (a : cty) : bool :=
  match c with
  | CandNone => true
  | CandSome | CandBoth => droppable a
  end.

Definition tagged_copyable (c : opt_candidates) (a : cty) : bool :=
  match c with
  | CandNone => true
  | CandSome | CandBoth => copyable a
  end.

Definition tagged_region_storable (c : opt_candidates) (a : cty) : bool :=
  match c with
  | CandNone => true
  | CandSome | CandBoth => region_storable a
  end.

Definition tagged_can_move (c : opt_candidates) (a : cty) : bool :=
  match c with
  | CandNone => true
  | CandSome | CandBoth => can_move a
  end.

Definition tagged_borrowable (c : opt_candidates) (a : cty) : bool :=
  match c with
  | CandNone => true
  | CandSome | CandBoth => borrowable a
  end.

Definition tagged_join (c1 : opt_candidates) (a1 : cty)
                       (c2 : opt_candidates) (a2 : cty)
  : option (opt_candidates * cty) :=
  match c1, c2 with
  | CandNone, CandNone => Some (CandNone, a1)
  | CandNone, CandSome | CandNone, CandBoth => Some (CandBoth, a2)
  | CandSome, CandNone | CandBoth, CandNone => Some (CandBoth, a1)
  | CandSome, CandSome => option_map (fun a => (CandSome, a)) (join_ty a1 a2)
  | CandSome, CandBoth | CandBoth, CandSome | CandBoth, CandBoth =>
      option_map (fun a => (CandBoth, a)) (join_ty a1 a2)
  end.

Definition tagged_resolve (step : nat) (sent : bool)
                          (c : opt_candidates) (a : cty)
  : opt_candidates * cty :=
  match c with
  | CandNone => (CandNone, a)
  | CandSome => (CandSome, resolve_ty step sent a)
  | CandBoth => (CandBoth, resolve_ty step sent a)
  end.

Theorem tagged_predicates_agree_with_logical c a :
  tagged_droppable c a = droppable (logical_opt_ty c a) /\
  tagged_copyable c a = copyable (logical_opt_ty c a) /\
  tagged_region_storable c a = region_storable (logical_opt_ty c a) /\
  tagged_can_move c a = can_move (logical_opt_ty c a) /\
  tagged_borrowable c a = borrowable (logical_opt_ty c a).
Proof.
  destruct c; repeat split; reflexivity.
Qed.

Theorem tagged_join_agrees_with_logical c1 a1 c2 a2 :
  option_map (fun p => logical_opt_ty (fst p) (snd p)) (tagged_join c1 a1 c2 a2) =
  join_ty (logical_opt_ty c1 a1) (logical_opt_ty c2 a2).
Proof.
  destruct c1, c2; cbn; try reflexivity;
    destruct (join_ty a1 a2); reflexivity.
Qed.

Theorem tagged_resolve_agrees_with_logical step sent c a :
  let '(c', a') := tagged_resolve step sent c a in
  logical_opt_ty c' a' = resolve_ty step sent (logical_opt_ty c a).
Proof.
  destruct c; reflexivity.
Qed.

(** * 4. Operational Simulation of Option Constructors, Queries, Match, and Cleanup *)

Definition tagged_none : tagged_opt :=
  TaggedOpt 0 (UActive MNone VUnit).

Definition tagged_some (w : mval) : tagged_opt :=
  TaggedOpt 1 (UActive MSome w).

Definition tagged_is_some (o : tagged_opt) : bool :=
  to_tag o =? 1.

Definition tagged_project_none (o : tagged_opt) : option mval :=
  match to_payload o with
  | UActive MNone v => Some v
  | _ => None
  end.

Definition tagged_project_some (o : tagged_opt) : option mval :=
  match to_payload o with
  | UActive MSome w => Some w
  | _ => None
  end.

(** Move out the active [some] payload, leaving the union storage uninitialized
    (SS2.5) until reconstructed. *)
Definition tagged_take_some (o : tagged_opt) : option (mval * tagged_opt) :=
  match to_payload o with
  | UActive MSome w => Some (w, TaggedOpt (to_tag o) UUninit)
  | _ => None
  end.

(** Tag-driven destructuring matching Cappu's C11/interpreter dispatch on
    [self.tag] and extracting the active union member. *)
Definition tagged_branch (s_some s_none : stmt) (k : list kframe)
                         (o : tagged_opt) (rest : list mval) (h : mheap) : mstate :=
  match to_tag o with
  | 0 =>
      match to_payload o with
      | UActive MNone VUnit => MRunning s_none k rest h
      | _ => MFault
      end
  | 1 =>
      match to_payload o with
      | UActive MSome w => MRunning s_some k (w :: rest) h
      | _ => MFault
      end
  | _ => MFault
  end.

(** Tag-driven cleanup check: only runs payload cleanup when [tag == 1] (SS2.6, L84/L87). *)
Definition tagged_cleanup_payload (o : tagged_opt) : option mval :=
  if to_tag o =? 1 then tagged_project_some o else None.

Theorem tagged_none_correct ga rho h a :
  tagged_has_type ga rho h tagged_none CandNone a /\
  opt_rep VNone tagged_none.
Proof.
  split; [cbn; auto | constructor].
Qed.

Theorem tagged_some_correct ga rho h a w :
  val_has_type ga rho h w a ->
  tagged_has_type ga rho h (tagged_some w) CandSome a /\
  opt_rep (VSome w) (tagged_some w).
Proof.
  intro Hw. split; [cbn; split; [reflexivity | exists w; auto] | constructor].
Qed.

Theorem tagged_widen_correct ga rho h o c a :
  tagged_has_type ga rho h o c a ->
  tagged_has_type ga rho h o CandBoth a.
Proof.
  apply tagged_has_type_implies_invariant.
Qed.

(** L38(2): Reading [self.tag] on a closed Option refines the candidate set and
    authorizes safe projection of the active union member. *)

Theorem tagged_tag_zero_refines_none ga rho h o a :
  opt_invariant ga rho h a o ->
  to_tag o = 0 ->
  tagged_has_type ga rho h o CandNone a /\
  tagged_project_none o = Some VUnit.
Proof.
  destruct o as [t cell]; unfold opt_invariant, tagged_has_type; cbn.
  intros [[_ ->] | [Ht _]] H0; subst.
  - split; [auto | reflexivity].
  - discriminate.
Qed.

Theorem tagged_tag_one_refines_some ga rho h o a :
  opt_invariant ga rho h a o ->
  to_tag o = 1 ->
  tagged_has_type ga rho h o CandSome a /\
  exists w, tagged_project_some o = Some w /\ val_has_type ga rho h w a.
Proof.
  destruct o as [t cell]; unfold opt_invariant, tagged_has_type; cbn.
  intros [[Ht _] | [_ [w [-> Hw]]]] H1; subst.
  - discriminate.
  - split; [split; [reflexivity | exists w; auto] | exists w; auto].
Qed.

Theorem tagged_is_some_spec ga rho h o a :
  opt_invariant ga rho h a o ->
  (tagged_is_some o = true <-> tagged_has_type ga rho h o CandSome a) /\
  (tagged_is_some o = false <-> tagged_has_type ga rho h o CandNone a).
Proof.
  unfold tagged_is_some, opt_invariant, tagged_has_type.
  destruct o as [t cell]; cbn.
  intros [[-> ->] | [-> [w [-> Hw]]]]; cbn.
  - repeat split; try intro H; try discriminate; try reflexivity.
    destruct H as [H _]; discriminate.
  - repeat split; try intro H; try discriminate; try reflexivity.
    + exists w; auto.
    + destruct H as [H _]; discriminate.
Qed.

Theorem tagged_take_some_leaves_uninit ga rho h o a :
  tagged_has_type ga rho h o CandSome a ->
  exists w o',
    tagged_take_some o = Some (w, o') /\
    val_has_type ga rho h w a /\
    ~ opt_invariant ga rho h a o'.
Proof.
  destruct o as [t cell]; cbn.
  intros [-> [w [-> Hw]]].
  exists w, (TaggedOpt 1 UUninit).
  split; [reflexivity | split; [exact Hw | apply uninitialized_union_rejected]].
Qed.

(** Exact operational simulation of Core-Cap's [SBranchOpt] by [tagged_branch]. *)
Theorem tagged_branch_simulates_sbranch_opt b s_some s_none k v o rest h :
  opt_rep v o ->
  tagged_branch s_some s_none k o rest h =
  madvance b (SBranchOpt s_some s_none) k (v :: rest) h.
Proof.
  intro Hrep; inversion Hrep; subst; reflexivity.
Qed.

Theorem tagged_branch_never_faults ga rho h s_some s_none k o c a rest :
  tagged_has_type ga rho h o c a ->
  tagged_branch s_some s_none k o rest h <> MFault.
Proof.
  intro Ho.
  apply tagged_has_type_iff_logical in Ho as [v [Hrep _]].
  rewrite (tagged_branch_simulates_sbranch_opt false s_some s_none k v o rest h Hrep).
  inversion Hrep; subst; cbn; discriminate.
Qed.

(** L84 / L87: Cleanup on a verified None value never touches the [some] payload. *)
Theorem tagged_none_skips_payload_cleanup ga rho h o a :
  tagged_has_type ga rho h o CandNone a ->
  tagged_cleanup_payload o = None.
Proof.
  unfold tagged_cleanup_payload.
  destruct o as [t cell]; cbn.
  intros [-> _]; reflexivity.
Qed.

Theorem tagged_some_cleans_active_payload ga rho h o a :
  tagged_has_type ga rho h o CandSome a ->
  exists w, tagged_cleanup_payload o = Some w /\ val_has_type ga rho h w a.
Proof.
  unfold tagged_cleanup_payload.
  destruct o as [t cell]; cbn.
  intros [-> [w [-> Hw]]]; cbn.
  exists w; auto.
Qed.

(** * 5. Exact Six-Way Resource Conservation Equivalence *)

Definition cell_measure (f : mval -> nat -> nat) (cell : union_cell) (id : nat) : nat :=
  match cell with
  | UUninit => 0
  | UActive MNone _ => 0
  | UActive MSome w => f w id
  end.

Definition tagged_pkt (o : tagged_opt) (i : nat) : nat :=
  cell_measure val_pkt (to_payload o) i.

Definition tagged_ring_out (o : tagged_opt) (rid : nat) : nat :=
  cell_measure val_ring_out (to_payload o) rid.

Definition tagged_arena (o : tagged_opt) (gid : nat) : nat :=
  cell_measure val_arena (to_payload o) gid.

Definition tagged_ring_own (o : tagged_opt) (rid : nat) : nat :=
  cell_measure val_ring_own (to_payload o) rid.

Definition tagged_cap (o : tagged_opt) (gid : nat) : nat :=
  cell_measure val_cap (to_payload o) gid.

Definition tagged_locked (o : tagged_opt) (gid : nat) : nat :=
  cell_measure val_locked (to_payload o) gid.

Theorem opt_rep_preserves_all_resources v o :
  opt_rep v o ->
  (forall i, tagged_pkt o i = val_pkt v i) /\
  (forall r, tagged_ring_out o r = val_ring_out v r) /\
  (forall g, tagged_arena o g = val_arena v g) /\
  (forall r, tagged_ring_own o r = val_ring_own v r) /\
  (forall g, tagged_cap o g = val_cap v g) /\
  (forall g, tagged_locked o g = val_locked v g).
Proof.
  intro Hrep; inversion Hrep; subst; repeat split; intro; reflexivity.
Qed.

Corollary tagged_droppable_zero_obligations ga rho h o c a :
  tagged_has_type ga rho h o c a ->
  tagged_droppable c a = true ->
  (forall i, tagged_pkt o i = 0) /\
  (forall r, tagged_ring_out o r = 0) /\
  (forall g, tagged_arena o g = 0) /\
  (forall r, tagged_ring_own o r = 0) /\
  (forall g, tagged_cap o g = 0) /\
  (forall g, tagged_locked o g = 0).
Proof.
  intros Ho Hdrop.
  apply tagged_has_type_iff_logical in Ho as [v [Hrep Hv]].
  destruct (tagged_predicates_agree_with_logical c a) as [Hd _].
  rewrite Hd in Hdrop.
  destruct (droppable_zero ga rho h v (logical_opt_ty c a) Hv Hdrop)
    as (Hp & Hro & Ha & Hrn & Hc & Hl).
  destruct (opt_rep_preserves_all_resources v o Hrep)
    as (Ep & Ero & Ea & Ern & Ec & El).
  repeat split; intro x;
    [rewrite Ep | rewrite Ero | rewrite Ea | rewrite Ern | rewrite Ec | rewrite El];
    auto.
Qed.

(** * 6. Explicit Memory Layout Model (SS2.5-SS2.6 / L40) *)

Record mem_layout := MemLayout {
  ml_size : nat;
  ml_align : nat
}.

Definition align_up (offset align : nat) : nat :=
  match align with
  | 0 => offset
  | S _ =>
      let rem := offset mod align in
      if rem =? 0 then offset else offset + (align - rem)
  end.

Definition layout_void : mem_layout := MemLayout 0 1.
Definition layout_u8 : mem_layout := MemLayout 1 1.

Definition union2_layout (m0 m1 : mem_layout) : mem_layout :=
  let a := Nat.max (ml_align m0) (ml_align m1) in
  let s := Nat.max (ml_size m0) (ml_size m1) in
  MemLayout (align_up s a) a.

Record field2_layout := Field2Layout {
  f0_offset : nat;
  f1_offset : nat;
  total_layout : mem_layout
}.

Definition struct2_layout (f0 f1 : mem_layout) : field2_layout :=
  let ofs1 := align_up (ml_size f0) (ml_align f1) in
  let a := Nat.max (ml_align f0) (ml_align f1) in
  let total := align_up (ofs1 + ml_size f1) a in
  Field2Layout 0 ofs1 (MemLayout total a).

Definition option_layout (payload : mem_layout) : field2_layout :=
  struct2_layout layout_u8 (union2_layout layout_void payload).

Lemma align_up_ge offset align :
  offset <= align_up offset align.
Proof.
  unfold align_up. destruct align as [| a']; [lia |].
  destruct (offset mod S a' =? 0); lia.
Qed.

Lemma align_up_aligned offset align :
  0 < align ->
  align_up offset align mod align = 0.
Proof.
  intro Hpos. unfold align_up.
  destruct align as [| a']; [lia |].
  set (a := S a') in *.
  destruct (Nat.eqb_spec (offset mod a) 0) as [H0 | Hnz].
  - exact H0.
  - assert (Hlt : offset mod a < a) by (apply Nat.mod_upper_bound; lia).
    assert (Heq : offset + (a - offset mod a) = (offset / a + 1) * a).
    { pose proof (Nat.div_mod offset a ltac:(lia)) as Hdm. lia. }
    rewrite Heq. apply Nat.Div0.mod_mul.
Qed.

Theorem option_layout_invariants payload :
  0 < ml_align payload ->
  let lo := option_layout payload in
  f0_offset lo = 0 /\
  f1_offset lo mod ml_align payload = 0 /\
  ml_size layout_u8 <= f1_offset lo /\
  ml_align (total_layout lo) = ml_align payload /\
  ml_size (total_layout lo) mod ml_align (total_layout lo) = 0.
Proof.
  destruct payload as [sz al]; cbn [ml_align]; intro Hpos.
  destruct al as [| a']; [lia |].
  unfold option_layout, struct2_layout, union2_layout, layout_u8, layout_void.
  cbn [f0_offset f1_offset total_layout ml_size ml_align Nat.max].
  repeat split.
  - apply align_up_aligned; lia.
  - apply align_up_ge.
  - apply align_up_aligned; lia.
Qed.

(** L40 concrete ABI checks:
    - union Word { integer: u32, bytes: [u8; 4] }: size 4, align 4.
    - Option<u32>: tag at offset 0, payload at offset 4, total size 8, align 4. *)

Example l40_word_union_layout :
  union2_layout (MemLayout 4 4) (MemLayout 4 1) = MemLayout 4 4.
Proof. reflexivity. Qed.

Example l40_option_u32_layout :
  option_layout (MemLayout 4 4) = Field2Layout 0 4 (MemLayout 8 4).
Proof. reflexivity. Qed.

Print Assumptions encode_decode_inv.
Print Assumptions decode_encode_inv.
Print Assumptions tagged_has_type_iff_logical.
Print Assumptions logical_has_type_iff_tagged.
Print Assumptions tagged_predicates_agree_with_logical.
Print Assumptions tagged_join_agrees_with_logical.
Print Assumptions tagged_branch_simulates_sbranch_opt.
Print Assumptions opt_rep_preserves_all_resources.
Print Assumptions tagged_droppable_zero_obligations.
Print Assumptions option_layout_invariants.
