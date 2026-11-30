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

/// Never publish an executable which silently omits a checked destructor.
pub(crate) fn require_cleanup_lowering(program: &Program) -> Result<(), Diagnostic> {
    if let Some(f) = program.functions.iter().find(|f| f.destructor.is_some()) {
        return Err(Diagnostic::unsupported(
            f.span,
            "destructor contracts were checked; explicit cleanup lowering is not implemented yet",
        ));
    }
    Ok(())
}
