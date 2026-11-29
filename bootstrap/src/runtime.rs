use crate::{
    ir::CheckedProgram,
    scalar::{BinaryOp, IntTy, UnaryOp},
    syntax::*,
    Diagnostic,
};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum HostOp {
    Issue,
    Consume,
    Unit,
}

#[derive(Clone, Debug)]
pub struct Config {
    pub bindings: BTreeMap<String, HostOp>,
    pub choices: Vec<bool>,
    pub fuel: usize,
}

impl Default for Config {
    fn default() -> Self {
        Self {
            bindings: BTreeMap::new(),
            choices: Vec::new(),
            fuel: 100_000,
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Value {
    Unit,
    Boolean(bool),
    Integer(i128, IntTy),
    None,
    Some(Box<Value>),
    Resource(usize),
}

impl Value {
    fn copyable(&self) -> bool {
        match self {
            Self::Unit | Self::None | Self::Boolean(_) | Self::Integer(_, _) => true,
            Self::Some(value) => value.copyable(),
            Self::Resource(_) => false,
        }
    }
    fn resources(&self, out: &mut Vec<usize>) {
        match self {
            Self::Resource(id) => out.push(*id),
            Self::Some(value) => value.resources(out),
            _ => {}
        }
    }
}

#[derive(Clone, Debug)]
pub struct Resource {
    pub id: usize,
    pub ty: String,
    pub capabilities: BTreeSet<String>,
}

#[derive(Clone, Debug)]
pub struct Outcome {
    pub value: Value,
    pub issued: Vec<Resource>,
    pub consumed: Vec<usize>,
    pub choices_used: usize,
}

fn quoted(text: &str) -> String {
    let mut out = String::from("\"");
    for c in text.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c.is_control() => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push(c),
        }
    }
    out.push('"');
    out
}

impl Outcome {
    pub fn to_json(&self) -> String {
        fn render_value(value: &Value) -> String {
            match value {
                Value::Unit => "null".to_owned(),
                Value::Boolean(value) => value.to_string(),
                Value::Integer(value, _) => value.to_string(),
                Value::None => "{\"None\":true}".to_owned(),
                Value::Some(inner) => format!("{{\"Some\":{}}}", render_value(inner)),
                Value::Resource(id) => format!("{{\"resource\":{id}}}"),
            }
        }
        let issued = self
            .issued
            .iter()
            .map(|r| {
                format!(
                    "{{\"id\":{},\"type\":{},\"capabilities\":[{}]}}",
                    r.id,
                    quoted(&r.ty),
                    r.capabilities
                        .iter()
                        .map(|c| quoted(c))
                        .collect::<Vec<_>>()
                        .join(",")
                )
            })
            .collect::<Vec<_>>()
            .join(",");
        format!("{{\"status\":\"returned\",\"value\":{},\"issued\":[{}],\"consumed\":{:?},\"choices_used\":{}}}",
            render_value(&self.value), issued, self.consumed, self.choices_used)
    }
}

struct Vm<'a> {
    program: &'a Program,
    config: Config,
    issued: Vec<Resource>,
    consumed: BTreeSet<usize>,
    consumption_order: Vec<usize>,
    choices_used: usize,
}

impl Vm<'_> {
    fn tick(&mut self, span: Span) -> Result<(), Diagnostic> {
        if self.config.fuel == 0 {
            return Err(Diagnostic::runtime(
                "E4004",
                span,
                "execution fuel exhausted",
            ));
        }
        self.config.fuel -= 1;
        Ok(())
    }
    fn fits(&self, value: &Value, expected: &Ty) -> bool {
        match (value, expected) {
            (Value::Unit, Ty::Unit) => true,
            (Value::Boolean(_), Ty::Bool) => true,
            (Value::Integer(value, kind), Ty::Int(expected)) => {
                kind == expected && kind.contains(*value)
            }
            (Value::None, Ty::Option(_, cases)) => cases.none(),
            (Value::Some(value), Ty::Option(t, cases)) => cases.some() && self.fits(value, t),
            (Value::Resource(id), Ty::Resource(name, caps)) => self
                .issued
                .get(*id)
                .map(|r| &r.ty == name && &r.capabilities == caps && !self.consumed.contains(id))
                .unwrap_or(false),
            _ => false,
        }
    }
    fn discard(&self, value: Value, span: Span) -> Result<(), Diagnostic> {
        let mut resources = Vec::new();
        value.resources(&mut resources);
        if resources.is_empty() {
            Ok(())
        } else {
            Err(Diagnostic::runtime(
                "E4003",
                span,
                "runtime attempted to discard a resource",
            ))
        }
    }
    fn issue(&mut self, ty: &Ty, span: Span) -> Result<Value, Diagnostic> {
        if let Ty::Option(inner, _) = ty {
            let choice = *self.config.choices.get(self.choices_used)
                .ok_or_else(|| Diagnostic::runtime("E4002", span, "missing issue choice; pass --choices with one 0/1 bit per optional acquisition"))?;
            self.choices_used += 1;
            if !choice {
                return Ok(Value::None);
            }
            return self.issue(inner, span);
        }
        let Ty::Resource(name, caps) = ty else {
            unreachable!("validated host binding")
        };
        let id = self.issued.len();
        self.issued.push(Resource {
            id,
            ty: name.clone(),
            capabilities: caps.clone(),
        });
        Ok(Value::Resource(id))
    }
    fn expr(&mut self, expr: &Expr, frame: &mut [Option<Value>]) -> Result<Value, Diagnostic> {
        self.tick(expr.span)?;
        match &expr.kind {
            ExprKind::Unit => Ok(Value::Unit),
            ExprKind::Boolean(value) => Ok(Value::Boolean(*value)),
            ExprKind::Integer { value, .. } => {
                let Some(Ty::Int(kind)) = expr.checked_ty else {
                    unreachable!("checked integer literal")
                };
                Ok(Value::Integer(*value, kind))
            }
            ExprKind::Unary { op, value } => match (op, self.expr(value, frame)?) {
                (UnaryOp::Not, Value::Boolean(value)) => Ok(Value::Boolean(!value)),
                (UnaryOp::Neg, Value::Integer(value, kind)) => {
                    let result = -value;
                    if kind.contains(result) {
                        Ok(Value::Integer(result, kind))
                    } else {
                        Err(crate::scalar::trap(expr.span))
                    }
                }
                _ => unreachable!("checked unary operand"),
            },
            ExprKind::Binary { op, left, right } => {
                let left = self.expr(left, frame)?;
                match (&left, op) {
                    (Value::Boolean(false), BinaryOp::And) => return Ok(Value::Boolean(false)),
                    (Value::Boolean(true), BinaryOp::Or) => return Ok(Value::Boolean(true)),
                    _ => {}
                }
                let right = self.expr(right, frame)?;
                if op.comparison() {
                    let ordering = match (&left, &right) {
                        (Value::Integer(a, _), Value::Integer(b, _)) => a.cmp(b),
                        (Value::Boolean(a), Value::Boolean(b)) => a.cmp(b),
                        _ => unreachable!("checked comparable scalars"),
                    };
                    let result = match op {
                        BinaryOp::Eq => ordering.is_eq(),
                        BinaryOp::Ne => !ordering.is_eq(),
                        BinaryOp::Lt => ordering.is_lt(),
                        BinaryOp::Le => !ordering.is_gt(),
                        BinaryOp::Gt => ordering.is_gt(),
                        BinaryOp::Ge => !ordering.is_lt(),
                        _ => unreachable!(),
                    };
                    Ok(Value::Boolean(result))
                } else {
                    match (left, right) {
                        (Value::Integer(a, kind), Value::Integer(b, _)) => {
                            Ok(Value::Integer(op.integer(kind, a, b, expr.span)?, kind))
                        }
                        (Value::Boolean(_), Value::Boolean(right)) => Ok(Value::Boolean(right)),
                        _ => unreachable!("checked binary scalars"),
                    }
                }
            }
            ExprKind::None => Ok(Value::None),
            ExprKind::Some(inner) => Ok(Value::Some(Box::new(self.expr(inner, frame)?))),
            ExprKind::Read { local, copy } => {
                let slot = &mut frame[*local];
                match copy {
                    Some(true) => {
                        let value = slot.as_ref().ok_or_else(|| {
                            Diagnostic::runtime("E4003", expr.span, "copy from a moved local")
                        })?;
                        if !value.copyable() {
                            return Err(Diagnostic::runtime(
                                "E4003",
                                expr.span,
                                "runtime attempted to copy a resource",
                            ));
                        }
                        Ok(value.clone())
                    }
                    Some(false) => slot.take().ok_or_else(|| {
                        Diagnostic::runtime("E4003", expr.span, "move from a moved local")
                    }),
                    None => Err(Diagnostic::runtime(
                        "E4003",
                        expr.span,
                        "executed an unchecked, unreachable expression",
                    )),
                }
            }
            ExprKind::Call { function, args } => {
                let mut values = Vec::new();
                for arg in args {
                    values.push(self.expr(arg, frame)?);
                }
                self.call(*function, values, expr.span)
            }
            ExprKind::Name(_) | ExprKind::CallName { .. } => unreachable!(),
        }
    }
    fn block(
        &mut self,
        body: &Block,
        frame: &mut [Option<Value>],
    ) -> Result<Option<Value>, Diagnostic> {
        let before: Vec<_> = frame.iter().map(Option::is_some).collect();
        for stmt in body {
            self.tick(stmt.span)?;
            match &stmt.kind {
                StmtKind::Let {
                    name, local, value, ..
                } => {
                    let value = self.expr(value, frame)?;
                    if name == "_" {
                        self.discard(value, stmt.span)?;
                    } else {
                        frame[*local] = Some(value);
                    }
                }
                StmtKind::Eval(value) => {
                    let value = self.expr(value, frame)?;
                    self.discard(value, stmt.span)?;
                }
                StmtKind::Return(value) => return Ok(Some(self.expr(value, frame)?)),
                StmtKind::Block(body) => {
                    if let Some(value) = self.block(body, frame)? {
                        return Ok(Some(value));
                    }
                }
                StmtKind::Match { value, arms } => {
                    let value = self.expr(value, frame)?;
                    let some = matches!(value, Value::Some(_));
                    let arm = arms
                        .iter()
                        .find(|arm| match arm.pattern {
                            Pattern::Some { .. } => some,
                            Pattern::None => !some,
                            Pattern::Wildcard => true,
                        })
                        .ok_or_else(|| {
                            Diagnostic::runtime("E4003", stmt.span, "non-exhaustive checked match")
                        })?;
                    if !arm.reachable {
                        return Err(Diagnostic::runtime(
                            "E4003",
                            arm.span,
                            "reached a statically impossible match arm",
                        ));
                    }
                    let mut bound = None;
                    if let Value::Some(payload) = value {
                        if let Pattern::Some {
                            name: Some(_),
                            local,
                        } = arm.pattern
                        {
                            frame[local] = Some(*payload);
                            bound = Some(local);
                        } else {
                            self.discard(*payload, arm.span)?;
                        }
                    }
                    if let Some(value) = self.block(&arm.body, frame)? {
                        return Ok(Some(value));
                    }
                    if let Some(local) = bound {
                        if let Some(payload) = frame[local].take() {
                            self.discard(payload, arm.span)?;
                        }
                    }
                }
            }
        }
        for (local, existed) in before.into_iter().enumerate() {
            if !existed {
                if let Some(value) = frame[local].take() {
                    self.discard(value, Span::default())?;
                }
            }
        }
        Ok(None)
    }
    fn call(&mut self, id: usize, args: Vec<Value>, span: Span) -> Result<Value, Diagnostic> {
        self.tick(span)?;
        let function = self.program.functions[id].clone();
        if args.len() != function.params.len()
            || !args
                .iter()
                .zip(&function.params)
                .all(|(v, p)| self.fits(v, &p.ty))
        {
            return Err(Diagnostic::runtime(
                "E4003",
                span,
                "runtime argument does not match the checked signature",
            ));
        }
        let mut required = Vec::new();
        for (value, param) in args.iter().zip(&function.params) {
            if !param.consumed.is_empty() {
                value.resources(&mut required);
            }
        }
        let result = if let Some(body) = &function.body {
            let mut frame = vec![None; function.locals.len()];
            for (param, value) in function.params.iter().zip(args) {
                frame[param.local] = Some(value);
            }
            let result = self.block(body, &mut frame)?.ok_or_else(|| {
                Diagnostic::runtime("E4003", span, "checked function did not return")
            })?;
            for value in frame.into_iter().flatten() {
                self.discard(value, span)?;
            }
            result
        } else {
            let binding = self.config.bindings[&function.name];
            match binding {
                HostOp::Issue => {
                    let value = self.issue(&function.result, span)?;
                    if matches!(function.result, Ty::Option(_, _)) && !matches!(value, Value::None)
                    {
                        Value::Some(Box::new(value))
                    } else {
                        value
                    }
                }
                HostOp::Consume => {
                    let Value::Resource(resource) = args.into_iter().next().unwrap() else {
                        unreachable!()
                    };
                    if !self.consumed.insert(resource) {
                        return Err(Diagnostic::runtime(
                            "E4003",
                            span,
                            "resource was consumed twice",
                        ));
                    }
                    self.consumption_order.push(resource);
                    Value::Unit
                }
                HostOp::Unit => Value::Unit,
            }
        };
        if !required
            .iter()
            .all(|resource| self.consumed.contains(resource))
        {
            return Err(Diagnostic::runtime(
                "E4003",
                span,
                "owned input consumption contract was not fulfilled",
            ));
        }
        if !self.fits(&result, &function.result) {
            return Err(Diagnostic::runtime(
                "E4003",
                span,
                "runtime result does not match the checked signature",
            ));
        }
        Ok(result)
    }
}

pub(crate) fn validate_bindings(
    program: &Program,
    bindings: &BTreeMap<String, HostOp>,
) -> Result<(), Diagnostic> {
    for name in bindings.keys() {
        if !program
            .functions
            .iter()
            .any(|f| f.name == *name && f.body.is_none())
        {
            return Err(Diagnostic::runtime(
                "E4001",
                Span::default(),
                format!("binding '{name}' is not an extern declaration"),
            ));
        }
    }
    for function in program.functions.iter().filter(|f| f.body.is_none()) {
        let op = bindings.get(&function.name).ok_or_else(|| {
            Diagnostic::runtime(
                "E4001",
                function.span,
                format!("extern '{}' needs an explicit host binding", function.name),
            )
        })?;
        let is_resource = |ty: &Ty| matches!(ty, Ty::Resource(_, caps) if !caps.is_empty());
        let valid = match op {
            HostOp::Issue => {
                function.params.is_empty()
                    && (is_resource(&function.result)
                        || matches!(&function.result, Ty::Option(inner, _) if is_resource(inner)))
            }
            HostOp::Consume => {
                function.params.len() == 1
                    && function.result == Ty::Unit
                    && matches!(&function.params[0].ty, Ty::Resource(_, caps) if !caps.is_empty() && &function.params[0].consumed == caps)
            }
            HostOp::Unit => function.params.is_empty() && function.result == Ty::Unit,
        };
        if !valid {
            return Err(Diagnostic::runtime(
                "E4001",
                function.span,
                format!(
                    "host binding {op:?} does not match extern '{}' signature",
                    function.name
                ),
            ));
        }
    }
    Ok(())
}

impl CheckedProgram {
    pub fn run(&self, entry: &str, config: Config) -> Result<Outcome, Diagnostic> {
        validate_bindings(&self.program, &config.bindings)?;
        let id = self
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
        if !self.program.functions[id].params.is_empty() {
            return Err(Diagnostic::runtime(
                "E4001",
                self.program.functions[id].span,
                "entry function must have no parameters",
            ));
        }
        let mut vm = Vm {
            program: &self.program,
            config,
            issued: Vec::new(),
            consumed: BTreeSet::new(),
            consumption_order: Vec::new(),
            choices_used: 0,
        };
        let value = vm.call(id, Vec::new(), self.program.functions[id].span)?;
        let mut held = Vec::new();
        value.resources(&mut held);
        for resource in &vm.issued {
            let count = held.iter().filter(|id| **id == resource.id).count()
                + usize::from(vm.consumed.contains(&resource.id));
            if count != 1 {
                return Err(Diagnostic::runtime(
                    "E4003",
                    Span::default(),
                    format!("resource {} has {count} owners/consumptions", resource.id),
                ));
            }
        }
        Ok(Outcome {
            value,
            issued: vm.issued,
            consumed: vm.consumption_order,
            choices_used: vm.choices_used,
        })
    }
}
