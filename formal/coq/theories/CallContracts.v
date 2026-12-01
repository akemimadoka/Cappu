From Coq Require Import List Bool Arith.PeanoNat Lia Sorting.Permutation ListDec.
Import ListNotations.

Module CallContracts.

(** First function-contract layer for R06. Identities and capability names are
    abstract naturals, not source addresses or a fixed-width capability mask.
    This layer covers direct owned inputs, partial transitions, caller frames,
    sequential call fragments and a small acyclic source-body language. It
    does not verify Cappu elaboration or relate Rust/C11 execution to the model. *)
Definition atom := (nat * nat)%type.
Definition atom_eq_dec : forall x y : atom, {x = y} + {x <> y}.
Proof. decide equality; apply Nat.eq_dec. Defined.

Definition same_bag (xs ys : list nat) : bool :=
  forallb (fun x => Nat.eqb (count_occ Nat.eq_dec xs x)
                           (count_occ Nat.eq_dec ys x)) (xs ++ ys).

Lemma same_bag_spec xs ys :
  same_bag xs ys = true <-> Permutation xs ys.
Proof.
  unfold same_bag. rewrite forallb_forall, Permutation_count_occ.
  split.
  - intros H x. destruct (in_dec Nat.eq_dec x (xs ++ ys)) as [I|N].
    + apply Nat.eqb_eq, H, I.
    + assert (NX : ~ In x xs) by (intro I; apply N, in_or_app; auto).
      assert (NY : ~ In x ys) by (intro I; apply N, in_or_app; auto).
      apply (proj1 (count_occ_not_In Nat.eq_dec _ _)) in NX.
      apply (proj1 (count_occ_not_In Nat.eq_dec _ _)) in NY.
      congruence.
  - intros H x _. apply Nat.eqb_eq, H.
Qed.

Fixpoint distinct (xs : list nat) : bool :=
  match xs with
  | [] => true
  | x :: rest => negb (existsb (Nat.eqb x) rest) && distinct rest
  end.

Lemma distinct_spec xs : distinct xs = true <-> NoDup xs.
Proof.
  induction xs as [|x xs IH]; simpl.
  - split; [constructor|reflexivity].
  - rewrite andb_true_iff, IH, NoDup_cons_iff.
    assert (Mem : existsb (Nat.eqb x) xs = true <-> In x xs).
    { rewrite existsb_exists. split.
      - intros [y [I E]]. apply Nat.eqb_eq in E. now subst.
      - intros I. exists x. split; [exact I|apply Nat.eqb_refl]. }
    rewrite negb_true_iff. destruct (existsb (Nat.eqb x) xs); simpl in *;
      intuition discriminate.
Qed.

Record signature := Signature {
  resource_class : nat;
  entry_caps : list nat;
  remaining_caps : list nat;
  consumed_caps : list nat;
  returns_object : bool
}.

Definition valid_signature (s : signature) : Prop :=
  NoDup (entry_caps s) /\
  Permutation (entry_caps s) (remaining_caps s ++ consumed_caps s) /\
  (returns_object s = false -> remaining_caps s = []).

Definition check_signature (s : signature) : bool :=
  distinct (entry_caps s) &&
  same_bag (entry_caps s) (remaining_caps s ++ consumed_caps s) &&
  (returns_object s || match remaining_caps s with [] => true | _ => false end).

Theorem check_signature_spec s :
  check_signature s = true <-> valid_signature s.
Proof.
  unfold check_signature, valid_signature.
  rewrite !andb_true_iff, distinct_spec, same_bag_spec.
  destruct (returns_object s) eqn:R;
    destruct (remaining_caps s) eqn:C; simpl; intuition congruence.
Qed.

(** [None] uses the implicit direct return convention. An explicit summary
    must name the unique original return when capabilities remain, and must
    not route an already fully consumed input. Counts preserve duplicates. *)
Definition valid_direct_routes (s : signature) (routes : option nat) : Prop :=
  match routes with
  | None => True
  | Some count => count = match remaining_caps s with [] => 0 | _ => 1 end
  end.

Definition check_direct_routes (s : signature) (routes : option nat) : bool :=
  match routes with
  | None => true
  | Some count => Nat.eqb count (match remaining_caps s with [] => 0 | _ => 1 end)
  end.

Theorem check_direct_routes_spec s routes :
  check_direct_routes s routes = true <-> valid_direct_routes s routes.
Proof.
  destruct routes as [count|]; unfold check_direct_routes, valid_direct_routes.
  - apply Nat.eqb_eq.
  - tauto.
Qed.

Record owned := Owned {
  object_id : nat;
  object_class : nat;
  active_caps : list nat
}.

Inductive result := UnitResult | ObjectResult (v : owned).

Definition tokens (id : nat) (caps : list nat) : list atom :=
  map (fun cap => (id, cap)) caps.
Definition footprint (v : owned) := tokens (object_id v) (active_caps v).
Definition result_footprint (r : result) :=
  match r with UnitResult => [] | ObjectResult v => footprint v end.
Definition store_footprint (vs : list owned) := flat_map footprint vs.
Definition result_store (r : result) :=
  match r with UnitResult => [] | ObjectResult v => [v] end.

Definition accepts (s : signature) (v : owned) : Prop :=
  object_class v = resource_class s /\ active_caps v = entry_caps s.

(** A signature does not grant authority. [honors] is an obligation on each
    actual implementation, including trusted primitives. Log order is private;
    its multiplicity is public. Empty shells may be returned without destruction. *)
Definition expected_result (s : signature) (input : owned) : result :=
  if returns_object s
  then ObjectResult (Owned (object_id input) (resource_class s) (remaining_caps s))
  else UnitResult.

Definition honors (s : signature) (input : owned)
                  (output : result) (spent : list atom) : Prop :=
  output = expected_result s input /\
  Permutation spent (tokens (object_id input) (consumed_caps s)).

Theorem contract_conservation s input output spent :
  valid_signature s -> accepts s input -> honors s input output spent ->
  Permutation (footprint input) (result_footprint output ++ spent).
Proof.
  intros [_ [P Empty]] [_ Caps] [-> Log].
  unfold footprint. rewrite Caps.
  pose proof (Permutation_map (fun cap => (object_id input, cap)) P) as M.
  unfold expected_result. destruct (returns_object s) eqn:R; simpl.
  - unfold tokens in *. rewrite map_app in M.
    eapply Permutation_trans; [exact M|].
    apply Permutation_app_head, Permutation_sym, Log.
  - specialize (Empty eq_refl). rewrite Empty in *.
    simpl in *. eapply Permutation_trans; [exact M|].
    apply Permutation_sym, Log.
Qed.

Theorem original_identity s input output spent :
  returns_object s = true -> honors s input output spent ->
  exists returned, output = ObjectResult returned /\
    object_id returned = object_id input /\
    object_class returned = resource_class s /\
    active_caps returned = remaining_caps s.
Proof.
  intros R [-> _]. unfold expected_result. rewrite R.
  eexists. repeat split; reflexivity.
Qed.

(** A concrete function body is a relation; normal execution need not have a
    particular log order. These are hypotheses about real bodies, not axioms. *)
Definition implementation := owned -> result -> list atom -> Prop.
Definition implements (s : signature) (body : implementation) : Prop :=
  forall input output spent,
    accepts s input -> body input output spent -> honors s input output spent.

(** A call consumes one owning argument while leaving arbitrary caller locals
    alone. Its result occupies the same logical place, or is erased for void.
    This is a call-fragment semantics, not the final source layout/ABI. *)
Inductive call_in_frame (body : implementation) :
    list owned -> list owned -> list atom -> Prop :=
| CallFrame prefix input suffix output spent :
    body input output spent ->
    call_in_frame body (prefix ++ input :: suffix)
      (prefix ++ result_store output ++ suffix) spent.

Lemma result_store_footprint output :
  store_footprint (result_store output) = result_footprint output.
Proof. destruct output; simpl; unfold footprint; now rewrite ?app_nil_r. Qed.

Theorem frame_conservation s body prefix input suffix output spent :
  valid_signature s -> implements s body -> accepts s input ->
  body input output spent ->
  Permutation (store_footprint (prefix ++ input :: suffix))
    (store_footprint (prefix ++ result_store output ++ suffix) ++ spent).
Proof.
  intros Sig Body Input Run.
  pose proof (contract_conservation s input output spent Sig Input
    (Body input output spent Input Run)) as P.
  unfold store_footprint in *. rewrite !flat_map_app. simpl.
  change (Permutation
    (flat_map footprint prefix ++ footprint input ++ flat_map footprint suffix)
    ((flat_map footprint prefix ++
      flat_map footprint (result_store output) ++ flat_map footprint suffix) ++ spent)).
  change (Permutation (footprint input) (result_footprint output ++ spent)) in P.
  pose proof (result_store_footprint output) as E.
  unfold store_footprint in E. rewrite E.
  rewrite <- !app_assoc.
  apply Permutation_app_head.
  eapply Permutation_trans.
  - apply Permutation_app_tail, P.
  - rewrite <- !app_assoc. apply Permutation_app_head, Permutation_app_comm.
Qed.

(** Each call site names its public signature; no body is inspected by the
    caller proof. In later source elaboration, the sites must be obtained from
    the checked signature table, not supplied by an unchecked exporter. *)
Record call_site := CallSite {
  site_signature : signature;
  site_body : implementation
}.
Definition site_correct (site : call_site) :=
  valid_signature (site_signature site) /\
  implements (site_signature site) (site_body site).

Inductive fragment_runs : list call_site -> list owned ->
                         list owned -> list atom -> Prop :=
| FragmentDone state : fragment_runs [] state state []
| FragmentCall site rest prefix input suffix output spent final later :
    accepts (site_signature site) input ->
    site_body site input output spent ->
    fragment_runs rest (prefix ++ result_store output ++ suffix) final later ->
    fragment_runs (site :: rest) (prefix ++ input :: suffix) final (spent ++ later).

Theorem modular_fragment_conservation sites before after spent :
  Forall site_correct sites ->
  fragment_runs sites before after spent ->
  Permutation (store_footprint before) (store_footprint after ++ spent).
Proof.
  intros Sites Run. induction Run.
  - now rewrite app_nil_r.
  - inversion Sites as [|? ? [Sig Body] Tail]; subst.
    specialize (IHRun Tail).
    pose proof (frame_conservation _ _ prefix input suffix output spent
      Sig Body H H0) as Frame.
    eapply Permutation_trans; [exact Frame|].
    eapply Permutation_trans.
    + apply Permutation_app_tail, IHRun.
    + rewrite <- !app_assoc. apply Permutation_app_head, Permutation_app_comm.
Qed.

Corollary modular_fragment_count sites before after spent id cap :
  Forall site_correct sites ->
  fragment_runs sites before after spent ->
  count_occ atom_eq_dec (store_footprint before) (id, cap) =
    count_occ atom_eq_dec (store_footprint after) (id, cap) +
    count_occ atom_eq_dec spent (id, cap).
Proof.
  intros Correct Run.
  pose proof (modular_fragment_conservation _ _ _ _ Correct Run) as P.
  pose proof (proj1 (Permutation_count_occ atom_eq_dec _ _) P (id, cap)) as Count.
  now rewrite count_occ_app in Count.
Qed.

(** A small first-order source-body subset, with one owned argument.
    [Forward] corresponds to [return arg], [TailCall] to [return f(arg)],
    and [CallThen] to [let next = f(arg); ... next ...].
    It has no allocation, branching, aggregate, optional, or borrowed inputs. *)
Inductive source_body :=
| Forward
| ReturnUnit
| TailCall (function : nat)
| CallThen (function : nat) (next : source_body).

Definition signature_table := nat -> option signature.
Definition body_table := nat -> implementation.

Inductive body_runs (bodies : body_table) :
    source_body -> owned -> result -> list atom -> Prop :=
| RunForward input :
    body_runs bodies Forward input (ObjectResult input) []
| RunUnit input : body_runs bodies ReturnUnit input UnitResult []
| RunTail function input output spent :
    bodies function input output spent ->
    body_runs bodies (TailCall function) input output spent
| RunThen function next input middle output first later :
    bodies function input (ObjectResult middle) first ->
    body_runs bodies next middle output later ->
    body_runs bodies (CallThen function next) input output (first ++ later).

Fixpoint same_list (xs ys : list nat) : bool :=
  match xs, ys with
  | [], [] => true
  | x :: xs, y :: ys => Nat.eqb x y && same_list xs ys
  | _, _ => false
  end.

Lemma same_list_spec xs ys : same_list xs ys = true <-> xs = ys.
Proof.
  revert ys. induction xs as [|x xs IH]; intros [|y ys]; simpl;
    try (split; congruence).
  rewrite andb_true_iff, Nat.eqb_eq, IH. split; [intros [-> ->]; reflexivity|].
  intro E. inversion E. auto.
Qed.

Definition has_entry (class : nat) (caps : list nat) (s : signature) :=
  Nat.eqb class (resource_class s) && same_list caps (entry_caps s).

Lemma has_entry_spec class caps s :
  has_entry class caps s = true <->
  class = resource_class s /\ caps = entry_caps s.
Proof. unfold has_entry. now rewrite andb_true_iff, Nat.eqb_eq, same_list_spec. Qed.

Fixpoint infer_body (table : signature_table) (class : nat) (caps : list nat)
                    (body : source_body) : option signature :=
  match body with
  | Forward => Some (Signature class caps caps [] true)
  | ReturnUnit =>
      match caps with [] => Some (Signature class [] [] [] false) | _ => None end
  | TailCall function =>
      match table function with
      | Some s => if has_entry class caps s then Some s else None
      | None => None
      end
  | CallThen function next =>
      match table function with
      | Some s =>
          if has_entry class caps s && returns_object s then
            match infer_body table (resource_class s) (remaining_caps s) next with
            | Some t => Some (Signature class caps (remaining_caps t)
                                (consumed_caps s ++ consumed_caps t)
                                (returns_object t))
            | None => None
            end
          else None
      | None => None
      end
  end.

Lemma inferred_entry table body class caps inferred :
  infer_body table class caps body = Some inferred ->
  resource_class inferred = class /\ entry_caps inferred = caps.
Proof.
  destruct body; simpl.
  - intro E. inversion E. auto.
  - destruct caps; try discriminate. intro E. inversion E. auto.
  - destruct (table function) as [s|]; try discriminate.
    destruct (has_entry class caps s) eqn:H; try discriminate.
    intro E. inversion E; subst.
    apply has_entry_spec in H. intuition congruence.
  - destruct (table function) as [s|]; try discriminate.
    destruct (has_entry class caps s && returns_object s); try discriminate.
    destruct (infer_body table (resource_class s) (remaining_caps s) body);
      try discriminate.
    intro E. inversion E. auto.
Qed.

Definition table_implements (table : signature_table) (bodies : body_table) :=
  forall function s, table function = Some s -> implements s (bodies function).

Theorem inferred_body_honors table bodies body class caps inferred :
  table_implements table bodies ->
  infer_body table class caps body = Some inferred ->
  forall input output spent,
    object_class input = class -> active_caps input = caps ->
    body_runs bodies body input output spent ->
    honors inferred input output spent.
Proof.
  intros Table. revert class caps inferred.
  induction body as [| |function|function next IH]; intros class caps inferred Infer;
    simpl in Infer.
  - inversion Infer; subst. intros [id cls cs] output spent C S Run.
    inversion Run; subst. split; [reflexivity|constructor].
  - destruct caps; try discriminate. inversion Infer; subst.
    intros input output spent C S Run. inversion Run; subst.
    split; [reflexivity|constructor].
  - destruct (table function) as [s|] eqn:Lookup; try discriminate.
    destruct (has_entry class caps s) eqn:Entry; try discriminate.
    inversion Infer; subst. apply has_entry_spec in Entry as [C S].
    intros input output spent IC IS Run. inversion Run; subst.
    eapply Table; eauto. split; congruence.
  - destruct (table function) as [s|] eqn:Lookup; try discriminate.
    destruct (has_entry class caps s && returns_object s) eqn:Entry;
      try discriminate.
    destruct (infer_body table (resource_class s) (remaining_caps s) next)
      as [t|] eqn:Next; try discriminate.
    inversion Infer; subst inferred. apply andb_true_iff in Entry as [Entry Returns].
    apply has_entry_spec in Entry as [C S].
    intros input output spent IC IS Run. inversion Run; subst.
    assert (First : honors s input (ObjectResult middle) first).
    { eapply Table; eauto. split; congruence. }
    destruct First as [Middle FirstLog].
    unfold expected_result in Middle. rewrite Returns in Middle.
    inversion Middle; subst middle.
    pose proof (IH _ _ _ Next
      (Owned (object_id input) (resource_class s) (remaining_caps s))
      output later eq_refl eq_refl H5) as [Last LastLog].
    pose proof (inferred_entry _ _ _ _ _ Next) as [TC TS].
    split.
    + rewrite Last. unfold expected_result. simpl.
      now rewrite TC.
    + simpl. unfold tokens in *. rewrite map_app.
      apply Permutation_app; assumption.
Qed.

Definition same_signature (actual declared : signature) : bool :=
  Nat.eqb (resource_class actual) (resource_class declared) &&
  same_list (entry_caps actual) (entry_caps declared) &&
  same_list (remaining_caps actual) (remaining_caps declared) &&
  Bool.eqb (returns_object actual) (returns_object declared) &&
  same_bag (consumed_caps actual) (consumed_caps declared).

Lemma same_signature_honors actual declared input output spent :
  same_signature actual declared = true ->
  honors actual input output spent -> honors declared input output spent.
Proof.
  unfold same_signature. rewrite !andb_true_iff, Nat.eqb_eq,
    !same_list_spec, Bool.eqb_true_iff, same_bag_spec.
  intros [[[[C E] R] B] P] [Out Log]. split.
  - rewrite Out. unfold expected_result. now rewrite C, R, B.
  - eapply Permutation_trans; [exact Log|].
    unfold tokens. now apply Permutation_map.
Qed.

Definition check_body (table : signature_table) (declared : signature)
                      (body : source_body) : bool :=
  check_signature declared &&
  match infer_body table (resource_class declared) (entry_caps declared) body with
  | Some actual => same_signature actual declared
  | None => false
  end.

Theorem checked_body_implements table bodies declared body :
  table_implements table bodies ->
  check_body table declared body = true ->
  valid_signature declared /\
  implements declared (body_runs bodies body).
Proof.
  intros Table. unfold check_body. rewrite andb_true_iff.
  intros [Sig Body]. apply check_signature_spec in Sig. split; [exact Sig|].
  destruct (infer_body table (resource_class declared) (entry_caps declared) body)
    as [actual|] eqn:Infer; try discriminate.
  intros input output spent [C S] Run.
  eapply same_signature_honors; [exact Body|].
  eapply inferred_body_honors; eauto.
Qed.

Corollary checked_body_conservation table bodies declared body input output spent :
  table_implements table bodies ->
  check_body table declared body = true ->
  accepts declared input ->
  body_runs bodies body input output spent ->
  Permutation (footprint input) (result_footprint output ++ spent).
Proof.
  intros Table Checked Input Run.
  destruct (checked_body_implements _ _ _ _ Table Checked) as [Sig Body].
  eapply contract_conservation; eauto.
Qed.

Definition phase_ab_b := Signature 7 [1;2] [2] [1] true.
Definition phase_b_void := Signature 7 [2] [] [2] false.
Definition phase_ab_shell := Signature 7 [1;2] [] [1;2] true.

Example partial_signature_checked : check_signature phase_ab_b = true.
Proof. vm_compute. reflexivity. Qed.
Example void_cannot_erase_remaining :
  check_signature (Signature 7 [1;2] [2] [1] false) = false.
Proof. vm_compute. reflexivity. Qed.
Example missing_consumption_rejected :
  check_signature (Signature 7 [1;2] [2] [] true) = false.
Proof. vm_compute. reflexivity. Qed.
Example duplicate_consumption_rejected :
  check_signature (Signature 7 [1;2] [2] [1;1] true) = false.
Proof. vm_compute. reflexivity. Qed.
Example undeclared_capability_rejected :
  check_signature (Signature 7 [1;2] [2] [1;3] true) = false.
Proof. vm_compute. reflexivity. Qed.
Example capless_shell_checked : check_signature phase_ab_shell = true.
Proof. vm_compute. reflexivity. Qed.

(** Real implementation examples use different log order from the signature. *)
Definition primitive (s : signature) : implementation :=
  fun input output spent =>
    output = expected_result s input /\
    spent = rev (tokens (object_id input) (consumed_caps s)).

Lemma primitive_implements s : implements s (primitive s).
Proof.
  intros input output spent _ [Out ->]. split; [exact Out|].
  apply Permutation_sym, Permutation_rev.
Qed.

(** Totality is separate from correctness of normal results, so an empty body
    relation cannot pass as an implementation of a checked source function. *)
Definition table_total (table : signature_table) (bodies : body_table) :=
  forall function s, table function = Some s ->
  forall input, accepts s input ->
    exists output spent, bodies function input output spent.

Theorem inferred_body_total table bodies body class caps inferred input :
  table_implements table bodies -> table_total table bodies ->
  infer_body table class caps body = Some inferred ->
  object_class input = class -> active_caps input = caps ->
  exists output spent, body_runs bodies body input output spent.
Proof.
  intros Correct Total. revert class caps inferred input.
  induction body as [| |function|function next IH]; intros class caps inferred input;
    simpl.
  - intros _ _ _. eexists; eexists. constructor.
  - destruct caps; try discriminate. intros _ _ _.
    eexists; eexists. apply RunUnit.
  - destruct (table function) as [s|] eqn:Lookup; try discriminate.
    destruct (has_entry class caps s) eqn:Entry; try discriminate.
    intros _ IC IS. apply has_entry_spec in Entry as [C S].
    assert (Input : accepts s input) by (split; congruence).
    destruct (Total _ _ Lookup input Input) as [output [spent Run]].
    exists output, spent. now constructor.
  - destruct (table function) as [s|] eqn:Lookup; try discriminate.
    destruct (has_entry class caps s && returns_object s) eqn:Entry;
      try discriminate.
    destruct (infer_body table (resource_class s) (remaining_caps s) next)
      as [t|] eqn:Next; try discriminate.
    intros _ IC IS. apply andb_true_iff in Entry as [Entry Returns].
    apply has_entry_spec in Entry as [C S].
    assert (Input : accepts s input) by (split; congruence).
    destruct (Total _ _ Lookup input Input) as [middle [first Run]].
    pose proof (Correct _ _ Lookup input middle first Input Run) as [Middle _].
    unfold expected_result in Middle. rewrite Returns in Middle. subst middle.
    destruct (IH _ _ _ (Owned (object_id input) (resource_class s) (remaining_caps s))
      Next eq_refl eq_refl) as [output [later Rest]].
    exists output, (first ++ later). econstructor; eauto.
Qed.

(** Lexically scoped, acyclic modules. Definition zero is the newest function;
    each body calls only definitions in its previous environment. A trusted
    primitive is explicitly distinguished from an ordinary checked source body.
    The primitive model does not establish real allocator/device authority. *)
Inductive definition :=
| SourceDefinition (declared : signature) (body : source_body)
| TrustedDefinition (declared : signature).

Definition declared_signature (d : definition) :=
  match d with SourceDefinition s _ | TrustedDefinition s => s end.

Fixpoint check_source_routes (program : list definition)
                            (routes : list (option nat)) : bool :=
  match program, routes with
  | [], [] => true
  | d :: previous, r :: rest =>
      check_direct_routes (declared_signature d) r &&
      check_source_routes previous rest
  | _, _ => false
  end.

Theorem check_source_routes_spec program routes :
  check_source_routes program routes = true <->
  Forall2 (fun d r => valid_direct_routes (declared_signature d) r) program routes.
Proof.
  revert routes. induction program as [|d previous IH]; intros [|r rest]; simpl.
  - split; constructor.
  - split; [discriminate|intro H; inversion H].
  - split; [discriminate|intro H; inversion H].
  - rewrite andb_true_iff, check_direct_routes_spec, IH.
    split; [intros [H T]; now constructor|intro H; inversion H; auto].
Qed.

Definition program_signatures (program : list definition) : signature_table :=
  fun function => option_map declared_signature (nth_error program function).

Fixpoint program_bodies (program : list definition) : body_table :=
  match program with
  | [] => fun _ _ _ _ => False
  | d :: previous =>
      fun function =>
        match function with
        | 0 =>
            match d with
            | SourceDefinition _ body => body_runs (program_bodies previous) body
            | TrustedDefinition s => primitive s
            end
        | S n => program_bodies previous n
        end
  end.

Fixpoint check_program (program : list definition) : bool :=
  match program with
  | [] => true
  | d :: previous =>
      check_program previous &&
      match d with
      | SourceDefinition s body => check_body (program_signatures previous) s body
      | TrustedDefinition s => check_signature s
      end
  end.

Theorem checked_program_implements program :
  check_program program = true ->
  table_implements (program_signatures program) (program_bodies program).
Proof.
  induction program as [|d previous IH]; simpl.
  - intros _ [|function] s Lookup; discriminate.
  - rewrite andb_true_iff. intros [Checked Current].
    specialize (IH Checked). intros [|function] s Lookup.
    + destruct d as [declared body|declared]; simpl in *;
        inversion Lookup; subst s.
      * exact (proj2 (checked_body_implements _ _ _ _ IH Current)).
      * apply primitive_implements.
    + eapply IH. exact Lookup.
Qed.

Theorem checked_program_total program :
  check_program program = true ->
  table_total (program_signatures program) (program_bodies program).
Proof.
  induction program as [|d previous IH]; simpl.
  - intros _ [|function] s Lookup; discriminate.
  - rewrite andb_true_iff. intros [Checked Current].
    specialize (IH Checked). intros [|function] s Lookup input Input.
    + destruct d as [declared body|declared]; simpl in *;
        inversion Lookup; subst s.
      * unfold check_body in Current. apply andb_true_iff in Current as [_ Body].
        destruct (infer_body (program_signatures previous) (resource_class declared)
          (entry_caps declared) body) as [actual|] eqn:Infer; try discriminate.
        destruct Input as [C S]. eapply inferred_body_total;
          eauto using checked_program_implements.
      * exists (expected_result declared input),
          (rev (tokens (object_id input) (consumed_caps declared))).
        split; reflexivity.
    + eapply IH; eauto.
Qed.

Lemma checked_signature_at program function s :
  check_program program = true ->
  program_signatures program function = Some s -> valid_signature s.
Proof.
  revert function s. induction program as [|d previous IH]; intros function s; simpl.
  - intros _ Lookup. destruct function; discriminate.
  - rewrite andb_true_iff. intros [Checked Current].
    destruct function; simpl.
    + destruct d as [declared body|declared]; simpl in *; intro Lookup;
        inversion Lookup; subst s.
      * exact (proj1 (checked_body_implements _ _
          _ _ (checked_program_implements _ Checked) Current)).
      * now apply check_signature_spec.
    + apply IH; assumption.
Qed.

Theorem checked_program_conservation program function s input output spent :
  check_program program = true ->
  program_signatures program function = Some s ->
  accepts s input ->
  program_bodies program function input output spent ->
  honors s input output spent /\
  Permutation (footprint input) (result_footprint output ++ spent).
Proof.
  intros Checked Lookup Input Run.
  pose proof (checked_program_implements _ Checked _ _ Lookup
    input output spent Input Run) as Honors.
  split; [exact Honors|].
  eapply contract_conservation; eauto using checked_signature_at.
Qed.

Definition partial_site := CallSite phase_ab_b (primitive phase_ab_b).
Definition cleanup_site := CallSite phase_b_void (primitive phase_b_void).

Example partial_then_cleanup_keeps_unrelated_caller_frame :
  fragment_runs [partial_site; cleanup_site]
    [Owned 10 7 [1;2]; Owned 20 9 [4]]
    [Owned 20 9 [4]] [(10,1); (10,2)].
Proof.
  eapply (FragmentCall _ _ [] (Owned 10 7 [1;2]) [Owned 20 9 [4]]
    (ObjectResult (Owned 10 7 [2])) [(10,1)] _ [(10,2)]).
  - split; reflexivity.
  - split; reflexivity.
  - eapply (FragmentCall _ _ [] (Owned 10 7 [2]) [Owned 20 9 [4]]
      UnitResult [(10,2)] _ []).
    + split; reflexivity.
    + split; reflexivity.
    + constructor.
Qed.

Example same_counts_do_not_prove_original_identity :
  Permutation (tokens 10 [1;2]) (tokens 10 [2] ++ tokens 10 [1]) /\
  ~ honors phase_ab_b (Owned 10 7 [1;2])
      (ObjectResult (Owned 11 7 [2])) [(10,1)].
Proof.
  split; [apply perm_swap|].
  intros [Wrong _]. discriminate.
Qed.

Example consumption_order_is_private :
  honors phase_ab_shell (Owned 10 7 [1;2])
    (ObjectResult (Owned 10 7 [])) [(10,2); (10,1)].
Proof. split; [reflexivity|apply perm_swap]. Qed.

Definition source_partial := SourceDefinition phase_ab_b (TailCall 0).
Definition source_cleanup :=
  SourceDefinition (Signature 7 [1;2] [] [1;2] false) (CallThen 0 (TailCall 2)).
Definition source_program :=
  [source_cleanup; source_partial;
   TrustedDefinition phase_ab_b; TrustedDefinition phase_b_void].

Example source_program_checked : check_program source_program = true.
Proof. vm_compute. reflexivity. Qed.

Example source_definition_cannot_fake_consumption :
  check_program [SourceDefinition phase_ab_b Forward] = false.
Proof. vm_compute. reflexivity. Qed.

Example source_definition_cannot_hide_final_capability :
  check_program [SourceDefinition phase_b_void Forward] = false.
Proof. vm_compute. reflexivity. Qed.

Example source_definition_cannot_use_unknown_callee :
  check_program [SourceDefinition phase_ab_b (TailCall 0)] = false.
Proof. vm_compute. reflexivity. Qed.

Example source_definition_checks_declared_consumption :
  check_program [SourceDefinition (Signature 7 [1;2] [] [1] false)
    (CallThen 0 (TailCall 1));
    TrustedDefinition phase_ab_b; TrustedDefinition phase_b_void] = false.
Proof. vm_compute. reflexivity. Qed.

Example checked_source_function_returns :
  exists output spent, program_bodies source_program 0
    (Owned 50 7 [1;2]) output spent.
Proof.
  eapply checked_program_total; [exact source_program_checked|reflexivity|].
  split; reflexivity.
Qed.

Print Assumptions check_signature_spec.
Print Assumptions contract_conservation.
Print Assumptions original_identity.
Print Assumptions frame_conservation.
Print Assumptions modular_fragment_conservation.
Print Assumptions modular_fragment_count.
Print Assumptions inferred_body_honors.
Print Assumptions checked_body_implements.
Print Assumptions checked_body_conservation.
Print Assumptions inferred_body_total.
Print Assumptions checked_program_implements.
Print Assumptions checked_program_total.
Print Assumptions checked_program_conservation.

End CallContracts.
