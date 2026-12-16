use crate::{
    ownership::{NamedPath, Path, Step},
    syntax::*,
    visibility::{self, Access},
    Diagnostic,
};
use std::collections::BTreeSet;

#[derive(Clone, Debug)]
pub(crate) enum ReturnSource {
    Param { param: usize, path: Path },
    Static,
}

/// One reference leaf of a record result and the parameter storage it
/// reborrows (D077): `output` is the result's field path, `path` the
/// source path below parameter `param`.
#[derive(Clone, Debug)]
pub(crate) struct LeafSource {
    pub output: Vec<usize>,
    pub param: usize,
    pub path: Path,
    pub exclusive: bool,
    /// The other half of a disjoint split pair: two `&mut [T]` leaves of
    /// one whole slice parameter that the definition must take from one
    /// `slice_split_at_mut` (D077).
    pub pair: Option<usize>,
}

pub(crate) fn resolve(function: &mut Function, module_lines: &[usize]) -> Result<(), Diagnostic> {
    let invalid = |message| Diagnostic::error("E2010", function.span, message);
    if matches!(function.result, Ty::Record(_)) && function.result.contains_reference() {
        return leaves(function, module_lines);
    }
    let is_static_u8_return = matches!(
        &function.result,
        Ty::Slice(inner) | Ty::SharedRef(inner) if **inner == Ty::Int(crate::scalar::IntTy::U8)
    );
    match &function.result {
        Ty::SharedRef(_) | Ty::MutRef(_) | Ty::Slice(_) => {}
        other if other.contains_reference() => {
            return Err(Diagnostic::unsupported(
                function.span,
                "aggregate reference results require aggregate source summaries",
            ))
        }
        _ => {
            if function.borrow_return.is_some() || !function.borrow_leaf_returns.is_empty() {
                return Err(invalid("borrow return summary requires a reference result"));
            }
            return Ok(());
        }
    }
    if !function.borrow_leaf_returns.is_empty() {
        return Err(invalid(
            "per-leaf borrow sources require a record result holding references",
        ));
    }
    if function.body.is_none() {
        return Err(Diagnostic::unsupported(
            function.span,
            "external reference results require an FFI lifetime contract",
        ));
    }
    let Some(named) = function.borrow_return.as_ref() else {
        if is_static_u8_return {
            function.borrow_contract = Some(ReturnSource::Static);
            return Ok(());
        }
        return Err(Diagnostic::unsupported(
            function.span,
            "reference result needs an explicit ensures borrows source",
        ));
    };
    let (param, path) = source(function, &function.result, named, module_lines)?;
    function.borrow_contract = Some(ReturnSource::Param { param, path });
    Ok(())
}

/// Resolve `return.path <- source` clauses of a record result: every
/// reference leaf names exactly one source, and an exclusive leaf must be
/// field-disjoint from every other leaf of the same parameter.
fn leaves(function: &mut Function, module_lines: &[usize]) -> Result<(), Diagnostic> {
    let invalid = |message| Diagnostic::error("E2010", function.span, message);
    if !function.result.direct_references_only() {
        return Err(Diagnostic::unsupported(
            function.span,
            "aggregate reference results require aggregate source summaries",
        ));
    }
    if function.borrow_return.is_some() {
        return Err(invalid(
            "a record result names one borrow source per reference leaf (return.field <- source)",
        ));
    }
    if function.body.is_none() {
        return Err(Diagnostic::unsupported(
            function.span,
            "external reference results require an FFI lifetime contract",
        ));
    }
    if function.borrow_leaf_returns.is_empty() {
        return Err(Diagnostic::unsupported(
            function.span,
            "reference result needs an explicit ensures borrows source",
        ));
    }
    let mut expected = Vec::new();
    reference_leaves(&function.result, &mut Vec::new(), &mut expected);
    let mut resolved: Vec<LeafSource> = Vec::new();
    for (output, named) in &function.borrow_leaf_returns {
        let mut selected = &function.result;
        let mut path = Vec::new();
        for name in &output.segments {
            let Ty::Record(record) = selected else {
                return Err(invalid(
                    "borrow summary result path must traverse record fields",
                ));
            };
            let projection = record
                .projections
                .get(name)
                .ok_or_else(|| invalid("unknown result field in borrow summary"))?;
            selected = record.projected_type(projection);
            path.extend(projection.iter().copied());
        }
        if !matches!(
            selected,
            Ty::SharedRef(_) | Ty::MutRef(_) | Ty::Slice(_) | Ty::SliceMut(_)
        ) {
            return Err(invalid(
                "borrow summary must name a reference leaf of the result",
            ));
        }
        if resolved.iter().any(|leaf| leaf.output == path) {
            return Err(invalid("duplicate borrow source for one result leaf"));
        }
        let (param, source) = source(function, selected, named, module_lines)?;
        resolved.push(LeafSource {
            output: path,
            param,
            path: source,
            exclusive: matches!(selected, Ty::MutRef(_) | Ty::SliceMut(_)),
            pair: None,
        });
    }
    if expected
        .iter()
        .any(|leaf| !resolved.iter().any(|r| &r.output == leaf))
    {
        return Err(invalid(
            "every reference leaf of the result needs an ensures borrows source",
        ));
    }
    resolved.sort_by(|a, b| a.output.cmp(&b.output));
    let whole_slice = |leaf: &LeafSource| {
        leaf.exclusive
            && leaf.path.is_empty()
            && matches!(function.params[leaf.param].ty, Ty::SliceMut(_))
    };
    for a in 0..resolved.len() {
        for b in a + 1..resolved.len() {
            let (x, y) = (&resolved[a], &resolved[b]);
            if x.param != y.param
                || !(x.exclusive || y.exclusive)
                || !(x.path.starts_with(&y.path) || y.path.starts_with(&x.path))
            {
                continue;
            }
            // Two whole-slice leaves may overlap only as one split pair;
            // first-version groups have exactly two halves (D077).
            if whole_slice(x) && whole_slice(y) && x.pair.is_none() && y.pair.is_none() {
                resolved[a].pair = Some(b);
                resolved[b].pair = Some(a);
                continue;
            }
            return Err(invalid(
                "exclusive result leaves of one source must borrow disjoint fields or two halves of one split",
            ));
        }
    }
    function.borrow_leaves = resolved;
    Ok(())
}

/// Field paths of every direct reference inside a transparent record.
fn reference_leaves(ty: &Ty, prefix: &mut Vec<usize>, out: &mut Vec<Vec<usize>>) {
    match ty {
        Ty::SharedRef(_) | Ty::MutRef(_) | Ty::Slice(_) | Ty::SliceMut(_) => {
            out.push(prefix.clone())
        }
        Ty::Record(record) if record.has_reference => {
            for (index, field) in record.fields.iter().enumerate() {
                prefix.push(index);
                reference_leaves(&field.ty, prefix, out);
                prefix.pop();
            }
        }
        _ => {}
    }
}

/// Resolve one borrow source for a reference of type `result`: a borrowed
/// parameter plus a path through record fields or an owned heap payload.
fn source(
    function: &Function,
    result: &Ty,
    named: &NamedPath,
    module_lines: &[usize],
) -> Result<(usize, Path), Diagnostic> {
    let invalid = |message| Diagnostic::error("E2010", function.span, message);
    let NamedPath {
        root,
        segments,
        span,
    } = named;
    let exclusive = matches!(result, Ty::MutRef(_) | Ty::SliceMut(_));
    let (target, is_slice_return) = match result {
        Ty::SharedRef(inner) | Ty::MutRef(inner) => (inner.as_ref(), false),
        Ty::Slice(inner) | Ty::SliceMut(inner) => (inner.as_ref(), true),
        _ => unreachable!("reference result"),
    };
    let param = function
        .params
        .iter()
        .position(|p| &p.name == root)
        .ok_or_else(|| invalid("unknown reference source parameter"))?;
    if is_slice_return
        && segments.is_empty()
        && matches!(&function.params[param].ty, Ty::Slice(_) | Ty::SliceMut(_))
    {
        let (Ty::Slice(elem) | Ty::SliceMut(elem)) = &function.params[param].ty else {
            unreachable!()
        };
        if exclusive && !matches!(function.params[param].ty, Ty::SliceMut(_)) {
            return Err(invalid(
                "exclusive result requires an exclusive source parameter",
            ));
        }
        if !elem.fits(target) || !target.has_storage() {
            return Err(invalid(
                "reference source path has a different result type or storage",
            ));
        }
        return Ok((param, Vec::new()));
    }
    if matches!(result, Ty::SliceMut(_)) {
        return Err(invalid(
            "an exclusive slice leaf must name a whole &mut [T] parameter",
        ));
    }
    let (Ty::SharedRef(inner) | Ty::MutRef(inner)) = &function.params[param].ty else {
        return Err(invalid(
            "reference source must be a borrowed parameter, not an owned value",
        ));
    };
    if exclusive && !matches!(function.params[param].ty, Ty::MutRef(_)) {
        return Err(invalid(
            "exclusive result requires an exclusive source parameter",
        ));
    }
    let access = if exclusive && function.public {
        Access::PublicMutableReturn
    } else {
        Access::from_write(exclusive)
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
    if is_slice_return {
        let Ty::Vector(elem, _) = selected else {
            return Err(invalid(
                "slice reference source must be a borrowed Vec or slice of the same element type",
            ));
        };
        if !elem.fits(target) || !target.has_storage() {
            return Err(invalid(
                "reference source path has a different result type or storage",
            ));
        }
        return Ok((param, path));
    }
    let actual = if exclusive {
        Ty::MutRef(Box::new(selected.clone()))
    } else {
        Ty::SharedRef(Box::new(selected.clone()))
    };
    if !target.has_storage() && path.contains(&Step::HeapPayload) {
        return Err(Diagnostic::unsupported(
            function.span,
            "borrowing a zero-storage heap payload requires later address rules",
        ));
    }
    if !actual.fits(result) || !target.has_storage() {
        return Err(invalid(
            "reference source path has a different result type or storage",
        ));
    }
    Ok((param, path))
}

/// Canonical source storage plus authorization inherited by a reborrow.
/// Indirect roots are caller-owned storage of a reference parameter.
/// Static roots (`is_static`) come from program-lifetime read-only storage
/// (`b"..."`, D058) and never lock any local, parameter, or region lease.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct Reference {
    pub local: usize,
    pub path: Path,
    pub indirect: bool,
    pub exclusive: bool,
    pub is_static: bool,
    pub id: usize,
    pub parents: BTreeSet<usize>,
}

impl Reference {
    pub(crate) fn static_ref() -> Self {
        Self {
            local: usize::MAX,
            path: Vec::new(),
            indirect: true,
            exclusive: false,
            is_static: true,
            id: usize::MAX,
            parents: BTreeSet::new(),
        }
    }
}
