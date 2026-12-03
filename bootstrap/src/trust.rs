//! Capability primitives (§2.2.1): an `unsafe extern fn` may grant or
//! discharge only capabilities declared by its own module.
use crate::{
    ownership::{leaves, Destination, Path, Step},
    syntax::{Function, Program, Ty},
    Diagnostic,
};
use std::collections::BTreeSet;

/// The module part of a resolved project name (`$p0::protocol::Live`).
/// Single-file programs have no module prefix and always agree.
fn module_of(name: &str) -> &str {
    name.rsplit_once("::").map_or("", |(module, _)| module)
}

/// Whether a path is reached only on some executions (an Option payload or
/// one case of a tagged value). Such an input cannot vouch for an output.
fn conditional(path: &[Step]) -> bool {
    path.iter()
        .any(|step| matches!(step, Step::Some | Step::Variant { .. }))
}

/// Capabilities the primitive newly grants or explicitly discharges, counted
/// per output leaf: each result leaf, and each leaf written back into an
/// exclusive storage parameter. A capability on an output leaf is preserved
/// only when one unconditional input leaf is routed to exactly that leaf and
/// still holds it afterwards; anything else on that leaf is a new grant. Each
/// input leaf has at most one destination, so a forwarded capability cannot
/// be duplicated between the result and a storage slot.
fn changed(function: &Function) -> Result<BTreeSet<String>, Diagnostic> {
    let mut outputs: Vec<(Option<usize>, Path, Ty)> = Vec::new();
    let mut found = Vec::new();
    leaves(&function.result, &mut Vec::new(), &mut found, function.span)?;
    outputs.extend(found.into_iter().map(|(path, ty)| (None, path, ty)));
    for &param in &function.storage_params {
        let Ty::MutRef(inner) = &function.params[param].ty else {
            continue;
        };
        let mut found = Vec::new();
        leaves(inner, &mut Vec::new(), &mut found, function.span)?;
        outputs.extend(found.into_iter().map(|(path, ty)| (Some(param), path, ty)));
    }
    let mut changed = BTreeSet::new();
    for (slot, path, ty) in &outputs {
        let Ty::Resource(_, caps) = ty else {
            continue;
        };
        let mut preserved = BTreeSet::new();
        for leaf in &function.contract {
            let reaches = match (&leaf.output, slot) {
                (Some(Destination::Return(target)), None) => target == path,
                (
                    Some(Destination::Storage {
                        param,
                        path: target,
                    }),
                    Some(slot),
                ) => param == slot && target == path,
                _ => false,
            };
            if reaches && !conditional(&leaf.path) {
                preserved.extend(leaf.capabilities().difference(&leaf.consumed).cloned());
            }
        }
        changed.extend(caps.difference(&preserved).cloned());
    }
    for leaf in &function.contract {
        changed.extend(leaf.consumed.iter().cloned());
    }
    for param in &function.params {
        changed.extend(param.consumed.iter().cloned());
    }
    Ok(changed)
}

pub(crate) fn check(program: &Program, project: bool) -> Result<(), Diagnostic> {
    for function in program.functions.iter().filter(|f| f.body.is_none()) {
        let changes = changed(function)?;
        if !function.trusted {
            // In a project only a trusted primitive may change a capability;
            // other foreign functions are a later FFI interface.
            if project {
                return Err(if changes.is_empty() {
                    Diagnostic::unsupported(
                        function.span,
                        "project extern declarations without capability changes need a later FFI interface",
                    )
                } else {
                    Diagnostic::error(
                        "E1013",
                        function.span,
                        "only an 'unsafe extern fn' primitive can establish or discharge a capability",
                    )
                });
            }
            continue;
        }
        let module = module_of(&function.name);
        if let Some(foreign) = changes.iter().find(|cap| module_of(cap) != module) {
            return Err(Diagnostic::error(
                "E1013",
                function.span,
                format!(
                    "capability primitive '{}' cannot change '{}', which another module declares",
                    crate::c11::display_name(&function.name),
                    crate::c11::display_name(foreign)
                ),
            ));
        }
    }
    Ok(())
}
