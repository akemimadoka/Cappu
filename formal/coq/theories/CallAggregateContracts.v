From Coq Require Import List Bool Arith.PeanoNat Lia Sorting.Permutation.
From ResourceCore Require Export CallContracts.
Import ListNotations ResourceCore.CallContracts.CallContracts.

(** R06 Extension (C1): Aggregate and Optional Ownership Summary Routing.
    Extends CallContracts from single direct owned resource parameters to
    multi-leaf aggregate structs and optional (Option<T>) resource payloads:
      - Flattened resource leaf slots carrying class, capability list, and
        optionality flag.
      - Explicit per-leaf routing edges (return.field <- param.field / Some)
        and per-leaf capability consumptions.
      - Decidable checker [check_agg_signature] proved equivalent to
        [valid_agg_signature] (no linear duplication, exact per-leaf capability
        partition, optionality monotonicity, unique output population).
      - Per-leaf and whole-signature multiset conservation theorems
        ([agg_leaf_conservation], [agg_contract_conservation]).

    All theorems are proved without axioms or Admitted and audited by coqchk. *)

Module CallAggregateContracts.

Record leaf_slot := LeafSlot {
  ls_class : nat;
  ls_caps : list nat;
  ls_optional : bool
}.

Record agg_signature := AggSignature {
  as_inputs : list leaf_slot;
  as_outputs : list leaf_slot;
  as_routes : list (nat * nat);
  as_consumed : list (nat * list nat)
}.

Definition routed_outputs_of (routes : list (nat * nat)) (in_idx : nat) : list nat :=
  map snd (filter (fun p => fst p =? in_idx) routes).

Definition routed_inputs_of (routes : list (nat * nat)) (out_idx : nat) : list nat :=
  map fst (filter (fun p => snd p =? out_idx) routes).

Definition consumed_caps_of (cons : list (nat * list nat)) (in_idx : nat) : list nat :=
  flat_map snd (filter (fun p => fst p =? in_idx) cons).

Definition leaf_caps_at (slots : list leaf_slot) (idx : nat) : list nat :=
  match nth_error slots idx with
  | Some slot => ls_caps slot
  | None => []
  end.

Definition routed_caps_of (s : agg_signature) (in_idx : nat) : list nat :=
  flat_map (leaf_caps_at (as_outputs s)) (routed_outputs_of (as_routes s) in_idx).

Definition route_edge_ok (s : agg_signature) (edge : nat * nat) : bool :=
  let '(i, o) := edge in
  match nth_error (as_inputs s) i, nth_error (as_outputs s) o with
  | Some in_l, Some out_l =>
      (ls_class in_l =? ls_class out_l) &&
      implb (ls_optional in_l) (ls_optional out_l)
  | _, _ => false
  end.

Definition input_leaf_ok (s : agg_signature) (i : nat) : bool :=
  match nth_error (as_inputs s) i with
  | Some in_l =>
      distinct (ls_caps in_l) &&
      (length (routed_outputs_of (as_routes s) i) <=? 1) &&
      same_bag (ls_caps in_l) (routed_caps_of s i ++ consumed_caps_of (as_consumed s) i)
  | None => false
  end.

Definition output_leaf_ok (s : agg_signature) (o : nat) : bool :=
  match nth_error (as_outputs s) o with
  | Some out_l =>
      distinct (ls_caps out_l) &&
      (length (routed_inputs_of (as_routes s) o) =? 1)
  | None => false
  end.

Definition check_agg_signature (s : agg_signature) : bool :=
  forallb (route_edge_ok s) (as_routes s) &&
  forallb (fun c => fst c <? length (as_inputs s)) (as_consumed s) &&
  forallb (input_leaf_ok s) (seq 0 (length (as_inputs s))) &&
  forallb (output_leaf_ok s) (seq 0 (length (as_outputs s))).

Definition valid_agg_signature (s : agg_signature) : Prop :=
  (forall i o, In (i, o) (as_routes s) ->
     exists in_l out_l,
       nth_error (as_inputs s) i = Some in_l /\
       nth_error (as_outputs s) o = Some out_l /\
       ls_class in_l = ls_class out_l /\
       (ls_optional in_l = true -> ls_optional out_l = true)) /\
  (forall i caps, In (i, caps) (as_consumed s) -> i < length (as_inputs s)) /\
  (forall i in_l, nth_error (as_inputs s) i = Some in_l ->
     NoDup (ls_caps in_l) /\
     length (routed_outputs_of (as_routes s) i) <= 1 /\
     Permutation (ls_caps in_l) (routed_caps_of s i ++ consumed_caps_of (as_consumed s) i)) /\
  (forall o out_l, nth_error (as_outputs s) o = Some out_l ->
     NoDup (ls_caps out_l) /\
     length (routed_inputs_of (as_routes s) o) = 1).

Lemma implb_true_iff a b : implb a b = true <-> (a = true -> b = true).
Proof.
  destruct a, b; cbn; split; intro H; try reflexivity; try discriminate; auto.
Qed.

Theorem check_agg_signature_spec s :
  check_agg_signature s = true <-> valid_agg_signature s.
Proof.
  unfold check_agg_signature, valid_agg_signature.
  rewrite !andb_true_iff, !forallb_forall.
  split.
  - intros (((Hroutes & Hcons) & Hins) & Houts).
    split; [| split; [| split]].
    + intros i o Hin.
      specialize (Hroutes (i, o) Hin).
      unfold route_edge_ok in Hroutes.
      destruct (nth_error (as_inputs s) i) as [in_l |] eqn:Hi; [| discriminate].
      destruct (nth_error (as_outputs s) o) as [out_l |] eqn:Ho; [| discriminate].
      apply andb_true_iff in Hroutes as [Hcls Hopt].
      apply Nat.eqb_eq in Hcls; rewrite implb_true_iff in Hopt.
      exists in_l, out_l; repeat split; auto.
    + intros i caps Hin.
      specialize (Hcons (i, caps) Hin).
      apply Nat.ltb_lt; exact Hcons.
    + intros i in_l Hi.
      assert (Hlt : i < length (as_inputs s)) by (apply nth_error_Some; congruence).
      assert (Hseq : In i (seq 0 (length (as_inputs s)))) by (apply in_seq; lia).
      specialize (Hins i Hseq).
      unfold input_leaf_ok in Hins. rewrite Hi in Hins.
      rewrite !andb_true_iff, distinct_spec, Nat.leb_le, same_bag_spec in Hins.
      tauto.
    + intros o out_l Ho.
      assert (Hlt : o < length (as_outputs s)) by (apply nth_error_Some; congruence).
      assert (Hseq : In o (seq 0 (length (as_outputs s)))) by (apply in_seq; lia).
      specialize (Houts o Hseq).
      unfold output_leaf_ok in Houts. rewrite Ho in Houts.
      rewrite !andb_true_iff, distinct_spec, Nat.eqb_eq in Houts.
      tauto.
  - intros (Hroutes & Hcons & Hins & Houts).
    split; [split; [split |] |].
    + intros [i o] Hin.
      destruct (Hroutes i o Hin) as [in_l [out_l [Hi [Ho [Hcls Hopt]]]]].
      unfold route_edge_ok. rewrite Hi, Ho.
      apply andb_true_iff; split; [apply Nat.eqb_eq; exact Hcls | apply implb_true_iff; exact Hopt].
    + intros [i caps] Hin. cbn.
      apply Nat.ltb_lt. exact (Hcons i caps Hin).
    + intros i Hseq. apply in_seq in Hseq.
      assert (Hsome : nth_error (as_inputs s) i <> None) by (apply nth_error_Some; lia).
      destruct (nth_error (as_inputs s) i) as [in_l |] eqn:Hi; [| contradiction].
      unfold input_leaf_ok. rewrite Hi.
      destruct (Hins i in_l Hi) as [Hnd [Hlen Hperm]].
      rewrite !andb_true_iff, distinct_spec, Nat.leb_le, same_bag_spec; auto.
    + intros o Hseq. apply in_seq in Hseq.
      assert (Hsome : nth_error (as_outputs s) o <> None) by (apply nth_error_Some; lia).
      destruct (nth_error (as_outputs s) o) as [out_l |] eqn:Ho; [| contradiction].
      unfold output_leaf_ok. rewrite Ho.
      destruct (Houts o out_l Ho) as [Hnd Hlen].
      rewrite !andb_true_iff, distinct_spec, Nat.eqb_eq; auto.
Qed.

(** * Runtime Leaf Values and Multiset Conservation *)

Definition opt_footprint (ov : option owned) : list atom :=
  match ov with
  | None => []
  | Some v => footprint v
  end.

Definition agg_footprint (vs : list (option owned)) : list atom :=
  flat_map opt_footprint vs.

Definition leaf_accepts (slot : leaf_slot) (ov : option owned) : Prop :=
  match ov with
  | None => ls_optional slot = true
  | Some v => object_class v = ls_class slot /\ active_caps v = ls_caps slot
  end.

(** Per-leaf fulfillment of an aggregate/optional summary for input leaf [i]. *)
Definition leaf_honors (s : agg_signature) (i : nat)
                       (in_v : option owned) (out_v : option owned)
                       (spent : list atom) : Prop :=
  match in_v with
  | None => out_v = None /\ spent = []
  | Some v =>
      (match routed_outputs_of (as_routes s) i with
       | [] => out_v = None
       | [o] =>
           exists out_l,
             nth_error (as_outputs s) o = Some out_l /\
             out_v = Some (Owned (object_id v) (ls_class out_l) (ls_caps out_l))
       | _ => False
       end) /\
      Permutation spent (tokens (object_id v) (consumed_caps_of (as_consumed s) i))
  end.

Theorem agg_leaf_conservation s i in_l in_v out_v spent :
  valid_agg_signature s ->
  nth_error (as_inputs s) i = Some in_l ->
  leaf_accepts in_l in_v ->
  leaf_honors s i in_v out_v spent ->
  Permutation (opt_footprint in_v) (opt_footprint out_v ++ spent).
Proof.
  intros (_ & _ & Hins & _) Hi Hacc Hhon.
  destruct (Hins i in_l Hi) as [_ [Hlen Hperm]].
  destruct in_v as [v |].
  - destruct Hacc as [_ Hcaps].
    destruct Hhon as [Hout Hspent].
    unfold opt_footprint, footprint. rewrite Hcaps.
    pose proof (Permutation_map (fun cap => (object_id v, cap)) Hperm) as Hmap.
    unfold routed_caps_of in Hmap.
    destruct (routed_outputs_of (as_routes s) i) as [| o [| o2 os]] eqn:Hro.
    + subst out_v. cbn in Hmap |- *.
      eapply Permutation_trans; [exact Hmap | apply Permutation_sym; exact Hspent].
    + destruct Hout as [out_l [Ho ->]].
      cbn in Hmap |- *.
      unfold leaf_caps_at in Hmap. rewrite Ho, app_nil_r, map_app in Hmap.
      eapply Permutation_trans; [exact Hmap |].
      apply Permutation_app_head, Permutation_sym, Hspent.
    + cbn in Hlen; lia.
  - destruct Hhon as [-> ->]; constructor.
Qed.

(** Whole-signature conservation across an arbitrary list of input leaves. *)
Theorem agg_contract_conservation s :
  forall indices in_vals out_vals spent_lists,
    valid_agg_signature s ->
    length indices = length in_vals ->
    length in_vals = length out_vals ->
    length out_vals = length spent_lists ->
    (forall k i in_v out_v sp,
       nth_error indices k = Some i ->
       nth_error in_vals k = Some in_v ->
       nth_error out_vals k = Some out_v ->
       nth_error spent_lists k = Some sp ->
       exists in_l,
         nth_error (as_inputs s) i = Some in_l /\
         leaf_accepts in_l in_v /\
         leaf_honors s i in_v out_v sp) ->
    Permutation (agg_footprint in_vals)
                (agg_footprint out_vals ++ flat_map (fun x => x) spent_lists).
Proof.
  induction indices as [| idx idxs IH]; intros in_vals out_vals spent_lists Hval H1 H2 H3 Hall;
    destruct in_vals as [| iv ivs], out_vals as [| ov ovs], spent_lists as [| sp sps];
    cbn in H1, H2, H3; try discriminate.
  - constructor.
  - destruct (Hall 0 idx iv ov sp eq_refl eq_refl eq_refl eq_refl)
      as [in_l [Hi [Hacc Hhon]]].
    pose proof (agg_leaf_conservation s idx in_l iv ov sp Hval Hi Hacc Hhon) as Hhead.
    assert (Htail : Permutation (agg_footprint ivs)
                                (agg_footprint ovs ++ flat_map (fun x => x) sps)).
    { apply IH; try lia; auto.
      intros k i' iv' ov' sp' Hk1 Hk2 Hk3 Hk4.
      exact (Hall (S k) i' iv' ov' sp' Hk1 Hk2 Hk3 Hk4). }
    unfold agg_footprint in *; cbn.
    eapply Permutation_trans; [apply Permutation_app; [exact Hhead | exact Htail] |].
    rewrite !app_assoc.
    apply Permutation_app_tail.
    rewrite <- !app_assoc.
    apply Permutation_app_head.
    apply Permutation_app_comm.
Qed.

(** * Computable Regressions Matching owned_aggregates.cappu and Negative Counterexamples *)

(** combine(first: Ticket +Live, second: Ticket +Live) -> Pair { left, right } *)
Definition sig_combine : agg_signature :=
  AggSignature
    [LeafSlot 0 [0] false; LeafSlot 0 [0] false]
    [LeafSlot 0 [0] false; LeafSlot 0 [0] false]
    [(0, 0); (1, 1)]
    [].

(** keep_right(pair: Pair) -> Ticket +Live { consume pair.left ~Live; return <- pair.right; } *)
Definition sig_keep_right : agg_signature :=
  AggSignature
    [LeafSlot 0 [0] false; LeafSlot 0 [0] false]
    [LeafSlot 0 [0] false]
    [(1, 0)]
    [(0, [0])].

(** clean(pending: Option<Ticket +Live>) { consume pending.Some ~Live; } *)
Definition sig_clean_optional : agg_signature :=
  AggSignature
    [LeafSlot 0 [0] true]
    []
    []
    [(0, [0])].

(** discard_and_forward(old: Ticket ~Live, kept: Ticket +Live) -> Option<Ticket +Live> *)
Definition sig_discard_and_forward : agg_signature :=
  AggSignature
    [LeafSlot 0 [0] false; LeafSlot 0 [0] false]
    [LeafSlot 0 [0] true]
    [(1, 0)]
    [(0, [0])].

(** Negative: duplicate route return.left <- first; return.right <- first *)
Definition sig_bad_dup_route : agg_signature :=
  AggSignature
    [LeafSlot 0 [0] false]
    [LeafSlot 0 [0] false; LeafSlot 0 [0] false]
    [(0, 0); (0, 1)]
    [].

(** Negative: optional input routed to required non-optional output *)
Definition sig_bad_opt_to_req : agg_signature :=
  AggSignature
    [LeafSlot 0 [0] true]
    [LeafSlot 0 [0] false]
    [(0, 0)]
    [].

(** Negative: missing route / leaked linear leaf *)
Definition sig_bad_leaked_leaf : agg_signature :=
  AggSignature
    [LeafSlot 0 [0] false; LeafSlot 0 [0] false]
    [LeafSlot 0 [0] false]
    [(1, 0)]
    [].

(** Negative: cross-class route (class 0 -> class 1) *)
Definition sig_bad_cross_class : agg_signature :=
  AggSignature
    [LeafSlot 0 [0] false]
    [LeafSlot 1 [0] false]
    [(0, 0)]
    [].

Example reg_agg_positive :
  check_agg_signature sig_combine = true /\
  check_agg_signature sig_keep_right = true /\
  check_agg_signature sig_clean_optional = true /\
  check_agg_signature sig_discard_and_forward = true.
Proof. repeat split; vm_compute; reflexivity. Qed.

Example reg_agg_negative :
  check_agg_signature sig_bad_dup_route = false /\
  check_agg_signature sig_bad_opt_to_req = false /\
  check_agg_signature sig_bad_leaked_leaf = false /\
  check_agg_signature sig_bad_cross_class = false.
Proof. repeat split; vm_compute; reflexivity. Qed.

End CallAggregateContracts.

Print Assumptions CallAggregateContracts.check_agg_signature_spec.
Print Assumptions CallAggregateContracts.agg_leaf_conservation.
Print Assumptions CallAggregateContracts.agg_contract_conservation.
