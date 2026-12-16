use crate::syntax::*;
use std::fmt::Write;

#[derive(Clone, Debug)]
pub struct CheckedProgram {
    pub(crate) program: Program,
    pub(crate) destructors: std::collections::BTreeMap<usize, usize>,
    pub(crate) cleanup_locals: Vec<Vec<Option<Ty>>>,
    pub(crate) source_map: Vec<(usize, String)>,
    pub(crate) project_entries: Option<std::collections::BTreeMap<String, String>>,
}

impl CheckedProgram {
    pub(crate) fn entry_index(&self, entry: &str) -> Option<usize> {
        let name = if let Some(entries) = &self.project_entries {
            entries.get(entry)?.as_str()
        } else {
            entry
        };
        self.program
            .functions
            .iter()
            .position(|function| function.name == name && function.body.is_some())
    }

    pub fn function_count(&self) -> usize {
        self.program.functions.len()
    }
    pub fn emit_ir(&self) -> Result<String, crate::Diagnostic> {
        crate::compiler_stack::run(|| Ok(self.emit_ir_inner()))
    }
    fn emit_ir_inner(&self) -> String {
        let mut out = String::from("; Cappu M0 checked IR v0 (experimental)\n");
        for (id, function) in self.program.functions.iter().enumerate() {
            write!(
                out,
                "{} @{}[{}](",
                if function.body.is_some() {
                    "fn"
                } else {
                    "extern"
                },
                function.name,
                id
            )
            .unwrap();
            for (i, param) in function.params.iter().enumerate() {
                if i != 0 {
                    out.push_str(", ");
                }
                write!(out, "%{}: {}", param.local, param.ty).unwrap();
                if !param.consumed.is_empty() {
                    write!(out, " consume {:?}", param.consumed).unwrap();
                }
            }
            writeln!(out, ") -> {}", function.result).unwrap();
            if let Some(case) = &function.return_case {
                writeln!(out, "; ensures case {case}").unwrap();
            }
            if let Some(source) = &function.borrow_contract {
                match source {
                    crate::borrow::ReturnSource::Param { param, path } => {
                        writeln!(out, "; borrows return <- param{param} {path:?}").unwrap();
                    }
                    crate::borrow::ReturnSource::Static => {
                        writeln!(out, "; borrows return <- @static").unwrap();
                    }
                }
            }
            for leaf in &function.borrow_leaves {
                writeln!(
                    out,
                    "; borrows return{:?} <- param{} {:?}{}",
                    leaf.output,
                    leaf.param,
                    leaf.path,
                    if leaf.exclusive { " mut" } else { "" }
                )
                .unwrap();
            }
            for leaf in &function.contract {
                writeln!(
                    out,
                    "; ownership {}param{} {:?} consume {:?} output {:?}",
                    if leaf.borrowed { "storage " } else { "" },
                    leaf.param,
                    leaf.path,
                    leaf.consumed,
                    leaf.output
                )
                .unwrap();
            }
            if let Some(body) = &function.body {
                block(&mut out, body, 1);
            }
        }
        out
    }
}

fn expression(expr: &Expr) -> String {
    match &expr.kind {
        ExprKind::Vector { op, element, args } => {
            let types = element
                .as_ref()
                .map_or(String::new(), |ty| format!("::<{ty}>"));
            let arguments = args.iter().map(expression).collect::<Vec<_>>().join(", ");
            format!("{}{types}({arguments})", op.name())
        }
        ExprKind::Alloc { op, args } => {
            let arguments = args.iter().map(expression).collect::<Vec<_>>().join(", ");
            format!("{}({arguments})", op.name())
        }
        ExprKind::HeapReserve(item) => format!("heap_reserve::<{item}>()"),
        ExprKind::HeapInit { slot, value } => {
            format!("heap_init({}, {})", expression(slot), expression(value))
        }
        ExprKind::HeapTake(owner) => format!("owned_into_inner({})", expression(owner)),
        ExprKind::HeapBorrow { owner, mutable } => {
            let name = if *mutable {
                "owned_borrow_mut"
            } else {
                "owned_borrow"
            };
            format!("{name}({})", expression(owner))
        }
        ExprKind::Replace { target, value } => {
            format!("replace({}, {})", expression(target), expression(value))
        }
        ExprKind::Borrow(_) | ExprKind::BorrowMut(_) => {
            unreachable!("resolved borrow")
        }
        ExprKind::Deref(value) => format!("load-copy({})", expression(value)),
        ExprKind::BorrowPlace {
            local,
            path,
            indirect,
            mutable,
            ..
        } => format!(
            "borrow-{} {}%{local} {path:?}",
            if *mutable { "exclusive" } else { "shared" },
            if *indirect { "*" } else { "" }
        ),
        ExprKind::ReadRef { local, path, .. } => format!("load-copy *%{local} {path:?}"),
        ExprKind::ReadPlace {
            local, path, copy, ..
        } => format!(
            "{} %{local}{}",
            if *copy { "copy" } else { "move" },
            path.iter()
                .map(|index| format!(".f{index}"))
                .collect::<String>()
        ),
        ExprKind::Construct { .. } => unreachable!(),
        ExprKind::Record { record, fields } => format!(
            "{} {{ {} }}",
            record.name,
            fields
                .iter()
                .map(|(name, value)| format!("{name}: {}", expression(value)))
                .collect::<Vec<_>>()
                .join(", ")
        ),
        ExprKind::Field { value, name, .. } => format!("{}.{}", expression(value), name),
        ExprKind::Unit => "unit".to_owned(),
        ExprKind::Boolean(value) => value.to_string(),
        ExprKind::ByteString(bytes) => format!("b\"[{} bytes]\"", bytes.len()),
        ExprKind::Integer { value, .. } => format!(
            "{value}:{}",
            expr.checked_ty
                .as_ref()
                .map(ToString::to_string)
                .unwrap_or_else(|| "unchecked".into())
        ),
        ExprKind::Unary {
            op: crate::scalar::UnaryOp::Cast(kind),
            value,
        } => format!("({} as {kind})", expression(value)),
        ExprKind::Unary { op, value } => format!("{op:?}({})", expression(value)),
        ExprKind::Binary { op, left, right } => {
            format!("({} {} {})", expression(left), op.text(), expression(right))
        }
        ExprKind::None => "none".to_owned(),
        ExprKind::Some(value) => format!("some({})", expression(value)),
        ExprKind::Read { local, copy } => format!(
            "{} %{local}",
            match copy {
                Some(true) => "copy",
                Some(false) => "move",
                None => "unreachable-read",
            }
        ),
        ExprKind::Call { function, args, .. } => format!(
            "call @{function}({})",
            args.iter().map(expression).collect::<Vec<_>>().join(", ")
        ),
        ExprKind::Name(_)
        | ExprKind::CallName { .. }
        | ExprKind::MatchValue(_)
        | ExprKind::Hoisted { .. } => unreachable!(),
    }
}

fn block(out: &mut String, body: &Block, depth: usize) {
    let indent = "  ".repeat(depth);
    for stmt in body {
        match &stmt.kind {
            StmtKind::AssignName { .. } | StmtKind::AssignPlace { .. } => unreachable!(),
            StmtKind::Store {
                local,
                path,
                indirect,
                value,
                ..
            } => {
                writeln!(
                    out,
                    "{indent}store-copy {}%{local} {path:?} := {}",
                    if *indirect { "*" } else { "" },
                    expression(value)
                )
                .unwrap();
            }
            StmtKind::Assign { local, value } => {
                writeln!(out, "{indent}%{local} := {}", expression(value)).unwrap();
            }
            StmtKind::If {
                condition,
                then_body,
                else_body,
            } => {
                writeln!(out, "{indent}if {} {{", expression(condition)).unwrap();
                block(out, then_body, depth + 1);
                writeln!(out, "{indent}}} else {{").unwrap();
                block(out, else_body, depth + 1);
                writeln!(out, "{indent}}}").unwrap();
            }
            StmtKind::While { condition, body } => {
                writeln!(out, "{indent}while {} {{", expression(condition)).unwrap();
                block(out, body, depth + 1);
                writeln!(out, "{indent}}}").unwrap();
            }
            StmtKind::WhileLet { value, arm } => {
                let binding = match arm.pattern.local() {
                    Some(local) => format!("some %{local}"),
                    None => "some _".to_owned(),
                };
                writeln!(
                    out,
                    "{indent}while let {binding} = {} {{",
                    expression(value)
                )
                .unwrap();
                block(out, &arm.body, depth + 1);
                writeln!(out, "{indent}}}").unwrap();
            }
            StmtKind::Let {
                name, local, value, ..
            } => {
                if name == "_" {
                    writeln!(out, "{indent}discard {}", expression(value)).unwrap();
                } else {
                    writeln!(out, "{indent}%{local} = {}", expression(value)).unwrap();
                }
            }
            StmtKind::Eval(value) => {
                writeln!(out, "{indent}discard {}", expression(value)).unwrap();
            }
            StmtKind::Return(value) => {
                writeln!(out, "{indent}return {}", expression(value)).unwrap();
            }
            StmtKind::Block(body) => {
                writeln!(out, "{indent}scope {{").unwrap();
                block(out, body, depth + 1);
                writeln!(out, "{indent}}}").unwrap();
            }
            StmtKind::Declare { local, ty, .. } => {
                let ty = ty.as_ref().expect("checked match result");
                writeln!(out, "{indent}%{local}: {ty} = uninit").unwrap();
            }
            StmtKind::Match {
                value,
                arms,
                result,
            } => {
                match result {
                    Some(result) => writeln!(
                        out,
                        "{indent}match {} -> %{} {{",
                        expression(value),
                        result.local
                    ),
                    None => writeln!(out, "{indent}match {} {{", expression(value)),
                }
                .unwrap();
                for arm in arms {
                    let label = match (&value.checked_ty, &arm.pattern) {
                        (Some(Ty::Option(..)), pattern) if pattern.option_case() == Some(1) => {
                            match pattern.local() {
                                Some(local) => format!("some %{local}"),
                                None => "some _".to_owned(),
                            }
                        }
                        (Some(Ty::Option(..)), pattern) if pattern.option_case() == Some(2) => {
                            "none".to_owned()
                        }
                        (_, Pattern::Wildcard) => "_".to_owned(),
                        (
                            _,
                            Pattern::Member {
                                case,
                                name,
                                local,
                                with_payload,
                            },
                        ) => {
                            if let Some(name) = name {
                                format!("{case}({name}@{local})")
                            } else if *with_payload {
                                format!("{case}(_)")
                            } else {
                                case.clone()
                            }
                        }
                    };
                    writeln!(
                        out,
                        "{indent}  {label}{}:",
                        if arm.reachable { "" } else { " [unreachable]" }
                    )
                    .unwrap();
                    block(out, &arm.body, depth + 2);
                }
                writeln!(out, "{indent}}}").unwrap();
            }
        }
    }
}
