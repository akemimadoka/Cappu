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
        Self {
            ty: Ty::Record(record),
            origin: None,
            reference: None,
            content: Content::Fields(fields),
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
            Content::Fields(_) => unreachable!(),
        }
    }
    pub fn owned_projected(&self, path: &[Step]) -> Option<(Self, bool)> {
        let Some((step, tail)) = path.split_first() else {
            return Some((self.clone(), true));
        };
        match step {
            Step::Field(index) => self.field(*index)?.owned_projected(tail),
            Step::HeapPayload => self.payload().owned_projected(tail),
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
        }
    }
    pub fn set_owned(&mut self, path: &[Step], value: Self, present: bool) {
        let Some((step, tail)) = path.split_first() else {
            *self = value;
            return;
        };
        match step {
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
            Content::Payload(inner) => inner.droppable(),
        }
    }
    fn field(&self, index: usize) -> Option<Self> {
        let Ty::Record(record) = &self.ty else {
            unreachable!("checked field path")
        };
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
        if self.ty.copyable() {
            *self = Self::new(self.ty.widened());
        } else {
            match &mut self.content {
                Content::Fields(fields) => {
                    for field in fields.values_mut().flatten() {
                        field.forget_copy_facts();
                    }
                    let Ty::Record(record) = &self.ty else {
                        unreachable!()
                    };
                    // Explicit default fields and lazy defaults denote the
                    // same storage state. Keep moved slots, resource origins
                    // and known optional payloads, but canonicalize defaults
                    // so a Copy field store does not change a loop's shape.
                    fields.retain(|index, field| {
                        field.as_ref().is_none_or(|field| {
                            *field != Self::new(record.fields[*index].ty.clone())
                        })
                    });
                    if fields.is_empty() {
                        self.content = Content::Declared;
                    }
                }
                Content::Payload(payload) => {
                    payload.forget_copy_facts();
                    if let Ty::Owned(item) = &self.ty {
                        if **payload == Self::new(*item.clone()) {
                            self.content = Content::Declared;
                        }
                    }
                }
                Content::Declared => {}
            }
        }
    }
    /// Remove only the selected member. Ancestors and siblings remain owned.
    pub fn take(&mut self, path: &[usize]) -> Option<Self> {
        let (index, tail) = path.split_first()?;
        let mut value = self.field(*index)?;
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
    pub fn join_slot(a: &Option<Self>, b: &Option<Self>) -> Option<Option<Self>> {
        if a == b {
            return Some(a.clone());
        }
        match (a, b) {
            (Some(value), None) | (None, Some(value)) if value.droppable() => Some(None),
            (Some(a), Some(b)) if a.ty == b.ty && a.origin == b.origin => {
                let Ty::Record(record) = &a.ty else {
                    return None;
                };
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
                    fields.insert(index, Self::join_slot(&a.field(index), &b.field(index))?);
                }
                Some(Some(Self::record(record.clone(), fields)))
            }
            _ => None,
        }
    }
}
