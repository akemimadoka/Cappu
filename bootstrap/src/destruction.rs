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

/// Native execution is gated until its lowering uses the same cleanup rules.
pub(crate) fn require_native_cleanup(program: &Program) -> Result<(), Diagnostic> {
    if let Some(ty) = program.types.iter().find(|ty| ty.destructor.is_some()) {
        return Err(Diagnostic::unsupported(
            ty.span,
            "C11 destructor cleanup is not implemented yet",
        ));
    }
    Ok(())
}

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
                StmtKind::Match { value, arms } => {
                    for arm in arms {
                        if let (
                            Pattern::Some {
                                name: Some(_),
                                local,
                            },
                            Some(Ty::Option(inner, _)),
                        ) = (&arm.pattern, &value.checked_ty)
                        {
                            locals[*local] = Some(inner.widened());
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

/// Detect cleanup obligations without expanding shared record graphs.
pub(crate) fn has_custom(ty: &Ty) -> bool {
    fn visit(ty: &Ty, seen: &mut std::collections::BTreeSet<usize>) -> bool {
        match ty {
            Ty::Record(record) if seen.insert(record.id) => {
                record.destructor.is_some() || record.fields.iter().any(|f| visit(&f.ty, seen))
            }
            Ty::Option(inner, _) => visit(inner, seen),
            _ => false,
        }
    }
    visit(ty, &mut std::collections::BTreeSet::new())
}
