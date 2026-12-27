//! B6: Stage 0 reader and writer for J1 module interfaces: v1 (`scalar-v1`)
//! and the first J1 v2 slice (`aggregate-v1` over transparent shapes).
//!
//! This is an implementation independent of the F0 A5.2 one
//! (`compiler/src/interface.cappu`). Both read the same
//! `CAPPU-INTERFACE-BUNDLE 1` input; for every input they must agree on the
//! rejection category, and on success emit byte-identical `.cappui` and
//! `.cappui.check` records. The format is fixed in `docs/compiler/interfaces.md`.
//!
//! EMIT checks the module with the full Stage 0 frontend (project-mode parse,
//! name resolution and type checking), not with the F0 subset checker.
use crate::{
    layout::Layout,
    syntax::{DeclKind, ExprKind, FieldVisibility, Program, StmtKind, Ty, TypeDecl},
    Category, Diagnostic, IntTy,
};

/// The four rejection classes of the J1 contract.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Rejection {
    Malformed,
    Unsupported,
    Semantic,
    Provenance,
}

impl Rejection {
    pub fn category(self) -> &'static str {
        match self {
            Self::Malformed => "malformed_format",
            Self::Unsupported => "unsupported_feature",
            Self::Semantic => "semantic_mismatch",
            Self::Provenance => "provenance_mismatch",
        }
    }

    pub fn code(self) -> &'static str {
        match self {
            Self::Malformed => "E0001",
            Self::Unsupported => "E0002",
            Self::Semantic => "E1012",
            Self::Provenance => "E1013",
        }
    }

    fn exit_code(self) -> u8 {
        match self {
            Self::Unsupported => 2,
            _ => 1,
        }
    }
}

#[derive(Debug)]
struct Failure {
    kind: Rejection,
    message: String,
}

type Res<T> = Result<T, Failure>;

fn reject<T>(kind: Rejection, message: impl Into<String>) -> Res<T> {
    Err(Failure {
        kind,
        message: message.into(),
    })
}

fn malformed<T>(message: impl Into<String>) -> Res<T> {
    reject(Rejection::Malformed, message)
}

fn unsupported<T>(message: impl Into<String>) -> Res<T> {
    reject(Rejection::Unsupported, message)
}

fn semantic<T>(message: impl Into<String>) -> Res<T> {
    reject(Rejection::Semantic, message)
}

fn provenance<T>(message: impl Into<String>) -> Res<T> {
    reject(Rejection::Provenance, message)
}

/// The driver result: process exit code and the canonical JSON report.
pub struct Outcome {
    pub exit: u8,
    pub json: Vec<u8>,
}

/// Run one `CAPPU-INTERFACE-BUNDLE 1` request.
pub fn run_bundle(raw: &[u8]) -> Outcome {
    match run(raw) {
        Ok(json) => Outcome { exit: 0, json },
        Err(failure) => {
            let mut out = Vec::new();
            out.extend_from_slice(b"{\"category\":");
            put_str(&mut out, failure.kind.category().as_bytes());
            out.extend_from_slice(b",\"code\":");
            put_str(&mut out, failure.kind.code().as_bytes());
            out.extend_from_slice(b",\"message\":");
            put_str(&mut out, &printable(&failure.message));
            out.extend_from_slice(b",\"status\":\"error\"}\n");
            Outcome {
                exit: failure.kind.exit_code(),
                json: out,
            }
        }
    }
}

fn printable(text: &str) -> Vec<u8> {
    text.bytes()
        .map(|b| if (0x20..=0x7e).contains(&b) { b } else { b'?' })
        .collect()
}

fn run(raw: &[u8]) -> Res<Vec<u8>> {
    let bundle = Bundle::read(raw)?;
    let dependencies = dependency_interfaces(&bundle)?;
    match bundle.mode {
        Mode::Emit => emit(&bundle, &dependencies),
        Mode::Check => check(&bundle, &dependencies),
    }
}

// ---------- SHA-256 (FIPS 180-4) ----------

const K: [u32; 64] = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
];

/// Lowercase hexadecimal SHA-256 of `data`.
pub fn sha256_hex(data: &[u8]) -> String {
    let mut h: [u32; 8] = [
        0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab,
        0x5be0cd19,
    ];
    let mut message = data.to_vec();
    let bits = (data.len() as u64).wrapping_mul(8);
    message.push(0x80);
    while message.len() % 64 != 56 {
        message.push(0);
    }
    message.extend_from_slice(&bits.to_be_bytes());
    for chunk in message.as_chunks::<64>().0 {
        let mut w = [0u32; 64];
        for (i, word) in chunk.as_chunks::<4>().0.iter().enumerate() {
            w[i] = u32::from_be_bytes(*word);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16]
                .wrapping_add(s0)
                .wrapping_add(w[i - 7])
                .wrapping_add(s1);
        }
        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut hh] = h;
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ (!e & g);
            let t1 = hh
                .wrapping_add(s1)
                .wrapping_add(ch)
                .wrapping_add(K[i])
                .wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let t2 = s0.wrapping_add(maj);
            hh = g;
            g = f;
            f = e;
            e = d.wrapping_add(t1);
            d = c;
            c = b;
            b = a;
            a = t1.wrapping_add(t2);
        }
        for (slot, value) in h.iter_mut().zip([a, b, c, d, e, f, g, hh]) {
            *slot = slot.wrapping_add(value);
        }
    }
    h.iter().map(|word| format!("{word:08x}")).collect()
}

// ---------- Identity and string domains ----------

fn is_ident(s: &[u8]) -> bool {
    match s.split_first() {
        Some((first, rest)) => {
            s != b"_"
                && (first.is_ascii_alphabetic() || *first == b'_')
                && rest.iter().all(|b| b.is_ascii_alphanumeric() || *b == b'_')
        }
        None => false,
    }
}

/// `root` or `dep:<alias>(/<alias>)*`.
fn is_package(s: &[u8]) -> bool {
    s == b"root"
        || s.strip_prefix(b"dep:")
            .is_some_and(|aliases| aliases.split(|b| *b == b'/').all(is_ident))
}

fn split_double_colon(s: &[u8]) -> Vec<&[u8]> {
    let mut parts = Vec::new();
    let mut start = 0;
    let mut at = 0;
    while at + 1 < s.len() {
        if s[at] == b':' && s[at + 1] == b':' {
            parts.push(&s[start..at]);
            at += 2;
            start = at;
        } else {
            at += 1;
        }
    }
    parts.push(&s[start..]);
    parts
}

/// `<package>::<segment>(::<segment>)*`; returns the package part.
fn module_package(s: &[u8]) -> Option<&[u8]> {
    let parts = split_double_colon(s);
    let (package, path) = parts.split_first()?;
    (is_package(package) && !path.is_empty() && path.iter().all(|seg| is_ident(seg)))
        .then_some(*package)
}

fn is_module(s: &[u8]) -> bool {
    module_package(s).is_some()
}

fn is_sha(s: &[u8]) -> bool {
    s.len() == 64
        && s.iter()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(b))
}

fn is_printable(s: &[u8]) -> bool {
    s.iter().all(|b| (0x20..=0x7e).contains(b))
}

/// An exact producer fingerprint such as `stage0@<sha>`: visible ASCII with a
/// first `@` or `:` that has non-empty text on both sides.
fn is_fingerprint(s: &[u8]) -> bool {
    s.len() >= 3
        && s.iter().all(|b| (0x21..=0x7e).contains(b))
        && s.iter()
            .position(|b| *b == b'@' || *b == b':')
            .is_some_and(|at| at > 0 && at + 1 < s.len())
}

#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Debug)]
enum Scalar {
    Bool,
    I32,
    U8,
    U32,
    Usize,
    Void,
}

impl Scalar {
    fn parse(s: &[u8], allow_void: bool) -> Option<Self> {
        Some(match s {
            b"bool" => Self::Bool,
            b"i32" => Self::I32,
            b"u8" => Self::U8,
            b"u32" => Self::U32,
            b"usize" => Self::Usize,
            b"void" if allow_void => Self::Void,
            _ => return None,
        })
    }

    fn from_ty(ty: &Ty, allow_void: bool) -> Option<Self> {
        Some(match ty {
            Ty::Bool => Self::Bool,
            Ty::Int(IntTy::I32) => Self::I32,
            Ty::Int(IntTy::U8) => Self::U8,
            Ty::Int(IntTy::U32) => Self::U32,
            Ty::Int(IntTy::Usize) => Self::Usize,
            Ty::Unit if allow_void => Self::Void,
            _ => return None,
        })
    }

    fn ty(self) -> Ty {
        match self {
            Self::Bool => Ty::Bool,
            Self::I32 => Ty::Int(IntTy::I32),
            Self::U8 => Ty::Int(IntTy::U8),
            Self::U32 => Ty::Int(IntTy::U32),
            Self::Usize => Ty::Int(IntTy::Usize),
            Self::Void => Ty::Unit,
        }
    }

    fn name(self) -> &'static str {
        match self {
            Self::Bool => "bool",
            Self::I32 => "i32",
            Self::U8 => "u8",
            Self::U32 => "u32",
            Self::Usize => "usize",
            Self::Void => "void",
        }
    }
}

// ---------- aggregate-v1 canonical type expressions ----------

/// A J1 v2 type expression of the aggregate-v1 slices: a scalar, a
/// transparent record / bare union shape expanded structurally (D065), so
/// equal shapes from different modules produce equal bytes, or a nominal
/// class written as its canonical identity.
#[derive(Clone, PartialEq, Eq, Debug)]
enum Shape {
    Scalar(Scalar),
    Record {
        union: bool,
        fields: Vec<(Vec<u8>, Shape)>,
    },
    Class(std::rc::Rc<Class>),
    /// A shared reference `&T` (resource-v1): a whole signature type or a
    /// direct field of a transparent record (D077); its referent holds no
    /// reference.
    Ref(Box<Shape>),
    /// An exclusive reference `&mut T` (resource-v1), placed like [`Ref`].
    ///
    /// [`Ref`]: Shape::Ref
    MutRef(Box<Shape>),
    /// The shared byte slice `&[u8]` (resource-v1), placed like references.
    Bytes,
    /// A class at a use site with linear capabilities (resource-v1):
    /// canonical concept identities in ASCII order; `true` marks `~C`.
    Capped(Box<Shape>, Vec<(Vec<u8>, bool)>),
}

/// A nominal class without capabilities or destructor.
#[derive(PartialEq, Eq, Debug)]
struct Class {
    /// `<canonical module>::<Name>`.
    identity: Vec<u8>,
    /// Declaration order; `true` marks a private field.
    fields: Vec<(Vec<u8>, Shape, bool)>,
    copy: bool,
    tag: Option<Tag>,
    /// A monomorphic user destructor (J1 `destructor` non-null): its fields
    /// are droppable and it is never Copy.
    destructor: bool,
}

impl Class {
    /// For a tagged class: the tag and payload field indices and, in tag
    /// table order, each member's union index, tag value and type.
    #[allow(clippy::type_complexity)]
    fn tagged(&self) -> Option<(usize, usize, Vec<(usize, i128, &Shape)>)> {
        let tag = self.tag.as_ref()?;
        let index = |name: &[u8]| self.fields.iter().position(|(n, _, _)| n == name);
        let (t, p) = (index(&tag.field)?, index(&tag.payload)?);
        let Shape::Record {
            union: true,
            fields,
        } = &self.fields[p].1
        else {
            return None;
        };
        let members = tag
            .members
            .iter()
            .map(|(name, _, value)| {
                let m = fields.iter().position(|(n, _)| n == name)?;
                Some((m, *value, &fields[m].1))
            })
            .collect::<Option<Vec<_>>>()?;
        Some((t, p, members))
    }
}

/// A finite tag invariant (§2.6): an integer tag field selects the active
/// member of a union payload field; `pub match` names the members.
#[derive(Clone, PartialEq, Eq, Debug)]
struct Tag {
    field: Vec<u8>,
    payload: Vec<u8>,
    /// In invariant case order: union member, public name, tag value.
    members: Vec<(Vec<u8>, Option<Vec<u8>>, i128)>,
}

/// Shapes deeper than this are outside the slice rather than unbounded.
const SHAPE_DEPTH: usize = 64;

impl Shape {
    fn put(&self, out: &mut Vec<u8>) {
        match self {
            Self::Scalar(scalar) => out.extend_from_slice(scalar.name().as_bytes()),
            Self::Record { union, fields } => {
                out.extend_from_slice(if *union { b"union{" } else { b"{" });
                for (i, (name, ty)) in fields.iter().enumerate() {
                    if i > 0 {
                        out.push(b',');
                    }
                    out.extend_from_slice(name);
                    out.push(b':');
                    ty.put(out);
                }
                out.push(b'}');
            }
            Self::Class(class) => out.extend_from_slice(&class.identity),
            Self::Ref(inner) => {
                out.push(b'&');
                inner.put(out);
            }
            Self::MutRef(inner) => {
                out.extend_from_slice(b"&mut ");
                inner.put(out);
            }
            Self::Bytes => out.extend_from_slice(b"&[u8]"),
            Self::Capped(inner, caps) => {
                inner.put(out);
                for (concept, consumed) in caps {
                    out.push(b' ');
                    out.push(if *consumed { b'~' } else { b'+' });
                    out.extend_from_slice(concept);
                }
            }
        }
    }

    fn is_reference(&self) -> bool {
        matches!(self, Self::Ref(_) | Self::MutRef(_) | Self::Bytes)
    }

    /// Whether a reference occurs anywhere in this type (the `resource-v1`
    /// rule); class fields never hold one.
    fn holds_reference(&self) -> bool {
        match self {
            Self::Ref(_) | Self::MutRef(_) | Self::Bytes => true,
            Self::Scalar(_) | Self::Capped(..) => false,
            Self::Record { fields, .. } => fields.iter().any(|(_, t)| t.holds_reference()),
            Self::Class(class) => class.fields.iter().any(|(_, t, _)| t.holds_reference()),
        }
    }

    /// References occur only where resource-v1 places them: as the whole
    /// type when `top`, or as direct fields of transparent records, never
    /// inside a referent, a union or a class. Below a union nothing may
    /// hold a reference, however deeply nested.
    fn placed(&self, top: bool) -> bool {
        match self {
            Self::Ref(inner) | Self::MutRef(inner) => top && !inner.holds_reference(),
            Self::Bytes => top,
            Self::Scalar(_) | Self::Capped(..) | Self::Class(_) => true,
            Self::Record { union, fields } => fields.iter().all(|(_, t)| t.placed(top && !union)),
        }
    }

    /// The field paths and types of the reference leaves of a result: the
    /// result itself, or the direct references of a transparent record.
    fn reference_leaves<'s>(
        &'s self,
        path: &mut Vec<usize>,
        out: &mut Vec<(Vec<usize>, &'s Shape)>,
    ) {
        match self {
            Self::Ref(_) | Self::MutRef(_) | Self::Bytes => out.push((path.clone(), self)),
            Self::Record {
                union: false,
                fields,
            } => {
                for (i, (_, t)) in fields.iter().enumerate() {
                    path.push(i);
                    t.reference_leaves(path, out);
                    path.pop();
                }
            }
            _ => {}
        }
    }

    fn text(&self) -> Vec<u8> {
        let mut out = Vec::new();
        self.put(&mut out);
        out
    }

    fn is_scalar(&self) -> bool {
        matches!(self, Self::Scalar(_))
    }

    /// Every class this type expression names, itself included.
    fn classes_of(&self, out: &mut Vec<std::rc::Rc<Class>>) {
        if let Self::Class(class) = self {
            out.push(class.clone());
        }
        self.classes_inside(out);
    }

    /// Every class named by the fields of this type.
    fn classes_inside(&self, out: &mut Vec<std::rc::Rc<Class>>) {
        match self {
            Self::Scalar(_) | Self::Bytes => {}
            Self::Ref(inner) | Self::MutRef(inner) | Self::Capped(inner, _) => {
                inner.classes_of(out)
            }
            Self::Record { fields, .. } => fields.iter().for_each(|(_, t)| t.classes_of(out)),
            Self::Class(class) => class.fields.iter().for_each(|(_, t, _)| t.classes_of(out)),
        }
    }

    /// Transparent shapes are Copy exactly when every field is; a class is
    /// Copy only by declaration.
    fn copy(&self) -> bool {
        match self {
            Self::Scalar(_) | Self::Ref(_) | Self::Bytes => true,
            Self::MutRef(_) | Self::Capped(..) => false,
            Self::Record { fields, .. } => fields.iter().all(|(_, ty)| ty.copy()),
            Self::Class(class) => class.copy,
        }
    }

    /// Without destructors a value may be dropped exactly when it holds no
    /// linear capability; every concept Stage 0 declares is linear.
    fn droppable(&self) -> bool {
        match self {
            Self::Scalar(_) | Self::Ref(_) | Self::MutRef(_) | Self::Bytes => true,
            Self::Capped(..) => false,
            Self::Record { fields, .. } => fields.iter().all(|(_, ty)| ty.droppable()),
            Self::Class(class) => {
                class.destructor || class.fields.iter().all(|(_, ty, _)| ty.droppable())
            }
        }
    }

    /// Every concept named at a use site inside this type, transitively.
    fn concepts_of(&self, out: &mut Vec<Vec<u8>>) {
        match self {
            Self::Scalar(_) | Self::Bytes => {}
            Self::Ref(inner) | Self::MutRef(inner) => inner.concepts_of(out),
            Self::Capped(inner, caps) => {
                out.extend(caps.iter().map(|(concept, _)| concept.clone()));
                inner.concepts_of(out);
            }
            Self::Record { fields, .. } => fields.iter().for_each(|(_, t)| t.concepts_of(out)),
            Self::Class(class) => class.fields.iter().for_each(|(_, t, _)| t.concepts_of(out)),
        }
    }

    /// Whether a `~C` modifier occurs anywhere in this type.
    fn consumes(&self) -> bool {
        match self {
            Self::Scalar(_) | Self::Bytes => false,
            Self::Ref(inner) | Self::MutRef(inner) => inner.consumes(),
            Self::Capped(inner, caps) => caps.iter().any(|(_, c)| *c) || inner.consumes(),
            Self::Record { fields, .. } => fields.iter().any(|(_, t)| t.consumes()),
            Self::Class(class) => class.fields.iter().any(|(_, t, _)| t.consumes()),
        }
    }

    /// The linear leaves of a value of this type as Stage 0's
    /// `ownership::leaves` enumerates them: paths to classes with
    /// capabilities. A linear tagged payload contributes one variant step per
    /// member, only on an outermost value; linear unions are outside the
    /// slice.
    fn leaves(&self, path: &mut Vec<PathStep>, out: &mut Vec<(Vec<PathStep>, Shape)>) -> Res<()> {
        if self.droppable() {
            return Ok(());
        }
        let fields: Vec<&Shape> = match self {
            Self::Capped(..) => {
                out.push((path.clone(), self.clone()));
                return Ok(());
            }
            Self::Record { union: true, .. } => {
                return unsupported("linear unions need an active-member ownership summary")
            }
            Self::Record { fields, .. } => fields.iter().map(|(_, t)| t).collect(),
            Self::Class(class) => {
                let tagged = class.tagged();
                for (index, (_, ty, _)) in class.fields.iter().enumerate() {
                    match &tagged {
                        Some((tag, payload, members)) if index == *payload => {
                            if ty.droppable() {
                                continue;
                            }
                            if !path.is_empty() {
                                return unsupported(
                                    "conditional ownership requires one outer tagged value",
                                );
                            }
                            for &(member, value, ty) in members {
                                path.push(PathStep::Variant {
                                    tag: *tag,
                                    payload: *payload,
                                    value,
                                    member,
                                });
                                ty.leaves(path, out)?;
                                path.pop();
                            }
                        }
                        _ => {
                            path.push(PathStep::Field(index));
                            ty.leaves(path, out)?;
                            path.pop();
                        }
                    }
                }
                return Ok(());
            }
            Self::Scalar(_) | Self::Ref(_) | Self::MutRef(_) | Self::Bytes => return Ok(()),
        };
        for (index, ty) in fields.into_iter().enumerate() {
            path.push(PathStep::Field(index));
            ty.leaves(path, out)?;
            path.pop();
        }
        Ok(())
    }

    /// The type a path reaches. A variant step must be the first step and
    /// name a member of the tag table with its value; paths into unions
    /// otherwise are outside this slice.
    fn at(&self, path: &[PathStep]) -> Res<Option<&Shape>> {
        let mut at = self;
        for (depth, step) in path.iter().enumerate() {
            at = match (step, at) {
                (PathStep::Variant { .. }, _) if depth > 0 => {
                    return unsupported("conditional ownership requires one outer tagged value")
                }
                (
                    PathStep::Variant {
                        tag,
                        payload,
                        value,
                        member,
                    },
                    Self::Class(class),
                ) => {
                    let found = class.tagged().and_then(|(t, p, members)| {
                        (t == *tag && p == *payload)
                            .then(|| {
                                members
                                    .into_iter()
                                    .find(|(m, v, _)| m == member && v == value)
                                    .map(|(_, _, ty)| ty)
                            })
                            .flatten()
                    });
                    match found {
                        Some(ty) => ty,
                        None => return Ok(None),
                    }
                }
                (PathStep::Field(_), Self::Record { union: true, .. }) => {
                    return unsupported("ownership paths into unions are outside this slice")
                }
                (PathStep::Field(i), Self::Record { fields, .. }) => match fields.get(*i) {
                    Some((_, ty)) => ty,
                    None => return Ok(None),
                },
                (PathStep::Field(i), Self::Class(class)) => match class.fields.get(*i) {
                    Some((_, ty, _)) => ty,
                    None => return Ok(None),
                },
                _ => return Ok(None),
            };
        }
        Ok(Some(at))
    }

    /// The host-target C11 layout, as Stage 0 lays out the same shape.
    fn layout(&self) -> Option<Layout> {
        let fields = |types: Vec<&Shape>| {
            types
                .into_iter()
                .map(Shape::layout)
                .collect::<Option<Vec<_>>>()
        };
        match self {
            Self::Scalar(scalar) => Layout::of(&scalar.ty()),
            Self::Ref(_) | Self::MutRef(_) => Layout::of(&Ty::SharedRef(Box::new(Ty::Bool))),
            Self::Capped(inner, _) => inner.layout(),
            Self::Bytes => Layout::of(&Ty::Slice(Box::new(Ty::Int(crate::scalar::IntTy::U8)))),
            Self::Record {
                union,
                fields: members,
            } => {
                let layouts = fields(members.iter().map(|(_, ty)| ty).collect())?;
                if *union {
                    Layout::union(layouts)
                } else {
                    Layout::record(layouts)
                }
            }
            // A class without fields is a resource class (no data
            // declaration): its values are runtime handles.
            Self::Class(class) if class.fields.is_empty() && !class.destructor => {
                Layout::of(&Ty::Resource(String::new(), Default::default()))
            }
            Self::Class(class) => {
                Layout::record(fields(class.fields.iter().map(|(_, ty, _)| ty).collect())?)
            }
        }
    }

    /// Parse a whole canonical type string. Well-formed J1 v2 forms outside
    /// the slice (references, containers, foreign or modified classes) are
    /// unsupported. `Ok(None)` means it names a class of this module that
    /// has not been resolved yet.
    fn parse(s: &[u8], allow_void: bool, classes: &Classes) -> Res<Option<Self>> {
        if allow_void && s == b"void" {
            return Ok(Some(Self::Scalar(Scalar::Void)));
        }
        let mut parser = ShapeParser {
            s,
            at: 0,
            classes,
            missing: false,
        };
        let shape = match parser.ty(0) {
            Err(_) if parser.missing => return Ok(None),
            result => result?,
        };
        if parser.at != s.len() {
            return malformed("trailing bytes in a type expression");
        }
        Ok(Some(shape))
    }

    /// Parse a parameter or result type: a shared or exclusive reference
    /// may wrap the whole type once or be a direct field of a transparent
    /// record; slices other than `&[u8]` are outside the slice.
    fn parse_signature(s: &[u8], allow_void: bool, classes: &Classes) -> Res<Self> {
        let shape = Self::parse_known(s, allow_void, classes)?;
        if !shape.placed(true) {
            return unsupported(
                "references only wrap a whole signature type or a transparent record field",
            );
        }
        Ok(shape)
    }

    /// Parse a type string whose classes must all be known already.
    fn parse_known(s: &[u8], allow_void: bool, classes: &Classes) -> Res<Self> {
        match Self::parse(s, allow_void, classes)? {
            Some(shape) => Ok(shape),
            None => semantic("a type names a class without a type record"),
        }
    }
}

/// The classes of the interface being read, by canonical identity.
#[derive(Default)]
struct Classes {
    module: Vec<u8>,
    known: std::collections::BTreeMap<Vec<u8>, Shape>,
    /// Canonical identities of this module's concept records.
    concepts: std::collections::BTreeSet<Vec<u8>>,
    /// Public classes and concepts of the supplied dependency interfaces.
    foreign: std::collections::BTreeMap<Vec<u8>, Shape>,
    foreign_concepts: std::collections::BTreeSet<Vec<u8>>,
    /// Modules whose interfaces are supplied, and those the header expects.
    provided: std::collections::BTreeSet<Vec<u8>>,
    expected: std::collections::BTreeSet<Vec<u8>>,
}

impl Classes {
    /// Another module's class or concept that is not supplied: a module the
    /// header does not expect, or one whose supplied interface lacks the
    /// name, is a mismatch; an expected module without its interface is
    /// outside the slice.
    fn absent<T>(&self, word: &[u8], what: &str) -> Res<T> {
        let module = (0..word.len().saturating_sub(1))
            .rev()
            .find(|&i| &word[i..i + 2] == b"::")
            .map_or(&word[..0], |i| &word[..i]);
        let word = String::from_utf8_lossy(word);
        if self.provided.contains(module) {
            return semantic(format!(
                "{what} '{word}' is not public in its dependency interface"
            ));
        }
        if !self.expected.contains(module) {
            return semantic(format!("{what} '{word}' belongs to no expected dependency"));
        }
        unsupported(format!(
            "{what} '{word}' of a dependency without its interface"
        ))
    }

    /// `<module>::<Name>` of this module, as opposed to another module.
    fn own(&self, word: &[u8]) -> bool {
        word.len() > self.module.len() + 2
            && word.starts_with(&self.module)
            && &word[self.module.len()..self.module.len() + 2] == b"::"
            && !word[self.module.len() + 2..].contains(&b':')
    }
}

struct ShapeParser<'a> {
    s: &'a [u8],
    at: usize,
    classes: &'a Classes,
    missing: bool,
}

impl ShapeParser<'_> {
    /// A `::`-separated path whose first segment may be a dependency package
    /// `dep:<alias>[/<alias>...]`; returns its segment count, or 0 when a
    /// segment is not an identifier.
    fn path(&mut self) -> usize {
        let mut segments = 0;
        if self.s[self.at..].starts_with(b"dep:") {
            self.at += 4;
            loop {
                if !is_ident(self.ident()) {
                    return 0;
                }
                if self.s.get(self.at) != Some(&b'/') {
                    break;
                }
                self.at += 1;
            }
            if !self.s[self.at..].starts_with(b"::") {
                return 0;
            }
            self.at += 2;
            segments = 1;
        }
        loop {
            if !is_ident(self.ident()) {
                return 0;
            }
            segments += 1;
            if !self.s[self.at..].starts_with(b"::") {
                return segments;
            }
            self.at += 2;
        }
    }

    fn ident(&mut self) -> &[u8] {
        let start = self.at;
        while self
            .s
            .get(self.at)
            .is_some_and(|b| b.is_ascii_alphanumeric() || *b == b'_')
        {
            self.at += 1;
        }
        &self.s[start..self.at]
    }

    fn ty(&mut self, depth: usize) -> Res<Shape> {
        if depth > SHAPE_DEPTH {
            return unsupported("type expression nests too deeply");
        }
        let rest = &self.s[self.at..];
        if rest.starts_with(b"union{") {
            self.at += 6;
            return self.record(true, depth);
        }
        if rest.starts_with(b"{") {
            self.at += 1;
            return self.record(false, depth);
        }
        if rest.starts_with(b"&[u8]") {
            self.at += 5;
            return Ok(Shape::Bytes);
        }
        if rest.starts_with(b"&[") || rest.starts_with(b"&mut [") {
            return unsupported("slices other than &[u8] are outside resource-v1");
        }
        if rest.starts_with(b"&mut ") {
            self.at += 5;
            return Ok(Shape::MutRef(Box::new(self.ty(depth + 1)?)));
        }
        if rest.starts_with(b"&") {
            self.at += 1;
            return Ok(Shape::Ref(Box::new(self.ty(depth + 1)?)));
        }
        let start = self.at;
        let segments = self.path();
        if segments == 0 {
            return malformed("invalid type expression");
        }
        let word = &self.s[start..self.at];
        if segments == 1 {
            if let Some(scalar) = Scalar::parse(word, false) {
                return Ok(Shape::Scalar(scalar));
            }
            return unsupported(format!(
                "type '{}' is outside aggregate-v1",
                String::from_utf8_lossy(word)
            ));
        }
        let found = (self.classes.known.get(word)).or_else(|| self.classes.foreign.get(word));
        let Some(class) = found.cloned() else {
            if self.classes.own(word) {
                self.missing = true;
                return semantic("class without a type record");
            }
            return self.classes.absent(word, "class");
        };
        if self.s.get(self.at) != Some(&b' ') {
            return Ok(class);
        }
        let mut caps: Vec<(Vec<u8>, bool)> = Vec::new();
        while self.s.get(self.at) == Some(&b' ') {
            let consumed = match self.s.get(self.at + 1) {
                Some(b'+') => false,
                Some(b'~') => true,
                _ => return malformed("invalid capability modifier"),
            };
            self.at += 2;
            let start = self.at;
            let segments = self.path();
            if segments == 0 {
                return malformed("invalid capability modifier");
            }
            if segments < 2 {
                return malformed("a capability modifier needs a canonical concept identity");
            }
            let concept = self.s[start..self.at].to_vec();
            if caps.last().is_some_and(|(last, _)| *last >= concept) {
                return malformed("capability modifiers not strictly sorted");
            }
            caps.push((concept, consumed));
        }
        for (concept, _) in &caps {
            if !self.classes.concepts.contains(concept)
                && !self.classes.foreign_concepts.contains(concept)
            {
                if self.classes.own(concept) {
                    return semantic("a capability names no concept record");
                }
                return self.classes.absent(concept, "concept");
            }
        }
        Ok(Shape::Capped(Box::new(class), caps))
    }

    fn record(&mut self, union: bool, depth: usize) -> Res<Shape> {
        let mut fields: Vec<(Vec<u8>, Shape)> = Vec::new();
        if self.s.get(self.at) == Some(&b'}') {
            self.at += 1;
            return Ok(Shape::Record { union, fields });
        }
        loop {
            let name = self.ident().to_vec();
            if !is_ident(&name) || self.s.get(self.at) != Some(&b':') {
                return malformed("invalid shape field");
            }
            if fields.iter().any(|(seen, _)| *seen == name) {
                return malformed("repeated shape field");
            }
            self.at += 1;
            let ty = self.ty(depth + 1)?;
            fields.push((name, ty));
            match self.s.get(self.at) {
                Some(b',') => self.at += 1,
                Some(b'}') => {
                    self.at += 1;
                    return Ok(Shape::Record { union, fields });
                }
                _ => return malformed("unterminated shape"),
            }
        }
    }
}

// ---------- Bundle input ----------

#[derive(Clone, Copy, PartialEq, Eq)]
enum Mode {
    Emit,
    Check,
}

#[derive(Clone, PartialEq, Eq, Debug)]
struct Target {
    abi: Vec<u8>,
    endian: Vec<u8>,
    layout: Vec<u8>,
    ptr_bits: u64,
}

#[derive(Clone, PartialEq, Eq, Debug)]
struct Dep {
    module: Vec<u8>,
    sha256: Vec<u8>,
}

struct Bundle {
    mode: Mode,
    package: Vec<u8>,
    module: Vec<u8>,
    spec: Vec<u8>,
    target: Target,
    graph: Vec<u8>,
    tool: Vec<u8>,
    trust: Vec<u8>,
    manifest: Vec<u8>,
    deps: Vec<Dep>,
    /// Dependency package aliases of the module's source, mapped to their
    /// canonical packages (`EXPECT_ALIAS`); `root` is the module's own.
    aliases: Vec<(Vec<u8>, Vec<u8>)>,
    /// Canonical `.cappui` bytes supplied for some expected dependencies
    /// (`DEP_INTERFACE`), by dependency module.
    provided: Vec<(Vec<u8>, Vec<u8>)>,
    source: Vec<u8>,
    source_sha: Vec<u8>,
    interface: Vec<u8>,
    /// `None` when the request explicitly carries no check record.
    check: Option<Vec<u8>>,
}

struct Reader<'a> {
    raw: &'a [u8],
    at: usize,
}

impl<'a> Reader<'a> {
    fn line(&mut self) -> Res<&'a [u8]> {
        let rest = &self.raw[self.at..];
        let Some(end) = rest.iter().position(|b| *b == b'\n') else {
            return malformed("bundle line without LF");
        };
        self.at += end + 1;
        Ok(&rest[..end])
    }

    /// `len` payload bytes followed by one LF.
    fn block(&mut self, len: usize) -> Res<Vec<u8>> {
        let end = self.at.checked_add(len).filter(|end| *end < self.raw.len());
        let Some(end) = end.filter(|end| self.raw[*end] == b'\n') else {
            return malformed("bundle payload length does not match");
        };
        let payload = self.raw[self.at..end].to_vec();
        self.at = end + 1;
        Ok(payload)
    }
}

fn number(field: &[u8]) -> Res<usize> {
    if field.is_empty() || field.len() > 9 || !field.iter().all(u8::is_ascii_digit) {
        return malformed("bundle length is not a decimal number");
    }
    Ok(field.iter().fold(0, |n, b| n * 10 + usize::from(b - b'0')))
}

fn set_once<T>(slot: &mut Option<T>, value: T) -> Res<()> {
    if slot.replace(value).is_some() {
        return malformed("repeated bundle field");
    }
    Ok(())
}

impl Bundle {
    fn read(raw: &[u8]) -> Res<Self> {
        let mut reader = Reader { raw, at: 0 };
        if reader.line()? != b"CAPPU-INTERFACE-BUNDLE 1" {
            return malformed("unknown bundle header");
        }
        let mut mode = None;
        let (mut package, mut module, mut spec, mut target) = (None, None, None, None);
        let (mut graph, mut tool, mut trust, mut manifest) = (None, None, None, None);
        let (mut source, mut source_sha, mut interface, mut check) = (None, None, None, None);
        let mut deps: Vec<Dep> = Vec::new();
        let mut provided = Vec::new();
        let mut aliases: Vec<(Vec<u8>, Vec<u8>)> = Vec::new();
        // A `DEP_INTERFACE` block belongs to the `EXPECT_DEP` right before it.
        let mut after_dep = false;
        loop {
            let line = reader.line()?;
            let fields: Vec<&[u8]> = line.split(|b| *b == b' ').collect();
            let follows_dep = std::mem::take(&mut after_dep);
            match fields.as_slice() {
                [b"END"] => break,
                [b"MODE", value] => {
                    let value = match *value {
                        b"EMIT" => Mode::Emit,
                        b"CHECK" => Mode::Check,
                        _ => return malformed("unknown bundle mode"),
                    };
                    set_once(&mut mode, value)?;
                }
                [b"EXPECT_TARGET", abi, endian, layout, ptr_bits] => {
                    let lengths = [number(abi)?, number(endian)?, number(layout)?];
                    let ptr_bits = number(ptr_bits)? as u64;
                    let value = Target {
                        abi: reader.block(lengths[0])?,
                        endian: reader.block(lengths[1])?,
                        layout: reader.block(lengths[2])?,
                        ptr_bits,
                    };
                    set_once(&mut target, value)?;
                }
                [b"EXPECT_DEP", module_len, sha_len] => {
                    let (module_len, sha_len) = (number(module_len)?, number(sha_len)?);
                    let dep = Dep {
                        module: reader.block(module_len)?,
                        sha256: reader.block(sha_len)?,
                    };
                    if !is_module(&dep.module) || !is_sha(&dep.sha256) {
                        return malformed("invalid expected dependency");
                    }
                    deps.push(dep);
                    after_dep = true;
                }
                [b"EXPECT_ALIAS", alias_len, package_len] => {
                    let (alias_len, package_len) = (number(alias_len)?, number(package_len)?);
                    let alias = reader.block(alias_len)?;
                    let package = reader.block(package_len)?;
                    if !is_ident(&alias) || alias == b"root" || !is_package(&package) {
                        return malformed("invalid expected package alias");
                    }
                    if aliases.iter().any(|(known, _)| *known == alias) {
                        return malformed("repeated expected package alias");
                    }
                    aliases.push((alias, package));
                }
                [b"DEP_INTERFACE", len] => {
                    let (true, Some(dep)) = (follows_dep, deps.last()) else {
                        return malformed("DEP_INTERFACE does not follow its EXPECT_DEP");
                    };
                    let module = dep.module.clone();
                    provided.push((module, reader.block(number(len)?)?));
                }
                [b"CHECK_RECORD", present, len] => {
                    let len = number(len)?;
                    let value = match *present {
                        b"1" => Some(reader.block(len)?),
                        b"0" if len == 0 => {
                            reader.block(0)?;
                            None
                        }
                        _ => return malformed("invalid CHECK_RECORD presence"),
                    };
                    set_once(&mut check, value)?;
                }
                [tag, len] => {
                    let slot = match *tag {
                        b"EXPECT_PKG" => &mut package,
                        b"EXPECT_MOD" => &mut module,
                        b"EXPECT_SPEC" => &mut spec,
                        b"EXPECT_GRAPH" => &mut graph,
                        b"EXPECT_TOOL" => &mut tool,
                        b"EXPECT_TRUST" => &mut trust,
                        b"EXPECT_MANIFEST_SHA" => &mut manifest,
                        b"EXPECT_SOURCE_SHA" => &mut source_sha,
                        b"SOURCE" => &mut source,
                        b"INTERFACE" => &mut interface,
                        _ => return malformed("unknown bundle field"),
                    };
                    let len = number(len)?;
                    let value = reader.block(len)?;
                    set_once(slot, value)?;
                }
                _ => return malformed("unknown bundle line"),
            }
        }
        if reader.at != raw.len() {
            return malformed("trailing bytes after END");
        }
        let Some(mode) = mode else {
            return malformed("bundle mode missing");
        };
        let (Some(package), Some(module), Some(spec), Some(target)) =
            (package, module, spec, target)
        else {
            return malformed("bundle identity fields missing");
        };
        let (Some(graph), Some(tool), Some(trust), Some(manifest)) = (graph, tool, trust, manifest)
        else {
            return malformed("bundle provenance fields missing");
        };
        let (source, source_sha, interface, check) = match mode {
            Mode::Emit => match (source, source_sha, interface, check) {
                (Some(source), None, None, None) => (source, Vec::new(), Vec::new(), None),
                _ => return malformed("EMIT takes exactly SOURCE"),
            },
            Mode::Check => match (source, source_sha, interface, check) {
                (None, Some(sha), Some(interface), Some(check)) => {
                    if !is_sha(&sha) {
                        return malformed("invalid expected source digest");
                    }
                    (Vec::new(), sha, interface, check)
                }
                _ => return malformed("CHECK takes EXPECT_SOURCE_SHA, INTERFACE and CHECK_RECORD"),
            },
        };
        if !is_package(&package)
            || module_package(&module) != Some(package.as_slice())
            || !is_sha(&graph)
            || !is_sha(&manifest)
        {
            return malformed("invalid expected identity or digest");
        }
        deps.sort_by(|a, b| a.module.cmp(&b.module));
        if deps.windows(2).any(|pair| pair[0].module == pair[1].module) {
            return malformed("repeated expected dependency");
        }
        Ok(Self {
            mode,
            package,
            module,
            spec,
            target,
            graph,
            tool,
            trust,
            manifest,
            deps,
            aliases,
            provided,
            source,
            source_sha,
            interface,
            check,
        })
    }
}

// ---------- Strict canonical compact JSON ----------

#[derive(Debug, PartialEq)]
enum Json {
    Null,
    Bool(bool),
    Int(i64),
    Str(Vec<u8>),
    Arr(Vec<Json>),
    /// Keys are unique and strictly ascending by byte value.
    Obj(Vec<(Vec<u8>, Json)>),
}

struct JsonParser<'a> {
    s: &'a [u8],
    at: usize,
    depth: usize,
}

/// Parse one JSON value spanning all of `s`, with no whitespace, keys in
/// strictly ascending byte order, only printable-ASCII strings with the `\"`
/// and `\\` escapes, and canonical decimal integers.
fn parse_json(s: &[u8]) -> Option<Json> {
    let mut parser = JsonParser { s, at: 0, depth: 0 };
    let value = parser.value()?;
    (parser.at == s.len()).then_some(value)
}

impl JsonParser<'_> {
    fn peek(&self) -> Option<u8> {
        self.s.get(self.at).copied()
    }

    fn eat(&mut self, byte: u8) -> bool {
        let found = self.peek() == Some(byte);
        if found {
            self.at += 1;
        }
        found
    }

    fn literal(&mut self, text: &[u8], value: Json) -> Option<Json> {
        self.s[self.at..].starts_with(text).then(|| {
            self.at += text.len();
            value
        })
    }

    fn value(&mut self) -> Option<Json> {
        match self.peek()? {
            b'{' => self.nested(Self::object),
            b'[' => self.nested(Self::array),
            b'"' => self.string().map(Json::Str),
            b'-' | b'0'..=b'9' => self.integer().map(Json::Int),
            b't' => self.literal(b"true", Json::Bool(true)),
            b'f' => self.literal(b"false", Json::Bool(false)),
            b'n' => self.literal(b"null", Json::Null),
            _ => None,
        }
    }

    fn nested(&mut self, parse: fn(&mut Self) -> Option<Json>) -> Option<Json> {
        self.depth += 1;
        if self.depth > 16 {
            return None;
        }
        let value = parse(self);
        self.depth -= 1;
        value
    }

    fn object(&mut self) -> Option<Json> {
        self.at += 1;
        let mut fields: Vec<(Vec<u8>, Json)> = Vec::new();
        if self.eat(b'}') {
            return Some(Json::Obj(fields));
        }
        loop {
            let key = self.string()?;
            if fields.last().is_some_and(|(previous, _)| *previous >= key) {
                return None;
            }
            if !self.eat(b':') {
                return None;
            }
            let value = self.value()?;
            fields.push((key, value));
            if self.eat(b'}') {
                return Some(Json::Obj(fields));
            }
            if !self.eat(b',') {
                return None;
            }
        }
    }

    fn array(&mut self) -> Option<Json> {
        self.at += 1;
        let mut items = Vec::new();
        if self.eat(b']') {
            return Some(Json::Arr(items));
        }
        loop {
            items.push(self.value()?);
            if self.eat(b']') {
                return Some(Json::Arr(items));
            }
            if !self.eat(b',') {
                return None;
            }
        }
    }

    fn string(&mut self) -> Option<Vec<u8>> {
        if !self.eat(b'"') {
            return None;
        }
        let mut out = Vec::new();
        loop {
            let b = self.peek()?;
            self.at += 1;
            match b {
                b'"' => return Some(out),
                b'\\' => {
                    let escaped = self.peek()?;
                    if escaped != b'"' && escaped != b'\\' {
                        return None;
                    }
                    self.at += 1;
                    out.push(escaped);
                }
                0x20..=0x7e => out.push(b),
                _ => return None,
            }
        }
    }

    fn integer(&mut self) -> Option<i64> {
        let negative = self.eat(b'-');
        let start = self.at;
        while self.peek().is_some_and(|b| b.is_ascii_digit()) {
            self.at += 1;
        }
        let digits = &self.s[start..self.at];
        let canonical = match digits {
            [] => false,
            [b'0'] => !negative,
            [first, ..] => *first != b'0' && digits.len() <= 18,
        };
        if !canonical || matches!(self.peek(), Some(b'.' | b'e' | b'E')) {
            return None;
        }
        let magnitude = digits
            .iter()
            .fold(0i64, |n, b| n * 10 + i64::from(b - b'0'));
        Some(if negative { -magnitude } else { magnitude })
    }
}

/// The values of an object whose keys are exactly `keys` (already sorted).
fn fields<'j>(json: &'j Json, keys: &[&str]) -> Option<Vec<&'j Json>> {
    let Json::Obj(fields) = json else {
        return None;
    };
    (fields.len() == keys.len()
        && fields
            .iter()
            .zip(keys)
            .all(|((key, _), expected)| key == expected.as_bytes()))
    .then(|| fields.iter().map(|(_, value)| value).collect())
}

fn field<'j>(json: &'j Json, key: &str) -> Option<&'j Json> {
    let Json::Obj(fields) = json else {
        return None;
    };
    fields
        .iter()
        .find(|(name, _)| name == key.as_bytes())
        .map(|(_, value)| value)
}

fn string(json: &Json) -> Option<&[u8]> {
    match json {
        Json::Str(s) => Some(s),
        _ => None,
    }
}

fn digest(json: &Json) -> Option<&[u8]> {
    string(json).filter(|s| is_sha(s))
}

fn nonempty_string(json: &Json) -> Option<&[u8]> {
    string(json).filter(|s| !s.is_empty())
}

fn target(json: &Json) -> Option<Target> {
    let [abi, endian, layout, ptr_bits] = fields(json, &["abi", "endian", "layout", "ptr_bits"])?
        .try_into()
        .ok()?;
    let Json::Int(ptr_bits) = ptr_bits else {
        return None;
    };
    Some(Target {
        abi: nonempty_string(abi)?.to_vec(),
        endian: nonempty_string(endian)?.to_vec(),
        layout: nonempty_string(layout)?.to_vec(),
        ptr_bits: u64::try_from(*ptr_bits).ok().filter(|bits| *bits > 0)?,
    })
}

/// A `deps` array: valid modules and digests, strictly ascending by module.
fn deps(json: &Json) -> Option<Vec<Dep>> {
    let Json::Arr(items) = json else {
        return None;
    };
    let mut deps: Vec<Dep> = Vec::new();
    for item in items {
        let [module, sha256] = fields(item, &["module", "sha256"])?.try_into().ok()?;
        let dep = Dep {
            module: string(module).filter(|m| is_module(m))?.to_vec(),
            sha256: string(sha256).filter(|s| is_sha(s))?.to_vec(),
        };
        if deps
            .last()
            .is_some_and(|previous| previous.module >= dep.module)
        {
            return None;
        }
        deps.push(dep);
    }
    Some(deps)
}

/// An empty summary array; a non-empty one is outside `scalar-v1`.
fn empty_summary(json: &Json, line: usize, name: &str) -> Res<()> {
    match json {
        Json::Arr(items) if items.is_empty() => Ok(()),
        Json::Arr(_) => unsupported(format!(
            "line {line}: non-empty '{name}' is outside this Stage 0 slice"
        )),
        _ => malformed(format!("line {line}: '{name}' must be an array")),
    }
}

// ---------- The interface model and its canonical bytes ----------

#[derive(PartialEq, Debug)]
struct Export {
    name: Vec<u8>,
    params: Vec<Shape>,
    ret: Shape,
    borrows: Vec<Borrow>,
    ownership: Vec<Ownership>,
    writes: Writes,
}

/// A J1 v2 `writes` list (§4.2). Without a `&mut` parameter there are no
/// writes, so the default is kept only for functions with one.
#[derive(PartialEq, Debug)]
enum Writes {
    Default,
    /// Canonical `(param, field path)` entries: strictly increasing, none
    /// covered by an earlier one; `[]` is no writes.
    Paths(Vec<(usize, Vec<usize>)>),
}

/// Where the capabilities a leaf keeps go: a leaf of the result or a leaf
/// of an exclusive parameter's storage (Stage 0 `Destination`).
#[derive(Clone, PartialEq, Eq, PartialOrd, Ord, Debug)]
enum Dest {
    Return(Vec<PathStep>),
    /// Disjoint members of one tagged result, in path order.
    Cases(Vec<Vec<PathStep>>),
    Storage {
        param: usize,
        path: Vec<PathStep>,
    },
}

/// A J1 v2 path step. The derived order (fields before variants; a variant
/// by tag, payload, value, member) is Stage 0's `ownership::Step` order.
#[derive(Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Debug)]
enum PathStep {
    Field(usize),
    Variant {
        tag: usize,
        payload: usize,
        value: i128,
        member: usize,
    },
}

fn field_path(path: &[usize]) -> Vec<PathStep> {
    path.iter().map(|i| PathStep::Field(*i)).collect()
}

/// Whether two inputs are different members of one tagged value.
fn disjoint_cases(a: &[PathStep], b: &[PathStep]) -> bool {
    matches!((a.first(), b.first()),
        (Some(PathStep::Variant { tag: at, payload: ap, member: am, .. }),
         Some(PathStep::Variant { tag: bt, payload: bp, member: bm, .. }))
        if at == bt && ap == bp && am != bm)
}

fn tagged_path(path: &[PathStep]) -> bool {
    path.iter()
        .any(|step| matches!(step, PathStep::Variant { .. }))
}

/// One linear input leaf of a J1 v2 `ownership` summary: canonical
/// concepts consumed there and the destination of the rest.
#[derive(Clone, PartialEq, Eq, Debug)]
struct Ownership {
    param: usize,
    path: Vec<PathStep>,
    consumed: Vec<Vec<u8>>,
    dest: Option<Dest>,
}

fn put_path(out: &mut Vec<u8>, path: &[PathStep]) {
    out.push(b'[');
    for (i, step) in path.iter().enumerate() {
        if i > 0 {
            out.push(b',');
        }
        let text = match step {
            PathStep::Field(i) => format!("{{\"i\":{i},\"k\":\"field\"}}"),
            PathStep::Variant {
                tag,
                payload,
                value,
                member,
            } => format!(
                "{{\"k\":\"variant\",\"member\":{member},\"payload\":{payload},\"tag\":{tag},\"value\":{value}}}"
            ),
        };
        out.extend_from_slice(text.as_bytes());
    }
    out.push(b']');
}

fn put_ownership(out: &mut Vec<u8>, entries: &[Ownership]) {
    out.push(b'[');
    for (i, entry) in entries.iter().enumerate() {
        if i > 0 {
            out.push(b',');
        }
        out.extend_from_slice(b"{\"consumed\":[");
        for (j, concept) in entry.consumed.iter().enumerate() {
            if j > 0 {
                out.push(b',');
            }
            put_str(out, concept);
        }
        out.extend_from_slice(b"],\"dest\":");
        match &entry.dest {
            None => out.extend_from_slice(b"null"),
            Some(Dest::Return(path)) => {
                out.extend_from_slice(b"{\"kind\":\"return\",\"path\":");
                put_path(out, path);
                out.push(b'}');
            }
            Some(Dest::Cases(paths)) => {
                out.extend_from_slice(b"{\"kind\":\"return_cases\",\"paths\":[");
                for (j, path) in paths.iter().enumerate() {
                    if j > 0 {
                        out.push(b',');
                    }
                    put_path(out, path);
                }
                out.extend_from_slice(b"]}");
            }
            Some(Dest::Storage { param, path }) => {
                out.extend_from_slice(
                    format!("{{\"kind\":\"storage\",\"param\":{param},\"path\":").as_bytes(),
                );
                put_path(out, path);
                out.push(b'}');
            }
        }
        out.extend_from_slice(
            format!(",\"input_param\":{},\"input_path\":", entry.param).as_bytes(),
        );
        put_path(out, &entry.path);
        out.push(b'}');
    }
    out.push(b']');
}

/// A J1 v2 step list of field and variant steps; Stage 0 has no option
/// or heap payloads in interfaces yet.
fn read_path(json: &Json, number: usize) -> Res<Vec<PathStep>> {
    let Json::Arr(steps) = json else {
        return malformed(format!("line {number}: a path must be an array"));
    };
    let mut path = Vec::new();
    for step in steps {
        match field(step, "k").and_then(string) {
            Some(b"field") => {
                let Some(i) = fields(step, &["i", "k"]).and_then(|values| int(values[0])) else {
                    return malformed(format!("line {number}: invalid field step"));
                };
                path.push(PathStep::Field(i));
            }
            Some(b"variant") => {
                let parts = fields(step, &["k", "member", "payload", "tag", "value"]);
                let step = parts.and_then(|values| {
                    let Json::Int(value) = values[4] else {
                        return None;
                    };
                    Some(PathStep::Variant {
                        tag: int(values[3])?,
                        payload: int(values[2])?,
                        value: i128::from(*value),
                        member: int(values[1])?,
                    })
                });
                let Some(step) = step else {
                    return malformed(format!("line {number}: invalid variant step"));
                };
                path.push(step);
            }
            Some(b"some" | b"heap" | b"elements") => {
                return unsupported(format!(
                    "line {number}: only field steps are supported by Stage 0 here"
                ))
            }
            _ => return malformed(format!("line {number}: invalid path step")),
        }
    }
    Ok(path)
}

/// The form of an `ownership` list; meaning is checked by
/// [`check_ownership`].
fn read_ownership(json: &Json, number: usize) -> Res<Vec<Ownership>> {
    let Json::Arr(items) = json else {
        return malformed(format!("line {number}: 'ownership' must be an array"));
    };
    let bad = || malformed(format!("line {number}: invalid ownership entry"));
    let mut entries: Vec<Ownership> = Vec::new();
    for item in items {
        let Some([consumed, dest, param, path]) =
            fields(item, &["consumed", "dest", "input_param", "input_path"])
                .and_then(|values| <[&Json; 4]>::try_from(values).ok())
        else {
            return bad();
        };
        let Json::Arr(names) = consumed else {
            return bad();
        };
        let mut concepts: Vec<Vec<u8>> = Vec::new();
        for name in names {
            let Some(name) = nonempty_string(name) else {
                return bad();
            };
            if concepts.last().is_some_and(|last| last.as_slice() >= name) {
                return malformed(format!(
                    "line {number}: consumed capabilities not strictly sorted"
                ));
            }
            concepts.push(name.to_vec());
        }
        let Some(param) = int(param) else {
            return bad();
        };
        let path = read_path(path, number)?;
        let dest = match dest {
            Json::Null => None,
            dest => match field(dest, "kind").and_then(string) {
                Some(b"return") => match fields(dest, &["kind", "path"]) {
                    Some(values) => Some(Dest::Return(read_path(values[1], number)?)),
                    None => return bad(),
                },
                Some(b"storage") => match fields(dest, &["kind", "param", "path"]) {
                    Some(values) => {
                        let Some(param) = int(values[1]) else {
                            return bad();
                        };
                        Some(Dest::Storage {
                            param,
                            path: read_path(values[2], number)?,
                        })
                    }
                    None => return bad(),
                },
                Some(b"return_cases") => match fields(dest, &["kind", "paths"]) {
                    Some(values) => {
                        let Json::Arr(items) = values[1] else {
                            return bad();
                        };
                        let mut paths: Vec<Vec<PathStep>> = Vec::new();
                        for item in items {
                            let path = read_path(item, number)?;
                            if paths.last().is_some_and(|last| *last >= path) {
                                return malformed(format!(
                                    "line {number}: return cases not strictly sorted"
                                ));
                            }
                            paths.push(path);
                        }
                        if paths.len() < 2 {
                            return malformed(format!(
                                "line {number}: return cases need at least two paths"
                            ));
                        }
                        Some(Dest::Cases(paths))
                    }
                    None => return bad(),
                },
                _ => return bad(),
            },
        };
        let entry = Ownership {
            param,
            path,
            consumed: concepts,
            dest,
        };
        if entries
            .last()
            .is_some_and(|last| (last.param, &last.path) >= (entry.param, &entry.path))
        {
            return malformed(format!(
                "line {number}: ownership entries not strictly sorted"
            ));
        }
        entries.push(entry);
    }
    Ok(entries)
}

/// The entries are exactly the linear leaves of the by-value parameters
/// and of the exclusive parameters they name (storage parameters), as
/// Stage 0 enumerates its contract. Each leaf consumes capabilities it
/// carries, its `~` ones included; a fully consumed leaf has no
/// destination, and the rest go to one unclaimed leaf of the result or of
/// a storage parameter with the same class and exactly the remaining
/// capabilities. `~` belongs to a whole by-value parameter only.
fn check_ownership(export: &Export, number: usize) -> Res<()> {
    let wrong = |message: &str| semantic(format!("line {number}: {message}"));
    let placed = |param: &Shape| match param {
        Shape::Capped(inner, _) => inner.consumes(),
        param => param.consumes(),
    };
    if export.ret.consumes() || export.params.iter().any(placed) {
        return wrong("only by-value parameters consume capabilities");
    }
    let storage: std::collections::BTreeSet<usize> = export
        .ownership
        .iter()
        .flat_map(|entry| {
            let dest = match &entry.dest {
                Some(Dest::Storage { param, .. }) => Some(*param),
                _ => None,
            };
            [Some(entry.param), dest]
        })
        .flatten()
        .filter(|param| matches!(export.params.get(*param), Some(Shape::MutRef(_))))
        .collect();
    let mut expected = Vec::new();
    for (index, param) in export.params.iter().enumerate() {
        let value = match param {
            Shape::MutRef(inner) if storage.contains(&index) => &**inner,
            Shape::MutRef(_) | Shape::Ref(_) | Shape::Bytes => continue,
            value => value,
        };
        let mut found = Vec::new();
        value.leaves(&mut Vec::new(), &mut found)?;
        found.sort_by(|a, b| a.0.cmp(&b.0));
        if matches!(param, Shape::MutRef(_)) && found.iter().any(|(path, _)| tagged_path(path)) {
            return unsupported(format!(
                "line {number}: conditional ownership of borrowed tagged storage is not supported"
            ));
        }
        if expected.len() + found.len() > 256 {
            return unsupported(format!(
                "line {number}: ownership summary exceeds 256 linear leaves"
            ));
        }
        expected.extend(found.into_iter().map(|(path, leaf)| (index, path, leaf)));
    }
    let listed = expected.len() == export.ownership.len()
        && expected
            .iter()
            .zip(&export.ownership)
            .all(|((param, path, _), entry)| *param == entry.param && *path == entry.path);
    if !listed {
        return wrong("ownership entries differ from the linear leaves of the parameters");
    }
    // Each claimed result or storage leaf, with the inputs claiming it:
    // only different members of one tagged parameter may share it.
    let mut claimed: std::collections::BTreeMap<Dest, Vec<(usize, &[PathStep])>> =
        Default::default();
    for ((_, _, leaf), entry) in expected.iter().zip(&export.ownership) {
        let Shape::Capped(class, caps) = leaf else {
            unreachable!("leaves are capped classes")
        };
        if !entry
            .consumed
            .iter()
            .all(|concept| caps.iter().any(|(name, _)| name == concept))
        {
            return wrong("a leaf consumes a capability it does not carry");
        }
        if caps
            .iter()
            .any(|(name, tilde)| *tilde && !entry.consumed.contains(name))
        {
            return wrong("a '~' capability must be consumed at its leaf");
        }
        let remaining: Vec<&Vec<u8>> = caps
            .iter()
            .map(|(name, _)| name)
            .filter(|name| !entry.consumed.contains(name))
            .collect();
        let Some(dest) = &entry.dest else {
            if !remaining.is_empty() {
                return wrong("unconsumed capabilities need a destination");
            }
            if tagged_path(&entry.path) {
                return unsupported(format!(
                    "line {number}: a tagged input must be routed to the result"
                ));
            }
            continue;
        };
        if remaining.is_empty() {
            return wrong("a fully consumed leaf has no destination");
        }
        let (targets, keys): (Vec<_>, Vec<Dest>) = match dest {
            Dest::Return(path) => (vec![export.ret.at(path)?], vec![dest.clone()]),
            Dest::Cases(paths) => {
                let disjoint = paths
                    .iter()
                    .enumerate()
                    .all(|(i, a)| paths[i + 1..].iter().all(|b| disjoint_cases(a, b)));
                if !disjoint {
                    return wrong("return cases must be different members of one tagged result");
                }
                (
                    paths
                        .iter()
                        .map(|path| export.ret.at(path))
                        .collect::<Res<_>>()?,
                    paths
                        .iter()
                        .map(|path| Dest::Return(path.clone()))
                        .collect(),
                )
            }
            Dest::Storage { param, path } => match export.params.get(*param) {
                Some(Shape::MutRef(inner)) => (vec![inner.at(path)?], vec![dest.clone()]),
                _ => return wrong("a storage destination needs an exclusive parameter"),
            },
        };
        // Stage 0's case scope (`Leaf::validate_case_scope`): a tagged
        // input or output keeps every capability and routes between an
        // owned untagged end and a tagged one; storage is never tagged.
        let tagged_input = tagged_path(&entry.path);
        let tagged_output = keys.iter().any(|key| match key {
            Dest::Return(path) => tagged_path(path),
            _ => false,
        });
        let tagged_storage = matches!(dest, Dest::Storage { path, .. } if tagged_path(path));
        let borrowed = matches!(export.params[entry.param], Shape::MutRef(_));
        let returns = !matches!(dest, Dest::Storage { .. });
        if tagged_storage
            || (tagged_input || tagged_output)
                && (borrowed
                    || tagged_input && (tagged_output || !entry.consumed.is_empty() || !returns))
        {
            return unsupported(format!(
                "line {number}: tagged ownership routes require fixed owned leaves and at most one tagged endpoint"
            ));
        }
        for target in targets {
            let same = matches!(target, Some(Shape::Capped(to, kept))
                if to == class && kept.iter().map(|(name, _)| name).eq(remaining.iter().copied()));
            if !same {
                return wrong("a destination does not hold the remaining capabilities of its leaf");
            }
        }
        for key in keys {
            let previous = claimed.entry(key).or_default();
            if previous
                .iter()
                .any(|(p, path)| *p != entry.param || !disjoint_cases(path, &entry.path))
            {
                return wrong("two leaves claim one destination");
            }
            previous.push((entry.param, &entry.path));
        }
    }
    Ok(())
}

impl Writes {
    /// The record of a declared domain, `None` when omitted. Stage 0 has no
    /// writable globals, so the §4.2 default domain, all storage reachable
    /// from mutable arguments, is empty exactly when no parameter is `&mut`.
    fn of(domain: Option<&[crate::writes::Entry]>, params: &[Shape]) -> Self {
        match domain {
            Some(entries) => Self::Paths(entries.to_vec()),
            None if params.iter().any(|p| matches!(p, Shape::MutRef(_))) => Self::Default,
            None => Self::Paths(Vec::new()),
        }
    }

    fn covers(&self, param: usize, path: &[PathStep]) -> bool {
        match self {
            Self::Default => true,
            Self::Paths(entries) => entries.iter().any(|(p, prefix)| {
                *p == param
                    && prefix.len() <= path.len()
                    && prefix
                        .iter()
                        .zip(path)
                        .all(|(i, step)| *step == PathStep::Field(*i))
            }),
        }
    }
}

fn put_writes(out: &mut Vec<u8>, writes: &Writes) {
    match writes {
        Writes::Default => out.extend_from_slice(b"[{\"kind\":\"default\"}]"),
        Writes::Paths(entries) => {
            out.push(b'[');
            for (i, (param, path)) in entries.iter().enumerate() {
                if i > 0 {
                    out.push(b',');
                }
                out.extend_from_slice(
                    format!("{{\"kind\":\"param\",\"param\":{param},\"path\":").as_bytes(),
                );
                put_path(out, &field_path(path));
                out.push(b'}');
            }
            out.push(b']');
        }
    }
}

/// The form of a J1 v2 `writes` list (§4.2): no writes, the default
/// domain alone, or canonical parameter path entries. Meaning is checked
/// by [`check_writes`].
fn read_writes(json: &Json, number: usize) -> Res<Writes> {
    let Json::Arr(items) = json else {
        return malformed(format!("line {number}: 'writes' must be an array"));
    };
    let mut entries: Vec<(usize, Vec<usize>)> = Vec::new();
    for item in items {
        match field(item, "kind").and_then(string) {
            Some(b"default") => {
                return match &items[..] {
                    [item] if fields(item, &["kind"]).is_some() => Ok(Writes::Default),
                    _ => malformed(format!(
                        "line {number}: the default write domain must be the only 'writes' entry, with no other field"
                    )),
                }
            }
            Some(b"param") => {
                let Some([_, param, path]) = fields(item, &["kind", "param", "path"])
                    .and_then(|values| <[&Json; 3]>::try_from(values).ok())
                else {
                    return malformed(format!("line {number}: invalid 'writes' entry"));
                };
                let Some(param) = int(param) else {
                    return malformed(format!("line {number}: invalid 'writes' entry"));
                };
                let mut fields = Vec::new();
                for step in read_path(path, number)? {
                    let PathStep::Field(i) = step else {
                        return unsupported(format!(
                            "line {number}: write domains through variant steps are not supported by Stage 0"
                        ));
                    };
                    fields.push(i);
                }
                let entry = (param, fields);
                if let Some(last) = entries.last() {
                    if *last >= entry {
                        return malformed(format!(
                            "line {number}: 'writes' entries not strictly sorted"
                        ));
                    }
                    if last.0 == entry.0 && entry.1.starts_with(&last.1) {
                        return malformed(format!(
                            "line {number}: a 'writes' entry is covered by an earlier one"
                        ));
                    }
                }
                entries.push(entry);
            }
            Some(_) => {
                return unsupported(format!(
                    "line {number}: byte, global and handle write domains are not supported by Stage 0"
                ))
            }
            None => return malformed(format!("line {number}: invalid 'writes' entry")),
        }
    }
    Ok(Writes::Paths(entries))
}

/// The meaning of a `writes` list against the signature and the
/// ownership summary: entries name fields below `&mut` parameters, and
/// every storage destination that does not keep its leaf in place is
/// covered.
fn check_writes(export: &Export, number: usize) -> Res<()> {
    let wrong = |message: &str| semantic(format!("line {number}: {message}"));
    match &export.writes {
        Writes::Default => {
            if !export.params.iter().any(|p| matches!(p, Shape::MutRef(_))) {
                return wrong("the default write domain is empty without a '&mut' parameter");
            }
        }
        Writes::Paths(entries) => {
            for (param, path) in entries {
                let Some(Shape::MutRef(at)) = export.params.get(*param) else {
                    return wrong("a write domain must name a '&mut' parameter");
                };
                let mut at: &Shape = at;
                for index in path {
                    while let Shape::Capped(inner, _) = at {
                        at = inner;
                    }
                    let next = match at {
                        Shape::Record { union: true, .. } => {
                            return unsupported(format!(
                                "line {number}: write domains into unions are not supported"
                            ))
                        }
                        Shape::Record { fields, .. } => fields.get(*index).map(|(_, t)| t),
                        Shape::Class(class) => class.fields.get(*index).map(|(_, t, _)| t),
                        _ => None,
                    };
                    let Some(next) = next else {
                        return wrong("a write domain path does not select a field");
                    };
                    at = next;
                }
            }
        }
    }
    for entry in &export.ownership {
        if let Some(Dest::Storage { param, path }) = &entry.dest {
            let in_place =
                entry.param == *param && entry.path == *path && entry.consumed.is_empty();
            if !in_place && !export.writes.covers(*param, path) {
                return wrong("a storage destination is outside the write domain");
            }
        }
    }
    Ok(())
}

/// A source of a returned reference: static bytes, or a field path below a
/// reference parameter. `output` is the field path of the reference leaf in
/// a record result (D077), empty for a reference result; `shared` is the
/// kind of that leaf. The field order gives J1's `(return_path, param, kind,
/// source_path)` order.
#[derive(Clone, PartialEq, Eq, PartialOrd, Ord, Debug)]
enum Borrow {
    Static,
    Param {
        output: Vec<usize>,
        param: usize,
        shared: bool,
        path: Vec<usize>,
    },
}

fn put_borrows(out: &mut Vec<u8>, borrows: &[Borrow]) {
    out.push(b'[');
    for (i, borrow) in borrows.iter().enumerate() {
        if i > 0 {
            out.push(b',');
        }
        match borrow {
            Borrow::Static => out.extend_from_slice(b"{\"kind\":\"static\"}"),
            Borrow::Param {
                output,
                param,
                shared,
                path,
            } => {
                let kind = if *shared { "shared" } else { "exclusive" };
                out.extend_from_slice(
                    format!("{{\"kind\":\"{kind}\",\"param\":{param},").as_bytes(),
                );
                // A reference result keeps the frozen bytes without the key.
                if !output.is_empty() {
                    out.extend_from_slice(b"\"return_path\":");
                    put_path(out, &field_path(output));
                    out.push(b',');
                }
                out.extend_from_slice(b"\"source_path\":");
                put_path(out, &field_path(path));
                out.push(b'}');
            }
        }
    }
    out.push(b']');
}

/// The form of a `borrows` list; meaning is checked by [`check_borrows`].
fn read_borrows(json: &Json, number: usize) -> Res<Vec<Borrow>> {
    let Json::Arr(items) = json else {
        return malformed(format!("line {number}: 'borrows' must be an array"));
    };
    let bad = || malformed(format!("line {number}: invalid borrow source"));
    let mut borrows = Vec::new();
    for item in items {
        let borrow = match field(item, "kind").and_then(string) {
            Some(b"static") if fields(item, &["kind"]).is_some() => Borrow::Static,
            Some(kind @ (b"exclusive" | b"shared")) => {
                let shared = kind == b"shared";
                // `return_path` is present exactly for a record leaf.
                let (param, output, path) =
                    match fields(item, &["kind", "param", "return_path", "source_path"]).as_deref()
                    {
                        Some([_, param, output, path]) => (*param, Some(*output), *path),
                        _ => match fields(item, &["kind", "param", "source_path"]).as_deref() {
                            Some([_, param, path]) => (*param, None, *path),
                            _ => return bad(),
                        },
                    };
                let Some(param) = int(param) else {
                    return bad();
                };
                let steps = |path: &Json| -> Res<Vec<usize>> {
                    let steps = read_path(path, number)?
                        .into_iter()
                        .map(|step| match step {
                            PathStep::Field(i) => Some(i),
                            PathStep::Variant { .. } => None,
                        })
                        .collect::<Option<Vec<_>>>();
                    match steps {
                        Some(steps) => Ok(steps),
                        None => unsupported(format!(
                            "line {number}: only field steps are supported by Stage 0 here"
                        )),
                    }
                };
                let output = match output {
                    None => Vec::new(),
                    Some(output) => {
                        let output = steps(output)?;
                        if output.is_empty() {
                            return malformed(format!(
                                "line {number}: an empty return_path is written by omission"
                            ));
                        }
                        output
                    }
                };
                Borrow::Param {
                    output,
                    param,
                    shared,
                    path: steps(path)?,
                }
            }
            _ => return bad(),
        };
        if borrows.last().is_some_and(|last| *last >= borrow) {
            return malformed(format!("line {number}: borrow sources not strictly sorted"));
        }
        borrows.push(borrow);
    }
    Ok(borrows)
}

/// A reference result needs sources and other results none; a record
/// result holding references needs exactly one source per reference leaf
/// (D077). Each source must name a reference parameter whose referent
/// reaches, through field steps, exactly the referent of its leaf. Its kind
/// is the kind of the leaf; an exclusive leaf needs an exclusive parameter,
/// a shared one may borrow either. Static sources are shared bytes results
/// only. Exclusive leaves are disjoint from every other leaf of their
/// parameter.
fn check_borrows(export: &Export, number: usize) -> Res<()> {
    let wrong = |message: &str| semantic(format!("line {number}: {message}"));
    let mut leaves = Vec::new();
    export.ret.reference_leaves(&mut Vec::new(), &mut leaves);
    if leaves.is_empty() != export.borrows.is_empty() {
        return wrong("a result holding references needs borrow sources, and only it");
    }
    for borrow in &export.borrows {
        match borrow {
            Borrow::Static => {
                let bytes = matches!(&export.ret, Shape::Bytes)
                    || matches!(&export.ret, Shape::Ref(inner) if **inner == Shape::Scalar(Scalar::U8));
                if !bytes {
                    return wrong("only byte results may borrow static data");
                }
            }
            Borrow::Param {
                output,
                param,
                shared,
                path,
            } => {
                let Some((_, leaf)) = leaves.iter().find(|(at, _)| at == output) else {
                    return wrong("a borrow names no reference leaf of the result");
                };
                let Some(source) = export.params.get(*param) else {
                    return wrong("borrow source names no parameter");
                };
                if *shared == matches!(leaf, Shape::MutRef(_)) {
                    return wrong("borrow kind differs from the returned reference");
                }
                let reached = match (source, *leaf) {
                    (Shape::Bytes, Shape::Bytes) => path.is_empty(),
                    (Shape::Ref(from) | Shape::MutRef(from), Shape::Ref(to))
                    | (Shape::MutRef(from), Shape::MutRef(to)) => {
                        let mut at: &Shape = from;
                        let mut ok = true;
                        for step in path {
                            let next = match at {
                                Shape::Record { fields, .. } => fields.get(*step).map(|(_, t)| t),
                                Shape::Class(class) => class.fields.get(*step).map(|(_, t, _)| t),
                                _ => None,
                            };
                            match next {
                                Some(next) => at = next,
                                None => {
                                    ok = false;
                                    break;
                                }
                            }
                        }
                        ok && at == &**to
                    }
                    _ => false,
                };
                if !reached {
                    return wrong("borrow source path does not reach the result type");
                }
            }
        }
    }
    if !export.ret.is_reference() {
        let sources: Vec<(&Vec<usize>, usize, bool, &Vec<usize>)> = export
            .borrows
            .iter()
            .filter_map(|borrow| match borrow {
                Borrow::Param {
                    output,
                    param,
                    shared,
                    path,
                } => Some((output, *param, !*shared, path)),
                Borrow::Static => None,
            })
            .collect();
        if sources.len() != export.borrows.len() || sources.len() != leaves.len() {
            return wrong("every reference leaf of a record result needs exactly one source");
        }
        for (i, a) in sources.iter().enumerate() {
            for b in &sources[i + 1..] {
                if a.0 == b.0 {
                    return wrong(
                        "every reference leaf of a record result needs exactly one source",
                    );
                }
                if a.1 == b.1 && (a.2 || b.2) && (a.3.starts_with(b.3) || b.3.starts_with(a.3)) {
                    return wrong(
                        "exclusive result leaves of one source must borrow disjoint fields",
                    );
                }
            }
        }
    }
    Ok(())
}

/// A public `type` record of aggregate-v1: a transparent record / union
/// shape or a class.
struct TypeRecord {
    name: Vec<u8>,
    shape: Shape,
}

struct Interface {
    package: Vec<u8>,
    module: Vec<u8>,
    spec: Vec<u8>,
    target: Target,
    deps: Vec<Dep>,
    /// Public linear concepts by name, in ASCII order.
    concepts: Vec<Vec<u8>>,
    types: Vec<TypeRecord>,
    exports: Vec<Export>,
}

fn put_str(out: &mut Vec<u8>, s: &[u8]) {
    out.push(b'"');
    for &b in s {
        match b {
            b'"' | b'\\' => out.extend_from_slice(&[b'\\', b]),
            b'\n' => out.extend_from_slice(b"\\n"),
            b'\r' => out.extend_from_slice(b"\\r"),
            b'\t' => out.extend_from_slice(b"\\t"),
            _ => out.push(b),
        }
    }
    out.push(b'"');
}

fn put_target(out: &mut Vec<u8>, target: &Target) {
    out.extend_from_slice(b"{\"abi\":");
    put_str(out, &target.abi);
    out.extend_from_slice(b",\"endian\":");
    put_str(out, &target.endian);
    out.extend_from_slice(b",\"layout\":");
    put_str(out, &target.layout);
    out.extend_from_slice(format!(",\"ptr_bits\":{}}}", target.ptr_bits).as_bytes());
}

fn put_deps(out: &mut Vec<u8>, deps: &[Dep]) {
    out.push(b'[');
    for (i, dep) in deps.iter().enumerate() {
        if i > 0 {
            out.push(b',');
        }
        out.extend_from_slice(b"{\"module\":");
        put_str(out, &dep.module);
        out.extend_from_slice(b",\"sha256\":");
        put_str(out, &dep.sha256);
        out.push(b'}');
    }
    out.push(b']');
}

impl Interface {
    /// Modules exporting only scalar signatures keep the frozen v1 bytes.
    /// `resource-v1` is required exactly when a signature holds a reference
    /// or a function states borrow sources or writes.
    fn resource(&self) -> bool {
        !self.concepts.is_empty()
            || self.types.iter().any(|t| {
                !t.shape.droppable()
                    || t.shape.holds_reference()
                    || matches!(&t.shape, Shape::Class(c) if c.destructor)
            })
            || self.exports.iter().any(|e| {
                !e.borrows.is_empty()
                    || !e.ownership.is_empty()
                    || e.writes != Writes::Paths(Vec::new())
                    || !e.ret.droppable()
                    || e.params.iter().any(|p| !p.droppable())
                    || e.ret.holds_reference()
                    || e.params.iter().any(Shape::holds_reference)
            })
    }

    fn format(&self) -> i64 {
        let aggregate = !self.types.is_empty()
            || !self.concepts.is_empty()
            || self
                .exports
                .iter()
                .any(|e| !e.ret.is_scalar() || e.params.iter().any(|p| !p.is_scalar()));
        if aggregate {
            2
        } else {
            1
        }
    }

    fn canonical(&self) -> Vec<u8> {
        let v2 = self.format() == 2;
        let mut out = Vec::new();
        out.extend_from_slice(b"{\"deps\":");
        put_deps(&mut out, &self.deps);
        out.extend_from_slice(if v2 && self.resource() {
            &b",\"features\":[\"aggregate-v1\",\"resource-v1\",\"scalar-v1\"],\"format\":2,\"kind\":\"header\",\"module\":"[..]
        } else if v2 {
            &b",\"features\":[\"aggregate-v1\",\"scalar-v1\"],\"format\":2,\"kind\":\"header\",\"module\":"[..]
        } else {
            &b",\"features\":[\"scalar-v1\"],\"format\":1,\"kind\":\"header\",\"module\":"[..]
        });
        put_str(&mut out, &self.module);
        out.extend_from_slice(b",\"package\":");
        put_str(&mut out, &self.package);
        out.extend_from_slice(b",\"spec\":");
        put_str(&mut out, &self.spec);
        out.extend_from_slice(b",\"target\":");
        put_target(&mut out, &self.target);
        out.extend_from_slice(b"}\n");
        for concept in &self.concepts {
            out.extend_from_slice(b"{\"kind\":\"concept\",\"linear\":true,\"name\":");
            put_str(&mut out, concept);
            out.extend_from_slice(b",\"visibility\":\"pub\"}\n");
        }
        for record in &self.types {
            put_type_record(&mut out, record);
        }
        for export in &self.exports {
            if v2 {
                out.extend_from_slice(b"{\"borrows\":");
                put_borrows(&mut out, &export.borrows);
                out.extend_from_slice(b",\"effects\":[],\"kind\":\"fn\",\"name\":");
            } else {
                out.extend_from_slice(b"{\"effects\":[],\"kind\":\"fn\",\"name\":");
            }
            put_str(&mut out, &export.name);
            out.extend_from_slice(b",\"ownership\":");
            put_ownership(&mut out, &export.ownership);
            out.extend_from_slice(b",\"params\":[");
            for (i, param) in export.params.iter().enumerate() {
                if i > 0 {
                    out.push(b',');
                }
                put_str(&mut out, &param.text());
            }
            out.extend_from_slice(b"],\"reads\":[],\"ret\":");
            put_str(&mut out, &export.ret.text());
            out.extend_from_slice(b",\"visibility\":\"pub\",\"writes\":");
            put_writes(&mut out, &export.writes);
            out.extend_from_slice(b"}\n");
        }
        out
    }

    /// Parse `.cappui` bytes; the first line is the header. Also returns
    /// the stated format, which the check record must repeat.
    fn read(bytes: &[u8]) -> Res<(Self, i64)> {
        Self::read_with(bytes, &[])
    }

    /// As `read`, resolving other modules' classes and concepts through the
    /// supplied dependency interfaces.
    fn read_with(bytes: &[u8], dependencies: &[Interface]) -> Res<(Self, i64)> {
        if bytes.is_empty() || bytes.starts_with(b"\xef\xbb\xbf") {
            return malformed("interface is empty or starts with a BOM");
        }
        if std::str::from_utf8(bytes).is_err() {
            return malformed("interface is not UTF-8");
        }
        let Some(body) = bytes.strip_suffix(b"\n") else {
            return malformed("interface must end with LF");
        };
        if bytes.contains(&b'\r') {
            return malformed("interface contains CR");
        }
        let mut lines = body.split(|b| *b == b'\n');
        let header = lines.next().expect("split yields one line");
        let (mut interface, format, declared) = Self::read_header(header)?;
        let mut raw = Vec::new();
        let mut classes = None;
        for (index, line) in lines.enumerate() {
            let number = index + 2;
            if format == 2 && record_kind(line).as_deref() == Some(&b"concept"[..]) {
                if !raw.is_empty() || classes.is_some() {
                    return malformed(format!(
                        "line {number}: concept record after type or fn records"
                    ));
                }
                let name = read_concept(line, number, interface.concepts.last())?;
                interface.concepts.push(name);
                continue;
            }
            if format == 2 && record_kind(line).as_deref() == Some(&b"type"[..]) {
                if classes.is_some() {
                    return malformed(format!("line {number}: type record after fn records"));
                }
                raw.push(read_type(line, number, raw.last())?);
                continue;
            }
            if classes.is_none() {
                classes = Some(interface.resolve(std::mem::take(&mut raw), dependencies)?);
            }
            let classes = classes.as_ref().expect("resolved");
            let export = read_export(line, number, format, interface.exports.last(), classes)?;
            interface.exports.push(export);
        }
        if classes.is_none() {
            interface.resolve(raw, dependencies)?;
        }
        // The header states resource-v1 exactly when the records need it.
        if declared != interface.resource() {
            return semantic("resource-v1 in the header disagrees with the records");
        }
        Ok((interface, format))
    }

    /// The header, its format and whether it requires resource-v1.
    fn read_header(line: &[u8]) -> Res<(Self, i64, bool)> {
        if line.is_empty() {
            return malformed("line 1: empty line");
        }
        let Some(json) = parse_json(line) else {
            return malformed("line 1: not canonical compact JSON");
        };
        if field(&json, "kind").and_then(string) != Some(b"header") {
            return malformed("line 1: the first record must be the header");
        }
        // Version and features gate the remaining field shapes.
        let Some(Json::Int(format)) = field(&json, "format") else {
            return malformed("line 1: 'format' must be an integer");
        };
        let Some(Json::Arr(features)) = field(&json, "features") else {
            return malformed("line 1: 'features' must be an array");
        };
        let Some(features) = features.iter().map(string).collect::<Option<Vec<_>>>() else {
            return malformed("line 1: 'features' must hold strings");
        };
        let resource = match *format {
            1 if features == [b"scalar-v1"] => false,
            1 => return unsupported("required features other than [\"scalar-v1\"]"),
            2 if features == [&b"aggregate-v1"[..], b"scalar-v1"] => false,
            2 if features == [&b"aggregate-v1"[..], b"resource-v1", b"scalar-v1"] => true,
            2 => return unsupported("required features outside aggregate-v1"),
            _ => return unsupported(format!("unsupported interface format {format}")),
        };
        let keys = [
            "deps", "features", "format", "kind", "module", "package", "spec", "target",
        ];
        let Some([dep_list, _, _, _, module, package, spec, target_json]) =
            fields(&json, &keys).and_then(|values| <[&Json; 8]>::try_from(values).ok())
        else {
            return malformed("line 1: header fields differ from the J1 header");
        };
        let (Some(module), Some(package)) = (string(module), string(package)) else {
            return malformed("line 1: module and package must be strings");
        };
        if !is_package(package) || module_package(module) != Some(package) {
            return malformed("line 1: invalid canonical package or module identity");
        }
        let Some(spec) = nonempty_string(spec) else {
            return malformed("line 1: 'spec' must be a non-empty string");
        };
        let Some(target) = target(target_json) else {
            return malformed("line 1: invalid target");
        };
        let Some(deps) = deps(dep_list) else {
            return malformed("line 1: invalid or unsorted deps");
        };
        let interface = Self {
            package: package.to_vec(),
            module: module.to_vec(),
            spec: spec.to_vec(),
            target,
            deps,
            concepts: Vec::new(),
            types: Vec::new(),
            exports: Vec::new(),
        };
        Ok((interface, *format, resource))
    }
}

/// The `kind` of a record line when it parses; errors are reported later.
/// The top-level `kind` of a record line; nested objects such as a
/// destructor's write domain carry their own `kind`.
fn record_kind(line: &[u8]) -> Option<Vec<u8>> {
    let json = parse_json(line)?;
    field(&json, "kind").and_then(string).map(<[u8]>::to_vec)
}

fn put_int(out: &mut Vec<u8>, key: &str, value: usize) {
    out.extend_from_slice(format!("\"{key}\":{value}").as_bytes());
}

/// A field as written: name, type and whether it is private.
type FieldView<'a> = (&'a [u8], &'a Shape, bool);

fn put_type_record(out: &mut Vec<u8>, record: &TypeRecord) {
    let (shape, members): (&[u8], Vec<FieldView>) = match &record.shape {
        Shape::Record { union, fields } => (
            if *union { b"union" } else { b"record" },
            fields
                .iter()
                .map(|(n, t)| (n.as_slice(), t, false))
                .collect(),
        ),
        Shape::Class(class) => (
            b"class",
            class
                .fields
                .iter()
                .map(|(n, t, p)| (n.as_slice(), t, *p))
                .collect(),
        ),
        Shape::Scalar(_) | Shape::Ref(_) | Shape::MutRef(_) | Shape::Bytes | Shape::Capped(..) => {
            unreachable!("type records hold shapes or classes")
        }
    };
    let layout = record.shape.layout().expect("validated layout");
    out.extend_from_slice(if record.shape.droppable() {
        &b"{\"allow_drop\":true,\"capabilities\":[],\"copy\":"[..]
    } else {
        &b"{\"allow_drop\":false,\"capabilities\":[],\"copy\":"[..]
    });
    out.extend_from_slice(if record.shape.copy() {
        b"true"
    } else {
        b"false"
    });
    out.extend_from_slice(match &record.shape {
        Shape::Class(class) if class.destructor => {
            &b",\"destructor\":{\"deps\":[],\"writes\":[{\"kind\":\"default\"}]},\"fields\":["[..]
        }
        _ => &b",\"destructor\":null,\"fields\":["[..],
    });
    for (i, (name, ty, private)) in members.iter().enumerate() {
        let field = ty.layout().expect("validated layout");
        if i > 0 {
            out.push(b',');
        }
        out.push(b'{');
        put_int(out, "align", field.align);
        out.extend_from_slice(b",\"name\":");
        put_str(out, name);
        out.push(b',');
        put_int(out, "offset", layout.offsets[i]);
        out.push(b',');
        put_int(out, "size", field.size);
        out.extend_from_slice(b",\"ty\":");
        put_str(out, &ty.text());
        out.extend_from_slice(if *private {
            &b",\"visibility\":\"priv\"}"[..]
        } else {
            &b",\"visibility\":\"pub\"}"[..]
        });
    }
    out.extend_from_slice(b"],\"kind\":\"type\",\"layout\":{");
    put_int(out, "align", layout.align);
    out.push(b',');
    put_int(out, "size", layout.size);
    out.extend_from_slice(b"},\"name\":");
    put_str(out, &record.name);
    out.extend_from_slice(b",\"shape\":");
    put_str(out, shape);
    out.extend_from_slice(b",\"tag\":");
    match &record.shape {
        Shape::Class(class) if class.tag.is_some() => {
            put_tag(out, class.tag.as_ref().expect("tagged"))
        }
        _ => out.extend_from_slice(b"null"),
    }
    out.extend_from_slice(b",\"visibility\":\"pub\"}\n");
}

fn put_tag(out: &mut Vec<u8>, tag: &Tag) {
    out.extend_from_slice(b"{\"field\":");
    put_str(out, &tag.field);
    out.extend_from_slice(b",\"members\":[");
    for (i, (member, name, value)) in tag.members.iter().enumerate() {
        if i > 0 {
            out.push(b',');
        }
        out.extend_from_slice(b"{\"member\":");
        put_str(out, member);
        out.extend_from_slice(b",\"name\":");
        match name {
            Some(name) => put_str(out, name),
            None => out.extend_from_slice(b"null"),
        }
        out.extend_from_slice(format!(",\"tag_value\":{value}}}").as_bytes());
    }
    out.extend_from_slice(b"],\"payload\":");
    put_str(out, &tag.payload);
    out.push(b'}');
}

fn int(json: &Json) -> Option<usize> {
    match json {
        Json::Int(n) => usize::try_from(*n).ok(),
        _ => None,
    }
}

/// A field as stated: its type string is resolved later.
struct RawField {
    name: Vec<u8>,
    private: bool,
    ty: Vec<u8>,
    /// Stated align, offset and size.
    stated: [usize; 3],
}

/// A `type` record as stated, before its field types are resolved against
/// the module's classes.
struct RawType {
    number: usize,
    name: Vec<u8>,
    /// `record`, `union` or `class`.
    shape: Vec<u8>,
    copy: bool,
    allow_drop: bool,
    fields: Vec<RawField>,
    layout: [usize; 2],
    tag: Option<Tag>,
    destructor: bool,
}

/// One `type` record, checked for form; layouts and types are checked by
/// [`Interface::resolve`], which recomputes them rather than trusting the
/// stated offsets.
fn read_type(line: &[u8], number: usize, previous: Option<&RawType>) -> Res<RawType> {
    let Some(json) = parse_json(line) else {
        return malformed(format!("line {number}: not canonical compact JSON"));
    };
    let keys = [
        "allow_drop",
        "capabilities",
        "copy",
        "destructor",
        "fields",
        "kind",
        "layout",
        "name",
        "shape",
        "tag",
        "visibility",
    ];
    let Some(
        [allow_drop, capabilities, copy, destructor, field_list, _, layout, name, shape, tag, visibility],
    ) = fields(&json, &keys).and_then(|values| <[&Json; 11]>::try_from(values).ok())
    else {
        return malformed(format!("line {number}: type fields differ from J1 v2"));
    };
    let Some(name) = string(name).filter(|name| is_ident(name)) else {
        return malformed(format!("line {number}: invalid type name"));
    };
    if previous.is_some_and(|previous| previous.name.as_slice() >= name) {
        return malformed(format!("line {number}: type records not strictly sorted"));
    }
    if string(visibility) != Some(b"pub") {
        return malformed(format!("line {number}: visibility must be \"pub\""));
    }
    let Some(shape) = string(shape).filter(|s| [&b"record"[..], b"union", b"class"].contains(s))
    else {
        return malformed(format!("line {number}: invalid type shape"));
    };
    let (Json::Bool(allow_drop), Json::Bool(copy)) = (allow_drop, copy) else {
        return malformed(format!(
            "line {number}: copy and allow_drop must be booleans"
        ));
    };
    match capabilities {
        Json::Arr(items) if items.is_empty() => {}
        Json::Arr(_) => {
            return unsupported(format!("line {number}: capabilities need resource-v1"))
        }
        _ => return malformed(format!("line {number}: 'capabilities' must be an array")),
    }
    // A monomorphic destructor (§2.3.1): no cleanup dependencies in stage
    // 1, and the default write domain of its exclusive `self`.
    let destructor = match destructor {
        Json::Null => false,
        destructor => {
            let Some([deps, writes]) = fields(destructor, &["deps", "writes"])
                .and_then(|values| <[&Json; 2]>::try_from(values).ok())
            else {
                return malformed(format!("line {number}: invalid destructor"));
            };
            match deps {
                Json::Arr(items) if items.is_empty() => {}
                Json::Arr(items) if items.iter().all(|item| nonempty_string(item).is_some()) => {
                    return unsupported(format!(
                        "line {number}: destructor cleanup dependencies are outside stage 1"
                    ))
                }
                _ => return malformed(format!("line {number}: invalid destructor dependencies")),
            }
            if read_writes(writes, number)? != Writes::Default {
                return unsupported(format!(
                    "line {number}: destructor write domains other than the default are not yet supported"
                ));
            }
            true
        }
    };
    let tag = match tag {
        Json::Null => None,
        tag => Some(read_tag(tag).ok_or_else(|| Failure {
            kind: Rejection::Malformed,
            message: format!("line {number}: invalid tag table"),
        })?),
    };
    let Json::Arr(items) = field_list else {
        return malformed(format!("line {number}: 'fields' must be an array"));
    };
    let mut members: Vec<RawField> = Vec::new();
    for item in items {
        let keys = ["align", "name", "offset", "size", "ty", "visibility"];
        let Some([align, field_name, offset, size, ty, field_visibility]) =
            fields(item, &keys).and_then(|values| <[&Json; 6]>::try_from(values).ok())
        else {
            return malformed(format!("line {number}: field entries differ from J1 v2"));
        };
        let (Some(align), Some(offset), Some(size)) = (int(align), int(offset), int(size)) else {
            return malformed(format!(
                "line {number}: field layout must be non-negative integers"
            ));
        };
        let Some(field_name) = string(field_name).filter(|n| is_ident(n)) else {
            return malformed(format!("line {number}: invalid field name"));
        };
        if members.iter().any(|seen| seen.name == field_name) {
            return malformed(format!("line {number}: repeated field name"));
        }
        let private = match string(field_visibility) {
            Some(b"pub") => false,
            Some(b"priv") => true,
            _ => return malformed(format!("line {number}: invalid field visibility")),
        };
        let Some(ty) = nonempty_string(ty) else {
            return malformed(format!(
                "line {number}: field type must be a non-empty string"
            ));
        };
        members.push(RawField {
            name: field_name.to_vec(),
            private,
            ty: ty.to_vec(),
            stated: [align, offset, size],
        });
    }
    let Some(layout) = fields(layout, &["align", "size"])
        .and_then(|values| <[&Json; 2]>::try_from(values).ok())
        .and_then(|[a, s]| Some([int(a)?, int(s)?]))
    else {
        return malformed(format!("line {number}: invalid layout"));
    };
    // No source can declare a type under a built-in name, and a signature's
    // `i32` would no longer say which type it means.
    let spelling = String::from_utf8_lossy(name);
    if crate::resolve::validate_type_name(&spelling, crate::syntax::Span::default()).is_err() {
        return semantic(format!(
            "line {number}: type name '{spelling}' is a reserved built-in type"
        ));
    }
    Ok(RawType {
        number,
        name: name.to_vec(),
        shape: shape.to_vec(),
        copy: *copy,
        allow_drop: *allow_drop,
        fields: members,
        layout,
        tag,
        destructor,
    })
}

/// The form of a tag table; its meaning is checked against the fields.
fn read_tag(json: &Json) -> Option<Tag> {
    let [field, members, payload] =
        <[&Json; 3]>::try_from(fields(json, &["field", "members", "payload"])?).ok()?;
    let Json::Arr(items) = members else {
        return None;
    };
    let members = items
        .iter()
        .map(|item| {
            let [member, name, value] =
                <[&Json; 3]>::try_from(fields(item, &["member", "name", "tag_value"])?).ok()?;
            let name = match name {
                Json::Null => None,
                name => Some(string(name).filter(|n| is_ident(n))?.to_vec()),
            };
            let Json::Int(value) = value else {
                return None;
            };
            Some((
                string(member).filter(|m| is_ident(m))?.to_vec(),
                name,
                i128::from(*value),
            ))
        })
        .collect::<Option<Vec<_>>>()?;
    Some(Tag {
        field: string(field).filter(|f| is_ident(f))?.to_vec(),
        payload: string(payload).filter(|p| is_ident(p))?.to_vec(),
        members,
    })
}

/// The tag and payload are distinct private fields, an integer and a
/// union; the members cover every union member once with distinct values
/// of the tag type; public names are all absent or all present and
/// distinct, since `pub match` names every member exactly once.
fn tag_agrees(tag: &Tag, fields: &[(Vec<u8>, Shape, bool)]) -> bool {
    let find = |name: &[u8]| fields.iter().find(|(n, _, private)| n == name && *private);
    let (Some((_, tag_ty, _)), Some((_, payload_ty, _))) = (find(&tag.field), find(&tag.payload))
    else {
        return false;
    };
    let Shape::Scalar(scalar) = tag_ty else {
        return false;
    };
    let Ty::Int(kind) = scalar.ty() else {
        return false;
    };
    let Shape::Record {
        union: true,
        fields: union,
    } = payload_ty
    else {
        return false;
    };
    let mut members = std::collections::BTreeSet::new();
    let mut values = std::collections::BTreeSet::new();
    let mut names = std::collections::BTreeSet::new();
    for (member, name, value) in &tag.members {
        if !union.iter().any(|(n, _)| n == member)
            || !members.insert(member)
            || !values.insert(*value)
            || !kind.contains(*value)
        {
            return false;
        }
        if let Some(name) = name {
            if !names.insert(name) {
                return false;
            }
        }
    }
    tag.field != tag.payload
        && members.len() == union.len()
        && (names.is_empty() || names.len() == members.len())
}

impl RawType {
    /// Resolve against the classes known so far; `Ok(None)` waits for a
    /// class of this module that is not resolved yet.
    fn resolve(&self, classes: &Classes) -> Res<Option<TypeRecord>> {
        let number = self.number;
        let class = self.shape == b"class";
        let mut members = Vec::new();
        for RawField {
            name, private, ty, ..
        } in &self.fields
        {
            if *private && !class {
                return semantic(format!(
                    "line {number}: transparent shapes have no private fields"
                ));
            }
            let Some(ty) = Shape::parse(ty, false, classes)? else {
                return Ok(None);
            };
            // References are direct fields of transparent records (D077).
            let direct = self.shape == b"record";
            if (!direct && ty.holds_reference()) || !ty.placed(direct) {
                return unsupported(format!(
                    "line {number}: references are fields of transparent records only"
                ));
            }
            if ty.consumes() {
                return semantic(format!(
                    "line {number}: only by-value parameters consume capabilities"
                ));
            }
            members.push((name.clone(), ty, *private));
        }
        let all_copy = members.iter().all(|(_, ty, _)| ty.copy());
        let shape = if class {
            if self.copy && !all_copy {
                return semantic(format!("line {number}: a Copy class needs Copy fields"));
            }
            if self.copy && members.is_empty() && !self.destructor {
                return semantic(format!(
                    "line {number}: a class without fields is a resource handle and never Copy"
                ));
            }
            if self.destructor {
                if members.is_empty() {
                    return unsupported(format!(
                        "line {number}: destructors of zero-storage classes are outside this slice"
                    ));
                }
                if self.copy {
                    return semantic(format!(
                        "line {number}: a class with a destructor is never Copy"
                    ));
                }
                if members.iter().any(|(_, ty, _)| !ty.droppable()) {
                    return semantic(format!(
                        "line {number}: a destructor needs droppable fields"
                    ));
                }
            }
            let mut identity = classes.module.clone();
            identity.extend_from_slice(b"::");
            identity.extend_from_slice(&self.name);
            if let Some(tag) = &self.tag {
                if !tag_agrees(tag, &members) {
                    return semantic(format!(
                        "line {number}: the tag table does not describe the tag and payload fields"
                    ));
                }
            }
            Shape::Class(std::rc::Rc::new(Class {
                identity,
                fields: members,
                copy: self.copy,
                tag: self.tag.clone(),
                destructor: self.destructor,
            }))
        } else {
            if self.tag.is_some() {
                return semantic(format!("line {number}: only classes carry a tag table"));
            }
            if self.destructor {
                return semantic(format!("line {number}: only classes carry a destructor"));
            }
            if self.copy != all_copy {
                return semantic(format!(
                    "line {number}: a transparent shape is Copy exactly when its fields are"
                ));
            }
            Shape::Record {
                union: self.shape == b"union",
                fields: members.into_iter().map(|(n, t, _)| (n, t)).collect(),
            }
        };
        let Some(computed) = shape.layout() else {
            return semantic(format!("line {number}: shape has no target layout"));
        };
        let types: Vec<&Shape> = match &shape {
            Shape::Record { fields, .. } => fields.iter().map(|(_, t)| t).collect(),
            Shape::Class(class) => class.fields.iter().map(|(_, t, _)| t).collect(),
            Shape::Scalar(_)
            | Shape::Ref(_)
            | Shape::MutRef(_)
            | Shape::Bytes
            | Shape::Capped(..) => {
                unreachable!()
            }
        };
        let agrees = computed.align == self.layout[0]
            && computed.size == self.layout[1]
            && types.iter().zip(&self.fields).enumerate().all(
                |(
                    i,
                    (
                        ty,
                        RawField {
                            stated: [align, offset, size],
                            ..
                        },
                    ),
                )| {
                    ty.layout()
                        .is_some_and(|field| field.align == *align && field.size == *size)
                        && computed.offsets[i] == *offset
                },
            );
        if !agrees {
            return semantic(format!(
                "line {number}: stated layout differs from the target layout"
            ));
        }
        if self.allow_drop != shape.droppable() {
            return semantic(format!(
                "line {number}: allow_drop differs from the linear capabilities of the fields"
            ));
        }
        Ok(Some(TypeRecord {
            name: self.name.clone(),
            shape,
        }))
    }
}

impl Interface {
    /// Resolve the type records in dependency order; what never resolves
    /// names a missing class or contains itself.
    fn resolve(&mut self, raw: Vec<RawType>, dependencies: &[Interface]) -> Res<Classes> {
        let mut classes = Classes {
            module: self.module.clone(),
            concepts: self
                .concepts
                .iter()
                .map(|name| [&self.module[..], b"::", name].concat())
                .collect(),
            expected: self.deps.iter().map(|dep| dep.module.clone()).collect(),
            ..Classes::default()
        };
        for dependency in dependencies {
            classes.provided.insert(dependency.module.clone());
            for record in &dependency.types {
                if let Shape::Class(class) = &record.shape {
                    (classes.foreign).insert(class.identity.clone(), record.shape.clone());
                }
            }
            for name in &dependency.concepts {
                let concept = [&dependency.module[..], b"::", name].concat();
                classes.foreign_concepts.insert(concept);
            }
        }
        if let Some(record) = raw.iter().find(|r| self.concepts.contains(&r.name)) {
            return semantic(format!(
                "line {}: a type and a concept share a name",
                record.number
            ));
        }
        let mut records: Vec<Option<TypeRecord>> = raw.iter().map(|_| None).collect();
        loop {
            let mut progress = false;
            let mut waiting = None;
            for (slot, raw) in records.iter_mut().zip(&raw) {
                if slot.is_some() {
                    continue;
                }
                match raw.resolve(&classes)? {
                    Some(record) => {
                        if let Shape::Class(class) = &record.shape {
                            classes
                                .known
                                .insert(class.identity.clone(), record.shape.clone());
                        }
                        *slot = Some(record);
                        progress = true;
                    }
                    None => waiting = waiting.or(Some(raw.number)),
                }
            }
            match waiting {
                None => break,
                Some(number) if !progress => {
                    return semantic(format!(
                        "line {number}: names a missing class or contains itself"
                    ))
                }
                Some(_) => {}
            }
        }
        self.types = records.into_iter().map(|r| r.expect("resolved")).collect();
        Ok(classes)
    }
}

/// A `concept` record: a public linear concept of this module.
fn read_concept(line: &[u8], number: usize, previous: Option<&Vec<u8>>) -> Res<Vec<u8>> {
    let Some(json) = parse_json(line) else {
        return malformed(format!("line {number}: not canonical compact JSON"));
    };
    let Some([_, linear, name, visibility]) =
        fields(&json, &["kind", "linear", "name", "visibility"])
            .and_then(|values| <[&Json; 4]>::try_from(values).ok())
    else {
        return malformed(format!(
            "line {number}: concept fields differ from the J1 format"
        ));
    };
    let Some(name) = string(name).filter(|name| is_ident(name)) else {
        return malformed(format!("line {number}: invalid concept name"));
    };
    if string(visibility) != Some(b"pub") {
        return malformed(format!("line {number}: visibility must be \"pub\""));
    }
    match linear {
        Json::Bool(true) => {}
        Json::Bool(false) => {
            return unsupported(format!(
                "line {number}: non-linear concepts are outside this slice"
            ))
        }
        _ => return malformed(format!("line {number}: 'linear' must be a boolean")),
    }
    if previous.is_some_and(|previous| previous.as_slice() >= name) {
        return malformed(format!(
            "line {number}: concept records not strictly sorted"
        ));
    }
    Ok(name.to_vec())
}

fn read_export(
    line: &[u8],
    number: usize,
    format: i64,
    previous: Option<&Export>,
    classes: &Classes,
) -> Res<Export> {
    if line.is_empty() {
        return malformed(format!("line {number}: empty line"));
    }
    let Some(json) = parse_json(line) else {
        return malformed(format!("line {number}: not canonical compact JSON"));
    };
    let Some(kind) = field(&json, "kind").and_then(string) else {
        return malformed(format!("line {number}: record without a kind"));
    };
    if kind == b"header" {
        return malformed(format!("line {number}: repeated header"));
    }
    if kind != b"fn" {
        if is_ident(kind) {
            return unsupported(format!(
                "line {number}: record kind '{}' is not supported here",
                String::from_utf8_lossy(kind)
            ));
        }
        return malformed(format!("line {number}: invalid record kind"));
    }
    let keys = [
        "borrows",
        "effects",
        "kind",
        "name",
        "ownership",
        "params",
        "reads",
        "ret",
        "visibility",
        "writes",
    ];
    let keys = if format == 2 { &keys[..] } else { &keys[1..] };
    let Some(values) = fields(&json, keys) else {
        return malformed(format!(
            "line {number}: fn fields differ from the J1 format"
        ));
    };
    let (borrows, values) = if format == 2 {
        (read_borrows(values[0], number)?, &values[1..])
    } else {
        (Vec::new(), &values[..])
    };
    let [effects, _, name, ownership, params, reads, ret, visibility, writes] =
        <[&Json; 9]>::try_from(values).expect("nine fn fields");
    let Some(name) = string(name).filter(|name| is_ident(name)) else {
        return malformed(format!("line {number}: invalid fn name"));
    };
    if previous.is_some_and(|previous| previous.name.as_slice() >= name) {
        return malformed(format!("line {number}: fn records not strictly sorted"));
    }
    let Json::Arr(params) = params else {
        return malformed(format!("line {number}: 'params' must be an array"));
    };
    let Some(params) = params
        .iter()
        .map(nonempty_string)
        .collect::<Option<Vec<_>>>()
    else {
        return malformed(format!("line {number}: parameter types must be strings"));
    };
    let Some(ret) = nonempty_string(ret) else {
        return malformed(format!("line {number}: 'ret' must be a non-empty string"));
    };
    if string(visibility) != Some(b"pub") {
        return malformed(format!("line {number}: visibility must be \"pub\""));
    }
    for (value, name) in [(effects, "effects"), (reads, "reads")] {
        empty_summary(value, number, name)?;
    }
    let ownership = if format == 2 {
        read_ownership(ownership, number)?
    } else {
        empty_summary(ownership, number, "ownership")?;
        Vec::new()
    };
    let writes = if format == 2 {
        Some(read_writes(writes, number)?)
    } else {
        empty_summary(writes, number, "writes")?;
        None
    };
    // v1 keeps its frozen classification: any non-scalar type is unsupported.
    let (params, ret) = if format == 2 {
        let params = params
            .iter()
            .map(|param| Shape::parse_signature(param, false, classes))
            .collect::<Res<Vec<_>>>()?;
        let ret = Shape::parse_signature(ret, true, classes)?;
        (params, ret)
    } else {
        let Some(params) = params
            .iter()
            .map(|param| Scalar::parse(param, false).map(Shape::Scalar))
            .collect::<Option<Vec<_>>>()
        else {
            return unsupported(format!("line {number}: non-scalar parameter type"));
        };
        let Some(ret) = Scalar::parse(ret, true) else {
            return unsupported(format!("line {number}: non-scalar return type"));
        };
        (params, Shape::Scalar(ret))
    };
    let export = Export {
        name: name.to_vec(),
        params,
        ret,
        writes: writes.unwrap_or(Writes::Paths(Vec::new())),
        borrows,
        ownership,
    };
    check_borrows(&export, number)?;
    check_ownership(&export, number)?;
    check_writes(&export, number)?;
    Ok(export)
}

// ---------- The production check record ----------

struct CheckRecord<'b> {
    bundle: &'b Bundle,
    format: i64,
    interface_sha256: String,
    source_sha256: String,
}

impl CheckRecord<'_> {
    fn canonical(&self) -> Vec<u8> {
        let bundle = self.bundle;
        let mut out = Vec::new();
        out.extend_from_slice(b"{\"deps\":");
        put_deps(&mut out, &bundle.deps);
        out.extend_from_slice(format!(",\"format\":{},\"graph_digest\":", self.format).as_bytes());
        put_str(&mut out, &bundle.graph);
        out.extend_from_slice(b",\"interface_sha256\":");
        put_str(&mut out, self.interface_sha256.as_bytes());
        out.extend_from_slice(b",\"kind\":\"check\",\"manifest_sha256\":");
        put_str(&mut out, &bundle.manifest);
        out.extend_from_slice(b",\"module\":");
        put_str(&mut out, &bundle.module);
        out.extend_from_slice(b",\"package\":");
        put_str(&mut out, &bundle.package);
        out.extend_from_slice(b",\"source_sha256\":");
        put_str(&mut out, self.source_sha256.as_bytes());
        out.extend_from_slice(b",\"target\":");
        put_target(&mut out, &bundle.target);
        out.extend_from_slice(b",\"tool_fingerprint\":");
        put_str(&mut out, &bundle.tool);
        out.extend_from_slice(b",\"trust_binding\":");
        put_str(&mut out, &bundle.trust);
        out.extend_from_slice(b"}\n");
        out
    }
}

/// Validate the companion `.cappui.check` against the bundle's expectations.
fn validate_check_record(bundle: &Bundle, interface_sha256: &str, format: i64) -> Res<()> {
    let Some(record) = &bundle.check else {
        return provenance("interface has no .cappui.check production record");
    };
    let Some(line) = record.strip_suffix(b"\n") else {
        return provenance("check record must be one LF-terminated line");
    };
    if line.contains(&b'\n') || line.starts_with(b"\xef\xbb\xbf") {
        return provenance("check record must be one line without a BOM");
    }
    let keys = [
        "deps",
        "format",
        "graph_digest",
        "interface_sha256",
        "kind",
        "manifest_sha256",
        "module",
        "package",
        "source_sha256",
        "target",
        "tool_fingerprint",
        "trust_binding",
    ];
    let json = parse_json(line);
    let Some(
        [dep_list, format_json, graph, iface, kind, manifest, module, package, source, target_json, tool, trust],
    ) = json
        .as_ref()
        .and_then(|json| fields(json, &keys))
        .and_then(|values| <[&Json; 12]>::try_from(values).ok())
    else {
        return provenance("check record is not a canonical J1 check record");
    };
    let shape = (|| {
        Some((
            deps(dep_list)?,
            (*format_json == Json::Int(format)).then_some(())?,
            digest(graph)?,
            digest(iface)?,
            (string(kind)? == b"check").then_some(())?,
            digest(manifest)?,
            string(module)?,
            string(package)?,
            digest(source)?,
            target(target_json)?,
            string(tool)?,
            nonempty_string(trust)?,
        ))
    })();
    let Some((deps, (), graph, iface, (), manifest, module, package, source, target, tool, trust)) =
        shape
    else {
        return provenance("check record fields have invalid values");
    };
    if iface != interface_sha256.as_bytes() {
        return provenance("interface bytes do not match the recorded interface_sha256");
    }
    if graph != bundle.graph {
        return provenance("module graph digest changed");
    }
    if !is_fingerprint(tool) || tool != bundle.tool {
        return provenance("tool fingerprint is not the expected exact producer");
    }
    if package != bundle.package || module != bundle.module {
        return provenance("check record identity differs from the build graph node");
    }
    if target != bundle.target {
        return provenance("check record target differs");
    }
    if deps != bundle.deps {
        return provenance("check record dependency hashes differ");
    }
    if manifest != bundle.manifest || trust != bundle.trust {
        return provenance("check record manifest digest or trust binding differs");
    }
    if source != bundle.source_sha {
        return provenance("source digest differs from the checked source");
    }
    Ok(())
}

// ---------- MODE CHECK ----------

/// Every supplied dependency interface is checked whether or not the module
/// uses it: strict canonical bytes, the expected digest, the dependency's
/// identity, and the request's target and spec.
fn dependency_interfaces(bundle: &Bundle) -> Res<Vec<Interface>> {
    let mut interfaces = Vec::new();
    for (module, bytes) in &bundle.provided {
        let (interface, _) = Interface::read(bytes)?;
        if interface.canonical() != *bytes {
            return malformed("dependency interface bytes are not canonical");
        }
        let expected = bundle.deps.iter().find(|dep| dep.module == *module);
        if expected.map(|dep| dep.sha256.as_slice()) != Some(sha256_hex(bytes).as_bytes()) {
            return semantic("dependency interface differs from its expected digest");
        }
        if interface.module != *module
            || Some(interface.package.as_slice()) != module_package(module)
        {
            return semantic("dependency interface identity differs from its EXPECT_DEP");
        }
        if interface.target != bundle.target || interface.spec != bundle.spec {
            return semantic("dependency interface target or spec differs from the request");
        }
        interfaces.push(interface);
    }
    Ok(interfaces)
}

fn check(bundle: &Bundle, dependencies: &[Interface]) -> Res<Vec<u8>> {
    let (interface, format) = Interface::read_with(&bundle.interface, dependencies)?;
    if interface.target != bundle.target {
        return semantic("interface target differs from the build target");
    }
    if interface.package != bundle.package || interface.module != bundle.module {
        return semantic("interface identity differs from the build graph node");
    }
    if interface.spec != bundle.spec {
        return semantic("interface spec version differs");
    }
    if interface.deps != bundle.deps {
        return semantic("interface dependency hashes differ from the consumed ones");
    }
    let interface_sha256 = sha256_hex(&bundle.interface);
    validate_check_record(bundle, &interface_sha256, format)?;
    let canonical = interface.canonical();
    if canonical != bundle.interface {
        return malformed("interface bytes are not canonical");
    }
    let mut out = Vec::new();
    out.extend_from_slice(b"{\"canonical_cappui\":");
    put_str(&mut out, &canonical);
    out.extend_from_slice(
        format!(
            ",\"deps\":{},\"exports\":{},\"interface_sha256\":",
            interface.deps.len(),
            interface.exports.len()
        )
        .as_bytes(),
    );
    put_str(&mut out, interface_sha256.as_bytes());
    out.extend_from_slice(b",\"mode\":\"check\",\"status\":\"ok\"}\n");
    Ok(out)
}

// ---------- MODE EMIT ----------

fn classify(diagnostic: Diagnostic) -> Failure {
    // Import targets are empty stubs. Items of a module the request rules out
    // are E1012 in the stubs themselves; other dependency items are not read
    // yet, so a missing one is outside the subset, not absent.
    let dependency_item =
        diagnostic.code == "E1002" && diagnostic.message.starts_with("unknown imported item");
    let kind = match (diagnostic.category, diagnostic.code) {
        _ if dependency_item => Rejection::Unsupported,
        (_, "E0001") => Rejection::Malformed,
        (Category::Unsupported, _) => Rejection::Unsupported,
        (Category::InvalidProgram, _) => Rejection::Semantic,
        (Category::Runtime | Category::Build, _) => Rejection::Unsupported,
    };
    Failure {
        kind,
        message: format!(
            "{}:{}: {}: {}",
            diagnostic.span.line.saturating_sub(1),
            diagnostic.span.column,
            diagnostic.code,
            diagnostic.message
        ),
    }
}

/// Before checking: a type in a signature or field may only be a scalar or a
/// named shape; which names are transparent shapes is settled after checking.
fn named_or_scalar(ty: &Ty, allow_void: bool) -> bool {
    Scalar::from_ty(ty, allow_void).is_some() || matches!(ty, Ty::Resource(..))
}

/// A signature type of the slices: a scalar or named type, a shared or
/// exclusive reference to one, or `&[u8]`.
fn signature_type(ty: &Ty, allow_void: bool) -> bool {
    match ty {
        Ty::SharedRef(inner) | Ty::MutRef(inner) => named_or_scalar(inner, false),
        Ty::Slice(inner) => **inner == Ty::Int(crate::scalar::IntTy::U8),
        ty => named_or_scalar(ty, allow_void),
    }
}

/// Transparent record / union shapes and classes without capabilities,
/// destructor or tag table, over scalars and other such types, are the
/// aggregate-v1 slices Stage 0 summarizes. A class may keep private fields
/// and declare unconditional Copy.
fn plain_declaration(declaration: &TypeDecl) -> bool {
    if declaration.kind == DeclKind::Linear {
        return declaration.generics.is_empty()
            && declaration.fields.is_empty()
            && declaration.destructor.is_none()
            && declaration.copy.is_none()
            && declaration.invariant.is_none()
            && declaration.patterns.is_none();
    }
    let class = declaration.kind == DeclKind::Class;
    (class || matches!(declaration.kind, DeclKind::Struct | DeclKind::Union))
        && declaration.generics.is_empty()
        && declaration.destructor.as_ref().is_none_or(|destructor| {
            class && destructor.conditions.is_empty() && !declaration.fields.is_empty()
        })
        && declaration.copy.as_ref().is_none_or(|copy| {
            class && copy.conditions.is_empty() && !declaration.fields.is_empty()
        })
        && (class || declaration.invariant.is_none() && declaration.patterns.is_none())
        && declaration.fields.iter().all(|field| {
            (field.visibility == FieldVisibility::Public
                || class && field.visibility == FieldVisibility::Private)
                && !field.embedded
                // A transparent record holds direct references (D077).
                && if declaration.kind == DeclKind::Struct {
                    signature_type(&field.ty, false)
                } else {
                    named_or_scalar(&field.ty, false)
                }
        })
}

/// Signatures outside the slice cannot be summarized by empty records.
fn aggregate_scope(program: &Program) -> Result<(), Diagnostic> {
    if let Some(declaration) = program.types.iter().find(|d| !plain_declaration(d)) {
        return Err(Diagnostic::unsupported(
            declaration.span,
            format!("type '{}' is outside aggregate-v1", declaration.name),
        ));
    }
    for function in &program.functions {
        // A private capability primitive (`unsafe extern fn`, §2.2.1) has
        // no body; other external functions are outside the slice.
        let outside = function.body.is_none() && !function.trusted
            || !function.generics.is_empty()
            || !function.brands.is_empty()
            || function.return_case.is_some()
            // A destructor's receiver `&mut self` is bound after parsing.
            || function.destructor.is_none()
                && (!signature_type(&function.result, true)
                    || function
                        .params
                        .iter()
                        .any(|param| !signature_type(&param.ty, false)));
        if outside {
            return Err(Diagnostic::unsupported(
                function.span,
                format!("function '{}' is outside aggregate-v1", function.name),
            ));
        }
    }
    Ok(())
}

/// Checked declarations of this module by qualified name, and the
/// canonical module identity that prefixes class identities.
struct Shapes<'p> {
    declarations: std::collections::BTreeMap<&'p str, &'p TypeDecl>,
    module: &'p [u8],
    /// The canonical package of each internal package number (`$p<n>`).
    packages: Vec<Vec<u8>>,
    /// Qualified names of this module's linear concepts.
    concepts: std::collections::BTreeSet<&'p str>,
    /// Some body borrows, dereferences or names bytes. The frozen v1
    /// classification keeps that unsupported unless the interface is
    /// resource-v1 anyway.
    references: std::cell::Cell<bool>,
}

impl Shapes<'_> {
    /// The canonical identity `<module>::<Name>` of a declaration: this
    /// module's, or a dependency's declared by its interface stub.
    fn identity(&self, name: &str) -> Vec<u8> {
        let internal = name.strip_prefix("$p").and_then(|rest| {
            let (number, path) = rest.split_once("::")?;
            let package = self.packages.get(number.parse::<usize>().ok()?)?;
            Some([package.as_slice(), b"::", path.as_bytes()].concat())
        });
        internal.unwrap_or_else(|| [self.module, b"::", last_segment(name).as_bytes()].concat())
    }

    /// A declaration of this module rather than of a dependency stub.
    fn own(&self, name: &str) -> bool {
        owned_by(self.module, &self.identity(name))
    }

    /// The canonical identity of a concept of this module.
    fn concept(&self, name: &str) -> Option<Vec<u8>> {
        self.concepts.contains(name).then(|| self.identity(name))
    }

    /// A resource class at a use site; `consumed` marks its `~C`.
    fn resource(
        &self,
        name: &str,
        capabilities: &std::collections::BTreeSet<String>,
        consumed: &std::collections::BTreeSet<String>,
    ) -> Option<Shape> {
        let class = self.declaration(name, 0)?;
        if !matches!(&class, Shape::Class(c) if c.fields.is_empty()) {
            return None;
        }
        if capabilities.is_empty() {
            return Some(class);
        }
        let mut caps = capabilities
            .iter()
            .map(|c| Some((self.concept(c)?, consumed.contains(c))))
            .collect::<Option<Vec<_>>>()?;
        caps.sort();
        Some(Shape::Capped(Box::new(class), caps))
    }

    fn declaration(&self, name: &str, depth: usize) -> Option<Shape> {
        let declaration = self.declarations.get(name)?;
        if depth > SHAPE_DEPTH || declaration.kind == DeclKind::Linear {
            return None;
        }
        let fields = declaration
            .fields
            .iter()
            .map(|field| {
                let ty = match &field.ty {
                    Ty::Resource(name, capabilities) => {
                        let inner = self.declaration(name, depth + 1)?;
                        if capabilities.is_empty() {
                            inner
                        } else {
                            if !matches!(inner, Shape::Class(_)) {
                                return None;
                            }
                            let mut caps = Vec::new();
                            for capability in capabilities {
                                if !self.concepts.contains(capability.as_str()) {
                                    return None;
                                }
                                caps.push((self.identity(capability), false));
                            }
                            caps.sort();
                            Shape::Capped(Box::new(inner), caps)
                        }
                    }
                    // A transparent record holds direct references (D077).
                    Ty::SharedRef(inner) | Ty::MutRef(inner)
                        if declaration.kind == DeclKind::Struct =>
                    {
                        let inner = match &**inner {
                            Ty::Resource(name, capabilities) if capabilities.is_empty() => {
                                self.declaration(name, depth + 1)?
                            }
                            ty => Shape::Scalar(Scalar::from_ty(ty, false)?),
                        };
                        if inner.holds_reference() {
                            return None;
                        }
                        match &field.ty {
                            Ty::SharedRef(_) => Shape::Ref(Box::new(inner)),
                            _ => Shape::MutRef(Box::new(inner)),
                        }
                    }
                    Ty::Slice(inner)
                        if declaration.kind == DeclKind::Struct
                            && **inner == Ty::Int(crate::scalar::IntTy::U8) =>
                    {
                        Shape::Bytes
                    }
                    ty => Shape::Scalar(Scalar::from_ty(ty, false)?),
                };
                if !ty.placed(declaration.kind == DeclKind::Struct) {
                    return None;
                }
                Some((
                    field.name.as_bytes().to_vec(),
                    ty,
                    field.visibility == FieldVisibility::Private,
                ))
            })
            .collect::<Option<Vec<_>>>()?;
        if declaration.kind == DeclKind::Class {
            let identity = self.identity(name);
            let tag = declaration.invariant.as_ref().map(|invariant| {
                let (field, payload, cases) = invariant.parts();
                let public = |member: &str| {
                    declaration.patterns.as_ref().and_then(|table| {
                        table
                            .entries
                            .iter()
                            .find(|(_, m)| m == member)
                            .map(|(name, _)| name.as_bytes().to_vec())
                    })
                };
                Tag {
                    field: field.as_bytes().to_vec(),
                    payload: payload.as_bytes().to_vec(),
                    members: cases
                        .into_iter()
                        .map(|(value, member)| (member.as_bytes().to_vec(), public(member), value))
                        .collect(),
                }
            });
            if tag.as_ref().is_some_and(|tag| !tag_agrees(tag, &fields)) {
                return None;
            }
            return Some(Shape::Class(std::rc::Rc::new(Class {
                identity,
                fields,
                copy: declaration.copy.is_some(),
                tag,
                destructor: declaration.destructor.is_some(),
            })));
        }
        Some(Shape::Record {
            union: declaration.kind == DeclKind::Union,
            fields: fields.into_iter().map(|(n, t, _)| (n, t)).collect(),
        })
    }

    /// A checked type of the slice; the shape must lay out as Stage 0 does.
    fn ty(&self, ty: &Ty, allow_void: bool) -> Option<Shape> {
        if let Some(scalar) = Scalar::from_ty(ty, allow_void) {
            return Some(Shape::Scalar(scalar));
        }
        match ty {
            Ty::SharedRef(inner) => {
                let inner = self.ty(inner, false)?;
                return (!inner.is_reference()).then(|| Shape::Ref(Box::new(inner)));
            }
            Ty::MutRef(inner) => {
                let inner = self.ty(inner, false)?;
                return (!inner.is_reference()).then(|| Shape::MutRef(Box::new(inner)));
            }
            Ty::Slice(inner) if **inner == Ty::Int(crate::scalar::IntTy::U8) => {
                return Some(Shape::Bytes)
            }
            Ty::Resource(name, capabilities) => {
                return self.resource(name, capabilities, &Default::default())
            }
            _ => {}
        }
        let Ty::Record(record) = ty else {
            return None;
        };
        if record.nominal.as_ref().is_some_and(|n| !n.args.is_empty())
            || record.parameter.is_some()
            || record
                .destructor
                .as_ref()
                .is_some_and(|d| !d.types.is_empty() || !d.enabled)
        {
            return None;
        }
        let shape = self.declaration(&record.name, 0)?;
        let tagged = matches!(&shape, Shape::Class(class) if class.tag.is_some());
        let agrees = matches!(shape, Shape::Class(_)) == record.nominal.is_some()
            && tagged == record.invariant.is_some()
            && shape.layout().as_ref() == Some(&record.layout)
            && shape.copy() == record.copyable
            && shape.droppable() == record.droppable
            && shape.droppable() != record.has_linear;
        agrees.then_some(shape)
    }

    /// After checking, every body may use only scalars and shapes, locals,
    /// operators, construction, field access, control flow and calls of this
    /// module's functions; anything else could carry effects or ownership
    /// that an empty summary would hide.
    fn body(&self, block: &[crate::syntax::Stmt]) -> bool {
        block.iter().all(|stmt| match &stmt.kind {
            StmtKind::Let { value, .. }
            | StmtKind::Eval(value)
            | StmtKind::Return(value)
            | StmtKind::Assign { value, .. }
            | StmtKind::AssignName { value, .. } => self.expr(value),
            StmtKind::Store {
                indirect, value, ..
            } => {
                if *indirect {
                    self.references.set(true);
                }
                self.expr(value)
            }
            StmtKind::If {
                condition,
                then_body,
                else_body,
            } => self.expr(condition) && self.body(then_body) && self.body(else_body),
            StmtKind::While { condition, body } => self.expr(condition) && self.body(body),
            // By-value matches on tagged classes of the slice; a borrowed
            // operand has a reference type and is rejected by `expr`.
            StmtKind::Match { value, arms, .. } => {
                self.expr(value) && arms.iter().all(|arm| self.body(&arm.body))
            }
            StmtKind::Declare { target, ty, .. } => {
                target.as_deref().is_none_or(|target| self.expr(target))
                    && ty.as_ref().is_none_or(|ty| self.ty(ty, true).is_some())
            }
            StmtKind::Block(body) => self.body(body),
            _ => false,
        })
    }

    fn expr(&self, expr: &crate::syntax::Expr) -> bool {
        if matches!(
            expr.kind,
            ExprKind::ByteString(_)
                | ExprKind::ReadRef { .. }
                | ExprKind::BorrowPlace { .. }
                | ExprKind::Borrow(_)
                | ExprKind::BorrowMut(_)
                | ExprKind::Deref(_)
        ) || matches!(
            &expr.checked_ty,
            Some(Ty::SharedRef(_) | Ty::MutRef(_) | Ty::Slice(_))
        ) {
            self.references.set(true);
        }
        let typed = expr
            .checked_ty
            .as_ref()
            .is_none_or(|ty| self.ty(ty, true).is_some());
        typed
            && match &expr.kind {
                ExprKind::Unit
                | ExprKind::Boolean(_)
                | ExprKind::Integer { .. }
                | ExprKind::ByteString(_)
                | ExprKind::Read { .. }
                | ExprKind::ReadPlace { .. }
                | ExprKind::ReadRef { .. }
                | ExprKind::BorrowPlace { .. } => true,
                ExprKind::Borrow(value) | ExprKind::BorrowMut(value) | ExprKind::Deref(value) => {
                    self.expr(value)
                }
                ExprKind::Unary { value, .. } | ExprKind::Field { value, .. } => self.expr(value),
                ExprKind::Binary { left, right, .. } => self.expr(left) && self.expr(right),
                // An exchange through `&mut`: a write the default domain covers.
                ExprKind::Replace { target, value } => self.expr(target) && self.expr(value),
                ExprKind::Record { fields, .. } => fields.iter().all(|(_, value)| self.expr(value)),
                ExprKind::Construct { types, fields, .. } => {
                    types.is_empty() && fields.iter().all(|(_, value)| self.expr(value))
                }
                ExprKind::Call { types, args, .. } => {
                    types.is_empty() && args.iter().all(|arg| self.expr(arg))
                }
                ExprKind::MatchValue(value) => {
                    self.body(std::slice::from_ref(&value.declare))
                        && self.body(std::slice::from_ref(&value.statement))
                }
                _ => false,
            }
    }
}

fn last_segment(name: &str) -> &str {
    name.rsplit("::").next().unwrap_or(name)
}

/// `<module>::<Name>` directly in `module`.
fn owned_by(module: &[u8], identity: &[u8]) -> bool {
    identity.len() > module.len() + 2
        && identity.starts_with(module)
        && &identity[module.len()..module.len() + 2] == b"::"
        && !identity[module.len() + 2..].contains(&b':')
}

/// Source declarations of a dependency interface for an EMIT stub, in the
/// supported slice: its concepts, transparent shapes and classes (with their
/// tag tables) whose fields stay in the dependency, and its functions with
/// their borrow and ownership summaries. Other public names are deferred:
/// using them is outside the slice rather than absent.
fn stub_source(dependency: &Interface) -> crate::project::Stub {
    fn ty(shape: &Shape, module: &[u8], aliases: &mut String, next: &mut usize) -> Option<String> {
        let local = |identity: &[u8]| {
            owned_by(module, identity)
                .then(|| String::from_utf8_lossy(&identity[module.len() + 2..]).into_owned())
        };
        Some(match shape {
            Shape::Scalar(_) => String::from_utf8_lossy(&shape.text()).into_owned(),
            Shape::Class(class) => local(&class.identity)?,
            Shape::Capped(inner, caps) => {
                let mut text = ty(inner, module, aliases, next)?;
                // `~C` appears only on by-value parameters (§2.2).
                for (concept, consumed) in caps {
                    text.push_str(if *consumed { " ~" } else { " +" });
                    text.push_str(&local(concept)?);
                }
                text
            }
            Shape::Ref(inner) => format!("&{}", ty(inner, module, aliases, next)?),
            Shape::MutRef(inner) => format!("&mut {}", ty(inner, module, aliases, next)?),
            Shape::Bytes => "&[u8]".to_owned(),
            Shape::Record { union, fields } => {
                let name = format!("shape__{next}");
                *next += 1;
                let mut body = Vec::new();
                for (field, shape) in fields {
                    let field = String::from_utf8_lossy(field);
                    body.push(format!("{field}: {}", ty(shape, module, aliases, next)?));
                }
                let open = if *union { "union { " } else { "{ " };
                aliases.push_str(&format!("type {name} = {open}{} }};\n", body.join(", ")));
                name
            }
        })
    }
    let module = &dependency.module;
    let mut text = String::new();
    let mut deferred = std::collections::BTreeSet::new();
    let mut next = 0;
    for concept in &dependency.concepts {
        text.push_str(&format!(
            "pub linear concept {} {{}}\n",
            String::from_utf8_lossy(concept)
        ));
    }
    for record in &dependency.types {
        let name = String::from_utf8_lossy(&record.name).into_owned();
        let mut aliases = String::new();
        let declaration = (|| match &record.shape {
            Shape::Record { union, fields } => {
                let mut body = Vec::new();
                for (field, shape) in fields {
                    let field = String::from_utf8_lossy(field);
                    body.push(format!(
                        "{field}: {}",
                        ty(shape, module, &mut aliases, &mut next)?
                    ));
                }
                let open = if *union { "union { " } else { "{ " };
                Some(format!("pub type {name} = {open}{} }};\n", body.join(", ")))
            }
            Shape::Class(class) => {
                let mut members = Vec::new();
                for (field, shape, private) in &class.fields {
                    let visibility = if *private { "priv" } else { "pub" };
                    let field = String::from_utf8_lossy(field);
                    let shape = ty(shape, module, &mut aliases, &mut next)?;
                    members.push(format!("{visibility} {field}: {shape}"));
                }
                // A tag table restates its §2.6 invariant, cases in table
                // order, and the public match names when it has them.
                if let Some(tag) = &class.tag {
                    let (field, payload) = (
                        String::from_utf8_lossy(&tag.field),
                        String::from_utf8_lossy(&tag.payload),
                    );
                    let cases = (tag.members.iter())
                        .map(|(member, _, value)| {
                            let member = String::from_utf8_lossy(member);
                            format!("(self.{field} == {value} && active(self.{payload}.{member}))")
                        })
                        .collect::<Vec<_>>();
                    members.push(format!("invariant({})", cases.join(" || ")));
                    let names = (tag.members.iter())
                        .map(|(member, public, _)| {
                            let public = String::from_utf8_lossy(public.as_ref()?);
                            Some(format!("{public}: {}", String::from_utf8_lossy(member)))
                        })
                        .collect::<Option<Vec<_>>>();
                    if let Some(names) = names {
                        members.push(format!("pub match {{ {} }}", names.join(", ")));
                    }
                }
                if class.copy {
                    members.push("pub copy".to_owned());
                }
                if class.destructor {
                    members.push("drop(&mut self) { }".to_owned());
                }
                Some(format!("pub class {name} {{ {} }}\n", members.join(", ")))
            }
            _ => None,
        })();
        match declaration {
            Some(declaration) => {
                text.push_str(&aliases);
                text.push_str(&declaration);
            }
            None => {
                deferred.insert(name);
            }
        }
    }
    /// The names along a path from a parameter or result shape: `.a.b`,
    /// a variant step as its union field and member.
    fn named(mut shape: &Shape, path: &[PathStep]) -> Option<String> {
        fn step(shape: &Shape, index: usize) -> Option<(&[u8], &Shape)> {
            let mut shape = shape;
            while let Shape::Ref(inner) | Shape::MutRef(inner) | Shape::Capped(inner, _) = shape {
                shape = inner;
            }
            match shape {
                Shape::Record { fields, .. } => fields.get(index).map(|(n, s)| (&n[..], s)),
                Shape::Class(class) => class.fields.get(index).map(|(n, s, _)| (&n[..], s)),
                _ => None,
            }
        }
        let mut text = String::new();
        for step_at in path {
            let names = match *step_at {
                PathStep::Field(index) => vec![index],
                PathStep::Variant {
                    payload, member, ..
                } => vec![payload, member],
            };
            for index in names {
                let (name, next) = step(shape, index)?;
                text.push('.');
                text.push_str(&String::from_utf8_lossy(name));
                shape = next;
            }
        }
        Some(text)
    }
    // A function is stated by its signature, borrow source and ownership
    // summary; its stub body never returns, so it checks for any result.
    // Emit re-derives each stub's summary and rejects one that differs.
    for export in &dependency.exports {
        let name = String::from_utf8_lossy(&export.name).into_owned();
        let mut aliases = String::new();
        let declaration = (|| {
            // Stage 0 states one parameter source per reference leaf;
            // several sources of one leaf, or a static one only a body can
            // establish, stay deferred.
            let mut ensures = match export.borrows.as_slice() {
                [] => String::new(),
                [Borrow::Param {
                    output,
                    param,
                    path,
                    ..
                }] if output.is_empty() => {
                    let path = named(export.params.get(*param)?, &field_path(path))?;
                    format!(" ensures borrows {{ return <- p{param}{path}; }}")
                }
                borrows if !export.ret.is_reference() => {
                    let mut clauses = String::new();
                    for borrow in borrows {
                        let Borrow::Param {
                            output,
                            param,
                            path,
                            ..
                        } = borrow
                        else {
                            return None;
                        };
                        let output = named(&export.ret, &field_path(output))?;
                        let path = named(export.params.get(*param)?, &field_path(path))?;
                        clauses.push_str(&format!(" return{output} <- p{param}{path};"));
                    }
                    format!(" ensures borrows {{{clauses} }}")
                }
                _ => return None,
            };
            // An explicit domain is restated; `writes()` only matters with a
            // `&mut` parameter, where omitting it means the default.
            let writes = match &export.writes {
                Writes::Default => String::new(),
                Writes::Paths(entries)
                    if entries.is_empty()
                        && !export.params.iter().any(|p| matches!(p, Shape::MutRef(_))) =>
                {
                    String::new()
                }
                Writes::Paths(entries) => {
                    let mut named_entries = Vec::new();
                    for (param, path) in entries {
                        let path = named(export.params.get(*param)?, &field_path(path))?;
                        named_entries.push(format!("p{param}{path}"));
                    }
                    format!(" writes({})", named_entries.join(", "))
                }
            };
            let mut clauses = String::new();
            for entry in &export.ownership {
                let shape = export.params.get(entry.param)?;
                let input = format!("p{}{}", entry.param, named(shape, &entry.path)?);
                match &entry.dest {
                    None => {}
                    Some(Dest::Return(path)) => {
                        let output = named(&export.ret, path)?;
                        clauses.push_str(&format!(" return{output} <- {input};"));
                    }
                    Some(Dest::Cases(paths)) => {
                        for path in paths {
                            let output = named(&export.ret, path)?;
                            clauses.push_str(&format!(" return{output} <- {input};"));
                        }
                    }
                    Some(Dest::Storage { param, path }) => {
                        let output = named(export.params.get(*param)?, path)?;
                        clauses.push_str(&format!(" p{param}{output} <- {input};"));
                    }
                }
                // A by-value root states its consumption as `~C` on its type.
                let stated: Vec<&Vec<u8>> = match shape {
                    Shape::Capped(_, caps) if entry.path.is_empty() => caps
                        .iter()
                        .filter(|(_, consumed)| *consumed)
                        .map(|(concept, _)| concept)
                        .collect(),
                    _ => Vec::new(),
                };
                let mut consume = String::new();
                for concept in entry.consumed.iter().filter(|c| !stated.contains(c)) {
                    if !owned_by(module, concept) {
                        return None;
                    }
                    consume.push_str(&format!(
                        " ~{}",
                        String::from_utf8_lossy(&concept[module.len() + 2..])
                    ));
                }
                if !consume.is_empty() {
                    clauses.push_str(&format!(" consume {input}{consume};"));
                }
            }
            if !clauses.is_empty() {
                ensures.push_str(&format!(" ensures ownership {{{clauses} }}"));
            }
            let mut params = Vec::new();
            for (index, shape) in export.params.iter().enumerate() {
                params.push(format!(
                    "p{index}: {}",
                    ty(shape, module, &mut aliases, &mut next)?
                ));
            }
            let ret = match export.ret.text().as_slice() {
                b"void" => String::new(),
                _ => format!(" -> {}", ty(&export.ret, module, &mut aliases, &mut next)?),
            };
            Some(format!(
                "pub fn {name}({}){ret}{writes}{ensures} {{ while true {{ }} }}\n",
                params.join(", ")
            ))
        })();
        match declaration {
            Some(declaration) => {
                text.push_str(&aliases);
                text.push_str(&declaration);
            }
            None => {
                deferred.insert(name);
            }
        }
    }
    crate::project::Stub::Interface { text, deferred }
}

fn emit(bundle: &Bundle, dependencies: &[Interface]) -> Res<Vec<u8>> {
    let strings = [
        &bundle.package,
        &bundle.module,
        &bundle.spec,
        &bundle.target.abi,
        &bundle.target.endian,
        &bundle.target.layout,
        &bundle.trust,
    ];
    if !strings.iter().all(|s| is_printable(s))
        || !bundle
            .deps
            .iter()
            .all(|dep| is_printable(&dep.module) && is_printable(&dep.sha256))
    {
        return malformed("interface strings must be printable ASCII");
    }
    if [
        &bundle.spec,
        &bundle.target.abi,
        &bundle.target.endian,
        &bundle.target.layout,
    ]
    .iter()
    .any(|s| s.is_empty())
        || bundle.target.ptr_bits == 0
        || bundle.trust.is_empty()
    {
        return malformed("spec, target and trust binding must be non-empty");
    }
    if !is_fingerprint(&bundle.tool) {
        return provenance("tool fingerprint is not an exact producer build");
    }
    // The bundle identity is validated: `<package>::<module path>`, ASCII.
    let package_len = module_package(&bundle.module)
        .expect("validated module")
        .len();
    let module_path = String::from_utf8_lossy(&bundle.module[package_len + 2..]).into_owned();
    let Ok(source) = std::str::from_utf8(&bundle.source) else {
        return malformed("source is not UTF-8");
    };
    // Plain stub text per supplied dependency: interface shapes stay here.
    let stubs: std::collections::BTreeMap<Vec<u8>, crate::project::Stub> = dependencies
        .iter()
        .map(|dependency| (dependency.module.clone(), stub_source(dependency)))
        .collect();
    let (functions, checked, aliases) = crate::project::check_module_source(
        source,
        &module_path,
        aggregate_scope,
        |alias, module| {
            // Without an alias mapping the request says nothing about the
            // package (C1344): that stays outside the subset, not a mismatch.
            let package = if alias == "root" {
                Some(bundle.package.as_slice())
            } else {
                let found = bundle
                    .aliases
                    .iter()
                    .find(|(known, _)| known == alias.as_bytes());
                found.map(|(_, package)| package.as_slice())
            };
            let Some(package) = package else {
                return crate::project::Stub::Open;
            };
            let canonical = [package, b"::", module.as_bytes()].concat();
            if !bundle.deps.iter().any(|dep| dep.module == canonical) {
                return crate::project::Stub::Undeclared;
            }
            stubs.get(&canonical).cloned().unwrap_or_default()
        },
    )
    .map_err(classify)?;
    // B3a capability primitives are trusted: the build binds them exactly
    // when the module declares some (J1 §5 `trust_binding`).
    let primitives = checked.program.functions.iter().any(|f| f.trusted);
    if primitives != (bundle.trust == b"linear-cap-v1") {
        return semantic(if primitives {
            "capability primitives need the 'linear-cap-v1' trust binding"
        } else {
            "the 'linear-cap-v1' trust binding needs a capability primitive"
        });
    }
    let shapes = Shapes {
        declarations: checked
            .program
            .types
            .iter()
            .map(|declaration| (declaration.name.as_str(), declaration))
            .collect(),
        module: &bundle.module,
        packages: aliases
            .iter()
            .map(|alias| match alias.as_str() {
                "root" => bundle.package.clone(),
                alias => (bundle.aliases.iter())
                    .find(|(known, _)| known == alias.as_bytes())
                    .map_or_else(Vec::new, |(_, package)| package.clone()),
            })
            .collect(),
        concepts: checked
            .program
            .types
            .iter()
            .filter(|d| d.kind == DeclKind::Linear)
            .map(|d| d.name.as_str())
            .collect(),
        references: std::cell::Cell::new(false),
    };
    let mut types = Vec::new();
    let mut concepts = Vec::new();
    for declaration in &checked.program.types {
        if !shapes.own(&declaration.name) {
            continue;
        }
        if declaration.kind == DeclKind::Linear {
            if declaration.public {
                concepts.push(last_segment(&declaration.name).as_bytes().to_vec());
            }
            continue;
        }
        let Some(shape) = shapes.declaration(&declaration.name, 0) else {
            return unsupported(format!(
                "type '{}' is outside aggregate-v1",
                last_segment(&declaration.name)
            ));
        };
        if shape.layout().is_none() {
            return unsupported(format!(
                "type '{}' has no target layout",
                last_segment(&declaration.name)
            ));
        }
        if declaration.public {
            types.push(TypeRecord {
                name: last_segment(&declaration.name).as_bytes().to_vec(),
                shape,
            });
        }
    }
    let mut exports = Vec::new();
    for function in &checked.program.functions {
        let own = shapes.own(&function.name);
        let name = last_segment(&function.name);
        // A dependency stub function must restate its interface record:
        // Stage 0 re-derives its summary below and the two must agree.
        let stated = if own {
            None
        } else {
            let identity = shapes.identity(&function.name);
            let record = dependencies
                .iter()
                .filter(|dependency| owned_by(&dependency.module, &identity))
                .flat_map(|dependency| dependency.exports.iter())
                .find(|export| export.name == name.as_bytes());
            let Some(record) = record else {
                continue;
            };
            Some(record)
        };
        if own
            && !function.trusted
            && !function
                .body
                .as_deref()
                .is_some_and(|body| shapes.body(body))
        {
            return unsupported(format!(
                "a body of '{name}' uses values outside aggregate-v1"
            ));
        }
        let signature = (|| {
            let fields = |path: &[crate::ownership::Step]| {
                path.iter()
                    .map(|step| match step {
                        crate::ownership::Step::Field(i) => Some(*i),
                        _ => None,
                    })
                    .collect::<Option<Vec<_>>>()
            };
            // Per-leaf sources of a record result (D077); split pairs of
            // `&mut [T]` halves are outside resource-v1.
            let mut leaves = function
                .borrow_leaves
                .iter()
                .map(|leaf| {
                    if leaf.pair.is_some() {
                        return None;
                    }
                    Some(Borrow::Param {
                        output: leaf.output.clone(),
                        param: leaf.param,
                        shared: !leaf.exclusive,
                        path: fields(&leaf.path)?,
                    })
                })
                .collect::<Option<Vec<_>>>()?;
            leaves.sort();
            let mut export = Export {
                name: name.as_bytes().to_vec(),
                params: function
                    .params
                    .iter()
                    .map(|param| match &param.ty {
                        Ty::Resource(name, capabilities) => {
                            shapes.resource(name, capabilities, &param.consumed)
                        }
                        _ if !param.consumed.is_empty() => None,
                        ty => shapes.ty(ty, false),
                    })
                    .collect::<Option<Vec<_>>>()?,
                ret: shapes.ty(&function.result, true)?,
                borrows: match &function.borrow_contract {
                    None => leaves,
                    Some(crate::borrow::ReturnSource::Static) => vec![Borrow::Static],
                    Some(crate::borrow::ReturnSource::Param { param, path }) => {
                        vec![Borrow::Param {
                            output: Vec::new(),
                            param: *param,
                            shared: !matches!(function.result, Ty::MutRef(_)),
                            path: fields(path)?,
                        }]
                    }
                },
                ownership: {
                    let fields = |path: &[crate::ownership::Step]| {
                        path.iter()
                            .map(|step| match *step {
                                crate::ownership::Step::Field(i) => Some(PathStep::Field(i)),
                                crate::ownership::Step::Variant {
                                    tag,
                                    payload,
                                    value,
                                    member,
                                } => Some(PathStep::Variant {
                                    tag,
                                    payload,
                                    value,
                                    member,
                                }),
                                _ => None,
                            })
                            .collect::<Option<Vec<_>>>()
                    };
                    let mut entries = function
                        .contract
                        .iter()
                        .map(|leaf| {
                            let mut consumed = leaf
                                .consumed
                                .iter()
                                .map(|c| shapes.concept(c))
                                .collect::<Option<Vec<_>>>()?;
                            consumed.sort();
                            Some(Ownership {
                                param: leaf.param,
                                path: fields(&leaf.path)?,
                                consumed,
                                dest: match &leaf.output {
                                    None => None,
                                    Some(crate::ownership::Destination::Return(path)) => {
                                        Some(Dest::Return(fields(path)?))
                                    }
                                    Some(crate::ownership::Destination::Storage {
                                        param,
                                        path,
                                    }) => Some(Dest::Storage {
                                        param: *param,
                                        path: fields(path)?,
                                    }),
                                    Some(crate::ownership::Destination::ReturnCases(paths)) => {
                                        let mut paths = paths
                                            .iter()
                                            .map(|path| fields(path))
                                            .collect::<Option<Vec<_>>>()?;
                                        paths.sort();
                                        Some(Dest::Cases(paths))
                                    }
                                },
                            })
                        })
                        .collect::<Option<Vec<_>>>()?;
                    entries.sort_by(|a, b| (a.param, &a.path).cmp(&(b.param, &b.path)));
                    entries
                },
                writes: Writes::Default,
            };
            export.writes = Writes::of(function.write_domain.as_deref(), &export.params);
            Some(export)
        })();
        if let Some(record) = stated {
            if signature.as_ref() != Some(record) {
                return unsupported(format!(
                    "the stub of dependency function '{name}' does not restate its interface record"
                ));
            }
            continue;
        }
        let Some(export) = signature else {
            return unsupported(format!("the signature of '{name}' is outside aggregate-v1"));
        };
        if functions.iter().any(|f| f.public && f.name == name) {
            exports.push(export);
        }
    }
    types.sort_by(|a, b| a.name.cmp(&b.name));
    exports.sort_by(|a, b| a.name.cmp(&b.name));
    concepts.sort();
    // Likewise every concept a public type names must have a record.
    let mut named = Vec::new();
    for record in &types {
        record.shape.concepts_of(&mut named);
    }
    if let Some(concept) = named.iter().find(|concept| {
        owned_by(&bundle.module, concept)
            && !concepts
                .iter()
                .any(|c| [&bundle.module[..], b"::", c].concat() == **concept)
    }) {
        return unsupported(format!(
            "private concept '{}' appears in the public interface",
            String::from_utf8_lossy(concept)
        ));
    }
    // A reader resolves every class against the exported type records, so
    // a private class must not leak into the public interface.
    let exported: Vec<&Shape> = types.iter().map(|t| &t.shape).collect();
    let mut reachable = Vec::new();
    for record in &types {
        record.shape.classes_inside(&mut reachable);
    }
    for export in &exports {
        for ty in export.params.iter().chain([&export.ret]) {
            ty.classes_of(&mut reachable);
        }
    }
    if let Some(class) = reachable.iter().find(|class| {
        owned_by(&bundle.module, &class.identity)
            && !exported
                .iter()
                .any(|t| matches!(t, Shape::Class(c) if c.identity == class.identity))
    }) {
        return unsupported(format!(
            "private class '{}' appears in the public interface",
            String::from_utf8_lossy(&class.identity)
        ));
    }
    let interface = Interface {
        package: bundle.package.clone(),
        module: bundle.module.clone(),
        spec: bundle.spec.clone(),
        target: bundle.target.clone(),
        deps: bundle.deps.clone(),
        concepts,
        types,
        exports,
    };
    if shapes.references.get() && !interface.resource() {
        return unsupported("references in bodies need a resource-v1 interface");
    }
    let cappui = interface.canonical();
    let record = CheckRecord {
        bundle,
        format: interface.format(),
        interface_sha256: sha256_hex(&cappui),
        source_sha256: sha256_hex(&bundle.source),
    };
    let check_bytes = record.canonical();
    let mut out = Vec::new();
    out.extend_from_slice(b"{\"cappui\":");
    put_str(&mut out, &cappui);
    out.extend_from_slice(b",\"check\":");
    put_str(&mut out, &check_bytes);
    out.extend_from_slice(
        format!(
            ",\"deps\":{},\"exports\":{},\"interface_sha256\":",
            interface.deps.len(),
            interface.exports.len()
        )
        .as_bytes(),
    );
    put_str(&mut out, record.interface_sha256.as_bytes());
    out.extend_from_slice(b",\"mode\":\"emit\",\"source_sha256\":");
    put_str(&mut out, record.source_sha256.as_bytes());
    out.extend_from_slice(b",\"status\":\"ok\"}\n");
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn writes_are_empty_the_default_or_canonical_paths() {
        let read = |text: &[u8]| read_writes(&parse_json(text).unwrap(), 3);
        let entry = |param: usize, path: &str| {
            format!(r#"{{"kind":"param","param":{param},"path":[{path}]}}"#)
        };
        let a = entry(0, r#"{"i":1,"k":"field"}"#);
        let b = entry(0, r#"{"i":1,"k":"field"},{"i":0,"k":"field"}"#);
        let c = entry(1, "");
        assert_eq!(read(b"[]").unwrap(), Writes::Paths(Vec::new()));
        assert_eq!(read(br#"[{"kind":"default"}]"#).unwrap(), Writes::Default);
        assert_eq!(
            read(format!("[{},{c}]", entry(0, "")).as_bytes()).unwrap(),
            Writes::Paths(vec![(0, vec![]), (1, vec![])])
        );
        assert_eq!(
            read(format!("[{a},{c}]").as_bytes()).unwrap(),
            Writes::Paths(vec![(0, vec![1]), (1, vec![])])
        );
        let variant = entry(
            0,
            r#"{"k":"variant","member":0,"payload":1,"tag":0,"value":0}"#,
        );
        for (text, kind) in [
            (
                br#"[{"kind":"default"},{"kind":"default"}]"#.to_vec(),
                Rejection::Malformed,
            ),
            (
                br#"[{"kind":"default","param":0}]"#.to_vec(),
                Rejection::Malformed,
            ),
            (
                format!(r#"[{a},{{"kind":"default"}}]"#).into_bytes(),
                Rejection::Malformed,
            ),
            (
                br#"[{"kind":"param","param":0}]"#.to_vec(),
                Rejection::Malformed,
            ),
            (br#"[{"param":0}]"#.to_vec(), Rejection::Malformed),
            (br#"{}"#.to_vec(), Rejection::Malformed),
            (format!("[{c},{a}]").into_bytes(), Rejection::Malformed),
            (format!("[{a},{a}]").into_bytes(), Rejection::Malformed),
            (format!("[{a},{b}]").into_bytes(), Rejection::Malformed),
            (format!("[{variant}]").into_bytes(), Rejection::Unsupported),
            (
                br#"[{"kind":"bytes","param":0,"path":[]}]"#.to_vec(),
                Rejection::Unsupported,
            ),
        ] {
            let failure = read(&text).unwrap_err();
            assert_eq!(failure.kind, kind, "{}", String::from_utf8_lossy(&text));
        }
    }

    /// Consumption reaches Stage 0 interfaces only through capability
    /// primitives; the reader's own acceptance of `~` is checked here.
    #[test]
    fn consumed_capabilities_read_back_canonically() {
        let word = std::mem::size_of::<usize>();
        let text = format!(
            concat!(
                r#"{{"deps":[],"features":["aggregate-v1","resource-v1","scalar-v1"],"format":2,"kind":"header","module":"root::main","package":"root","spec":"0.4","target":{{"abi":"c11-v1","endian":"little","layout":"c11-v1","ptr_bits":64}}}}"#,
                "\n",
                r#"{{"kind":"concept","linear":true,"name":"A","visibility":"pub"}}"#,
                "\n",
                r#"{{"kind":"concept","linear":true,"name":"B","visibility":"pub"}}"#,
                "\n",
                r#"{{"allow_drop":true,"capabilities":[],"copy":false,"destructor":null,"fields":[],"kind":"type","layout":{{"align":{w},"size":{w}}},"name":"Ticket","shape":"class","tag":null,"visibility":"pub"}}"#,
                "\n",
                r#"{{"borrows":[],"effects":[],"kind":"fn","name":"close","ownership":[{{"consumed":["root::main::A","root::main::B"],"dest":null,"input_param":0,"input_path":[]}}],"params":["root::main::Ticket ~root::main::A ~root::main::B"],"reads":[],"ret":"void","visibility":"pub","writes":[]}}"#,
                "\n",
                r#"{{"borrows":[],"effects":[],"kind":"fn","name":"spend","ownership":[{{"consumed":["root::main::B"],"dest":{{"kind":"return","path":[]}},"input_param":0,"input_path":[]}}],"params":["root::main::Ticket +root::main::A ~root::main::B"],"reads":[],"ret":"root::main::Ticket +root::main::A","visibility":"pub","writes":[]}}"#,
                "\n",
            ),
            w = word
        );
        let (interface, format) = Interface::read(text.as_bytes()).unwrap();
        assert_eq!(format, 2);
        assert_eq!(interface.canonical(), text.as_bytes());
        // Partial consumption without `~` is stated by the entry alone, and
        // a `~` capability the entry does not consume is a mismatch.
        let explicit = text.replace(
            "+root::main::A ~root::main::B\"]",
            "+root::main::A +root::main::B\"]",
        );
        assert!(Interface::read(explicit.as_bytes()).is_ok());
        let unconsumed = text.replace(r#""consumed":["root::main::B"]"#, r#""consumed":[]"#);
        let failure = Interface::read(unconsumed.as_bytes()).err().unwrap();
        assert_eq!(failure.kind, Rejection::Semantic);
    }

    #[test]
    fn sha256_matches_fips_vectors() {
        assert_eq!(
            sha256_hex(b""),
            "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
        );
        assert_eq!(
            sha256_hex(b"abc"),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
        assert_eq!(
            sha256_hex(b"abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq"),
            "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"
        );
        // The J1 fixed manifest sample.
        assert_eq!(
            sha256_hex(b"[modules]\nmain = \"main.cappu\"\n"),
            "ea112f63155e5abc9605fa6dd6369253de17c30f76c9a37116dea263a2cdc0b1"
        );
    }

    #[test]
    fn json_is_strict_and_canonical() {
        assert!(parse_json(b"{\"a\":1,\"b\":[true,null,\"x\\\"\"]}").is_some());
        for bad in [
            &b"{\"b\":1,\"a\":2}"[..],
            b"{\"a\":1,\"a\":2}",
            b"{\"a\": 1}",
            b"{\"a\":-0}",
            b"{\"a\":01}",
            b"{\"a\":1.0}",
            b"{\"a\":1e3}",
            b"{\"a\":\"\\n\"}",
            b"{\"a\":\"\\/\"}",
            b"{\"a\":\"\x01\"}",
            b"{\"a\":1}x",
        ] {
            assert!(
                parse_json(bad).is_none(),
                "{}",
                String::from_utf8_lossy(bad)
            );
        }
    }

    #[test]
    fn shapes_round_trip_and_classify_out_of_scope_types() {
        let point = Shape::Class(std::rc::Rc::new(Class {
            identity: b"root::geo::Point".to_vec(),
            fields: vec![(b"x".to_vec(), Shape::Scalar(Scalar::I32), true)],
            copy: false,
            tag: None,
            destructor: false,
        }));
        let classes = Classes {
            module: b"root::geo".to_vec(),
            known: [(b"root::geo::Point".to_vec(), point.clone())].into(),
            ..Classes::default()
        };
        let parse = |text: &[u8], allow_void| Shape::parse(text, allow_void, &classes);
        for text in [
            &b"i32"[..],
            b"{}",
            b"{x:i32,y:u8}",
            b"union{a:u32,b:{c:bool}}",
            b"root::geo::Point",
            b"{p:root::geo::Point,q:bool}",
        ] {
            let shape = parse(text, false).unwrap().unwrap();
            assert_eq!(shape.text(), text);
        }
        assert!(!parse(b"{p:root::geo::Point}", false)
            .unwrap()
            .unwrap()
            .copy());
        assert!(parse(b"{p:i32}", false).unwrap().unwrap().copy());
        assert_eq!(
            parse(b"void", true).unwrap().unwrap(),
            Shape::Scalar(Scalar::Void)
        );
        for text in [&b"&i32"[..], b"&{x:i32}", b"&[u8]", b"&root::geo::Point"] {
            let shape = Shape::parse_signature(text, false, &classes).unwrap();
            assert!(shape.is_reference() && shape.copy());
            assert_eq!(shape.text(), text);
        }
        for text in [&b"&mut i32"[..], b"&mut {x:i32}", b"&mut root::geo::Point"] {
            let shape = Shape::parse_signature(text, false, &classes).unwrap();
            assert!(shape.is_reference() && !shape.copy());
            assert_eq!(shape.text(), text);
        }
        // Transparent records hold direct references (D077).
        for (text, copy) in [
            (&b"{r:&i32,s:&[u8]}"[..], true),
            (b"{r:&mut root::geo::Point}", false),
            (b"{a:{r:&{x:i32}},b:bool}", true),
        ] {
            let shape = Shape::parse_signature(text, false, &classes).unwrap();
            assert!(shape.holds_reference() && !shape.is_reference());
            assert_eq!((shape.copy(), shape.droppable()), (copy, true));
            assert_eq!(shape.text(), text);
        }
        for text in [
            &b"&&i32"[..],
            b"&mut [u8]",
            b"&mut &i32",
            b"&[i32]",
            b"{r:&mut [u8]}",
            b"union{r:&i32}",
            b"union{x:{r:&i32}}",
            b"{u:union{x:{r:&i32}}}",
            b"&{r:&i32}",
            b"{r:&{s:&i32}}",
            b"&void",
        ] {
            let failure = Shape::parse_signature(text, true, &classes).unwrap_err();
            assert_eq!(
                failure.kind,
                Rejection::Unsupported,
                "{}",
                String::from_utf8_lossy(text)
            );
        }
        // A class of this module without a record yet waits for resolution.
        assert!(parse(b"{a:root::geo::Line}", false).unwrap().is_none());
        let layout = parse(b"{x:u8,y:usize}", false)
            .unwrap()
            .unwrap()
            .layout()
            .unwrap();
        assert_eq!(
            (layout.size, layout.align, layout.offsets),
            (16, 8, vec![0, 8])
        );
        for (text, kind) in [
            (&b"&[i32]"[..], Rejection::Unsupported),
            (b"Option<i32>", Rejection::Unsupported),
            // Other modules the header does not expect.
            (b"root::main::C", Rejection::Semantic),
            (b"root::geo::Point +root::other::Live", Rejection::Semantic),
            (b"root::geo::inner::C", Rejection::Semantic),
            (b"void", Rejection::Unsupported),
            (b"{x:i32", Rejection::Malformed),
            (b"{x:i32,x:u8}", Rejection::Malformed),
            (b"{x:i32} ", Rejection::Malformed),
            (b"root::", Rejection::Malformed),
            (b"", Rejection::Malformed),
        ] {
            let failure = parse(text, false).unwrap_err();
            assert_eq!(failure.kind, kind, "{}", String::from_utf8_lossy(text));
        }
    }

    /// Stage 0 never emits a destructor over a linear field (E2014) or a
    /// field-less destructor class, so the reader's verdicts on them are
    /// checked on hand-written records.
    #[test]
    fn destructor_classes_hold_droppable_storage() {
        let w = std::mem::size_of::<usize>();
        let header = |features: &str| {
            format!(
                r#"{{"deps":[],"features":[{features}],"format":2,"kind":"header","module":"root::main","package":"root","spec":"0.4","target":{{"abi":"c11-v1","endian":"little","layout":"c11-v1","ptr_bits":64}}}}"#
            )
        };
        let dtor = r#"{"deps":[],"writes":[{"kind":"default"}]}"#;
        let guard = |field: &str, size: usize, shape: &str| {
            format!(
                r#"{{"allow_drop":true,"capabilities":[],"copy":false,"destructor":{dtor},"fields":[{{"align":{size},"name":"n","offset":0,"size":{size},"ty":"{field}","visibility":"priv"}}],"kind":"type","layout":{{"align":{size},"size":{size}}},"name":"Guard","shape":"{shape}","tag":null,"visibility":"pub"}}"#
            )
        };
        let plain = format!(
            "{}\n{}\n",
            header(r#""aggregate-v1","resource-v1","scalar-v1""#),
            guard("i32", 4, "class")
        );
        let (interface, _) = Interface::read(plain.as_bytes()).unwrap();
        assert_eq!(interface.canonical(), plain.as_bytes());
        let linear = format!(
            concat!(
                "{}\n",
                r#"{{"kind":"concept","linear":true,"name":"Live","visibility":"pub"}}"#,
                "\n{}\n",
                r#"{{"allow_drop":true,"capabilities":[],"copy":false,"destructor":null,"fields":[],"kind":"type","layout":{{"align":{w},"size":{w}}},"name":"Ticket","shape":"class","tag":null,"visibility":"pub"}}"#,
                "\n",
            ),
            header(r#""aggregate-v1","resource-v1","scalar-v1""#),
            guard("root::main::Ticket +root::main::Live", w, "class"),
            w = w
        );
        let record = plain.replace(r#""shape":"class""#, r#""shape":"record""#);
        let empty = format!(
            concat!(
                "{}\n",
                r#"{{"allow_drop":true,"capabilities":[],"copy":false,"destructor":{dtor},"fields":[],"kind":"type","layout":{{"align":{w},"size":{w}}},"name":"Guard","shape":"class","tag":null,"visibility":"pub"}}"#,
                "\n",
            ),
            header(r#""aggregate-v1","resource-v1","scalar-v1""#),
            dtor = dtor,
            w = w
        );
        for (text, kind) in [
            (linear, Rejection::Semantic),
            (record, Rejection::Semantic),
            (empty, Rejection::Unsupported),
        ] {
            let failure = Interface::read(text.as_bytes()).err().unwrap();
            assert_eq!(failure.kind, kind, "{text}");
        }
    }

    #[test]
    fn type_records_cannot_take_built_in_names() {
        let read = |name: &str| {
            let line = format!(
                r#"{{"allow_drop":true,"capabilities":[],"copy":false,"destructor":null,"fields":[{{"align":1,"name":"x","offset":0,"size":1,"ty":"u8","visibility":"pub"}}],"kind":"type","layout":{{"align":1,"size":1}},"name":"{name}","shape":"class","tag":null,"visibility":"pub"}}"#
            );
            read_type(line.as_bytes(), 2, None)
                .map(|_| ())
                .map_err(|failure| failure.kind)
        };
        for name in ["bool", "i32", "usize", "u8"] {
            assert_eq!(read(name), Err(Rejection::Semantic), "{name}");
        }
        assert_eq!(read("Point"), Ok(()));
        // Stage 0 lets a source declare this name, so its record reads back.
        assert_eq!(read("Vec"), Ok(()));
    }

    #[test]
    fn tag_tables_must_describe_private_tag_and_union_fields() {
        let union = Shape::Record {
            union: true,
            fields: vec![
                (b"none".to_vec(), Shape::Scalar(Scalar::U8)),
                (b"some".to_vec(), Shape::Scalar(Scalar::I32)),
            ],
        };
        let fields = vec![
            (b"tag".to_vec(), Shape::Scalar(Scalar::U8), true),
            (b"payload".to_vec(), union, true),
        ];
        let member = |m: &[u8], n: Option<&[u8]>, v| (m.to_vec(), n.map(<[u8]>::to_vec), v);
        let tag = |members| Tag {
            field: b"tag".to_vec(),
            payload: b"payload".to_vec(),
            members,
        };
        let named = vec![
            member(b"none", Some(b"None"), 0),
            member(b"some", Some(b"Some"), 1),
        ];
        assert!(tag_agrees(&tag(named.clone()), &fields));
        let anonymous = vec![member(b"none", None, 0), member(b"some", None, 255)];
        assert!(tag_agrees(&tag(anonymous), &fields));
        for members in [
            vec![member(b"none", None, 0)],
            vec![member(b"none", None, 0), member(b"some", None, 0)],
            vec![member(b"none", None, 0), member(b"some", None, 256)],
            vec![member(b"none", None, 0), member(b"none", None, 1)],
            vec![member(b"none", Some(b"N"), 0), member(b"some", None, 1)],
            vec![
                member(b"none", Some(b"N"), 0),
                member(b"some", Some(b"N"), 1),
            ],
        ] {
            assert!(!tag_agrees(&tag(members), &fields));
        }
        let mut public = fields.clone();
        public[0].2 = false;
        assert!(!tag_agrees(&tag(named.clone()), &public));
        let mut swapped = tag(named);
        swapped.payload = b"tag".to_vec();
        assert!(!tag_agrees(&swapped, &fields));
    }

    #[test]
    fn identities_follow_the_build_graph_grammar() {
        assert!(is_module(b"root::main"));
        assert!(is_module(b"dep:a/b::core::util"));
        assert!(!is_module(b"$p0::main"));
        assert!(!is_module(b"root::"));
        assert!(!is_module(b"root:main"));
        assert!(!is_package(b"dep:"));
        assert!(is_fingerprint(b"stage0@abc"));
        assert!(!is_fingerprint(b"stage0"));
        assert!(!is_fingerprint(b"@abc"));
    }
}
