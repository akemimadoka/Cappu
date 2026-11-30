//! Public, finite ownership summaries. Paths denote conditional resource leaves;
//! they never evaluate source expressions or inspect a callee's implementation.
use crate::{syntax::*, Diagnostic};
use std::collections::BTreeSet;

#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub(crate) enum Step {
    Field(usize),
    Some,
}
pub(crate) type Path = Vec<Step>;

#[derive(Clone, Debug)]
pub(crate) struct NamedPath {
    pub root: String,
    pub segments: Vec<String>,
    pub span: Span,
}

#[derive(Clone, Debug)]
pub(crate) enum Clause {
    Route {
        output: NamedPath,
        input: NamedPath,
    },
    Consume {
        input: NamedPath,
        caps: BTreeSet<String>,
    },
}

#[derive(Clone, Debug)]
pub(crate) struct Leaf {
    pub param: usize,
    pub path: Path,
    pub ty: Ty,
    pub consumed: BTreeSet<String>,
    pub output: Option<Path>,
}

impl Leaf {
    pub fn remaining_ty(&self) -> Ty {
        let Ty::Resource(name, caps) = &self.ty else {
            unreachable!()
        };
        Ty::Resource(
            name.clone(),
            caps.difference(&self.consumed).cloned().collect(),
        )
    }

    pub fn capabilities(&self) -> &BTreeSet<String> {
        let Ty::Resource(_, caps) = &self.ty else {
            unreachable!()
        };
        caps
    }
}

fn invalid(span: Span, message: impl Into<String>) -> Diagnostic {
    Diagnostic::error("E2009", span, message)
}

fn leaves(
    ty: &Ty,
    path: &mut Path,
    out: &mut Vec<(Path, Ty)>,
    span: Span,
) -> Result<(), Diagnostic> {
    if !ty.has_linear() {
        return Ok(());
    }
    match ty {
        Ty::Resource(_, _) => {
            if out.len() >= 256 {
                return Err(Diagnostic::unsupported(
                    span,
                    "ownership summary exceeds 256 resource leaves",
                ));
            }
            out.push((path.clone(), ty.clone()));
        }
        Ty::Option(inner, _) => {
            path.push(Step::Some);
            leaves(inner, path, out, span)?;
            path.pop();
        }
        Ty::Record(record) => {
            for (index, field) in record.fields.iter().enumerate() {
                path.push(Step::Field(index));
                leaves(&field.ty, path, out, span)?;
                path.pop();
            }
        }
        _ => unreachable!(),
    }
    Ok(())
}

fn path(ty: &Ty, named: &NamedPath) -> Result<(Path, Ty), Diagnostic> {
    let mut ty = ty;
    let mut resolved = Vec::new();
    for segment in &named.segments {
        match ty {
            Ty::Option(inner, _) if segment == "Some" => {
                resolved.push(Step::Some);
                ty = inner;
            }
            Ty::Record(record) => {
                let indices = record.projections.get(segment).ok_or_else(|| {
                    invalid(named.span, format!("unknown ownership field '{segment}'"))
                })?;
                resolved.extend(indices.iter().map(|index| Step::Field(*index)));
                ty = record.projected_type(indices);
            }
            _ => {
                return Err(invalid(
                    named.span,
                    "ownership path does not select a declared member",
                ))
            }
        }
    }
    if !matches!(ty, Ty::Resource(_, caps) if !caps.is_empty()) {
        return Err(invalid(
            named.span,
            "ownership path must end at a resource leaf",
        ));
    }
    Ok((resolved, ty.clone()))
}

fn input_path(function: &Function, named: &NamedPath) -> Result<(usize, Path), Diagnostic> {
    let param = function
        .params
        .iter()
        .position(|p| p.name == named.root)
        .ok_or_else(|| {
            invalid(
                named.span,
                format!("unknown ownership parameter '{}'", named.root),
            )
        })?;
    Ok((param, path(&function.params[param].ty, named)?.0))
}

pub(crate) fn resolve(function: &mut Function) -> Result<(), Diagnostic> {
    let mut inputs = Vec::new();
    for (param, declaration) in function.params.iter().enumerate() {
        let mut found = Vec::new();
        leaves(
            &declaration.ty,
            &mut Vec::new(),
            &mut found,
            declaration.span,
        )?;
        if inputs.len() + found.len() > 256 {
            return Err(Diagnostic::unsupported(
                function.span,
                "ownership summary exceeds 256 input leaves",
            ));
        }
        for (path, ty) in found {
            inputs.push(Leaf {
                param,
                path,
                ty,
                consumed: declaration.consumed.clone(),
                output: None,
            });
        }
    }
    let mut outputs_used = BTreeSet::new();
    if let Some(clauses) = &function.ownership {
        for clause in clauses {
            let input = match clause {
                Clause::Route { input, .. } | Clause::Consume { input, .. } => input,
            };
            let (param, selected) = input_path(function, input)?;
            let leaf = inputs
                .iter_mut()
                .find(|leaf| leaf.param == param && leaf.path == selected)
                .expect("resolved resource leaf");
            match clause {
                Clause::Route { output, .. } => {
                    if output.root != "return" {
                        return Err(invalid(
                            output.span,
                            "ownership destination must start with return",
                        ));
                    }
                    let destination = path(&function.result, output)?.0;
                    if leaf.output.is_some() || !outputs_used.insert(destination.clone()) {
                        return Err(invalid(
                            output.span,
                            "ownership routes must have distinct input and output leaves",
                        ));
                    }
                    leaf.output = Some(destination);
                }
                Clause::Consume { caps, .. } => {
                    let Ty::Resource(_, declared) = &leaf.ty else {
                        unreachable!()
                    };
                    for cap in caps {
                        if !declared.contains(cap) || !leaf.consumed.insert(cap.clone()) {
                            return Err(invalid(
                                input.span,
                                format!("unknown or duplicate consumption of '{cap}' at this leaf"),
                            ));
                        }
                    }
                }
            }
        }
    } else if inputs
        .iter()
        .any(|leaf| matches!(&leaf.ty, Ty::Resource(_, caps) if caps != &leaf.consumed))
    {
        let mut outputs = Vec::new();
        leaves(
            &function.result,
            &mut Vec::new(),
            &mut outputs,
            function.span,
        )?;
        for leaf in &mut inputs {
            let Ty::Resource(name, caps) = &leaf.ty else {
                unreachable!()
            };
            let remaining: BTreeSet<_> = caps.difference(&leaf.consumed).cloned().collect();
            if remaining.is_empty() {
                continue;
            }
            let expected = Ty::Resource(name.clone(), remaining);
            let candidates: Vec<_> = outputs
                .iter()
                .filter(|(_, ty)| ty.same_shape(&expected))
                .collect();
            if candidates.len() != 1 || !outputs_used.insert(candidates[0].0.clone()) {
                return Err(invalid(
                    function.span,
                    "owned inputs need unique return leaves; write an explicit ownership summary",
                ));
            }
            leaf.output = Some(candidates[0].0.clone());
        }
    }
    for leaf in &inputs {
        let Ty::Resource(name, caps) = &leaf.ty else {
            unreachable!()
        };
        let remaining: BTreeSet<_> = caps.difference(&leaf.consumed).cloned().collect();
        if remaining.is_empty() {
            if leaf.output.is_some() {
                return Err(invalid(
                    function.span,
                    "fully consumed inputs cannot also have return routes",
                ));
            }
        } else {
            let output = leaf.output.as_ref().ok_or_else(|| {
                invalid(
                    function.span,
                    "unconsumed input capabilities need a return route",
                )
            })?;
            let mut ty = &function.result;
            for step in output {
                ty = match (step, ty) {
                    (Step::Some, Ty::Option(inner, _)) => inner,
                    (Step::Field(index), Ty::Record(record)) => &record.fields[*index].ty,
                    _ => unreachable!("resolved output path"),
                };
            }
            if *ty != Ty::Resource(name.clone(), remaining) {
                return Err(invalid(function.span, "return route must preserve the original resource type and remaining capabilities"));
            }
        }
    }
    function.contract = inputs;
    Ok(())
}
