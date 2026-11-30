From Coq Require Import List Bool Arith.PeanoNat Lia Sorting.Permutation.
From ResourceCore Require Import Safety CallContracts.
Import ListNotations ResourceCore.CallContracts.CallContracts.

Module CallSimulation.

(** A family of P1 executions, one for each capability. A multi-capability
    object is never collapsed to one obligation: every projection keeps the
    original object id, and projects exactly that capability's log. This is
    a semantic projection, not the C11 value representation or backend. *)
Definition cap_count (cap : nat) (caps : list nat) :=
  count_occ Nat.eq_dec caps cap.
Definition has_cap (cap : nat) (caps : list nat) := 0 <? cap_count cap caps.
Definition project_owned cap (v : owned) : value :=
  if has_cap cap (active_caps v) then VLive (object_id v) else VSpent (object_id v).
Definition project_result cap (r : result) : value :=
  match r with UnitResult => VUnit | ObjectResult v => project_owned cap v end.
Definition project_log cap (spent : list atom) : list nat :=
  map fst (filter (fun item => Nat.eqb (snd item) cap) spent).
Definition extend_log cap spent (l : ledger) :=
  Ledger (next_id l) (rev (project_log cap spent) ++ retired l).

Definition project_type cap caps : ty := if has_cap cap caps then Live else Spent.
Definition result_type cap s : ty :=
  if returns_object s then project_type cap (remaining_caps s) else UnitT.

Lemma project_log_app cap xs ys :
  project_log cap (xs ++ ys) = project_log cap xs ++ project_log cap ys.
Proof. unfold project_log. now rewrite filter_app, map_app. Qed.

Lemma project_log_tokens cap id caps :
  project_log cap (tokens id caps) = repeat id (cap_count cap caps).
Proof.
  induction caps as [|x caps IH]; simpl; [reflexivity|].
  unfold project_log, tokens, cap_count in *; simpl in *.
  destruct (Nat.eq_dec x cap) as [->|N].
  - rewrite Nat.eqb_refl. simpl. now rewrite IH.
  - assert (Nat.eqb x cap = false) as E by (apply Nat.eqb_neq; exact N).
    rewrite E. exact IH.
Qed.

Lemma project_log_rev cap spent :
  project_log cap (rev spent) = rev (project_log cap spent).
Proof.
  induction spent as [|[id c] spent IH]; simpl; [reflexivity|].
  rewrite project_log_app, IH.
  unfold project_log. simpl.
  destruct (Nat.eqb c cap); simpl; now rewrite ?app_nil_r.
Qed.

Lemma extend_log_app cap first later l :
  extend_log cap later (extend_log cap first l) = extend_log cap (first ++ later) l.
Proof.
  unfold extend_log; simpl. rewrite project_log_app, rev_app_distr.
  now rewrite app_assoc.
Qed.

Lemma valid_cap_counts s cap :
  valid_signature s ->
  cap_count cap (entry_caps s) <= 1 /\
  cap_count cap (entry_caps s) =
    cap_count cap (remaining_caps s) + cap_count cap (consumed_caps s).
Proof.
  intros [D [P _]]. split.
  - now apply (proj1 (NoDup_count_occ Nat.eq_dec _) D).
  - pose proof (proj1 (Permutation_count_occ Nat.eq_dec _ _) P cap) as C.
    unfold cap_count. now rewrite count_occ_app in C.
Qed.

(** Source functions are translated in continuation-passing form. Actual
    source bodies are lowered, not replaced with their promised effects. *)
Definition lower_primitive cap s (k : code) : code :=
  let finish := if returns_object s then k else Then DropTop (Then PushUnit k) in
  if has_cap cap (consumed_caps s) then Then Discharge finish else finish.

Definition compiler := nat -> code -> code.
Fixpoint lower_body (functions : compiler) (body : source_body) (k : code) : code :=
  match body with
  | Forward => k
  | ReturnUnit => Then DropTop (Then PushUnit k)
  | TailCall function => functions function k
  | CallThen function next => functions function (lower_body functions next k)
  end.

Fixpoint lower_program (program : list definition) (cap : nat) : compiler :=
  match program with
  | [] => fun _ _ => Trap
  | d :: previous =>
      fun function k =>
        match function with
        | 0 =>
            match d with
            | SourceDefinition _ body => lower_body (lower_program previous cap) body k
            | TrustedDefinition s => lower_primitive cap s k
            end
        | S n => lower_program previous cap n k
        end
  end.

Lemma reaches_transitive a b c : reaches a b -> reaches b c -> reaches a c.
Proof. intros A B. induction B; [exact A|eapply More; eauto]. Qed.
Lemma one_step c vs l :
  reaches (Running c vs l) (advance false c vs l).
Proof. eapply More; [constructor|constructor]. Qed.

Lemma erase_shell id frame l k :
  reaches (Running (Then DropTop (Then PushUnit k)) (VSpent id :: frame) l)
          (Running k (VUnit :: frame) l).
Proof.
  eapply reaches_transitive; [apply one_step|].
  change (reaches (Running (Then PushUnit k) frame l)
                  (Running k (VUnit :: frame) l)).
  apply one_step.
Qed.

Lemma primitive_simulation cap s input output spent k frame l :
  valid_signature s -> accepts s input -> primitive s input output spent ->
  reaches
    (Running (lower_primitive cap s k) (project_owned cap input :: frame) l)
    (Running k (project_result cap output :: frame) (extend_log cap spent l)).
Proof.
  intros Sig [_ Input] [-> ->].
  pose proof (valid_cap_counts s cap Sig) as [Bound Count].
  unfold extend_log. rewrite project_log_rev, project_log_tokens, rev_involutive.
  unfold lower_primitive, project_owned. rewrite Input.
  unfold expected_result, project_result, project_owned, has_cap.
  destruct (cap_count cap (consumed_caps s)) as [|[|n]] eqn:Burn; try lia.
  - assert (Keep : cap_count cap (remaining_caps s) = cap_count cap (entry_caps s)) by lia.
    simpl.
    destruct (returns_object s) eqn:R; simpl.
    + rewrite Keep. destruct l. simpl. constructor.
    + destruct Sig as [_ [_ Empty]]. specialize (Empty R).
      assert (cap_count cap (entry_caps s) = 0) as Zero.
      { rewrite Empty in Count. unfold cap_count in Count. simpl in Count. exact Count. }
      rewrite Zero. destruct l. simpl. apply erase_shell.
  - assert (Entry : cap_count cap (entry_caps s) = 1) by lia.
    assert (Keep : cap_count cap (remaining_caps s) = 0) by lia.
    rewrite Entry. simpl.
    destruct (returns_object s) eqn:R; simpl.
    + rewrite Keep. simpl.
      change (reaches (Running (Then Discharge k) (VLive (object_id input) :: frame) l)
        (Running k (VSpent (object_id input) :: frame) (retire (object_id input) l))).
      apply one_step.
    + eapply reaches_transitive; [apply one_step|].
      change (reaches
        (Running (Then DropTop (Then PushUnit k)) (VSpent (object_id input) :: frame)
          (retire (object_id input) l))
        (Running k (VUnit :: frame) (retire (object_id input) l))).
      apply erase_shell.
Qed.

Lemma extend_log_nil cap l : extend_log cap [] l = l.
Proof. destruct l. reflexivity. Qed.

Definition simulation_table cap (table : signature_table)
    (bodies : body_table) (functions : compiler) : Prop :=
  forall function s, table function = Some s ->
  forall input output spent, accepts s input -> bodies function input output spent ->
  forall k frame l,
    reaches (Running (functions function k) (project_owned cap input :: frame) l)
      (Running k (project_result cap output :: frame) (extend_log cap spent l)).

Theorem inferred_body_simulation cap table bodies functions body class caps inferred :
  table_implements table bodies ->
  simulation_table cap table bodies functions ->
  infer_body table class caps body = Some inferred ->
  forall input output spent,
    object_class input = class -> active_caps input = caps ->
    body_runs bodies body input output spent ->
  forall k frame l,
    reaches (Running (lower_body functions body k) (project_owned cap input :: frame) l)
      (Running k (project_result cap output :: frame) (extend_log cap spent l)).
Proof.
  intros Correct Sim. revert class caps inferred.
  induction body as [| |function|function next IH]; intros class caps inferred Infer;
    simpl in Infer.
  - inversion Infer; subst. intros input output spent _ _ Run k frame l.
    inversion Run; subst. simpl. rewrite extend_log_nil. constructor.
  - destruct caps; try discriminate.
    intros input output spent _ Empty Run k frame l. inversion Run; subst.
    simpl. rewrite extend_log_nil.
    unfold project_owned. rewrite Empty. cbn [has_cap cap_count].
    apply erase_shell.
  - destruct (table function) as [s|] eqn:Lookup; try discriminate.
    destruct (has_entry class caps s) eqn:Entry; try discriminate.
    apply has_entry_spec in Entry as [C S].
    intros input output spent IC IS Run k frame l. inversion Run; subst.
    eapply Sim; eauto. split; congruence.
  - destruct (table function) as [s|] eqn:Lookup; try discriminate.
    destruct (has_entry class caps s && returns_object s) eqn:Entry; try discriminate.
    destruct (infer_body table (resource_class s) (remaining_caps s) next)
      as [t|] eqn:Next; try discriminate.
    apply andb_true_iff in Entry as [Entry Returns].
    apply has_entry_spec in Entry as [C S].
    intros input output spent IC IS Run k frame l. inversion Run; subst.
    assert (Input : accepts s input) by (split; congruence).
    pose proof (Correct _ _ Lookup _ _ _ Input H1) as [Middle _].
    unfold expected_result in Middle. rewrite Returns in Middle.
    inversion Middle; subst middle.
    simpl. eapply reaches_transitive.
    + eapply Sim; eauto.
    + rewrite <- extend_log_app.
      eapply IH; eauto; reflexivity.
Qed.

Theorem checked_program_simulation program cap :
  check_program program = true ->
  simulation_table cap (program_signatures program)
    (program_bodies program) (lower_program program cap).
Proof.
  induction program as [|d previous IH]; simpl.
  - intros _ [|function] s Lookup; discriminate.
  - rewrite andb_true_iff. intros [Checked Current].
    specialize (IH Checked). intros [|function] s Lookup input output spent Input Run k frame l.
    + destruct d as [declared body|declared]; simpl in *;
        inversion Lookup; subst s.
      * unfold check_body in Current. apply andb_true_iff in Current as [_ Body].
        destruct (infer_body (program_signatures previous) (resource_class declared)
          (entry_caps declared) body) as [actual|] eqn:Infer; try discriminate.
        destruct Input as [C S].
        eapply inferred_body_simulation; eauto using checked_program_implements.
      * apply check_signature_spec in Current. eapply primitive_simulation; eauto.
    + eapply IH; eauto.
Qed.

(** One common source result/log witnesses the entire family of capability
    projections. The log is reversed only because the P1 ledger prepends. *)
Theorem checked_program_returns program function s input :
  check_program program = true ->
  program_signatures program function = Some s ->
  accepts s input ->
  exists output spent,
    program_bodies program function input output spent /\
    forall cap l,
      reaches (Running (lower_program program cap function Return) [project_owned cap input] l)
        (Returned (project_result cap output) (extend_log cap spent l)).
Proof.
  intros Checked Lookup Input.
  destruct (checked_program_total _ Checked _ _ Lookup input Input)
    as [output [spent Run]].
  exists output, spent. split; [exact Run|]. intros cap l.
  eapply reaches_transitive.
  - exact (checked_program_simulation _ _ Checked _ _ Lookup
      _ _ _ Input Run Return [] l).
  - apply one_step.
Qed.

(** Typing is proved separately from existence of a matching normal trace.
    It rules out target faults along every reachable P1 execution. *)
Lemma primitive_typed cap s r g k :
  valid_signature s ->
  typed r (result_type cap s :: g) k ->
  typed r (project_type cap (entry_caps s) :: g) (lower_primitive cap s k).
Proof.
  intros Sig K. pose proof (valid_cap_counts s cap Sig) as [Bound Count].
  unfold lower_primitive, result_type, project_type, has_cap in *.
  destruct (cap_count cap (consumed_caps s)) as [|[|n]] eqn:Burn; try lia.
  - assert (Keep : cap_count cap (remaining_caps s) = cap_count cap (entry_caps s)) by lia.
    simpl. destruct (returns_object s) eqn:R; simpl in *.
    + now rewrite Keep in K.
    + destruct Sig as [_ [_ Empty]]. specialize (Empty R).
      assert (Entry : cap_count cap (entry_caps s) = 0).
      { rewrite Empty in Count. unfold cap_count in Count. simpl in Count. exact Count. }
      rewrite Entry. simpl.
      eapply TyThen; [reflexivity|]. eapply TyThen; [reflexivity|exact K].
  - assert (Entry : cap_count cap (entry_caps s) = 1) by lia.
    assert (Keep : cap_count cap (remaining_caps s) = 0) by lia.
    rewrite Entry. simpl. destruct (returns_object s) eqn:R; simpl in *.
    + rewrite Keep in K. simpl in K.
      eapply TyThen; [reflexivity|exact K].
    + eapply TyThen; [reflexivity|].
      eapply TyThen; [reflexivity|]. eapply TyThen; [reflexivity|exact K].
Qed.

Definition typed_table cap (table : signature_table) (functions : compiler) :=
  forall function s, table function = Some s ->
  forall r g k, typed r (result_type cap s :: g) k ->
    typed r (project_type cap (entry_caps s) :: g) (functions function k).

Lemma inferred_body_typed cap table functions body class caps inferred :
  typed_table cap table functions ->
  infer_body table class caps body = Some inferred ->
  forall r g k, typed r (result_type cap inferred :: g) k ->
    typed r (project_type cap caps :: g) (lower_body functions body k).
Proof.
  intros Table. revert class caps inferred.
  induction body as [| |function|function next IH]; intros class caps inferred Infer;
    simpl in Infer.
  - inversion Infer; subst. intros r g k K. exact K.
  - destruct caps; try discriminate. inversion Infer; subst.
    intros r g k K. simpl.
    eapply TyThen; [reflexivity|]. eapply TyThen; [reflexivity|exact K].
  - destruct (table function) as [s|] eqn:Lookup; try discriminate.
    destruct (has_entry class caps s) eqn:Entry; try discriminate.
    inversion Infer; subst. apply has_entry_spec in Entry as [_ E].
    intros r g k K. rewrite E. eapply Table; eauto.
  - destruct (table function) as [s|] eqn:Lookup; try discriminate.
    destruct (has_entry class caps s && returns_object s) eqn:Entry; try discriminate.
    destruct (infer_body table (resource_class s) (remaining_caps s) next)
      as [t|] eqn:Next; try discriminate.
    inversion Infer; subst inferred. apply andb_true_iff in Entry as [Entry Returns].
    apply has_entry_spec in Entry as [_ E].
    intros r g k K. rewrite E. simpl. eapply Table; [exact Lookup|].
    unfold result_type at 1. rewrite Returns.
    eapply IH; [exact Next|exact K].
Qed.

Lemma same_signature_types cap actual declared :
  same_signature actual declared = true ->
  project_type cap (entry_caps actual) = project_type cap (entry_caps declared) /\
  result_type cap actual = result_type cap declared.
Proof.
  unfold same_signature. rewrite !andb_true_iff, Nat.eqb_eq,
    !same_list_spec, Bool.eqb_true_iff, same_bag_spec.
  intros [[[[C E] R] B] P]. split; [now rewrite E|].
  unfold result_type. now rewrite R, B.
Qed.

Theorem checked_program_typed program cap :
  check_program program = true ->
  typed_table cap (program_signatures program) (lower_program program cap).
Proof.
  induction program as [|d previous IH]; simpl.
  - intros _ [|function] s Lookup; discriminate.
  - rewrite andb_true_iff. intros [Checked Current].
    specialize (IH Checked). intros [|function] s Lookup r g k K.
    + destruct d as [declared body|declared]; simpl in *;
        inversion Lookup; subst s.
      * unfold check_body in Current. apply andb_true_iff in Current as [_ Body].
        destruct (infer_body (program_signatures previous) (resource_class declared)
          (entry_caps declared) body) as [actual|] eqn:Infer; try discriminate.
        destruct (same_signature_types cap _ _ Body) as [_ Result].
        eapply inferred_body_typed; eauto. now rewrite Result.
      * apply check_signature_spec in Current. now apply primitive_typed.
    + eapply IH; eauto.
Qed.

Lemma result_type_fits cap s : fits (result_type cap s) (result_type cap s) = true.
Proof.
  unfold result_type, project_type. destruct (returns_object s);
    destruct (has_cap cap (remaining_caps s)); reflexivity.
Qed.

Corollary compiled_function_checked program function s cap :
  check_program program = true ->
  program_signatures program function = Some s ->
  check (result_type cap s) [project_type cap (entry_caps s)]
    (lower_program program cap function Return) = true.
Proof.
  intros Checked Lookup. apply check_spec.
  eapply checked_program_typed; eauto.
  apply TyReturn; [apply result_type_fits|reflexivity].
Qed.

Lemma project_input_typed cap s input :
  accepts s input ->
  has_type (project_owned cap input) (project_type cap (entry_caps s)).
Proof.
  intros [_ Input]. unfold project_owned, project_type. rewrite Input.
  destruct (has_cap cap (entry_caps s)); constructor.
Qed.

Lemma safe_reaches r before after :
  safe r before -> reaches before after -> safe r after.
Proof.
  intros Initial Run. induction Run; [exact Initial|].
  eapply preservation; eauto.
Qed.

Theorem compiled_function_safe program function s input cap l after :
  check_program program = true ->
  program_signatures program function = Some s ->
  accepts s input ->
  balanced [project_owned cap input] l ->
  reaches (Running (lower_program program cap function Return) [project_owned cap input] l)
    after ->
  safe (result_type cap s) after.
Proof.
  intros Checked Lookup Input Balance Run.
  eapply safe_reaches; [|exact Run].
  exists [project_type cap (entry_caps s)]. split.
  - apply check_spec. eapply compiled_function_checked; eauto.
  - split; [constructor; [now apply project_input_typed|constructor]|exact Balance].
Qed.

Corollary compiled_function_no_fault program function s input cap l :
  check_program program = true ->
  program_signatures program function = Some s ->
  accepts s input ->
  balanced [project_owned cap input] l ->
  ~ reaches (Running (lower_program program cap function Return) [project_owned cap input] l) Fault.
Proof. intros C S I B Run. exact (compiled_function_safe _ _ _ _ _ _ _ C S I B Run). Qed.

Fixpoint sequence_only (c : code) : bool :=
  match c with Return => true | Then _ k => sequence_only k | _ => false end.

Definition sequence_table (table : signature_table) (functions : compiler) :=
  forall function s, table function = Some s ->
  forall k, sequence_only k = true -> sequence_only (functions function k) = true.

Lemma inferred_body_sequence table functions body class caps inferred :
  sequence_table table functions ->
  infer_body table class caps body = Some inferred ->
  forall k, sequence_only k = true ->
    sequence_only (lower_body functions body k) = true.
Proof.
  intros Table. revert class caps inferred.
  induction body as [| |function|function next IH]; intros class caps inferred Infer;
    simpl in Infer; intros k K; simpl; try exact K.
  - destruct (table function) as [s|] eqn:Lookup; try discriminate.
    destruct (has_entry class caps s); try discriminate.
    eapply Table; eauto.
  - destruct (table function) as [s|] eqn:Lookup; try discriminate.
    destruct (has_entry class caps s && returns_object s); try discriminate.
    destruct (infer_body table (resource_class s) (remaining_caps s) next)
      as [t|] eqn:Next; try discriminate.
    eapply Table; [exact Lookup|]. eapply IH; eauto.
Qed.

Lemma checked_program_sequence program cap :
  check_program program = true ->
  sequence_table (program_signatures program) (lower_program program cap).
Proof.
  induction program as [|d previous IH]; simpl.
  - intros _ [|function] s Lookup; discriminate.
  - rewrite andb_true_iff. intros [Checked Current].
    specialize (IH Checked). intros [|function] s Lookup k K.
    + destruct d as [declared body|declared]; simpl in *;
        inversion Lookup; subst s.
      * unfold check_body in Current. apply andb_true_iff in Current as [_ Body].
        destruct (infer_body (program_signatures previous) (resource_class declared)
          (entry_caps declared) body) as [actual|] eqn:Infer; try discriminate.
        eapply inferred_body_sequence; eauto.
      * unfold lower_primitive. destruct (has_cap cap (consumed_caps declared));
          destruct (returns_object declared); simpl; exact K.
    + eapply IH; eauto.
Qed.

Definition sequence_state (st : state) : Prop :=
  match st with Running c _ _ => sequence_only c = true | Trapped => False | _ => True end.

Lemma sequence_execute b o k vs l :
  sequence_only k = true -> sequence_state (execute b o k vs l).
Proof.
  intro K. destruct o; simpl; try exact K.
  - destruct vs; simpl; auto.
  - destruct b; simpl; exact K.
  - destruct (take_slot slot vs) as [[v rest]|]; simpl; auto.
  - destruct vs; simpl; auto.
  - destruct vs; simpl; auto.
  - destruct vs as [|v rest]; simpl; auto. destruct v; simpl; auto.
Qed.

Lemma sequence_step before after :
  sequence_state before -> step before after -> sequence_state after.
Proof.
  intros Seq Step. destruct Step. destruct c; simpl in Seq; try discriminate.
  - destruct vs; simpl; auto.
  - now apply sequence_execute.
Qed.

Lemma sequence_reaches before after :
  sequence_state before -> reaches before after -> sequence_state after.
Proof.
  intros Initial Run. induction Run; [exact Initial|eapply sequence_step; eauto].
Qed.

Corollary compiled_function_no_trap program function s input cap l :
  check_program program = true ->
  program_signatures program function = Some s ->
  ~ reaches (Running (lower_program program cap function Return) [project_owned cap input] l) Trapped.
Proof.
  intros Checked Lookup Run.
  assert (Initial : sequence_state
    (Running (lower_program program cap function Return) [project_owned cap input] l)).
  { exact (checked_program_sequence _ _ Checked _ _ Lookup Return eq_refl). }
  exact (sequence_reaches _ _ Initial Run).
Qed.

Fixpoint run_p1 (fuel : nat) (st : state) : state :=
  match fuel, st with
  | S fuel, Running c vs l => run_p1 fuel (advance false c vs l)
  | _, _ => st
  end.

Example partial_compilation_distinguishes_capabilities :
  lower_program source_program 1 1 Return = Then Discharge Return /\
  lower_program source_program 2 1 Return = Return.
Proof. split; reflexivity. Qed.

Example partial_source_maps_to_two_different_p1_results :
  run_p1 8 (Running (lower_program source_program 1 1 Return) [VLive 0] (Ledger 1 [])) =
    Returned (VSpent 0) (Ledger 1 [0]) /\
  run_p1 8 (Running (lower_program source_program 2 1 Return) [VLive 0] (Ledger 1 [])) =
    Returned (VLive 0) (Ledger 1 []).
Proof. split; reflexivity. Qed.

Example composed_source_cleans_each_capability_once :
  run_p1 12 (Running (lower_program source_program 1 0 Return) [VLive 0] (Ledger 1 [])) =
    Returned VUnit (Ledger 1 [0]) /\
  run_p1 12 (Running (lower_program source_program 2 0 Return) [VLive 0] (Ledger 1 [])) =
    Returned VUnit (Ledger 1 [0]).
Proof. split; reflexivity. Qed.

Example absent_capability_never_introduces_a_retirement :
  run_p1 12 (Running (lower_program source_program 99 0 Return) [VSpent 0] (Ledger 0 [])) =
    Returned VUnit (Ledger 0 []).
Proof. reflexivity. Qed.

Example cps_projection_preserves_the_callers_other_values_and_log :
  run_p1 1 (Running (lower_program source_program 1 1 Return)
    [VLive 0; VLive 1] (Ledger 6 [5;2])) =
    Running Return [VSpent 0; VLive 1] (Ledger 6 [0;5;2]).
Proof. reflexivity. Qed.

Example capability_indices_are_not_limited_to_a_machine_word :
  let program := [TrustedDefinition (Signature 7 [1;70] [70] [1] true)] in
  check_program program = true /\
  run_p1 8 (Running (lower_program program 70 0 Return) [VLive 0] (Ledger 1 [])) =
    Returned (VLive 0) (Ledger 1 []).
Proof. split; reflexivity. Qed.

Definition shell_program :=
  [SourceDefinition phase_ab_shell (TailCall 0); TrustedDefinition phase_ab_shell].

Example full_consumption_can_return_the_original_shell :
  check_program shell_program = true /\
  run_p1 8 (Running (lower_program shell_program 2 0 Return) [VLive 0] (Ledger 1 [])) =
    Returned (VSpent 0) (Ledger 1 [0]).
Proof. split; reflexivity. Qed.

Example target_checks_are_not_just_resource_counts :
  check Spent [Live] (lower_program source_program 1 1 Return) = true /\
  check Live [Live] (lower_program source_program 2 1 Return) = true /\
  check Spent [Live] Return = false /\
  check Live [Live] (Then Discharge Return) = false /\
  check Spent [Live] (Then Discharge (Then Discharge Return)) = false.
Proof. repeat split; reflexivity. Qed.

Example doubled_discharge_is_an_actual_target_fault :
  run_p1 8 (Running (Then Discharge (Then Discharge Return)) [VLive 0] (Ledger 1 [])) = Fault.
Proof. reflexivity. Qed.

Example a_trap_is_not_a_source_return_simulation :
  check Spent [Live] Trap = true /\
  run_p1 8 (Running Trap [VLive 0] (Ledger 1 [])) = Trapped /\
  run_p1 8 (Running (lower_program source_program 1 1 Return) [VLive 0] (Ledger 1 []))
    <> Trapped.
Proof. repeat split; discriminate || reflexivity. Qed.

Print Assumptions primitive_simulation.
Print Assumptions inferred_body_simulation.
Print Assumptions checked_program_simulation.
Print Assumptions checked_program_returns.
Print Assumptions checked_program_typed.
Print Assumptions compiled_function_checked.
Print Assumptions compiled_function_no_fault.
Print Assumptions compiled_function_no_trap.

End CallSimulation.
