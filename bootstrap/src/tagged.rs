//! A finite relation between an explicit scalar tag and a union member.
use crate::{
    scalar::{BinaryOp, IntTy},
    syntax::{Expr, ExprKind, Field, FieldVisibility, Ty},
    Diagnostic, Span,
};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Debug)]
pub(crate) struct Declaration {
    tag: String,
    payload: String,
    cases: Vec<Case>,
    span: Span,
}

#[derive(Clone, Debug)]
struct Case {
    value: i128,
    suffix: Option<IntTy>,
    member: String,
}

#[derive(Clone, Debug)]
pub(crate) struct Invariant {
    pub tag: usize,
    pub payload: usize,
    pub members: BTreeMap<i128, usize>,
}

fn fields(expr: &Expr) -> Option<Vec<&str>> {
    let mut path = Vec::new();
    let mut current = expr;
    while let ExprKind::Field { value, name, .. } = &current.kind {
        path.push(name.as_str());
        current = value;
    }
    if !matches!(&current.kind, ExprKind::Name(name) if name == "self") {
        return None;
    }
    path.reverse();
    Some(path)
}

fn case(expr: &Expr) -> Option<(&str, &str, Case)> {
    let ExprKind::Binary {
        op: BinaryOp::And,
        left,
        right,
    } = &expr.kind
    else {
        return None;
    };
    let ExprKind::Binary {
        op: BinaryOp::Eq,
        left: tag,
        right: literal,
    } = &left.kind
    else {
        return None;
    };
    let ExprKind::Integer { value, suffix } = literal.kind else {
        return None;
    };
    let ExprKind::CallName { name, args, types } = &right.kind else {
        return None;
    };
    if name != "active" || !types.is_empty() || args.len() != 1 {
        return None;
    }
    let tag = fields(tag)?;
    let payload = fields(&args[0])?;
    let ([tag], [payload, member]) = (tag.as_slice(), payload.as_slice()) else {
        return None;
    };
    Some((
        *tag,
        *payload,
        Case {
            value,
            suffix,
            member: (*member).into(),
        },
    ))
}

impl Declaration {
    pub fn parse(expr: &Expr, span: Span) -> Result<Self, Diagnostic> {
        let unsupported = || {
            Diagnostic::unsupported(span,
            "class invariants currently require tag equality and active(self.payload.member) cases")
        };
        let mut pending = vec![expr];
        let mut names = None;
        let mut cases = Vec::new();
        while let Some(expr) = pending.pop() {
            if let ExprKind::Binary {
                op: BinaryOp::Or,
                left,
                right,
            } = &expr.kind
            {
                pending.push(right);
                pending.push(left);
                continue;
            }
            let (tag, payload, case) = case(expr).ok_or_else(unsupported)?;
            if *names.get_or_insert((tag, payload)) != (tag, payload) {
                return Err(unsupported());
            }
            cases.push(case);
        }
        let (tag, payload) = names.expect("nonempty condition");
        Ok(Self {
            tag: tag.into(),
            payload: payload.into(),
            cases,
            span,
        })
    }

    pub fn resolve(&self, fields: &[Field]) -> Result<Invariant, Diagnostic> {
        let invalid = |message| Diagnostic::error("E2015", self.span, message);
        let protected = |name: &str| {
            fields.iter().enumerate().find(|(_, field)| {
                field.name == name && !field.embedded && field.visibility != FieldVisibility::Public
            })
        };
        let (tag, field) = protected(&self.tag)
            .ok_or_else(|| invalid("tag field must be a direct protected class field"))?;
        let Ty::Int(kind) = field.ty else {
            return Err(invalid("tag field must have an integer type"));
        };
        let (payload, field) = protected(&self.payload)
            .ok_or_else(|| invalid("payload must be a direct protected class field"))?;
        let Ty::Record(union) = &field.ty else {
            return Err(invalid("payload field must be a union"));
        };
        if !union.is_union {
            return Err(invalid("payload field must be a union"));
        }
        let mut members = BTreeMap::new();
        let mut seen = BTreeSet::new();
        for case in &self.cases {
            if !kind.contains(case.value) || case.suffix.is_some_and(|suffix| suffix != kind) {
                return Err(invalid("tag case must have a value of the tag field type"));
            }
            let [index] = union
                .projections
                .get(&case.member)
                .map_or(&[][..], Vec::as_slice)
            else {
                return Err(invalid("tag case names an unknown union member"));
            };
            if members.insert(case.value, *index).is_some() || !seen.insert(*index) {
                return Err(invalid(
                    "tag and member must each occur in exactly one case",
                ));
            }
        }
        if members.len() != union.fields.len() {
            return Err(invalid("tag invariant must cover every union member"));
        }
        Ok(Invariant {
            tag,
            payload,
            members,
        })
    }
}

pub(crate) fn literal(expr: &Expr) -> Option<i128> {
    match expr.kind {
        ExprKind::Integer { value, .. } => Some(value),
        _ => None,
    }
}

pub(crate) fn test(expr: &Expr) -> Option<(&Expr, i128, bool)> {
    let ExprKind::Binary { op, left, right } = &expr.kind else {
        return None;
    };
    let equal = match op {
        BinaryOp::Eq => true,
        BinaryOp::Ne => false,
        _ => return None,
    };
    if let Some(value) = literal(right) {
        Some((left, value, equal))
    } else {
        Some((right, literal(left)?, equal))
    }
}
