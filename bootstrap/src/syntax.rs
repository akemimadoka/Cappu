use crate::{
    scalar::{BinaryOp, IntTy, UnaryOp},
    Diagnostic,
};
use std::{
    collections::{BTreeMap, BTreeSet},
    sync::Arc,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Span {
    pub offset: usize,
    pub line: usize,
    pub column: usize,
}

impl Default for Span {
    fn default() -> Self {
        Self {
            offset: 0,
            line: 1,
            column: 1,
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Cases(pub u8);

impl Cases {
    pub const SOME: Self = Self(1);
    pub const NONE: Self = Self(2);
    pub const BOTH: Self = Self(3);
    pub fn some(self) -> bool {
        self.0 & 1 != 0
    }
    pub fn none(self) -> bool {
        self.0 & 2 != 0
    }
}

/// D056 unit 2a / §3.2: a rigid region brand. `Param` is a function's
/// `<@r>` parameter, rigid inside its body. `Fresh` is the anonymous
/// identity opened at the source site of `arena_new()` / `arena_reset(..)`;
/// it cannot be named, so values carrying it cannot leave the binding scope.
#[derive(Clone, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub enum Brand {
    Param(String),
    Fresh { line: usize, column: usize },
}

impl std::fmt::Display for Brand {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Param(name) => write!(f, "@{name}"),
            Self::Fresh { line, column } => write!(f, "@<fresh {line}:{column}>"),
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Ty {
    Unit,
    Bool,
    Int(IntTy),
    Resource(String, BTreeSet<String>),
    SharedRef(Box<Ty>),
    MutRef(Box<Ty>),
    /// `&[T]`: a shared slice descriptor borrowing a vector's elements (S2).
    Slice(Box<Ty>),
    /// `&mut [T]`: an exclusive slice descriptor (D057). Every use reborrows
    /// it, so the descriptor itself is never moved or copied.
    SliceMut(Box<Ty>),
    Record(Arc<RecordTy>),
    HeapSlot(Box<Ty>),
    Owned(Box<Ty>),
    /// `Vec<T>` uses `Global` (`None`); `Vec<T, ArenaHandle<@r>>` names the
    /// region whose lease backs its storage (D056 unit 2b).
    Vector(Box<Ty>, Option<Brand>),
    GlobalAlloc,
    Block,
    /// `Arena<@r>`: an inline region owner (D056 unit 2a).
    Arena(Brand),
    /// `ArenaHandle<@r>`: a Copy pointer to `Arena<@r>` under its lease.
    ArenaHandle(Brand),
    Option(Box<Ty>, Cases),
    Apply(String, Vec<Ty>),
    /// A parsed `@r` type argument; only `Arena<@r>` accepts it.
    BrandArg(String),
}

impl Ty {
    pub fn contains_reference(&self) -> bool {
        match self {
            Self::SharedRef(_) | Self::MutRef(_) | Self::Slice(_) | Self::SliceMut(_) => true,
            Self::Option(inner, _)
            | Self::HeapSlot(inner)
            | Self::Owned(inner)
            | Self::Vector(inner, _) => inner.contains_reference(),
            Self::Apply(_, args) => args.iter().any(Self::contains_reference),
            Self::Record(record) => record.has_reference,
            _ => false,
        }
    }
    /// Holds references only as direct `&T` / `&[T]` / `&mut T` /
    /// `&mut [T]` leaves of transparent records (§3.3 item 1).
    pub fn direct_references_only(&self) -> bool {
        // The record flag keeps this linear in the declared shapes, which
        // may share subrecords exponentially.
        if !self.contains_reference() {
            return true;
        }
        match self {
            Self::SharedRef(inner)
            | Self::Slice(inner)
            | Self::MutRef(inner)
            | Self::SliceMut(inner) => !inner.contains_reference(),
            Self::Record(record) if record.nominal.is_none() && !record.is_union => record
                .fields
                .iter()
                .all(|field| field.ty.direct_references_only()),
            other => !other.contains_reference(),
        }
    }
    pub fn has_storage(&self) -> bool {
        !matches!(self, Self::Unit | Self::GlobalAlloc)
            && !matches!(self, Self::Record(record) if record.layout.size == 0)
    }
    pub fn widened(&self) -> Self {
        match self {
            Self::Option(inner, _) => Self::Option(Box::new(inner.widened()), Cases::BOTH),
            Self::HeapSlot(inner) => Self::HeapSlot(Box::new(inner.widened())),
            Self::Owned(inner) => Self::Owned(Box::new(inner.widened())),
            Self::Vector(inner, brand) => Self::Vector(Box::new(inner.widened()), brand.clone()),
            _ => self.clone(),
        }
    }
    pub fn copyable(&self) -> bool {
        match self {
            Self::Unit
            | Self::Bool
            | Self::Int(_)
            | Self::SharedRef(_)
            | Self::Slice(_)
            | Self::GlobalAlloc
            | Self::ArenaHandle(_) => true,
            Self::MutRef(_) | Self::SliceMut(_) => false,
            Self::Record(record) => record.copyable,
            Self::Option(t, _) => t.copyable(),
            _ => false,
        }
    }
    pub fn droppable(&self) -> bool {
        match self {
            Self::Unit
            | Self::Bool
            | Self::Int(_)
            | Self::SharedRef(_)
            | Self::MutRef(_)
            | Self::Slice(_)
            | Self::SliceMut(_)
            | Self::GlobalAlloc => true,
            Self::HeapSlot(_) => true,
            Self::Block => false,
            Self::Arena(_) | Self::ArenaHandle(_) => true,
            Self::Owned(inner) | Self::Vector(inner, _) => inner.droppable(),
            Self::Record(record) => record.droppable,
            Self::Resource(_, caps) => caps.is_empty(),
            Self::Option(t, cases) => !cases.some() || t.droppable(),
            Self::Apply(_, _) | Self::BrandArg(_) => unreachable!("unexpanded type application"),
        }
    }
    pub fn has_linear(&self) -> bool {
        match self {
            Self::Unit
            | Self::Bool
            | Self::Int(_)
            | Self::SharedRef(_)
            | Self::MutRef(_)
            | Self::Slice(_)
            | Self::SliceMut(_)
            | Self::GlobalAlloc => false,
            Self::HeapSlot(_) => false,
            Self::Block => true,
            Self::Arena(_) | Self::ArenaHandle(_) => false,
            Self::Owned(inner) | Self::Vector(inner, _) => inner.has_linear(),
            Self::Record(record) => record.has_linear,
            Self::Resource(_, caps) => !caps.is_empty(),
            Self::Option(t, _) => t.has_linear(),
            Self::Apply(_, _) | Self::BrandArg(_) => unreachable!("unexpanded type application"),
        }
    }
    pub fn same_shape(&self, other: &Self) -> bool {
        match (self, other) {
            (Self::Unit, Self::Unit)
            | (Self::Bool, Self::Bool)
            | (Self::GlobalAlloc, Self::GlobalAlloc)
            | (Self::Block, Self::Block) => true,
            (Self::Int(a), Self::Int(b)) => a == b,
            (Self::Arena(a), Self::Arena(b)) | (Self::ArenaHandle(a), Self::ArenaHandle(b)) => {
                a == b
            }
            (Self::Vector(a, x), Self::Vector(b, y)) => x == y && a.same_shape(b),
            (Self::BrandArg(a), Self::BrandArg(b)) => a == b,
            (Self::Record(a), Self::Record(b)) => a.id == b.id,
            (Self::Resource(a, ca), Self::Resource(b, cb)) => a == b && ca == cb,
            (Self::SharedRef(a), Self::SharedRef(b)) => a.same_shape(b),
            (Self::MutRef(a), Self::MutRef(b))
            | (Self::Slice(a), Self::Slice(b))
            | (Self::SliceMut(a), Self::SliceMut(b)) => a.same_shape(b),
            (Self::Option(a, _), Self::Option(b, _))
            | (Self::HeapSlot(a), Self::HeapSlot(b))
            | (Self::Owned(a), Self::Owned(b)) => a.same_shape(b),
            (Self::Apply(a, aa), Self::Apply(b, ba)) => a == b && aa == ba,
            _ => false,
        }
    }
    /// Whether a region-branded type (`Arena<@r>`, `ArenaHandle<@r>` or a
    /// vector backed by one) occurs anywhere in this type (D056 unit 2).
    pub fn mentions_arena(&self) -> bool {
        fn visit(ty: &Ty, seen: &mut BTreeSet<usize>) -> bool {
            match ty {
                Ty::Arena(_) | Ty::ArenaHandle(_) | Ty::Vector(_, Some(_)) => true,
                Ty::Option(t, _)
                | Ty::HeapSlot(t)
                | Ty::Owned(t)
                | Ty::Vector(t, _)
                | Ty::Slice(t)
                | Ty::SliceMut(t)
                | Ty::SharedRef(t)
                | Ty::MutRef(t) => visit(t, seen),
                // Phantom nominal arguments count as well as stored fields.
                Ty::Record(record) if seen.insert(record.id) => {
                    record.fields.iter().any(|f| visit(&f.ty, seen))
                        || record
                            .nominal
                            .as_ref()
                            .is_some_and(|n| n.args.iter().any(|a| visit(a, seen)))
                }
                Ty::Apply(_, args) => args.iter().any(|a| visit(a, seen)),
                _ => false,
            }
        }
        visit(self, &mut BTreeSet::new())
    }
    /// Stage 0 keeps a region-branded value directly in a local, parameter or
    /// result, optionally behind one reference; an arena-backed vector holds
    /// only unbranded elements. Any other position could hide a brand from
    /// the binding scope or the lease, so it is rejected (D056 unit 2).
    pub fn arena_nested(&self) -> bool {
        let direct = match self {
            Self::SharedRef(inner) | Self::MutRef(inner) => inner.as_ref(),
            _ => self,
        };
        match direct {
            Self::Arena(_) | Self::ArenaHandle(_) => false,
            Self::Vector(item, Some(_)) => item.mentions_arena(),
            _ => self.mentions_arena(),
        }
    }
    /// The brand a value of this type directly carries, if any.
    pub fn brand(&self) -> Option<&Brand> {
        match self {
            Self::Arena(brand) | Self::ArenaHandle(brand) | Self::Vector(_, Some(brand)) => {
                Some(brand)
            }
            _ => None,
        }
    }
    /// Whether a value of this type uses the backing storage of region `brand`
    /// through a handle, so that region must stay in place (§3.7 lease).
    pub fn leases(&self, brand: &Brand) -> bool {
        matches!(self, Self::ArenaHandle(b) | Self::Vector(_, Some(b)) if b == brand)
    }
    /// Whether a value of this type, or the place it borrows, uses region
    /// `brand`'s backing storage (a handle, a region vector, or a reference
    /// to either).
    pub fn uses_region(&self, brand: &Brand) -> bool {
        match self {
            Self::SharedRef(inner) | Self::MutRef(inner) => inner.uses_region(brand),
            _ => self.leases(brand),
        }
    }
    /// Collect the brands of the region-branded values in this type.
    pub fn brands(&self, out: &mut BTreeSet<Brand>) {
        match self {
            Self::SharedRef(t) | Self::MutRef(t) => t.brands(out),
            _ => {
                if let Some(brand) = self.brand() {
                    out.insert(brand.clone());
                }
            }
        }
    }
    /// Replace rigid brand parameters by the brands bound at a call site.
    pub fn with_brands(&self, map: &BTreeMap<String, Brand>) -> Self {
        let bound = |brand: &Brand| match brand {
            Brand::Param(name) => map.get(name).cloned().unwrap_or_else(|| brand.clone()),
            _ => brand.clone(),
        };
        match self {
            Self::Arena(brand) => Self::Arena(bound(brand)),
            Self::ArenaHandle(brand) => Self::ArenaHandle(bound(brand)),
            Self::Vector(item, Some(brand)) => Self::Vector(item.clone(), Some(bound(brand))),
            Self::SharedRef(t) => Self::SharedRef(Box::new(t.with_brands(map))),
            Self::MutRef(t) => Self::MutRef(Box::new(t.with_brands(map))),
            _ => self.clone(),
        }
    }
    pub fn fits(&self, expected: &Self) -> bool {
        if let (Self::SharedRef(actual) | Self::MutRef(actual), Self::SharedRef(required))
        | (Self::MutRef(actual), Self::MutRef(required)) = (self, expected)
        {
            return match (actual.as_ref(), required.as_ref()) {
                (Self::Resource(a, ca), Self::Resource(b, cb)) => a == b && cb.is_subset(ca),
                _ => actual.fits(required),
            };
        }
        self.same_shape(expected)
            && match (self, expected) {
                (Self::Option(a, ca), Self::Option(b, cb)) => {
                    ca.0 & !cb.0 == 0 && (!ca.some() || a.fits(b))
                }
                _ => true,
            }
    }
}

impl Ty {
    /// One level of a record's structure, for types whose names coincide.
    pub(crate) fn shape(&self) -> String {
        let Self::Record(record) = self else {
            return self.to_string();
        };
        let fields = record
            .fields
            .iter()
            .map(|field| format!("{}: {}", field.name, field.ty))
            .collect::<Vec<_>>()
            .join(", ");
        format!("{self} {{ {fields} }}")
    }
}

impl std::fmt::Display for Ty {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::SharedRef(inner) => write!(f, "&{inner}"),
            Self::Slice(inner) => write!(f, "&[{inner}]"),
            Self::SliceMut(inner) => write!(f, "&mut [{inner}]"),
            Self::MutRef(inner) => write!(f, "&mut {inner}"),
            Self::Unit => write!(f, "void"),
            Self::Bool => write!(f, "bool"),
            Self::Int(kind) => write!(f, "{kind}"),
            Self::Record(record) => {
                write!(f, "{}", record.name)?;
                if let Some(identity) = &record.nominal {
                    if !identity.args.is_empty() {
                        write!(f, "<")?;
                        for (i, arg) in identity.args.iter().enumerate() {
                            if i > 0 {
                                write!(f, ", ")?;
                            }
                            write!(f, "{arg}")?;
                        }
                        write!(f, ">")?;
                    }
                }
                Ok(())
            }
            Self::Resource(name, caps) => {
                write!(f, "{name}")?;
                for cap in caps {
                    write!(f, " +{cap}")?;
                }
                Ok(())
            }
            Self::Option(t, _) => write!(f, "Option<{t}>"),
            Self::HeapSlot(t) => write!(f, "HeapSlot<{t}>"),
            Self::Owned(t) => write!(f, "Owned<{t}>"),
            Self::Vector(t, None) => write!(f, "Vec<{t}>"),
            Self::Vector(t, Some(brand)) => write!(f, "Vec<{t}, ArenaHandle<{brand}>>"),
            Self::ArenaHandle(brand) => write!(f, "ArenaHandle<{brand}>"),
            Self::GlobalAlloc => write!(f, "Global"),
            Self::Block => write!(f, "Block<Global>"),
            Self::Arena(brand) => write!(f, "Arena<{brand}>"),
            Self::BrandArg(name) => write!(f, "@{name}"),
            Self::Apply(name, args) => {
                write!(f, "{name}<")?;
                for (i, arg) in args.iter().enumerate() {
                    if i > 0 {
                        write!(f, ", ")?;
                    }
                    write!(f, "{arg}")?;
                }
                write!(f, ">")
            }
        }
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DeclKind {
    Struct,
    Union,
    Class,
    Linear,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum FieldVisibility {
    Public,
    PublicRead,
    Private,
}

#[derive(Clone, Debug)]
pub struct Field {
    pub visibility: FieldVisibility,
    pub name: String,
    pub ty: Ty,
    pub embedded: bool,
    pub span: Span,
}

#[derive(Clone, Debug)]
pub struct RecordTy {
    pub is_union: bool,
    pub(crate) invariant: Option<crate::tagged::Invariant>,
    pub destructor: Option<DestructorInstance>,
    pub nominal: Option<NominalIdentity>,
    pub parameter: Option<GenericParam>,
    pub id: usize,
    pub name: String,
    pub fields: Vec<Field>,
    pub projections: BTreeMap<String, Vec<usize>>,
    pub copyable: bool,
    pub droppable: bool,
    pub has_linear: bool,
    /// Some field, at any depth, holds a reference (§3.3 item 1).
    pub has_reference: bool,
    pub depth: usize,
    pub layout: crate::layout::Layout,
}

#[derive(Clone, Debug)]
pub struct NominalIdentity {
    pub name: String,
    pub args: Vec<Ty>,
}
impl PartialEq for RecordTy {
    fn eq(&self, other: &Self) -> bool {
        self.id == other.id
    }
}
impl Eq for RecordTy {}
impl RecordTy {
    pub fn projected_type(&self, path: &[usize]) -> &Ty {
        let ty = &self.fields[path[0]].ty;
        if path.len() == 1 {
            ty
        } else {
            let Ty::Record(inner) = ty else {
                unreachable!("resolved record projection")
            };
            inner.projected_type(&path[1..])
        }
    }
}

#[derive(Clone, Debug)]
pub struct DestructorInstance {
    pub function: usize,
    pub types: Vec<Ty>,
    pub enabled: bool,
}

#[derive(Clone, Debug)]
pub struct DestructorDecl {
    pub function: usize,
    pub conditions: Vec<(usize, Bound)>,
}

/// A class's conditional Copy declaration: `copy` or `pub copy where T: Copy && ...`.
/// Conditions are indexes of class type parameters that must be Copy.
#[derive(Clone, Debug)]
pub struct CopyDecl {
    pub conditions: Vec<usize>,
    pub span: Span,
}

#[derive(Clone, Debug)]
struct ParsedCopy {
    public: bool,
    conditions: Vec<String>,
    span: Span,
}

#[derive(Clone, Debug)]
struct ParsedDestructor {
    body: Block,
    conditions: Vec<(String, Bound)>,
    span: Span,
}

#[derive(Default)]
struct ParsedFields {
    fields: Vec<Field>,
    destructor: Option<ParsedDestructor>,
    copy: Option<ParsedCopy>,
    invariant: Option<crate::tagged::Declaration>,
    patterns: Option<crate::tagged::MatchTable>,
}

#[derive(Clone, Debug)]
pub struct TypeDecl {
    pub public: bool,
    pub destructor: Option<DestructorDecl>,
    pub copy: Option<CopyDecl>,
    pub(crate) invariant: Option<crate::tagged::Declaration>,
    pub(crate) patterns: Option<crate::tagged::MatchTable>,
    pub generics: Vec<GenericParam>,
    pub fields: Vec<Field>,
    pub name: String,
    pub kind: DeclKind,
    pub span: Span,
}

#[derive(Clone, Debug)]
pub struct Param {
    pub name: String,
    pub ty: Ty,
    pub consumed: BTreeSet<String>,
    pub local: usize,
    pub span: Span,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Bound {
    Any,
    Drop,
    Copy,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct GenericParam {
    pub id: usize,
    pub name: String,
    pub bound: Bound,
    pub span: Span,
}

#[derive(Clone, Debug)]
pub struct Function {
    pub public: bool,
    /// An `unsafe extern fn` capability primitive (§2.2.1).
    pub trusted: bool,
    pub destructor: Option<String>,
    pub generics: Vec<GenericParam>,
    /// Rigid region brand parameters `<@r>` (D056 unit 2a), in order.
    pub brands: Vec<String>,
    pub name: String,
    pub params: Vec<Param>,
    pub ownership: Option<Vec<crate::ownership::Clause>>,
    pub contract: Vec<crate::ownership::Leaf>,
    pub storage_params: BTreeSet<usize>,
    pub borrow_return: Option<crate::ownership::NamedPath>,
    pub borrow_contract: Option<crate::borrow::ReturnSource>,
    /// Per-leaf `return.path <- source` clauses of a record result (D077).
    pub borrow_leaf_returns: Vec<(crate::ownership::NamedPath, crate::ownership::NamedPath)>,
    /// The resolved per-leaf sources, see [`crate::borrow::LeafSource`].
    pub borrow_leaves: Vec<crate::borrow::LeafSource>,
    /// A declared `writes(...)` upper bound (§4.2); `None` is the default.
    pub writes: Option<Vec<crate::ownership::NamedPath>>,
    /// The resolved canonical domain of `writes`, see [`crate::writes`].
    pub write_domain: Option<Vec<crate::writes::Entry>>,
    pub return_case: Option<String>,
    pub result: Ty,
    pub body: Option<Block>,
    pub locals: Vec<(String, Span)>,
    pub span: Span,
}

#[derive(Clone, Debug)]
pub struct Import {
    pub package: String,
    pub module: String,
    pub binding: ImportBinding,
    pub span: Span,
}

/// L93 / §2.9.1: a module import binds a module alias (by default the last
/// path segment); an item import binds unqualified names from that module.
#[derive(Clone, Debug)]
pub enum ImportBinding {
    Module(String),
    Items(Vec<ImportItem>),
}

#[derive(Clone, Debug)]
pub struct ImportItem {
    pub name: String,
    pub local: String,
    pub span: Span,
}

#[derive(Clone, Debug)]
pub struct Program {
    pub module_lines: Vec<usize>,
    pub imports: Vec<Import>,
    pub records: crate::records::SharedContext,
    pub types: Vec<TypeDecl>,
    pub functions: Vec<Function>,
}

pub type Block = Vec<Stmt>;

#[derive(Clone, Debug)]
pub struct Stmt {
    pub kind: StmtKind,
    pub span: Span,
}

#[derive(Clone, Debug)]
pub enum StmtKind {
    Let {
        mutable: bool,
        name: String,
        local: usize,
        annotation: Option<Ty>,
        value: Expr,
    },
    Eval(Expr),
    AssignName {
        name: String,
        value: Expr,
    },
    Assign {
        local: usize,
        value: Expr,
    },
    AssignPlace {
        target: Expr,
        value: Expr,
    },
    Store {
        local: usize,
        path: Vec<usize>,
        indirect: bool,
        base_spans: Vec<Span>,
        union_member: bool,
        value: Expr,
    },
    If {
        condition: Expr,
        then_body: Block,
        else_body: Block,
    },
    While {
        condition: Expr,
        body: Block,
    },
    /// `while let Some(x) = value { body }` over the logical Option: each
    /// round evaluates `value`; the `Some` edge runs the arm, the `None`
    /// edge leaves the loop (§2.3 L28 drain protocol).
    WhileLet {
        value: Expr,
        arm: Arm,
    },
    Return(Expr),
    Block(Block),
    Match {
        value: Expr,
        arms: Vec<Arm>,
        /// The result storage of a value-producing match (§2.6.1). Every
        /// normally completing arm initializes it exactly once.
        result: Option<MatchResult>,
    },
    /// Parser-internal storage for one value-producing match result, declared
    /// in the enclosing scope before the operand and initialized by the arms.
    /// It is never written in source; `$m` names cannot collide with locals.
    Declare {
        name: String,
        local: usize,
        annotation: Option<Ty>,
        /// The result goes to `return`, so its type is the function result.
        returned: bool,
        /// The result is bound by `let`, so without context it needs a type.
        named: bool,
        /// The result is assigned to this place, whose storage type is the
        /// context. The place is not evaluated here.
        target: Option<Box<Expr>>,
        /// The checked storage type.
        ty: Option<Ty>,
    },
}

#[derive(Clone, Debug)]
pub struct MatchResult {
    pub name: String,
    pub local: usize,
}

#[derive(Clone, Debug)]
pub struct Arm {
    pub pattern: Pattern,
    pub body: Block,
    pub reachable: bool,
    pub members: Vec<usize>,
    pub span: Span,
}

#[derive(Clone, Debug)]
pub enum Pattern {
    Wildcard,
    Member {
        case: String,
        name: Option<String>,
        local: usize,
        with_payload: bool,
    },
}

impl Pattern {
    pub(crate) fn named_binding(&mut self) -> Option<(&str, &mut usize)> {
        match self {
            Self::Member {
                name: Some(name),
                local,
                ..
            } => Some((name, local)),
            _ => None,
        }
    }

    pub(crate) fn local(&self) -> Option<usize> {
        match self {
            Self::Member {
                name: Some(_),
                local,
                ..
            } => Some(*local),
            _ => None,
        }
    }

    pub(crate) fn option_case(&self) -> Option<u8> {
        match self.member_name() {
            Some(("Some" | "Option.Some", true)) => Some(1),
            Some(("None" | "Option.None", false)) => Some(2),
            None => Some(3),
            _ => None,
        }
    }

    pub(crate) fn matches_option(&self, some: bool) -> bool {
        let selected = if some { 1 } else { 2 };
        self.option_case()
            .is_some_and(|cases| cases & selected != 0)
    }

    pub(crate) fn member_name(&self) -> Option<(&str, bool)> {
        match self {
            Self::Wildcard => None,
            Self::Member {
                case, with_payload, ..
            } => Some((case, *with_payload)),
        }
    }
}

#[derive(Clone, Debug)]
pub struct Expr {
    pub checked_ty: Option<Ty>,
    pub kind: ExprKind,
    pub span: Span,
}

#[derive(Clone, Debug)]
pub enum ExprKind {
    HeapReserve(Ty),
    Vector {
        op: crate::vector::Op,
        element: Option<Box<Ty>>,
        args: Vec<Expr>,
    },
    Alloc {
        op: crate::alloc::Op,
        args: Vec<Expr>,
    },
    HeapInit {
        slot: Box<Expr>,
        value: Box<Expr>,
    },
    HeapTake(Box<Expr>),
    HeapBorrow {
        owner: Box<Expr>,
        mutable: bool,
    },
    Replace {
        target: Box<Expr>,
        value: Box<Expr>,
    },
    Borrow(Box<Expr>),
    BorrowMut(Box<Expr>),
    Deref(Box<Expr>),
    BorrowPlace {
        mutable: bool,
        local: usize,
        path: Vec<usize>,
        indirect: bool,
        base_spans: Vec<Span>,
    },
    ReadRef {
        local: usize,
        path: Vec<usize>,
        base_spans: Vec<Span>,
    },
    Construct {
        name: String,
        types: Vec<Ty>,
        fields: Vec<(String, Expr)>,
    },
    Record {
        record: Arc<RecordTy>,
        fields: Vec<(String, Expr)>,
    },
    Field {
        value: Box<Expr>,
        name: String,
        path: Vec<usize>,
    },
    ReadPlace {
        local: usize,
        path: Vec<usize>,
        copy: bool,
        base_spans: Vec<Span>,
    },
    Unit,
    Boolean(bool),
    ByteString(Vec<u8>),
    Integer {
        value: i128,
        suffix: Option<IntTy>,
    },
    Unary {
        op: UnaryOp,
        value: Box<Expr>,
    },
    Binary {
        op: BinaryOp,
        left: Box<Expr>,
        right: Box<Expr>,
    },
    Name(String),
    Read {
        local: usize,
        copy: Option<bool>,
    },
    Some(Box<Expr>),
    None,
    CallName {
        name: String,
        types: Vec<Ty>,
        args: Vec<Expr>,
        /// Lexically inside an `unsafe { ... }` block.
        in_unsafe: bool,
    },
    Call {
        function: usize,
        types: Vec<Ty>,
        args: Vec<Expr>,
    },
    /// A value-producing match used as an operand (§2.6.1). The ordinary
    /// type pass reads it in place, with the operand's context; afterwards
    /// [`crate::hoist`] moves its storage and statement before the full
    /// expression, so no later pass sees this node.
    MatchValue(Box<ValueMatch>),
    /// An operand evaluated before a later operand match, with the hidden
    /// storage that name resolution reserved for it in creation order.
    /// [`crate::hoist`] evaluates it into that storage ahead of the match.
    Hoisted {
        local: usize,
        value: Box<Expr>,
    },
}

/// The result storage and the lowered statement of an operand match.
#[derive(Clone, Debug)]
pub struct ValueMatch {
    pub declare: Stmt,
    pub statement: Stmt,
}

impl ValueMatch {
    pub fn local(&self) -> usize {
        match &self.declare.kind {
            StmtKind::Declare { local, .. } => *local,
            _ => unreachable!("operand match storage"),
        }
    }
}

#[derive(Clone, Debug)]
struct Token {
    /// The source lexeme, kept verbatim for diagnostics.
    text: String,
    span: Span,
    /// The decoded value of a byte literal `b'c'`; `None` for other tokens.
    byte: Option<u8>,
    /// The decoded bytes of a byte string literal `b"..."`; `None` for other tokens.
    bytes: Option<Vec<u8>>,
}

fn slice_open(tokens: &[Token]) -> bool {
    match tokens {
        [.., last] if last.text == "&" => true,
        [.., amp, last] => amp.text == "&" && last.text == "mut",
        _ => false,
    }
}

/// Reads the byte literal starting at `bytes[at] == b'b'` and returns its
/// value and the offset just past the closing quote. Only printable ASCII and
/// the escapes `\n \r \t \0 \\ \' \"` and `\xHH` are accepted (§4.1).
fn byte_literal(bytes: &[u8], at: usize, span: Span) -> Result<(u8, usize), Diagnostic> {
    let error = |message: &str| Diagnostic::error("E0001", span, message.to_owned());
    let hex = |b: u8| (b as char).to_digit(16);
    let mut next = at + 2;
    let value = match bytes.get(next) {
        Some(b'\\') => {
            next += 2;
            match bytes.get(next - 1) {
                Some(b'n') => b'\n',
                Some(b'r') => b'\r',
                Some(b't') => b'\t',
                Some(b'0') => 0,
                Some(&b @ (b'\\' | b'\'' | b'"')) => b,
                Some(b'x') => {
                    let digits = bytes
                        .get(next..next + 2)
                        .and_then(|d| Some(hex(d[0])? * 16 + hex(d[1])?));
                    next += 2;
                    let value = digits
                        .ok_or_else(|| error("\\x in a byte literal needs two hex digits"))?;
                    u8::try_from(value).expect("two hex digits fit a byte")
                }
                _ => return Err(error("unknown escape in byte literal")),
            }
        }
        Some(b'\'') => return Err(error("empty byte literal")),
        Some(&b) if (0x20..=0x7e).contains(&b) => {
            next += 1;
            b
        }
        _ => return Err(error("byte literals hold one printable ASCII character")),
    };
    if bytes.get(next) != Some(&b'\'') {
        return Err(error(
            "byte literal must hold exactly one byte and end with '",
        ));
    }
    next += 1;
    if bytes
        .get(next)
        .is_some_and(|b| b.is_ascii_alphanumeric() || *b == b'_')
    {
        return Err(error("byte literals take no suffix"));
    }
    Ok((value, next))
}

/// Reads the byte string literal starting at `bytes[at..]` (`b"..."`) and
/// returns its decoded bytes and the offset just past the closing quote. Only
/// printable ASCII (excluding `"` and `\`) and the escapes `\n \r \t \0 \\ \'
/// \"` and `\xHH` are accepted (§4.1, D058).
fn byte_string_literal(
    bytes: &[u8],
    at: usize,
    span: Span,
) -> Result<(Vec<u8>, usize), Diagnostic> {
    let error = |message: &str| Diagnostic::error("E0001", span, message.to_owned());
    let hex = |b: u8| (b as char).to_digit(16);
    let mut next = at + 2;
    let mut out = Vec::new();
    while next < bytes.len() {
        match bytes[next] {
            b'"' => {
                next += 1;
                if bytes
                    .get(next)
                    .is_some_and(|b| b.is_ascii_alphanumeric() || *b == b'_')
                {
                    return Err(error("byte string literals take no suffix"));
                }
                return Ok((out, next));
            }
            b'\\' => {
                next += 1;
                match bytes.get(next) {
                    Some(b'n') => {
                        out.push(b'\n');
                        next += 1;
                    }
                    Some(b'r') => {
                        out.push(b'\r');
                        next += 1;
                    }
                    Some(b't') => {
                        out.push(b'\t');
                        next += 1;
                    }
                    Some(b'0') => {
                        out.push(0);
                        next += 1;
                    }
                    Some(&b @ (b'\\' | b'\'' | b'"')) => {
                        out.push(b);
                        next += 1;
                    }
                    Some(b'x') => {
                        next += 1;
                        let digits = bytes
                            .get(next..next + 2)
                            .and_then(|d| Some(hex(d[0])? * 16 + hex(d[1])?));
                        let value = digits.ok_or_else(|| {
                            error("\\x in a byte string literal needs two hex digits")
                        })?;
                        out.push(u8::try_from(value).expect("two hex digits fit a byte"));
                        next += 2;
                    }
                    _ => return Err(error("unknown escape in byte string literal")),
                }
            }
            b if (0x20..=0x7e).contains(&b) => {
                out.push(b);
                next += 1;
            }
            _ => {
                return Err(error(
                    "byte string literals hold only printable ASCII characters and escapes",
                ));
            }
        }
    }
    Err(error("unterminated byte string literal"))
}

fn lex(source: &str, first_line: usize) -> Result<Vec<Token>, Diagnostic> {
    let bytes = source.as_bytes();
    let (mut at, mut line, mut column) = (0, first_line, 1);
    let mut tokens = Vec::new();
    let mut brackets = 0usize;
    while at < bytes.len() {
        let span = Span {
            offset: at,
            line,
            column,
        };
        let b = bytes[at];
        if b.is_ascii_whitespace() {
            at += 1;
            if b == b'\n' {
                line += 1;
                column = 1;
            } else {
                column += 1;
            }
            continue;
        }
        if bytes[at..].starts_with(b"//") {
            while at < bytes.len() && bytes[at] != b'\n' {
                at += 1;
                column += 1;
            }
            continue;
        }
        if bytes[at..].starts_with(b"/*") {
            let mut depth = 1;
            at += 2;
            column += 2;
            while at < bytes.len() && depth > 0 {
                if bytes[at..].starts_with(b"/*") {
                    depth += 1;
                    at += 2;
                    column += 2;
                } else if bytes[at..].starts_with(b"*/") {
                    depth -= 1;
                    at += 2;
                    column += 2;
                } else {
                    if bytes[at] == b'\n' {
                        line += 1;
                        column = 1;
                    } else if bytes[at] & 0xc0 != 0x80 {
                        column += 1;
                    }
                    at += 1;
                }
            }
            if depth != 0 {
                return Err(Diagnostic::error(
                    "E0001",
                    span,
                    "unterminated block comment",
                ));
            }
            continue;
        }
        if !b.is_ascii() {
            return Err(Diagnostic::unsupported(
                span,
                "M0 identifiers and syntax use ASCII",
            ));
        }
        let start = at;
        if bytes[at..].starts_with(b"b\"") {
            // A byte string literal `b"..."` is a static `&[u8]` constant (§4.1, D058).
            let (value, end) = byte_string_literal(bytes, at, span)?;
            at = end;
            column += at - start;
            tokens.push(Token {
                text: source[start..at].to_owned(),
                span,
                byte: None,
                bytes: Some(value),
            });
            continue;
        }
        if bytes[at..].starts_with(b"b'") {
            // A byte literal `b'c'` is a fixed-type u8 constant (§4.1, D049).
            // The token keeps the source text; the parser reads the decoded
            // value from `byte`.
            let (value, end) = byte_literal(bytes, at, span)?;
            at = end;
            column += at - start;
            tokens.push(Token {
                text: source[start..at].to_owned(),
                span,
                byte: Some(value),
                bytes: None,
            });
            continue;
        }
        if b.is_ascii_alphanumeric()
            || b == b'_'
            || (b == b'@'
                && bytes
                    .get(at + 1)
                    .is_some_and(|c| c.is_ascii_alphabetic() || *c == b'_'))
        {
            // `@r` is one region-brand token (D056 unit 2a).
            at += usize::from(b == b'@');
            while at < bytes.len() && (bytes[at].is_ascii_alphanumeric() || bytes[at] == b'_') {
                at += 1;
            }
        } else if [
            "->", "<-", "=>", "==", "!=", "<=", ">=", "&&", "||", "+%", "-%", "*%",
        ]
        .iter()
        .any(|op| bytes[at..].starts_with(op.as_bytes()))
        {
            at += 2;
        } else if b"{}()<>:;,=+~.!-*/%&".contains(&b)
            // `[` and `]` only form `&[T]` / `&mut [T]`; indexing and array
            // syntax stay unsupported (D048).
            || (b == b'[' && slice_open(&tokens))
            || (b == b']' && brackets > 0)
        {
            if b == b'[' {
                brackets += 1;
            } else if b == b']' {
                brackets -= 1;
            }
            at += 1;
        } else if b"&[]@!|*-/%".contains(&b) || b == b'"' || b == b'\'' {
            return Err(Diagnostic::unsupported(
                span,
                "this operator or literal is not implemented in M0",
            ));
        } else {
            return Err(Diagnostic::error(
                "E0001",
                span,
                format!("unexpected character '{}'", b as char),
            ));
        }
        column += at - start;
        tokens.push(Token {
            text: source[start..at].to_owned(),
            span,
            byte: None,
            bytes: None,
        });
    }
    tokens.push(Token {
        text: String::new(),
        byte: None,
        bytes: None,
        span: Span {
            offset: at,
            line,
            column,
        },
    });
    Ok(tokens)
}

struct Parser {
    project: bool,
    next_parameter: usize,
    tokens: Vec<Token>,
    at: usize,
    depth: usize,
    record_literals: bool,
    in_unsafe: bool,
    // Byte offset just after the closing `}` of each match statement, in
    // parse order. Used only by the statement-to-expression migration tool.
    match_ends: Vec<usize>,
    // Old `struct` / `union` declarations, for the D065 migration tool only.
    shape_decls: Vec<ShapeDecl>,
    // true only for the D065 migration locator, which still reads the old
    // declarations; every compiler entry rejects them (L99 ②).
    legacy_shapes: bool,
    // One entry per open block: whether it is a match arm body, whose last
    // unterminated expression is the arm result.
    arm_blocks: Vec<bool>,
    // false only for the migration locator, which reads the old grammar.
    strict_match: bool,
    // Next hidden `$m` result storage of a value-producing match.
    next_result: usize,
    // A match already parsed at the start of an expression that continues
    // with an operator: the next atom, taken before any prefix operator.
    pending_atom: Option<Expr>,
}

/// A parsed `match` expression before it is lowered into statements.
struct ParsedMatch {
    value: Expr,
    arms: Vec<ParsedArm>,
    span: Span,
}

struct ParsedArm {
    pattern: Pattern,
    body: Block,
    tail: Option<Tail>,
    span: Span,
}

/// The value of an arm: its last unterminated expression, or a nested match
/// in that position (§2.6.1).
enum Tail {
    Value(Expr),
    Match(ParsedMatch),
}

impl ParsedMatch {
    fn produces_value(&self) -> bool {
        self.arms.iter().any(|arm| match &arm.tail {
            Some(Tail::Value(_)) => true,
            Some(Tail::Match(inner)) => inner.produces_value(),
            None => false,
        })
    }
}

enum Item {
    Stmts(Vec<Stmt>),
    Tail(Tail),
}

/// Where a value match's result goes; this decides its type context.
#[derive(Default)]
struct ResultSite {
    annotation: Option<Ty>,
    returned: bool,
    named: bool,
    target: Option<Box<Expr>>,
}

/// Lower a parsed match into a statement. With `result`, every normally
/// completing arm stores its value there exactly once: the tail value, the
/// value of a nested tail match, or `()` for a block without a tail.
fn lower_match(parsed: ParsedMatch, result: Option<&str>) -> Stmt {
    let arms = parsed
        .arms
        .into_iter()
        .map(|arm| {
            let mut body = arm.body;
            match (arm.tail, result) {
                (Some(Tail::Match(inner)), _) => body.push(lower_match(inner, result)),
                (Some(Tail::Value(value)), Some(name)) => body.push(Stmt {
                    span: value.span,
                    kind: StmtKind::AssignName {
                        name: name.into(),
                        value,
                    },
                }),
                (Some(Tail::Value(_)), None) => unreachable!("a value tail makes a value match"),
                (None, Some(name)) if may_complete(&body) => body.push(Stmt {
                    span: arm.span,
                    kind: StmtKind::AssignName {
                        name: name.into(),
                        value: Expr {
                            checked_ty: None,
                            kind: ExprKind::Unit,
                            span: arm.span,
                        },
                    },
                }),
                (None, _) => {}
            }
            Arm {
                pattern: arm.pattern,
                body,
                reachable: true,
                members: Vec::new(),
                span: arm.span,
            }
        })
        .collect();
    Stmt {
        kind: StmtKind::Match {
            value: parsed.value,
            arms,
            result: result.map(|name| MatchResult {
                name: name.into(),
                local: usize::MAX,
            }),
        },
        span: parsed.span,
    }
}

/// Whether a block can complete normally, judged from its statements and
/// constant conditions only: member facts do not decide an arm's ordinary
/// result type (§2.6.1). This covers every normal edge the checker keeps.
fn may_complete(body: &[Stmt]) -> bool {
    body.iter().all(|stmt| match &stmt.kind {
        StmtKind::Return(_) => false,
        StmtKind::Block(body) => may_complete(body),
        StmtKind::If {
            condition,
            then_body,
            else_body,
        } => match known_bool(condition) {
            Some(true) => may_complete(then_body),
            Some(false) => may_complete(else_body),
            None => may_complete(then_body) || may_complete(else_body),
        },
        StmtKind::While { condition, .. } => known_bool(condition) != Some(true),
        StmtKind::Match { arms, .. } => arms.iter().any(|arm| may_complete(&arm.body)),
        _ => true,
    })
}

/// Operators after a match that this bootstrap parses as an expression with
/// the match as its first operand (§2.6.1, ME30 / ME32).
const OPERAND: &[&str] = &[
    "+", "-", "*", "/", "%", "==", "!=", "<", "<=", ">", ">=", "&&", "||", ".", "as",
];

/// Tokens that continue an expression after a match, making it an operand.
const CONTINUE: &[&str] = &[
    "+", "-", "*", "/", "%", "==", "!=", "<", "<=", ">", ">=", "&&", "||", "&", "|", "^", "<<",
    ">>", "(", ".", "[", "as", "=", "+=", "-=", "*=", "/=", "%=", "?",
];

/// Words that cannot be identifiers, so neither a binding nor an import path
/// segment; source-root discovery rejects them as module segments (D070).
/// The editor grammar test reads this `let reserved` list.
pub(crate) fn reserved(word: &str) -> bool {
    let reserved = [
        "class", "linear", "concept", "extern", "fn", "let", "return", "match", "Some", "None",
        "void", "Option", "if", "else", "while", "for", "struct", "union", "type", "enum", "state",
        "pure", "ghost", "proof", "impl", "dyn", "mixin", "using", "mut", "pub", "unsafe", "true",
        "false",
    ];
    reserved.contains(&word)
}

impl Parser {
    fn token(&self) -> &Token {
        &self.tokens[self.at]
    }
    fn is(&self, text: &str) -> bool {
        self.token().text == text
    }
    fn take(&mut self, text: &str) -> bool {
        if self.is(text) {
            self.at += 1;
            true
        } else {
            false
        }
    }
    fn expect(&mut self, text: &str) -> Result<(), Diagnostic> {
        // A type-closing `>` can be immediately followed by assignment. The
        // expression lexer still recognizes `>=` as one comparison token.
        if text == ">" && self.is(">=") {
            self.tokens[self.at].text = "=".into();
            self.tokens[self.at].span.offset += 1;
            self.tokens[self.at].span.column += 1;
            return Ok(());
        }
        if self.take(text) {
            Ok(())
        } else {
            Err(self.syntax(format!("expected '{text}', found '{}'", self.token().text)))
        }
    }
    fn syntax(&self, message: impl Into<String>) -> Diagnostic {
        Diagnostic::error("E0001", self.token().span, message)
    }
    fn enter(&mut self) -> Result<(), Diagnostic> {
        self.depth += 1;
        if self.depth > 128 {
            Err(Diagnostic::unsupported(
                self.token().span,
                "M0 nesting limit exceeded",
            ))
        } else {
            Ok(())
        }
    }
    fn name(&mut self) -> Result<String, Diagnostic> {
        let token = self.token();
        if token.text != "_"
            && token.byte.is_none()
            && !token.text.is_empty()
            && (token.text.bytes().next().unwrap().is_ascii_alphabetic()
                || token.text.starts_with('_'))
            && !reserved(&token.text)
        {
            let name = token.text.clone();
            self.at += 1;
            Ok(name)
        } else {
            Err(self.syntax("expected an identifier"))
        }
    }
    fn qualification(&self) -> bool {
        self.is(":")
            && self
                .tokens
                .get(self.at + 1)
                .is_some_and(|token| token.text == ":")
    }

    fn item_segment(&mut self) -> Result<String, Diagnostic> {
        if self.project && self.take("Option") {
            Ok("Option".into())
        } else {
            self.name()
        }
    }

    fn item_name(&mut self) -> Result<String, Diagnostic> {
        let mut name = self.item_segment()?;
        if self.project
            && self.qualification()
            && self
                .tokens
                .get(self.at + 2)
                .is_some_and(|token| token.text != "<")
        {
            self.at += 2;
            name.push_str("::");
            name.push_str(&self.item_segment()?);
        }
        Ok(name)
    }

    fn import(&mut self, span: Span) -> Result<Import, Diagnostic> {
        let package = self.name()?;
        self.expect(":")?;
        self.expect(":")?;
        self.no_glob_import()?;
        let mut module = self.name()?;
        let mut last = module.clone();
        let mut items = None;
        while self.qualification() {
            self.at += 2;
            self.no_glob_import()?;
            if self.is("{") {
                items = Some(self.import_items()?);
                break;
            }
            last = self.name()?;
            module.push_str("::");
            module.push_str(&last);
        }
        let binding = match items {
            Some(items) => ImportBinding::Items(items),
            None if self.take("as") => ImportBinding::Module(self.name()?),
            None => ImportBinding::Module(last),
        };
        self.expect(";")?;
        Ok(Import {
            package,
            module,
            binding,
            span,
        })
    }

    fn no_glob_import(&self) -> Result<(), Diagnostic> {
        if self.is("*") {
            Err(self.syntax("glob imports are not supported; list the items"))
        } else {
            Ok(())
        }
    }

    /// A single-level, non-empty `{item, item as local,}` list.
    fn import_items(&mut self) -> Result<Vec<ImportItem>, Diagnostic> {
        const MAX_ITEMS: usize = 1024;
        let open = self.token().span;
        self.expect("{")?;
        let mut items = Vec::new();
        while !self.is("}") {
            self.no_glob_import()?;
            if self.is("self") {
                return Err(self.syntax("'self' cannot be imported as an item"));
            }
            let span = self.token().span;
            // Library variants such as Option are ordinary public classes
            // (D053), so item names follow the project item rule.
            let name = self.item_segment()?;
            if self.qualification() || self.is("{") {
                return Err(
                    self.syntax("item imports name one level; import the child module separately")
                );
            }
            let local = if self.take("as") {
                self.item_segment()?
            } else {
                name.clone()
            };
            items.push(ImportItem { name, local, span });
            if items.len() > MAX_ITEMS {
                return Err(Diagnostic::unsupported(span, "import item limit exceeded"));
            }
            if !self.take(",") {
                break;
            }
        }
        self.expect("}")?;
        if items.is_empty() {
            return Err(Diagnostic::error(
                "E0001",
                open,
                "import item list is empty",
            ));
        }
        Ok(items)
    }

    fn ownership_path(&mut self, output: bool) -> Result<crate::ownership::NamedPath, Diagnostic> {
        let span = self.token().span;
        let root = if output {
            self.expect("return")?;
            "return".into()
        } else {
            self.name()?
        };
        let mut segments = Vec::new();
        while self.take(".") {
            if self.take("Some") {
                segments.push("Some".into());
            } else {
                segments.push(self.name()?);
            }
            if segments.len() > 128 {
                return Err(Diagnostic::unsupported(
                    span,
                    "ownership path depth limit exceeded",
                ));
            }
        }
        Ok(crate::ownership::NamedPath {
            root,
            segments,
            span,
        })
    }
    /// `writes(p.a, q)` or `writes()`; the keyword is already taken.
    fn write_domain(&mut self) -> Result<Vec<crate::ownership::NamedPath>, Diagnostic> {
        self.expect("(")?;
        let mut paths = Vec::new();
        while !self.take(")") {
            if self.is("bytes") {
                return Err(Diagnostic::unsupported(
                    self.token().span,
                    "backing byte write domains are not implemented",
                ));
            }
            let path = self.ownership_path(false)?;
            if path.segments.iter().any(|segment| segment == "Some") {
                return Err(Diagnostic::unsupported(
                    path.span,
                    "write domains through Option payloads are not implemented",
                ));
            }
            paths.push(path);
            if !self.take(",") {
                self.expect(")")?;
                break;
            }
        }
        Ok(paths)
    }
    fn ownership_summary(&mut self) -> Result<Option<Vec<crate::ownership::Clause>>, Diagnostic> {
        if !self.take("ownership") {
            return Err(Diagnostic::unsupported(
                self.token().span,
                "only ownership summaries are implemented",
            ));
        }
        self.expect("{")?;
        let mut clauses = Vec::new();
        while !self.take("}") {
            if self.take("consume") {
                let input = self.ownership_path(false)?;
                let mut caps = BTreeSet::new();
                while self.take("~") {
                    let cap = self.item_name()?;
                    if !caps.insert(cap) {
                        return Err(Diagnostic::error(
                            "E2009",
                            input.span,
                            "duplicate consumption capability",
                        ));
                    }
                }
                if caps.is_empty() {
                    return Err(self.syntax("consume needs at least one ~C"));
                }
                clauses.push(crate::ownership::Clause::Consume { input, caps });
            } else {
                let output = self.ownership_path(self.is("return"))?;
                self.expect("<-")?;
                let input = self.ownership_path(false)?;
                clauses.push(crate::ownership::Clause::Route { output, input });
            }
            self.expect(";")?;
        }
        Ok(Some(clauses))
    }
    fn ty(&mut self, consuming: bool) -> Result<(Ty, BTreeSet<String>), Diagnostic> {
        self.enter()?;
        if [
            "char", "str", "u16", "u64", "u128", "i8", "i16", "i64", "i128", "isize", "f32", "f64",
        ]
        .contains(&self.token().text.as_str())
        {
            return Err(Diagnostic::unsupported(
                self.token().span,
                "scalar value types are not implemented in M0",
            ));
        }
        let mut consumed = BTreeSet::new();
        if let Some(brand) = self.token().text.strip_prefix('@') {
            let ty = Ty::BrandArg(brand.to_owned());
            self.at += 1;
            self.depth -= 1;
            return Ok((ty, consumed));
        }
        let ty = if self.take("&") {
            let mutable = self.take("mut");
            if self.is("(") || self.is(".") {
                return Err(Diagnostic::unsupported(
                    self.token().span,
                    "explicit-origin and row references are outside the call-reference subset",
                ));
            }
            if self.take("[") {
                let (inner, _) = self.ty(false)?;
                self.expect("]")?;
                if mutable {
                    Ty::SliceMut(Box::new(inner))
                } else {
                    Ty::Slice(Box::new(inner))
                }
            } else {
                let (inner, _) = self.ty(false)?;
                if mutable {
                    Ty::MutRef(Box::new(inner))
                } else {
                    Ty::SharedRef(Box::new(inner))
                }
            }
        } else if self.take("&&") {
            return Err(Diagnostic::unsupported(
                self.token().span,
                "nested references are not implemented",
            ));
        } else if self.take("bool") {
            Ty::Bool
        } else if let Some(kind) = IntTy::from_name(&self.token().text) {
            self.at += 1;
            Ty::Int(kind)
        } else if self.take("void") {
            Ty::Unit
        } else if !self.project && self.take("Option") {
            self.expect("<")?;
            let (inner, _) = self.ty(false)?;
            self.expect(">")?;
            Ty::Option(Box::new(inner), Cases::BOTH)
        } else {
            if ["impl", "dyn", "exists"].contains(&self.token().text.as_str()) {
                return Err(Diagnostic::unsupported(
                    self.token().span,
                    "this type form is not implemented in M0",
                ));
            }
            let name = self.item_name()?;
            if self.take("<") {
                let mut args = Vec::new();
                if self.is(">") {
                    return Err(self.syntax("type argument list must not be empty"));
                }
                loop {
                    args.push(self.ty(false)?.0);
                    if !self.take(",") || self.is(">") {
                        break;
                    }
                }
                self.expect(">")?;
                if self.is("+") || self.is("~") {
                    return Err(Diagnostic::unsupported(
                        self.token().span,
                        "capabilities on a structural type application are not implemented",
                    ));
                }
                self.depth -= 1;
                return Ok((Ty::Apply(name, args), consumed));
            }
            let mut caps = BTreeSet::new();
            while self.is("+") || self.is("~") {
                let span = self.token().span;
                let consume = self.take("~");
                if !consume {
                    self.expect("+")?;
                }
                if consume && !consuming {
                    return Err(Diagnostic::error(
                        "E2002",
                        span,
                        "~C is only valid on an owned resource parameter",
                    ));
                }
                let cap = self.item_name()?;
                if !caps.insert(cap.clone()) {
                    return Err(Diagnostic::error(
                        "E2002",
                        span,
                        format!("duplicate capability '{cap}'"),
                    ));
                }
                if consume {
                    consumed.insert(cap);
                }
            }
            Ty::Resource(name, caps)
        };
        self.depth -= 1;
        Ok((ty, consumed))
    }
    fn block(&mut self) -> Result<Block, Diagnostic> {
        Ok(self.block_of(false)?.0)
    }
    /// A block; only a match arm body (`arm`) may end in a value tail.
    fn block_of(&mut self, arm: bool) -> Result<(Block, Option<Tail>), Diagnostic> {
        self.enter()?;
        self.expect("{")?;
        self.arm_blocks.push(arm);
        let mut body = Vec::new();
        let mut tail = None;
        while !self.take("}") {
            if self.is("") {
                return Err(self.syntax("expected '}' before end of file"));
            }
            match self.item()? {
                Item::Stmts(stmts) => body.extend(stmts),
                Item::Tail(value) => tail = Some(value),
            }
        }
        self.arm_blocks.pop();
        self.depth -= 1;
        Ok((body, tail))
    }
    /// The next token closes a match arm body, so the expression before it
    /// is the arm's value tail.
    fn at_arm_tail(&self) -> bool {
        self.is("}") && self.arm_blocks.last() == Some(&true)
    }
    // A match is an ordinary expression (v0.4.30). As a statement it needs
    // `;`, except as the value tail of a match arm body. An operator after
    // it makes the match the first operand of a longer expression; it is
    // never split into a second statement.
    fn finish_match_statement(&mut self) -> Result<(), Diagnostic> {
        if self.take(";") {
            return Ok(());
        }
        self.continues_match()?;
        Err(self.syntax("expected ';' after match expression"))
    }
    /// After a complete match: whether an operator continues the expression
    /// with the match as its first operand. Calls, indexing, `?` and
    /// assignment to a match result stay unsupported.
    fn continues_match(&self) -> Result<bool, Diagnostic> {
        let text = self.token().text.as_str();
        if OPERAND.contains(&text) {
            return Ok(true);
        }
        if CONTINUE.contains(&text) {
            return Err(Diagnostic::unsupported(
                self.token().span,
                "this use of a match result is not implemented",
            ));
        }
        Ok(false)
    }
    /// A match as an operand: hidden result storage and the match storing
    /// into it, kept in place until the type pass has read the context.
    fn operand_match(&mut self, parsed: ParsedMatch) -> Expr {
        let name = self.fresh_result();
        let span = parsed.span;
        let declare = Stmt {
            kind: StmtKind::Declare {
                name: name.clone(),
                local: usize::MAX,
                annotation: None,
                returned: false,
                named: false,
                target: None,
                ty: None,
            },
            span,
        };
        Expr {
            checked_ty: None,
            kind: ExprKind::MatchValue(Box::new(ValueMatch {
                declare,
                statement: lower_match(parsed, Some(&name)),
            })),
            span,
        }
    }
    /// The rest of an expression whose first operand is `parsed`.
    fn after_match(&mut self, parsed: ParsedMatch) -> Result<Expr, Diagnostic> {
        self.pending_atom = Some(self.operand_match(parsed));
        self.expr()
    }
    /// `match operand { arms }` after the `match` keyword at `span`. An arm
    /// body is a block, whose last unterminated expression is the arm value,
    /// a nested match, or another expression (§2.6.1).
    fn match_expr(&mut self, span: Span) -> Result<ParsedMatch, Diagnostic> {
        self.enter()?;
        let value = self.condition()?;
        self.expect("{")?;
        // The braces delimit the arms: a constructor there never opens the
        // body of an enclosing condition (as in F0).
        let records = self.record_literals;
        self.record_literals = true;
        let mut arms = Vec::new();
        while !self.take("}") {
            let arm_span = self.token().span;
            let pattern = if self.take("_") {
                Pattern::Wildcard
            } else {
                let case = if self.qualified("Some")? {
                    "Option.Some".into()
                } else if self.qualified("None")? {
                    "Option.None".into()
                } else {
                    self.match_case_name()?
                };
                let with_payload = self.take("(");
                let name = if with_payload {
                    let name = if self.take("_") {
                        None
                    } else {
                        Some(self.name()?)
                    };
                    self.expect(")")?;
                    name
                } else {
                    None
                };
                Pattern::Member {
                    case,
                    name,
                    local: usize::MAX,
                    with_payload,
                }
            };
            self.expect("=>")?;
            let (body, tail) = if self.is("{") {
                self.block_of(true)?
            } else if self.is("match") {
                let inner_span = self.token().span;
                self.at += 1;
                let inner = self.match_expr(inner_span)?;
                if self.continues_match()? {
                    (Vec::new(), Some(Tail::Value(self.after_match(inner)?)))
                } else {
                    (Vec::new(), Some(Tail::Match(inner)))
                }
            } else {
                (Vec::new(), Some(Tail::Value(self.expr()?)))
            };
            arms.push(ParsedArm {
                pattern,
                body,
                tail,
                span: arm_span,
            });
            if !self.is("}") {
                self.expect(",")?;
            } else {
                self.take(",");
            }
        }
        self.record_literals = records;
        self.depth -= 1;
        Ok(ParsedMatch { value, arms, span })
    }
    fn fresh_result(&mut self) -> String {
        self.next_result += 1;
        format!("$m{}", self.next_result - 1)
    }
    /// A value match in a `let`, `return`, assignment or expression
    /// statement: storage declared before the operand, the match storing
    /// into it, then `then` reading it as the whole initializer, return
    /// value, assigned value or discarded value.
    fn value_match(
        &mut self,
        parsed: ParsedMatch,
        site: ResultSite,
        then: impl FnOnce(Expr) -> Stmt,
    ) -> Vec<Stmt> {
        let name = self.fresh_result();
        let span = parsed.span;
        vec![
            Stmt {
                kind: StmtKind::Declare {
                    name: name.clone(),
                    local: usize::MAX,
                    annotation: site.annotation,
                    returned: site.returned,
                    named: site.named,
                    target: site.target,
                    ty: None,
                },
                span,
            },
            lower_match(parsed, Some(&name)),
            then(Expr {
                checked_ty: None,
                kind: ExprKind::Name(name),
                span,
            }),
        ]
    }
    fn stmts(&mut self) -> Result<Vec<Stmt>, Diagnostic> {
        match self.item()? {
            Item::Stmts(stmts) => Ok(stmts),
            Item::Tail(_) => unreachable!("only arm bodies have value tails"),
        }
    }
    fn item(&mut self) -> Result<Item, Diagnostic> {
        let span = self.token().span;
        let kind = if self.take("let") {
            let mutable = self.take("mut");
            let name = if self.take("_") {
                "_".to_owned()
            } else {
                self.name()?
            };
            let annotation = if self.take(":") {
                Some(self.ty(false)?.0)
            } else {
                None
            };
            self.expect("=")?;
            let value = if self.is("match") {
                let match_span = self.token().span;
                self.at += 1;
                let parsed = self.match_expr(match_span)?;
                if !self.continues_match()? {
                    self.expect(";")?;
                    let declared = annotation.clone();
                    let site = ResultSite {
                        annotation: declared,
                        named: true,
                        ..ResultSite::default()
                    };
                    return Ok(Item::Stmts(self.value_match(parsed, site, |value| Stmt {
                        kind: StmtKind::Let {
                            mutable,
                            name,
                            local: usize::MAX,
                            annotation,
                            value,
                        },
                        span,
                    })));
                }
                self.after_match(parsed)?
            } else {
                self.expr()?
            };
            self.expect(";")?;
            StmtKind::Let {
                mutable,
                name,
                local: usize::MAX,
                annotation,
                value,
            }
        } else if self.take("if") {
            let condition = self.condition()?;
            let then_body = self.block()?;
            let else_body = if self.take("else") {
                if self.is("if") {
                    self.stmts()?
                } else {
                    self.block()?
                }
            } else {
                Vec::new()
            };
            StmtKind::If {
                condition,
                then_body,
                else_body,
            }
        } else if self.take("while") {
            if self.take("let") {
                let arm_span = self.token().span;
                if !(self.qualified("Some")? || self.take("Some")) {
                    return Err(Diagnostic::unsupported(
                        arm_span,
                        "while let supports only the Some(name) pattern of Option",
                    ));
                }
                self.expect("(")?;
                let name = if self.take("_") {
                    None
                } else {
                    Some(self.name()?)
                };
                self.expect(")")?;
                self.expect("=")?;
                let value = self.condition()?;
                let body = self.block()?;
                StmtKind::WhileLet {
                    value,
                    arm: Arm {
                        pattern: Pattern::Member {
                            case: "Option.Some".into(),
                            name,
                            local: usize::MAX,
                            with_payload: true,
                        },
                        body,
                        reachable: true,
                        members: Vec::new(),
                        span: arm_span,
                    },
                }
            } else {
                let condition = self.condition()?;
                let body = self.block()?;
                StmtKind::While { condition, body }
            }
        } else if self.take("return") {
            let value = if self.is("match") {
                let match_span = self.token().span;
                self.at += 1;
                let parsed = self.match_expr(match_span)?;
                if !self.continues_match()? {
                    self.expect(";")?;
                    let site = ResultSite {
                        returned: true,
                        ..ResultSite::default()
                    };
                    return Ok(Item::Stmts(self.value_match(parsed, site, |value| Stmt {
                        kind: StmtKind::Return(value),
                        span,
                    })));
                }
                self.after_match(parsed)?
            } else if self.is(";") {
                Expr {
                    checked_ty: None,
                    kind: ExprKind::Unit,
                    span,
                }
            } else {
                self.expr()?
            };
            self.expect(";")?;
            StmtKind::Return(value)
        } else if self.take("match") {
            let parsed = self.match_expr(span)?;
            // The locator reads the old grammar, where a match never
            // continues as an operand.
            if self.strict_match && self.continues_match()? {
                let value = self.after_match(parsed)?;
                if self.at_arm_tail() {
                    return Ok(Item::Tail(Tail::Value(value)));
                }
                if self.is("=") {
                    return Err(Diagnostic::unsupported(
                        self.token().span,
                        "assigning to a match result is not implemented",
                    ));
                }
                self.expect(";")?;
                return Ok(Item::Stmts(vec![Stmt {
                    kind: StmtKind::Eval(value),
                    span,
                }]));
            }
            // The last item of a match arm body is its value tail and keeps
            // no `;`, so the migration locator does not report it.
            if self.at_arm_tail() {
                return Ok(Item::Tail(Tail::Match(parsed)));
            }
            let close = &self.tokens[self.at - 1];
            self.match_ends.push(close.span.offset + close.text.len());
            if self.strict_match {
                self.finish_match_statement()?;
            } else {
                // The locator also reads partly migrated sources.
                self.take(";");
            }
            // An expression statement discards a produced value.
            if parsed.produces_value() {
                return Ok(Item::Stmts(self.value_match(
                    parsed,
                    ResultSite::default(),
                    |value| Stmt {
                        kind: StmtKind::Eval(value),
                        span,
                    },
                )));
            }
            return Ok(Item::Stmts(vec![lower_match(parsed, None)]));
        } else if self.is("unsafe")
            && self.tokens.get(self.at + 1).map(|t| t.text.as_str()) == Some("{")
        {
            self.at += 1;
            let outer = std::mem::replace(&mut self.in_unsafe, true);
            let body = self.block();
            self.in_unsafe = outer;
            StmtKind::Block(body?)
        } else if self.is("{") {
            StmtKind::Block(self.block()?)
        } else {
            if [
                "if", "while", "for", "proof", "ghost", "perform", "loop", "break",
            ]
            .contains(&self.token().text.as_str())
            {
                return Err(Diagnostic::unsupported(
                    span,
                    "this statement is not implemented in M0",
                ));
            }
            let value = self.expr()?;
            if self.take("=") {
                let target = value;
                if self.is("match") {
                    let match_span = self.token().span;
                    self.at += 1;
                    let parsed = self.match_expr(match_span)?;
                    if !self.continues_match()? {
                        self.expect(";")?;
                        let site = ResultSite {
                            target: Some(Box::new(target.clone())),
                            ..ResultSite::default()
                        };
                        return Ok(Item::Stmts(self.value_match(parsed, site, |value| {
                            let kind = if let ExprKind::Name(name) = target.kind {
                                StmtKind::AssignName { name, value }
                            } else {
                                StmtKind::AssignPlace { target, value }
                            };
                            Stmt { kind, span }
                        })));
                    }
                    self.pending_atom = Some(self.operand_match(parsed));
                }
                let value = self.expr()?;
                self.expect(";")?;
                if let ExprKind::Name(name) = target.kind {
                    StmtKind::AssignName { name, value }
                } else {
                    StmtKind::AssignPlace { target, value }
                }
            } else if self.at_arm_tail() {
                return Ok(Item::Tail(Tail::Value(value)));
            } else {
                self.expect(";")?;
                StmtKind::Eval(value)
            }
        };
        Ok(Item::Stmts(vec![Stmt { kind, span }]))
    }
    fn condition(&mut self) -> Result<Expr, Diagnostic> {
        let previous = self.record_literals;
        self.record_literals = false;
        let result = self.expr();
        self.record_literals = previous;
        result
    }
    fn match_case_name(&mut self) -> Result<String, Diagnostic> {
        if self.take("Some") {
            Ok("Some".into())
        } else if self.take("None") {
            Ok("None".into())
        } else {
            self.name()
        }
    }

    fn qualified(&mut self, case: &str) -> Result<bool, Diagnostic> {
        if self.is("Option")
            && self.tokens.get(self.at + 1).map(|t| t.text.as_str()) == Some(".")
            && self.tokens.get(self.at + 2).map(|t| t.text.as_str()) == Some(case)
        {
            self.at += 3;
            Ok(true)
        } else {
            Ok(false)
        }
    }
    fn expr(&mut self) -> Result<Expr, Diagnostic> {
        let expr = self.expr_bp(0)?;
        let mut pending = vec![(&expr, 1)];
        while let Some((expr, depth)) = pending.pop() {
            if depth > 128 {
                return Err(Diagnostic::unsupported(
                    expr.span,
                    "expression depth limit exceeded",
                ));
            }
            match &expr.kind {
                ExprKind::Some(value) | ExprKind::Unary { value, .. } => {
                    pending.push((value, depth + 1))
                }
                ExprKind::Binary { left, right, .. } => {
                    pending.push((left, depth + 1));
                    pending.push((right, depth + 1));
                }
                ExprKind::Construct { fields, .. } => {
                    pending.extend(fields.iter().map(|(_, value)| (value, depth + 1)))
                }
                ExprKind::Field { value, .. } => pending.push((value, depth + 1)),
                ExprKind::CallName { args, .. } => {
                    pending.extend(args.iter().map(|arg| (arg, depth + 1)))
                }
                _ => {}
            }
        }
        Ok(expr)
    }
    fn expr_bp(&mut self, minimum: u8) -> Result<Expr, Diagnostic> {
        self.enter()?;
        let mut left = self.expr_prefix()?;
        let span = left.span;
        let mut casts = 0;
        while self.is("as") {
            let span = self.token().span;
            self.at += 1;
            let kind = IntTy::from_name(&self.token().text).ok_or_else(|| {
                Diagnostic::error(
                    "E2005",
                    self.token().span,
                    "expected an integer conversion target",
                )
            })?;
            self.at += 1;
            left = Expr {
                kind: ExprKind::Unary {
                    op: UnaryOp::Cast(kind),
                    value: Box::new(left),
                },
                span,
                checked_ty: None,
            };
            casts += 1;
            if casts > 128 {
                return Err(Diagnostic::unsupported(
                    span,
                    "expression chain limit exceeded",
                ));
            }
        }
        let mut chain = 0;
        // A parenthesized comparison reaches here as a primary operand.
        let mut left_bare = false;
        loop {
            let op = match self.token().text.as_str() {
                "||" => (BinaryOp::Or, 1),
                "&&" => (BinaryOp::And, 3),
                // §4.1: comparison and equality share one non-associative level.
                "==" => (BinaryOp::Eq, 5),
                "!=" => (BinaryOp::Ne, 5),
                "<" => (BinaryOp::Lt, 5),
                "<=" => (BinaryOp::Le, 5),
                ">" => (BinaryOp::Gt, 5),
                ">=" => (BinaryOp::Ge, 5),
                "+" => (BinaryOp::Add, 9),
                "-" => (BinaryOp::Sub, 9),
                "*" => (BinaryOp::Mul, 11),
                "/" => (BinaryOp::Div, 11),
                "%" => (BinaryOp::Rem, 11),
                "+%" | "-%" | "*%" => {
                    return Err(Diagnostic::unsupported(
                        self.token().span,
                        "wrapping arithmetic is not implemented",
                    ))
                }
                _ => break,
            };
            if op.1 < minimum {
                break;
            }
            if (self.is("<") || self.is(">"))
                && self
                    .tokens
                    .get(self.at + 1)
                    .is_some_and(|t| t.text == self.token().text)
            {
                return Err(Diagnostic::unsupported(
                    self.token().span,
                    "shifts are not implemented",
                ));
            }
            let operator = self.token().span;
            self.at += 1;
            let right = self.expr_bp(op.1 + 1)?;
            let comparison = matches!(
                op.0,
                BinaryOp::Eq
                    | BinaryOp::Ne
                    | BinaryOp::Lt
                    | BinaryOp::Le
                    | BinaryOp::Gt
                    | BinaryOp::Ge
            );
            // The right operand is parsed above this level, so a second
            // comparison can only reach this loop with a comparison as `left`.
            if comparison && left_bare {
                return Err(Diagnostic::error(
                    "E0001",
                    operator,
                    "comparison and equality operators do not chain; add parentheses",
                ));
            }
            left_bare = comparison;
            left = Expr {
                kind: ExprKind::Binary {
                    op: op.0,
                    left: Box::new(left),
                    right: Box::new(right),
                },
                span,
                checked_ty: None,
            };
            chain += 1;
            if chain > 128 {
                return Err(Diagnostic::unsupported(
                    span,
                    "expression chain limit exceeded",
                ));
            }
        }
        self.depth -= 1;
        Ok(left)
    }

    fn expr_prefix(&mut self) -> Result<Expr, Diagnostic> {
        let mut operators = Vec::new();
        while self.pending_atom.is_none()
            && ["-", "!", "&", "*"].contains(&self.token().text.as_str())
        {
            let span = self.token().span;
            let mut op = self.token().text.clone();
            self.at += 1;
            if op == "&" && self.take("mut") {
                op = "&mut".into();
            }
            operators.push((op, span));
            if operators.len() > 128 {
                return Err(Diagnostic::unsupported(
                    span,
                    "expression depth limit exceeded",
                ));
            }
        }
        let mut value = self.expr_atom()?;
        let mut projections = 0;
        while self.take(".") {
            let name = self.name()?;
            let span = value.span;
            value = Expr {
                kind: ExprKind::Field {
                    value: Box::new(value),
                    name,
                    path: Vec::new(),
                },
                span,
                checked_ty: None,
            };
            projections += 1;
            if projections > 128 {
                return Err(Diagnostic::unsupported(
                    span,
                    "projection depth limit exceeded",
                ));
            }
        }
        for (op, span) in operators.into_iter().rev() {
            if op == "&" || op == "&mut" || op == "*" {
                value = Expr {
                    kind: if op == "&" {
                        ExprKind::Borrow(Box::new(value))
                    } else if op == "&mut" {
                        ExprKind::BorrowMut(Box::new(value))
                    } else {
                        ExprKind::Deref(Box::new(value))
                    },
                    span,
                    checked_ty: None,
                };
                continue;
            }
            let op = if op == "-" {
                UnaryOp::Neg
            } else {
                UnaryOp::Not
            };
            if op == UnaryOp::Neg {
                if let ExprKind::Integer {
                    value: literal,
                    suffix,
                } = value.kind
                {
                    if literal >= 0 && matches!(suffix, None | Some(IntTy::I32)) {
                        value = Expr {
                            kind: ExprKind::Integer {
                                value: -literal,
                                suffix,
                            },
                            span,
                            checked_ty: None,
                        };
                        continue;
                    }
                    value.kind = ExprKind::Integer {
                        value: literal,
                        suffix,
                    };
                }
            }
            value = Expr {
                kind: ExprKind::Unary {
                    op,
                    value: Box::new(value),
                },
                span,
                checked_ty: None,
            };
        }
        Ok(value)
    }
    fn expr_atom(&mut self) -> Result<Expr, Diagnostic> {
        if let Some(atom) = self.pending_atom.take() {
            return Ok(atom);
        }
        let span = self.token().span;
        if self.take("match") {
            let parsed = self.match_expr(span)?;
            if ["(", "[", "?"].contains(&self.token().text.as_str()) {
                return Err(Diagnostic::unsupported(
                    self.token().span,
                    "this use of a match result is not implemented",
                ));
            }
            return Ok(self.operand_match(parsed));
        }
        let kind = if self.take("(") {
            self.expr_group()?
        } else if self.is("true") || self.is("false") {
            let value = self.take("true");
            if !value {
                self.expect("false")?;
            }
            ExprKind::Boolean(value)
        } else if let Some(value) = self.token().byte {
            self.at += 1;
            ExprKind::Integer {
                value: value.into(),
                suffix: Some(IntTy::U8),
            }
        } else if let Some(bytes) = self.token().bytes.clone() {
            self.at += 1;
            ExprKind::ByteString(bytes)
        } else if self
            .token()
            .text
            .bytes()
            .next()
            .is_some_and(|b| b.is_ascii_digit())
        {
            self.expr_integer(span)?
        } else if self.take("Some") || self.qualified("Some")? {
            self.expect("(")?;
            let previous = self.record_literals;
            self.record_literals = true;
            let value = self.expr()?;
            self.record_literals = previous;
            self.expect(")")?;
            ExprKind::Some(Box::new(value))
        } else if self.take("None") || self.qualified("None")? {
            ExprKind::None
        } else {
            if self.is("if") {
                return Err(Diagnostic::unsupported(
                    span,
                    "this expression form is not implemented",
                ));
            }
            self.expr_named()?
        };
        Ok(Expr {
            kind,
            span,
            checked_ty: None,
        })
    }
    fn expr_group(&mut self) -> Result<ExprKind, Diagnostic> {
        if self.take(")") {
            return Ok(ExprKind::Unit);
        }
        let previous = self.record_literals;
        self.record_literals = true;
        let value = self.expr()?;
        self.record_literals = previous;
        if self.is(",") {
            return Err(Diagnostic::unsupported(
                self.token().span,
                "tuple values are not implemented",
            ));
        }
        self.expect(")")?;
        Ok(value.kind)
    }
    fn expr_integer(&mut self, span: Span) -> Result<ExprKind, Diagnostic> {
        let text = self.token().text.clone();
        self.at += 1;
        let end = text.bytes().take_while(u8::is_ascii_digit).count();
        let suffix = if end == text.len() {
            None
        } else {
            Some(IntTy::from_name(&text[end..]).ok_or_else(|| {
                Diagnostic::unsupported(
                    span,
                    "expected a decimal literal with i32/u8/u32/usize suffix",
                )
            })?)
        };
        let value = text[..end]
            .parse()
            .map_err(|_| Diagnostic::error("E2006", span, "integer literal is too large"))?;
        Ok(ExprKind::Integer { value, suffix })
    }
    fn expr_named(&mut self) -> Result<ExprKind, Diagnostic> {
        let name = self.item_name()?;
        let mut types = Vec::new();
        if self.take(":") {
            self.expect(":")?;
            self.expect("<")?;
            if self.is(">") {
                return Err(self.syntax("explicit type argument list must not be empty"));
            }
            loop {
                types.push(self.ty(false)?.0);
                if !self.take(",") || self.is(">") {
                    break;
                }
            }
            self.expect(">")?;
            if !self.is("(") && !(self.record_literals && self.is("{")) {
                return Err(
                    self.syntax("type arguments require a function call or struct constructor")
                );
            }
        }
        if self.record_literals && self.take("{") {
            let mut fields = Vec::new();
            while !self.take("}") {
                let field = self.name()?;
                self.expect(":")?;
                let value = self.expr()?;
                fields.push((field, value));
                if !self.is("}") {
                    self.expect(",")?;
                } else {
                    self.take(",");
                }
            }
            Ok(ExprKind::Construct {
                name,
                types,
                fields,
            })
        } else if self.take("(") {
            let previous = self.record_literals;
            self.record_literals = true;
            let mut args = Vec::new();
            if !self.is(")") {
                loop {
                    args.push(self.expr()?);
                    if !self.take(",") || self.is(")") {
                        break;
                    }
                }
            }
            self.expect(")")?;
            self.record_literals = previous;
            Ok(ExprKind::CallName {
                name,
                types,
                args,
                in_unsafe: self.in_unsafe,
            })
        } else {
            Ok(ExprKind::Name(name))
        }
    }
    /// Type declarations take type parameters only; region brands on records
    /// belong to a later region subset (D056 unit 2a).
    fn type_generic_params(&mut self, span: Span) -> Result<Vec<GenericParam>, Diagnostic> {
        let (generics, brands) = self.generic_params(false, span)?;
        if !brands.is_empty() {
            return Err(Diagnostic::error(
                "E2018",
                span,
                "region brand parameters are only accepted on functions",
            ));
        }
        Ok(generics)
    }
    fn generic_params(
        &mut self,
        external: bool,
        span: Span,
    ) -> Result<(Vec<GenericParam>, Vec<String>), Diagnostic> {
        let mut generics = Vec::new();
        let mut brands: Vec<String> = Vec::new();
        if self.take("<") {
            if external {
                return Err(Diagnostic::unsupported(
                    span,
                    "generic extern declarations require a later FFI interface",
                ));
            }
            if self.is(">") {
                return Err(self.syntax("type parameter list must not be empty"));
            }
            loop {
                let parameter_span = self.token().span;
                if self.is("const") {
                    return Err(Diagnostic::unsupported(
                        parameter_span,
                        "value parameters belong to the later R11 subset",
                    ));
                }
                if let Some(brand) = self.token().text.strip_prefix('@') {
                    let brand = brand.to_owned();
                    if brands.contains(&brand) {
                        return Err(Diagnostic::error(
                            "E1001",
                            parameter_span,
                            "duplicate region brand parameter",
                        ));
                    }
                    self.at += 1;
                    brands.push(brand);
                    if !self.take(",") || self.is(">") {
                        break;
                    }
                    continue;
                }
                let parameter = self.name()?;
                if generics.iter().any(|p: &GenericParam| p.name == parameter) {
                    return Err(Diagnostic::error(
                        "E1001",
                        parameter_span,
                        "duplicate type parameter",
                    ));
                }
                if self.is(".") {
                    return Err(Diagnostic::unsupported(
                        parameter_span,
                        "type parameter packs belong to the later R11 subset",
                    ));
                }
                let bound = if self.take(":") {
                    if self.take("Copy") {
                        Bound::Copy
                    } else if self.take("allow") {
                        self.expect("drop")?;
                        Bound::Drop
                    } else {
                        return Err(Diagnostic::unsupported(
                            self.token().span,
                            "only Copy and allow drop bounds are implemented",
                        ));
                    }
                } else {
                    Bound::Any
                };
                generics.push(GenericParam {
                    id: self.next_parameter,
                    name: parameter,
                    bound,
                    span: parameter_span,
                });
                self.next_parameter += 1;
                if !self.take(",") || self.is(">") {
                    break;
                }
            }
            self.expect(">")?;
        }
        Ok((generics, brands))
    }
    fn destructor(&mut self) -> Result<ParsedDestructor, Diagnostic> {
        let span = self.token().span;
        self.expect("drop")?;
        self.expect("(")?;
        self.expect("&")?;
        self.expect("mut")?;
        self.expect("self")?;
        self.expect(")")?;
        let mut conditions = Vec::new();
        if self.take("where") {
            loop {
                let name = self.name()?;
                self.expect(":")?;
                let bound = if self.take("Copy") {
                    Bound::Copy
                } else if self.take("allow") {
                    self.expect("drop")?;
                    Bound::Drop
                } else {
                    return Err(Diagnostic::error(
                        "E2014",
                        span,
                        "destructor conditions allow only Copy or allow drop type bounds",
                    ));
                };
                if conditions.iter().any(|(known, _)| known == &name) {
                    return Err(Diagnostic::error(
                        "E2014",
                        span,
                        "duplicate destructor type condition",
                    ));
                }
                conditions.push((name, bound));
                if !self.take("&&") {
                    break;
                }
            }
        }
        if !self.is("{") {
            return Err(Diagnostic::error("E2014",self.token().span,"a destructor has only an exclusive self receiver, optional type bounds and a void body"));
        }
        Ok(ParsedDestructor {
            body: self.block()?,
            conditions,
            span,
        })
    }
    /// `copy` is a declaration only when it is not a field name (`copy: T`).
    /// A member keyword starts a member only with its full head: `invariant`
    /// must be followed by `(`. Otherwise the word is an ordinary field name.
    fn at_member_head(&self, word: &str) -> bool {
        let text = |k: usize| self.tokens.get(self.at + k).map(|t| t.text.as_str());
        text(0) == Some(word) && text(1) == Some("(")
    }
    fn at_copy_declaration(&self) -> bool {
        let text = |offset: usize| self.tokens.get(self.at + offset).map(|t| t.text.as_str());
        match text(0) {
            Some("copy") => text(1) != Some(":"),
            Some("pub") => text(1) == Some("copy") && text(2) != Some(":"),
            _ => false,
        }
    }
    fn copy_declaration(&mut self) -> Result<ParsedCopy, Diagnostic> {
        let span = self.token().span;
        let public = self.take("pub");
        self.expect("copy")?;
        let mut conditions = Vec::new();
        if self.take("where") {
            loop {
                let name = self.name()?;
                self.expect(":")?;
                if !self.take("Copy") {
                    return Err(Diagnostic::error(
                        "E2017",
                        self.token().span,
                        "a Copy condition allows only Copy bounds on class type parameters",
                    ));
                }
                if conditions.contains(&name) {
                    return Err(Diagnostic::error("E2017", span, "duplicate Copy condition"));
                }
                conditions.push(name);
                if !self.take("&&") {
                    break;
                }
            }
        }
        Ok(ParsedCopy {
            public,
            conditions,
            span,
        })
    }
    fn field_visibility(&mut self, nominal: bool) -> Result<FieldVisibility, Diagnostic> {
        if !nominal {
            return Ok(FieldVisibility::Public);
        }
        let span = self.token().span;
        if ["fn", "pure"].contains(&self.token().text.as_str()) || self.at_member_head("invariant")
        {
            return Err(Diagnostic::unsupported(
                span,
                "class methods and invariants are not implemented yet",
            ));
        }
        if self.take("pub") {
            if self.take("read") {
                return Ok(FieldVisibility::PublicRead);
            }
            if ["fn", "pure", "priv"].contains(&self.token().text.as_str())
                || self.at_member_head("invariant")
            {
                return Err(Diagnostic::unsupported(
                    span,
                    "class methods and invariants are not implemented yet",
                ));
            }
            return Ok(FieldVisibility::Public);
        }
        if self.take("priv") {
            if self.is("(") {
                return Err(Diagnostic::unsupported(
                    span,
                    "capability-gated fields require receiver capability checking",
                ));
            }
            return Ok(FieldVisibility::Private);
        }
        Ok(if self.project {
            FieldVisibility::Private
        } else {
            FieldVisibility::Public
        })
    }

    fn fields(&mut self, nominal: bool) -> Result<ParsedFields, Diagnostic> {
        self.expect("{")?;
        let mut parsed = ParsedFields::default();
        while !self.take("}") {
            let span = self.token().span;
            if nominal
                && self.is("pub")
                && self
                    .tokens
                    .get(self.at + 1)
                    .is_some_and(|token| token.text == "match")
            {
                self.at += 2;
                if parsed.patterns.is_some() {
                    return Err(Diagnostic::error(
                        "E2015",
                        span,
                        "a class can publish only one match table",
                    ));
                }
                self.expect("{")?;
                let mut entries = Vec::new();
                while !self.take("}") {
                    let name = self.match_case_name()?;
                    self.expect(":")?;
                    entries.push((name, self.name()?));
                    if !self.is("}") {
                        self.expect(",")?;
                    }
                }
                parsed.patterns = Some(crate::tagged::MatchTable { entries, span });
                self.take(",");
                continue;
            }
            if nominal && self.at_member_head("invariant") {
                self.at += 1;
                if parsed.invariant.is_some() {
                    return Err(Diagnostic::unsupported(
                        span,
                        "only one finite tag invariant is supported",
                    ));
                }
                self.expect("(")?;
                let predicate = self.expr()?;
                self.expect(")")?;
                parsed.invariant = Some(crate::tagged::Declaration::parse(&predicate, span)?);
                self.take(",");
                continue;
            }
            if nominal && self.at_copy_declaration() {
                if parsed.copy.is_some() {
                    return Err(Diagnostic::error(
                        "E2017",
                        span,
                        "a class can declare Copy only once",
                    ));
                }
                parsed.copy = Some(self.copy_declaration()?);
                self.take(",");
                continue;
            }
            if self.is("drop") && self.tokens.get(self.at + 1).is_some_and(|t| t.text == "(") {
                if !nominal || parsed.destructor.is_some() {
                    return Err(Diagnostic::error("E2014",span,"a class can declare exactly one destructor; transparent structs cannot declare one"));
                }
                parsed.destructor = Some(self.destructor()?);
                self.take(",");
                continue;
            }
            let visibility = self.field_visibility(nominal)?;
            let embedded = self.take(".");
            let (field, ty) = if embedded {
                self.expect(".")?;
                let alias = self.item_name()?;
                let ty = if self.take("<") {
                    let mut args = Vec::new();
                    loop {
                        args.push(self.ty(false)?.0);
                        if !self.take(",") || self.is(">") {
                            break;
                        }
                    }
                    self.expect(">")?;
                    Ty::Apply(alias.clone(), args)
                } else {
                    Ty::Resource(alias.clone(), BTreeSet::new())
                };
                (alias.rsplit("::").next().unwrap().to_owned(), ty)
            } else {
                let field = self.name()?;
                self.expect(":")?;
                (field, self.ty(false)?.0)
            };
            parsed.fields.push(Field {
                visibility,
                name: field,
                ty,
                embedded,
                span,
            });
            if !self.is("}") {
                self.expect(",")?;
            } else {
                self.take(",");
            }
        }
        Ok(parsed)
    }
    fn program(&mut self) -> Result<Program, Diagnostic> {
        let mut program = Program {
            module_lines: Vec::new(),
            imports: Vec::new(),
            records: Default::default(),
            types: Vec::new(),
            functions: Vec::new(),
        };
        while !self.is("") {
            let span = self.token().span;
            if self.project && self.take("import") {
                program.imports.push(self.import(span)?);
                continue;
            }
            let public = self.project && self.take("pub");
            let trusted = self.is("unsafe")
                && self.tokens.get(self.at + 1).map(|t| t.text.as_str()) == Some("extern");
            if trusted {
                self.at += 1;
            }
            if (self.is("struct") || self.is("union")) && !self.legacy_shapes {
                // D065 / L99 ②: the old declarations are gone.
                let message = if self.is("union") {
                    "`union` declarations were replaced by D065 shape aliases; write `type U = union { ... };`"
                } else {
                    "`struct` declarations were replaced by D065 shape aliases; write `type A = { ... };` for a transparent shape or `class A { ... }` for a nominal type"
                };
                // Reported at the declaration start, `pub` included, as F0
                // does (C5024).
                return Err(Diagnostic::error("E0001", span, message));
            }
            if self.is("struct") || self.is("union") || self.is("type") {
                // D065: `type A = { ... };` and `type U = union { ... };`.
                // The old forms reach here only in the migration locator.
                let alias = self.take("type");
                let keyword = self.token().span.offset;
                let (kind, name, generics) = if alias {
                    let name = self.name()?;
                    let generics = self.type_generic_params(span)?;
                    self.expect("=")?;
                    let kind = if self.take("union") {
                        DeclKind::Union
                    } else if self.is("{") {
                        DeclKind::Struct
                    } else {
                        return Err(Diagnostic::unsupported(
                            self.token().span,
                            "type aliases of non-shape types are not implemented yet",
                        ));
                    };
                    (kind, name, generics)
                } else {
                    let kind = if self.take("union") {
                        DeclKind::Union
                    } else {
                        self.expect("struct")?;
                        DeclKind::Struct
                    };
                    let name = self.name()?;
                    (kind, name, self.type_generic_params(span)?)
                };
                let head_end = {
                    let last = &self.tokens[self.at - 1];
                    last.span.offset + last.text.len()
                };
                let fields = self.fields(false)?.fields;
                let close = self.tokens[self.at - 1].span.offset;
                if alias {
                    self.expect(";")?;
                } else {
                    let terminated = self.take(";");
                    self.shape_decls.push(ShapeDecl {
                        union: kind == DeclKind::Union,
                        keyword,
                        head_end,
                        close,
                        terminated,
                    });
                }
                program.types.push(TypeDecl {
                    public,
                    destructor: None,
                    copy: None,
                    invariant: None,
                    patterns: None,
                    name,
                    kind,
                    generics,
                    fields,
                    span,
                });
                continue;
            }
            if self.is("class") || self.is("linear") {
                let kind = if self.take("class") {
                    DeclKind::Class
                } else {
                    self.expect("linear")?;
                    self.expect("concept")?;
                    DeclKind::Linear
                };
                let name = if kind == DeclKind::Class {
                    self.item_segment()?
                } else {
                    self.name()?
                };
                let generics = if kind == DeclKind::Class {
                    self.type_generic_params(span)?
                } else {
                    if self.is("<") {
                        return Err(Diagnostic::unsupported(
                            self.token().span,
                            "capability parameters are not implemented yet",
                        ));
                    }
                    Vec::new()
                };
                if kind == DeclKind::Class
                    && ["extends", "implements"].contains(&self.token().text.as_str())
                {
                    return Err(Diagnostic::unsupported(
                        self.token().span,
                        "class inheritance and concept implementation are not implemented yet",
                    ));
                }
                let ParsedFields {
                    fields,
                    destructor: parsed_destructor,
                    copy: parsed_copy,
                    invariant,
                    patterns,
                } = if kind == DeclKind::Class {
                    self.fields(true)?
                } else {
                    self.expect("{")?;
                    if !self.take("}") {
                        return Err(Diagnostic::unsupported(
                            self.token().span,
                            "capability declarations must be empty in this subset",
                        ));
                    }
                    ParsedFields::default()
                };
                if fields.is_empty() && parsed_destructor.is_none() && !generics.is_empty() {
                    return Err(Diagnostic::unsupported(span,"empty nominal templates need a later ordinary zero-storage class interface"));
                }
                self.take(";");
                let copy = if let Some(parsed) = parsed_copy {
                    if parsed_destructor.is_some() {
                        return Err(Diagnostic::error(
                            "E2017",
                            parsed.span,
                            "a class with a destructor cannot be Copy",
                        ));
                    }
                    if fields.is_empty() {
                        return Err(Diagnostic::unsupported(
                            parsed.span,
                            "Copy for a field-less class needs the later zero-storage class interface",
                        ));
                    }
                    if public && !parsed.public {
                        return Err(Diagnostic::error(
                            "E2017",
                            parsed.span,
                            "a public class must declare Copy as 'pub copy': Copy is part of its interface",
                        ));
                    }
                    let mut conditions = Vec::new();
                    for name in &parsed.conditions {
                        let Some(index) = generics.iter().position(|p| &p.name == name) else {
                            return Err(Diagnostic::error(
                                "E2017",
                                parsed.span,
                                "a Copy condition must name a class type parameter",
                            ));
                        };
                        conditions.push(index);
                    }
                    Some(CopyDecl {
                        conditions,
                        span: parsed.span,
                    })
                } else {
                    None
                };
                let destructor = if let Some(parsed) = parsed_destructor {
                    let mut conditions = Vec::new();
                    for (name, bound) in &parsed.conditions {
                        let Some((index, _)) =
                            generics.iter().enumerate().find(|(_, p)| &p.name == name)
                        else {
                            return Err(Diagnostic::error("E2014", parsed.span,"destructor conditions must name an already-bound class type parameter"));
                        };
                        conditions.push((index, *bound));
                    }
                    // Refined bounds use fresh witnesses. Reusing the class
                    // parameter IDs would alias the unrefined instance cache.
                    let mut effective = generics.clone();
                    for (index, bound) in &conditions {
                        effective[*index].bound = match (effective[*index].bound, bound) {
                            (Bound::Copy, _) | (_, Bound::Copy) => Bound::Copy,
                            _ => Bound::Drop,
                        };
                    }
                    for p in &mut effective {
                        p.id = self.next_parameter;
                        self.next_parameter += 1;
                    }
                    let function = program.functions.len();
                    program.functions.push(Function {
                        public: false,
                        trusted: false,
                        destructor: Some(name.clone()),
                        generics: effective,
                        brands: Vec::new(),
                        name: format!("$drop{}{}", "$", name),
                        params: vec![Param {
                            name: "self".into(),
                            // Resolve the owner by its declaration binding,
                            // even if a class parameter shadows its name.
                            ty: Ty::Unit,
                            consumed: BTreeSet::new(),
                            local: usize::MAX,
                            span: parsed.span,
                        }],
                        ownership: None,
                        contract: Vec::new(),
                        storage_params: BTreeSet::new(),
                        borrow_return: None,
                        borrow_contract: None,
                        borrow_leaf_returns: Vec::new(),
                        borrow_leaves: Vec::new(),
                        writes: None,
                        write_domain: None,
                        return_case: None,
                        result: Ty::Unit,
                        body: Some(parsed.body),
                        locals: Vec::new(),
                        span: parsed.span,
                    });
                    Some(DestructorDecl {
                        function,
                        conditions,
                    })
                } else {
                    None
                };
                program.types.push(TypeDecl {
                    public,
                    destructor,
                    copy,
                    invariant,
                    patterns,
                    generics,
                    name,
                    kind,
                    span,
                    fields,
                });
                continue;
            }
            if [
                "enum", "concept", "state", "sealed", "pure", "ghost", "mixin", "using", "pub",
                "unsafe", "module", "import",
            ]
            .contains(&self.token().text.as_str())
            {
                return Err(Diagnostic::unsupported(
                    span,
                    "this declaration is not implemented in M0",
                ));
            }
            let external = self.take("extern");
            self.expect("fn")?;
            let name = self.name()?;
            let (generics, brands) = self.generic_params(external, span)?;
            self.expect("(")?;
            let mut params = Vec::new();
            if !self.is(")") {
                loop {
                    let span = self.token().span;
                    let name = self.name()?;
                    self.expect(":")?;
                    let (ty, consumed) = self.ty(true)?;
                    params.push(Param {
                        name,
                        ty,
                        consumed,
                        local: usize::MAX,
                        span,
                    });
                    if !self.take(",") {
                        break;
                    }
                    if self.is(")") {
                        break;
                    }
                }
            }
            self.expect(")")?;
            let result = if self.take("->") {
                self.ty(false)?.0
            } else {
                Ty::Unit
            };
            let mut ownership = None;
            let mut borrow_return = None;
            let mut borrow_leaf_returns = Vec::new();
            let mut return_case = None;
            let mut writes = None;
            loop {
                if self.take("writes") {
                    if writes.is_some() {
                        return Err(Diagnostic::error("E2019", span, "duplicate write domain"));
                    }
                    writes = Some(self.write_domain()?);
                    continue;
                }
                if !self.take("ensures") {
                    break;
                }
                if self.is("ownership") {
                    if ownership.is_some() {
                        return Err(Diagnostic::error(
                            "E2009",
                            span,
                            "duplicate ownership summary",
                        ));
                    }
                    ownership = self.ownership_summary()?;
                } else if self.take("borrows") {
                    if borrow_return.is_some() || !borrow_leaf_returns.is_empty() {
                        return Err(Diagnostic::error(
                            "E2010",
                            span,
                            "duplicate borrow return summary",
                        ));
                    }
                    self.expect("{")?;
                    let mut clauses = 0;
                    loop {
                        let output = self.ownership_path(true)?;
                        self.expect("<-")?;
                        let source = self.ownership_path(false)?;
                        self.expect(";")?;
                        clauses += 1;
                        if output.segments.is_empty() {
                            borrow_return = Some(source);
                        } else {
                            borrow_leaf_returns.push((output, source));
                        }
                        if self.take("}") {
                            break;
                        }
                    }
                    // `return <- p` names the whole direct result, so it
                    // cannot be combined with per-leaf clauses (D077).
                    if borrow_return.is_some() && clauses > 1 {
                        return Err(Diagnostic::error(
                            "E2010",
                            span,
                            "one direct reference return source is required",
                        ));
                    }
                } else if self.take("case") {
                    if external || return_case.is_some() {
                        return Err(Diagnostic::error(
                            "E2016",
                            span,
                            "a case postcondition requires a body and may appear only once",
                        ));
                    }
                    return_case = Some(self.match_case_name()?);
                } else {
                    return Err(Diagnostic::unsupported(
                        self.token().span,
                        "expected an ownership, borrows, or case postcondition",
                    ));
                }
            }
            if ["where", "reads", "effects"].contains(&self.token().text.as_str()) {
                return Err(Diagnostic::unsupported(
                    self.token().span,
                    "contracts and effect annotations are not implemented in M0",
                ));
            }
            let body = if external {
                self.expect(";")?;
                None
            } else {
                Some(self.block()?)
            };
            // Capability changes are classified after resolution (trust.rs),
            // when the result type and ownership routes are fully known.
            if trusted && public {
                return Err(Diagnostic::error(
                    "E1013",
                    span,
                    "a capability primitive stays private to its defining module",
                ));
            }
            program.functions.push(Function {
                public,
                trusted,
                destructor: None,
                generics,
                brands,
                name,
                params,
                ownership,
                contract: Vec::new(),
                storage_params: BTreeSet::new(),
                borrow_return,
                borrow_contract: None,
                borrow_leaf_returns,
                borrow_leaves: Vec::new(),
                writes,
                write_domain: None,
                return_case,
                result,
                body,
                locals: Vec::new(),
                span,
            });
        }
        Ok(program)
    }
}

pub fn parse(source: &str) -> Result<Program, Diagnostic> {
    parse_with_scope(source, 1, false, &mut 0)
}

pub(crate) fn parse_module(
    source: &str,
    first_line: usize,
    next_parameter: &mut usize,
) -> Result<Program, Diagnostic> {
    parse_with_scope(source, first_line, true, next_parameter)
}

fn parse_with_scope(
    source: &str,
    first_line: usize,
    project: bool,
    next_parameter: &mut usize,
) -> Result<Program, Diagnostic> {
    let mut parser = Parser {
        project,
        next_parameter: *next_parameter,
        tokens: lex(source, first_line)?,
        at: 0,
        depth: 0,
        record_literals: true,
        in_unsafe: false,
        match_ends: Vec::new(),
        shape_decls: Vec::new(),
        legacy_shapes: false,
        arm_blocks: Vec::new(),
        strict_match: true,
        next_result: 0,
        pending_atom: None,
    };
    let program = parser.program()?;
    *next_parameter = parser.next_parameter;
    Ok(program)
}

/// An old `struct` / `union` declaration: byte offsets of its keyword, the
/// end of its name or generic parameters, its closing `}`, and whether a `;`
/// already follows. Migration support only (D065).
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ShapeDecl {
    pub union: bool,
    pub keyword: usize,
    pub head_end: usize,
    pub close: usize,
    pub terminated: bool,
}

/// Old shape declarations in source order (D065 migration support only).
pub fn shape_declarations(source: &str, project: bool) -> Result<Vec<ShapeDecl>, Diagnostic> {
    let mut parser = Parser {
        project,
        next_parameter: 0,
        tokens: lex(source, 1)?,
        at: 0,
        depth: 0,
        record_literals: true,
        in_unsafe: false,
        match_ends: Vec::new(),
        shape_decls: Vec::new(),
        legacy_shapes: true,
        arm_blocks: Vec::new(),
        strict_match: true,
        next_result: 0,
        pending_atom: None,
    };
    parser.program()?;
    Ok(parser.shape_decls)
}

/// Byte offsets just after each match statement's closing `}`, sorted.
/// Migration support only: parses with the current statement grammar.
pub fn match_statement_ends(source: &str, project: bool) -> Result<Vec<usize>, Diagnostic> {
    let mut parser = Parser {
        project,
        next_parameter: 0,
        tokens: lex(source, 1)?,
        at: 0,
        depth: 0,
        record_literals: true,
        in_unsafe: false,
        match_ends: Vec::new(),
        shape_decls: Vec::new(),
        legacy_shapes: false,
        arm_blocks: Vec::new(),
        strict_match: false,
        next_result: 0,
        pending_atom: None,
    };
    parser.program()?;
    let mut ends = parser.match_ends;
    ends.sort_unstable();
    Ok(ends)
}

pub(crate) fn known_bool(expr: &Expr) -> Option<bool> {
    match &expr.kind {
        ExprKind::Boolean(value) => Some(*value),
        ExprKind::Unary {
            op: UnaryOp::Not,
            value,
        } => Some(!known_bool(value)?),
        ExprKind::Binary {
            op: BinaryOp::And,
            left,
            right,
        } => {
            if !known_bool(left)? {
                Some(false)
            } else {
                known_bool(right)
            }
        }
        ExprKind::Binary {
            op: BinaryOp::Or,
            left,
            right,
        } => {
            if known_bool(left)? {
                Some(true)
            } else {
                known_bool(right)
            }
        }
        _ => None,
    }
}
