//! Flow-sensitive owned values. Constructors retain actual member states;
//! otherwise unobserved members keep their declared, initialized state lazily.
//! Shared type DAGs never become eagerly expanded ownership trees.
use crate::{
    ownership::Step,
    syntax::{Cases, RecordTy, Ty},
};
use std::{
    collections::{BTreeMap, BTreeSet},
    sync::Arc,
};

#[derive(Clone, Debug, PartialEq, Eq, Default)]
enum Content {
    #[default]
    Declared,
    Fields(BTreeMap<usize, Option<ValueInfo>>),
    Union {
        members: BTreeMap<usize, ValueInfo>,
        maybe_uninitialized: bool,
    },
    Payload(Box<ValueInfo>),
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct ValueInfo {
    pub ty: Ty,
    pub origin: Option<usize>,
    pub reference: Option<crate::borrow::Reference>,
    content: Content,
}

impl ValueInfo {
    /// Every reference this value holds: its own and, for a record holding
    /// references (§3.3 item 1), those of its fields at any depth.
    pub fn references(&self) -> Vec<&crate::borrow::Reference> {
        let mut out: Vec<&crate::borrow::Reference> = self.reference.iter().collect();
        if !matches!(self.ty, Ty::Record(_) | Ty::Option(..)) || !self.ty.contains_reference() {
            return out;
        }
        match &self.content {
            Content::Declared => {}
            Content::Fields(fields) => {
                for field in fields.values().flatten() {
                    out.extend(field.references());
                }
            }
            Content::Union { members, .. } => {
                for member in members.values() {
                    out.extend(member.references());
                }
            }
            Content::Payload(inner) => out.extend(inner.references()),
        }
        out
    }
    /// The references reached through the field `path`: those inside the
    /// field, or the reference the path passes through.
    pub fn references_at(&self, path: &[usize]) -> Vec<&crate::borrow::Reference> {
        match (path.split_first(), &self.content) {
            (Some((index, tail)), Content::Fields(fields)) if self.reference.is_none() => {
                match fields.get(index) {
                    Some(Some(field)) => field.references_at(tail),
                    _ => Vec::new(),
                }
            }
            _ => self.references(),
        }
    }
    pub fn new(ty: Ty) -> Self {
        Self::with_origin(ty, None)
    }
    pub fn with_origin(ty: Ty, origin: Option<usize>) -> Self {
        Self {
            ty,
            origin,
            reference: None,
            content: Content::Declared,
        }
    }
    pub fn record(record: Arc<RecordTy>, fields: BTreeMap<usize, Option<Self>>) -> Self {
        let content = if fields.is_empty() {
            Content::Declared
        } else {
            Content::Fields(fields)
        };
        Self {
            ty: Ty::Record(record),
            origin: None,
            reference: None,
            content,
        }
    }
    pub fn union(record: Arc<RecordTy>, index: usize, member: Self) -> Self {
        let content =
            if record.fields.len() == 1 && member == Self::new(record.fields[0].ty.clone()) {
                Content::Declared
            } else {
                Content::Union {
                    members: BTreeMap::from([(index, member)]),
                    maybe_uninitialized: false,
                }
            };
        Self {
            ty: Ty::Record(record),
            origin: None,
            reference: None,
            content,
        }
    }

    pub fn active_member(&self) -> Option<usize> {
        let Ty::Record(record) = &self.ty else {
            return None;
        };
        if !record.is_union {
            return None;
        }
        match &self.content {
            Content::Declared if record.fields.len() == 1 => Some(0),
            Content::Union {
                members,
                maybe_uninitialized: false,
            } if members.len() == 1 => {
                let (index, member) = members.first_key_value().unwrap();
                member.initialized().then_some(*index)
            }
            _ => None,
        }
    }

    pub fn restrict_union(&self, mut selected: impl FnMut(usize) -> bool) -> Option<Self> {
        let Ty::Record(record) = &self.ty else {
            unreachable!("tagged payload")
        };
        let (mut members, maybe_uninitialized) = self.union_choices(record);
        if maybe_uninitialized {
            return None;
        }
        let before = members.len();
        members.retain(|index, _| selected(*index));
        if members.is_empty() || members.len() == before {
            return None;
        }
        let mut result = self.clone();
        result.content = Content::Union {
            members,
            maybe_uninitialized: false,
        };
        Some(result)
    }

    /// Whether a fully initialized union has candidate members and the
    /// predicate keeps none of them.
    pub fn union_excludes_all(&self, mut selected: impl FnMut(usize) -> bool) -> bool {
        let Ty::Record(record) = &self.ty else {
            unreachable!("tagged payload")
        };
        let (members, maybe_uninitialized) = self.union_choices(record);
        !maybe_uninitialized && !members.is_empty() && !members.keys().any(|i| selected(*i))
    }

    pub fn tagged_members(&self) -> Option<BTreeSet<usize>> {
        let Ty::Record(record) = &self.ty else {
            return None;
        };
        let rule = record.invariant.as_ref()?;
        let payload = self.field(rule.payload)?;
        let Ty::Record(union) = &payload.ty else {
            unreachable!("tagged payload")
        };
        let (members, maybe_uninitialized) = payload.union_choices(union);
        (!maybe_uninitialized).then(|| members.into_keys().collect())
    }

    pub fn restrict_tagged(&mut self, members: &BTreeSet<usize>) {
        let Ty::Record(record) = &self.ty else {
            unreachable!("tagged result")
        };
        let payload = record.invariant.as_ref().expect("tagged result").payload;
        if let Some(selected) = self
            .field(payload)
            .and_then(|value| value.restrict_union(|member| members.contains(&member)))
        {
            self.set_owned(&[Step::Field(payload)], selected, true);
        }
    }

    pub fn some(inner: Self) -> Self {
        Self {
            ty: Ty::Option(Box::new(inner.ty.clone()), Cases::SOME),
            origin: inner.origin,
            reference: None,
            content: Content::Payload(Box::new(inner)),
        }
    }
    pub fn owned(item: Ty, payload: Self) -> Self {
        let content = Self::owned_content(&item, payload);
        Self {
            ty: Ty::Owned(Box::new(item)),
            origin: None,
            reference: None,
            content,
        }
    }

    fn owned_content(item: &Ty, payload: Self) -> Content {
        if payload == Self::new(item.clone()) {
            Content::Declared
        } else {
            Content::Payload(Box::new(payload))
        }
    }

    pub fn payload(&self) -> Self {
        let (Ty::Option(inner, _) | Ty::Owned(inner)) = &self.ty else {
            unreachable!("checked payload")
        };
        match &self.content {
            Content::Payload(value) => *value.clone(),
            Content::Declared => Self::with_origin(*inner.clone(), self.origin),
            Content::Fields(_) | Content::Union { .. } => unreachable!(),
        }
    }
    pub fn owned_projected(&self, path: &[Step]) -> Option<(Self, bool)> {
        let Some((step, tail)) = path.split_first() else {
            return Some((self.clone(), true));
        };
        match step {
            Step::Field(index) => self.field(*index)?.owned_projected(tail),
            Step::HeapPayload => self.payload().owned_projected(tail),
            Step::Variant {
                payload, member, ..
            } => {
                let union_value = self.field(*payload)?;
                let Ty::Record(union) = &union_value.ty else {
                    unreachable!("tagged payload")
                };
                let (members, maybe_uninitialized) = union_value.union_choices(union);
                let (value, present) = members.get(member)?.owned_projected(tail)?;
                Some((value, present && members.len() == 1 && !maybe_uninitialized))
            }
            Step::Some => {
                let Ty::Option(_, cases) = &self.ty else {
                    unreachable!("checked ownership path")
                };
                if !cases.some() {
                    return None;
                }
                let (value, present) = self.payload().owned_projected(tail)?;
                Some((value, present && cases.0 == Cases::SOME.0))
            }
            Step::Element(_) => unreachable!("element steps exist only at run time"),
        }
    }
    pub fn set_owned(&mut self, path: &[Step], value: Self, present: bool) {
        let Some((step, tail)) = path.split_first() else {
            *self = value;
            return;
        };
        match step {
            Step::Element(_) => unreachable!("element steps exist only at run time"),
            Step::Variant {
                payload, member, ..
            } => {
                let mut union_value = self.field(*payload).expect("initialized tagged payload");
                let Ty::Record(union) = &union_value.ty else {
                    unreachable!("tagged payload")
                };
                let (mut members, maybe_uninitialized) = union_value.union_choices(union);
                members
                    .get_mut(member)
                    .expect("possible tagged member")
                    .set_owned(tail, value, present);
                union_value.content = Content::Union {
                    members,
                    maybe_uninitialized,
                };
                self.set_owned(&[Step::Field(*payload)], union_value, true);
            }
            Step::Some | Step::HeapPayload => {
                let mut payload = self.payload();
                payload.set_owned(tail, value, present);
                if present && *step == Step::Some {
                    let Ty::Option(_, cases) = &mut self.ty else {
                        unreachable!()
                    };
                    *cases = Cases::SOME;
                }
                self.content = match &self.ty {
                    Ty::Owned(item) => Self::owned_content(item, payload),
                    _ => Content::Payload(Box::new(payload)),
                };
            }
            Step::Field(index) => {
                let mut field = self.field(*index).expect("initialized input field");
                field.set_owned(tail, value, present);
                if let Ty::Record(record) = &self.ty {
                    if record.is_union {
                        *self = Self::union(record.clone(), *index, field);
                        return;
                    }
                }
                if !matches!(self.content, Content::Fields(_)) {
                    self.content = Content::Fields(BTreeMap::new());
                }
                let Content::Fields(fields) = &mut self.content else {
                    unreachable!()
                };
                fields.insert(*index, Some(field));
            }
        }
    }
    pub fn origins(&self) -> BTreeSet<usize> {
        let mut origins = BTreeSet::new();
        if let Some(origin) = self.origin {
            origins.insert(origin);
        }
        match &self.content {
            Content::Fields(fields) => {
                for field in fields.values().flatten() {
                    origins.extend(field.origins());
                }
            }
            Content::Union { members, .. } => {
                for member in members.values() {
                    origins.extend(member.origins());
                }
            }
            Content::Payload(inner) => origins.extend(inner.origins()),
            Content::Declared => {}
        }
        origins
    }
    pub fn initialized(&self) -> bool {
        match &self.content {
            Content::Declared => true,
            Content::Fields(fields) => fields
                .values()
                .all(|field| field.as_ref().is_some_and(Self::initialized)),
            Content::Union {
                members,
                maybe_uninitialized,
            } => !maybe_uninitialized && members.values().all(Self::initialized),
            Content::Payload(inner) => inner.initialized(),
        }
    }
    pub fn droppable(&self) -> bool {
        // A value fact such as a currently empty Option cannot enable a
        // type-conditional custom destructor or skip its body.
        if matches!(&self.ty, Ty::Owned(_)) {
            return self.ty.droppable();
        }
        if matches!(&self.ty, Ty::Record(r) if r.destructor.is_some() && !r.droppable) {
            return false;
        }
        match &self.content {
            Content::Declared => self.ty.droppable(),
            Content::Fields(fields) => {
                let Ty::Record(record) = &self.ty else {
                    unreachable!()
                };
                record.fields.iter().enumerate().all(|(index, field)| {
                    fields.get(&index).map_or_else(
                        || field.ty.droppable(),
                        |value| value.as_ref().is_none_or(Self::droppable),
                    )
                })
            }
            Content::Union { members, .. } => members.values().all(Self::droppable),
            Content::Payload(inner) => inner.droppable(),
        }
    }
    fn field(&self, index: usize) -> Option<Self> {
        let Ty::Record(record) = &self.ty else {
            unreachable!("checked field path")
        };
        if record.is_union {
            return match &self.content {
                Content::Union {
                    members,
                    maybe_uninitialized: false,
                } if members.len() == 1 => members.get(&index).cloned(),
                Content::Declared if record.fields.len() == 1 && index == 0 => {
                    Some(Self::new(record.fields[index].ty.clone()))
                }
                _ => None,
            };
        }
        if let Content::Fields(fields) = &self.content {
            if let Some(value) = fields.get(&index) {
                return value.clone();
            }
        }
        Some(Self::new(record.fields[index].ty.clone()))
    }
    pub fn projected(&self, path: &[usize]) -> Option<Self> {
        let Some((index, tail)) = path.split_first() else {
            return Some(self.clone());
        };
        self.field(*index)?.projected(tail)
    }
    /// A mutable call may change Copy data, but cannot erase the identity or
    /// known absence of resource-bearing fields in this fixed-storage subset.
    pub fn forget_copy_facts(&mut self) {
        self.forget_facts(false);
    }

    pub fn forget_mutation_facts(&mut self) {
        self.forget_facts(true);
    }

    fn forget_facts(&mut self, opaque_write: bool) {
        match &mut self.content {
            Content::Union { members, .. } => {
                if opaque_write && !self.ty.has_linear() {
                    self.content = Content::Declared;
                } else {
                    for member in members.values_mut() {
                        member.forget_facts(opaque_write);
                    }
                }
            }
            Content::Fields(fields) => {
                for field in fields.values_mut().flatten() {
                    field.forget_facts(opaque_write);
                }
                let Ty::Record(record) = &self.ty else {
                    unreachable!()
                };
                // Explicit default fields and lazy defaults denote the same
                // storage, so normalize after updates and at loop backedges.
                fields.retain(|index, field| {
                    field
                        .as_ref()
                        .is_none_or(|field| *field != Self::new(record.fields[*index].ty.clone()))
                });
                if fields.is_empty() {
                    self.content = Content::Declared;
                }
            }
            _ if self.ty.copyable() => *self = Self::new(self.ty.widened()),
            Content::Payload(payload) => {
                payload.forget_facts(opaque_write);
                if let Ty::Owned(item) = &self.ty {
                    if **payload == Self::new(*item.clone()) {
                        self.content = Content::Declared;
                    }
                }
            }
            Content::Declared => {}
        }
    }
    /// The current state of one record member; `None` once it was moved out.
    pub fn member(&self, index: usize) -> Option<Self> {
        self.field(index)
    }
    /// Store `value` at a record field path whose last member may have been
    /// moved out. Every ancestor must be present.
    pub fn fill(&mut self, path: &[usize], value: Self) {
        let (index, tail) = path.split_first().expect("field path");
        let member = if tail.is_empty() {
            value
        } else {
            let mut child = self.field(*index).expect("present ancestor");
            child.fill(tail, value);
            child
        };
        if !matches!(self.content, Content::Fields(_)) {
            self.content = Content::Fields(BTreeMap::new());
        }
        let Content::Fields(fields) = &mut self.content else {
            unreachable!()
        };
        fields.insert(*index, Some(member));
    }
    /// Remove only the selected member. Ancestors and siblings remain owned.
    pub fn take(&mut self, path: &[usize]) -> Option<Self> {
        let (index, tail) = path.split_first()?;
        let mut value = self.field(*index)?;
        if let Ty::Record(record) = &self.ty {
            if record.is_union {
                if tail.is_empty() {
                    self.content = Content::Union {
                        members: BTreeMap::new(),
                        maybe_uninitialized: true,
                    };
                    return Some(value);
                }
                let selected = value.take(tail)?;
                *self = Self::union(record.clone(), *index, value);
                return Some(selected);
            }
        }
        let (selected, replacement) = if tail.is_empty() {
            (value, None)
        } else {
            let selected = value.take(tail)?;
            (selected, Some(value))
        };
        if !matches!(self.content, Content::Fields(_)) {
            self.content = Content::Fields(BTreeMap::new());
        }
        let Content::Fields(fields) = &mut self.content else {
            unreachable!()
        };
        fields.insert(*index, replacement);
        Some(selected)
    }
    fn union_choices(&self, record: &RecordTy) -> (BTreeMap<usize, Self>, bool) {
        match &self.content {
            Content::Union {
                members,
                maybe_uninitialized,
            } => (members.clone(), *maybe_uninitialized),
            Content::Declared => (
                record
                    .fields
                    .iter()
                    .enumerate()
                    .map(|(index, field)| (index, Self::new(field.ty.clone())))
                    .collect(),
                false,
            ),
            _ => unreachable!("union storage"),
        }
    }

    pub fn join_slot(a: &Option<Self>, b: &Option<Self>) -> Option<Option<Self>> {
        if a == b {
            return Some(a.clone());
        }
        match (a, b) {
            (Some(value), None) | (None, Some(value)) if value.droppable() => Some(None),
            (Some(a), Some(b))
                if a.ty.same_shape(&b.ty)
                    && a.origin == b.origin
                    && matches!(a.ty, Ty::Slice(_) | Ty::SharedRef(_))
                    && a.reference.as_ref().is_some_and(|r| r.is_static)
                    && b.reference.as_ref().is_some_and(|r| !r.exclusive) =>
            {
                Some(Some(b.clone()))
            }
            (Some(a), Some(b))
                if a.ty.same_shape(&b.ty)
                    && a.origin == b.origin
                    && matches!(a.ty, Ty::Slice(_) | Ty::SharedRef(_))
                    && b.reference.as_ref().is_some_and(|r| r.is_static)
                    && a.reference.as_ref().is_some_and(|r| !r.exclusive) =>
            {
                Some(Some(a.clone()))
            }
            (Some(a), Some(b))
                if a.ty.same_shape(&b.ty) && a.origin == b.origin && a.reference == b.reference =>
            {
                if let (Ty::Option(inner, ac), Ty::Option(_, bc)) = (&a.ty, &b.ty) {
                    let payload = match (ac.some(), bc.some()) {
                        (true, true) => Self::join_slot(&Some(a.payload()), &Some(b.payload()))??,
                        (true, false) => a.payload(),
                        (false, true) => b.payload(),
                        (false, false) => Self::new(inner.widened()),
                    };
                    let mut joined = a.clone();
                    joined.ty = Ty::Option(Box::new(payload.ty.clone()), Cases(ac.0 | bc.0));
                    joined.content = if payload == Self::with_origin(payload.ty.clone(), a.origin) {
                        Content::Declared
                    } else {
                        Content::Payload(Box::new(payload))
                    };
                    return Some(Some(joined));
                }
                if matches!(a.ty, Ty::Owned(_)) {
                    let payload = Self::join_slot(&Some(a.payload()), &Some(b.payload()))??;
                    let mut joined = Self::owned(payload.ty.clone(), payload);
                    joined.origin = a.origin;
                    joined.reference = a.reference.clone();
                    return Some(Some(joined));
                }
                let Ty::Record(record) = &a.ty else {
                    return None;
                };
                if record.is_union {
                    let (mut members, a_uninitialized) = a.union_choices(record);
                    let (other, b_uninitialized) = b.union_choices(record);
                    for (index, value) in other {
                        if let Some(previous) = members.remove(&index) {
                            let merged = Self::join_slot(&Some(previous), &Some(value))??;
                            members.insert(index, merged);
                        } else {
                            members.insert(index, value);
                        }
                    }
                    let maybe_uninitialized = a_uninitialized || b_uninitialized;
                    let content = if !maybe_uninitialized
                        && members.len() == record.fields.len()
                        && members.iter().all(|(index, value)| {
                            *value == Self::new(record.fields[*index].ty.clone())
                        }) {
                        Content::Declared
                    } else {
                        Content::Union {
                            members,
                            maybe_uninitialized,
                        }
                    };
                    return Some(Some(Self {
                        ty: a.ty.clone(),
                        origin: a.origin,
                        reference: a.reference.clone(),
                        content,
                    }));
                }
                let keys: std::collections::BTreeSet<_> = [&a.content, &b.content]
                    .into_iter()
                    .filter_map(|content| match content {
                        Content::Fields(fields) => Some(fields.keys().copied()),
                        _ => None,
                    })
                    .flatten()
                    .collect();
                let mut fields = BTreeMap::new();
                for index in keys {
                    let joined = Self::join_slot(&a.field(index), &b.field(index))?;
                    if joined.as_ref() != Some(&Self::new(record.fields[index].ty.clone())) {
                        fields.insert(index, joined);
                    }
                }
                let mut joined = Self::record(record.clone(), fields);
                joined.origin = a.origin;
                joined.reference = a.reference.clone();
                Some(Some(joined))
            }
            _ => None,
        }
    }
}
