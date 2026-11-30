use crate::{
    borrow::Reference,
    liveness::{self, Liveness},
    scalar::{IntTy, UnaryOp},
    syntax::*,
    value_info::ValueInfo,
    Diagnostic,
};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Default, PartialEq, Eq)]
struct Env {
    slots: BTreeMap<usize, Option<ValueInfo>>,
    consumed: BTreeSet<(usize, String)>,
    absent: BTreeSet<usize>,
}

#[derive(Clone)]
struct Place {
    local: usize,
    path: Vec<usize>,
    spans: Vec<Span>,
    indirect: bool,
}

struct Checker<'a> {
    signatures: &'a [Function],
    result: &'a Ty,
    return_source: Option<(usize, Vec<usize>)>,
    locals: &'a [(String, Span)],
    contract: &'a [crate::ownership::Leaf],
    mutable_storage: BTreeMap<usize, Ty>,
    types_only: bool,
    loans: Vec<Reference>,
    origins: BTreeMap<usize, Reference>,
    next_loan: usize,
    liveness: Liveness,
    live: BTreeSet<usize>,
    env: Env,
}

impl Checker<'_> {
    fn canonical(&self, local: usize, path: &[usize], indirect: bool) -> Reference {
        if indirect {
            let root = self.env.slots[&local].as_ref().unwrap();
            let mut result = root.reference.clone().expect("reference provenance");
            result.path.extend(path);
            result
        } else {
            Reference {
                local,
                path: path.to_vec(),
                indirect: false,
                exclusive: false,
                id: usize::MAX,
                parents: BTreeSet::new(),
            }
        }
    }
    fn active_loans(&self) -> Vec<&Reference> {
        let mut ids = BTreeSet::new();
        for local in &self.live {
            if let Some(reference) = self
                .env
                .slots
                .get(local)
                .and_then(Option::as_ref)
                .and_then(|value| value.reference.as_ref())
            {
                ids.insert(reference.id);
                ids.extend(&reference.parents);
            }
        }
        for reference in &self.loans {
            ids.insert(reference.id);
            ids.extend(&reference.parents);
        }
        ids.iter().filter_map(|id| self.origins.get(id)).collect()
    }
    fn invalidate(&mut self, reference: &Reference) {
        if self.types_only || reference.indirect || !reference.exclusive {
            return;
        }
        let root = self
            .env
            .slots
            .get_mut(&reference.local)
            .and_then(Option::as_mut)
            .expect("borrowed owner");
        let mut selected = root.projected(&reference.path).expect("borrowed place");
        selected.forget_copy_facts();
        root.replace(&reference.path, selected);
        root.forget_copy_facts();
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
        if self.active_loans().iter().any(|loan| {
            loan.id != target.id
                && !target.parents.contains(&loan.id)
                && loan.local == target.local
                && loan.indirect == target.indirect
                && (write || loan.exclusive)
                && (loan.path.starts_with(&target.path) || target.path.starts_with(&loan.path))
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
        if indirect {
            let (Ty::SharedRef(inner) | Ty::MutRef(inner)) = &root.ty else {
                unreachable!()
            };
            let mut ty = inner.as_ref();
            for index in path {
                let Ty::Record(record) = ty else {
                    unreachable!()
                };
                ty = &record.fields[*index].ty;
            }
            Ok(ValueInfo::new(ty.clone()))
        } else {
            root.projected(path)
                .filter(ValueInfo::initialized)
                .ok_or_else(|| {
                    Diagnostic::error("E3001", span, "borrow or read of an uninitialized place")
                })
        }
    }
    fn hint(&self, expr: &Expr) -> Option<Ty> {
        match &expr.kind {
            ExprKind::Record { record, .. } => Some(Ty::Record(record.clone())),
            ExprKind::Field { value, name, .. } => {
                let mut ty = self.hint(value)?;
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
            ExprKind::Deref(value) => match self.hint(value)? {
                Ty::SharedRef(inner) | Ty::MutRef(inner) => Some(*inner),
                _ => None,
            },
            ExprKind::Call { function, .. } => Some(self.signatures[*function].result.clone()),
            ExprKind::Integer {
                suffix: Some(kind), ..
            } => Some(Ty::Int(*kind)),
            ExprKind::Boolean(_) => Some(Ty::Bool),
            ExprKind::Unary { value, .. } => self.hint(value),
            ExprKind::Binary { op, left, right } if !op.comparison() && !op.logical() => {
                self.hint(left).or_else(|| self.hint(right))
            }
            _ => None,
        }
    }
    fn expect(
        &self,
        value: ValueInfo,
        expected: Option<&Ty>,
        span: Span,
    ) -> Result<ValueInfo, Diagnostic> {
        if let Some(expected) = expected {
            if !value.ty.fits(expected) {
                return Err(Diagnostic::error(
                    "E2001",
                    span,
                    format!("expected {expected}, found {}", value.ty),
                ));
            }
        }
        Ok(value)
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
    fn expr(&mut self, expr: &mut Expr, expected: Option<&Ty>) -> Result<ValueInfo, Diagnostic> {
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
        let value = match &mut expr.kind {
            ExprKind::BorrowPlace {
                local,
                path,
                indirect,
                mutable,
                ..
            } => {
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
                    let mut reference = self.canonical(*local, path, *indirect);
                    if *indirect {
                        reference.parents.insert(reference.id);
                    }
                    reference.id = self.next_loan;
                    self.next_loan += 1;
                    reference.exclusive = *mutable;
                    self.invalidate(&reference);
                    self.origins.insert(reference.id, reference.clone());
                    self.loans.push(reference.clone());
                    value.reference = Some(reference);
                }
                value
            }
            ExprKind::ReadRef { local, path, .. } => {
                let value = self.selected(*local, path, true, expr.span)?;
                self.access(*local, path, true, false, expr.span)?;
                if !value.ty.copyable() && !self.types_only {
                    if self
                        .env
                        .slots
                        .get(local)
                        .and_then(Option::as_ref)
                        .is_some_and(|root| matches!(root.ty, Ty::MutRef(_)))
                    {
                        return Err(Diagnostic::unsupported(expr.span,
                            "moving from an exclusive reference requires borrowed storage summaries and restoration"));
                    }
                    return Err(Diagnostic::error(
                        "E3005",
                        expr.span,
                        "cannot move a non-Copy value through a shared reference",
                    ));
                }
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
                if !inner.copyable() && !self.types_only {
                    return Err(if matches!(reference.ty, Ty::MutRef(_)) {
                        Diagnostic::unsupported(
                            expr.span,
                            "moving from an exclusive reference requires storage restoration",
                        )
                    } else {
                        Diagnostic::error(
                            "E3005",
                            expr.span,
                            "cannot move a non-Copy value through a shared reference",
                        )
                    });
                }
                self.loans.truncate(loans_before);
                ValueInfo::new(*inner.clone())
            }
            ExprKind::Borrow(_) | ExprKind::BorrowMut(_) => {
                unreachable!("checked reference place")
            }
            ExprKind::ReadPlace {
                local, path, copy, ..
            } => {
                let moving = !self.selected(*local, path, false, expr.span)?.ty.copyable();
                self.access(*local, path, false, moving, expr.span)?;
                let root = self
                    .env
                    .slots
                    .get_mut(local)
                    .and_then(Option::as_mut)
                    .ok_or_else(|| {
                        Diagnostic::error("E3001", expr.span, "field access after whole-value move")
                    })?;
                let selected = root
                    .projected(path)
                    .filter(ValueInfo::initialized)
                    .ok_or_else(|| {
                        Diagnostic::error(
                            "E3001",
                            expr.span,
                            "field was moved or contains moved members",
                        )
                    })?;
                *copy = selected.ty.copyable();
                if !*copy && !self.types_only {
                    root.take(path).expect("initialized place")
                } else {
                    selected
                }
            }
            ExprKind::Construct { .. } => unreachable!("resolved record"),
            ExprKind::Record { record, fields } => {
                let mut seen = BTreeSet::new();
                let mut members = BTreeMap::new();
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
                    members.insert(index, Some(self.expr(value, Some(&field.ty))?));
                }
                if seen.len() != record.fields.len() {
                    return Err(Diagnostic::error(
                        "E2008",
                        expr.span,
                        "missing constructor fields",
                    ));
                }
                ValueInfo::record(record.clone(), members)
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
                    let selected = record.projected_type(path).clone();
                    if !selected.copyable() && !self.types_only {
                        return Err(if matches!(value.ty, Ty::MutRef(_)) {
                            Diagnostic::unsupported(
                                expr.span,
                                "moving from an exclusive reference requires storage restoration",
                            )
                        } else {
                            Diagnostic::error(
                                "E3005",
                                expr.span,
                                "cannot move a non-Copy value through a shared reference",
                            )
                        });
                    }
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
                    let selected = value.take(path).expect("initialized temporary field");
                    self.drop_value(&value, expr.span, "remaining temporary fields")?;
                    selected
                }
            }
            ExprKind::Unit => ValueInfo::new(Ty::Unit),
            ExprKind::Boolean(_) => ValueInfo::new(Ty::Bool),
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
                let hint = if *op == UnaryOp::Not {
                    Some(Ty::Bool)
                } else {
                    expected.cloned()
                };
                let value = self.expr(value, hint.as_ref())?;
                let valid = match op {
                    UnaryOp::Not => value.ty == Ty::Bool,
                    UnaryOp::Neg => value.ty == Ty::Int(IntTy::I32),
                };
                if !valid {
                    return Err(Diagnostic::error(
                        "E2005",
                        expr.span,
                        "invalid unary operand type",
                    ));
                }
                value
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
                let is_copy = value.ty.copyable();
                *copy = Some(is_copy);
                if value.reference.is_some() {
                    self.access(*local, &[], true, !is_copy, expr.span)?;
                    if !self.types_only {
                        self.loans.push(value.reference.clone().unwrap());
                    }
                } else {
                    self.access(*local, &[], false, !is_copy, expr.span)?;
                }
                if !is_copy && !self.types_only {
                    self.env.slots.insert(*local, None);
                }
                value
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
            ExprKind::Call { function, args } => {
                let loans_before = self.loans.len();
                let signature = &self.signatures[*function];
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
                let completed = self.loans.split_off(loans_before);
                for loan in &completed {
                    self.invalidate(loan);
                }
                let mut result = ValueInfo::new(signature.result.clone());
                if let Some(source) = &signature.borrow_contract {
                    if !self.types_only {
                        let mut reference = values[source.param]
                            .reference
                            .clone()
                            .expect("reference input");
                        reference.parents.insert(reference.id);
                        reference.id = self.next_loan;
                        self.next_loan += 1;
                        reference.path.extend(&source.path);
                        reference.exclusive = matches!(signature.result, Ty::MutRef(_));
                        self.origins.insert(reference.id, reference.clone());
                        self.loans.push(reference.clone());
                        result.reference = Some(reference);
                    }
                }
                for leaf in signature.contract.iter().filter(|_| !self.types_only) {
                    let Some((mut value, present)) = values[leaf.param].owned_projected(&leaf.path)
                    else {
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
                        result.set_owned(output, value, present);
                    }
                }
                result
            }
            ExprKind::Name(_) | ExprKind::CallName { .. } => {
                unreachable!("name resolution must precede checking")
            }
        };
        let value = self.expect(value, expected, expr.span)?;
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
        if let Some((local, path)) = &self.return_source {
            if !result
                .and_then(|v| v.reference.as_ref())
                .is_some_and(|reference| {
                    reference.indirect
                        && reference.local == *local
                        && reference.path == *path
                        && (!matches!(self.result, Ty::MutRef(_)) || reference.exclusive)
                })
            {
                return Err(Diagnostic::error("E3010", span,
                    "returned reference does not match the declared borrowed parameter and field path"));
            }
        }
        for (local, value) in &self.env.slots {
            if let Some(value) = value {
                self.drop_value(value, span, &format!("'{}'", self.locals[*local].0))?;
            }
        }
        for (origin, leaf) in self.contract.iter().enumerate() {
            if self.env.absent.contains(&origin) {
                continue;
            }
            let routed = if let Some(output) = &leaf.output {
                result
                    .and_then(|value| value.owned_projected(output))
                    .is_some_and(|(value, _)| {
                        value.origin == Some(origin) && value.ty == leaf.remaining_ty()
                    })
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
        Ok(())
    }
    fn join(&self, a: Env, b: Env, span: Span) -> Result<Env, Diagnostic> {
        let discharged = |env: &Env| {
            let mut done = env.consumed.clone();
            for origin in &env.absent {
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
        joined.consumed = a_done
            .into_iter()
            .filter(|(origin, _)| !joined.absent.contains(origin))
            .collect();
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
        Ok(joined)
    }
    fn block(&mut self, body: &mut Block) -> Result<bool, Diagnostic> {
        let before: BTreeSet<_> = self.env.slots.keys().copied().collect();
        let mut normal = true;
        for stmt in body {
            if !normal && !self.types_only {
                break;
            }
            let next = self.stmt(stmt)?;
            normal = self.types_only || next;
        }
        if normal {
            let introduced: Vec<_> = self
                .env
                .slots
                .keys()
                .filter(|id| !before.contains(id))
                .copied()
                .collect();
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
        if let StmtKind::AssignPlace { target, value } = &stmt.kind {
            let place = self.place(target)?.ok_or_else(|| {
                Diagnostic::unsupported(
                    target.span,
                    "assignment requires a local, field or reference place",
                )
            })?;
            let mut spans = place.spans;
            spans.reverse();
            stmt.kind = StmtKind::Store {
                local: place.local,
                path: place.path,
                indirect: place.indirect,
                base_spans: spans,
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
                let mut value = self.expr(value, annotation.as_ref())?;
                if value.ty.contains_reference()
                    && (!matches!(value.ty, Ty::SharedRef(_) | Ty::MutRef(_)) || *mutable)
                {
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
                }
            }
            StmtKind::Assign { local, value } => {
                let storage = self.mutable_storage.get(local).cloned().ok_or_else(|| {
                    Diagnostic::error("E2007", stmt.span, "assignment requires a mutable local")
                })?;
                if !storage.copyable() {
                    return Err(Diagnostic::unsupported(
                        stmt.span,
                        "non-Copy replacement requires owned storage summaries",
                    ));
                }
                self.expr(value, Some(&storage))?;
                self.access(*local, &[], false, true, stmt.span)?;
                if let Some(old) = self.env.slots.get(local).and_then(Option::as_ref) {
                    self.drop_value(old, stmt.span, "old assignment value")?;
                }
                let replacement = ValueInfo::new(storage);
                self.env.slots.insert(*local, Some(replacement));
            }
            StmtKind::Store {
                local,
                path,
                indirect,
                value,
                ..
            } => {
                self.selected(*local, path, *indirect, stmt.span)?;
                self.writable(*local, *indirect, stmt.span)?;
                let storage = self.storage_type(*local, path, *indirect);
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
                if !*indirect {
                    let root = self
                        .env
                        .slots
                        .get_mut(local)
                        .and_then(Option::as_mut)
                        .unwrap();
                    root.replace(path, ValueInfo::new(storage.widened()));
                    root.forget_copy_facts();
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
                let original = self.env.clone();
                let then_normal = self.block(then_body)?;
                let then_env = self.env.clone();
                self.env = original;
                let else_normal = self.block(else_body)?;
                match (then_normal, else_normal) {
                    (true, true) => self.env = self.join(then_env, self.env.clone(), stmt.span)?,
                    (true, false) => self.env = then_env,
                    (false, true) => {}
                    (false, false) => return Ok(false),
                }
            }
            StmtKind::While { condition, body } => {
                let header = self.env.clone();
                self.expr(condition, Some(&Ty::Bool))?;
                if self.types_only {
                    self.block(body)?;
                    self.env = header;
                    return Ok(true);
                }
                let after_condition = self.env.clone();
                let truth = known_bool(condition);
                if truth == Some(false) {
                    return Ok(true);
                }
                let body_normal = self.block(body)?;
                if body_normal && self.env != header {
                    return Err(Diagnostic::error(
                        "E3003",
                        stmt.span,
                        "loop backedge changes ownership or an input consumption obligation",
                    ));
                }
                self.env = after_condition;
                if truth == Some(true) {
                    return Ok(false);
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
            StmtKind::Match { value, arms } => {
                let value = self.expr(value, None)?;
                let cases = match &value.ty {
                    Ty::Option(_, cases) => *cases,
                    other => {
                        return Err(Diagnostic::error(
                            "E2001",
                            stmt.span,
                            format!("match requires Option, found {other}"),
                        ))
                    }
                };
                let original = self.env.clone();
                if self.types_only {
                    // All arms have ordinary types, even when tags or earlier
                    // patterns make them unreachable. No linear payload is made.
                    for arm in arms {
                        self.env = original.clone();
                        if let Pattern::Some {
                            name: Some(_),
                            local,
                        } = arm.pattern
                        {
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
                    let selected = remaining
                        & match arm.pattern {
                            Pattern::Some { .. } => 1,
                            Pattern::None => 2,
                            Pattern::Wildcard => 3,
                        };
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
                            if let Pattern::Some {
                                name: Some(_),
                                local,
                            } = &arm.pattern
                            {
                                self.env.slots.insert(*local, Some(payload));
                                payload_local = Some(*local);
                            } else {
                                self.drop_value(&payload, arm.span, "unbound Some payload")?;
                            }
                        }
                        if tag == 2 {
                            self.env.absent.extend(value.origins());
                        }
                        let normal = self.block(&mut arm.body)?;
                        if normal {
                            if let Some(local) = payload_local {
                                if let Some(payload) = self.env.slots.remove(&local).flatten() {
                                    self.drop_value(
                                        &payload,
                                        arm.span,
                                        "Some payload at arm exit",
                                    )?;
                                }
                            }
                            normal_envs.push(self.env.clone());
                        }
                    }
                }
                if remaining != 0 {
                    return Err(Diagnostic::error(
                        "E2004",
                        stmt.span,
                        "match does not cover all reachable Option cases",
                    ));
                }
                let mut iter = normal_envs.into_iter();
                if let Some(mut joined) = iter.next() {
                    for other in iter {
                        joined = self.join(joined, other, stmt.span)?;
                    }
                    self.env = joined;
                } else {
                    return Ok(false);
                }
            }
        }
        Ok(true)
    }
}

pub fn check(program: &mut Program) -> Result<(), Diagnostic> {
    let signatures = program.functions.clone();
    for function in &mut program.functions {
        let Some(body) = &mut function.body else {
            continue;
        };
        let mut env = Env::default();
        for param in &function.params {
            env.slots
                .insert(param.local, Some(ValueInfo::new(param.ty.clone())));
        }
        for (origin, leaf) in function.contract.iter().enumerate() {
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
        let mut checker = Checker {
            signatures: &signatures,
            result: &function.result,
            return_source: function
                .borrow_contract
                .as_ref()
                .map(|source| (function.params[source.param].local, source.path.clone())),
            locals: &function.locals,
            contract: &function.contract,
            mutable_storage: BTreeMap::new(),
            types_only: true,
            loans: Vec::new(),
            origins: BTreeMap::new(),
            next_loan: function.locals.len(),
            liveness: Liveness::default(),
            live: BTreeSet::new(),
            env: env.clone(),
        };
        // Check every ordinary type before selecting ownership paths. Reuse
        // the same expression rules, but keep all values available in this pass.
        checker.block(body)?;
        checker.types_only = false;
        checker.mutable_storage.clear();
        checker.loans.clear();
        checker.env = env;
        for param in &function.params {
            if matches!(param.ty, Ty::SharedRef(_) | Ty::MutRef(_)) {
                let reference = Reference {
                    local: param.local,
                    path: Vec::new(),
                    indirect: true,
                    exclusive: matches!(param.ty, Ty::MutRef(_)),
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
