//! Definition-time destructor contracts. Cleanup execution is a separate phase.
use crate::{syntax::*, Diagnostic};

pub(crate) fn bind_receivers(program: &mut Program) -> Result<(), Diagnostic> {
    for function in &mut program.functions {
        if let Some(owner) = &function.destructor {
            let args = function
                .generics
                .iter()
                .map(|p| Ty::Record(crate::generics::parameter(p)))
                .collect::<Vec<_>>();
            let record =
                crate::records::nominal_instance(owner, &args, &program.records, function.span)?;
            function.params[0].ty = Ty::MutRef(Box::new(Ty::Record(record)));
        }
    }
    Ok(())
}

pub(crate) fn validate_definitions(program: &Program) -> Result<(), Diagnostic> {
    for (id, function) in program.functions.iter().enumerate() {
        if function.destructor.is_none() {
            continue;
        }
        let Ty::MutRef(inner) = &function.params[0].ty else {
            unreachable!()
        };
        let Ty::Record(record) = inner.as_ref() else {
            unreachable!()
        };
        let contract = record.destructor.as_ref().expect("bound destructor");
        if contract.function != id
            || contract.types.len() != function.generics.len()
            || !contract.enabled
            || !record.droppable
        {
            return Err(Diagnostic::error("E2014",function.span,
                "destructor definition must prove every owned field is droppable under its declared type conditions"));
        }
    }
    Ok(())
}

/// Partial moves are a static access restriction, including on dead paths and
/// for instances whose type-conditional destructor is currently unavailable.
pub(crate) fn partial_move(
    ty: &Ty,
    path: &[usize],
    moving: bool,
    span: Span,
) -> Result<(), Diagnostic> {
    if !moving {
        return Ok(());
    }
    let mut current = ty;
    for index in path {
        let Ty::Record(record) = current else {
            unreachable!("resolved field path")
        };
        if record.destructor.is_some() {
            return Err(Diagnostic::error(
                "E3012",
                span,
                "cannot move a non-Copy field out of a type declaring a custom destructor",
            ));
        }
        current = &record.fields[*index].ty;
    }
    Ok(())
}

pub(crate) const CLEANUP_DEPTH_LIMIT: usize = 128;
pub(crate) const CALL_DEPTH_LIMIT: usize = 256;

/// Type information for storage that can remain initialized at a lexical exit.
/// IDs are assigned in lexical binding order, including parameters and arms.
pub(crate) fn local_types(function: &Function) -> Vec<Option<Ty>> {
    fn block(body: &Block, locals: &mut [Option<Ty>]) {
        for statement in body {
            match &statement.kind {
                StmtKind::Let {
                    name, local, value, ..
                } if name != "_" => {
                    locals[*local] = value.checked_ty.as_ref().map(Ty::widened);
                }
                StmtKind::If {
                    then_body,
                    else_body,
                    ..
                } => {
                    block(then_body, locals);
                    block(else_body, locals);
                }
                StmtKind::While { body, .. } | StmtKind::Block(body) => block(body, locals),
                StmtKind::WhileLet { value, arm } => {
                    if let (Some(local), Some(Ty::Option(inner, _))) =
                        (arm.pattern.local(), value.checked_ty.as_ref())
                    {
                        locals[local] = Some(inner.widened());
                    }
                    block(&arm.body, locals);
                }
                StmtKind::Declare { local, ty, .. } => {
                    locals[*local] = ty.clone();
                }
                StmtKind::Match { value, arms, .. } => {
                    for arm in arms {
                        if let Some(local) = arm.pattern.local() {
                            let operand = value.checked_ty.as_ref();
                            let binding = match operand {
                                Some(Ty::Option(inner, _)) => inner.widened(),
                                _ => {
                                    let operand = operand
                                        .and_then(crate::tagged::MatchOperand::of)
                                        .expect("checked match binding");
                                    let record = operand.record();
                                    let rule =
                                        record.invariant.as_ref().expect("checked tagged match");
                                    let (case, _) = arm.pattern.member_name().unwrap();
                                    operand.binding_type(rule.patterns.as_ref().unwrap()[case])
                                }
                            };
                            locals[local] = Some(binding);
                        }
                        block(&arm.body, locals);
                    }
                }
                _ => {}
            }
        }
    }
    let mut locals = vec![None; function.locals.len()];
    for param in &function.params {
        locals[param.local] = Some(param.ty.clone());
    }
    if let Some(body) = &function.body {
        block(body, &mut locals);
    }
    locals
}

/// Detect observable cleanup without expanding shared record graphs.
pub(crate) fn needs_cleanup(ty: &Ty) -> bool {
    fn visit(ty: &Ty, seen: &mut std::collections::BTreeSet<usize>) -> bool {
        match ty {
            Ty::Record(record) if seen.insert(record.id) => {
                record.destructor.is_some() || record.fields.iter().any(|f| visit(&f.ty, seen))
            }
            Ty::Option(inner, _) => visit(inner, seen),
            // Region storage is freed with its arena; only elements remain.
            Ty::Vector(item, Some(_)) => visit(item, seen),
            Ty::HeapSlot(_) | Ty::Owned(_) | Ty::Vector(..) | Ty::Arena(_) => true,
            _ => false,
        }
    }
    visit(ty, &mut std::collections::BTreeSet::new())
}

/// A native cleanup route must know which overlapping member is initialized.
/// Only the direct payload of a validated tagged class has a discriminant.
pub(crate) fn check_cleanup_shape(
    ty: &Ty,
    covered_union: bool,
    span: Span,
) -> Result<(), Diagnostic> {
    fn uncovered(
        ty: &Ty,
        covered: bool,
        seen: &mut std::collections::BTreeSet<(usize, bool)>,
    ) -> bool {
        match ty {
            Ty::Record(record) if seen.insert((record.id, covered)) => {
                if record.is_union && !covered && needs_cleanup(ty) {
                    return true;
                }
                record.fields.iter().enumerate().any(|(i, field)| {
                    let covered = record
                        .invariant
                        .as_ref()
                        .is_some_and(|rule| rule.payload == i);
                    uncovered(&field.ty, covered, seen)
                })
            }
            Ty::Option(inner, _)
            | Ty::Owned(inner)
            | Ty::Vector(inner, _)
            | Ty::HeapSlot(inner)
            | Ty::SharedRef(inner)
            | Ty::MutRef(inner)
            | Ty::Slice(inner)
            | Ty::SliceMut(inner) => uncovered(inner, false, seen),
            _ => false,
        }
    }
    if uncovered(ty, covered_union, &mut std::collections::BTreeSet::new()) {
        return Err(Diagnostic::unsupported(
            span,
            "a union member with cleanup must be stored under its checked explicit tag",
        ));
    }
    Ok(())
}
