From Coq Require Import List Arith.PeanoNat.
From ResourceCore Require Export Calculus.
Import ListNotations.

Inductive value :=
| VUnit | VLive (id : nat) | VSpent (id : nat) | VNone | VSome (v : value).

(** Fresh ids form [0,next_id). The log counts each discharge separately. *)
Record ledger := Ledger { next_id : nat; retired : list nat }.
Definition retire (id : nat) (l : ledger) := Ledger (next_id l) (id :: retired l).

Inductive state :=
| Running (c : code) (stack : list value) (l : ledger)
| Returned (v : value) (l : ledger)
| Trapped
| Fault.

(** Raw operations consult no typing information. In particular they can
    discard or duplicate a live value and discard live locals at return. *)
Definition execute (b : bool) (o : op) (k : code) (vs : list value) (l : ledger) :=
  match o, vs with
  | PushUnit, _ => Running k (VUnit :: vs) l
  | PushNone, _ => Running k (VNone :: vs) l
  | Wrap, v :: rest => Running k (VSome v :: rest) l
  | Issue, _ =>
      if b then Running k (VSome (VLive (next_id l)) :: vs)
                         (Ledger (S (next_id l)) (retired l))
      else Running k (VNone :: vs) l
  | Move n, _ =>
      match take_slot n vs with
      | Some (v, rest) => Running k (v :: rest) l
      | None => Fault
      end
  | CopyTop, v :: rest => Running k (v :: v :: rest) l
  | DropTop, _ :: rest => Running k rest l
  | Discharge, VLive id :: rest => Running k (VSpent id :: rest) (retire id l)
  | _, _ => Fault
  end.

Definition advance (b : bool) (c : code) (vs : list value) (l : ledger) : state :=
  match c, vs with
  | Return, v :: _ => Returned v l
  | Then o k, _ => execute b o k vs l
  | Branch p _, VSome v :: rest => Running p (v :: rest) l
  | Branch _ e, VNone :: rest => Running e rest l
  | TryDischarge s k, VLive id :: rest =>
      if b then Running s (VSpent id :: rest) (retire id l)
      else Running k vs l
  | Trap, _ => Trapped
  | _, _ => Fault
  end.

Inductive step : state -> state -> Prop :=
| Step b c vs l : step (Running c vs l) (advance b c vs l).

Inductive reaches (start : state) : state -> Prop :=
| Here : reaches start start
| More x y : reaches start x -> step x y -> reaches start y.

Definition initial c := Running c [] (Ledger 0 []).

(** Exact accounting per identity, including under arbitrary nesting. *)
Definition hit (id i : nat) := if Nat.eqb id i then 1 else 0.

Fixpoint owns (v : value) (i : nat) : nat :=
  match v with
  | VLive id => hit id i
  | VSome w => owns w i
  | _ => 0
  end.

Fixpoint held (vs : list value) (i : nat) : nat :=
  match vs with [] => 0 | v :: rest => owns v i + held rest i end.

Fixpoint uses (ids : list nat) (i : nat) : nat :=
  match ids with [] => 0 | id :: rest => hit id i + uses rest i end.

Definition balanced (vs : list value) (l : ledger) : Prop :=
  forall i, held vs i + uses (retired l) i = if i <? next_id l then 1 else 0.
