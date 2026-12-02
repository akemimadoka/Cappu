//! Capability primitives (§2.2.1): an `unsafe extern fn` may grant or
//! discharge only capabilities declared by its own module.
use crate::{
    syntax::{Function, Program, Ty},
    Diagnostic,
};
use std::collections::BTreeSet;

/// The module part of a resolved project name (`$p0::protocol::Live`).
/// Single-file programs have no module prefix and always agree.
fn module_of(name: &str) -> &str {
    name.rsplit_once("::").map_or("", |(module, _)| module)
}

/// Capabilities named anywhere in a value of this type, including nested
/// record fields, since returning such a value hands them to the caller.
fn capabilities(ty: &Ty, out: &mut BTreeSet<String>, seen: &mut BTreeSet<usize>) {
    match ty {
        Ty::Resource(_, caps) => out.extend(caps.iter().cloned()),
        Ty::Option(inner, _)
        | Ty::HeapSlot(inner)
        | Ty::Owned(inner)
        | Ty::Vector(inner)
        | Ty::SharedRef(inner)
        | Ty::MutRef(inner) => capabilities(inner, out, seen),
        Ty::Record(record) if seen.insert(record.id) => {
            for field in &record.fields {
                capabilities(&field.ty, out, seen);
            }
        }
        Ty::Apply(_, args) => {
            for arg in args {
                capabilities(arg, out, seen);
            }
        }
        _ => {}
    }
}

/// Capabilities the primitive newly grants or explicitly discharges.
/// Capabilities routed unchanged from an input to the result are preserved.
fn changed(function: &Function) -> BTreeSet<String> {
    let mut granted = BTreeSet::new();
    capabilities(&function.result, &mut granted, &mut BTreeSet::new());
    let mut changed = BTreeSet::new();
    for leaf in &function.contract {
        changed.extend(leaf.consumed.iter().cloned());
        if leaf
            .output
            .as_ref()
            .is_some_and(|output| !output.return_paths().is_empty())
        {
            for cap in leaf.capabilities().difference(&leaf.consumed) {
                granted.remove(cap);
            }
        }
    }
    for param in &function.params {
        changed.extend(param.consumed.iter().cloned());
    }
    changed.extend(granted);
    changed
}

pub(crate) fn check(program: &Program) -> Result<(), Diagnostic> {
    for function in program.functions.iter().filter(|f| f.trusted) {
        let module = module_of(&function.name);
        if let Some(foreign) = changed(function)
            .into_iter()
            .find(|cap| module_of(cap) != module)
        {
            return Err(Diagnostic::error(
                "E1013",
                function.span,
                format!(
                    "capability primitive '{}' cannot change '{}', which another module declares",
                    function.name, foreign
                ),
            ));
        }
    }
    Ok(())
}
