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

struct AggLeaf {
    path: Vec<String>,
    class_id: usize,
    caps: Vec<usize>,
    optional: bool,
}

struct AggTables {
    classes: BTreeMap<String, usize>,
    structs: BTreeMap<String, Vec<(String, Ty)>>,
    caps: BTreeMap<String, usize>,
}

const AGG_PATH_LIMIT: usize = 128;
const AGG_EXPANSION_LIMIT: usize = 4096;

struct AggFlattener<'a> {
    tables: &'a AggTables,
    active: BTreeSet<String>,
    remaining: usize,
}

impl AggFlattener<'_> {
    fn flatten(
        &mut self,
        ty: &Ty,
        span: Span,
        prefix: &mut Vec<String>,
        optional: bool,
        out: &mut Vec<AggLeaf>,
    ) -> Result<(), Diagnostic> {
        if prefix.len() > AGG_PATH_LIMIT || self.remaining == 0 {
            return Err(outside(
                span,
                "aggregate signature expansion limit exceeded",
            ));
        }
        self.remaining -= 1;
        let tables = self.tables;
        match ty {
            Ty::Unit | Ty::Bool | Ty::Int(_) => Ok(()),
            Ty::Resource(name, cap_set) => {
                if let Some(fields) = tables.structs.get(name) {
                    if !cap_set.is_empty() {
                        return Err(outside(
                            span,
                            "capabilities on aggregate struct types are outside the aggregate Coq profile",
                        ));
                    }
                    if !self.active.insert(name.clone()) {
                        return Err(outside(span, "recursive aggregate signatures are unsupported"));
                    }
                    for (field_name, field_ty) in fields {
                        prefix.push(field_name.clone());
                        self.flatten(field_ty, span, prefix, optional, out)?;
                        prefix.pop();
                    }
                    self.active.remove(name);
                    Ok(())
                } else if let Some(&class_id) = tables.classes.get(name) {
                    let mut cap_ids = Vec::with_capacity(cap_set.len());
                    for cap in cap_set {
                        let Some(&cap_id) = tables.caps.get(cap) else {
                            return Err(Diagnostic::error(
                                "E1003",
                                span,
                                format!("unknown capability '{cap}'"),
                            ));
                        };
                        cap_ids.push(cap_id);
                    }
                    out.push(AggLeaf {
                        path: prefix.clone(),
                        class_id,
                        caps: cap_ids,
                        optional,
                    });
                    Ok(())
                } else {
                    Err(outside(
                        span,
                        "unknown or unsupported nominal type in aggregate Coq call profile",
                    ))
                }
            }
            Ty::Option(inner, _) => {
                prefix.push("Some".into());
                self.flatten(inner, span, prefix, true, out)?;
                prefix.pop();
                Ok(())
            }
            _ => Err(outside(
                span,
                "references, heap slots, vectors and type applications are outside the aggregate Coq call profile",
            )),
    }
    }
}

fn named_path_key(path: &crate::ownership::NamedPath) -> Vec<String> {
    let mut key = Vec::with_capacity(1 + path.segments.len());
    key.push(path.root.clone());
    key.extend(path.segments.iter().cloned());
    key
}

/// R06 aggregate/optional summary exporter (C1). Exports raw parsed function
/// signatures with flattened struct/Option resource leaves and explicit routes
/// for independent checking in `ResourceCore.CallAggregateContracts`.
pub fn emit_agg_call_coq(source: &str) -> Result<String, Diagnostic> {
    crate::compiler_stack::run(|| emit_agg_inner(source))
}

fn emit_agg_inner(source: &str) -> Result<String, Diagnostic> {
    let program = parse(source)?;
    if let Some(decl) = program.types.iter().find(|d| !d.generics.is_empty()) {
        return Err(outside(
            decl.span,
            "generic type templates are outside the aggregate Coq call profile",
        ));
    }
    if let Some(func) = program.functions.iter().find(|f| !f.generics.is_empty()) {
        return Err(outside(
            func.span,
            "generic functions are outside the aggregate Coq call profile",
        ));
    }
    let mut class_names = BTreeSet::new();
    let mut cap_names = BTreeSet::new();
    let mut structs = BTreeMap::new();
    for decl in &program.types {
        match decl.kind {
            DeclKind::Class if decl.fields.is_empty() => {
                class_names.insert(decl.name.clone());
            }
            DeclKind::Struct => {
                let fields = decl
                    .fields
                    .iter()
                    .map(|f| (f.name.clone(), f.ty.clone()))
                    .collect();
                structs.insert(decl.name.clone(), fields);
            }
            DeclKind::Linear => {
                cap_names.insert(decl.name.clone());
            }
            _ => {
                return Err(outside(
                    decl.span,
                    "only empty resource classes, non-generic structs and linear concepts are supported",
                ));
            }
        }
    }
    let tables = AggTables {
        classes: class_names
            .into_iter()
            .enumerate()
            .map(|(i, n)| (n, i))
            .collect(),
        structs,
        caps: cap_names
            .into_iter()
            .enumerate()
            .map(|(i, n)| (n, i))
            .collect(),
    };

    let format_leaf = |leaf: &AggLeaf| {
        let cap_str = leaf
            .caps
            .iter()
            .map(usize::to_string)
            .collect::<Vec<_>>()
            .join(";");
        format!(
            "(LeafSlot {} [{}] {})",
            leaf.class_id, cap_str, leaf.optional
        )
    };

    let mut exported = Vec::new();
    for function in &program.functions {
        if function.body.is_none() {
            continue;
        }
        let mut flattener = AggFlattener {
            tables: &tables,
            active: BTreeSet::new(),
            remaining: AGG_EXPANSION_LIMIT,
        };
        let mut inputs = Vec::new();
        let mut consumed = Vec::new();
        for param in &function.params {
            let start = inputs.len();
            let mut prefix = vec![param.name.clone()];
            flattener.flatten(&param.ty, param.span, &mut prefix, false, &mut inputs)?;
            if !param.consumed.is_empty() {
                if inputs.len() != start + 1 {
                    return Err(outside(
                        param.span,
                        "inline ~Cap consumption requires a direct resource parameter",
                    ));
                }
                let mut spent = Vec::new();
                for cap in &param.consumed {
                    let Some(&cap_id) = tables.caps.get(cap) else {
                        return Err(Diagnostic::error(
                            "E1003",
                            param.span,
                            format!("unknown capability '{cap}'"),
                        ));
                    };
                    spent.push(cap_id);
                }
                consumed.push((start, spent));
            }
        }
        let mut outputs = Vec::new();
        let mut ret_prefix = vec!["return".into()];
        flattener.flatten(
            &function.result,
            function.span,
            &mut ret_prefix,
            false,
            &mut outputs,
        )?;
        let in_index: BTreeMap<Vec<String>, usize> = inputs
            .iter()
            .enumerate()
            .map(|(i, leaf)| (leaf.path.clone(), i))
            .collect();
        let out_index: BTreeMap<Vec<String>, usize> = outputs
            .iter()
            .enumerate()
            .map(|(i, leaf)| (leaf.path.clone(), i))
            .collect();

        let mut routes = Vec::new();
        if let Some(clauses) = &function.ownership {
            for clause in clauses {
                match clause {
                    crate::ownership::Clause::Route { input, output } => {
                        let in_key = named_path_key(input);
                        let out_key = named_path_key(output);
                        let Some(&in_idx) = in_index.get(&in_key) else {
                            return Err(outside(
                                input.span,
                                "unknown input path in ownership route",
                            ));
                        };
                        let Some(&out_idx) = out_index.get(&out_key) else {
                            return Err(outside(
                                output.span,
                                "unknown return path in ownership route",
                            ));
                        };
                        routes.push((in_idx, out_idx));
                    }
                    crate::ownership::Clause::Consume { input, caps: spent } => {
                        let in_key = named_path_key(input);
                        let Some(&in_idx) = in_index.get(&in_key) else {
                            return Err(outside(
                                input.span,
                                "unknown input path in consume clause",
                            ));
                        };
                        let mut cap_ids = Vec::new();
                        for cap in spent {
                            let Some(&cap_id) = tables.caps.get(cap) else {
                                return Err(Diagnostic::error(
                                    "E1003",
                                    input.span,
                                    format!("unknown capability '{cap}'"),
                                ));
                            };
                            cap_ids.push(cap_id);
                        }
                        consumed.push((in_idx, cap_ids));
                    }
                }
            }
        } else {
            // Extract the unique type/capability destination from the raw
            // declaration, including the capabilities retained after ~Cap.
            // Keep absent/ambiguous routes absent for Coq to reject; do not
            // invoke Rust's ownership validator to manufacture its verdict.
            for (input, leaf) in inputs.iter().enumerate() {
                let remaining: Vec<_> = leaf
                    .caps
                    .iter()
                    .copied()
                    .filter(|cap| {
                        !consumed
                            .iter()
                            .any(|(i, caps)| *i == input && caps.contains(cap))
                    })
                    .collect();
                let candidates: Vec<_> = outputs
                    .iter()
                    .enumerate()
                    .filter(|(_, output)| {
                        output.class_id == leaf.class_id && output.caps == remaining
                    })
                    .map(|(index, _)| index)
                    .collect();
                if let [output] = candidates.as_slice() {
                    routes.push((input, *output));
                }
            }
        }

        let in_str = inputs.iter().map(format_leaf).collect::<Vec<_>>().join(";");
        let out_str = outputs
            .iter()
            .map(format_leaf)
            .collect::<Vec<_>>()
            .join(";");
        let route_str = routes
            .iter()
            .map(|(i, o)| format!("({i},{o})"))
            .collect::<Vec<_>>()
            .join(";");
        let cons_str = consumed
            .iter()
            .map(|(i, cs)| {
                let list = cs
                    .iter()
                    .map(usize::to_string)
                    .collect::<Vec<_>>()
                    .join(";");
                format!("({i},[{list}])")
            })
            .collect::<Vec<_>>()
            .join(";");
        exported.push(format!(
            "(* source function: {} *)\n(AggSignature [{}] [{}] [{}] [{}])",
            function.name, in_str, out_str, route_str, cons_str
        ));
    }

    Ok(format!(
        "From Coq Require Import List Bool.\n\
From ResourceCore Require Import CallAggregateContracts.\n\
Import ListNotations ResourceCore.CallAggregateContracts.CallAggregateContracts.\n\n\
Definition cappu_agg_signatures : list agg_signature := [\n{}\n].\n\
Definition cappu_agg_checked : bool := forallb check_agg_signature cappu_agg_signatures.\n",
        exported.join(";\n")
    ))
}

#[cfg(test)]
mod tests {
    use super::emit_agg_call_coq;
    use crate::{compile, Category};

    #[test]
    fn recursive_aggregate_signatures_are_rejected_without_overflow() {
        for source in [
            "type Loop = { next:Loop }; fn f(x:Loop) {}",
            "type A = { b:B }; type B = { a:A }; fn f(x:A) {}",
            "type Loop = { next:Option<Loop> }; fn f(x:Loop) {}",
        ] {
            let error = emit_agg_call_coq(source).unwrap_err();
            assert_eq!(error.category, Category::Unsupported);
            assert!(error.message.contains("recursive aggregate"));
        }
    }

    #[test]
    fn shared_acyclic_aggregate_types_are_not_treated_as_cycles() {
        let source = "class Ticket {} type Pair = { left:Ticket, right:Ticket };
                      fn f(a:Pair,b:Pair) {}";
        compile(source).unwrap();
        let coq = emit_agg_call_coq(source).unwrap();
        assert_eq!(coq.matches("(LeafSlot 0 [] false)").count(), 4);
    }

    #[test]
    fn default_route_keeps_partial_consumption_and_remaining_capability() {
        let source = include_str!("../../formal/fixtures/aggregate/partial_capabilities.cappu");
        compile(source).unwrap();
        let coq = emit_agg_call_coq(source).unwrap();
        assert!(coq.contains("[(0,0)] [(0,[0])])"), "{coq}");
    }

    #[test]
    fn deep_and_exponential_aggregate_expansion_is_bounded() {
        for (levels, duplicate) in [(140, false), (24, true)] {
            let mut source = "type S0 = { value:bool };\n".to_owned();
            for i in 1..=levels {
                let previous = i - 1;
                source.push_str(&format!("type S{i} = {{ left:S{previous}"));
                if duplicate {
                    source.push_str(&format!(", right:S{previous}"));
                }
                source.push_str(" };\n");
            }
            source.push_str(&format!("fn f(x:S{levels}) {{}}"));
            let error = emit_agg_call_coq(&source).unwrap_err();
            assert_eq!(error.category, Category::Unsupported);
            assert!(error.message.contains("expansion limit"));
        }
    }

    #[test]
    fn aggregate_and_optional_summaries_export_flattened_leaf_routes() {
        let source = "\
linear concept Live {}
class Ticket {}
type Pair = { left: Ticket +Live, right: Ticket +Live };
extern fn release(t: Ticket ~Live);

fn combine(first: Ticket +Live, second: Ticket +Live) -> Pair
    ensures ownership { return.left <- first; return.right <- second; }
{
    return Pair { left: first, right: second };
}

fn keep_right(pair: Pair) -> Ticket +Live
    ensures ownership { consume pair.left ~Live; return <- pair.right; }
{
    release(pair.left);
    return pair.right;
}

fn clean(pending: Option<Ticket +Live>)
    ensures ownership { consume pending.Some ~Live; }
{
    match pending {
        Some(t) => { release(t); },
        None => {},
    };
}
";
        compile(source).unwrap();
        let coq = emit_agg_call_coq(source).unwrap();
        assert!(coq.contains("From ResourceCore Require Import CallAggregateContracts."));
        assert!(coq.contains("(AggSignature [(LeafSlot 0 [0] false);(LeafSlot 0 [0] false)] [(LeafSlot 0 [0] false);(LeafSlot 0 [0] false)] [(0,0);(1,1)] [])"), "{coq}");
        assert!(coq.contains("(AggSignature [(LeafSlot 0 [0] false);(LeafSlot 0 [0] false)] [(LeafSlot 0 [0] false)] [(1,0)] [(0,[0])])"), "{coq}");
        assert!(
            coq.contains("(AggSignature [(LeafSlot 0 [0] true)] [] [] [(0,[0])])"),
            "{coq}"
        );
    }

    #[test]
    fn invalid_aggregate_and_optional_routes_are_exported_before_rust_checking() {
        let dup_route = "\
linear concept Live {}
class Ticket {}
type Pair = { left: Ticket +Live, right: Ticket +Live };
fn bad(first: Ticket +Live) -> Pair
    ensures ownership { return.left <- first; return.right <- first; }
{
    return Pair { left: first, right: first };
}
";
        assert!(compile(dup_route).is_err());
        let coq = emit_agg_call_coq(dup_route).unwrap();
        assert!(coq.contains("[(0,0);(0,1)]"), "{coq}");

        let opt_to_req = "\
linear concept Live {}
class Ticket {}
fn bad_opt(pending: Option<Ticket +Live>) -> Ticket +Live
    ensures ownership { return <- pending.Some; }
{
    match pending {
        Some(t) => { return t; },
    };
}
";
        assert!(compile(opt_to_req).is_err());
        let coq = emit_agg_call_coq(opt_to_req).unwrap();
        assert!(
            coq.contains(
                "(AggSignature [(LeafSlot 0 [0] true)] [(LeafSlot 0 [0] false)] [(0,0)] [])"
            ),
            "{coq}"
        );
    }

    #[test]
    fn borrowed_and_vector_types_remain_explicit_boundaries_in_agg_profile() {
        let source = "linear concept Live {} class Ticket {} fn f(v: Vec<Ticket +Live>) {}";
        assert_eq!(
            emit_agg_call_coq(source).unwrap_err().category,
            Category::Unsupported
        );
    }
}
