use crate::{
    ownership::{NamedPath, Path, Step},
    syntax::*,
    visibility::{self, Access},
    Diagnostic,
};
use std::collections::BTreeSet;

#[derive(Clone, Debug)]
pub(crate) struct ReturnSource {
    pub param: usize,
    pub path: Path,
}

pub(crate) fn resolve(function: &mut Function, module_lines: &[usize]) -> Result<(), Diagnostic> {
    let invalid = |message| Diagnostic::error("E2010", function.span, message);
    let result = match &function.result {
        Ty::SharedRef(inner) | Ty::MutRef(inner) => inner.as_ref(),
        other if other.contains_reference() => {
            return Err(Diagnostic::unsupported(
                function.span,
                "aggregate reference results require aggregate source summaries",
            ))
        }
        _ => {
            if function.borrow_return.is_some() {
                return Err(invalid("borrow return summary requires a reference result"));
            }
            return Ok(());
        }
    };
    if function.body.is_none() {
        return Err(Diagnostic::unsupported(
            function.span,
            "external reference results require an FFI lifetime contract",
        ));
    }
    let NamedPath {
        root,
        segments,
        span,
    } = function.borrow_return.as_ref().ok_or_else(|| {
        Diagnostic::unsupported(
            function.span,
            "reference result needs an explicit ensures borrows source",
        )
    })?;
    let param = function
        .params
        .iter()
        .position(|p| &p.name == root)
        .ok_or_else(|| invalid("unknown reference source parameter"))?;
    let (Ty::SharedRef(inner) | Ty::MutRef(inner)) = &function.params[param].ty else {
        return Err(invalid(
            "reference source must be a borrowed parameter, not an owned value",
        ));
    };
    if matches!(function.result, Ty::MutRef(_))
        && !matches!(function.params[param].ty, Ty::MutRef(_))
    {
        return Err(invalid(
            "exclusive result requires an exclusive source parameter",
        ));
    }
    let access = if matches!(function.result, Ty::MutRef(_)) && function.public {
        Access::PublicMutableReturn
    } else {
        Access::from_write(matches!(function.result, Ty::MutRef(_)))
    };
    let mut selected = inner.as_ref();
    let mut path = Vec::new();
    for name in segments {
        match selected {
            Ty::Record(record) => {
                let projection = record
                    .projections
                    .get(name)
                    .ok_or_else(|| invalid("unknown reference source field"))?;
                visibility::projection(module_lines, selected, projection, access, *span)?;
                selected = record.projected_type(projection);
                path.extend(projection.iter().copied().map(Step::Field));
            }
            Ty::Owned(item) if name == "payload" => {
                selected = item;
                path.push(Step::HeapPayload);
            }
            _ => {
                return Err(invalid(
                    "reference source path must traverse record fields or an owned heap payload",
                ));
            }
        }
    }
    let actual = if matches!(function.result, Ty::MutRef(_)) {
        Ty::MutRef(Box::new(selected.clone()))
    } else {
        Ty::SharedRef(Box::new(selected.clone()))
    };
    if !result.has_storage() && path.contains(&Step::HeapPayload) {
        return Err(Diagnostic::unsupported(
            function.span,
            "borrowing a zero-storage heap payload requires later address rules",
        ));
    }
    if !actual.fits(&function.result) || !result.has_storage() {
        return Err(invalid(
            "reference source path has a different result type or storage",
        ));
    }
    function.borrow_contract = Some(ReturnSource { param, path });
    Ok(())
}

/// Canonical source storage plus authorization inherited by a reborrow.
/// Indirect roots are caller-owned storage of a reference parameter.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct Reference {
    pub local: usize,
    pub path: Path,
    pub indirect: bool,
    pub exclusive: bool,
    pub id: usize,
    pub parents: BTreeSet<usize>,
}
