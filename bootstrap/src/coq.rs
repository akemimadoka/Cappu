//! Bounded, unverified projection to the existing P1 ownership calculus.
//! This module never asks the bootstrap ownership checker for its verdict.

use crate::{
    resolve,
    runtime::{validate_bindings, HostOp},
    syntax::*,
    Diagnostic,
};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;
use std::rc::Rc;

fn outside(span: Span, reason: impl AsRef<str>) -> Diagnostic {
    Diagnostic::unsupported(
        span,
        format!("outside the Coq P1 projection profile: {}", reason.as_ref()),
    )
}

fn coq_ty(ty: &Ty) -> String {
    match ty {
        Ty::Apply(_, _) | Ty::BrandArg(_) => unreachable!("unexpanded type application"),
        Ty::Unit => "UnitT".to_owned(),
        Ty::Arena(_)
        | Ty::ArenaHandle(_)
        | Ty::Vector(..)
        | Ty::HeapSlot(_)
        | Ty::Owned(_)
        | Ty::GlobalAlloc
        | Ty::Block
        | Ty::Bool
        | Ty::Int(_)
        | Ty::Record(_)
        | Ty::SharedRef(_)
        | Ty::MutRef(_)
        | Ty::Slice(_)
        | Ty::SliceMut(_) => {
            unreachable!("profile excludes scalar/record types")
        }
        Ty::Resource(_, _) => "Live".to_owned(),
        Ty::Option(inner, _) => format!("(Optional {})", coq_ty(inner)),
    }
}

/// Infers ordinary types, including reads after a move. No ownership, drop,
/// branch-ownership join, or input-consumption verdict is computed here.
struct Shapes<'a> {
    program: &'a Program,
    locals: Vec<Option<Ty>>,
    result: &'a Ty,
}

impl Shapes<'_> {
    fn expr(&self, expr: &Expr, hint: Option<&Ty>) -> Result<Ty, Diagnostic> {
        let ty = match &expr.kind {
            ExprKind::Vector { .. }
            | ExprKind::Alloc { .. }
            | ExprKind::HeapReserve(_)
            | ExprKind::HeapInit { .. }
            | ExprKind::HeapTake(_)
            | ExprKind::HeapBorrow { .. } => {
                return Err(outside(
                    expr.span,
                    "heap operations are outside this projection",
                ))
            }
            ExprKind::Replace { .. }
            | ExprKind::Borrow(_)
            | ExprKind::BorrowMut(_)
            | ExprKind::Deref(_)
            | ExprKind::BorrowPlace { .. }
            | ExprKind::ReadRef { .. }
            | ExprKind::Construct { .. }
            | ExprKind::Record { .. }
            | ExprKind::Field { .. }
            | ExprKind::ReadPlace { .. } => {
                return Err(outside(expr.span, "records are outside this projection"))
            }
            ExprKind::Boolean(_)
            | ExprKind::ByteString(_)
            | ExprKind::Integer { .. }
            | ExprKind::Unary { .. }
            | ExprKind::Binary { .. } => {
                return Err(outside(
                    expr.span,
                    "M1 scalar expressions are outside this projection",
                ))
            }
            ExprKind::Unit => Ty::Unit,
            ExprKind::Read { local, .. } => self.locals[*local]
                .clone()
                .ok_or_else(|| outside(expr.span, "local has no ordinary type on this path"))?,
            ExprKind::None => match hint {
                Some(Ty::Option(inner, _)) => Ty::Option(inner.clone(), Cases::NONE),
                _ => return Err(outside(expr.span, "None requires a type context")),
            },
            ExprKind::Some(inner) => {
                let inner_hint = match hint {
                    Some(Ty::Option(inner, _)) => Some(inner.as_ref()),
                    _ => None,
                };
                Ty::Option(Box::new(self.expr(inner, inner_hint)?), Cases::SOME)
            }
            ExprKind::Call { function, args, .. } => {
                let signature = &self.program.functions[*function];
                if signature.body.is_some() && signature.result != Ty::Unit {
                    return Err(outside(expr.span, "source calls must return void; inlining value results would expose private body facts instead of a modular signature"));
                }
                if args.len() != signature.params.len() {
                    return Err(outside(expr.span, "call arity must be type-consistent"));
                }
                for (arg, param) in args.iter().zip(&signature.params) {
                    self.expr(arg, Some(&param.ty))?;
                }
                signature.result.clone()
            }
            ExprKind::Name(_)
            | ExprKind::CallName { .. }
            | ExprKind::MatchValue(_)
            | ExprKind::Hoisted { .. } => unreachable!(),
        };
        if crate::heap::owns_heap(&ty) {
            return Err(outside(
                expr.span,
                "heap storage is outside this projection",
            ));
        }
        if let Some(hint) = hint {
            if !ty.fits(hint) {
                return Err(outside(
                    expr.span,
                    format!("ordinary type mismatch: expected {hint}, found {ty}"),
                ));
            }
        }
        Ok(ty)
    }
    fn block(&mut self, body: &Block) -> Result<bool, Diagnostic> {
        let mut normal = true;
        for stmt in body {
            let statement_normal = match &stmt.kind {
                StmtKind::AssignName { .. }
                | StmtKind::AssignPlace { .. }
                | StmtKind::Store { .. }
                | StmtKind::Assign { .. }
                | StmtKind::If { .. }
                | StmtKind::While { .. }
                | StmtKind::WhileLet { .. } => {
                    return Err(outside(
                        stmt.span,
                        "M1 control flow is outside this projection",
                    ))
                }
                StmtKind::Declare { .. } => {
                    return Err(outside(
                        stmt.span,
                        "value-producing match is outside this projection",
                    ))
                }
                StmtKind::Let {
                    name,
                    local,
                    annotation,
                    value,
                    mutable,
                } => {
                    if *mutable {
                        return Err(outside(
                            stmt.span,
                            "mutable locals are outside this projection",
                        ));
                    }
                    let ty = self.expr(value, annotation.as_ref())?;
                    if name != "_" {
                        self.locals[*local] = Some(ty);
                    }
                    true
                }
                StmtKind::Eval(value) => {
                    self.expr(value, None)?;
                    true
                }
                StmtKind::Return(value) => {
                    self.expr(value, Some(self.result))?;
                    false
                }
                StmtKind::Block(body) => self.block(body)?,
                StmtKind::Match { value, arms, .. } => {
                    let Ty::Option(inner, cases) = self.expr(value, None)? else {
                        return Err(outside(stmt.span, "match must inspect Option"));
                    };
                    let mut remaining = cases.0;
                    let mut any_normal = false;
                    for arm in arms {
                        let mask = arm.pattern.option_case().ok_or_else(|| {
                            outside(
                                arm.span,
                                "named match cases are not in the Option projection",
                            )
                        })?;
                        let selected = remaining & mask;
                        remaining &= !selected;
                        if let Some(local) = arm.pattern.local() {
                            self.locals[local] = Some(*inner.clone());
                        }
                        // Ordinary type membership includes unreachable arms
                        // and suffixes. Ownership rejection is still left to Coq.
                        let arm_normal = self.block(&arm.body)?;
                        if selected != 0 {
                            any_normal |= arm_normal;
                        }
                    }
                    any_normal || remaining != 0
                }
            };
            normal &= statement_normal;
        }
        Ok(normal)
    }
}

#[derive(Clone)]
struct Slot {
    key: Option<usize>,
    ty: Ty,
}

#[derive(Clone)]
struct Frame {
    function: usize,
    keys: Vec<usize>,
    continuation: Option<Rc<Vec<Task>>>,
}

#[derive(Clone, Copy)]
struct BranchView<'a> {
    inner: &'a Ty,
    cases: Cases,
    arms: &'a [Arm],
    frame: &'a Rc<Frame>,
    span: Span,
}

#[derive(Clone)]
enum Task {
    Statement(Stmt, Rc<Frame>),
    Eval(Expr, Rc<Frame>),
    Mark(usize),
    Drop,
    Wrap,
    Call(usize, Vec<usize>),
    Scope(Vec<usize>),
    Finish(Rc<Frame>),
    Dispatch(Vec<Arm>, Rc<Frame>, Span),
}

#[derive(Clone)]
enum Op {
    PushUnit,
    PushNone,
    Wrap,
    Issue,
    Move(usize),
    CopyTop,
    DropTop,
    Discharge,
}

impl std::fmt::Display for Op {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Move(slot) => write!(f, "(Move {slot})"),
            Self::PushUnit => write!(f, "PushUnit"),
            Self::PushNone => write!(f, "PushNone"),
            Self::Wrap => write!(f, "Wrap"),
            Self::Issue => write!(f, "Issue"),
            Self::CopyTop => write!(f, "CopyTop"),
            Self::DropTop => write!(f, "DropTop"),
            Self::Discharge => write!(f, "Discharge"),
        }
    }
}

enum End {
    Return,
    Branch(Box<Code>, Box<Code>),
}
struct Code {
    ops: Vec<Op>,
    end: End,
}

impl Code {
    fn instruction_count(&self) -> usize {
        self.ops.len()
            + match &self.end {
                End::Return => 1,
                End::Branch(some, none) => 1 + some.instruction_count() + none.instruction_count(),
            }
    }
    fn render(&self, out: &mut String) {
        for op in &self.ops {
            write!(out, "(Then {op} ").unwrap();
        }
        match &self.end {
            End::Return => out.push_str("Return"),
            End::Branch(some, none) => {
                out.push_str("(Branch ");
                some.render(out);
                out.push(' ');
                none.render(out);
                out.push(')');
            }
        }
        for _ in &self.ops {
            out.push(')');
        }
    }
}

struct Lower<'a> {
    program: &'a Program,
    bindings: &'a BTreeMap<String, HostOp>,
    shapes: &'a [Vec<Option<Ty>>],
    next_key: usize,
    budget: usize,
}

impl Lower<'_> {
    fn key(&mut self) -> usize {
        let key = self.next_key;
        self.next_key += 1;
        key
    }
    fn frame(&mut self, function: usize, continuation: Option<Rc<Vec<Task>>>) -> Rc<Frame> {
        let keys = (0..self.program.functions[function].locals.len())
            .map(|_| self.key())
            .collect();
        Rc::new(Frame {
            function,
            keys,
            continuation,
        })
    }
    fn body_tasks(&self, frame: &Rc<Frame>) -> Vec<Task> {
        let function = &self.program.functions[frame.function];
        let mut tasks = vec![
            Task::Finish(frame.clone()),
            Task::Eval(
                Expr {
                    checked_ty: None,
                    kind: ExprKind::Unit,
                    span: function.span,
                },
                frame.clone(),
            ),
        ];
        tasks.extend(
            function
                .body
                .as_ref()
                .unwrap()
                .iter()
                .rev()
                .cloned()
                .map(|s| Task::Statement(s, frame.clone())),
        );
        tasks
    }
    fn scope_keys(body: &Block, frame: &Frame) -> Vec<usize> {
        body.iter()
            .filter_map(|s| match &s.kind {
                StmtKind::Let { name, local, .. } if name != "_" => Some(frame.keys[*local]),
                _ => None,
            })
            .collect()
    }
    fn cleanup(keys: &[usize], stack: &mut Vec<Slot>, ops: &mut Vec<Op>) {
        for key in keys {
            if let Some(at) = stack.iter().position(|slot| slot.key == Some(*key)) {
                ops.push(Op::Move(at));
                ops.push(Op::DropTop);
                stack.remove(at);
            }
        }
    }
    fn invalid(mut ops: Vec<Op>, stack: &[Slot]) -> Code {
        // Deliberately out of bounds. Unlike Trap, this cannot be accepted by
        // the Coq checker and preserves an invalid read as a rejected path.
        ops.push(Op::Move(stack.len()));
        Code {
            ops,
            end: End::Return,
        }
    }
    fn branch(
        &mut self,
        some: bool,
        view: BranchView<'_>,
        mut stack: Vec<Slot>,
        mut tasks: Vec<Task>,
        depth: usize,
    ) -> Result<Code, Diagnostic> {
        let BranchView {
            inner,
            cases,
            arms,
            frame,
            span,
        } = view;
        if (some && !cases.some()) || (!some && !cases.none()) {
            return Ok(Self::invalid(Vec::new(), &stack));
        }
        let arm = arms.iter().find(|arm| arm.pattern.matches_option(some));
        let Some(arm) = arm else {
            return Ok(Self::invalid(Vec::new(), &stack));
        };
        let mut keys = Self::scope_keys(&arm.body, frame);
        if some {
            let key = arm.pattern.local().map(|local| {
                let key = frame.keys[local];
                keys.push(key);
                key
            });
            stack.insert(
                0,
                Slot {
                    key,
                    ty: inner.clone(),
                },
            );
        }
        tasks.push(Task::Scope(keys));
        tasks.extend(
            arm.body
                .iter()
                .rev()
                .cloned()
                .map(|s| Task::Statement(s, frame.clone())),
        );
        if some && arm.pattern.local().is_none() {
            tasks.push(Task::Drop);
        }
        self.lower(stack, tasks, depth + 1, span)
    }
    fn lower(
        &mut self,
        mut stack: Vec<Slot>,
        mut tasks: Vec<Task>,
        depth: usize,
        span: Span,
    ) -> Result<Code, Diagnostic> {
        if depth > 128 {
            return Err(outside(span, "branch depth exceeds 128"));
        }
        let mut ops = Vec::new();
        while let Some(task) = tasks.pop() {
            if self.budget == 0 {
                return Err(outside(span, "projection expansion exceeds 16384 tasks"));
            }
            self.budget -= 1;
            match task {
                Task::Statement(stmt, frame) => match stmt.kind {
                    StmtKind::AssignName { .. }
                    | StmtKind::AssignPlace { .. }
                    | StmtKind::Store { .. }
                    | StmtKind::Assign { .. }
                    | StmtKind::If { .. }
                    | StmtKind::While { .. }
                    | StmtKind::WhileLet { .. } => {
                        return Err(outside(
                            stmt.span,
                            "M1 control flow is outside this projection",
                        ))
                    }
                    StmtKind::Declare { .. } => {
                        return Err(outside(
                            stmt.span,
                            "value-producing match is outside this projection",
                        ))
                    }
                    StmtKind::Let {
                        name, local, value, ..
                    } => {
                        if name == "_" {
                            tasks.push(Task::Drop);
                        } else {
                            tasks.push(Task::Mark(frame.keys[local]));
                        }
                        tasks.push(Task::Eval(value, frame));
                    }
                    StmtKind::Eval(value) => {
                        tasks.push(Task::Drop);
                        tasks.push(Task::Eval(value, frame));
                    }
                    StmtKind::Return(value) => {
                        tasks = vec![Task::Finish(frame.clone()), Task::Eval(value, frame)];
                    }
                    StmtKind::Block(body) => {
                        tasks.push(Task::Scope(Self::scope_keys(&body, &frame)));
                        tasks.extend(
                            body.into_iter()
                                .rev()
                                .map(|s| Task::Statement(s, frame.clone())),
                        );
                    }
                    StmtKind::Match { value, arms, .. } => {
                        tasks.push(Task::Dispatch(arms, frame.clone(), stmt.span));
                        tasks.push(Task::Eval(value, frame));
                    }
                },
                Task::Eval(expr, frame) => match expr.kind {
                    ExprKind::Vector { .. }
                    | ExprKind::Alloc { .. }
                    | ExprKind::HeapReserve(_)
                    | ExprKind::HeapInit { .. }
                    | ExprKind::HeapTake(_)
                    | ExprKind::HeapBorrow { .. } => {
                        return Err(outside(
                            expr.span,
                            "heap operations are outside this projection",
                        ))
                    }
                    ExprKind::Replace { .. }
                    | ExprKind::Borrow(_)
                    | ExprKind::BorrowMut(_)
                    | ExprKind::Deref(_)
                    | ExprKind::BorrowPlace { .. }
                    | ExprKind::ReadRef { .. }
                    | ExprKind::Construct { .. }
                    | ExprKind::Record { .. }
                    | ExprKind::Field { .. }
                    | ExprKind::ReadPlace { .. } => {
                        return Err(outside(expr.span, "records are outside this projection"))
                    }
                    ExprKind::Boolean(_)
                    | ExprKind::ByteString(_)
                    | ExprKind::Integer { .. }
                    | ExprKind::Unary { .. }
                    | ExprKind::Binary { .. } => {
                        return Err(outside(
                            expr.span,
                            "M1 scalar expressions are outside this projection",
                        ))
                    }
                    ExprKind::Unit => {
                        ops.push(Op::PushUnit);
                        stack.insert(
                            0,
                            Slot {
                                key: None,
                                ty: Ty::Unit,
                            },
                        );
                    }
                    ExprKind::None => {
                        ops.push(Op::PushNone);
                        // Payload schema is immaterial to Absent; ordinary
                        // type consistency was checked before projection.
                        stack.insert(
                            0,
                            Slot {
                                key: None,
                                ty: Ty::Option(Box::new(Ty::Unit), Cases::NONE),
                            },
                        );
                    }
                    ExprKind::Some(inner) => {
                        tasks.push(Task::Wrap);
                        tasks.push(Task::Eval(*inner, frame));
                    }
                    ExprKind::Read { local, .. } => {
                        let Some(at) = stack
                            .iter()
                            .position(|slot| slot.key == Some(frame.keys[local]))
                        else {
                            return Ok(Self::invalid(ops, &stack));
                        };
                        let slot = stack.remove(at);
                        let copy = self.shapes[frame.function][local]
                            .as_ref()
                            .expect("reachable local has an ordinary type")
                            .copyable();
                        ops.push(Op::Move(at));
                        if copy {
                            ops.push(Op::CopyTop);
                            stack.insert(0, slot.clone());
                        }
                        stack.insert(
                            0,
                            Slot {
                                key: None,
                                ty: slot.ty,
                            },
                        );
                    }
                    ExprKind::Call { function, args, .. } => {
                        let keys: Vec<_> = args.iter().map(|_| self.key()).collect();
                        tasks.push(Task::Call(function, keys.clone()));
                        for (arg, key) in args.into_iter().zip(keys).rev() {
                            tasks.push(Task::Mark(key));
                            tasks.push(Task::Eval(arg, frame.clone()));
                        }
                    }
                    ExprKind::Name(_)
                    | ExprKind::CallName { .. }
                    | ExprKind::MatchValue(_)
                    | ExprKind::Hoisted { .. } => unreachable!(),
                },
                Task::Mark(key) => {
                    let Some(top) = stack.first_mut() else {
                        return Ok(Self::invalid(ops, &stack));
                    };
                    top.key = Some(key);
                }
                Task::Drop => {
                    if stack.is_empty() {
                        return Ok(Self::invalid(ops, &stack));
                    }
                    ops.push(Op::DropTop);
                    stack.remove(0);
                }
                Task::Wrap => {
                    let Some(top) = stack.first_mut() else {
                        return Ok(Self::invalid(ops, &stack));
                    };
                    ops.push(Op::Wrap);
                    top.ty = Ty::Option(Box::new(top.ty.clone()), Cases::SOME);
                    top.key = None;
                }
                Task::Scope(keys) => Self::cleanup(&keys, &mut stack, &mut ops),
                Task::Finish(frame) => {
                    Self::cleanup(&frame.keys, &mut stack, &mut ops);
                    if let Some(continuation) = &frame.continuation {
                        tasks = continuation.as_ref().clone();
                    } else {
                        return Ok(Code {
                            ops,
                            end: End::Return,
                        });
                    }
                }
                Task::Call(function, args) => {
                    let callee = &self.program.functions[function];
                    if callee.body.is_some() {
                        let frame = self.frame(function, Some(Rc::new(tasks)));
                        for (param, arg) in callee.params.iter().zip(args) {
                            let slot = stack
                                .iter_mut()
                                .find(|slot| slot.key == Some(arg))
                                .expect("evaluated argument exists");
                            slot.key = Some(frame.keys[param.local]);
                        }
                        tasks = self.body_tasks(&frame);
                    } else {
                        match self.bindings[&callee.name] {
                            HostOp::Issue => {
                                ops.push(Op::Issue);
                                stack.insert(
                                    0,
                                    Slot {
                                        key: None,
                                        ty: callee.result.clone(),
                                    },
                                );
                            }
                            HostOp::Consume => {
                                let at = stack
                                    .iter()
                                    .position(|slot| slot.key == Some(args[0]))
                                    .expect("evaluated argument exists");
                                ops.extend([
                                    Op::Move(at),
                                    Op::Discharge,
                                    Op::DropTop,
                                    Op::PushUnit,
                                ]);
                                stack.remove(at);
                                stack.insert(
                                    0,
                                    Slot {
                                        key: None,
                                        ty: Ty::Unit,
                                    },
                                );
                            }
                            HostOp::Observe => {
                                return Err(Diagnostic::unsupported(
                                    callee.span,
                                    "test observer is outside the Coq source profile",
                                ));
                            }
                            HostOp::Unit => {
                                ops.push(Op::PushUnit);
                                stack.insert(
                                    0,
                                    Slot {
                                        key: None,
                                        ty: Ty::Unit,
                                    },
                                );
                            }
                        }
                    }
                }
                Task::Dispatch(arms, frame, at) => {
                    let Some(top) = stack.first() else {
                        return Ok(Self::invalid(ops, &stack));
                    };
                    let Ty::Option(inner, cases) = top.ty.clone() else {
                        return Err(outside(at, "projection expected Option on the stack"));
                    };
                    stack.remove(0);
                    let view = BranchView {
                        inner: &inner,
                        cases,
                        arms: &arms,
                        frame: &frame,
                        span: at,
                    };
                    let some = self.branch(true, view, stack.clone(), tasks.clone(), depth)?;
                    let none = self.branch(false, view, stack, tasks, depth)?;
                    return Ok(Code {
                        ops,
                        end: End::Branch(Box::new(some), Box::new(none)),
                    });
                }
            }
        }
        Ok(Self::invalid(ops, &stack))
    }
}

fn resource_profile(
    ty: &Ty,
    resource: &mut Option<(String, BTreeSet<String>)>,
    span: Span,
) -> Result<(), Diagnostic> {
    match ty {
        Ty::Record(_) => return Err(outside(span, "record types are outside this projection")),
        Ty::Vector(..)
        | Ty::HeapSlot(_)
        | Ty::Owned(_)
        | Ty::GlobalAlloc
        | Ty::Block
        | Ty::Arena(_)
        | Ty::ArenaHandle(_) => {
            return Err(outside(span, "heap storage is outside this projection"))
        }
        Ty::Apply(_, _) | Ty::BrandArg(_) => unreachable!("unexpanded type application"),
        Ty::SharedRef(_) | Ty::MutRef(_) | Ty::Slice(_) | Ty::SliceMut(_) => {
            return Err(outside(span, "references are outside this projection"))
        }
        Ty::Unit => {}
        Ty::Bool | Ty::Int(_) => {
            return Err(outside(span, "M1 scalar types are outside this projection"))
        }
        Ty::Option(inner, _) => resource_profile(inner, resource, span)?,
        Ty::Resource(name, caps) => {
            if caps.len() != 1 {
                return Err(outside(
                    span,
                    "resources must carry exactly one linear capability",
                ));
            }
            let current = (name.clone(), caps.clone());
            if let Some(previous) = resource {
                if previous != &current {
                    return Err(outside(
                        span,
                        "erasing distinct resource/capability types is not supported",
                    ));
                }
            } else {
                *resource = Some(current);
            }
        }
    }
    Ok(())
}

/// Export raw, name-resolved programs, including ownership-invalid programs.
/// The generated Coq file defines independent checks for every source function.
pub fn emit_coq(source: &str, bindings: &BTreeMap<String, HostOp>) -> Result<String, Diagnostic> {
    crate::compiler_stack::run(|| emit_coq_inner(source, bindings))
}
fn emit_coq_inner(source: &str, bindings: &BTreeMap<String, HostOp>) -> Result<String, Diagnostic> {
    let mut program = parse(source)?;
    if let Some(union) = program.types.iter().find(|d| d.kind == DeclKind::Union) {
        return Err(outside(
            union.span,
            "untagged unions are outside this projection",
        ));
    }
    if let Some(declaration) = program.types.iter().find(|d| !d.generics.is_empty()) {
        return Err(outside(
            declaration.span,
            "ordinary struct type templates are outside this projection",
        ));
    }
    if let Some(function) = program.functions.iter().find(|f| !f.generics.is_empty()) {
        return Err(outside(
            function.span,
            "ordinary type parameters and specialization are outside this projection",
        ));
    }
    if let Some(function) = program
        .functions
        .iter()
        .find(|function| function.ownership.is_some())
    {
        return Err(outside(
            function.span,
            "explicit ownership summaries are outside this projection",
        ));
    }
    if let Some(function) = program.functions.iter().find(|f| f.return_case.is_some()) {
        return Err(outside(
            function.span,
            "return case postconditions are outside this projection",
        ));
    }
    resolve::resolve(&mut program)?;
    validate_bindings(&program, bindings)?;
    let mut resource = None;
    let mut all_shapes = Vec::new();
    for function in &program.functions {
        resource_profile(&function.result, &mut resource, function.span)?;
        for param in &function.params {
            if param.ty.has_linear() && param.consumed.is_empty() {
                return Err(outside(
                    param.span,
                    "preserving owned input summaries are outside this projection",
                ));
            }
            resource_profile(&param.ty, &mut resource, param.span)?;
        }
        if function.params.iter().any(|p| p.ty.has_linear()) && function.result.has_linear() {
            return Err(outside(
                function.span,
                "consuming input functions cannot also return a linear resource in this profile",
            ));
        }
        if function.body.is_none()
            && bindings[&function.name] == HostOp::Issue
            && !matches!(function.result, Ty::Option(_, _))
        {
            return Err(outside(
                function.span,
                "the P1 Issue primitive is optional, not guaranteed-success allocation",
            ));
        }
        let mut shapes = Shapes {
            program: &program,
            locals: vec![None; function.locals.len()],
            result: &function.result,
        };
        for param in &function.params {
            shapes.locals[param.local] = Some(param.ty.clone());
        }
        if let Some(body) = &function.body {
            shapes.block(body)?;
        }
        for ty in shapes.locals.iter().flatten() {
            resource_profile(ty, &mut resource, function.span)?;
        }
        all_shapes.push(shapes.locals);
    }
    let mut lower = Lower {
        program: &program,
        bindings,
        shapes: &all_shapes,
        next_key: 0,
        budget: 16384,
    };
    let mut out = String::from("(* Cappu M0 P1 projection v0. Lowering is not proven. *)\nFrom Coq Require Import List Bool.\nFrom ResourceCore Require Import BootstrapBridge.\nImport ListNotations.\n\n");
    let mut functions = Vec::new();
    for (id, function) in program.functions.iter().enumerate() {
        if function.body.is_none() {
            continue;
        }
        let frame = lower.frame(id, None);
        let stack = function
            .params
            .iter()
            .map(|p| Slot {
                key: Some(frame.keys[p.local]),
                ty: p.ty.clone(),
            })
            .collect();
        let code = lower.lower(stack, lower.body_tasks(&frame), 0, function.span)?;
        if code.instruction_count() > 2048 {
            return Err(outside(
                function.span,
                "generated function exceeds 2048 Coq instructions",
            ));
        }
        writeln!(
            out,
            "(* source function: {} *)\nDefinition cappu_code_{id} : code :=",
            function.name
        )
        .unwrap();
        code.render(&mut out);
        out.push_str(".\n");
        let context = function
            .params
            .iter()
            .map(|p| coq_ty(&p.ty))
            .collect::<Vec<_>>()
            .join("; ");
        writeln!(
            out,
            "Definition cappu_check_{id} : bool := check {} [{}] cappu_code_{id}.\n",
            coq_ty(&function.result),
            context
        )
        .unwrap();
        functions.push(format!(
            "(ProjectedFunction {} [{}] cappu_code_{id})",
            coq_ty(&function.result),
            context
        ));
    }
    writeln!(out, "Definition cappu_functions : list projected_function := [{}].\nDefinition cappu_all_checked : bool := check_bundle cappu_functions.", functions.join("; ")).unwrap();
    Ok(out)
}
