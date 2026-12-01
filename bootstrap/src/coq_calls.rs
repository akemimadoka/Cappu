//! R06 direct-owned source profile. Parse/resolve and export syntax/signatures;
//! do not run Rust's ownership checker or inline private callee bodies.
use crate::{resolve, runtime::HostOp, syntax::*, Diagnostic};
use std::{
    collections::{BTreeMap, BTreeSet},
    fmt::Write,
};

fn outside(span: Span, reason: &str) -> Diagnostic {
    Diagnostic::unsupported(span, format!("outside the Coq call profile: {reason}"))
}

fn calls(expr: &Expr, parameter: usize, out: &mut Vec<usize>) -> Result<(), Diagnostic> {
    match &expr.kind {
        ExprKind::Read { local, .. } if *local == parameter => Ok(()),
        ExprKind::Call { function, args, .. } if args.len() == 1 => {
            calls(&args[0], parameter, out)?;
            out.push(*function);
            Ok(())
        }
        _ => Err(outside(
            expr.span,
            "a return expression must be the owned argument or a chain of unary calls",
        )),
    }
}

pub fn emit_call_coq(
    source: &str,
    bindings: &BTreeMap<String, HostOp>,
) -> Result<String, Diagnostic> {
    crate::compiler_stack::run(|| emit_inner(source, bindings))
}

fn emit_inner(source: &str, bindings: &BTreeMap<String, HostOp>) -> Result<String, Diagnostic> {
    let mut program = parse(source)?;
    if let Some(union) = program.types.iter().find(|d| d.kind == DeclKind::Union) {
        return Err(Diagnostic::unsupported(
            union.span,
            "untagged unions are outside this projection",
        ));
    }
    if let Some(declaration) = program.types.iter().find(|d| !d.generics.is_empty()) {
        return Err(outside(
            declaration.span,
            "ordinary struct type templates are outside this source-call profile",
        ));
    }
    if let Some(function) = program.functions.iter().find(|f| !f.generics.is_empty()) {
        return Err(outside(
            function.span,
            "ordinary type parameters and specialization are outside this source-call profile",
        ));
    }
    if let Some(function) = program.functions.iter().find(|f| f.return_case.is_some()) {
        return Err(outside(
            function.span,
            "return case postconditions are outside this source-call profile",
        ));
    }
    resolve::resolve_call_syntax(&mut program)?;
    if program.functions.len() > 256 {
        return Err(outside(
            Span::default(),
            "more than 256 function definitions",
        ));
    }
    let mut classes = BTreeSet::new();
    let mut caps = BTreeSet::new();
    for decl in &program.types {
        match decl.kind {
            DeclKind::Class if decl.fields.is_empty() => {
                classes.insert(decl.name.clone());
            }
            DeclKind::Linear => {
                caps.insert(decl.name.clone());
            }
            _ => {
                return Err(outside(
                    decl.span,
                    "only empty resource classes and linear concepts are supported",
                ))
            }
        }
    }
    let classes: BTreeMap<_, _> = classes
        .into_iter()
        .enumerate()
        .map(|(i, n)| (n, i))
        .collect();
    let caps: BTreeMap<_, _> = caps.into_iter().enumerate().map(|(i, n)| (n, i)).collect();
    let cap_list = |set: &BTreeSet<String>| {
        format!(
            "[{}]",
            set.iter()
                .map(|name| caps[name].to_string())
                .collect::<Vec<_>>()
                .join(";")
        )
    };
    let mut signatures = Vec::new();
    let mut route_counts = Vec::new();
    let mut bodies = Vec::new();
    let mut used_bindings = BTreeSet::new();
    for function in &program.functions {
        let [parameter] = function.params.as_slice() else {
            return Err(outside(
                function.span,
                "exactly one direct owned resource parameter is required",
            ));
        };
        let Ty::Resource(class, entry) = &parameter.ty else {
            return Err(outside(
                parameter.span,
                "optional, aggregate, scalar and borrowed inputs are not supported",
            ));
        };
        let (remaining, returned) = match &function.result {
            Ty::Unit => (BTreeSet::new(), false),
            Ty::Resource(name, remaining) if name == class => (remaining.clone(), true),
            _ => {
                return Err(outside(
                    function.span,
                    "the result must be void or the same direct resource class",
                ))
            }
        };
        let mut consumed: Vec<_> = parameter.consumed.iter().cloned().collect();
        let mut route_count = 0;
        if let Some(clauses) = &function.ownership {
            for clause in clauses {
                let input = match clause {
                    crate::ownership::Clause::Route { input, output } => {
                        if output.root != "return" || !output.segments.is_empty() {
                            return Err(outside(
                                output.span,
                                "only a direct return route is supported",
                            ));
                        }
                        route_count += 1;
                        input
                    }
                    crate::ownership::Clause::Consume { input, caps: spent } => {
                        // Preserve duplicate claims from different clauses;
                        // Coq's multiset partition must reject them itself.
                        for cap in spent {
                            if !caps.contains_key(cap) {
                                return Err(Diagnostic::error(
                                    "E1003",
                                    input.span,
                                    format!("unknown capability '{cap}'"),
                                ));
                            }
                            consumed.push(cap.clone());
                        }
                        input
                    }
                };
                if input.root != parameter.name || !input.segments.is_empty() {
                    return Err(outside(
                        input.span,
                        "only the direct owned parameter can be a summary input",
                    ));
                }
            }
            route_counts.push(format!("(Some {route_count})"));
        } else {
            route_counts.push("None".into());
        }
        let spent = format!(
            "[{}]",
            consumed
                .iter()
                .map(|cap| caps[cap].to_string())
                .collect::<Vec<_>>()
                .join(";")
        );
        signatures.push(format!(
            "(Signature {} {} {} {} {})",
            classes[class],
            cap_list(entry),
            cap_list(&remaining),
            spent,
            returned
        ));
        if let Some(body) = &function.body {
            let expression = match body.as_slice() {
                [] if function.result == Ty::Unit => None,
                [Stmt { kind: StmtKind::Return(expr), .. }] => Some(expr),
                _ => return Err(outside(function.span, "source bodies must be a single return; local bindings, branches and unreachable suffixes are not supported yet")),
            };
            let mut chain = Vec::new();
            let unit = expression.is_none()
                || expression.is_some_and(|expr| matches!(expr.kind, ExprKind::Unit));
            if !unit {
                calls(expression.unwrap(), parameter.local, &mut chain)?;
            }
            bodies.push(Some((unit, chain)));
        } else {
            if bindings.get(&function.name) != Some(&HostOp::Consume) {
                return Err(outside(function.span, "externs must have an explicit consume binding; issuance is outside this profile"));
            }
            used_bindings.insert(function.name.clone());
            // Trusted primitive shape, checked independently of source bodies.
            if entry.is_empty() || consumed.is_empty() {
                return Err(outside(
                    function.span,
                    "consume binding must declare a nonempty input and consumption",
                ));
            }
            bodies.push(None);
        }
    }
    if bindings.keys().any(|name| !used_bindings.contains(name)) {
        return Err(outside(Span::default(), "unknown or non-extern binding"));
    }
    // The resolver rejects cycles. Export in dependency order, with each body
    // referring only to its prior signature environment using de Bruijn indices.
    fn visit(id: usize, bodies: &[Option<(bool, Vec<usize>)>], order: &mut Vec<usize>) {
        if order.contains(&id) {
            return;
        }
        if let Some((_, chain)) = &bodies[id] {
            for callee in chain {
                visit(*callee, bodies, order);
            }
        }
        order.push(id);
    }
    let mut order = Vec::new();
    for id in 0..program.functions.len() {
        visit(id, &bodies, &mut order);
    }
    let mut definitions = Vec::new();
    let mut ordered_routes = Vec::new();
    for (position, id) in order.iter().enumerate() {
        ordered_routes.push(route_counts[*id].clone());
        let definition = if let Some((unit, chain)) = &bodies[*id] {
            let term = if *unit {
                "ReturnUnit".into()
            } else if chain.is_empty() {
                "Forward".into()
            } else {
                let mut term = String::new();
                for (index, callee) in chain.iter().enumerate() {
                    let earlier = order[..position]
                        .iter()
                        .position(|id| id == callee)
                        .unwrap();
                    let index_in_environment = position - 1 - earlier;
                    if index + 1 == chain.len() {
                        write!(term, "(TailCall {index_in_environment})").unwrap();
                    } else {
                        write!(term, "(CallThen {index_in_environment} ").unwrap();
                    }
                }
                term.push_str(&")".repeat(chain.len() - 1));
                term
            };
            format!("(SourceDefinition {} {term})", signatures[*id])
        } else {
            format!("(TrustedDefinition {})", signatures[*id])
        };
        definitions.push(format!(
            "(* source function: {} *)\n{definition}",
            program.functions[*id].name
        ));
    }
    definitions.reverse();
    ordered_routes.reverse();
    Ok(format!("From Coq Require Import List Bool.\nFrom ResourceCore Require Import CallContracts.\nImport ListNotations ResourceCore.CallContracts.CallContracts.\n\n(* Bounded source call profile; Rust elaboration and C11 translation remain trusted. *)\nDefinition cappu_call_program : list definition := [\n{}\n].\nDefinition cappu_route_counts : list (option nat) := [{}].\nDefinition cappu_calls_checked : bool := check_program cappu_call_program && check_source_routes cappu_call_program cappu_route_counts.\n", definitions.join(";\n"), ordered_routes.join(";")))
}
