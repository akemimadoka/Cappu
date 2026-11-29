//! Direct, typed C11 lowering for the checked M0 subset.
use crate::{
    runtime::HostOp,
    scalar::{BinaryOp, IntTy, UnaryOp},
    syntax::*,
    CheckedProgram, Diagnostic,
};
use std::{collections::BTreeMap, fmt::Write};

#[derive(Clone, Debug, PartialEq, Eq)]
enum Repr {
    Unit,
    Bool,
    Int(IntTy),
    Ticket(String),
    Option(Box<Repr>),
}

impl From<&Ty> for Repr {
    fn from(ty: &Ty) -> Self {
        match ty {
            Ty::Unit => Self::Unit,
            Ty::Bool => Self::Bool,
            Ty::Int(kind) => Self::Int(*kind),
            Ty::Resource(name, _) => Self::Ticket(name.clone()),
            Ty::Option(inner, _) => Self::Option(Box::new(Self::from(inner.as_ref()))),
        }
    }
}

#[derive(Default)]
struct Types(Vec<Repr>);

impl Types {
    fn name(&mut self, ty: &Ty) -> String {
        self.intern(&Repr::from(ty))
    }

    fn intern(&mut self, repr: &Repr) -> String {
        if *repr == Repr::Unit {
            return "void".into();
        }
        if let Some(id) = self.0.iter().position(|r| r == repr) {
            return format!("cp_t{id}");
        }
        if let Repr::Option(inner) = repr {
            self.intern(inner);
        }
        let id = self.0.len();
        self.0.push(repr.clone());
        format!("cp_t{id}")
    }

    fn declarations(&mut self) -> String {
        let mut out = String::new();
        for (id, repr) in self.0.clone().iter().enumerate() {
            match repr {
                Repr::Bool => writeln!(out, "typedef _Bool cp_t{id};").unwrap(),
                Repr::Int(kind) => writeln!(
                    out,
                    "typedef {} cp_t{id};",
                    match kind {
                        IntTy::I32 => "int32_t",
                        IntTy::U32 => "uint32_t",
                        IntTy::Usize => "size_t",
                    }
                )
                .unwrap(),
                Repr::Ticket(_) => {
                    writeln!(out, "typedef struct {{ size_t id; }} cp_t{id};").unwrap()
                }
                Repr::Option(inner) if **inner == Repr::Unit => {
                    writeln!(out, "typedef struct {{ uint8_t tag; }} cp_t{id};").unwrap();
                }
                Repr::Option(inner) => {
                    let name = self.intern(inner);
                    writeln!(out, "typedef struct {{ uint8_t tag; union {{ {name} some; }} payload; }} cp_t{id};").unwrap();
                }
                Repr::Unit => unreachable!(),
            }
        }
        for (id, repr) in self.0.clone().iter().enumerate() {
            for show in [false, true] {
                let operation = if show { "show" } else { "hold" };
                writeln!(
                    out,
                    "void cp_{operation}_{id}(cp_context *ctx, cp_t{id} value) {{\n(void)ctx;"
                )
                .unwrap();
                match repr {
                    Repr::Bool if show => {
                        out.push_str("fputs(value ? \"true\" : \"false\", stdout);\n")
                    }
                    Repr::Int(kind) if show => out.push_str(match kind {
                        IntTy::I32 => "printf(\"%\" PRId32, value);\n",
                        IntTy::U32 => "printf(\"%\" PRIu32, value);\n",
                        IntTy::Usize => "printf(\"%zu\", value);\n",
                    }),
                    Repr::Bool | Repr::Int(_) => out.push_str("(void)value;\n"),
                    Repr::Ticket(_) if show => {
                        out.push_str("printf(\"{\\\"resource\\\":%zu}\", value.id);\n");
                    }
                    Repr::Ticket(_) => out.push_str("cp_hold(ctx, value.id);\n"),
                    Repr::Option(inner) => {
                        out.push_str("if (value.tag == 1) {\n");
                        if show {
                            out.push_str("fputs(\"{\\\"Some\\\":\", stdout);\n");
                        }
                        if **inner == Repr::Unit {
                            if show {
                                out.push_str("fputs(\"null\", stdout);\n");
                            }
                        } else {
                            let name = self.intern(inner);
                            let inner_id = name.trim_start_matches("cp_t");
                            writeln!(out, "cp_{operation}_{inner_id}(ctx, value.payload.some);")
                                .unwrap();
                        }
                        if show {
                            out.push_str("putchar('}');\n");
                        }
                        out.push_str("} else if (value.tag == 0) {\n");
                        if show {
                            out.push_str("fputs(\"{\\\"None\\\":true}\", stdout);\n");
                        }
                        out.push_str(
                            "} else cp_fail(ctx, 1, 1, \"E4003\", \"invalid Option tag\");\n",
                        );
                    }
                    Repr::Unit => unreachable!(),
                }
                out.push_str("}\n");
            }
        }
        out
    }
}

fn quoted(value: &str) -> String {
    let mut out = String::from("\"");
    for byte in value.bytes() {
        match byte {
            b'"' => out.push_str("\\\""),
            b'\\' => out.push_str("\\\\"),
            32..=126 => out.push(char::from(byte)),
            _ => write!(out, "\\{byte:03o}").unwrap(),
        }
    }
    out.push('"');
    out
}

struct Emitter<'a> {
    program: &'a Program,
    types: Types,
    out: String,
    temporary: usize,
    function: usize,
}

impl Emitter<'_> {
    fn return_contract(&mut self, value: Option<&str>) {
        let function = &self.program.functions[self.function];
        for param in &function.params {
            if !param.consumed.is_empty() {
                self.line(format!(
                    "cp_require_consumed(ctx, v{}.id, line, column);",
                    param.local
                ));
            } else if param.ty.has_linear() {
                let mut input = format!("v{}", param.local);
                let mut input_ty = &param.ty;
                let mut conditions = Vec::new();
                while let Ty::Option(inner, _) = input_ty {
                    conditions.push(format!("{input}.tag == 1"));
                    input.push_str(".payload.some");
                    input_ty = inner;
                }
                if !conditions.is_empty() {
                    self.line(format!("if ({}) {{", conditions.join(" && ")));
                }
                let mut result = value
                    .expect("preserving input has a return path")
                    .to_owned();
                let mut ty = &function.result;
                while let Ty::Option(inner, _) = ty {
                    self.line(format!("if ({result}.tag != 1) cp_fail(ctx, line, column, \"E4003\", \"preserved input was not returned\");"));
                    result.push_str(".payload.some");
                    ty = inner;
                }
                self.line(format!(
                    "cp_require_preserved(ctx, {input}.id, {result}.id, line, column);"
                ));
                if !conditions.is_empty() {
                    self.line("}");
                }
            }
        }
    }
    fn line(&mut self, line: impl AsRef<str>) {
        self.out.push_str(line.as_ref());
        self.out.push('\n');
    }

    fn tick(&mut self, span: Span) {
        self.line(format!("cp_tick(ctx, {}, {});", span.line, span.column));
    }

    fn temporary(&mut self, ty: &Ty, value: &str) -> String {
        let name = format!("tmp{}", self.temporary);
        self.temporary += 1;
        let ty = self.types.name(ty);
        self.line(format!("{ty} {name} = {value};\n(void){name};"));
        name
    }

    fn expression(&mut self, expr: &Expr) -> Option<String> {
        let ty = expr
            .checked_ty
            .as_ref()
            .expect("reachable checked expression");
        self.tick(expr.span);
        match &expr.kind {
            ExprKind::Unit => None,
            ExprKind::Boolean(value) => Some(self.temporary(ty, if *value { "1" } else { "0" })),
            ExprKind::Integer { value, .. } => {
                let literal = match ty {
                    Ty::Int(IntTy::I32) if *value == i32::MIN as i128 => "INT32_MIN".into(),
                    Ty::Int(IntTy::I32) if *value < 0 => format!("(-INT32_C({}))", -value),
                    Ty::Int(IntTy::I32) => format!("INT32_C({value})"),
                    Ty::Int(IntTy::U32) => format!("UINT32_C({value})"),
                    Ty::Int(IntTy::Usize) => format!("((size_t)UINT64_C({value}))"),
                    _ => unreachable!("typed integer"),
                };
                Some(self.temporary(ty, &literal))
            }
            ExprKind::Unary { op, value } => {
                let value = self.expression(value).unwrap();
                let expression = match op {
                    UnaryOp::Not => format!("!{value}"),
                    UnaryOp::Neg => format!(
                        "cp_i32_neg(ctx, {value}, {}, {})",
                        expr.span.line, expr.span.column
                    ),
                };
                Some(self.temporary(ty, &expression))
            }
            ExprKind::Binary { op, left, right } => {
                let left_value = self.expression(left).unwrap();
                if op.logical() {
                    let result = self.temporary(ty, &left_value);
                    self.line(format!(
                        "if ({}{result}) {{",
                        if *op == BinaryOp::Or { "!" } else { "" }
                    ));
                    let right = self.expression(right).unwrap();
                    self.line(format!("{result} = {right};\n}}"));
                    return Some(result);
                }
                let right_value = self.expression(right).unwrap();
                let expression = if op.comparison() {
                    format!("({left_value} {} {right_value})", op.text())
                } else {
                    let Ty::Int(kind) = left.checked_ty.as_ref().unwrap() else {
                        unreachable!()
                    };
                    let operation = match op {
                        BinaryOp::Add => "add",
                        BinaryOp::Sub => "sub",
                        BinaryOp::Mul => "mul",
                        BinaryOp::Div => "div",
                        BinaryOp::Rem => "rem",
                        _ => unreachable!(),
                    };
                    format!(
                        "cp_{}_{operation}(ctx, {left_value}, {right_value}, {}, {})",
                        kind.name(),
                        expr.span.line,
                        expr.span.column
                    )
                };
                Some(self.temporary(ty, &expression))
            }
            ExprKind::Read { local, .. } => (ty != &Ty::Unit).then(|| format!("v{local}")),
            ExprKind::None => {
                let name = self.types.name(ty);
                Some(self.temporary(ty, &format!("({name}){{.tag = 0}}")))
            }
            ExprKind::Some(inner) => {
                let value = self.expression(inner);
                let name = self.types.name(ty);
                let initializer = match value {
                    Some(value) => format!("({name}){{.tag = 1, .payload = {{.some = {value}}}}}"),
                    None => format!("({name}){{.tag = 1}}"),
                };
                Some(self.temporary(ty, &initializer))
            }
            ExprKind::Call { function, args } => {
                // C11 leaves argument evaluation order unspecified; lower effects first.
                let values: Vec<_> = args.iter().filter_map(|arg| self.expression(arg)).collect();
                let suffix = values.iter().map(|v| format!(", {v}")).collect::<String>();
                let call = format!(
                    "cp_fn_{function}(ctx, {}, {}{suffix})",
                    expr.span.line, expr.span.column
                );
                if ty == &Ty::Unit {
                    self.line(format!("{call};"));
                    None
                } else {
                    Some(self.temporary(ty, &call))
                }
            }
            ExprKind::Name(_) | ExprKind::CallName { .. } => unreachable!(),
        }
    }

    fn block(&mut self, body: &Block) -> bool {
        for stmt in body {
            self.tick(stmt.span);
            let normal = match &stmt.kind {
                StmtKind::AssignName { .. } => unreachable!(),
                StmtKind::Assign { local, value } => {
                    if let Some(value) = self.expression(value) {
                        self.line(format!("v{local} = {value};"));
                    }
                    true
                }
                StmtKind::If {
                    condition,
                    then_body,
                    else_body,
                } => {
                    let value = self.expression(condition).unwrap();
                    if let Some(truth) = known_bool(condition) {
                        self.line("{");
                        let normal = self.block(if truth { then_body } else { else_body });
                        self.line("}");
                        normal
                    } else {
                        self.line(format!("if ({value}) {{"));
                        let then_normal = self.block(then_body);
                        self.line("} else {");
                        let else_normal = self.block(else_body);
                        self.line("}");
                        then_normal || else_normal
                    }
                }
                StmtKind::While { condition, body } => {
                    self.line("for (;;) {");
                    let value = self.expression(condition).unwrap();
                    self.line(format!("if (!{value}) break;"));
                    if known_bool(condition) != Some(false) {
                        self.block(body);
                    }
                    self.line("}");
                    known_bool(condition) != Some(true)
                }
                StmtKind::Let {
                    name, local, value, ..
                } => {
                    if let Some(value_name) = self.expression(value) {
                        if name != "_" {
                            let ty = self.types.name(value.checked_ty.as_ref().unwrap());
                            self.line(format!("{ty} v{local} = {value_name};\n(void)v{local};"));
                        }
                    }
                    true
                }
                StmtKind::Eval(value) => {
                    self.expression(value);
                    true
                }
                StmtKind::Return(value) => {
                    let value = self.expression(value);
                    self.return_contract(value.as_deref());
                    self.line(match value {
                        Some(value) => format!("return {value};"),
                        None => "return;".into(),
                    });
                    false
                }
                StmtKind::Block(body) => {
                    self.line("{");
                    let normal = self.block(body);
                    self.line("}");
                    normal
                }
                StmtKind::Match { value, arms } => {
                    let name = self.expression(value).unwrap();
                    let Ty::Option(inner, cases) = value.checked_ty.as_ref().unwrap() else {
                        unreachable!()
                    };
                    let mut normal = false;
                    for some in [true, false] {
                        self.line(format!(
                            "{}if ({name}.tag == {}) {{",
                            if some { "" } else { "} else " },
                            u8::from(some)
                        ));
                        let arm = arms.iter().find(|arm| match arm.pattern {
                            Pattern::Some { .. } => some,
                            Pattern::None => !some,
                            Pattern::Wildcard => true,
                        });
                        if let Some(arm) = arm.filter(|arm| {
                            arm.reachable && if some { cases.some() } else { cases.none() }
                        }) {
                            if some {
                                if let Pattern::Some {
                                    name: Some(_),
                                    local,
                                } = &arm.pattern
                                {
                                    if **inner != Ty::Unit {
                                        let ty = self.types.name(inner);
                                        self.line(format!(
                                            "{ty} v{local} = {name}.payload.some;\n(void)v{local};"
                                        ));
                                    }
                                }
                            }
                            normal |= self.block(&arm.body);
                        } else {
                            self.line("cp_fail(ctx, 1, 1, \"E4003\", \"reached a statically impossible match arm\");");
                        }
                    }
                    self.line("} else cp_fail(ctx, 1, 1, \"E4003\", \"invalid Option tag\");");
                    normal
                }
            };
            if !normal {
                return false;
            }
        }
        true
    }

    fn signature(&mut self, id: usize) -> String {
        let function = &self.program.functions[id];
        let result = self.types.name(&function.result);
        let mut out = format!("{result} cp_fn_{id}(cp_context *ctx, size_t line, size_t column");
        for param in &function.params {
            if param.ty != Ty::Unit {
                let ty = self.types.name(&param.ty);
                write!(out, ", {ty} v{}", param.local).unwrap();
            }
        }
        out.push(')');
        out
    }

    fn host(&mut self, id: usize, op: HostOp) {
        let function = &self.program.functions[id];
        match op {
            HostOp::Unit => self.line("return;"),
            HostOp::Consume => {
                self.line(format!(
                    "cp_consume(ctx, v{}.id, line, column);\nreturn;",
                    function.params[0].local
                ));
            }
            HostOp::Issue => {
                let (resource, optional) = match &function.result {
                    Ty::Option(inner, _) => (inner.as_ref(), true),
                    resource => (resource, false),
                };
                let Ty::Resource(name, caps) = resource else {
                    unreachable!()
                };
                let result = self.types.name(&function.result);
                let ticket = self.types.name(resource);
                if optional {
                    self.line(format!(
                        "if (!cp_choice(ctx, line, column)) return ({result}){{.tag = 0}};"
                    ));
                }
                let caps = format!(
                    "[{}]",
                    caps.iter()
                        .map(|c| format!("\"{c}\""))
                        .collect::<Vec<_>>()
                        .join(",")
                );
                let issue = format!(
                    "({ticket}){{.id = cp_issue(ctx, {}, {})}}",
                    quoted(name),
                    quoted(&caps)
                );
                if optional {
                    self.line(format!(
                        "return ({result}){{.tag = 1, .payload = {{.some = {issue}}}}};"
                    ));
                } else {
                    self.line(format!("return {issue};"));
                }
            }
        }
    }
}

impl CheckedProgram {
    /// Emit one standalone C11 translation unit. Bindings and entry are fixed at build time.
    pub fn emit_c11(
        &self,
        entry: &str,
        bindings: &BTreeMap<String, HostOp>,
        source_name: &str,
    ) -> Result<String, Diagnostic> {
        crate::runtime::validate_bindings(&self.program, bindings)?;
        let entry_id = self
            .program
            .functions
            .iter()
            .position(|f| f.name == entry)
            .ok_or_else(|| {
                Diagnostic::runtime(
                    "E4001",
                    Span::default(),
                    format!("unknown entry function '{entry}'"),
                )
            })?;
        let function = &self.program.functions[entry_id];
        if !function.params.is_empty() {
            return Err(Diagnostic::runtime(
                "E4001",
                function.span,
                "entry function must have no parameters",
            ));
        }
        let mut emitter = Emitter {
            program: &self.program,
            types: Types::default(),
            out: String::new(),
            temporary: 0,
            function: 0,
        };
        for id in 0..self.program.functions.len() {
            let signature = emitter.signature(id);
            emitter.line(format!("{signature};"));
        }
        for (id, function) in self.program.functions.iter().enumerate() {
            emitter.function = id;
            emitter.line(format!("\n/* Cappu function {} */", function.name));
            let signature = emitter.signature(id);
            emitter.line(format!("{signature} {{\ncp_tick(ctx, line, column);"));
            for param in &function.params {
                if param.ty != Ty::Unit {
                    emitter.line(format!("(void)v{};", param.local));
                }
            }
            if let Some(body) = &function.body {
                emitter.block(body);
            } else {
                emitter.host(id, bindings[&function.name]);
            }
            emitter.line(
                "cp_fail(ctx, line, column, \"E4003\", \"checked function did not return\");\n}",
            );
        }
        emitter.line("\nint main(int argc, char **argv) {");
        emitter.line(format!("cp_context storage = {{.source = {}, .choices = \"\", .fuel = 100000}};\ncp_context *ctx = &storage;\ncp_arguments(ctx, argc, argv);", quoted(source_name)));
        let call = format!(
            "cp_fn_{entry_id}(ctx, {}, {})",
            function.span.line, function.span.column
        );
        if function.result == Ty::Unit {
            emitter.line(format!("{call};\ncp_validate(ctx);\nfputs(\"{{\\\"status\\\":\\\"returned\\\",\\\"value\\\":null\", stdout);"));
        } else {
            let ty = emitter.types.name(&function.result);
            let id = ty.trim_start_matches("cp_t");
            emitter.line(format!("{ty} result = {call};\ncp_hold_{id}(ctx, result);\ncp_validate(ctx);\nfputs(\"{{\\\"status\\\":\\\"returned\\\",\\\"value\\\":\", stdout);\ncp_show_{id}(ctx, result);"));
        }
        emitter.line("cp_outcome_tail(ctx);\nreturn 0;\n}");
        Ok(format!("/* Generated by Cappu. Experimental subset ABI; no source translation proof. */\n{}\n{}\n_Static_assert(sizeof(size_t) * CHAR_BIT == {}, \"Cappu target usize width mismatch\");\n{}\n{}", include_str!("native_runtime.c"), include_str!("native_scalar.c"), usize::BITS, emitter.types.declarations(), emitter.out))
    }
}
