//! Flow-sensitive owned values. Constructors retain actual member states;
//! otherwise unobserved members keep their declared, initialized state lazily.
//! Shared type DAGs never become eagerly expanded ownership trees.
use crate::syntax::{Cases, RecordTy, Ty};
use std::{collections::BTreeMap, sync::Arc};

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
            content: Content::Declared,
        }
    }
    pub fn record(record: Arc<RecordTy>, fields: BTreeMap<usize, Option<Self>>) -> Self {
        Self {
            ty: Ty::Record(record),
            origin: None,
            content: Content::Fields(fields),
        }
    }
    pub fn some(inner: Self) -> Self {
        Self {
            ty: Ty::Option(Box::new(inner.ty.clone()), Cases::SOME),
            origin: inner.origin,
            content: Content::Payload(Box::new(inner)),
        }
    }
    pub fn payload(&self) -> Self {
        let Ty::Option(inner, _) = &self.ty else {
            unreachable!("checked Option payload")
        };
        match &self.content {
            Content::Payload(value) => *value.clone(),
            Content::Declared => Self::with_origin(*inner.clone(), self.origin),
            Content::Fields(_) => unreachable!(),
        }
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
