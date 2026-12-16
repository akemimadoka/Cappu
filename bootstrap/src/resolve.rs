use crate::{records, syntax::*, Diagnostic};
use std::collections::{BTreeMap, BTreeSet};

pub(crate) fn validate_ty(
    ty: &Ty,
    types: &BTreeMap<String, DeclKind>,
    span: Span,
) -> Result<(), Diagnostic> {
    if ty.arena_nested() {
        return Err(Diagnostic::error(
            "E2018",
            span,
            "Arena<@r> is only accepted directly or behind one reference in a local, parameter or result",
        ));
    }
    validate_ty_once(ty, types, span, &mut BTreeSet::new())
}

fn validate_ty_once(
    ty: &Ty,
    types: &BTreeMap<String, DeclKind>,
    span: Span,
    visited: &mut BTreeSet<usize>,
) -> Result<(), Diagnostic> {
    match ty {
        Ty::Apply(_, _) | Ty::BrandArg(_) => unreachable!("unexpanded type application"),
        Ty::Unit
        | Ty::Bool
        | Ty::Int(_)
        | Ty::GlobalAlloc
        | Ty::Block
        | Ty::Arena(_)
        | Ty::ArenaHandle(_) => Ok(()),
        Ty::SharedRef(inner) | Ty::MutRef(inner) => {
            validate_ty_once(inner, types, span, visited)?;
            if inner.contains_reference() || !inner.has_storage() {
                return Err(Diagnostic::unsupported(
                    span,
                    "nested and zero-storage references require later lifetime/address rules",
                ));
            }
            Ok(())
        }
        Ty::Option(t, _) => validate_ty_once(t, types, span, visited),
        Ty::HeapSlot(item)
        | Ty::Owned(item)
        | Ty::Vector(item, _)
        | Ty::Slice(item)
        | Ty::SliceMut(item) => {
            crate::heap::validate_item(item, span)?;
            validate_ty_once(item, types, span, visited)
        }
        Ty::Record(record) => {
            if record.parameter.is_some() {
                return Ok(());
            }
            if !visited.insert(record.id) {
                return Ok(());
            }
            for field in &record.fields {
                if field.ty.mentions_arena() {
                    return Err(Diagnostic::error(
                        "E2018",
                        field.span,
                        "a region owner cannot be stored in a field; its brand would escape the binding scope",
                    ));
                }
                validate_ty_once(&field.ty, types, field.span, visited)?;
            }
            Ok(())
        }
        Ty::Resource(name, caps) => {
            match types.get(name) {
                Some(DeclKind::Class) => {}
                Some(DeclKind::Struct | DeclKind::Union) => {
                    unreachable!("aliases expanded before validation")
                }
                Some(DeclKind::Linear) => {
                    return Err(Diagnostic::error(
                        "E1003",
                        span,
                        format!("'{name}' is a capability, not a value type"),
                    ))
                }
                None => {
                    return Err(Diagnostic::error(
                        "E1002",
                        span,
                        format!("unknown type '{name}'"),
                    ))
                }
            }
            for cap in caps {
                match types.get(cap) {
                    Some(DeclKind::Linear) => {}
                    Some(DeclKind::Class | DeclKind::Struct | DeclKind::Union) => {
                        return Err(Diagnostic::error(
                            "E1003",
                            span,
                            format!("'{cap}' is a type, not a capability"),
                        ))
                    }
                    None => {
                        return Err(Diagnostic::error(
                            "E1002",
                            span,
                            format!("unknown capability '{cap}'"),
                        ))
                    }
                }
            }
            Ok(())
        }
    }
}

struct Resolver<'a> {
    modules: Option<&'a crate::project::Scopes>,
    generics: &'a [GenericParam],
    functions: &'a BTreeMap<String, usize>,
    type_parameter_counts: &'a [usize],
    trusted: &'a [bool],
    types: &'a BTreeMap<String, DeclKind>,
    aliases: &'a records::Aliases,
    scopes: Vec<BTreeMap<String, usize>>,
    locals: Vec<(String, Span)>,
    calls: BTreeSet<usize>,
}

/// Give `expr` the hidden storage `local`: [`crate::hoist`] evaluates it
/// there ahead of the operand match that needs it, and `expr` then reads it.
fn reserve(expr: &mut Expr, local: usize) {
    let span = expr.span;
    let value = std::mem::replace(
        expr,
        Expr {
            checked_ty: None,
            kind: ExprKind::Unit,
            span,
        },
    );
    expr.kind = ExprKind::Hoisted {
        local,
        value: Box::new(value),
    };
}

impl Resolver<'_> {
    fn find(&self, name: &str) -> Option<usize> {
        self.scopes
            .iter()
            .rev()
            .find_map(|scope| scope.get(name).copied())
    }
    fn bind(&mut self, name: &str, span: Span) -> usize {
        let local = self.locals.len();
        self.locals.push((name.to_owned(), span));
        self.scopes
            .last_mut()
            .unwrap()
            .insert(name.to_owned(), local);
        local
    }
    fn prepare_ty(&self, ty: &mut Ty, span: Span) -> Result<(), Diagnostic> {
        if let Some(modules) = self.modules {
            modules.ty(ty, self.generics, span)?;
        }
        records::expand(ty, self.aliases, span)?;
        validate_ty(ty, self.types, span)
    }

    fn expr(&mut self, expr: &mut Expr) -> Result<(), Diagnostic> {
        let mut result = None;
        match &mut expr.kind {
            ExprKind::Construct {
                name,
                types,
                fields,
            } => {
                for ty in types.iter_mut() {
                    self.prepare_ty(ty, expr.span)?;
                }
                if let Some(modules) = self.modules {
                    modules.constructor(name, self.generics, expr.span)?;
                }
                let record = records::construct(name, types, self.aliases, expr.span)?;
                self.operands(fields.iter_mut().map(|(_, value)| value).collect())?;
                expr.kind = ExprKind::Record {
                    record,
                    fields: std::mem::take(fields),
                };
            }
            ExprKind::Field { value, .. }
            | ExprKind::Borrow(value)
            | ExprKind::BorrowMut(value)
            | ExprKind::Deref(value) => self.expr(value)?,
            ExprKind::Record { .. } => unreachable!("record constructor already resolved"),
            ExprKind::Boolean(_) | ExprKind::ByteString(_) | ExprKind::Integer { .. } => {}
            ExprKind::Unary { value, .. } => self.expr(value)?,
            ExprKind::Binary { op, left, right } if op.logical() => {
                self.expr(left)?;
                // A match in the right operand runs only on the edge that
                // evaluates it, so the whole operation gets hidden result
                // storage, bound before the operand's own (§2.6.1, ME25).
                if crate::hoist::contains_match(right) {
                    result = Some(self.bind(&format!("$s{}", self.locals.len()), expr.span));
                }
                self.expr(right)?;
            }
            ExprKind::Binary { left, right, .. } => {
                self.operands(vec![left.as_mut(), right.as_mut()])?
            }
            ExprKind::Name(name) => {
                let local = self.find(name).ok_or_else(|| {
                    Diagnostic::error("E1002", expr.span, format!("unknown local '{name}'"))
                })?;
                expr.kind = ExprKind::Read { local, copy: None };
            }
            ExprKind::CallName {
                name,
                types,
                args,
                in_unsafe,
            } => {
                for ty in types.iter_mut() {
                    self.prepare_ty(ty, expr.span)?;
                }
                if self.find(name).is_some() {
                    return Err(Diagnostic::error(
                        "E2001",
                        expr.span,
                        format!("local '{name}' is not callable"),
                    ));
                }
                if let Some(modules) = self.modules {
                    modules.function(name, expr.span)?;
                }
                if let Some(op) =
                    crate::alloc::Op::by_name(name).filter(|_| !self.functions.contains_key(name))
                {
                    if !types.is_empty() || args.len() != op.arity() {
                        return Err(Diagnostic::error(
                            "E2012",
                            expr.span,
                            format!("invalid type or value argument count for {name}"),
                        ));
                    }
                    self.operands(args.iter_mut().collect())?;
                    expr.kind = ExprKind::Alloc {
                        op,
                        args: std::mem::take(args),
                    };
                    return Ok(());
                }
                if let Some(op) =
                    crate::vector::Op::by_name(name).filter(|_| !self.functions.contains_key(name))
                {
                    // `vec_new` / `vec_new_in` take their element type
                    // explicitly or from the expected type (§2.7); the other
                    // operations infer it from their operands.
                    let max_types = usize::from(matches!(
                        op,
                        crate::vector::Op::New | crate::vector::Op::NewIn
                    ));
                    if types.len() > max_types || args.len() != op.arity() {
                        return Err(Diagnostic::error(
                            "E2012",
                            expr.span,
                            format!("invalid type or value argument count for {name}"),
                        ));
                    }
                    self.operands(args.iter_mut().collect())?;
                    expr.kind = ExprKind::Vector {
                        op,
                        element: types.pop().map(Box::new),
                        args: std::mem::take(args),
                    };
                    return Ok(());
                }
                if name == "heap_reserve" && !self.functions.contains_key(name) {
                    if types.len() != 1 || !args.is_empty() {
                        return Err(Diagnostic::error("E2012", expr.span,
                            "heap_reserve requires one explicit element type and no value arguments"));
                    }
                    let item = types.pop().unwrap().widened();
                    crate::heap::validate_item(&item, expr.span)?;
                    expr.kind = ExprKind::HeapReserve(item);
                    return Ok(());
                }
                if matches!(name.as_str(), "heap_init" | "owned_into_inner")
                    && !self.functions.contains_key(name)
                {
                    let initialize = name == "heap_init";
                    let arity = if initialize { 2 } else { 1 };
                    if !types.is_empty() || args.len() != arity {
                        return Err(Diagnostic::error("E2012", expr.span,
                            format!("{name} expects {arity} value arguments and infers the element type")));
                    }
                    self.operands(args.iter_mut().collect())?;
                    let mut args = std::mem::take(args).into_iter();
                    let owner = Box::new(args.next().unwrap());
                    expr.kind = if initialize {
                        ExprKind::HeapInit {
                            slot: owner,
                            value: Box::new(args.next().unwrap()),
                        }
                    } else {
                        ExprKind::HeapTake(owner)
                    };
                    return Ok(());
                }
                if matches!(name.as_str(), "owned_borrow" | "owned_borrow_mut")
                    && !self.functions.contains_key(name)
                {
                    if !types.is_empty() || args.len() != 1 {
                        return Err(Diagnostic::error(
                            "E2012",
                            expr.span,
                            format!("{name} expects one reference and infers the element type"),
                        ));
                    }
                    let mut owner = Box::new(args.pop().unwrap());
                    self.expr(&mut owner)?;
                    expr.kind = ExprKind::HeapBorrow {
                        owner,
                        mutable: name == "owned_borrow_mut",
                    };
                    return Ok(());
                }
                if name == "replace" && !self.functions.contains_key(name) {
                    if !types.is_empty() {
                        return Err(Diagnostic::unsupported(expr.span, "explicit type arguments on the temporary replace intrinsic require its later library definition"));
                    }
                    if args.len() != 2 {
                        return Err(Diagnostic::error(
                            "E2001",
                            expr.span,
                            "replace expects an exclusive reference and a replacement value",
                        ));
                    }
                    self.operands(args.iter_mut().collect())?;
                    let mut args = std::mem::take(args);
                    let value = Box::new(args.pop().unwrap());
                    let target = Box::new(args.pop().unwrap());
                    expr.kind = ExprKind::Replace { target, value };
                    return Ok(());
                }
                let function = *self.functions.get(name).ok_or_else(|| {
                    Diagnostic::error("E1002", expr.span, format!("unknown function '{name}'"))
                })?;
                if self.trusted[function] && !*in_unsafe {
                    return Err(Diagnostic::error(
                        "E1014",
                        expr.span,
                        format!(
                            "calling capability primitive '{}' requires an unsafe block",
                            crate::c11::display_name(name)
                        ),
                    ));
                }
                if !types.is_empty() && types.len() != self.type_parameter_counts[function] {
                    return Err(Diagnostic::error(
                        "E2012",
                        expr.span,
                        "explicit type arguments must match the function's type parameter count",
                    ));
                }
                self.operands(args.iter_mut().collect())?;
                self.calls.insert(function);
                expr.kind = ExprKind::Call {
                    function,
                    types: std::mem::take(types),
                    args: std::mem::take(args),
                };
            }
            ExprKind::Some(value) => self.expr(value)?,
            ExprKind::MatchValue(value) => {
                self.stmt(&mut value.declare)?;
                self.stmt(&mut value.statement)?;
            }
            ExprKind::Unit | ExprKind::None => {}
            ExprKind::Read { .. }
            | ExprKind::Replace { .. }
            | ExprKind::Vector { .. }
            | ExprKind::Alloc { .. }
            | ExprKind::HeapReserve(_)
            | ExprKind::HeapInit { .. }
            | ExprKind::HeapTake(_)
            | ExprKind::HeapBorrow { .. }
            | ExprKind::ReadPlace { .. }
            | ExprKind::Call { .. }
            | ExprKind::BorrowPlace { .. }
            | ExprKind::ReadRef { .. }
            | ExprKind::Hoisted { .. } => {
                unreachable!()
            }
        }
        if let Some(local) = result {
            reserve(expr, local);
        }
        Ok(())
    }
    /// Operands evaluated left to right (§4.1), for calls, builtins,
    /// constructors and operators alike. Each operand evaluated before a
    /// later operand match gets hidden storage, bound right after it so
    /// local numbers keep creation order; `hoist` evaluates it there. A
    /// borrow operand thus stays live while the match runs (D019).
    fn operands(&mut self, operands: Vec<&mut Expr>) -> Result<(), Diagnostic> {
        let last = operands
            .iter()
            .rposition(|operand| crate::hoist::contains_match(operand));
        for (index, operand) in operands.into_iter().enumerate() {
            self.expr(operand)?;
            if last.is_none_or(|last| index >= last) || crate::hoist::stable(operand) {
                continue;
            }
            let local = self.bind(&format!("$t{}", self.locals.len()), operand.span);
            reserve(operand, local);
        }
        Ok(())
    }
    fn block(&mut self, body: &mut Block) -> Result<(), Diagnostic> {
        self.scopes.push(BTreeMap::new());
        for stmt in body {
            self.stmt(stmt)?;
        }
        self.scopes.pop();
        Ok(())
    }
    fn stmt(&mut self, stmt: &mut Stmt) -> Result<(), Diagnostic> {
        {
            match &mut stmt.kind {
                StmtKind::Let {
                    name,
                    local,
                    annotation,
                    value,
                    ..
                } => {
                    if let Some(ty) = annotation {
                        self.prepare_ty(ty, stmt.span)?;
                    }
                    self.expr(value)?;
                    if name != "_" {
                        *local = self.bind(name, stmt.span);
                    }
                }
                StmtKind::Eval(value) | StmtKind::Return(value) => self.expr(value)?,
                StmtKind::AssignName { name, value } => {
                    let local = self.find(name).ok_or_else(|| {
                        Diagnostic::error("E1002", stmt.span, format!("unknown local '{name}'"))
                    })?;
                    self.expr(value)?;
                    stmt.kind = StmtKind::Assign {
                        local,
                        value: value.clone(),
                    };
                }
                StmtKind::AssignPlace { target, value } => {
                    self.expr(target)?;
                    self.expr(value)?;
                }
                StmtKind::Assign { .. } | StmtKind::Store { .. } => {
                    unreachable!("unresolved assignment")
                }
                StmtKind::If {
                    condition,
                    then_body,
                    else_body,
                } => {
                    self.expr(condition)?;
                    self.block(then_body)?;
                    self.block(else_body)?;
                }
                StmtKind::While { condition, body } => {
                    // A match in the condition runs on every round: the loop
                    // then tests a hidden flag, bound before the condition's
                    // own storage.
                    let flag = crate::hoist::contains_match(condition)
                        .then(|| self.bind(&format!("$w{}", self.locals.len()), stmt.span));
                    self.expr(condition)?;
                    if let Some(local) = flag {
                        reserve(condition, local);
                    }
                    self.block(body)?;
                }
                StmtKind::WhileLet { value, arm } => {
                    // Like a loop condition, a value with a match runs on
                    // every round under a hidden flag.
                    let flag = crate::hoist::contains_match(value)
                        .then(|| self.bind(&format!("$w{}", self.locals.len()), stmt.span));
                    self.expr(value)?;
                    if let Some(local) = flag {
                        reserve(value, local);
                    }
                    self.scopes.push(BTreeMap::new());
                    if let Some((name, local)) = arm.pattern.named_binding() {
                        *local = self.bind(name, arm.span);
                    }
                    self.block(&mut arm.body)?;
                    self.scopes.pop();
                }

                StmtKind::Block(body) => self.block(body)?,
                StmtKind::Declare {
                    name,
                    local,
                    annotation,
                    target,
                    ..
                } => {
                    if let Some(ty) = annotation {
                        self.prepare_ty(ty, stmt.span)?;
                    }
                    if let Some(target) = target {
                        self.expr(target)?;
                    }
                    *local = self.bind(name, stmt.span);
                }
                StmtKind::Match {
                    value,
                    arms,
                    result,
                } => {
                    if let Some(result) = result {
                        result.local = self.find(&result.name).expect("declared match result");
                    }
                    self.expr(value)?;
                    for arm in arms {
                        self.scopes.push(BTreeMap::new());
                        if let Some((name, local)) = arm.pattern.named_binding() {
                            *local = self.bind(name, arm.span);
                        }
                        self.block(&mut arm.body)?;
                        self.scopes.pop();
                    }
                }
            }
        }
        Ok(())
    }
}

fn visit(
    node: usize,
    graph: &[BTreeSet<usize>],
    functions: &[Function],
    colors: &mut [u8],
    depth: usize,
    heights: &mut [usize],
) -> Result<usize, Diagnostic> {
    if colors[node] == 1 {
        return Err(Diagnostic::unsupported(
            functions[node].span,
            "recursive function calls are not implemented in M0",
        ));
    }
    if depth > 128 {
        return Err(Diagnostic::unsupported(
            functions[node].span,
            "M0 call graph depth limit exceeded",
        ));
    }
    if colors[node] == 2 {
        return Ok(heights[node]);
    }
    colors[node] = 1;
    let mut height = 0;
    for next in &graph[node] {
        height = height.max(1 + visit(*next, graph, functions, colors, depth + 1, heights)?);
    }
    if height > 128 {
        return Err(Diagnostic::unsupported(
            functions[node].span,
            "M0 call graph depth limit exceeded",
        ));
    }
    heights[node] = height;
    colors[node] = 2;
    Ok(height)
}

/// Built-in call names that an unqualified call resolves to when no
/// function of that name is declared. Item imports may not rebind them.
pub(crate) fn builtin_call(name: &str) -> bool {
    crate::alloc::Op::by_name(name).is_some()
        || crate::vector::Op::by_name(name).is_some()
        || matches!(
            name,
            "heap_reserve"
                | "heap_init"
                | "owned_into_inner"
                | "owned_borrow"
                | "owned_borrow_mut"
                | "replace"
        )
}

/// Type names an item import may not bind (§2.9.1): every reserved
/// primitive name, the specified built-in constructors, and Stage 0's
/// internal `HeapSlot`.
pub(crate) fn reserved_import_type(name: &str) -> bool {
    validate_type_name(name, Span::default()).is_err()
        || matches!(
            name,
            "void" | "Vec" | "Slice" | "SliceMut" | "Owned" | "Ptr" | "Arena" | "SlotMem" | "Cont"
        )
}

pub(crate) fn validate_type_name(name: &str, span: Span) -> Result<(), Diagnostic> {
    if [
        "bool", "char", "str", "u8", "u16", "u32", "u64", "u128", "usize", "i8", "i16", "i32",
        "i64", "i128", "isize", "f32", "f64", "HeapSlot",
    ]
    .contains(&name)
    {
        return Err(Diagnostic::error(
            "E1001",
            span,
            format!("'{name}' is a reserved built-in type"),
        ));
    }
    Ok(())
}

pub fn resolve(program: &mut Program) -> Result<(), Diagnostic> {
    resolve_with_scopes(program, None)
}

pub(crate) fn resolve_with_scopes(
    program: &mut Program,
    modules: Option<&crate::project::Scopes>,
) -> Result<(), Diagnostic> {
    resolve_inner(program, modules, true)
}

/// Export the bounded source-call syntax without pre-validating its owned
/// capability partition. The independent Coq checker must see invalid ones.
pub(crate) fn resolve_call_syntax(program: &mut Program) -> Result<(), Diagnostic> {
    resolve_inner(program, None, false)
}

fn resolve_inner(
    program: &mut Program,
    modules: Option<&crate::project::Scopes>,
    check_ownership: bool,
) -> Result<(), Diagnostic> {
    let mut types = BTreeMap::new();
    for decl in &program.types {
        validate_type_name(&decl.name, decl.span)?;
        if types.insert(decl.name.clone(), decl.kind).is_some() {
            return Err(Diagnostic::error(
                "E1001",
                decl.span,
                format!("duplicate type-level name '{}'", decl.name),
            ));
        }
    }
    let aliases = records::aliases(program)?;
    for record in aliases.values() {
        validate_ty(&Ty::Record(record.clone()), &types, Span::default())?;
    }
    crate::destruction::bind_receivers(program)?;
    for function in &mut program.functions {
        let mut local_aliases = aliases.clone();
        crate::generics::validate_parameters(&function.generics)?;
        for p in &function.generics {
            local_aliases.insert(p.name.clone(), crate::generics::parameter(p));
        }
        records::expand(&mut function.result, &local_aliases, function.span)?;
        for param in &mut function.params {
            records::expand(&mut param.ty, &local_aliases, param.span)?;
        }
    }
    crate::destruction::validate_definitions(program)?;
    let mut functions = BTreeMap::new();
    for (id, function) in program.functions.iter().enumerate() {
        if functions.insert(function.name.clone(), id).is_some() {
            return Err(Diagnostic::error(
                "E1001",
                function.span,
                format!("duplicate function '{}'", function.name),
            ));
        }
        validate_ty(&function.result, &types, function.span)?;
        let mut params = BTreeSet::new();
        for param in &function.params {
            // The compiler binds a destructor receiver even for a zero-size
            // class. This checks its body without granting source code a
            // zero-storage address; cleanup execution is still gated.
            if let Ty::MutRef(inner) = &param.ty {
                if function.destructor.is_some() && !inner.has_storage() {
                    validate_ty(inner, &types, param.span)?;
                } else {
                    validate_ty(&param.ty, &types, param.span)?;
                }
            } else {
                validate_ty(&param.ty, &types, param.span)?;
            }
            if param.ty.contains_reference()
                && (!matches!(
                    param.ty,
                    Ty::SharedRef(_) | Ty::MutRef(_) | Ty::Slice(_) | Ty::SliceMut(_)
                ) || function.body.is_none())
            {
                return Err(Diagnostic::unsupported(
                    param.span,
                    "only direct reference parameters of source functions are supported",
                ));
            }
            if !params.insert(&param.name) {
                return Err(Diagnostic::error(
                    "E1001",
                    param.span,
                    format!("duplicate parameter '{}'", param.name),
                ));
            }
        }
    }
    let mut graph = Vec::new();
    let type_parameter_counts: Vec<_> =
        program.functions.iter().map(|f| f.generics.len()).collect();
    let trusted: Vec<_> = program.functions.iter().map(|f| f.trusted).collect();
    for function in program.functions.iter_mut() {
        let mut local_aliases = aliases.clone();
        for p in &function.generics {
            local_aliases.insert(p.name.clone(), crate::generics::parameter(p));
        }
        let mut resolver = Resolver {
            modules,
            generics: &function.generics,
            functions: &functions,
            type_parameter_counts: &type_parameter_counts,
            trusted: &trusted,
            types: &types,
            aliases: &local_aliases,
            scopes: vec![BTreeMap::new()],
            locals: Vec::new(),
            calls: BTreeSet::new(),
        };
        for param in &mut function.params {
            param.local = resolver.bind(&param.name, param.span);
        }
        if let Some(body) = &mut function.body {
            resolver.block(body)?;
        }
        function.locals = resolver.locals;
        graph.push(resolver.calls);
    }
    for function in &mut program.functions {
        crate::borrow::resolve(function, &program.module_lines)?;
        crate::writes::resolve(function, &program.module_lines)?;
        if check_ownership {
            crate::ownership::resolve(function, &program.module_lines)?;
        }
    }
    let mut colors = vec![0; program.functions.len()];
    let mut heights = vec![0; program.functions.len()];
    for node in 0..colors.len() {
        visit(
            node,
            &graph,
            &program.functions,
            &mut colors,
            0,
            &mut heights,
        )?;
    }
    Ok(())
}
