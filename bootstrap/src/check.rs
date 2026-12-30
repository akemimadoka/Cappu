use crate::{
    borrow::Reference,
    liveness::{self, Live, Liveness},
    ownership::{case_member, Destination, Path, Step},
    scalar::{BinaryOp, IntTy, UnaryOp},
    syntax::*,
    value_info::ValueInfo,
    visibility::{self, Access},
    Diagnostic,
};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Default, PartialEq, Eq)]
struct Env {
    slots: BTreeMap<usize, Option<ValueInfo>>,
    storage: BTreeMap<usize, ValueInfo>,
    consumed: BTreeSet<(usize, String)>,
    absent: BTreeSet<usize>,
    /// Owned vector locals whose current length is proven zero: fresh from
    /// `vec_new`, or on the `None` edge of `vec_pop` (§2.3, L28). Any
    /// exclusive borrow, move or reassignment forgets the fact.
    empty: BTreeSet<usize>,
}

#[derive(Clone)]
struct Place {
    local: usize,
    path: Vec<usize>,
    spans: Vec<Span>,
    indirect: bool,
}

/// One half of a disjoint split: halves of one group with different sides
/// never overlap, and `origin` is the place the split operand borrowed.
#[derive(Clone)]
struct Split {
    group: usize,
    side: usize,
    origin: Reference,
}

#[derive(Clone)]
enum ReturnContract {
    Param { local: usize, path: Path },
    Static,
}

struct Checker<'a> {
    module_lines: &'a [usize],
    /// The checked function's rigid `<@r>` brand parameters (D056 unit 2a).
    brands: &'a [String],
    signatures: &'a [Function],
    result_members: &'a [Option<usize>],
    context: crate::records::SharedContext,
    result: &'a Ty,
    result_member: Option<usize>,
    return_source: Option<ReturnContract>,
    /// Per-leaf sources of a record result (D077), each with the local of
    /// its source parameter.
    return_leaves: Vec<(usize, crate::borrow::LeafSource)>,
    locals: &'a [(String, Span)],
    contract: &'a [crate::ownership::Leaf],
    storage_params: BTreeMap<usize, Ty>,
    /// Untracked roots of exclusive views of non-Copy vector elements, with
    /// the fixed element type each keeps on every exit (L21).
    element_roots: BTreeMap<usize, Ty>,
    /// Untracked roots of the halves of one exclusive split (D077): the
    /// split group, the side, and the split operand's canonical place.
    splits: BTreeMap<usize, Split>,
    mutable_storage: BTreeMap<usize, Ty>,
    types_only: bool,
    destructor_receiver: Option<usize>,
    loans: Vec<Reference>,
    origins: BTreeMap<usize, Reference>,
    next_loan: usize,
    liveness: Liveness,
    live: Live,
    env: Env,
    /// Per loop statement: the last entry state and the header it reached.
    loop_starts: BTreeMap<usize, (Env, Env)>,
    /// Value-producing match results declared so far (§2.6.1).
    results: BTreeMap<usize, ResultSlot>,
    /// Result types inferred from the arms in the ordinary type pass.
    result_types: BTreeMap<usize, Ty>,
    /// Results whose outermost match is being checked.
    open_results: BTreeSet<usize>,
    /// The first ordinary type pass, which infers unannotated results: arm
    /// values without a type of their own wait for the other arms.
    inference: bool,
    /// Default types of the waiting arm values, per result.
    result_defaults: BTreeMap<usize, Vec<(Ty, Span)>>,
    /// Results whose type the inference pass fixed; the second ordinary
    /// type pass checks every arm against it.
    settled: BTreeSet<usize>,
    /// Results settled by the integer defaults rather than by an arm value
    /// with a type of its own.
    defaulted: BTreeSet<usize>,
    /// Operand matches already inferred ahead of their full expression.
    provisional: BTreeSet<usize>,
    /// Operand matches being inferred ahead: only arm values with a type of
    /// their own settle them.
    ahead: BTreeSet<usize>,
    /// The agreed default type of an operand match inferred ahead without an
    /// arm value that has a type of its own.
    ahead_defaults: BTreeMap<usize, Ty>,
}

#[derive(Clone, Copy)]
struct ResultSlot {
    /// Bound by `let`: without any arm value it needs a type annotation.
    named: bool,
    /// No annotation or function result supplies the result type.
    inferred: bool,
    /// Some arm value waited for the type of the other arms.
    waiting: bool,
}

impl Checker<'_> {
    fn project(
        &self,
        root: &ValueInfo,
        path: &[Step],
        span: Span,
    ) -> Result<ValueInfo, Diagnostic> {
        let mut selected = root.clone();
        for step in path {
            let union = matches!(&selected.ty, Ty::Record(record) if record.is_union);
            if self.types_only && union {
                let (Ty::Record(record), Step::Field(index)) = (&selected.ty, step) else {
                    unreachable!("resolved union projection");
                };
                selected = ValueInfo::new(record.fields[*index].ty.clone());
            } else {
                selected = selected
                    .owned_projected(std::slice::from_ref(step))
                    .map(|(value, _)| value)
                    .ok_or_else(|| {
                        if union {
                            Diagnostic::error(
                                "E3013",
                                span,
                                "union member is not proven active and initialized",
                            )
                        } else {
                            Diagnostic::error(
                                "E3001",
                                span,
                                "projected storage is unavailable or uninitialized",
                            )
                        }
                    })?;
            }
        }
        Ok(selected)
    }

    fn stored_unchecked(&self, reference: &Reference, span: Span) -> Result<ValueInfo, Diagnostic> {
        let root = if reference.indirect {
            self.env.storage.get(&reference.local)
        } else {
            self.env
                .slots
                .get(&reference.local)
                .and_then(Option::as_ref)
        }
        .ok_or_else(|| Diagnostic::error("E3001", span, "borrowed storage is unavailable"))?;
        self.project(root, &reference.path, span)
    }

    fn stored(&self, reference: &Reference, span: Span) -> Result<ValueInfo, Diagnostic> {
        let value = self.stored_unchecked(reference, span)?;
        if value.initialized() {
            Ok(value)
        } else {
            Err(Diagnostic::error(
                "E3001",
                span,
                "borrowed storage is not fully initialized",
            ))
        }
    }

    fn write_stored(&mut self, reference: &Reference, value: ValueInfo) {
        let root = self
            .stored_root_mut(reference)
            .expect("initialized storage");
        root.set_owned(&reference.path, value, true);
        root.forget_copy_facts();
    }

    fn stored_root_mut(&mut self, reference: &Reference) -> Option<&mut ValueInfo> {
        if reference.indirect {
            self.env.storage.get_mut(&reference.local)
        } else {
            self.env
                .slots
                .get_mut(&reference.local)
                .and_then(Option::as_mut)
        }
    }

    /// Narrows the tagged payload for one outcome of a whole-condition tag
    /// test. Returns false when that outcome is impossible: the object is
    /// closed and fully initialized and the test rules out every member it
    /// can still hold (F0 uses the same rule; a partial or moved object never
    /// reaches this check because `stored` fails).
    fn refine_tag(&mut self, condition: &Expr, truth: bool) -> bool {
        let Some((tag, value, equal)) = crate::tagged::test(condition) else {
            return true;
        };
        let (local, path, indirect) = match &tag.kind {
            ExprKind::ReadPlace { local, path, .. } => (*local, path, false),
            ExprKind::ReadRef { local, path, .. } => (*local, path, true),
            _ => return true,
        };
        if path.is_empty() {
            return true;
        }
        let mut parent = self.canonical(local, path, indirect);
        let Some(Step::Field(tag_index)) = parent.path.pop() else {
            return true;
        };
        let Ok(object) = self.stored(&parent, tag.span) else {
            return true;
        };
        let Ty::Record(record) = &object.ty else {
            return true;
        };
        let Some(rule) = record
            .invariant
            .as_ref()
            .filter(|rule| rule.tag == tag_index)
        else {
            return true;
        };
        let selected = rule.members.get(&value).copied();
        let matches_branch = |member| (Some(member) == selected) == (equal == truth);
        let Some(original_payload) = object.projected(&[rule.payload]) else {
            return true;
        };
        if original_payload.union_excludes_all(matches_branch) {
            return false;
        }
        let Some(payload) = original_payload.restrict_union(matches_branch) else {
            return true;
        };
        parent.path.push(Step::Field(rule.payload));
        self.stored_root_mut(&parent)
            .expect("refined storage")
            .set_owned(&parent.path, payload.clone(), true);
        self.note_absent_tagged(&original_payload, &payload);
        true
    }

    /// The normal-true and normal-false states of a branch condition (§2.6,
    /// D031); `None` marks a result that no evaluation can produce. Tag
    /// tests may be combined with `!`, `&&` and `||`: `&&` refines its right
    /// operand on the left's true state, `||` on the left's false state, and
    /// the other result joins the reachable paths, as in F0. Stage 0 refines
    /// after evaluating the whole condition, so compound conditions are
    /// split only when no operand can move or write storage; otherwise only
    /// a whole-condition tag test refines.
    fn branch_states(&mut self, condition: &Expr, span: Span) -> (Option<Env>, Option<Env>) {
        let base = self.env.clone();
        let split = if side_effect_free(condition) {
            self.split_condition(condition, base.clone(), span)
                .ok()
                .filter(|(truthy, falsy)| truthy.is_some() || falsy.is_some())
        } else {
            None
        };
        let states = split.unwrap_or_else(|| {
            let mut refined = |truth| {
                self.env = base.clone();
                let _ = self.refine_tag(condition, truth);
                Some(std::mem::replace(&mut self.env, base.clone()))
            };
            (refined(true), refined(false))
        });
        self.env = base;
        states
    }

    fn split_condition(
        &mut self,
        condition: &Expr,
        env: Env,
        span: Span,
    ) -> Result<(Option<Env>, Option<Env>), Diagnostic> {
        match &condition.kind {
            ExprKind::Unary {
                op: UnaryOp::Not,
                value,
            } => {
                let (truthy, falsy) = self.split_condition(value, env, span)?;
                Ok((falsy, truthy))
            }
            ExprKind::Binary {
                op: BinaryOp::And,
                left,
                right,
            } => {
                let (left_true, left_false) = self.split_condition(left, env, span)?;
                let (truthy, right_false) = match left_true {
                    Some(env) => self.split_condition(right, env, span)?,
                    None => (None, None),
                };
                Ok((truthy, self.join_reachable(left_false, right_false, span)?))
            }
            ExprKind::Binary {
                op: BinaryOp::Or,
                left,
                right,
            } => {
                let (left_true, left_false) = self.split_condition(left, env, span)?;
                let (right_true, falsy) = match left_false {
                    Some(env) => self.split_condition(right, env, span)?,
                    None => (None, None),
                };
                Ok((self.join_reachable(left_true, right_true, span)?, falsy))
            }
            _ => match known_bool(condition) {
                Some(true) => Ok((Some(env), None)),
                Some(false) => Ok((None, Some(env))),
                None => {
                    self.env = env.clone();
                    let true_reachable = self.refine_tag(condition, true);
                    let truthy = std::mem::replace(&mut self.env, env);
                    let false_reachable = self.refine_tag(condition, false);
                    let falsy = self.env.clone();
                    Ok((
                        true_reachable.then_some(truthy),
                        false_reachable.then_some(falsy),
                    ))
                }
            },
        }
    }

    fn join_reachable(
        &self,
        a: Option<Env>,
        b: Option<Env>,
        span: Span,
    ) -> Result<Option<Env>, Diagnostic> {
        Ok(match (a, b) {
            (Some(a), Some(b)) => Some(self.join(a, b, span)?),
            (a, b) => a.or(b),
        })
    }

    fn note_absent_tagged(&mut self, before: &ValueInfo, selected: &ValueInfo) {
        let removed = before
            .origins()
            .difference(&selected.origins())
            .copied()
            .filter(|origin| case_member(&self.contract[*origin].path).is_some())
            .collect::<BTreeSet<_>>();
        if !removed.is_empty() {
            let live: BTreeSet<_> = self
                .env
                .slots
                .values()
                .flatten()
                .chain(self.env.storage.values())
                .flat_map(ValueInfo::origins)
                .collect();
            self.env.absent.extend(removed.difference(&live).copied());
        }
    }

    fn check_tagged_match(
        &mut self,
        value: &ValueInfo,
        operand: crate::tagged::MatchOperand,
        arms: &mut [Arm],
        span: Span,
    ) -> Result<bool, Diagnostic> {
        let record = operand.record();
        let rule = record.invariant.as_ref().expect("tagged match input");
        let patterns = rule.patterns.as_ref().ok_or_else(|| {
            Diagnostic::unsupported(span, "the tagged class has no public match table")
        })?;
        let borrowed = matches!(operand, crate::tagged::MatchOperand::Borrowed { .. });
        // A borrowed operand names existing storage. Each arm narrows that
        // storage in place and binds a reference derived from the operand loan.
        let (source, object) = if !borrowed {
            (None, value.clone())
        } else if self.types_only {
            let (Ty::SharedRef(inner) | Ty::MutRef(inner)) = &value.ty else {
                unreachable!("borrowed operand")
            };
            (None, ValueInfo::new(*inner.clone()))
        } else {
            let source = value.reference.clone().expect("borrowed match provenance");
            if source.indirect && !self.env.storage.contains_key(&source.local) {
                return Err(Diagnostic::unsupported(
                    span,
                    "borrowed match needs tracked storage behind the reference",
                ));
            }
            let object = self.stored(&source, span)?;
            (Some(source), object)
        };
        let original = self.env.clone();
        let mut remaining = object
            .tagged_members()
            .expect("checked initialized tagged value");
        let mut normal = Vec::new();
        for arm in arms {
            let member = if let Some((case, with_payload)) = arm.pattern.member_name() {
                let member = *patterns.get(case).ok_or_else(|| {
                    Diagnostic::error("E2004", arm.span, format!("unknown match case '{case}'"))
                })?;
                if !with_payload && *rule.payload_type(record, member) != Ty::Unit {
                    return Err(Diagnostic::error(
                        "E2004",
                        arm.span,
                        "a non-void case requires a payload binding or '_'",
                    ));
                }
                Some(member)
            } else {
                None
            };
            if let (true, Some(_), Some(member)) = (borrowed, arm.pattern.local(), member) {
                if !rule.payload_type(record, member).has_storage() {
                    return Err(Diagnostic::unsupported(
                        arm.span,
                        "borrowing a zero-storage case payload requires later address rules",
                    ));
                }
            }
            if self.types_only {
                self.env = original.clone();
                if let (Some(local), Some(member)) = (arm.pattern.local(), member) {
                    self.env
                        .slots
                        .insert(local, Some(ValueInfo::new(operand.binding_type(member))));
                }
                self.block(&mut arm.body)?;
                continue;
            }
            arm.members = match member {
                Some(member) => remaining
                    .remove(&member)
                    .then_some(member)
                    .into_iter()
                    .collect(),
                None => std::mem::take(&mut remaining).into_iter().collect(),
            };
            arm.reachable = !arm.members.is_empty();
            for member in &arm.members {
                self.env = original.clone();
                let mut selected = object.clone();
                selected.restrict_tagged(&BTreeSet::from([*member]));
                if let Some(source) = &source {
                    self.stored_root_mut(source)
                        .expect("borrowed match storage")
                        .set_owned(&source.path, selected.clone(), true);
                    self.note_absent_tagged(&object, &selected);
                    if let Some(local) = arm.pattern.local() {
                        // The binding reborrows the operand loan, so the whole
                        // variant stays borrowed for as long as the binding lives.
                        let mut reference = source.clone();
                        reference.parents.insert(source.id);
                        reference
                            .path
                            .extend([Step::Field(rule.payload), Step::Field(*member)]);
                        reference.id = self.next_loan;
                        self.next_loan += 1;
                        self.origins.insert(reference.id, reference.clone());
                        let mut binding = ValueInfo::new(operand.binding_type(*member));
                        binding.reference = Some(reference);
                        self.env.slots.insert(local, Some(binding));
                    }
                } else {
                    self.note_absent_tagged(&object, &selected);
                    if let Some(local) = arm.pattern.local() {
                        let payload = selected
                            .take(&[rule.payload, *member])
                            .expect("checked active member");
                        self.env.slots.insert(local, Some(payload));
                    }
                    self.drop_value(&selected, arm.span, "remaining match value")?;
                }
                if self.block(&mut arm.body)? {
                    if let Some(local) = arm.pattern.local() {
                        if let Some(payload) = self.env.slots.remove(&local).flatten() {
                            self.drop_value(&payload, arm.span, "case payload at arm exit")?;
                        }
                    }
                    normal.push(self.env.clone());
                }
            }
        }
        if self.types_only {
            self.env = original;
            return Ok(true);
        }
        if !remaining.is_empty() {
            return Err(Diagnostic::error(
                "E2004",
                span,
                "match does not cover all reachable tagged cases",
            ));
        }
        self.join_match_arms(normal, span)
    }

    /// R3-F11: an enclosing loop re-enters an inner loop once per round of
    /// its own fixpoint. When the new entry only widens the previous one,
    /// start from the previous header joined with it, so nested loops do not
    /// recompute every inner fixpoint from scratch. The result is still a
    /// header that covers the entry and is closed under the body.
    fn warm_header(&self, point: usize, entry: &Env, span: Span) -> Env {
        if self.types_only {
            return entry.clone();
        }
        self.loop_starts
            .get(&point)
            .filter(|(previous, _)| {
                self.join(previous.clone(), entry.clone(), span)
                    .is_ok_and(|joined| joined == *entry)
            })
            .and_then(|(_, header)| self.join(header.clone(), entry.clone(), span).ok())
            .unwrap_or_else(|| entry.clone())
    }

    fn join_match_arms(&mut self, normal: Vec<Env>, span: Span) -> Result<bool, Diagnostic> {
        let mut iter = normal.into_iter();
        let Some(mut joined) = iter.next() else {
            return Ok(false);
        };
        for other in iter {
            joined = self.join(joined, other, span)?;
        }
        self.env = joined;
        Ok(true)
    }
    /// L58: moving an input identity into a borrowed vector or one of its
    /// elements (stash / enqueue) is not illegal, but its route needs a
    /// container destination summary that Stage 0 does not have yet.
    fn no_container_destination(value: &ValueInfo, span: Span) -> Result<(), Diagnostic> {
        if value.origins().is_empty() {
            return Ok(());
        }
        Err(Diagnostic::unsupported(
            span,
            "moving an input into borrowed container storage needs a container destination summary (L58)",
        ))
    }
    fn complete_storage(
        &self,
        reference: &Reference,
        expected: &Ty,
        span: Span,
    ) -> Result<(), Diagnostic> {
        if reference.indirect
            && reference.path.is_empty()
            && self.destructor_receiver == Some(reference.local)
        {
            return Err(Diagnostic::error(
                "E3012",
                span,
                "a destructor cannot transfer its whole receiver out of storage",
            ));
        }
        if expected.copyable()
            && reference.indirect
            && !self.env.storage.contains_key(&reference.local)
        {
            return Ok(());
        }
        if !expected.copyable()
            && reference.indirect
            && !self.storage_params.contains_key(&reference.local)
            && !self.element_roots.contains_key(&reference.local)
        {
            if !expected.has_linear() {
                return Err(Diagnostic::unsupported(
                    span,
                    "opaque affine borrowed storage needs a later complete-type interface",
                ));
            }
            return Err(Diagnostic::error("E2011", span,
                "whole-storage transfer requires an ownership summary for the enclosing borrowed parameter"));
        }
        let actual = self.stored(reference, span)?;
        if !actual.ty.widened().same_shape(&expected.widened()) {
            return Err(Diagnostic::error(
                "E2001",
                span,
                "whole-storage transfer requires the complete referent type and capabilities",
            ));
        }
        Ok(())
    }
    fn canonical(&self, local: usize, path: &[usize], indirect: bool) -> Reference {
        if indirect {
            let root = self.env.slots[&local].as_ref().unwrap();
            let mut result = root.reference.clone().expect("reference provenance");
            result.path.extend(path.iter().copied().map(Step::Field));
            result
        } else {
            Reference {
                local,
                path: path.iter().copied().map(Step::Field).collect(),
                indirect: false,
                exclusive: false,
                is_static: false,
                id: usize::MAX,
                parents: BTreeSet::new(),
            }
        }
    }
    fn register_loan(&mut self, mut reference: Reference, exclusive: bool) -> Reference {
        if reference.is_static {
            debug_assert!(!exclusive, "static provenance cannot become exclusive");
            return Reference::static_ref();
        }
        if reference.id != usize::MAX {
            reference.parents.insert(reference.id);
        }
        reference.id = self.next_loan;
        self.next_loan += 1;
        reference.exclusive = exclusive;
        self.origins.insert(reference.id, reference.clone());
        self.loans.push(reference.clone());
        reference
    }

    /// Install the two halves of one disjoint split into `value` at the
    /// given field paths. Each half is an untracked root reborrowing
    /// `source`, so the halves never overlap each other while the source
    /// stays frozen; the source place is kept for return checks.
    fn split(&mut self, value: &mut ValueInfo, outputs: &[Vec<usize>; 2], source: &Reference) {
        let group = self.next_loan;
        for (side, output) in outputs.iter().enumerate() {
            let mut reference = source.clone();
            reference.local = usize::MAX - self.next_loan;
            reference.path.clear();
            reference.indirect = true;
            self.splits.insert(
                reference.local,
                Split {
                    group,
                    side,
                    origin: source.clone(),
                },
            );
            let mut half = value.projected(output).expect("split half");
            half.reference = Some(self.register_loan(reference, true));
            value.fill(output, half);
        }
    }
    /// The place a reference finally borrows and the split halves on the
    /// way there, innermost first.
    fn split_origin<'r>(
        &'r self,
        mut reference: &'r Reference,
    ) -> (&'r Reference, Vec<(usize, usize)>) {
        let mut chain = Vec::new();
        while let Some(split) = self.splits.get(&reference.local) {
            chain.push((split.group, split.side));
            reference = &split.origin;
        }
        (reference, chain)
    }

    /// Keep every reference inside an evaluated value active until the
    /// enclosing operation completes: a leaf read as an operand still locks
    /// its source while later operands are evaluated (§3.3, D077).
    fn hold(&mut self, value: &ValueInfo) {
        if !self.types_only {
            self.loans.extend(value.references().into_iter().cloned());
        }
    }

    fn active_loans(&self) -> Vec<&Reference> {
        let mut ids = BTreeSet::new();
        for (local, path) in self.live.places() {
            if let Some(value) = self.env.slots.get(&local).and_then(Option::as_ref) {
                for reference in value.references_at(path) {
                    ids.insert(reference.id);
                    ids.extend(&reference.parents);
                }
            }
        }
        for reference in &self.loans {
            ids.insert(reference.id);
            ids.extend(&reference.parents);
        }
        ids.iter().filter_map(|id| self.origins.get(id)).collect()
    }
    fn invalidate(&mut self, reference: &Reference, opaque_write: bool) {
        if self.types_only || !reference.exclusive {
            return;
        }
        if !reference.indirect {
            self.env.empty.remove(&reference.local);
        }
        if reference.indirect && !self.env.storage.contains_key(&reference.local) {
            return;
        }
        let root = if reference.indirect {
            self.env.storage.get_mut(&reference.local)
        } else {
            self.env
                .slots
                .get_mut(&reference.local)
                .and_then(Option::as_mut)
        }
        .expect("borrowed owner");
        let (mut selected, _) = root
            .owned_projected(&reference.path)
            .expect("borrowed place");
        if opaque_write {
            selected.forget_mutation_facts();
        } else {
            selected.forget_copy_facts();
        }
        root.set_owned(&reference.path, selected, true);
        root.forget_copy_facts();
    }
    fn overlap_extent<'a>(&self, reference: &'a Reference) -> &'a [Step] {
        let Some(root) = self
            .env
            .slots
            .get(&reference.local)
            .and_then(Option::as_ref)
        else {
            return &reference.path;
        };
        let mut ty = &root.ty;
        if reference.indirect {
            let (Ty::SharedRef(inner) | Ty::MutRef(inner)) = ty else {
                // A slice parameter is a root without projections.
                return &reference.path;
            };
            ty = inner;
        }
        for (offset, step) in reference.path.iter().enumerate() {
            ty = match (ty, step) {
                (Ty::Record(record), Step::Field(_)) if record.is_union => {
                    return &reference.path[..offset];
                }
                (Ty::Record(record), Step::Field(index)) => &record.fields[*index].ty,
                (Ty::Owned(item), Step::HeapPayload) => item,
                _ => unreachable!("resolved borrow path"),
            };
        }
        &reference.path
    }

    fn access(
        &self,
        local: usize,
        path: &[usize],
        indirect: bool,
        write: bool,
        span: Span,
    ) -> Result<(), Diagnostic> {
        if self.types_only {
            return Ok(());
        }
        let target = self.canonical(local, path, indirect);
        let extent = self.overlap_extent(&target);
        if self.active_loans().iter().any(|loan| {
            loan.id != target.id
                && !target.parents.contains(&loan.id)
                && loan.local == target.local
                && loan.indirect == target.indirect
                && (write || loan.exclusive)
                && {
                    let loan_extent = self.overlap_extent(loan);
                    loan_extent.starts_with(extent) || extent.starts_with(loan_extent)
                }
        }) {
            return Err(Diagnostic::error(
                "E3006",
                span,
                "access conflicts with an active borrow or reborrow",
            ));
        }
        Ok(())
    }
    fn writable(&self, local: usize, indirect: bool, span: Span) -> Result<(), Diagnostic> {
        let allowed = if indirect {
            self.env
                .slots
                .get(&local)
                .and_then(Option::as_ref)
                .is_some_and(|v| matches!(v.ty, Ty::MutRef(_)))
        } else {
            self.mutable_storage.contains_key(&local)
        };
        if allowed {
            Ok(())
        } else {
            Err(Diagnostic::error(
                "E2007",
                span,
                "mutable access requires a mutable owner or an exclusive reference",
            ))
        }
    }
    fn check_field_access(
        &self,
        local: usize,
        path: &[usize],
        indirect: bool,
        access: Access,
        span: Span,
    ) -> Result<(), Diagnostic> {
        if path.is_empty() {
            return Ok(());
        }
        let mut ty = &self
            .env
            .slots
            .get(&local)
            .and_then(Option::as_ref)
            .ok_or_else(|| Diagnostic::error("E3001", span, "field access after whole-value move"))?
            .ty;
        if indirect {
            let (Ty::SharedRef(inner) | Ty::MutRef(inner)) = ty else {
                unreachable!()
            };
            ty = inner;
        }
        visibility::projection(self.module_lines, ty, path, access, span)
    }

    fn storage_type(&self, local: usize, path: &[usize], indirect: bool) -> Ty {
        let root = &self.env.slots[&local].as_ref().unwrap().ty;
        let mut ty = if indirect {
            let (Ty::SharedRef(inner) | Ty::MutRef(inner)) = root else {
                unreachable!()
            };
            inner.as_ref()
        } else {
            self.mutable_storage.get(&local).unwrap_or(root)
        };
        for index in path {
            let Ty::Record(record) = ty else {
                unreachable!()
            };
            ty = &record.fields[*index].ty;
        }
        ty.clone()
    }
    /// Ordinary assignment to a non-Copy field (§2.3.1): evaluate the new
    /// value, then drop the old one if it is still initialized and store the
    /// new value in the fixed location. A moved-out field is simply refilled;
    /// a live old value that cannot be dropped is rejected (E3002).
    fn store_owned(
        &mut self,
        local: usize,
        path: &[usize],
        indirect: bool,
        value: &mut Expr,
        storage: &Ty,
        span: Span,
    ) -> Result<(), Diagnostic> {
        if !storage.droppable()
            && !storage.has_linear()
            && !crate::destruction::needs_cleanup(storage)
        {
            return Err(Diagnostic::unsupported(
                span,
                "non-Copy replacement requires owned storage summaries",
            ));
        }
        let (field, parent) = path.split_last().expect("field store path");
        if self.path_crosses_union(local, parent, indirect) {
            return Err(Diagnostic::unsupported(
                span,
                "non-Copy stores below a union member are not implemented",
            ));
        }
        self.store_parent(local, parent, indirect, span)?;
        self.writable(local, indirect, span)?;
        let mut replacement = self.expr(value, Some(storage))?;
        // The right-hand side can move an ancestor; it must still exist.
        self.store_parent(local, parent, indirect, span)?;
        self.access(local, path, indirect, true, span)?;
        if self.types_only {
            return Ok(());
        }
        replacement.forget_copy_facts();
        if indirect {
            // Storage behind a borrow is never partially moved.
            let reference = self.canonical(local, path, true);
            let tracked = !reference.indirect || self.env.storage.contains_key(&reference.local);
            let old = if tracked {
                self.stored_unchecked(&reference, span)?
            } else {
                ValueInfo::new(storage.clone())
            };
            self.drop_value(&old, span, "old field value")?;
            if tracked {
                self.write_stored(&reference, replacement);
            }
            return Ok(());
        }
        let parent_steps: Path = parent.iter().copied().map(Step::Field).collect();
        let root = self.env.slots[&local].as_ref().expect("checked owner");
        if let Some(old) = self.project(root, &parent_steps, span)?.member(*field) {
            self.drop_value(&old, span, "old field value")?;
        }
        let root = self.env.slots.get_mut(&local).unwrap().as_mut().unwrap();
        root.fill(path, replacement);
        Ok(())
    }

    /// Every ancestor of a stored field must be present; the field itself
    /// may have been moved out.
    fn store_parent(
        &self,
        local: usize,
        parent: &[usize],
        indirect: bool,
        span: Span,
    ) -> Result<(), Diagnostic> {
        if indirect {
            return self.selected(local, parent, true, span).map(|_| ());
        }
        let root = self
            .env
            .slots
            .get(&local)
            .and_then(Option::as_ref)
            .ok_or_else(|| Diagnostic::error("E3001", span, "assignment into a moved value"))?;
        let steps: Path = parent.iter().copied().map(Step::Field).collect();
        self.project(root, &steps, span).map(|_| ())
    }

    fn path_crosses_union(&self, local: usize, parent: &[usize], indirect: bool) -> bool {
        (0..=parent.len()).any(|end| {
            matches!(
                self.storage_type(local, &parent[..end], indirect),
                Ty::Record(record) if record.is_union
            )
        })
    }
    fn selected(
        &self,
        local: usize,
        path: &[usize],
        indirect: bool,
        span: Span,
    ) -> Result<ValueInfo, Diagnostic> {
        let root = self
            .env
            .slots
            .get(&local)
            .and_then(Option::as_ref)
            .ok_or_else(|| Diagnostic::error("E3001", span, "borrow or read after move"))?;
        let steps: Path = path.iter().copied().map(Step::Field).collect();
        let selected = if indirect {
            let (Ty::SharedRef(inner) | Ty::MutRef(inner)) = &root.ty else {
                unreachable!()
            };
            if !self.types_only {
                let reference = self.canonical(local, path, true);
                if !reference.is_static
                    && (!reference.indirect || self.env.storage.contains_key(&reference.local))
                {
                    return self.stored(&reference, span);
                }
            }
            self.project(&ValueInfo::new(*inner.clone()), &steps, span)?
        } else {
            self.project(root, &steps, span)?
        };
        if selected.initialized() {
            Ok(selected)
        } else {
            Err(Diagnostic::error(
                "E3001",
                span,
                "borrow or read of an uninitialized place",
            ))
        }
    }
    fn hint(&self, expr: &Expr) -> Option<Ty> {
        self.typed_hint(expr, true)
    }
    /// The type an expression has without its context. Without `defaults`,
    /// a generic call whose type parameters only an unsuffixed literal fixes
    /// has no type yet (§2.7).
    fn typed_hint(&self, expr: &Expr, defaults: bool) -> Option<Ty> {
        match &expr.kind {
            ExprKind::Unit => Some(Ty::Unit),
            ExprKind::Vector { op, element, args } => {
                if *op == crate::vector::Op::SetExit {
                    return Some(Ty::Unit);
                }
                if *op == crate::vector::Op::ArgCount {
                    return Some(Ty::Int(IntTy::Usize));
                }
                let item = match element {
                    Some(item) => item.as_ref().clone(),
                    None => crate::vector::operand_item(
                        *op,
                        &self.typed_hint(args.first()?, defaults)?,
                    )?
                    .clone(),
                };
                if *op == crate::vector::Op::NewIn {
                    let Ty::ArenaHandle(brand) = self.typed_hint(args.first()?, defaults)? else {
                        return None;
                    };
                    return Some(Ty::Vector(Box::new(item), Some(brand)));
                }
                if *op == crate::vector::Op::SliceSplitMut {
                    return crate::vector::split_result(&item, &self.context, expr.span).ok();
                }
                Some(op.result(&item))
            }
            ExprKind::Alloc {
                op: crate::alloc::Op::ArenaHandle,
                args,
            } => match self.typed_hint(args.first()?, defaults)? {
                Ty::SharedRef(inner) | Ty::MutRef(inner) => match *inner {
                    Ty::Arena(brand) => Some(Ty::ArenaHandle(brand)),
                    _ => None,
                },
                _ => None,
            },
            ExprKind::Alloc { op, .. } => Some(op.result(expr.span)),
            ExprKind::HeapReserve(item) => Some(crate::heap::reserve_type(item)),
            ExprKind::HeapInit { slot, .. } => match self.typed_hint(slot, defaults)? {
                Ty::HeapSlot(item) => Some(Ty::Owned(item)),
                _ => None,
            },
            ExprKind::HeapTake(owner) => match self.typed_hint(owner, defaults)? {
                Ty::Owned(item) => Some(*item),
                _ => None,
            },
            ExprKind::HeapBorrow { owner, mutable } => {
                let (Ty::SharedRef(handle) | Ty::MutRef(handle)) =
                    self.typed_hint(owner, defaults)?
                else {
                    return None;
                };
                let Ty::Owned(item) = *handle else {
                    return None;
                };
                Some(if *mutable {
                    Ty::MutRef(item)
                } else {
                    Ty::SharedRef(item)
                })
            }
            ExprKind::Record { record, .. } => Some(Ty::Record(record.clone())),
            ExprKind::Field { value, name, .. } => {
                let mut ty = self.typed_hint(value, defaults)?;
                if let Ty::SharedRef(inner) | Ty::MutRef(inner) = ty {
                    ty = *inner;
                }
                let Ty::Record(record) = ty else {
                    return None;
                };
                Some(record.projected_type(record.projections.get(name)?).clone())
            }
            ExprKind::ReadPlace { local, path, .. } => self
                .env
                .slots
                .get(local)?
                .as_ref()?
                .projected(path)
                .map(|value| value.ty),
            ExprKind::Read { local, .. } => {
                self.env.slots.get(local)?.as_ref().map(|v| v.ty.clone())
            }
            ExprKind::ReadRef { local, path, .. } => self
                .selected(*local, path, true, expr.span)
                .ok()
                .map(|v| v.ty),
            ExprKind::Deref(value) => match self.typed_hint(value, defaults)? {
                Ty::SharedRef(inner) | Ty::MutRef(inner) => Some(*inner),
                _ => None,
            },
            ExprKind::Call {
                function,
                types,
                args,
            } => {
                let f = &self.signatures[*function];
                if f.generics.is_empty() && f.brands.is_empty() {
                    return Some(f.result.clone());
                }
                let hints: Vec<_> = args.iter().map(|a| self.typed_hint(a, defaults)).collect();
                let instantiated;
                let f = if f.generics.is_empty() {
                    f
                } else {
                    let defaults: Vec<_> = if defaults {
                        args.iter().map(|arg| self.default_hint(arg)).collect()
                    } else {
                        vec![None; args.len()]
                    };
                    let types =
                        crate::generics::infer(f, types, &hints, &defaults, None, expr.span)
                            .ok()?;
                    instantiated =
                        crate::generics::signature(f, &types, expr.span, &self.context).ok()?;
                    &instantiated
                };
                if f.brands.is_empty() {
                    return Some(f.result.clone());
                }
                // A nested call's result names the caller's brands, never the
                // callee's own rigid parameters.
                Some(Self::bind_brands(f, &hints, expr.span).ok()?.result)
            }
            ExprKind::Some(e) => Some(Ty::Option(
                Box::new(self.typed_hint(e, defaults)?),
                Cases::SOME,
            )),
            ExprKind::Borrow(e) => Some(Ty::SharedRef(Box::new(self.typed_hint(e, defaults)?))),
            ExprKind::BorrowMut(e) => {
                let place = self.place(e).ok()??;
                self.env.slots.get(&place.local)?.as_ref()?;
                Some(Ty::MutRef(Box::new(self.storage_type(
                    place.local,
                    &place.path,
                    place.indirect,
                ))))
            }
            ExprKind::BorrowPlace {
                local,
                path,
                indirect,
                mutable,
                ..
            } => {
                let selected = self.selected(*local, path, *indirect, expr.span).ok()?;
                Some(if *mutable {
                    Ty::MutRef(Box::new(self.storage_type(*local, path, *indirect)))
                } else {
                    Ty::SharedRef(Box::new(selected.ty))
                })
            }
            ExprKind::Integer {
                suffix: Some(kind), ..
            } => Some(Ty::Int(*kind)),
            ExprKind::Boolean(_) => Some(Ty::Bool),
            ExprKind::ByteString(_) => Some(Ty::Slice(Box::new(Ty::Int(IntTy::U8)))),
            ExprKind::Unary {
                op: UnaryOp::Cast(kind),
                ..
            } => Some(Ty::Int(*kind)),
            ExprKind::Unary { value, .. } => self.typed_hint(value, defaults),
            ExprKind::Binary { op, left, right } if !op.comparison() && !op.logical() => self
                .typed_hint(left, defaults)
                .or_else(|| self.typed_hint(right, defaults)),
            ExprKind::Binary { .. } => Some(Ty::Bool),
            ExprKind::Hoisted { value, .. } => self.typed_hint(value, defaults),
            ExprKind::MatchValue(value) => {
                let local = value.local();
                if let StmtKind::Declare {
                    annotation: Some(ty),
                    ..
                } = &value.declare.kind
                {
                    return Some(ty.clone());
                }
                if !defaults && self.defaulted.contains(&local) {
                    return None;
                }
                self.result_types.get(&local).cloned()
            }
            _ => None,
        }
    }
    fn default_hint(&self, expr: &Expr) -> Option<Ty> {
        match &expr.kind {
            ExprKind::Integer { suffix: None, .. } => Some(Ty::Int(IntTy::I32)),
            ExprKind::Unary { value, .. } => self.default_hint(value),
            ExprKind::Some(value) => {
                Some(Ty::Option(Box::new(self.default_hint(value)?), Cases::SOME))
            }
            ExprKind::Binary { op, left, right } if !op.comparison() && !op.logical() => {
                self.default_hint(left).or_else(|| self.default_hint(right))
            }
            ExprKind::Hoisted { value, .. } => self.default_hint(value),
            ExprKind::MatchValue(value) => self.ahead_defaults.get(&value.local()).cloned(),
            _ => None,
        }
    }
    fn expect(
        &self,
        mut value: ValueInfo,
        expected: Option<&Ty>,
        span: Span,
    ) -> Result<ValueInfo, Diagnostic> {
        if let Some(expected) = expected {
            if !value.ty.fits(expected) {
                if value.ty.mentions_arena() || expected.mentions_arena() {
                    return Err(Diagnostic::error(
                        "E2018",
                        span,
                        format!(
                            "expected {expected}, found {}: distinct region identities cannot replace each other",
                            value.ty
                        ),
                    ));
                }
                let (mut wanted, mut found) = (expected.to_string(), value.ty.to_string());
                // Transparent template instances share a name; show the shapes.
                if wanted == found {
                    (wanted, found) = (expected.shape(), value.ty.shape());
                }
                return Err(Diagnostic::error(
                    "E2001",
                    span,
                    format!("expected {wanted}, found {found}"),
                ));
            }
            // A `&mut T` used where `&T` is expected is a shared reference from
            // here on: it can be copied and no longer grants writes. Its loan
            // keeps the original exclusive borrow.
            if let (Ty::MutRef(inner), Ty::SharedRef(_)) = (&value.ty, expected) {
                value.ty = Ty::SharedRef(inner.clone());
            }
        }
        Ok(value)
    }
    /// D056 unit 2b / §3.7 lease: region `arena` (brand `brand`) is about to
    /// be moved, reset or destroyed. A handle-branded local that is still
    /// used afterwards, or still has an implicit cleanup pending, keeps the
    /// region in place. `spared` lists locals already destroyed before it.
    fn check_lease(
        &self,
        arena: usize,
        brand: &Brand,
        live_after: Option<&Live>,
        spared: &BTreeSet<usize>,
        span: Span,
        action: &str,
    ) -> Result<(), Diagnostic> {
        if self.types_only {
            return Ok(());
        }
        for (local, slot) in &self.env.slots {
            let Some(value) = slot else { continue };
            if *local == arena || spared.contains(local) || !value.ty.leases(brand) {
                continue;
            }
            let pending = crate::destruction::needs_cleanup(&value.ty);
            if pending || live_after.is_none_or(|live| live.contains(*local)) {
                return Err(Diagnostic::error(
                    "E3006",
                    span,
                    format!(
                        "cannot {action} '{}': '{}' still uses its backing storage through ArenaHandle<{brand}>",
                        self.locals[arena].0, self.locals[*local].0
                    ),
                ));
            }
        }
        // A slice or element view of a region vector carries no brand but
        // keeps a loan on the vector, which reads the region's chunks.
        for reference in self.active_loans() {
            if spared.contains(&reference.local) {
                continue;
            }
            if let Some(Some(value)) = self.env.slots.get(&reference.local) {
                if value.ty.leases(brand) {
                    return Err(Diagnostic::error(
                        "E3006",
                        span,
                        format!(
                            "cannot {action} '{}': a live borrow of '{}' still reads its backing storage",
                            self.locals[arena].0, self.locals[reference.local].0
                        ),
                    ));
                }
            }
        }
        Ok(())
    }
    fn drop_value(&self, value: &ValueInfo, span: Span, name: &str) -> Result<(), Diagnostic> {
        if self.types_only || value.droppable() {
            Ok(())
        } else {
            Err(Diagnostic::error(
                "E3002",
                span,
                format!(
                    "cannot discard {name}: {} still carries a linear obligation",
                    value.ty
                ),
            ))
        }
    }
    fn read_borrowed(&self, ty: &Ty, exclusive: bool, span: Span) -> Result<(), Diagnostic> {
        if ty.copyable() {
            Ok(())
        } else if !exclusive {
            // This is a static access restriction, independent of whether the
            // expression runs or creates any live ownership obligation.
            Err(Diagnostic::error(
                "E3005",
                span,
                "cannot move a non-Copy value through a shared reference",
            ))
        } else if self.types_only {
            Ok(())
        } else {
            Err(Diagnostic::unsupported(
                span,
                "moving from an exclusive reference requires borrowed storage summaries and restoration",
            ))
        }
    }
    fn place(&self, expr: &Expr) -> Result<Option<Place>, Diagnostic> {
        match &expr.kind {
            ExprKind::Read { local, .. } => Ok(Some(Place {
                local: *local,
                path: Vec::new(),
                spans: vec![expr.span],
                indirect: false,
            })),
            ExprKind::Deref(value) => {
                let Some(mut place) = self.place(value)? else {
                    return Ok(None);
                };
                let selected =
                    self.selected(place.local, &place.path, place.indirect, expr.span)?;
                if !matches!(selected.ty, Ty::SharedRef(_) | Ty::MutRef(_)) {
                    return Err(Diagnostic::error(
                        "E2001",
                        expr.span,
                        "dereference requires a reference",
                    ));
                }
                // A shared reference stored in a record field is a Copy
                // value: `*v.a` reads it and dereferences the copy.
                if !place.path.is_empty()
                    && !place.indirect
                    && matches!(selected.ty, Ty::SharedRef(_))
                {
                    return Ok(None);
                }
                if !place.path.is_empty() || place.indirect {
                    return Err(Diagnostic::unsupported(
                        expr.span,
                        "nested reference places are not implemented",
                    ));
                }
                place.indirect = true;
                place.spans.push(expr.span);
                Ok(Some(place))
            }
            ExprKind::Field { value, name, .. } => {
                let Some(mut place) = self.place(value)? else {
                    return Ok(None);
                };
                let root = self
                    .env
                    .slots
                    .get(&place.local)
                    .and_then(Option::as_ref)
                    .ok_or_else(|| {
                        Diagnostic::error("E3001", expr.span, "field access after whole-value move")
                    })?;
                let mut ty = &root.ty;
                if let Ty::SharedRef(inner) | Ty::MutRef(inner) = ty {
                    place.indirect = true;
                    ty = inner;
                }
                for index in &place.path {
                    let Ty::Record(record) = ty else {
                        unreachable!()
                    };
                    ty = &record.fields[*index].ty;
                }
                let Ty::Record(record) = ty else {
                    return Err(Diagnostic::error(
                        "E2008",
                        expr.span,
                        "field access requires a record",
                    ));
                };
                let extension = record.projections.get(name).ok_or_else(|| {
                    Diagnostic::error("E2008", expr.span, format!("unknown field '{name}'"))
                })?;
                place.path.extend(extension);
                place.spans.push(expr.span);
                Ok(Some(place))
            }
            _ => Ok(None),
        }
    }
    fn alloc_operation(
        &mut self,
        op: crate::alloc::Op,
        args: &mut [Expr],
        span: Span,
    ) -> Result<ValueInfo, Diagnostic> {
        use crate::alloc::Op;
        let before = self.loans.len();
        match op {
            Op::Global | Op::ArenaNew => {}
            Op::ArenaHandle => {
                let hint = self.hint(&args[0]);
                let target = self.expr(&mut args[0], hint.as_ref())?;
                let (Ty::SharedRef(inner) | Ty::MutRef(inner)) = &target.ty else {
                    return Err(Diagnostic::error(
                        "E2001",
                        span,
                        "arena_handle requires &Arena<@r>",
                    ));
                };
                let Ty::Arena(brand) = inner.as_ref() else {
                    return Err(Diagnostic::error(
                        "E2001",
                        span,
                        "arena_handle requires &Arena<@r>",
                    ));
                };
                let brand = brand.clone();
                self.loans.truncate(before);
                return Ok(ValueInfo::new(Ty::ArenaHandle(brand)));
            }
            Op::ArenaReset => {
                let hint = self.hint(&args[0]);
                let target = self.expr(&mut args[0], hint.as_ref())?;
                if !matches!(target.ty, Ty::Arena(_)) {
                    return Err(Diagnostic::error(
                        "E2001",
                        span,
                        "arena_reset requires an owned Arena<@r>",
                    ));
                }
            }
            Op::LayoutValid => {
                self.expr(&mut args[0], Some(&Ty::Int(IntTy::Usize)))?;
                self.expr(&mut args[1], Some(&Ty::Int(IntTy::Usize)))?;
            }
            Op::BlockAlloc => {
                self.expr(&mut args[0], Some(&Ty::GlobalAlloc))?;
                self.expr(&mut args[1], Some(&Ty::Int(IntTy::Usize)))?;
                self.expr(&mut args[2], Some(&Ty::Int(IntTy::Usize)))?;
            }
            Op::BlockTryGrow => {
                let target = self.expr(&mut args[0], Some(&Ty::MutRef(Box::new(Ty::Block))))?;
                if !matches!(target.ty, Ty::MutRef(ref inner) if **inner == Ty::Block) {
                    return Err(Diagnostic::error(
                        "E2007",
                        span,
                        "block_try_grow requires &mut Block<Global>",
                    ));
                }
                self.expr(&mut args[1], Some(&Ty::Int(IntTy::Usize)))?;
                self.expr(&mut args[2], Some(&Ty::Int(IntTy::Usize)))?;
            }
            Op::BlockDealloc => {
                self.expr(&mut args[0], Some(&Ty::Block))?;
            }
            Op::BlockSize | Op::BlockAlign => {
                let hint = Some(Ty::SharedRef(Box::new(Ty::Block)));
                let target = self.expr(&mut args[0], hint.as_ref())?;
                if !matches!(
                    target.ty,
                    Ty::SharedRef(ref inner) | Ty::MutRef(ref inner) if **inner == Ty::Block
                ) {
                    return Err(Diagnostic::error(
                        "E2001",
                        span,
                        format!("{} requires &Block<Global>", op.name()),
                    ));
                }
            }
        }
        self.loans.truncate(before);
        Ok(ValueInfo::new(op.result(span)))
    }

    fn vector_operation(
        &mut self,
        op: crate::vector::Op,
        element: Option<&Ty>,
        args: &mut [Expr],
        span: Span,
    ) -> Result<ValueInfo, Diagnostic> {
        use crate::vector::Op;
        if op == Op::SetExit {
            self.expr(&mut args[0], Some(&Ty::Int(IntTy::U8)))?;
            return Ok(ValueInfo::new(Ty::Unit));
        }
        if op == Op::ArgCount {
            return Ok(ValueInfo::new(Ty::Int(IntTy::Usize)));
        }
        if op == Op::IntoEmpty {
            let proven = match args[0].kind {
                ExprKind::Read { local, .. } => self.env.empty.contains(&local),
                _ => false,
            };
            let hint = self.hint(&args[0]);
            let owner = self.expr(&mut args[0], hint.as_ref())?;
            if !matches!(owner.ty, Ty::Vector(..)) {
                return Err(Diagnostic::error(
                    "E2001",
                    span,
                    "vec_into_empty requires an owned Vec",
                ));
            }
            if !self.types_only && !proven {
                return Err(Diagnostic::error(
                    "E3015",
                    span,
                    "vec_into_empty requires a vector local proven empty by vec_new or the None edge of vec_pop",
                ));
            }
            return Ok(ValueInfo::new(Ty::Unit));
        }
        if let Some(item) = element {
            crate::vector::validate(item, span)?;
            if op == Op::NewIn {
                let hint = self.hint(&args[0]);
                let handle = self.expr(&mut args[0], hint.as_ref())?;
                let Ty::ArenaHandle(brand) = handle.ty else {
                    return Err(Diagnostic::error(
                        "E2001",
                        span,
                        "vec_new_in requires an ArenaHandle<@r>",
                    ));
                };
                return Ok(ValueInfo::new(Ty::Vector(
                    Box::new(item.clone()),
                    Some(brand),
                )));
            }
            return Ok(ValueInfo::new(op.result(item)));
        }
        let before = self.loans.len();
        let local_operand = matches!(args[0].kind, ExprKind::Read { .. });
        let reference_hint = self.hint(&args[0]).map(|ty| match (ty, op.exclusive()) {
            (Ty::MutRef(inner), false) => Ty::SharedRef(inner),
            // Shared slice operations take a shared reborrow of an `&mut [T]`
            // local; other operands are reborrowed after evaluation below.
            (Ty::SliceMut(inner), _) if !op.on_mut_slice() && local_operand => Ty::Slice(inner),
            (ty, _) => ty,
        });
        let mut owner = self.expr(&mut args[0], reference_hint.as_ref())?;
        if op.on_slice() && !op.on_mut_slice() {
            if let Ty::SliceMut(item) = &owner.ty {
                // A fresh `&mut [T]` (for example `vec_as_mut_slice(&mut v)`)
                // becomes a shared reborrow whose loan is a child of its own,
                // so the exclusive parent stays frozen while it lives (D057).
                owner.ty = Ty::Slice(item.clone());
                if !self.types_only {
                    let source = owner.reference.take().ok_or_else(|| {
                        Diagnostic::unsupported(
                            span,
                            "slice provenance must come from a tracked borrow",
                        )
                    })?;
                    owner.reference = Some(self.register_loan(source, false));
                }
            }
        }
        let item = crate::vector::operand_item(op, &owner.ty).ok_or_else(|| {
            Diagnostic::error(
                "E2001",
                span,
                if op.on_slice() {
                    if op.on_mut_slice() {
                        "mutable slice operation requires an exclusive slice"
                    } else {
                        "slice operation requires a slice"
                    }
                } else {
                    "vector operation requires a reference to Vec"
                },
            )
        })?;
        let region_backed = matches!(
            &owner.ty,
            Ty::SharedRef(inner) | Ty::MutRef(inner) if matches!(**inner, Ty::Vector(_, Some(_)))
        );
        if region_backed
            && matches!(
                op,
                Op::ReadInput
                    | Op::WriteOutput
                    | Op::ArgRead
                    | Op::ReadFile
                    | Op::WriteFile
                    | Op::WriteStdout
                    | Op::WriteStderr
                    | Op::Mkdir
                    | Op::RemoveFile
                    | Op::Rename
            )
        {
            return Err(Diagnostic::unsupported(
                span,
                "byte I/O on a region-backed vector is not implemented",
            ));
        }
        if op.exclusive() && !matches!(owner.ty, Ty::MutRef(_)) {
            return Err(Diagnostic::error(
                "E2007",
                span,
                "changing vector length requires an exclusive reference",
            ));
        }
        match op {
            Op::TryPush => {
                let pushed = self.expr(&mut args[1], Some(item))?;
                if !self.types_only && owner.reference.as_ref().is_some_and(|r| r.indirect) {
                    Self::no_container_destination(&pushed, span)?;
                }
            }
            Op::GetCopy | Op::SetCopy => {
                if !item.copyable() {
                    return Err(Diagnostic::error(
                        "E2013",
                        span,
                        "vector indexed copy requires a Copy element type",
                    ));
                }
                self.expr(&mut args[1], Some(&Ty::Int(IntTy::Usize)))?;
                if op == Op::SetCopy {
                    self.expr(&mut args[2], Some(item))?;
                }
            }
            Op::ReadInput
            | Op::WriteOutput
            | Op::WriteStdout
            | Op::WriteStderr
            | Op::Mkdir
            | Op::RemoveFile => {
                if *item != Ty::Int(IntTy::U8) {
                    return Err(Diagnostic::error(
                        "E2001",
                        span,
                        "file byte I/O requires Vec<u8>",
                    ));
                }
            }
            Op::ArgRead => {
                if *item != Ty::Int(IntTy::U8) {
                    return Err(Diagnostic::error(
                        "E2001",
                        span,
                        "argument byte I/O requires Vec<u8>",
                    ));
                }
                self.expr(&mut args[1], Some(&Ty::Int(IntTy::Usize)))?;
            }
            Op::ReadFile | Op::WriteFile | Op::Rename => {
                if *item != Ty::Int(IntTy::U8) {
                    return Err(Diagnostic::error(
                        "E2001",
                        span,
                        "file byte I/O requires Vec<u8>",
                    ));
                }
                let path_ty =
                    Ty::SharedRef(Box::new(Ty::Vector(Box::new(Ty::Int(IntTy::U8)), None)));
                self.expr(&mut args[1], Some(&path_ty))?;
            }
            Op::SwapRemove | Op::SliceSplitMut => {
                self.expr(&mut args[1], Some(&Ty::Int(IntTy::Usize)))?;
            }
            Op::Len | Op::Pop | Op::AsSlice | Op::AsMutSlice | Op::SliceLen | Op::SliceAsSlice => {}
            Op::SliceGet | Op::SliceGetMut => {
                if !item.has_storage() {
                    return Err(Diagnostic::unsupported(
                        span,
                        "borrowing a zero-storage element requires later address rules",
                    ));
                }
                self.expr(&mut args[1], Some(&Ty::Int(IntTy::Usize)))?;
            }
            Op::SliceRange | Op::SliceRangeMut | Op::SliceSwap => {
                self.expr(&mut args[1], Some(&Ty::Int(IntTy::Usize)))?;
                self.expr(&mut args[2], Some(&Ty::Int(IntTy::Usize)))?;
            }
            Op::New | Op::NewIn | Op::SetExit | Op::ArgCount | Op::IntoEmpty => {
                unreachable!("special primitive handled before borrowing")
            }
        }
        if matches!(op, Op::AsSlice | Op::AsMutSlice) {
            crate::vector::validate_slice(item, span, op == Op::AsMutSlice)?;
        }
        let item = item.clone();
        self.loans.truncate(before);
        if op == Op::SliceSplitMut {
            let result = crate::vector::split_result(&item, &self.context, span)?;
            let mut value = ValueInfo::new(result);
            if !self.types_only {
                let source = owner.reference.ok_or_else(|| {
                    Diagnostic::unsupported(
                        span,
                        "slice provenance must come from a tracked borrow",
                    )
                })?;
                self.split(&mut value, &[vec![0], vec![1]], &source);
            }
            return Ok(value);
        }
        let mut value = ValueInfo::new(op.result(&item));
        let derives = matches!(
            op,
            Op::AsSlice
                | Op::SliceGet
                | Op::SliceRange
                | Op::SliceAsSlice
                | Op::AsMutSlice
                | Op::SliceGetMut
                | Op::SliceRangeMut
        );
        if !self.types_only && derives {
            // A slice or element view keeps the vector's borrow until the
            // last use of every value derived from it (§3.3, L91). Mutable
            // results hold an exclusive child of the operand's reborrow, so
            // the parent descriptor stays frozen until then (D057).
            let exclusive = matches!(op, Op::AsMutSlice | Op::SliceGetMut | Op::SliceRangeMut);
            let mut source = owner.reference.ok_or_else(|| {
                Diagnostic::unsupported(span, "slice provenance must come from a tracked borrow")
            })?;
            if source.is_static {
                debug_assert!(!exclusive, "static byte slices are read-only");
                value.reference = Some(Reference::static_ref());
            } else {
                if matches!(op, Op::SliceGet | Op::SliceGetMut) {
                    // The element is a distinct, untracked root whose only tie to
                    // the vector is the inherited loan. Reads through it see the
                    // element's declared type; it never names vector storage.
                    source.local = usize::MAX - self.next_loan;
                    source.path.clear();
                    source.indirect = true;
                    if exclusive && !item.copyable() {
                        // L21: the element keeps its fixed type on every
                        // exit, so a whole-element exchange may only install
                        // a complete value of that type, and calls through
                        // the view keep it in place.
                        self.element_roots.insert(source.local, item.clone());
                    }
                    if crate::records::contains_tagged(&item)
                        || self.element_roots.contains_key(&source.local)
                    {
                        self.env.storage.insert(source.local, ValueInfo::new(item));
                    }
                }
                value.reference = Some(self.register_loan(source, exclusive));
            }
        }
        Ok(value)
    }

    fn expr(&mut self, expr: &mut Expr, expected: Option<&Ty>) -> Result<ValueInfo, Diagnostic> {
        let value = self.expr_with_cleanup(expr, expected, false)?;
        if value.ty.arena_nested() {
            return Err(Diagnostic::error(
                "E2018",
                expr.span,
                format!(
                    "{} would hide a region brand outside its binding scope",
                    value.ty
                ),
            ));
        }
        Ok(value)
    }
    /// Bind each `<@r>` of a callee from the argument types, then substitute
    /// the bound brands into its parameters and result (D056 unit 2a).
    fn bind_brands(
        signature: &Function,
        hints: &[Option<Ty>],
        span: Span,
    ) -> Result<Function, Diagnostic> {
        fn unify(
            param: &Ty,
            actual: Option<&Ty>,
            bound: &mut BTreeMap<String, Brand>,
            span: Span,
        ) -> Result<(), Diagnostic> {
            match (param, actual) {
                (
                    Ty::Arena(Brand::Param(name))
                    | Ty::ArenaHandle(Brand::Param(name))
                    | Ty::Vector(_, Some(Brand::Param(name))),
                    Some(actual),
                ) if actual.brand().is_some()
                    && std::mem::discriminant(param) == std::mem::discriminant(actual) =>
                {
                    let brand = actual.brand().unwrap();
                    if let Some(previous) = bound.insert(name.clone(), brand.clone()) {
                        if previous != *brand {
                            return Err(Diagnostic::error(
                                "E2018",
                                span,
                                format!(
                                    "region brand @{name} is bound to both {previous} and {brand}"
                                ),
                            ));
                        }
                    }
                    Ok(())
                }
                (
                    Ty::SharedRef(param) | Ty::MutRef(param),
                    Some(Ty::SharedRef(actual) | Ty::MutRef(actual)),
                ) => unify(param, Some(actual), bound, span),
                _ => Ok(()),
            }
        }
        let mut bound = BTreeMap::new();
        for (param, hint) in signature.params.iter().zip(hints) {
            unify(&param.ty, hint.as_ref(), &mut bound, span)?;
        }
        if let Some(missing) = signature.brands.iter().find(|b| !bound.contains_key(*b)) {
            return Err(Diagnostic::error(
                "E2018",
                span,
                format!(
                    "cannot infer region brand @{missing} of '{}'",
                    signature.name
                ),
            ));
        }
        let mut result = Function {
            body: None,
            ..signature.clone()
        };
        for param in &mut result.params {
            param.ty = param.ty.with_brands(&bound);
        }
        result.result = result.result.with_brands(&bound);
        result.brands.clear();
        Ok(result)
    }

    fn expr_with_cleanup(
        &mut self,
        expr: &mut Expr,
        expected: Option<&Ty>,
        covered_union: bool,
    ) -> Result<ValueInfo, Diagnostic> {
        let point = liveness::key(expr);
        if !self.types_only {
            self.live = self.liveness.before_expr[&point].clone();
        }
        // Passing an exclusive parameter to another reference parameter creates
        // a short reborrow. It never copies or transfers the parent descriptor.
        if let ExprKind::Read { local, .. } = &expr.kind {
            if matches!(expected, Some(Ty::SharedRef(_) | Ty::MutRef(_)))
                && self
                    .env
                    .slots
                    .get(local)
                    .and_then(Option::as_ref)
                    .is_some_and(|v| matches!(v.ty, Ty::MutRef(_)))
            {
                expr.kind = ExprKind::BorrowPlace {
                    local: *local,
                    path: Vec::new(),
                    indirect: true,
                    mutable: matches!(expected, Some(Ty::MutRef(_))),
                    base_spans: Vec::new(),
                };
            }
        }
        if let ExprKind::Borrow(value) | ExprKind::BorrowMut(value) = &expr.kind {
            let mutable = matches!(expr.kind, ExprKind::BorrowMut(_));
            let place = self.place(value)?.ok_or_else(|| {
                Diagnostic::unsupported(
                    expr.span,
                    "temporary borrowing is outside the call-reference subset",
                )
            })?;
            let mut spans = place.spans;
            spans.reverse();
            expr.kind = ExprKind::BorrowPlace {
                mutable,
                local: place.local,
                path: place.path,
                indirect: place.indirect,
                base_spans: spans,
            };
        }
        if matches!(expr.kind, ExprKind::Field { .. } | ExprKind::Deref(_)) {
            if let Some(mut place) = self.place(expr)? {
                place.spans.pop();
                place.spans.reverse();
                expr.kind = if place.indirect {
                    ExprKind::ReadRef {
                        local: place.local,
                        path: place.path,
                        base_spans: place.spans,
                    }
                } else {
                    ExprKind::ReadPlace {
                        local: place.local,
                        path: place.path,
                        copy: false,
                        base_spans: place.spans,
                    }
                };
            }
        }
        if let ExprKind::Vector {
            op: op @ (crate::vector::Op::New | crate::vector::Op::NewIn),
            element: element @ None,
            ..
        } = &mut expr.kind
        {
            // §2.7: an omitted element type comes from the result context.
            // It is recorded in the tree, so later passes see the same
            // operation as with explicit `::<T>`.
            match expected {
                Some(Ty::Vector(item, _)) => *element = Some(item.clone()),
                Some(other) => {
                    return Err(Diagnostic::error(
                        "E2001",
                        expr.span,
                        format!("expected {other}, found Vec<_>"),
                    ))
                }
                None => {
                    return Err(Diagnostic::error(
                        "E2012",
                        expr.span,
                        format!(
                            "cannot infer the element type of {}; provide explicit ::<...> type arguments",
                            op.name()
                        ),
                    ))
                }
            }
        }
        let value = match &mut expr.kind {
            ExprKind::Vector { op, element, args } => {
                self.vector_operation(*op, element.as_deref(), args, expr.span)?
            }
            ExprKind::Alloc { op, args } => self.alloc_operation(*op, args, expr.span)?,
            ExprKind::HeapReserve(item) => {
                crate::heap::validate_item(item, expr.span)?;
                ValueInfo::new(crate::heap::reserve_type(item))
            }
            ExprKind::HeapInit { slot, value } => {
                let storage = self.expr(slot, None)?;
                let Ty::HeapSlot(item) = storage.ty else {
                    return Err(Diagnostic::error(
                        "E2001",
                        slot.span,
                        "heap_init requires a unique empty HeapSlot",
                    ));
                };
                let payload = self.expr(value, Some(&item))?;
                ValueInfo::owned(*item, payload)
            }
            ExprKind::HeapTake(owner) => {
                let value = self.expr(owner, None)?;
                if !matches!(value.ty, Ty::Owned(_)) {
                    return Err(Diagnostic::error(
                        "E2001",
                        owner.span,
                        "owned_into_inner requires an initialized Owned value",
                    ));
                }
                value.payload()
            }
            ExprKind::HeapBorrow { owner, mutable } => {
                let loans_before = self.loans.len();
                let hint = match (self.hint(owner), *mutable) {
                    (Some(Ty::MutRef(handle)), false) => Some(Ty::SharedRef(handle)),
                    (hint, _) => hint,
                };
                let owner = self.expr(owner, hint.as_ref())?;
                let item = match &owner.ty {
                    Ty::SharedRef(handle) | Ty::MutRef(handle) => match handle.as_ref() {
                        Ty::Owned(item) => Some(item),
                        _ => None,
                    },
                    _ => None,
                }
                .ok_or_else(|| {
                    Diagnostic::error(
                        "E2001",
                        expr.span,
                        "heap payload borrowing requires a reference to Owned",
                    )
                })?;
                if *mutable && !matches!(owner.ty, Ty::MutRef(_)) {
                    return Err(Diagnostic::error(
                        "E2007",
                        expr.span,
                        "mutable heap payload borrowing requires an exclusive owner reference",
                    ));
                }
                if !item.has_storage() {
                    return Err(Diagnostic::unsupported(
                        expr.span,
                        "borrowing a zero-storage heap payload requires later address rules",
                    ));
                }
                let mut result = ValueInfo::new(if *mutable {
                    Ty::MutRef(item.clone())
                } else {
                    Ty::SharedRef(item.clone())
                });
                self.loans.truncate(loans_before);
                if !self.types_only {
                    let mut reference = owner.reference.expect("borrowed heap owner provenance");
                    reference.path.push(Step::HeapPayload);
                    let reference = self.register_loan(reference, *mutable);
                    self.invalidate(&reference, false);
                    result.reference = Some(reference);
                }
                result
            }
            ExprKind::Replace { target, value } => {
                let before = self.loans.len();
                let hint = self.hint(target);
                let reference = self.expr(target, hint.as_ref())?;
                let Ty::MutRef(inner) = &reference.ty else {
                    return Err(Diagnostic::error(
                        "E2001",
                        expr.span,
                        "replace requires an exclusive reference",
                    ));
                };
                let replacement = self.expr(value, Some(inner))?;
                if inner.contains_reference() {
                    return Err(Diagnostic::unsupported(
                        expr.span,
                        "replace of reference-bearing storage needs aggregate sources",
                    ));
                }
                let result = if self.types_only {
                    ValueInfo::new(*inner.clone())
                } else {
                    let source = reference.reference.as_ref().expect("reference provenance");
                    self.complete_storage(source, inner, expr.span)?;
                    if self.element_roots.contains_key(&source.local) {
                        Self::no_container_destination(&replacement, expr.span)?;
                    }
                    if source.indirect && !self.env.storage.contains_key(&source.local) {
                        ValueInfo::new(*inner.clone())
                    } else {
                        let old = self.stored(source, expr.span)?;
                        self.write_stored(source, replacement);
                        old
                    }
                };
                self.loans.truncate(before);
                result
            }
            ExprKind::BorrowPlace {
                local,
                path,
                indirect,
                mutable,
                ..
            } => {
                self.check_field_access(
                    *local,
                    path,
                    *indirect,
                    Access::from_write(*mutable),
                    expr.span,
                )?;
                let selected = self.selected(*local, path, *indirect, expr.span)?;
                if selected.ty.contains_reference() || !selected.ty.has_storage() {
                    return Err(Diagnostic::unsupported(
                        expr.span,
                        "nested and zero-storage borrowing require later lifetime/address rules",
                    ));
                }
                if *mutable {
                    self.writable(*local, *indirect, expr.span)?;
                }
                self.access(*local, path, *indirect, *mutable, expr.span)?;
                let ty = if *mutable {
                    self.storage_type(*local, path, *indirect)
                } else {
                    selected.ty
                };
                let mut value = ValueInfo::new(if *mutable {
                    Ty::MutRef(Box::new(ty))
                } else {
                    Ty::SharedRef(Box::new(ty))
                });
                if !self.types_only {
                    let reference = self.canonical(*local, path, *indirect);
                    let reference = self.register_loan(reference, *mutable);
                    self.invalidate(&reference, false);
                    value.reference = Some(reference);
                }
                value
            }
            ExprKind::ReadRef { local, path, .. } => {
                self.check_field_access(*local, path, true, Access::Read, expr.span)?;
                let value = self.selected(*local, path, true, expr.span)?;
                let root_ty = &self.env.slots[local].as_ref().unwrap().ty;
                let (Ty::SharedRef(inner) | Ty::MutRef(inner)) = root_ty else {
                    unreachable!("resolved borrowed field")
                };
                crate::destruction::partial_move(inner, path, !value.ty.copyable(), expr.span)?;
                self.access(*local, path, true, false, expr.span)?;
                let exclusive = self
                    .env
                    .slots
                    .get(local)
                    .and_then(Option::as_ref)
                    .is_some_and(|root| matches!(root.ty, Ty::MutRef(_)));
                self.read_borrowed(&value.ty, exclusive, expr.span)?;
                value
            }
            ExprKind::Deref(value) => {
                let loans_before = self.loans.len();
                let reference = self.expr(value, None)?;
                let (Ty::SharedRef(inner) | Ty::MutRef(inner)) = &reference.ty else {
                    return Err(Diagnostic::error(
                        "E2001",
                        expr.span,
                        "dereference requires a reference",
                    ));
                };
                self.read_borrowed(inner, matches!(reference.ty, Ty::MutRef(_)), expr.span)?;
                self.loans.truncate(loans_before);
                ValueInfo::new(*inner.clone())
            }
            ExprKind::Borrow(_) | ExprKind::BorrowMut(_) => {
                unreachable!("checked reference place")
            }
            ExprKind::ReadPlace {
                local, path, copy, ..
            } => {
                let selected = self.selected(*local, path, false, expr.span)?;
                let moving = !selected.ty.copyable();
                self.check_field_access(*local, path, false, Access::from_move(moving), expr.span)?;
                let root_ty = &self.env.slots[local].as_ref().unwrap().ty;
                crate::destruction::partial_move(root_ty, path, moving, expr.span)?;
                self.access(*local, path, false, moving, expr.span)?;
                let root = self
                    .env
                    .slots
                    .get_mut(local)
                    .and_then(Option::as_mut)
                    .ok_or_else(|| {
                        Diagnostic::error("E3001", expr.span, "field access after whole-value move")
                    })?;
                *copy = selected.ty.copyable();
                let value = if !*copy && !self.types_only {
                    root.take(path).expect("initialized place")
                } else {
                    selected
                };
                self.hold(&value);
                value
            }
            ExprKind::Construct { .. } => unreachable!("resolved record"),
            ExprKind::Record { record, fields } => {
                for field in &record.fields {
                    visibility::field(self.module_lines, field, Access::Write, expr.span)?;
                }
                let mut seen = BTreeSet::new();
                let mut members = BTreeMap::new();
                let mut tag_value = None;
                for (name, value) in fields {
                    if !seen.insert(name.clone()) {
                        return Err(Diagnostic::error(
                            "E2008",
                            value.span,
                            format!("duplicate constructor field '{name}'"),
                        ));
                    }
                    let (index, field) = record
                        .fields
                        .iter()
                        .enumerate()
                        .find(|(_, field)| field.name == *name)
                        .ok_or_else(|| {
                            Diagnostic::error(
                                "E2008",
                                value.span,
                                format!("unknown constructor field '{name}'"),
                            )
                        })?;
                    let member_constructor = record
                        .invariant
                        .as_ref()
                        .is_some_and(|rule| rule.payload == index)
                        && matches!(&value.kind, ExprKind::Record { record, .. } if record.is_union);
                    let member =
                        self.expr_with_cleanup(value, Some(&field.ty), member_constructor)?;
                    members.insert(index, Some(member));
                    if record
                        .invariant
                        .as_ref()
                        .is_some_and(|rule| rule.tag == index)
                    {
                        tag_value = crate::tagged::literal(value);
                    }
                }
                if record.is_union {
                    if members.len() != 1 {
                        return Err(Diagnostic::error(
                            "E2008",
                            expr.span,
                            "a union constructor initializes exactly one member",
                        ));
                    }
                    let (index, member) = members.into_iter().next().unwrap();
                    ValueInfo::union(record.clone(), index, member.unwrap())
                } else {
                    if seen.len() != record.fields.len() {
                        return Err(Diagnostic::error(
                            "E2008",
                            expr.span,
                            "missing constructor fields",
                        ));
                    }
                    if let Some(rule) = &record.invariant {
                        if !self.types_only {
                            let tag = tag_value.ok_or_else(|| {
                                Diagnostic::unsupported(
                                    expr.span,
                                    "tag invariant constructors currently require a literal tag",
                                )
                            })?;
                            let member = members[&rule.payload].as_ref().unwrap().active_member();
                            if member.is_none() || member != rule.members.get(&tag).copied() {
                                return Err(Diagnostic::error(
                                    "E3014",
                                    expr.span,
                                    "constructor does not establish the tag invariant",
                                ));
                            }
                        }
                    }
                    ValueInfo::record(record.clone(), members)
                }
            }
            ExprKind::Field { value, name, path } => {
                let loans_before = self.loans.len();
                let mut value = self.expr(value, None)?;
                if let Ty::SharedRef(inner) | Ty::MutRef(inner) = &value.ty {
                    let Ty::Record(record) = inner.as_ref() else {
                        return Err(Diagnostic::error(
                            "E2008",
                            expr.span,
                            "field access requires a record",
                        ));
                    };
                    *path = record.projections.get(name).cloned().ok_or_else(|| {
                        Diagnostic::error("E2008", expr.span, format!("unknown field '{name}'"))
                    })?;
                    visibility::projection(
                        self.module_lines,
                        inner,
                        path,
                        Access::Read,
                        expr.span,
                    )?;
                    let steps: Path = path.iter().copied().map(Step::Field).collect();
                    let selected = if let Some(reference) = &value.reference {
                        let mut projected = reference.clone();
                        projected.path.extend_from_slice(&steps);
                        if !projected.indirect || self.env.storage.contains_key(&projected.local) {
                            self.stored(&projected, expr.span)?.ty
                        } else {
                            self.project(&ValueInfo::new(*inner.clone()), &steps, expr.span)?
                                .ty
                        }
                    } else {
                        self.project(&ValueInfo::new(*inner.clone()), &steps, expr.span)?
                            .ty
                    };
                    crate::destruction::partial_move(inner, path, !selected.copyable(), expr.span)?;
                    self.read_borrowed(&selected, matches!(value.ty, Ty::MutRef(_)), expr.span)?;
                    self.loans.truncate(loans_before);
                    ValueInfo::new(selected)
                } else {
                    let Ty::Record(record) = &value.ty else {
                        return Err(Diagnostic::error(
                            "E2008",
                            expr.span,
                            "field access requires a record",
                        ));
                    };
                    *path = record.projections.get(name).cloned().ok_or_else(|| {
                        Diagnostic::error("E2008", expr.span, format!("unknown field '{name}'"))
                    })?;
                    let steps: Path = path.iter().copied().map(Step::Field).collect();
                    let selected = self.project(&value, &steps, expr.span)?;
                    visibility::projection(
                        self.module_lines,
                        &value.ty,
                        path,
                        Access::from_move(!selected.ty.copyable()),
                        expr.span,
                    )?;
                    if !selected.initialized() {
                        return Err(Diagnostic::error(
                            "E3001",
                            expr.span,
                            "temporary field is not fully initialized",
                        ));
                    }
                    crate::destruction::partial_move(
                        &value.ty,
                        path,
                        !selected.ty.copyable(),
                        expr.span,
                    )?;
                    if !selected.ty.copyable() && !self.types_only {
                        value.take(path).expect("initialized temporary field");
                    }
                    self.drop_value(&value, expr.span, "remaining temporary fields")?;
                    selected
                }
            }
            ExprKind::Unit => ValueInfo::new(Ty::Unit),
            ExprKind::Boolean(_) => ValueInfo::new(Ty::Bool),
            ExprKind::ByteString(_) => {
                let mut value = ValueInfo::new(Ty::Slice(Box::new(Ty::Int(IntTy::U8))));
                if !self.types_only {
                    value.reference = Some(Reference::static_ref());
                }
                value
            }
            ExprKind::Integer { value, suffix } => {
                let kind = suffix
                    .or_else(|| match expected {
                        Some(Ty::Int(kind)) => Some(*kind),
                        _ => None,
                    })
                    .unwrap_or(IntTy::I32);
                if !kind.contains(*value) {
                    return Err(Diagnostic::error(
                        "E2006",
                        expr.span,
                        format!("literal {value} is outside {kind}"),
                    ));
                }
                ValueInfo::new(Ty::Int(kind))
            }
            ExprKind::Unary { op, value } => {
                let hint = match op {
                    UnaryOp::Not => Some(&Ty::Bool),
                    UnaryOp::Neg => expected,
                    UnaryOp::Cast(_) => None,
                };
                let value = self.expr(value, hint)?;
                match (op, &value.ty) {
                    (UnaryOp::Not, Ty::Bool) | (UnaryOp::Neg, Ty::Int(IntTy::I32)) => value,
                    (UnaryOp::Cast(kind), Ty::Int(_)) => ValueInfo::new(Ty::Int(*kind)),
                    (UnaryOp::Cast(kind), other) => {
                        return Err(Diagnostic::error(
                            "E2005",
                            expr.span,
                            format!("cannot convert {other} to {kind}: 'as' converts only integer values"),
                        ));
                    }
                    _ => {
                        return Err(Diagnostic::error(
                            "E2005",
                            expr.span,
                            "invalid unary operand type",
                        ))
                    }
                }
            }
            ExprKind::Binary { op, left, right } => {
                let hint = if op.logical() {
                    Some(Ty::Bool)
                } else {
                    expected
                        .filter(|t| matches!(t, Ty::Int(_)))
                        .cloned()
                        .or_else(|| self.hint(left))
                        .or_else(|| self.hint(right))
                };
                let truth = known_bool(left);
                let left = self.expr(left, hint.as_ref())?;
                let before_right = self.env.clone();
                let skipped = !self.types_only
                    && matches!(
                        (*op, truth),
                        (crate::scalar::BinaryOp::And, Some(false))
                            | (crate::scalar::BinaryOp::Or, Some(true))
                    );
                // The first pass has checked the skipped operand's ordinary
                // type; no ownership or runtime transfer occurs on this edge.
                let right = if skipped {
                    ValueInfo::new(left.ty.clone())
                } else {
                    self.expr(right, Some(&left.ty))?
                };
                if op.logical() && !self.types_only {
                    self.env = match (*op, truth) {
                        (crate::scalar::BinaryOp::And, Some(false))
                        | (crate::scalar::BinaryOp::Or, Some(true)) => before_right,
                        (_, Some(_)) => self.env.clone(),
                        _ => self.join(before_right, self.env.clone(), expr.span)?,
                    };
                }
                let valid = if op.logical() {
                    left.ty == Ty::Bool
                } else if matches!(
                    op,
                    crate::scalar::BinaryOp::Eq | crate::scalar::BinaryOp::Ne
                ) {
                    matches!(left.ty, Ty::Bool | Ty::Int(_))
                } else {
                    matches!(left.ty, Ty::Int(_))
                };
                if !valid {
                    return Err(Diagnostic::error(
                        "E2005",
                        expr.span,
                        "operator requires compatible scalar operands",
                    ));
                }
                ValueInfo::new(if op.comparison() || op.logical() {
                    Ty::Bool
                } else {
                    right.ty
                })
            }
            ExprKind::Read { local, copy } => {
                let value = self
                    .env
                    .slots
                    .get(local)
                    .and_then(|slot| slot.as_ref())
                    .cloned()
                    .ok_or_else(|| {
                        Diagnostic::error(
                            "E3001",
                            expr.span,
                            format!("'{}' was already moved", self.locals[*local].0),
                        )
                    })?;
                if !value.initialized() {
                    return Err(Diagnostic::error(
                        "E3001",
                        expr.span,
                        "cannot read a whole value with moved fields",
                    ));
                }
                if let Ty::SliceMut(item) = &value.ty {
                    // Every use of an `&mut [T]` reborrows the descriptor
                    // (D057): shared where a `&[T]` is expected, otherwise
                    // exclusive. The run-time descriptor is copied; the
                    // reborrow freezes this local until its last use.
                    *copy = Some(true);
                    let shared = matches!(expected, Some(Ty::Slice(_)));
                    self.access(*local, &[], true, !shared, expr.span)?;
                    let mut result = ValueInfo::new(if shared {
                        Ty::Slice(item.clone())
                    } else {
                        value.ty.clone()
                    });
                    if !self.types_only {
                        let source = value.reference.clone().ok_or_else(|| {
                            Diagnostic::unsupported(
                                expr.span,
                                "slice provenance must come from a tracked borrow",
                            )
                        })?;
                        result.reference = Some(self.register_loan(source, !shared));
                    }
                    result
                } else {
                    let is_copy = value.ty.copyable();
                    *copy = Some(is_copy);
                    if let (Ty::Arena(brand), false) = (&value.ty, self.types_only) {
                        self.check_lease(
                            *local,
                            brand,
                            Some(&self.liveness.after_expr[&point]),
                            &BTreeSet::new(),
                            expr.span,
                            "move or reset",
                        )?;
                    }
                    if value.reference.is_some() {
                        self.access(*local, &[], true, !is_copy, expr.span)?;
                    } else {
                        self.access(*local, &[], false, !is_copy, expr.span)?;
                    }
                    self.hold(&value);
                    if !is_copy && !self.types_only {
                        self.env.slots.insert(*local, None);
                    }
                    value
                }
            }
            ExprKind::Some(inner) => {
                let hint = match expected {
                    Some(Ty::Option(t, _)) => Some(t.as_ref()),
                    _ => None,
                };
                let value = self.expr(inner, hint)?;
                ValueInfo::some(value)
            }
            ExprKind::None => {
                let inner = match expected {
                    Some(Ty::Option(t, _)) => t.clone(),
                    _ => {
                        return Err(Diagnostic::error(
                            "E2003",
                            expr.span,
                            "None needs an Option type annotation or return/argument context",
                        ))
                    }
                };
                ValueInfo::new(Ty::Option(inner, Cases::NONE))
            }
            ExprKind::Call {
                function,
                types,
                args,
            } => {
                let loans_before = self.loans.len();
                let template = &self.signatures[*function];
                let hints: Vec<_> = args.iter().map(|a| self.hint(a)).collect();
                let defaults: Vec<_> = args.iter().map(|arg| self.default_hint(arg)).collect();
                let inferred = crate::generics::infer(
                    template, types, &hints, &defaults, expected, expr.span,
                )?;
                let instantiated;
                let signature = if template.generics.is_empty() {
                    template
                } else {
                    if inferred.iter().any(Ty::mentions_arena) {
                        return Err(Diagnostic::error(
                            "E2018",
                            expr.span,
                            "a region owner cannot instantiate a type parameter",
                        ));
                    }
                    *types = inferred;
                    instantiated =
                        crate::generics::signature(template, types, expr.span, &self.context)?;
                    &instantiated
                };
                // D056 unit 2b: an argument that moves a region must not share
                // the call with a handle, region vector or view of that region;
                // earlier arguments are already evaluated and no longer live.
                if !self.types_only {
                    for (index, hint) in hints.iter().enumerate() {
                        let Some(Ty::Arena(brand)) = hint else {
                            continue;
                        };
                        if hints.iter().enumerate().any(|(other, ty)| {
                            other != index && ty.as_ref().is_some_and(|ty| ty.uses_region(brand))
                        }) {
                            return Err(Diagnostic::error(
                                "E3006",
                                expr.span,
                                format!(
                                    "cannot move Arena<{brand}> into a call that also passes a value using its backing storage"
                                ),
                            ));
                        }
                    }
                }
                let branded;
                let signature = if signature.brands.is_empty() {
                    signature
                } else {
                    branded = match Self::bind_brands(signature, &hints, expr.span) {
                        Ok(branded) => branded,
                        Err(error) => {
                            // A moved or invalid argument has no hint; report
                            // its own error before the missing brand.
                            for arg in args.iter_mut() {
                                self.expr(arg, None)?;
                            }
                            return Err(error);
                        }
                    };
                    &branded
                };
                if signature.params.len() != args.len() {
                    return Err(Diagnostic::error(
                        "E2001",
                        expr.span,
                        format!(
                            "'{}' expects {} arguments, found {}",
                            signature.name,
                            signature.params.len(),
                            args.len()
                        ),
                    ));
                }
                let values = args
                    .iter_mut()
                    .zip(&signature.params)
                    .map(|(arg, param)| self.expr(arg, Some(&param.ty)))
                    .collect::<Result<Vec<_>, _>>()?;
                if !self.types_only {
                    for param in &signature.storage_params {
                        let Ty::MutRef(inner) = &signature.params[*param].ty else {
                            unreachable!()
                        };
                        self.complete_storage(
                            values[*param].reference.as_ref().unwrap(),
                            inner,
                            expr.span,
                        )?;
                    }
                    let mut input_cases = BTreeMap::<(usize, &Path), BTreeSet<usize>>::new();
                    for leaf in &signature.contract {
                        if let (Some(case), Some(Destination::Return(path))) =
                            (case_member(&leaf.path), &leaf.output)
                        {
                            input_cases
                                .entry((leaf.param, path))
                                .or_default()
                                .insert(case);
                        }
                    }
                    for ((param, _), covered) in input_cases {
                        if !values[param]
                            .tagged_members()
                            .is_some_and(|possible| possible.is_subset(&covered))
                        {
                            return Err(Diagnostic::unsupported(expr.span,
                                "an unconditional return leaf must be routed from every possible input case"));
                        }
                    }
                }
                let snapshots: Vec<_> = signature
                    .contract
                    .iter()
                    .map(|leaf| {
                        if self.types_only {
                            return Ok(None);
                        }
                        let value = if leaf.borrowed {
                            self.stored(values[leaf.param].reference.as_ref().unwrap(), expr.span)?
                        } else {
                            values[leaf.param].clone()
                        };
                        Ok(value.owned_projected(&leaf.path))
                    })
                    .collect::<Result<Vec<_>, Diagnostic>>()?;
                let completed = self.loans.split_off(loans_before);
                for loan in &completed {
                    self.invalidate(loan, true);
                }
                let mut result = ValueInfo::new(signature.result.clone());
                let mut storage_outputs: BTreeMap<_, _> = signature
                    .storage_params
                    .iter()
                    .map(|param| {
                        let Ty::MutRef(inner) = &signature.params[*param].ty else {
                            unreachable!()
                        };
                        (*param, ValueInfo::new(*inner.clone()))
                    })
                    .collect();
                if let Some(source) = &signature.borrow_contract {
                    if !self.types_only {
                        match source {
                            crate::borrow::ReturnSource::Static => {
                                result.reference = Some(Reference::static_ref());
                            }
                            crate::borrow::ReturnSource::Param { param, path } => {
                                let mut reference =
                                    values[*param].reference.clone().expect("reference input");
                                reference.path.extend_from_slice(path);
                                result.reference = Some(self.register_loan(
                                    reference,
                                    matches!(signature.result, Ty::MutRef(_)),
                                ));
                            }
                        }
                    }
                }
                if !self.types_only {
                    for (index, leaf) in signature.borrow_leaves.iter().enumerate() {
                        let mut reference = values[leaf.param]
                            .reference
                            .clone()
                            .expect("reference input");
                        reference.path.extend_from_slice(&leaf.path);
                        if let Some(other) = leaf.pair {
                            // A split pair becomes two fresh disjoint halves.
                            if other > index {
                                let outputs = [
                                    leaf.output.clone(),
                                    signature.borrow_leaves[other].output.clone(),
                                ];
                                self.split(&mut result, &outputs, &reference);
                            }
                            continue;
                        }
                        let mut value = ValueInfo::new(signature.result.clone())
                            .projected(&leaf.output)
                            .expect("reference leaf");
                        value.reference = Some(self.register_loan(reference, leaf.exclusive));
                        result.fill(&leaf.output, value);
                    }
                }
                let mut return_routes: BTreeMap<Path, (ValueInfo, bool)> = BTreeMap::new();
                let mut result_cases = self.result_members[*function]
                    .filter(|_| !self.types_only)
                    .map(|member| BTreeSet::from([member]));
                for (leaf, snapshot) in signature
                    .contract
                    .iter()
                    .zip(snapshots)
                    .filter(|_| !self.types_only)
                {
                    let Some((mut value, present)) = snapshot else {
                        continue;
                    };
                    value.origin = value
                        .origin
                        .filter(|origin| !self.env.absent.contains(origin));
                    if let Some(origin) = value.origin {
                        self.env
                            .consumed
                            .extend(leaf.consumed.iter().cloned().map(|cap| (origin, cap)));
                    }
                    if let Some(output) = &leaf.output {
                        value.ty = leaf.remaining_ty();
                        match output {
                            Destination::Storage { param, path } => storage_outputs
                                .get_mut(param)
                                .unwrap()
                                .set_owned(path, value, present),
                            _ => {
                                let paths = output.return_paths();
                                if present
                                    && paths
                                        .first()
                                        .is_some_and(|path| case_member(path).is_some())
                                {
                                    let cases: BTreeSet<_> =
                                        paths.iter().filter_map(|path| case_member(path)).collect();
                                    let possible =
                                        result_cases.get_or_insert_with(|| cases.clone());
                                    possible.retain(|member| cases.contains(member));
                                }
                                for path in paths {
                                    let (previous, certain) = return_routes
                                        .entry(path.clone())
                                        .or_insert_with(|| (value.clone(), present));
                                    if previous != &value {
                                        return Err(Diagnostic::unsupported(expr.span,
                                            "merging distinct input identities into an unconditional return leaf is not supported"));
                                    }
                                    *certain |= present;
                                }
                            }
                        }
                    }
                }
                for (path, (value, present)) in return_routes {
                    result.set_owned(&path, value, present);
                }
                if let Some(cases) = result_cases {
                    if cases.is_empty() {
                        return Err(Diagnostic::error(
                            "E3004",
                            expr.span,
                            "return routes require incompatible tagged cases",
                        ));
                    }
                    result.restrict_tagged(&cases);
                }
                if !self.types_only {
                    for (param, output) in storage_outputs {
                        let target = values[param].reference.as_ref().unwrap();
                        if self.element_roots.contains_key(&target.local) {
                            Self::no_container_destination(&output, expr.span)?;
                        }
                        // `complete_storage` admits a Copy referent without
                        // tracked storage; it has no state to write back.
                        if !target.indirect || self.env.storage.contains_key(&target.local) {
                            self.write_stored(target, output);
                        }
                    }
                }
                result
            }
            ExprKind::Name(_) | ExprKind::CallName { .. } => {
                unreachable!("name resolution must precede checking")
            }
            ExprKind::MatchValue(value) => self.operand_match(value, expected)?,
            ExprKind::Hoisted { value, .. } => {
                assert!(
                    self.types_only,
                    "operands are hoisted before ownership checking"
                );
                self.expr_with_cleanup(value, expected, covered_union)?
            }
        };
        let value = self.expect(value, expected, expr.span)?;
        crate::destruction::check_cleanup_shape(&value.ty, covered_union, expr.span)?;
        expr.checked_ty = Some(value.ty.clone());
        if !self.types_only {
            self.live = self.liveness.after_expr[&point].clone();
        }
        Ok(value)
    }
    fn finish_return(&self, span: Span, result: Option<&ValueInfo>) -> Result<(), Diagnostic> {
        if self.types_only {
            return Ok(());
        }
        if let Some(member) = self.result_member {
            if !result
                .and_then(ValueInfo::tagged_members)
                .is_some_and(|possible| possible == BTreeSet::from([member]))
            {
                return Err(Diagnostic::error(
                    "E3016",
                    span,
                    "return does not establish the declared case",
                ));
            }
        }
        if let Some(contract) = &self.return_source {
            match contract {
                ReturnContract::Static => {
                    if !result
                        .and_then(|v| v.reference.as_ref())
                        .is_some_and(|reference| reference.is_static)
                    {
                        return Err(Diagnostic::error(
                            "E3010",
                            span,
                            "returned reference without an ensures borrows summary must have @static provenance",
                        ));
                    }
                }
                ReturnContract::Param { local, path } => {
                    if !result
                        .and_then(|v| v.reference.as_ref())
                        .is_some_and(|reference| {
                            (reference.is_static && matches!(self.result, Ty::Slice(_)))
                                || (reference.indirect
                                    && reference.local == *local
                                    && reference.path == *path
                                    && (!matches!(self.result, Ty::MutRef(_))
                                        || reference.exclusive))
                        })
                    {
                        return Err(Diagnostic::error("E3010", span,
                            "returned reference does not match the declared borrowed parameter and storage path"));
                    }
                }
            }
        }
        let mut chains = Vec::new();
        for (local, source) in &self.return_leaves {
            let leaf = result.and_then(|value| value.projected(&source.output));
            let mut chain = Vec::new();
            if !leaf
                .as_ref()
                .and_then(|leaf| leaf.reference.as_ref().map(|r| (leaf, r)))
                .is_some_and(|(leaf, reference)| {
                    let (origin, splits) = self.split_origin(reference);
                    chain = splits;
                    (reference.is_static && matches!(leaf.ty, Ty::Slice(_)))
                        || (origin.indirect
                            && origin.local == *local
                            && origin.path == source.path
                            && (!source.exclusive || reference.exclusive))
                })
            {
                return Err(Diagnostic::error(
                    "E3010",
                    span,
                    "returned reference leaf does not match its declared borrowed parameter and storage path",
                ));
            }
            chains.push(chain);
        }
        // Two overlapping exclusive leaves must be opposite halves of one
        // split, possibly reached through further splits (D077).
        for (index, (_, source)) in self.return_leaves.iter().enumerate() {
            if let Some(other) = source.pair.filter(|other| *other > index) {
                let disjoint = chains[index].iter().any(|(group, side)| {
                    chains[other].iter().any(|(g, s)| g == group && s != side)
                });
                if !disjoint {
                    return Err(Diagnostic::error(
                        "E3010",
                        span,
                        "overlapping exclusive result leaves must be the two halves of one split",
                    ));
                }
            }
        }
        for (local, value) in &self.env.slots {
            if let Some(value) = value {
                self.drop_value(value, span, &format!("'{}'", self.locals[*local].0))?;
                if let Ty::Arena(brand) = &value.ty {
                    if result.is_some_and(|result| result.ty.leases(brand)) {
                        return Err(Diagnostic::error(
                            "E3006",
                            span,
                            format!(
                                "cannot destroy '{}' while the returned value uses its backing storage",
                                self.locals[*local].0
                            ),
                        ));
                    }
                    // Every local dies here; only later bindings are destroyed
                    // before the arena, and live-out handles no longer matter.
                    let spared = self
                        .env
                        .slots
                        .keys()
                        .copied()
                        .filter(|l| l > local)
                        .collect();
                    self.check_lease(
                        *local,
                        brand,
                        Some(&Live::default()),
                        &spared,
                        span,
                        "destroy",
                    )?;
                }
            }
        }
        for (origin, leaf) in self.contract.iter().enumerate() {
            if self.env.absent.contains(&origin) {
                continue;
            }
            let routed = if let Some(output) = &leaf.output {
                let valid = |base: &ValueInfo, path: &[Step]| {
                    base.owned_projected(path).is_some_and(|(value, _)| {
                        value.origin == Some(origin) && value.ty == leaf.remaining_ty()
                    })
                };
                match output {
                    Destination::Storage { param, path } => self
                        .env
                        .storage
                        .get(param)
                        .is_some_and(|base| valid(base, path)),
                    _ => result.is_some_and(|result| {
                        let paths = output.return_paths();
                        if case_member(&paths[0]).is_none() {
                            return valid(result, &paths[0]);
                        }
                        result.tagged_members().is_some_and(|members| {
                            !members.is_empty()
                                && members.iter().all(|member| {
                                    paths
                                        .iter()
                                        .find(|path| case_member(path) == Some(*member))
                                        .is_some_and(|path| valid(result, path))
                                })
                        })
                    }),
                }
            } else {
                true
            };
            let consumed = leaf.capabilities().iter().all(|cap| {
                self.env.consumed.contains(&(origin, cap.clone())) == leaf.consumed.contains(cap)
            });
            if !routed || !consumed {
                return Err(Diagnostic::error("E3004", span,
                    "owned input must fulfill its declared consumption or exact original-identity return route"));
            }
        }
        for (local, ty) in &self.storage_params {
            if !self
                .env
                .storage
                .get(local)
                .is_some_and(|value| value.initialized() && value.ty.fits(ty))
            {
                return Err(Diagnostic::error(
                    "E3011",
                    span,
                    "borrowed storage must return initialized with its fixed storage type",
                ));
            }
        }
        Ok(())
    }
    fn join(&self, a: Env, b: Env, span: Span) -> Result<Env, Diagnostic> {
        let tagged = |origin: usize| case_member(&self.contract[origin].path).is_some();
        let discharged = |env: &Env| {
            let mut done: BTreeSet<_> = env
                .consumed
                .iter()
                .filter(|(origin, _)| !tagged(*origin))
                .cloned()
                .collect();
            for origin in env.absent.iter().filter(|origin| !tagged(**origin)) {
                done.extend(
                    self.contract[*origin]
                        .capabilities()
                        .iter()
                        .cloned()
                        .map(|cap| (*origin, cap)),
                );
            }
            done
        };
        let a_done = discharged(&a);
        let b_done = discharged(&b);
        if a_done != b_done {
            return Err(Diagnostic::error(
                "E3003",
                span,
                "branches consume different owned input obligations",
            ));
        }
        let mut joined = a.clone();
        joined.absent = a.absent.intersection(&b.absent).copied().collect();
        joined.empty = a.empty.intersection(&b.empty).copied().collect();
        joined.consumed = a_done
            .into_iter()
            .filter(|(origin, _)| !joined.absent.contains(origin))
            .collect();
        for (origin, leaf) in self
            .contract
            .iter()
            .enumerate()
            .filter(|(origin, _)| tagged(*origin))
        {
            for cap in leaf.capabilities() {
                let key = (origin, cap.clone());
                let a_present = !a.absent.contains(&origin);
                let b_present = !b.absent.contains(&origin);
                let a_consumed = a.consumed.contains(&key);
                let b_consumed = b.consumed.contains(&key);
                if a_present && b_present && a_consumed != b_consumed {
                    return Err(Diagnostic::error(
                        "E3003",
                        span,
                        "branches consume different owned input obligations",
                    ));
                }
                if (a_present && a_consumed) || (b_present && b_consumed) {
                    joined.consumed.insert(key);
                }
            }
        }
        for (local, left) in &a.slots {
            let right = b.slots.get(local).expect("same lexical environment");
            if left == right {
                continue;
            }
            let value = ValueInfo::join_slot(left, right).ok_or_else(|| {
                Diagnostic::error(
                    "E3003",
                    span,
                    format!(
                        "branches disagree about ownership of '{}'",
                        self.locals[*local].0
                    ),
                )
            })?;
            joined.slots.insert(*local, value);
        }
        for (local, left) in &a.storage {
            // Element views made in one branch only have no shared root.
            let Some(right) = b.storage.get(local) else {
                joined.storage.remove(local);
                continue;
            };
            let Some(Some(value)) = ValueInfo::join_slot(&Some(left.clone()), &Some(right.clone()))
            else {
                return Err(Diagnostic::error(
                    "E3003",
                    span,
                    "branches disagree about borrowed storage identities",
                ));
            };
            joined.storage.insert(*local, value);
        }
        Ok(joined)
    }
    fn block(&mut self, body: &mut Block) -> Result<bool, Diagnostic> {
        let before: BTreeSet<_> = self.env.slots.keys().copied().collect();
        let mut normal = true;
        for stmt in body.iter_mut() {
            if !normal && !self.types_only {
                break;
            }
            let next = self.stmt(stmt)?;
            normal = self.types_only || next;
        }
        // Record each match result's storage type, also behind a return.
        for stmt in body.iter_mut() {
            if let StmtKind::Declare {
                local,
                annotation,
                returned,
                ty,
                ..
            } = &mut stmt.kind
            {
                *ty = self.declared_result(*local, annotation.as_ref(), *returned);
            }
        }
        if normal {
            let introduced: Vec<_> = self
                .env
                .slots
                .keys()
                .filter(|id| !before.contains(id))
                .copied()
                .collect();
            // Locals leave in reverse binding order; an arena outlives every
            // later binding of this block but not earlier or outer ones.
            for &local in &introduced {
                if let Some(Some(ValueInfo {
                    ty: Ty::Arena(brand),
                    ..
                })) = self.env.slots.get(&local)
                {
                    let spared = introduced.iter().copied().filter(|l| *l > local).collect();
                    self.check_lease(local, brand, None, &spared, self.locals[local].1, "destroy")?;
                }
            }
            for local in introduced {
                if let Some(value) = self.env.slots.remove(&local).flatten() {
                    self.drop_value(
                        &value,
                        self.locals[local].1,
                        &format!("'{}' at scope exit", self.locals[local].0),
                    )?;
                }
            }
        }
        Ok(normal)
    }
    fn stmt(&mut self, stmt: &mut Stmt) -> Result<bool, Diagnostic> {
        if self.inference {
            self.infer_ahead(stmt)?;
        }
        let point = liveness::key(stmt);
        let before = self.loans.len();
        if !self.types_only {
            self.live = self.liveness.before_stmt[&point].clone();
        }
        let normal = self.statement(stmt)?;
        self.loans.truncate(before);
        if !self.types_only {
            self.live = self.liveness.after_stmt[&point].clone();
        }
        Ok(normal)
    }
    fn statement(&mut self, stmt: &mut Stmt) -> Result<bool, Diagnostic> {
        let point = liveness::key(stmt);
        if let StmtKind::AssignPlace { target, value } = &stmt.kind {
            let place = self.place(target)?.ok_or_else(|| {
                Diagnostic::unsupported(
                    target.span,
                    "assignment requires a local, field or reference place",
                )
            })?;
            let union_member = place.path.split_last().is_some_and(|(_, prefix)| {
                matches!(
                    self.storage_type(place.local, prefix, place.indirect),
                    Ty::Record(record) if record.is_union
                )
            });
            let mut spans = place.spans;
            spans.reverse();
            stmt.kind = StmtKind::Store {
                local: place.local,
                path: place.path,
                indirect: place.indirect,
                base_spans: spans,
                union_member,
                value: value.clone(),
            };
        }
        match &mut stmt.kind {
            StmtKind::Let {
                name,
                local,
                annotation,
                value,
                mutable,
            } => {
                if let Some(annotation) = annotation {
                    self.declared_brands(annotation, stmt.span)?;
                }
                let fresh = fresh_vector(value);
                let mut value = self.expr(value, annotation.as_ref())?;
                let direct = matches!(
                    value.ty,
                    Ty::SharedRef(_) | Ty::MutRef(_) | Ty::Slice(_) | Ty::SliceMut(_)
                );
                let stored = match &value.ty {
                    Ty::Record(_) => value.ty.direct_references_only(),
                    // An optional direct reference (§3.3 item 1, L47).
                    Ty::Option(inner, _) => {
                        matches!(
                            **inner,
                            Ty::SharedRef(_) | Ty::MutRef(_) | Ty::Slice(_) | Ty::SliceMut(_)
                        ) && inner.direct_references_only()
                    }
                    _ => false,
                };
                if value.ty.contains_reference() && (!(direct || stored) || *mutable) {
                    return Err(Diagnostic::unsupported(
                        stmt.span,
                        "aggregate and reassignable reference storage require a later lifetime subset",
                    ));
                }
                if *mutable && name != "_" {
                    self.mutable_storage.insert(*local, value.ty.widened());
                    // Loop headers track resource shape, not mutable Copy
                    // payload tags. Preserve resource facts while normalizing
                    // the data part to the fixed storage type.
                    value.forget_copy_facts();
                }
                if name == "_" {
                    self.drop_value(&value, stmt.span, "discard binding")?;
                } else {
                    self.env.slots.insert(*local, Some(value));
                    self.env.empty.remove(local);
                    if fresh {
                        self.env.empty.insert(*local);
                    }
                }
            }
            StmtKind::Declare {
                local,
                annotation,
                returned,
                named,
                target,
                ..
            } => {
                if let Some(annotation) = annotation {
                    self.declared_brands(annotation, stmt.span)?;
                }
                if let Some(target) = target {
                    let ty = self.target_storage(target)?;
                    self.result_types.insert(*local, ty);
                }
                self.results.insert(
                    *local,
                    ResultSlot {
                        named: *named,
                        inferred: annotation.is_none()
                            && !*returned
                            && target.is_none()
                            && !self.settled.contains(local),
                        waiting: false,
                    },
                );
                if let Some(ty) = self.declared_result(*local, annotation.as_ref(), *returned) {
                    Self::storable_result(&ty, stmt.span)?;
                    self.mutable_storage.insert(*local, ty);
                }
                self.env.slots.insert(*local, None);
                self.env.empty.remove(local);
            }
            StmtKind::Assign { local, value } if self.results.contains_key(local) => {
                self.store_result(*local, value)?;
            }
            StmtKind::Assign { local, value } => {
                let storage = self.mutable_storage.get(local).cloned().ok_or_else(|| {
                    Diagnostic::error("E2007", stmt.span, "assignment requires a mutable local")
                })?;
                // Linear storage is replaced like droppable storage: the old
                // value below must carry no live obligation (E3002).
                if !storage.copyable()
                    && !storage.droppable()
                    && !storage.has_linear()
                    && !crate::destruction::needs_cleanup(&storage)
                {
                    return Err(Diagnostic::unsupported(
                        stmt.span,
                        "non-Copy replacement requires owned storage summaries",
                    ));
                }
                let fresh = fresh_vector(value);
                let mut replacement = self.expr(value, Some(&storage))?;
                self.access(*local, &[], false, true, stmt.span)?;
                if let Some(old) = self.env.slots.get(local).and_then(Option::as_ref) {
                    self.drop_value(old, stmt.span, "old assignment value")?;
                }
                replacement.forget_copy_facts();
                self.env.slots.insert(*local, Some(replacement));
                self.env.empty.remove(local);
                if fresh {
                    self.env.empty.insert(*local);
                }
            }
            StmtKind::Store {
                local,
                path,
                indirect,
                union_member,
                value,
                ..
            } => {
                self.check_field_access(*local, path, *indirect, Access::Write, stmt.span)?;
                if *union_member {
                    self.writable(*local, *indirect, stmt.span)?;
                    let (member, prefix) = path.split_last().unwrap();
                    if self.env.slots.get(local).and_then(Option::as_ref).is_none() {
                        return Err(Diagnostic::error(
                            "E3001",
                            stmt.span,
                            "union storage has moved",
                        ));
                    }
                    let Ty::Record(record) = self.storage_type(*local, prefix, *indirect) else {
                        unreachable!("checked union assignment");
                    };
                    let replacement = self.expr(value, Some(&record.fields[*member].ty))?;
                    if !self.types_only {
                        self.access(*local, prefix, *indirect, true, stmt.span)?;
                        let target = self.canonical(*local, prefix, *indirect);
                        let tracked =
                            !target.indirect || self.env.storage.contains_key(&target.local);
                        let old = if tracked {
                            self.stored_unchecked(&target, stmt.span)?
                        } else {
                            ValueInfo::new(Ty::Record(record.clone()))
                        };
                        self.drop_value(&old, stmt.span, "previous union member")?;
                        if tracked {
                            self.write_stored(
                                &target,
                                ValueInfo::union(record, *member, replacement),
                            );
                        }
                    }
                    return Ok(true);
                }
                // Whole replacement through a reference (`*p = v`) stays an
                // explicit boundary; only field paths take the owned store.
                if !path.is_empty() && self.env.slots.get(local).is_some_and(Option::is_some) {
                    let storage = self.storage_type(*local, path, *indirect);
                    if !storage.copyable() {
                        self.store_owned(*local, path, *indirect, value, &storage, stmt.span)?;
                        return Ok(true);
                    }
                }
                self.selected(*local, path, *indirect, stmt.span)?;
                self.writable(*local, *indirect, stmt.span)?;
                let storage = self.storage_type(*local, path, *indirect);
                if !storage.copyable() && !storage.droppable() {
                    // Borrowed storage is always initialized, so overwriting
                    // an old value that still carries an obligation would
                    // drop it (§2.3.1, L96 ⑤): `replace` hands it back.
                    if self.types_only {
                        self.expr(value, Some(&storage))?;
                        return Ok(true);
                    }
                    let target = self.canonical(*local, path, *indirect);
                    let tracked = !target.indirect || self.env.storage.contains_key(&target.local);
                    let old = if tracked {
                        self.stored_unchecked(&target, stmt.span)?
                    } else {
                        ValueInfo::new(storage.clone())
                    };
                    self.drop_value(&old, stmt.span, "old referent")?;
                }
                if !storage.copyable() {
                    return Err(Diagnostic::unsupported(
                        stmt.span,
                        "non-Copy replacement requires owned storage summaries",
                    ));
                }
                self.expr(value, Some(&storage))?;
                // RHS evaluation can move a non-Copy ancestor while computing
                // a Copy replacement; the target must still exist afterwards.
                self.selected(*local, path, *indirect, stmt.span)?;
                self.access(*local, path, *indirect, true, stmt.span)?;
                if !self.types_only {
                    let reference = self.canonical(*local, path, *indirect);
                    if !reference.indirect || self.env.storage.contains_key(&reference.local) {
                        self.write_stored(&reference, ValueInfo::new(storage.widened()));
                    }
                }
            }
            StmtKind::AssignName { .. } | StmtKind::AssignPlace { .. } => {
                unreachable!("resolved assignment")
            }
            StmtKind::If {
                condition,
                then_body,
                else_body,
            } => {
                self.expr(condition, Some(&Ty::Bool))?;
                if self.types_only {
                    let original = self.env.clone();
                    self.block(then_body)?;
                    self.env = original.clone();
                    self.block(else_body)?;
                    self.env = original;
                    return Ok(true);
                }
                if let Some(truth) = known_bool(condition) {
                    return self.block(if truth { then_body } else { else_body });
                }
                let (then_entry, else_entry) = self.branch_states(condition, stmt.span);
                // A side a constant operand rules out is skipped, as for a
                // whole constant condition above.
                let (then_entry, else_entry) = match (then_entry, else_entry) {
                    (Some(then_entry), Some(else_entry)) => (then_entry, else_entry),
                    (Some(then_entry), None) => {
                        self.env = then_entry;
                        return self.block(then_body);
                    }
                    (None, Some(else_entry)) => {
                        self.env = else_entry;
                        return self.block(else_body);
                    }
                    (None, None) => unreachable!("branch_states keeps one result"),
                };
                self.env = then_entry;
                let then_normal = self.block(then_body)?;
                let then_env = self.env.clone();
                self.env = else_entry;
                let else_normal = self.block(else_body)?;
                match (then_normal, else_normal) {
                    (true, true) => self.env = self.join(then_env, self.env.clone(), stmt.span)?,
                    (true, false) => self.env = then_env,
                    (false, true) => {}
                    (false, false) => return Ok(false),
                }
            }
            StmtKind::While { condition, body } => {
                let entry = self.env.clone();
                let mut header = self.warm_header(point, &entry, stmt.span);
                loop {
                    self.env = header.clone();
                    self.expr(condition, Some(&Ty::Bool))?;
                    if self.types_only {
                        self.block(body)?;
                        self.env = header;
                        return Ok(true);
                    }
                    let truth = known_bool(condition);
                    if truth == Some(false) {
                        return Ok(true);
                    }
                    let (body_entry, after_condition) = self.branch_states(condition, stmt.span);
                    let Some(body_entry) = body_entry else {
                        self.env = after_condition.expect("branch_states keeps one result");
                        return Ok(true);
                    };
                    self.env = body_entry;
                    let body_normal = self.block(body)?;
                    if body_normal {
                        if self.env.consumed != header.consumed || self.env.absent != header.absent
                        {
                            return Err(Diagnostic::error(
                                "E3003",
                                stmt.span,
                                "loop backedge changes an input consumption obligation",
                            ));
                        }
                        let joined = self.join(header.clone(), self.env.clone(), stmt.span)?;
                        if joined != header {
                            // The next iteration must be checked with every
                            // case admitted by the backedge, including reads
                            // that were safe only on the first iteration.
                            header = joined;
                            continue;
                        }
                    }
                    self.loop_starts.insert(point, (entry, header));
                    let Some(after_condition) = after_condition else {
                        return Ok(false);
                    };
                    self.env = after_condition;
                    if truth == Some(true) {
                        return Ok(false);
                    }
                    break;
                }
            }
            StmtKind::WhileLet { value, arm } => {
                let entry = self.env.clone();
                let mut header = self.warm_header(point, &entry, stmt.span);
                let loans_before = self.loans.len();
                loop {
                    self.env = header.clone();
                    self.loans.truncate(loans_before);
                    let scrutinee = self.expr(value, None)?;
                    if crate::tagged::MatchOperand::of(&scrutinee.ty).is_some() {
                        return Err(Diagnostic::unsupported(
                            stmt.span,
                            "while let over a tagged class is not implemented",
                        ));
                    }
                    let Ty::Option(inner, cases) = scrutinee.ty.clone() else {
                        return Err(Diagnostic::error(
                            "E2001",
                            stmt.span,
                            format!("while let requires an Option value, found {}", scrutinee.ty),
                        ));
                    };
                    if self.types_only {
                        if let Some(local) = arm.pattern.local() {
                            self.env
                                .slots
                                .insert(local, Some(ValueInfo::new(inner.widened())));
                        }
                        self.block(&mut arm.body)?;
                        self.env = header;
                        return Ok(true);
                    }
                    let after_value = self.env.clone();
                    // The None edge leaves the loop; after `vec_pop(&mut v)`
                    // it proves `v` empty (§2.3 `pop`, L28).
                    let exit = cases.none().then(|| {
                        let mut exit = after_value.clone();
                        exit.absent.extend(scrutinee.origins());
                        if let Some(local) = popped_local(value) {
                            exit.empty.insert(local);
                        }
                        exit
                    });
                    arm.reachable = cases.some();
                    if cases.some() {
                        self.env = after_value;
                        let payload = scrutinee.payload();
                        let payload_local = arm.pattern.local();
                        match payload_local {
                            Some(local) => {
                                self.env.slots.insert(local, Some(payload));
                                self.env.empty.remove(&local);
                            }
                            None => self.drop_value(&payload, arm.span, "unbound Some payload")?,
                        }
                        if self.block(&mut arm.body)? {
                            if let Some(local) = payload_local {
                                if let Some(payload) = self.env.slots.remove(&local).flatten() {
                                    self.drop_value(
                                        &payload,
                                        arm.span,
                                        "Some payload at loop end",
                                    )?;
                                }
                            }
                            if self.env.consumed != header.consumed
                                || self.env.absent != header.absent
                            {
                                return Err(Diagnostic::error(
                                    "E3003",
                                    stmt.span,
                                    "loop backedge changes an input consumption obligation",
                                ));
                            }
                            let joined = self.join(header.clone(), self.env.clone(), stmt.span)?;
                            if joined != header {
                                header = joined;
                                continue;
                            }
                        }
                    }
                    self.loop_starts.insert(point, (entry, header));
                    let Some(exit) = exit else {
                        return Ok(false);
                    };
                    self.env = exit;
                    break;
                }
            }
            StmtKind::Eval(value) => {
                let loans_before = self.loans.len();
                let value = self.expr(value, None)?;
                self.drop_value(&value, stmt.span, "expression result")?;
                self.loans.truncate(loans_before);
            }
            StmtKind::Return(value) => {
                let value = self.expr(value, Some(self.result))?;
                self.finish_return(stmt.span, Some(&value))?;
                return Ok(false);
            }
            StmtKind::Block(body) => return self.block(body),
            StmtKind::Match {
                value,
                arms,
                result,
            } => {
                // Nested tail matches share the result of the outermost one.
                let outermost = result
                    .as_ref()
                    .map(|result| result.local)
                    .filter(|local| self.open_results.insert(*local));
                let normal = self.match_statement(value, arms, stmt.span)?;
                if let Some(local) = outermost {
                    self.open_results.remove(&local);
                    if self.types_only {
                        self.finish_result(local, stmt.span)?;
                    }
                }
                return Ok(normal);
            }
        }
        Ok(true)
    }
    fn match_statement(
        &mut self,
        value: &mut Expr,
        arms: &mut [Arm],
        span: Span,
    ) -> Result<bool, Diagnostic> {
        let explicit_borrow = matches!(
            value.kind,
            ExprKind::Borrow(_) | ExprKind::BorrowMut(_) | ExprKind::BorrowPlace { .. }
        );
        let loans_before = self.loans.len();
        let scrutinee = value;
        let value = self.expr(scrutinee, None)?;
        let popped = popped_local(scrutinee);
        let ty = value.ty.clone();
        if let Some(operand) = crate::tagged::MatchOperand::of(&ty) {
            if let crate::tagged::MatchOperand::Borrowed { .. } = operand {
                if !explicit_borrow {
                    return Err(Diagnostic::unsupported(
                        span,
                        "a borrowed match names its place explicitly, as in 'match &*reference'",
                    ));
                }
                // Arm bindings carry the operand loan; arms without a
                // binding leave the variant unborrowed.
                self.loans.truncate(loans_before);
            }
            return self.check_tagged_match(&value, operand, arms, span);
        }
        if matches!(&value.ty, Ty::SharedRef(inner) | Ty::MutRef(inner) if matches!(inner.as_ref(), Ty::Option(..)))
        {
            return Err(Diagnostic::unsupported(
                    span,
                    "borrowed match on the built-in logical Option is not supported; use the library Option",
                ));
        }
        let cases = match &value.ty {
            Ty::Option(_, cases) => *cases,
            other => {
                return Err(Diagnostic::error(
                    "E2001",
                    span,
                    format!("match requires Option or a tagged class, found {other}"),
                ))
            }
        };
        let original = self.env.clone();
        if self.types_only {
            // All arms have ordinary types, even when tags or earlier
            // patterns make them unreachable. No linear payload is made.
            for arm in arms {
                if arm.pattern.option_case().is_none() {
                    return Err(Diagnostic::error(
                        "E2004",
                        arm.span,
                        "unknown Option match case",
                    ));
                }
                self.env = original.clone();
                if let Some(local) = arm.pattern.local() {
                    self.env
                        .slots
                        .insert(local, Some(ValueInfo::new(value.payload().ty.widened())));
                }
                self.block(&mut arm.body)?;
            }
            self.env = original;
            return Ok(true);
        }
        let mut remaining = cases.0;
        let mut normal_envs = Vec::new();
        for arm in arms {
            let selected = remaining & arm.pattern.option_case().expect("checked Option pattern");
            remaining &= !selected;
            arm.reachable = selected != 0;
            for tag in [1, 2] {
                if selected & tag == 0 {
                    continue;
                }
                self.env = original.clone();
                let mut payload_local = None;
                if tag == 1 {
                    let payload = value.payload();
                    if let Some(local) = arm.pattern.local() {
                        self.env.slots.insert(local, Some(payload));
                        self.env.empty.remove(&local);
                        payload_local = Some(local);
                    } else {
                        self.drop_value(&payload, arm.span, "unbound Some payload")?;
                    }
                }
                if tag == 2 {
                    self.env.absent.extend(value.origins());
                    if let Some(local) = popped {
                        self.env.empty.insert(local);
                    }
                }
                let normal = self.block(&mut arm.body)?;
                if normal {
                    if let Some(local) = payload_local {
                        if let Some(payload) = self.env.slots.remove(&local).flatten() {
                            self.drop_value(&payload, arm.span, "Some payload at arm exit")?;
                        }
                    }
                    normal_envs.push(self.env.clone());
                }
            }
        }
        if remaining != 0 {
            return Err(Diagnostic::error(
                "E2004",
                span,
                "match does not cover all reachable Option cases",
            ));
        }
        self.join_match_arms(normal_envs, span)
    }
    fn declared_brands(&self, annotation: &Ty, span: Span) -> Result<(), Diagnostic> {
        let mut brands = BTreeSet::new();
        annotation.brands(&mut brands);
        if let Some(Brand::Param(name)) = brands
            .iter()
            .find(|b| !matches!(b, Brand::Param(n) if self.brands.contains(n)))
        {
            return Err(Diagnostic::error(
                "E2018",
                span,
                format!("undeclared region brand @{name}"),
            ));
        }
        Ok(())
    }
    /// The storage type of a match result: its `let` annotation, the function
    /// result for `return`, or the type the arms agreed on.
    fn declared_result(&self, local: usize, annotation: Option<&Ty>, returned: bool) -> Option<Ty> {
        if returned {
            Some(self.result.clone())
        } else {
            annotation
                .cloned()
                .or_else(|| self.result_types.get(&local).cloned())
        }
    }
    /// The declared storage type of a mutable local or of a field path directly
    /// below it. It exists even while the local's value is moved out.
    fn declared_storage(&self, target: &Expr) -> Option<&Ty> {
        match &target.kind {
            ExprKind::Read { local, .. } => self.mutable_storage.get(local),
            ExprKind::Field { value, name, .. } => {
                let mut ty = self.declared_storage(value)?;
                let Ty::Record(record) = ty else {
                    return None;
                };
                for index in record.projections.get(name)? {
                    let Ty::Record(record) = ty else {
                        return None;
                    };
                    ty = &record.fields[*index].ty;
                }
                Some(ty)
            }
            _ => None,
        }
    }
    /// The storage type an assignment to `target` accepts, without
    /// evaluating or accessing the place; the assignment checks that later.
    fn target_storage(&self, target: &Expr) -> Result<Ty, Diagnostic> {
        // The value may rebuild a moved local (§2.3.1 evaluates it first).
        // Only its type is needed here; the store checks that it is present.
        if let Some(ty) = self.declared_storage(target) {
            return Ok(ty.clone());
        }
        let place = self.place(target)?.ok_or_else(|| {
            Diagnostic::unsupported(
                target.span,
                "assignment requires a local, field or reference place",
            )
        })?;
        if place.path.is_empty() && !place.indirect {
            return self
                .mutable_storage
                .get(&place.local)
                .cloned()
                .ok_or_else(|| {
                    Diagnostic::error("E2007", target.span, "assignment requires a mutable local")
                });
        }
        Ok(self.storage_type(place.local, &place.path, place.indirect))
    }
    fn storable_result(ty: &Ty, span: Span) -> Result<(), Diagnostic> {
        if ty.contains_reference() || matches!(ty, Ty::Arena(_)) {
            return Err(Diagnostic::unsupported(
                span,
                "a match result holding a reference or an arena is not implemented",
            ));
        }
        Ok(())
    }
    /// An arm stores its value once into the match result (§2.6.1). Without
    /// an annotation or function result, the arms together fix the result
    /// type: arm values with a type of their own must agree, and an
    /// unsuffixed literal or `None` takes that type. Only when no arm has
    /// one do the defaults apply (§4.1). Arm order never matters.
    fn store_result(&mut self, local: usize, value: &mut Expr) -> Result<(), Diagnostic> {
        let fresh = fresh_vector(value);
        if self.inference
            && self.results[&local].inferred
            && self.typed_hint(value, false).is_none()
        {
            // Typed in the second pass, once every arm has been seen. Its
            // type with defaults applies only if no arm has one of its own.
            self.results.get_mut(&local).unwrap().waiting = true;
            if let Some(ty) = self.hint(value).or_else(|| self.default_hint(value)) {
                self.result_defaults
                    .entry(local)
                    .or_default()
                    .push((ty.widened(), value.span));
            }
            return Ok(());
        }
        let stored = if self.types_only && self.results[&local].inferred {
            let stored = self.expr(value, None)?;
            let ty = stored.ty.widened();
            Self::storable_result(&ty, value.span)?;
            match self.result_types.get(&local) {
                Some(previous) if !(ty.fits(previous) && previous.fits(&ty)) => {
                    return Err(Diagnostic::error(
                        "E2001",
                        value.span,
                        format!(
                            "match arms produce {previous} and {ty}; annotate the match result type"
                        ),
                    ));
                }
                Some(_) => {}
                None => {
                    self.result_types.insert(local, ty);
                }
            }
            stored
        } else {
            let storage = self.mutable_storage[&local].clone();
            self.expr(value, Some(&storage))?
        };
        self.env.slots.insert(local, Some(stored));
        self.env.empty.remove(&local);
        if fresh {
            self.env.empty.insert(local);
        }
        Ok(())
    }
    /// The ordinary type of a match used as an operand: its context is the
    /// operand's, as for an initializer. The ownership pass never sees it;
    /// `hoist` lowers it into statements in between (§2.6.1).
    fn operand_match(
        &mut self,
        value: &mut ValueMatch,
        expected: Option<&Ty>,
    ) -> Result<ValueInfo, Diagnostic> {
        assert!(
            self.types_only,
            "operand matches are lowered before ownership checking"
        );
        let local = value.local();
        if let StmtKind::Declare { annotation, .. } = &mut value.declare.kind {
            if annotation.is_none() {
                *annotation = expected.cloned();
            }
        }
        self.stmt(&mut value.declare)?;
        self.stmt(&mut value.statement)?;
        let ty = self
            .mutable_storage
            .get(&local)
            .or_else(|| self.result_types.get(&local))
            .cloned()
            .ok_or_else(|| {
                Diagnostic::error(
                    "E2003",
                    value.statement.span,
                    "a match without a normally completing arm needs a type from its context",
                )
            })?;
        Ok(ValueInfo::new(ty))
    }
    /// Before the inference pass reads a statement, infer each operand match
    /// in it whose arm values have a type of their own, so that type is a
    /// hint for the operands around the match, as a typed operand is (§2.6.1:
    /// the arms constrain the result together with its context).
    fn infer_ahead(&mut self, stmt: &mut Stmt) -> Result<(), Diagnostic> {
        crate::hoist::each_match(stmt, &mut |value| {
            let local = value.local();
            let annotated = matches!(
                value.declare.kind,
                StmtKind::Declare {
                    annotation: Some(_),
                    ..
                }
            );
            if annotated || !self.provisional.insert(local) {
                return Ok(());
            }
            self.ahead.insert(local);
            self.stmt(&mut value.declare)?;
            self.stmt(&mut value.statement)?;
            self.ahead.remove(&local);
            Ok(())
        })
    }
    /// After the ordinary type pass of a value match: the result is available
    /// to the reading statement, or a named result has no type at all.
    fn finish_result(&mut self, local: usize, span: Span) -> Result<(), Diagnostic> {
        let slot = self.results[&local];
        if self.inference && slot.inferred {
            if self.ahead.contains(&local) {
                // Settled ahead only by arm values with a type of their own;
                // otherwise the context decides later, and the defaults apply
                // only where an unsuffixed literal's would.
                let defaults = self.result_defaults.remove(&local).unwrap_or_default();
                if let Some((first, _)) = defaults.first() {
                    if defaults
                        .iter()
                        .all(|(ty, _)| ty.fits(first) && first.fits(ty))
                    {
                        self.ahead_defaults.insert(local, first.clone());
                    }
                }
            } else if !self.result_types.contains_key(&local) {
                // No arm value has a type of its own: the defaults must agree.
                let defaults = self.result_defaults.remove(&local).unwrap_or_default();
                if let Some((first, _)) = defaults.first() {
                    if let Some((other, span)) = defaults
                        .iter()
                        .find(|(ty, _)| !(ty.fits(first) && first.fits(ty)))
                    {
                        return Err(Diagnostic::error(
                            "E2001",
                            *span,
                            format!(
                                "match arms produce {first} and {other}; annotate the match result type"
                            ),
                        ));
                    }
                    self.result_types.insert(local, first.clone());
                    self.defaulted.insert(local);
                } else if slot.waiting {
                    return Err(Diagnostic::error(
                        "E2003",
                        span,
                        "the match arms have no type without context; annotate the match result type",
                    ));
                }
            }
            if self.result_types.contains_key(&local) {
                self.settled.insert(local);
            }
        }
        let ty = self
            .mutable_storage
            .get(&local)
            .or_else(|| self.result_types.get(&local))
            .cloned();
        match ty {
            Some(ty) => {
                self.env.slots.insert(local, Some(ValueInfo::new(ty)));
            }
            None if self.results[&local].named => {
                return Err(Diagnostic::error(
                    "E2003",
                    span,
                    "a match without a normally completing arm needs a type annotation to name its result",
                ));
            }
            None => {}
        }
        Ok(())
    }
}

/// A freshly created vector has length zero (§2.3 `new`).
fn fresh_vector(expr: &Expr) -> bool {
    matches!(
        expr.kind,
        ExprKind::Vector {
            op: crate::vector::Op::New | crate::vector::Op::NewIn,
            ..
        }
    )
}

/// The owned vector local exclusively borrowed by a `vec_pop(&mut v)`
/// scrutinee, whose `None` edge proves the vector empty (§2.3 `pop`).
fn popped_local(expr: &Expr) -> Option<usize> {
    let ExprKind::Vector {
        op: crate::vector::Op::Pop,
        args,
        ..
    } = &expr.kind
    else {
        return None;
    };
    match &args.first()?.kind {
        ExprKind::BorrowPlace {
            mutable: true,
            local,
            path,
            indirect: false,
            ..
        } if path.is_empty() => Some(*local),
        _ => None,
    }
}

/// Whether evaluating `expr` leaves every storage state unchanged, so a
/// condition may be refined after it has been evaluated as a whole.
/// D056 unit 2a / §3.2 ①: a caller must not choose a region identity. Every
/// brand in a signature is declared, and a result brand comes from a parameter.
fn check_brand_signature(function: &Function) -> Result<(), Diagnostic> {
    let mut inputs = BTreeSet::new();
    for param in &function.params {
        param.ty.brands(&mut inputs);
    }
    let mut outputs = BTreeSet::new();
    function.result.brands(&mut outputs);
    for brand in inputs.iter().chain(&outputs) {
        let Brand::Param(name) = brand else {
            unreachable!("signatures name only rigid brands")
        };
        if !function.brands.contains(name) {
            return Err(Diagnostic::error(
                "E2018",
                function.span,
                format!("undeclared region brand @{name} in '{}'", function.name),
            ));
        }
    }
    if let Some(forged) = outputs.difference(&inputs).next() {
        return Err(Diagnostic::error(
            "E2018",
            function.span,
            format!(
                "'{}' cannot let its caller choose region brand {forged}; a new region comes from arena_new()",
                function.name
            ),
        ));
    }
    Ok(())
}

fn side_effect_free(expr: &Expr) -> bool {
    match &expr.kind {
        ExprKind::Boolean(_)
        | ExprKind::ByteString(_)
        | ExprKind::Integer { .. }
        | ExprKind::Unit => true,
        ExprKind::ReadPlace { copy, .. } => *copy,
        ExprKind::ReadRef { .. } => true,
        ExprKind::Read { copy, .. } => *copy == Some(true),
        ExprKind::Unary { value, .. } => side_effect_free(value),
        ExprKind::Binary { left, right, .. } => side_effect_free(left) && side_effect_free(right),
        _ => false,
    }
}

pub fn check(program: &mut Program) -> Result<(), Diagnostic> {
    let signatures = program.functions.clone();
    let result_members = signatures
        .iter()
        .map(|function| {
            let Some(case) = &function.return_case else {
                return Ok(None);
            };
            let patterns = match &function.result {
                Ty::Record(record) => record
                    .invariant
                    .as_ref()
                    .and_then(|rule| rule.patterns.as_ref()),
                _ => None,
            };
            patterns
                .and_then(|patterns| patterns.get(case))
                .copied()
                .map(Some)
                .ok_or_else(|| {
                    Diagnostic::error(
                        "E2016",
                        function.span,
                        format!("'{case}' is not a public case of {}", function.result),
                    )
                })
        })
        .collect::<Result<Vec<_>, Diagnostic>>()?;
    for (function, result_member) in program
        .functions
        .iter_mut()
        .zip(result_members.iter().copied())
    {
        crate::destruction::check_cleanup_shape(&function.result, false, function.span)?;
        for param in &function.params {
            crate::destruction::check_cleanup_shape(&param.ty, false, param.span)?;
        }
        check_brand_signature(function)?;
        let Some(body) = &mut function.body else {
            continue;
        };
        let mut env = Env::default();
        for param in &function.params {
            env.slots
                .insert(param.local, Some(ValueInfo::new(param.ty.clone())));
            if let Ty::MutRef(inner) = &param.ty {
                if crate::records::contains_untagged_union(inner) {
                    // A write in this body can establish an active member
                    // without publishing that fact at an opaque call site.
                    env.storage
                        .insert(param.local, ValueInfo::new(*inner.clone()));
                }
            }
            if let Ty::SharedRef(inner) = &param.ty {
                if crate::records::contains_tagged(inner) {
                    env.storage
                        .insert(param.local, ValueInfo::new(*inner.clone()));
                }
            }
        }
        for param in &function.storage_params {
            let Ty::MutRef(inner) = &function.params[*param].ty else {
                unreachable!()
            };
            env.storage.insert(
                function.params[*param].local,
                ValueInfo::new(*inner.clone()),
            );
        }
        for (origin, leaf) in function.contract.iter().enumerate() {
            if leaf.borrowed {
                let local = function.params[leaf.param].local;
                let Ty::MutRef(inner) = &function.params[leaf.param].ty else {
                    unreachable!()
                };
                env.storage
                    .entry(local)
                    .or_insert_with(|| ValueInfo::new(*inner.clone()))
                    .set_owned(
                        &leaf.path,
                        ValueInfo::with_origin(leaf.ty.clone(), Some(origin)),
                        false,
                    );
            } else {
                env.slots
                    .get_mut(&function.params[leaf.param].local)
                    .unwrap()
                    .as_mut()
                    .unwrap()
                    .set_owned(
                        &leaf.path,
                        ValueInfo::with_origin(leaf.ty.clone(), Some(origin)),
                        false,
                    );
            }
        }
        let mut contract = function.contract.clone();
        for leaf in &mut contract {
            if let Some(crate::ownership::Destination::Storage { param, .. }) = &mut leaf.output {
                *param = function.params[*param].local;
            }
        }
        let mut checker = Checker {
            module_lines: &program.module_lines,
            brands: &function.brands,
            signatures: &signatures,
            result_members: &result_members,
            context: program.records.clone(),
            result: &function.result,
            result_member,
            return_source: function
                .borrow_contract
                .as_ref()
                .map(|source| match source {
                    crate::borrow::ReturnSource::Param { param, path } => ReturnContract::Param {
                        local: function.params[*param].local,
                        path: path.clone(),
                    },
                    crate::borrow::ReturnSource::Static => ReturnContract::Static,
                }),
            return_leaves: function
                .borrow_leaves
                .iter()
                .map(|leaf| (function.params[leaf.param].local, leaf.clone()))
                .collect(),
            locals: &function.locals,
            contract: &contract,
            storage_params: function
                .storage_params
                .iter()
                .map(|param| {
                    let Ty::MutRef(inner) = &function.params[*param].ty else {
                        unreachable!()
                    };
                    (function.params[*param].local, *inner.clone())
                })
                .collect(),
            element_roots: BTreeMap::new(),
            splits: BTreeMap::new(),
            mutable_storage: BTreeMap::new(),
            types_only: true,
            destructor_receiver: function
                .destructor
                .as_ref()
                .map(|_| function.params[0].local),
            loans: Vec::new(),
            origins: BTreeMap::new(),
            next_loan: function.locals.len(),
            liveness: Liveness::default(),
            live: Live::default(),
            env: env.clone(),
            loop_starts: BTreeMap::new(),
            results: BTreeMap::new(),
            result_types: BTreeMap::new(),
            open_results: BTreeSet::new(),
            inference: true,
            result_defaults: BTreeMap::new(),
            settled: BTreeSet::new(),
            defaulted: BTreeSet::new(),
            provisional: BTreeSet::new(),
            ahead: BTreeSet::new(),
            ahead_defaults: BTreeMap::new(),
        };
        // Check every ordinary type before selecting ownership paths. Reuse
        // the same expression rules, but keep all values available in this pass.
        checker.block(body)?;
        checker.inference = false;
        if checker.results.values().any(|slot| slot.inferred) {
            // Check every arm again, now against the inferred result types.
            checker.mutable_storage.clear();
            checker.loans.clear();
            checker.env = env.clone();
            checker.block(body)?;
        }
        // Operand matches become statements before their full expression.
        crate::hoist::lower(body)?;
        checker.types_only = false;
        checker.mutable_storage.clear();
        checker.loans.clear();
        checker.loop_starts.clear();
        checker.env = env;
        for param in &function.params {
            if matches!(
                param.ty,
                Ty::SharedRef(_) | Ty::MutRef(_) | Ty::Slice(_) | Ty::SliceMut(_)
            ) {
                let reference = Reference {
                    local: param.local,
                    path: Vec::new(),
                    indirect: true,
                    exclusive: matches!(param.ty, Ty::MutRef(_)),
                    is_static: false,
                    id: param.local,
                    parents: BTreeSet::new(),
                };
                checker.origins.insert(reference.id, reference.clone());
                checker
                    .env
                    .slots
                    .get_mut(&param.local)
                    .unwrap()
                    .as_mut()
                    .unwrap()
                    .reference = Some(reference);
            }
        }
        checker.liveness = Liveness::analyze(body);
        if checker.block(body)? {
            if function.result != Ty::Unit {
                return Err(Diagnostic::error(
                    "E2001",
                    function.span,
                    format!(
                        "'{}' can reach its end without returning {}",
                        function.name, function.result
                    ),
                ));
            }
            checker.finish_return(function.span, None)?;
            body.push(Stmt {
                kind: StmtKind::Return(Expr {
                    checked_ty: Some(Ty::Unit),
                    kind: ExprKind::Unit,
                    span: function.span,
                }),
                span: function.span,
            });
        }
    }
    Ok(())
}
