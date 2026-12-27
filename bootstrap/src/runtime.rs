use crate::{
    ir::CheckedProgram,
    ownership::Step,
    scalar::{BinaryOp, IntTy, UnaryOp},
    syntax::*,
    Diagnostic,
};
use std::{
    collections::{BTreeMap, BTreeSet},
    fs::File,
    io::{BufReader, BufWriter, Read, Write},
    path::PathBuf,
};

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum HostOp {
    Issue,
    Consume,
    Unit,
    /// Test observer with signature fn(usize) -> void.
    Observe,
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

/// Controls test observation and deterministic allocation failure. By
/// default execution uses the platform allocator without an injected limit.
#[derive(Clone, Copy, Debug, Default)]
pub struct HeapOptions {
    pub budget: Option<usize>,
    pub trace: bool,
}

#[derive(Clone, Debug, Default)]
pub struct IoOptions {
    pub input: Option<PathBuf>,
    pub output: Option<PathBuf>,
    pub args: Vec<Vec<u8>>,
    /// When set, program writes to stdout / stderr go to these buffers
    /// instead of the process streams (`cappu run-batch`).
    pub capture: Option<std::rc::Rc<std::cell::RefCell<CapturedStreams>>>,
}

/// Program output captured in place of the process stdout / stderr.
#[derive(Debug, Default)]
pub struct CapturedStreams {
    pub stdout: Vec<u8>,
    pub stderr: Vec<u8>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum RuntimeEvent {
    Observed(usize),
    HeapAllocated { size: usize, align: usize },
    HeapFailed { size: usize, align: usize },
    HeapReleased,
}

impl std::fmt::Display for RuntimeEvent {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Observed(tag) => write!(f, "observe[{tag}]"),
            Self::HeapAllocated { size, align } => write!(f, "heap[allocated:{size}:{align}]"),
            Self::HeapFailed { size, align } => write!(f, "heap[failed:{size}:{align}]"),
            Self::HeapReleased => f.write_str("heap[released]"),
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Value {
    Reference {
        mutable: bool,
        frame: usize,
        local: usize,
        path: Vec<Step>,
    },
    /// A shared slice: the borrowed vector's place plus an element range.
    Slice {
        frame: usize,
        local: usize,
        path: Vec<Step>,
        start: usize,
        len: usize,
    },
    /// A static read-only byte slice from `b"..."` (D058); zero heap allocation.
    StaticSlice {
        bytes: std::sync::Arc<[u8]>,
        start: usize,
        len: usize,
    },
    /// A shared reference (`&u8`) to a byte inside a static byte slice.
    StaticByte(u8),
    Unit,
    Record(Vec<(String, Option<Value>)>),
    Union {
        active: usize,
        member: Box<Option<Value>>,
    },
    Boolean(bool),
    Integer(i128, IntTy),
    None,
    Some(Box<Value>),
    Resource(usize),
    HeapSlot(usize),
    HeapOwned(usize),
    Vector(usize),
    Block(usize),
    /// An inline region owner; the VM keeps its chunk list by id.
    Arena(usize),
    /// A Copy handle naming the region it allocates from.
    ArenaHandle(usize),
}

impl Value {
    fn member(&self, index: usize) -> Option<&Self> {
        match self {
            Self::Record(fields) => fields.get(index)?.1.as_ref(),
            Self::Union { active, member } if *active == index => member.as_ref().as_ref(),
            _ => None,
        }
    }

    fn member_slot(&mut self, index: usize) -> Option<&mut Option<Self>> {
        match self {
            Self::Record(fields) => Some(&mut fields.get_mut(index)?.1),
            Self::Union { active, member } if *active == index => Some(member),
            _ => None,
        }
    }

    fn projected(&self, path: &[usize]) -> Option<&Self> {
        let mut value = self;
        for index in path {
            value = value.member(*index)?;
        }
        value.initialized().then_some(value)
    }
    fn initialized(&self) -> bool {
        match self {
            Self::Record(fields) => fields
                .iter()
                .all(|(_, value)| value.as_ref().is_some_and(Self::initialized)),
            Self::Union { member, .. } => member.as_ref().as_ref().is_some_and(Self::initialized),
            Self::Some(inner) => inner.initialized(),
            _ => true,
        }
    }
    fn read_place(
        slot: &mut Option<Self>,
        path: &[usize],
        copy: bool,
        span: Span,
    ) -> Result<Self, Diagnostic> {
        let mut slot = slot;
        for index in path {
            slot = slot
                .as_mut()
                .and_then(|value| value.member_slot(*index))
                .ok_or_else(|| {
                    Diagnostic::runtime(
                        "E4003",
                        span,
                        "projection from a moved place or inactive union member",
                    )
                })?;
        }
        let value = slot
            .as_ref()
            .filter(|value| value.initialized())
            .ok_or_else(|| {
                Diagnostic::runtime("E4003", span, "read from an uninitialized place")
            })?;
        if copy {
            if !value.copyable() {
                return Err(Diagnostic::runtime(
                    "E4003",
                    span,
                    "runtime attempted to copy a resource",
                ));
            }
            Ok(value.clone())
        } else {
            Ok(slot.take().unwrap())
        }
    }
    fn copyable(&self) -> bool {
        match self {
            Self::Record(fields) => fields
                .iter()
                .all(|(_, value)| value.as_ref().is_some_and(Self::copyable)),
            Self::Unit | Self::None | Self::Boolean(_) | Self::Integer(_, _) => true,
            Self::Reference { mutable, .. } => !mutable,
            Self::Slice { .. } | Self::StaticSlice { .. } | Self::StaticByte(_) => true,
            Self::Some(value) => value.copyable(),
            Self::Union { member, .. } => member.as_ref().as_ref().is_some_and(Self::copyable),
            Self::Resource(_)
            | Self::HeapSlot(_)
            | Self::HeapOwned(_)
            | Self::Vector(..)
            | Self::Block(_)
            | Self::Arena(_) => false,
            Self::ArenaHandle(_) => true,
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
    pub exit_status: u8,
    pub value: Value,
    pub issued: Vec<Resource>,
    pub consumed: Vec<usize>,
    pub capabilities_consumed: Vec<(usize, String)>,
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
                Value::Reference { .. }
                | Value::Slice { .. }
                | Value::StaticSlice { .. }
                | Value::StaticByte(_) => {
                    unreachable!("borrowed references cannot escape the entry result")
                }
                Value::Record(fields) => format!(
                    "{{{}}}",
                    fields
                        .iter()
                        .map(|(name, value)| format!(
                            "{}:{}",
                            quoted(name),
                            render_value(value.as_ref().expect("initialized returned field"))
                        ))
                        .collect::<Vec<_>>()
                        .join(",")
                ),
                Value::Unit => "null".to_owned(),
                Value::Boolean(value) => value.to_string(),
                Value::Integer(value, _) => value.to_string(),
                Value::None => "{\"None\":true}".to_owned(),
                Value::Some(inner) => format!("{{\"Some\":{}}}", render_value(inner)),
                Value::Union { .. } => {
                    unreachable!("untagged unions cannot escape the entry result")
                }
                Value::HeapSlot(_)
                | Value::HeapOwned(_)
                | Value::Vector(_)
                | Value::Block(_)
                | Value::Arena(_)
                | Value::ArenaHandle(_) => {
                    unreachable!("private heap owners cannot escape the entry result")
                }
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
                    quoted(crate::c11::display_name(&r.ty)),
                    r.capabilities
                        .iter()
                        .map(|c| quoted(crate::c11::display_name(c)))
                        .collect::<Vec<_>>()
                        .join(",")
                )
            })
            .collect::<Vec<_>>()
            .join(",");
        let capabilities = self
            .capabilities_consumed
            .iter()
            .map(|(id, cap)| {
                format!(
                    "{{\"resource\":{id},\"capability\":{}}}",
                    quoted(crate::c11::display_name(cap))
                )
            })
            .collect::<Vec<_>>()
            .join(",");
        format!("{{\"status\":\"returned\",\"value\":{},\"issued\":[{}],\"consumed\":{:?},\"capabilities_consumed\":[{}],\"choices_used\":{}}}",
            render_value(&self.value), issued, self.consumed, capabilities, self.choices_used)
    }
}

struct RuntimeBlock {
    allocation: Option<crate::heap::Allocation>,
    size: usize,
    align: usize,
}

struct Vm<'a> {
    exit_status: u8,
    checked: &'a CheckedProgram,
    config: Config,
    events: &'a mut Vec<RuntimeEvent>,
    heap: HeapOptions,
    io: IoOptions,
    heap_slots: BTreeMap<usize, ReservedSlot>,
    vectors: BTreeMap<usize, VectorState>,
    blocks: BTreeMap<usize, RuntimeBlock>,
    /// Live regions and the backing chunks each one owns, oldest first.
    arenas: BTreeMap<usize, Vec<crate::heap::Allocation>>,
    next_heap_id: usize,
    issued: Vec<Resource>,
    active: Vec<BTreeSet<String>>,
    cap_consumed: BTreeSet<(usize, String)>,
    cap_consumption_order: Vec<(usize, String)>,
    consumed: BTreeSet<usize>,
    consumption_order: Vec<usize>,
    choices_used: usize,
}

struct ReservedSlot {
    item: Ty,
    allocation: Option<crate::heap::Allocation>,
    payload: Option<Value>,
}

struct VectorState {
    item: Ty,
    /// The region whose chunks back this vector (`Vec<T, ArenaHandle<@r>>`).
    /// Its storage belongs to that region, so the vector never releases it.
    arena: Option<usize>,
    allocation: Option<crate::heap::Allocation>,
    elements: Vec<Value>,
    capacity: usize,
}

struct Frame {
    id: usize,
    function: usize,
    slots: Vec<Option<Value>>,
    value_base: usize,
    task_base: usize,
    audit: CallAudit,
    span: Span,
}

#[derive(Default)]
struct CallAudit {
    required: Vec<(usize, BTreeSet<String>)>,
    preserved: Vec<(usize, crate::ownership::Destination)>,
    storage: BTreeMap<usize, Value>,
    return_reference: Option<Value>,
    /// Expected direct reference leaves of a record result (D077).
    return_leaves: Vec<(Vec<usize>, Value)>,
}

enum Task<'a> {
    BuildRecord(&'a RecordTy, &'a [(String, Expr)]),
    Field(&'a [usize], &'a Ty, &'a Ty, Span),
    Deref(Span),
    HeapBorrow {
        mutable: bool,
        span: Span,
    },
    Replace(Span),
    Vector(crate::vector::Op, &'a Ty, Span),
    Alloc(crate::alloc::Op, Span),
    VectorRelease(Option<crate::heap::Allocation>),
    HeapInit(&'a Ty, Span),
    HeapTake(&'a Ty, Span),
    HeapRelease {
        id: usize,
        item: Ty,
        span: Span,
    },
    Eval(&'a Expr),
    /// Drop write access from a `&mut T` result checked as `&T`.
    Weaken,
    Stmt(&'a Stmt),
    Block(&'a Block),
    ScopeEnd(&'a Block),
    EndExpression(usize),
    DropValue {
        value: Value,
        ty: Ty,
        span: Span,
    },
    AfterDestructor(Ty, Span),
    Bind {
        local: usize,
        discard: bool,
        ty: &'a Ty,
        span: Span,
    },
    Drop(&'a Ty, Span),
    Wrap,
    Unary(UnaryOp, Span),
    BinaryLeft(BinaryOp, &'a Expr, Span),
    BinaryRight(BinaryOp, Value, Span),
    Match(&'a [Arm], &'a Ty, usize, Span),
    ArmEnd(Option<usize>, Span),
    Invoke(usize, Span),
    Return,
    FinishReturn(Value),
    MissingReturn(Span),
    Assign(usize, Span),
    Install(usize, Value),
    Store(&'a Stmt),
    If(&'a Block, &'a Block),
    While(&'a Expr, &'a Block),
    WhileTest(&'a Expr, &'a Block),
    WhileLet(&'a Expr, &'a Arm, Span),
    WhileLetTest(&'a Expr, &'a Arm, usize, Span),
}

/// The union member selected by an object's tag, if that member is active.
fn active_case(object: &Value, rule: &crate::tagged::Invariant) -> Option<usize> {
    let member = match object.member(rule.tag) {
        Some(Value::Integer(tag, _)) => rule.members.get(tag).copied(),
        _ => None,
    }?;
    matches!(object.member(rule.payload), Some(Value::Union { active, member: payload })
        if *active == member && payload.is_some())
    .then_some(member)
}

fn drop_slot<'a>(
    frame: &mut Frame,
    types: &[Option<Ty>],
    tasks: &mut Vec<Task<'a>>,
    local: usize,
    span: Span,
) {
    if let Some(value) = frame.slots[local].take() {
        let ty = types[local]
            .clone()
            .expect("initialized slot has a checked type");
        tasks.push(Task::DropValue { value, ty, span });
    }
}

fn drop_members<'a>(value: Value, ty: &Ty, tasks: &mut Vec<Task<'a>>, span: Span) {
    let (Value::Record(fields), Ty::Record(record)) = (value, ty) else {
        unreachable!("checked destructor receiver shape");
    };
    // A stack reverses this declaration order; moved fields are absent.
    for ((_, value), field) in fields.into_iter().zip(&record.fields) {
        if let Some(value) = value {
            tasks.push(Task::DropValue {
                value,
                ty: field.ty.clone(),
                span,
            });
        }
    }
}

fn scalar_result(op: BinaryOp, left: Value, right: Value, span: Span) -> Result<Value, Diagnostic> {
    if op.comparison() {
        let ordering = match (&left, &right) {
            (Value::Integer(a, _), Value::Integer(b, _)) => a.cmp(b),
            (Value::Boolean(a), Value::Boolean(b)) => a.cmp(b),
            _ => unreachable!("checked comparable scalars"),
        };
        Ok(Value::Boolean(match op {
            BinaryOp::Eq => ordering.is_eq(),
            BinaryOp::Ne => !ordering.is_eq(),
            BinaryOp::Lt => ordering.is_lt(),
            BinaryOp::Le => !ordering.is_gt(),
            BinaryOp::Gt => ordering.is_gt(),
            BinaryOp::Ge => !ordering.is_lt(),
            _ => unreachable!(),
        }))
    } else {
        match (left, right) {
            (Value::Integer(a, kind), Value::Integer(b, _)) => {
                Ok(Value::Integer(op.integer(kind, a, b, span)?, kind))
            }
            (Value::Boolean(_), Value::Boolean(right)) => Ok(Value::Boolean(right)),
            _ => unreachable!("checked binary scalars"),
        }
    }
}

impl<'a> Vm<'a> {
    fn read_reference(
        &self,
        value: &Value,
        path: &[usize],
        frames: &[Frame],
        span: Span,
    ) -> Result<Value, Diagnostic> {
        if let Value::StaticByte(byte) = value {
            if path.is_empty() {
                return Ok(Value::Integer((*byte).into(), IntTy::U8));
            }
            return Err(Diagnostic::runtime(
                "E4003",
                span,
                "read through an invalid reference",
            ));
        }
        let selected = self
            .reference(value, frames)
            .and_then(|value| value.projected(path))
            .ok_or_else(|| {
                Diagnostic::runtime("E4003", span, "read through an invalid reference")
            })?;
        if !selected.copyable() {
            return Err(Diagnostic::runtime(
                "E4003",
                span,
                "attempted to copy a borrowed resource",
            ));
        }
        Ok(selected.clone())
    }
    fn reference<'f>(&'f self, value: &Value, frames: &'f [Frame]) -> Option<&'f Value> {
        let Value::Reference {
            frame, local, path, ..
        } = value
        else {
            return None;
        };
        let root = frames
            .iter()
            .find(|f| f.id == *frame)?
            .slots
            .get(*local)?
            .as_ref()?;
        self.reference_path(root, path)
    }

    fn reference_path<'f>(&'f self, mut value: &'f Value, path: &[Step]) -> Option<&'f Value> {
        for step in path {
            value = match (step, value) {
                (Step::Field(index), place) => place.member(*index)?,
                (Step::HeapPayload, Value::HeapOwned(id)) => {
                    self.heap_slots.get(id)?.payload.as_ref()?
                }
                (Step::Element(index), Value::Vector(id)) => {
                    self.vectors.get(id)?.elements.get(*index)?
                }
                _ => return None,
            };
        }
        value.initialized().then_some(value)
    }

    fn reference_mut<'f>(
        &'f mut self,
        frames: &'f mut [Frame],
        owner: usize,
        local: usize,
        path: &[Step],
        require_initialized: bool,
    ) -> Option<&'f mut Value> {
        let root = frames
            .iter_mut()
            .find(|f| f.id == owner)?
            .slots
            .get_mut(local)?
            .as_mut()?;
        // Find the last heap allocation or vector element before taking a
        // mutable reference into it. All later steps stay within that value.
        let (mut value, fields) = if let Some(last) = path
            .iter()
            .rposition(|step| matches!(step, Step::HeapPayload | Step::Element(_)))
        {
            match (path[last], self.reference_path(root, &path[..last])?) {
                (Step::HeapPayload, &Value::HeapOwned(id)) => (
                    self.heap_slots.get_mut(&id)?.payload.as_mut()?,
                    &path[last + 1..],
                ),
                (Step::Element(index), &Value::Vector(id)) => (
                    self.vectors.get_mut(&id)?.elements.get_mut(index)?,
                    &path[last + 1..],
                ),
                _ => return None,
            }
        } else {
            (root, path)
        };
        for step in fields {
            let Step::Field(index) = step else {
                return None;
            };
            value = value.member_slot(*index)?.as_mut()?;
        }
        (!require_initialized || value.initialized()).then_some(value)
    }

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
    fn allocate(&mut self, layout: &crate::layout::Layout) -> Option<crate::heap::Allocation> {
        let allocation = (self.heap.budget != Some(0))
            .then(|| crate::heap::Allocation::reserve(layout))
            .flatten();
        if allocation.is_some() {
            if let Some(budget) = &mut self.heap.budget {
                *budget -= 1;
            }
        }
        if self.heap.trace {
            let size = layout.size;
            let align = layout.align;
            self.events.push(if allocation.is_some() {
                RuntimeEvent::HeapAllocated { size, align }
            } else {
                RuntimeEvent::HeapFailed { size, align }
            });
        }
        allocation
    }

    /// Destroying or resetting a region frees every chunk it owns, newest
    /// first; values placed in it run no destructors (§3.2).
    fn release_arena(&mut self, id: usize, span: Span) -> Result<(), Diagnostic> {
        let chunks = self
            .arenas
            .remove(&id)
            .ok_or_else(|| Diagnostic::runtime("E4003", span, "invalid arena release"))?;
        for chunk in chunks.into_iter().rev() {
            self.release_allocation(Some(chunk));
        }
        Ok(())
    }

    fn release_allocation(&mut self, allocation: Option<crate::heap::Allocation>) {
        let physical = allocation.is_some();
        drop(allocation);
        if physical && self.heap.trace {
            self.events.push(RuntimeEvent::HeapReleased);
        }
    }

    fn storage_id(&mut self, span: Span) -> Result<usize, Diagnostic> {
        let id = self.next_heap_id;
        self.next_heap_id = id
            .checked_add(1)
            .ok_or_else(|| Diagnostic::runtime("E4005", span, "heap identity limit exceeded"))?;
        Ok(id)
    }

    fn reserve_heap(&mut self, item: &Ty, span: Span) -> Result<Value, Diagnostic> {
        let layout = crate::layout::Layout::of(item).expect("checked heap element layout");
        let allocation = if layout.size == 0 {
            None
        } else {
            let Some(allocation) = self.allocate(&layout) else {
                return Ok(Value::None);
            };
            Some(allocation)
        };
        let id = self.storage_id(span)?;
        self.heap_slots.insert(
            id,
            ReservedSlot {
                item: item.clone(),
                allocation,
                payload: None,
            },
        );
        Ok(Value::Some(Box::new(Value::HeapSlot(id))))
    }

    fn release_heap(&mut self, id: usize, item: &Ty, span: Span) -> Result<(), Diagnostic> {
        let slot = self
            .heap_slots
            .remove(&id)
            .filter(|slot| slot.item.same_shape(item) && slot.payload.is_none())
            .ok_or_else(|| Diagnostic::runtime("E4003", span, "invalid heap release"))?;
        self.release_allocation(slot.allocation);
        Ok(())
    }

    fn new_vector(&mut self, item: &Ty, span: Span) -> Result<usize, Diagnostic> {
        let id = self.storage_id(span)?;
        self.vectors.insert(
            id,
            VectorState {
                item: item.clone(),
                arena: None,
                allocation: None,
                elements: Vec::new(),
                capacity: 0,
            },
        );
        Ok(id)
    }

    fn read_input(&mut self, target: usize, item: &Ty, span: Span) -> Result<u8, Diagnostic> {
        let Some(path) = &self.io.input else {
            return Ok(1);
        };
        let Ok(file) = File::open(path) else {
            return Ok(2);
        };
        let pending = self.new_vector(item, span)?;
        let mut status = 0;
        for byte in BufReader::new(file).bytes() {
            let Ok(byte) = byte else {
                status = 3;
                break;
            };
            let value = Value::Integer(i128::from(byte), IntTy::U8);
            if matches!(
                self.vector_push(pending, value, item, span)?,
                Value::Some(_)
            ) {
                status = 4;
                break;
            }
        }
        let mut buffer = self.vectors.remove(&pending).expect("input owner");
        if status == 0 {
            std::mem::swap(
                self.vectors.get_mut(&target).expect("target owner"),
                &mut buffer,
            );
        }
        self.release_allocation(buffer.allocation);
        Ok(status)
    }

    fn write_output(&self, source: &VectorState) -> u8 {
        let Some(path) = &self.io.output else {
            return 1;
        };
        let Ok(file) = File::create_new(path) else {
            return 2;
        };
        let mut writer = BufWriter::new(file);
        for value in &source.elements {
            let Value::Integer(byte, IntTy::U8) = *value else {
                unreachable!("checked byte vector")
            };
            if writer.write_all(&[byte as u8]).is_err() {
                return 3;
            }
        }
        if writer.flush().is_err() {
            3
        } else {
            0
        }
    }

    fn vector_bytes(vector: &VectorState) -> Vec<u8> {
        vector
            .elements
            .iter()
            .map(|value| match *value {
                Value::Integer(byte, IntTy::U8) => byte as u8,
                _ => unreachable!("checked byte vector"),
            })
            .collect()
    }

    fn decode_path(vector: &VectorState) -> Option<PathBuf> {
        let bytes = Self::vector_bytes(vector);
        if bytes.is_empty() || bytes.contains(&0) {
            return None;
        }
        std::str::from_utf8(&bytes).ok().map(PathBuf::from)
    }

    fn map_io_error(error: &std::io::Error, path: &std::path::Path) -> u8 {
        if std::fs::metadata(path).is_ok_and(|meta| meta.is_dir()) {
            return 6;
        }
        match error.kind() {
            std::io::ErrorKind::NotFound => 1,
            std::io::ErrorKind::PermissionDenied => 2,
            std::io::ErrorKind::AlreadyExists => 3,
            _ => 7,
        }
    }

    fn arg_read(
        &mut self,
        target: usize,
        index: usize,
        item: &Ty,
        span: Span,
    ) -> Result<u8, Diagnostic> {
        let Some(bytes) = self.io.args.get(index).cloned() else {
            return Ok(8);
        };
        let pending = self.new_vector(item, span)?;
        let mut status = 0;
        for byte in bytes {
            let value = Value::Integer(i128::from(byte), IntTy::U8);
            if matches!(
                self.vector_push(pending, value, item, span)?,
                Value::Some(_)
            ) {
                status = 4;
                break;
            }
        }
        let mut buffer = self.vectors.remove(&pending).expect("arg owner");
        if status == 0 {
            std::mem::swap(
                self.vectors.get_mut(&target).expect("target owner"),
                &mut buffer,
            );
        }
        self.release_allocation(buffer.allocation);
        Ok(status)
    }

    fn read_file_path(
        &mut self,
        target: usize,
        path_id: usize,
        item: &Ty,
        span: Span,
    ) -> Result<u8, Diagnostic> {
        let path_vec = self
            .vectors
            .get(&path_id)
            .ok_or_else(|| Diagnostic::runtime("E4003", span, "invalid path vector owner"))?;
        let Some(path) = Self::decode_path(path_vec) else {
            return Ok(5);
        };
        if std::fs::metadata(&path).is_ok_and(|meta| meta.is_dir()) {
            return Ok(6);
        }
        let file = match File::open(&path) {
            Ok(file) => file,
            Err(error) => return Ok(Self::map_io_error(&error, &path)),
        };
        let pending = self.new_vector(item, span)?;
        let mut status = 0;
        for byte in BufReader::new(file).bytes() {
            let Ok(byte) = byte else {
                status = 7;
                break;
            };
            let value = Value::Integer(i128::from(byte), IntTy::U8);
            if matches!(
                self.vector_push(pending, value, item, span)?,
                Value::Some(_)
            ) {
                status = 4;
                break;
            }
        }
        let mut buffer = self.vectors.remove(&pending).expect("read_file owner");
        if status == 0 {
            std::mem::swap(
                self.vectors.get_mut(&target).expect("target owner"),
                &mut buffer,
            );
        }
        self.release_allocation(buffer.allocation);
        Ok(status)
    }

    fn write_file_path(&self, source: &VectorState, path_vec: &VectorState) -> u8 {
        let Some(path) = Self::decode_path(path_vec) else {
            return 5;
        };
        let file = match File::create_new(&path) {
            Ok(file) => file,
            Err(error) => return Self::map_io_error(&error, &path),
        };
        let mut writer = BufWriter::new(file);
        let bytes = Self::vector_bytes(source);
        if writer.write_all(&bytes).is_err() || writer.flush().is_err() {
            7
        } else {
            0
        }
    }

    fn write_stream(&self, source: &VectorState, stderr: bool) -> u8 {
        let bytes = Self::vector_bytes(source);
        if let Some(capture) = &self.io.capture {
            let mut capture = capture.borrow_mut();
            let stream = if stderr {
                &mut capture.stderr
            } else {
                &mut capture.stdout
            };
            stream.extend_from_slice(&bytes);
            return 0;
        }
        let result = if stderr {
            let mut out = std::io::stderr().lock();
            out.write_all(&bytes).and_then(|()| out.flush())
        } else {
            let mut out = std::io::stdout().lock();
            out.write_all(&bytes).and_then(|()| out.flush())
        };
        if result.is_err() {
            7
        } else {
            0
        }
    }

    fn map_fs_error_kind(kind: std::io::ErrorKind) -> u8 {
        match kind {
            std::io::ErrorKind::NotFound => 1,
            std::io::ErrorKind::PermissionDenied => 2,
            std::io::ErrorKind::AlreadyExists => 3,
            _ => 7,
        }
    }

    fn mkdir_path(path_vec: &VectorState) -> u8 {
        let Some(path) = Self::decode_path(path_vec) else {
            return 5;
        };
        match std::fs::create_dir(&path) {
            Ok(()) => 0,
            Err(error) => Self::map_fs_error_kind(error.kind()),
        }
    }

    fn remove_file_path(path_vec: &VectorState) -> u8 {
        let Some(path) = Self::decode_path(path_vec) else {
            return 5;
        };
        if std::fs::metadata(&path).is_ok_and(|meta| meta.is_dir()) {
            return 6;
        }
        match std::fs::remove_file(&path) {
            Ok(()) => 0,
            Err(error) => Self::map_fs_error_kind(error.kind()),
        }
    }

    fn rename_path(from_vec: &VectorState, to_vec: &VectorState) -> u8 {
        let Some(from) = Self::decode_path(from_vec) else {
            return 5;
        };
        let Some(to) = Self::decode_path(to_vec) else {
            return 5;
        };
        if std::fs::metadata(&from).is_ok_and(|meta| !meta.is_dir())
            && std::fs::metadata(&to).is_ok_and(|meta| meta.is_dir())
        {
            return 6;
        }
        match std::fs::rename(&from, &to) {
            Ok(()) => 0,
            Err(error) => Self::map_fs_error_kind(error.kind()),
        }
    }

    fn alloc_operation(
        &mut self,
        op: crate::alloc::Op,
        span: Span,
        frames: &[Frame],
        values: &mut Vec<Value>,
    ) -> Result<Value, Diagnostic> {
        use crate::alloc::Op;
        match op {
            Op::Global => Ok(Value::Unit),
            Op::ArenaNew => {
                let id = self.storage_id(span)?;
                self.arenas.insert(id, Vec::new());
                Ok(Value::Arena(id))
            }
            Op::ArenaHandle => {
                let reference = values.pop().unwrap();
                let Some(&Value::Arena(id)) = self.reference(&reference, frames) else {
                    return Err(Diagnostic::runtime(
                        "E4003",
                        span,
                        "arena_handle requires a live arena",
                    ));
                };
                Ok(Value::ArenaHandle(id))
            }
            Op::ArenaReset => {
                let Value::Arena(old) = values.pop().unwrap() else {
                    unreachable!("checked arena")
                };
                self.release_arena(old, span)?;
                let id = self.storage_id(span)?;
                self.arenas.insert(id, Vec::new());
                Ok(Value::Arena(id))
            }
            Op::LayoutValid => {
                let align = match values.pop().unwrap() {
                    Value::Integer(v, IntTy::Usize) => v as usize,
                    _ => unreachable!("checked usize align"),
                };
                let size = match values.pop().unwrap() {
                    Value::Integer(v, IntTy::Usize) => v as usize,
                    _ => unreachable!("checked usize size"),
                };
                Ok(Value::Boolean(crate::alloc::layout_valid(size, align)))
            }
            Op::BlockAlloc => {
                let align = match values.pop().unwrap() {
                    Value::Integer(v, IntTy::Usize) => v as usize,
                    _ => unreachable!("checked usize align"),
                };
                let size = match values.pop().unwrap() {
                    Value::Integer(v, IntTy::Usize) => v as usize,
                    _ => unreachable!("checked usize size"),
                };
                let _handle = values.pop().unwrap();
                if !crate::alloc::layout_valid(size, align) {
                    return Ok(Value::None);
                }
                let allocation = if size == 0 {
                    None
                } else {
                    let layout = crate::layout::Layout::scalar(size, align);
                    let Some(alloc) = self.allocate(&layout) else {
                        return Ok(Value::None);
                    };
                    Some(alloc)
                };
                let id = self.storage_id(span)?;
                self.blocks.insert(
                    id,
                    RuntimeBlock {
                        allocation,
                        size,
                        align,
                    },
                );
                Ok(Value::Some(Box::new(Value::Block(id))))
            }
            Op::BlockTryGrow => {
                let new_align = match values.pop().unwrap() {
                    Value::Integer(v, IntTy::Usize) => v as usize,
                    _ => unreachable!("checked usize align"),
                };
                let new_size = match values.pop().unwrap() {
                    Value::Integer(v, IntTy::Usize) => v as usize,
                    _ => unreachable!("checked usize size"),
                };
                let owner = values.pop().unwrap();
                if !matches!(&owner, Value::Reference { mutable: true, .. }) {
                    return Err(Diagnostic::runtime(
                        "E4003",
                        span,
                        "block_try_grow requires an exclusive reference",
                    ));
                }
                let Some(&Value::Block(id)) = self.reference(&owner, frames) else {
                    return Err(Diagnostic::runtime(
                        "E4003",
                        span,
                        "invalid block reference",
                    ));
                };
                if !crate::alloc::layout_valid(new_size, new_align) {
                    return Ok(Value::Integer(2, IntTy::U8));
                }
                let old_size = self
                    .blocks
                    .get(&id)
                    .ok_or_else(|| Diagnostic::runtime("E4003", span, "invalid block owner"))?
                    .size;
                if old_size == 0 && new_size == 0 {
                    self.blocks.get_mut(&id).unwrap().align = new_align;
                    return Ok(Value::Integer(0, IntTy::U8));
                }
                if new_size == 0 {
                    let old_alloc = self.blocks.get_mut(&id).unwrap().allocation.take();
                    self.release_allocation(old_alloc);
                    let blk = self.blocks.get_mut(&id).unwrap();
                    blk.size = 0;
                    blk.align = new_align;
                    return Ok(Value::Integer(0, IntTy::U8));
                }
                let layout = crate::layout::Layout::scalar(new_size, new_align);
                let Some(new_alloc) = self.allocate(&layout) else {
                    return Ok(Value::Integer(1, IntTy::U8));
                };
                let old_alloc = self
                    .blocks
                    .get_mut(&id)
                    .unwrap()
                    .allocation
                    .replace(new_alloc);
                if old_size > 0 {
                    self.release_allocation(old_alloc);
                }
                let blk = self.blocks.get_mut(&id).unwrap();
                blk.size = new_size;
                blk.align = new_align;
                Ok(Value::Integer(0, IntTy::U8))
            }
            Op::BlockDealloc => {
                let Value::Block(id) = values.pop().unwrap() else {
                    return Err(Diagnostic::runtime("E4003", span, "invalid block value"));
                };
                let blk = self
                    .blocks
                    .remove(&id)
                    .ok_or_else(|| Diagnostic::runtime("E4003", span, "double block dealloc"))?;
                if blk.size > 0 {
                    self.release_allocation(blk.allocation);
                }
                Ok(Value::Unit)
            }
            Op::BlockSize | Op::BlockAlign => {
                let owner = values.pop().unwrap();
                let Some(&Value::Block(id)) = self.reference(&owner, frames) else {
                    return Err(Diagnostic::runtime(
                        "E4003",
                        span,
                        "invalid block reference",
                    ));
                };
                let blk = self
                    .blocks
                    .get(&id)
                    .ok_or_else(|| Diagnostic::runtime("E4003", span, "invalid block owner"))?;
                let field = if op == Op::BlockSize {
                    blk.size
                } else {
                    blk.align
                };
                Ok(Value::Integer(field as i128, IntTy::Usize))
            }
        }
    }

    fn vector_operation(
        &mut self,
        op: crate::vector::Op,
        item: &Ty,
        span: Span,
        frames: &[Frame],
        values: &mut Vec<Value>,
    ) -> Result<Value, Diagnostic> {
        use crate::vector::Op;
        if op == Op::SetExit {
            let Some(Value::Integer(code, IntTy::U8)) = values.pop() else {
                unreachable!("checked process status")
            };
            self.exit_status = code as u8;
            return Ok(Value::Unit);
        }
        if op == Op::ArgCount {
            return Ok(Value::Integer(self.io.args.len() as i128, IntTy::Usize));
        }
        if op == Op::New {
            return Ok(Value::Vector(self.new_vector(item, span)?));
        }
        if op == Op::NewIn {
            let Some(Value::ArenaHandle(arena)) = values.pop() else {
                unreachable!("checked arena handle")
            };
            let id = self.new_vector(item, span)?;
            self.vectors.get_mut(&id).unwrap().arena = Some(arena);
            return Ok(Value::Vector(id));
        }
        if matches!(op, Op::AsSlice | Op::AsMutSlice) || op.on_slice() {
            return self.slice_operation(op, span, frames, values);
        }
        if op == Op::IntoEmpty {
            let Some(Value::Vector(id)) = values.pop() else {
                unreachable!("checked owned vector")
            };
            let vector = self
                .vectors
                .remove(&id)
                .filter(|v| v.item.same_shape(item))
                .ok_or_else(|| Diagnostic::runtime("E4003", span, "invalid vector owner"))?;
            if !vector.elements.is_empty() {
                return Err(Diagnostic::runtime(
                    "E4003",
                    span,
                    "vec_into_empty received a nonempty vector",
                ));
            }
            self.release_allocation(vector.allocation);
            return Ok(Value::Unit);
        }
        let value = (op == Op::SetCopy).then(|| values.pop().unwrap());
        let argument = (op.arity() >= 2).then(|| values.pop().unwrap());
        let owner = values.pop().unwrap();
        if op.exclusive() && !matches!(&owner, Value::Reference { mutable: true, .. }) {
            return Err(Diagnostic::runtime(
                "E4003",
                span,
                "vector mutation requires an exclusive reference",
            ));
        }
        let Some(&Value::Vector(id)) = self.reference(&owner, frames) else {
            return Err(Diagnostic::runtime(
                "E4003",
                span,
                "invalid vector reference",
            ));
        };
        let vector = self
            .vectors
            .get(&id)
            .filter(|v| v.item.same_shape(item))
            .ok_or_else(|| Diagnostic::runtime("E4003", span, "invalid vector owner"))?;
        match op {
            Op::ReadInput => Ok(Value::Integer(
                i128::from(self.read_input(id, item, span)?),
                IntTy::U8,
            )),
            Op::WriteOutput => Ok(Value::Integer(
                i128::from(self.write_output(vector)),
                IntTy::U8,
            )),
            Op::ArgRead => {
                let Some(Value::Integer(index, IntTy::Usize)) = argument else {
                    unreachable!("checked argument index")
                };
                Ok(Value::Integer(
                    i128::from(self.arg_read(id, index as usize, item, span)?),
                    IntTy::U8,
                ))
            }
            Op::ReadFile => {
                let path_ref = argument.unwrap();
                let Some(&Value::Vector(path_id)) = self.reference(&path_ref, frames) else {
                    return Err(Diagnostic::runtime(
                        "E4003",
                        span,
                        "invalid path vector reference",
                    ));
                };
                Ok(Value::Integer(
                    i128::from(self.read_file_path(id, path_id, item, span)?),
                    IntTy::U8,
                ))
            }
            Op::WriteFile => {
                let path_ref = argument.unwrap();
                let Some(&Value::Vector(path_id)) = self.reference(&path_ref, frames) else {
                    return Err(Diagnostic::runtime(
                        "E4003",
                        span,
                        "invalid path vector reference",
                    ));
                };
                let path_vec = self.vectors.get(&path_id).ok_or_else(|| {
                    Diagnostic::runtime("E4003", span, "invalid path vector owner")
                })?;
                Ok(Value::Integer(
                    i128::from(self.write_file_path(vector, path_vec)),
                    IntTy::U8,
                ))
            }
            Op::WriteStdout => Ok(Value::Integer(
                i128::from(self.write_stream(vector, false)),
                IntTy::U8,
            )),
            Op::WriteStderr => Ok(Value::Integer(
                i128::from(self.write_stream(vector, true)),
                IntTy::U8,
            )),
            Op::Mkdir => Ok(Value::Integer(
                i128::from(Self::mkdir_path(vector)),
                IntTy::U8,
            )),
            Op::RemoveFile => Ok(Value::Integer(
                i128::from(Self::remove_file_path(vector)),
                IntTy::U8,
            )),
            Op::Rename => {
                let to_ref = argument.unwrap();
                let Some(&Value::Vector(to_id)) = self.reference(&to_ref, frames) else {
                    return Err(Diagnostic::runtime(
                        "E4003",
                        span,
                        "invalid destination path vector reference",
                    ));
                };
                let to_vec = self.vectors.get(&to_id).ok_or_else(|| {
                    Diagnostic::runtime("E4003", span, "invalid destination path vector owner")
                })?;
                Ok(Value::Integer(
                    i128::from(Self::rename_path(vector, to_vec)),
                    IntTy::U8,
                ))
            }
            Op::Len => Ok(Value::Integer(vector.elements.len() as i128, IntTy::Usize)),
            Op::GetCopy => {
                let Some(Value::Integer(index, IntTy::Usize)) = argument else {
                    unreachable!("checked vector index")
                };
                let value = vector.elements.get(index as usize).ok_or_else(|| {
                    Diagnostic::runtime("E4006", span, "vector index out of bounds")
                })?;
                if !value.copyable() {
                    return Err(Diagnostic::runtime(
                        "E4003",
                        span,
                        "vector element cannot be copied",
                    ));
                }
                Ok(value.clone())
            }
            Op::SetCopy => {
                let Some(Value::Integer(index, IntTy::Usize)) = argument else {
                    unreachable!("checked vector index")
                };
                let value = value.unwrap();
                if !value.copyable() {
                    return Err(Diagnostic::runtime(
                        "E4003",
                        span,
                        "vector element cannot be copied",
                    ));
                }
                let slot = self
                    .vectors
                    .get_mut(&id)
                    .unwrap()
                    .elements
                    .get_mut(index as usize)
                    .ok_or_else(|| {
                        Diagnostic::runtime("E4006", span, "vector index out of bounds")
                    })?;
                *slot = value;
                Ok(Value::Unit)
            }
            Op::Pop => Ok(self
                .vectors
                .get_mut(&id)
                .unwrap()
                .elements
                .pop()
                .map_or(Value::None, |value| Value::Some(Box::new(value)))),
            Op::TryPush => self.vector_push(id, argument.unwrap(), item, span),
            Op::SwapRemove => {
                let Some(Value::Integer(index, IntTy::Usize)) = argument else {
                    unreachable!("checked vector index")
                };
                let elements = &mut self.vectors.get_mut(&id).unwrap().elements;
                if index as usize >= elements.len() {
                    return Err(Diagnostic::runtime(
                        "E4006",
                        span,
                        "vector index out of bounds",
                    ));
                }
                Ok(elements.swap_remove(index as usize))
            }
            Op::New
            | Op::NewIn
            | Op::SetExit
            | Op::ArgCount
            | Op::AsSlice
            | Op::AsMutSlice
            | Op::SliceAsSlice
            | Op::SliceLen
            | Op::SliceGet
            | Op::SliceGetMut
            | Op::SliceRange
            | Op::SliceRangeMut
            | Op::SliceSwap
            | Op::SliceSplitMut
            | Op::IntoEmpty => {
                unreachable!()
            }
        }
    }

    fn slice_operation(
        &mut self,
        op: crate::vector::Op,
        span: Span,
        frames: &[Frame],
        values: &mut Vec<Value>,
    ) -> Result<Value, Diagnostic> {
        use crate::vector::Op;
        let mut args = values.split_off(values.len() - op.arity()).into_iter();
        let owner = args.next().unwrap();
        let mut index = || match args.next() {
            Some(Value::Integer(value, IntTy::Usize)) => value as usize,
            _ => unreachable!("checked slice index"),
        };
        let invalid = |message| Diagnostic::runtime("E4003", span, message);
        let from_vector = matches!(op, Op::AsSlice | Op::AsMutSlice);
        if let Value::StaticSlice { bytes, start, len } = owner {
            if from_vector {
                return Err(invalid("invalid slice operand"));
            }
            if start.checked_add(len).is_none_or(|end| end > bytes.len()) {
                return Err(invalid("static slice range out of bounds"));
            }
            return match op {
                Op::SliceAsSlice => Ok(Value::StaticSlice { bytes, start, len }),
                Op::SliceLen => Ok(Value::Integer(len as i128, IntTy::Usize)),
                Op::SliceGet => {
                    let i = index();
                    if i >= len {
                        return Err(Diagnostic::runtime(
                            "E4006",
                            span,
                            "slice index out of bounds",
                        ));
                    }
                    Ok(Value::StaticByte(bytes[start + i]))
                }
                Op::SliceRange => {
                    let (first, end) = (index(), index());
                    if first > end || end > len {
                        return Err(Diagnostic::runtime(
                            "E4006",
                            span,
                            "slice range out of bounds",
                        ));
                    }
                    Ok(Value::StaticSlice {
                        bytes,
                        start: start + first,
                        len: end - first,
                    })
                }
                _ => Err(invalid("static byte slices are read-only")),
            };
        }
        let (frame, local, path, start, len) = match owner {
            Value::Reference {
                frame, local, path, ..
            } if from_vector => (frame, local, path, 0, usize::MAX),
            Value::Slice {
                frame,
                local,
                path,
                start,
                len,
            } if !from_vector => (frame, local, path, start, len),
            _ => return Err(invalid("invalid slice operand")),
        };
        let vector = Value::Reference {
            mutable: false,
            frame,
            local,
            path: path.clone(),
        };
        let Some(Value::Vector(id)) = self.reference(&vector, frames) else {
            return Err(invalid("slice outlived its vector"));
        };
        let current = self.vectors.get(id).map_or(0, |v| v.elements.len());
        let len = if from_vector { current } else { len };
        if start.checked_add(len).is_none_or(|end| end > current) {
            return Err(invalid("slice outlived its vector's elements"));
        }
        match op {
            Op::AsSlice | Op::AsMutSlice | Op::SliceAsSlice => Ok(Value::Slice {
                frame,
                local,
                path,
                start,
                len,
            }),
            Op::SliceLen => Ok(Value::Integer(len as i128, IntTy::Usize)),
            Op::SliceSwap => {
                let (i, j) = (index(), index());
                // Both indices are checked before any element moves.
                if i >= len || j >= len {
                    return Err(Diagnostic::runtime(
                        "E4006",
                        span,
                        "slice index out of bounds",
                    ));
                }
                let id = *id;
                self.vectors
                    .get_mut(&id)
                    .unwrap()
                    .elements
                    .swap(start + i, start + j);
                Ok(Value::Unit)
            }
            Op::SliceGet | Op::SliceGetMut => {
                let i = index();
                if i >= len {
                    return Err(Diagnostic::runtime(
                        "E4006",
                        span,
                        "slice index out of bounds",
                    ));
                }
                let mut path = path;
                path.push(Step::Element(start + i));
                Ok(Value::Reference {
                    mutable: op == Op::SliceGetMut,
                    frame,
                    local,
                    path,
                })
            }
            Op::SliceRange | Op::SliceRangeMut => {
                let (first, end) = (index(), index());
                if first > end || end > len {
                    return Err(Diagnostic::runtime(
                        "E4006",
                        span,
                        "slice range out of bounds",
                    ));
                }
                Ok(Value::Slice {
                    frame,
                    local,
                    path,
                    start: start + first,
                    len: end - first,
                })
            }
            Op::SliceSplitMut => {
                let mid = index();
                if mid > len {
                    return Err(Diagnostic::runtime(
                        "E4006",
                        span,
                        "slice split point out of bounds",
                    ));
                }
                let half = |start, len| Value::Slice {
                    frame,
                    local,
                    path: path.clone(),
                    start,
                    len,
                };
                Ok(Value::Record(vec![
                    ("left".into(), Some(half(start, mid))),
                    ("right".into(), Some(half(start + mid, len - mid))),
                ]))
            }
            _ => unreachable!("slice operation"),
        }
    }

    fn vector_push(
        &mut self,
        id: usize,
        value: Value,
        item: &Ty,
        span: Span,
    ) -> Result<Value, Diagnostic> {
        let vector = self.vectors.get_mut(&id).unwrap();
        if vector.elements.len() == vector.capacity {
            let layout = crate::layout::Layout::of(item).unwrap();
            let maximum = (isize::MAX as usize)
                .checked_div(layout.size)
                .unwrap_or(usize::MAX);
            if vector.capacity >= maximum {
                return Ok(Value::Some(Box::new(value)));
            }
            let capacity = vector.capacity.saturating_mul(2).max(1).min(maximum);
            vector
                .elements
                .try_reserve_exact(capacity - vector.elements.len())
                .map_err(|_| {
                    Diagnostic::runtime(
                        "E4005",
                        span,
                        "interpreter vector bookkeeping allocation failed",
                    )
                })?;
            let allocation = if layout.size == 0 {
                None
            } else {
                let requested = crate::layout::Layout::scalar(layout.size * capacity, layout.align);
                let Some(allocation) = self.allocate(&requested) else {
                    return Ok(Value::Some(Box::new(value)));
                };
                Some(allocation)
            };
            let vector = self.vectors.get_mut(&id).unwrap();
            vector.capacity = capacity;
            if let Some(arena) = vector.arena {
                // The new chunk joins the region; the old one stays there
                // until the region is reset or destroyed (dealloc is a no-op).
                let chunks = self.arenas.get_mut(&arena).ok_or_else(|| {
                    Diagnostic::runtime("E4003", span, "region-backed vector outlived its arena")
                })?;
                chunks.extend(allocation);
            } else {
                let previous = std::mem::replace(&mut vector.allocation, allocation);
                self.release_allocation(previous);
            }
        }
        self.vectors.get_mut(&id).unwrap().elements.push(value);
        Ok(Value::None)
    }

    fn initialize_heap(
        &mut self,
        id: usize,
        item: &Ty,
        payload: Value,
        span: Span,
        frames: &[Frame],
    ) -> Result<(), Diagnostic> {
        if !self.fits(&payload, item, frames) {
            return Err(Diagnostic::runtime(
                "E4003",
                span,
                "invalid heap payload type",
            ));
        }
        let slot = self
            .heap_slots
            .get_mut(&id)
            .filter(|slot| slot.item.same_shape(item) && slot.payload.is_none())
            .ok_or_else(|| Diagnostic::runtime("E4003", span, "invalid heap initialization"))?;
        slot.payload = Some(payload);
        Ok(())
    }

    fn take_heap_payload(&mut self, id: usize, item: &Ty, span: Span) -> Result<Value, Diagnostic> {
        self.heap_slots
            .get_mut(&id)
            .filter(|slot| slot.item.same_shape(item))
            .and_then(|slot| slot.payload.take())
            .ok_or_else(|| Diagnostic::runtime("E4003", span, "invalid owned heap payload"))
    }

    fn owned_resource<'b>(&'b self, mut value: &'b Value, path: &[Step]) -> Option<usize> {
        for step in path {
            value = match (step, value) {
                (Step::Field(index), Value::Record(fields)) => fields[*index].1.as_ref()?,
                (Step::Some, Value::Some(inner)) => inner,
                (Step::Some, Value::None) => return None,
                (
                    Step::Variant {
                        tag,
                        payload,
                        value: expected,
                        member,
                    },
                    Value::Record(fields),
                ) => {
                    if !matches!(fields[*tag].1.as_ref(), Some(Value::Integer(actual, _)) if actual == expected)
                    {
                        return None;
                    }
                    fields[*payload].1.as_ref()?.member(*member)?
                }
                (Step::HeapPayload, Value::HeapOwned(id)) => {
                    self.heap_slots.get(id)?.payload.as_ref()?
                }
                _ => unreachable!("checked runtime ownership path"),
            };
        }
        match value {
            Value::Resource(id) => Some(*id),
            _ => unreachable!("resource ownership leaf"),
        }
    }

    fn resources(&self, value: &Value, out: &mut Vec<usize>) {
        match value {
            Value::Record(fields) => fields
                .iter()
                .filter_map(|(_, value)| value.as_ref())
                .for_each(|value| self.resources(value, out)),
            Value::Resource(id) => out.push(*id),
            Value::Some(value) => self.resources(value, out),
            Value::Union { member, .. } => {
                if let Some(value) = member.as_ref() {
                    self.resources(value, out);
                }
            }
            Value::HeapOwned(id) => {
                if let Some(payload) = self
                    .heap_slots
                    .get(id)
                    .and_then(|slot| slot.payload.as_ref())
                {
                    self.resources(payload, out);
                }
            }
            _ => {}
        }
    }

    fn fits(&self, value: &Value, expected: &Ty, frames: &[Frame]) -> bool {
        match (value, expected) {
            (Value::Reference { mutable, .. }, Ty::SharedRef(inner) | Ty::MutRef(inner))
                if !matches!(expected, Ty::MutRef(_)) || *mutable =>
            {
                self.reference(value, frames).is_some_and(|referent| {
                    if let (Value::Resource(id), Ty::Resource(name, caps)) =
                        (referent, inner.as_ref())
                    {
                        self.issued.get(*id).is_some_and(|r| &r.ty == name)
                            && self
                                .active
                                .get(*id)
                                .is_some_and(|active| caps.is_subset(active))
                    } else {
                        self.fits(referent, inner, frames)
                    }
                })
            }
            (Value::Union { active, member }, Ty::Record(record)) if record.is_union => {
                record.fields.get(*active).is_some_and(|field| {
                    member
                        .as_ref()
                        .as_ref()
                        .is_some_and(|value| self.fits(value, &field.ty, frames))
                })
            }
            (Value::Record(values), Ty::Record(record)) if !record.is_union => {
                values.len() == record.fields.len()
                    && values
                        .iter()
                        .zip(&record.fields)
                        .all(|((name, value), field)| {
                            *name == field.name
                                && value
                                    .as_ref()
                                    .is_some_and(|value| self.fits(value, &field.ty, frames))
                        })
            }
            (Value::Unit, Ty::Unit) => true,
            (Value::Boolean(_), Ty::Bool) => true,
            (Value::Integer(value, kind), Ty::Int(expected)) => {
                kind == expected && kind.contains(*value)
            }
            (Value::None, Ty::Option(_, cases)) => cases.none(),
            (Value::Some(value), Ty::Option(t, cases)) => {
                cases.some() && self.fits(value, t, frames)
            }
            (
                Value::Slice {
                    frame,
                    local,
                    path,
                    start,
                    len,
                },
                Ty::Slice(item) | Ty::SliceMut(item),
            ) => {
                let owner = Value::Reference {
                    mutable: false,
                    frame: *frame,
                    local: *local,
                    path: path.clone(),
                };
                matches!(self.reference(&owner, frames), Some(Value::Vector(id))
                if self.vectors.get(id).is_some_and(|v| {
                    v.item.same_shape(item)
                        && start.checked_add(*len).is_some_and(|end| end <= v.elements.len())
                }))
            }
            (Value::StaticSlice { bytes, start, len }, Ty::Slice(item)) => {
                **item == Ty::Int(IntTy::U8)
                    && start
                        .checked_add(*len)
                        .is_some_and(|end| end <= bytes.len())
            }
            (Value::StaticByte(_), Ty::SharedRef(item)) => **item == Ty::Int(IntTy::U8),
            (Value::Unit, Ty::GlobalAlloc) => true,
            (Value::Block(id), Ty::Block) => self.blocks.contains_key(id),
            (Value::Arena(id), Ty::Arena(_)) | (Value::ArenaHandle(id), Ty::ArenaHandle(_)) => {
                self.arenas.contains_key(id)
            }
            (Value::Vector(id), Ty::Vector(item, region)) => {
                self.vectors.get(id).is_some_and(|v| {
                    v.item.same_shape(item)
                        && v.elements.len() <= v.capacity
                        && v.arena.is_some() == region.is_some()
                        && v.arena.is_none_or(|arena| self.arenas.contains_key(&arena))
                })
            }
            (Value::HeapSlot(id), Ty::HeapSlot(item)) => self
                .heap_slots
                .get(id)
                .is_some_and(|slot| slot.item.same_shape(item) && slot.payload.is_none()),
            (Value::HeapOwned(id), Ty::Owned(item)) => {
                self.heap_slots.get(id).is_some_and(|slot| {
                    slot.item.same_shape(item)
                        && slot
                            .payload
                            .as_ref()
                            .is_some_and(|payload| self.fits(payload, item, frames))
                })
            }
            (Value::Resource(id), Ty::Resource(name, caps)) => self
                .issued
                .get(*id)
                .map(|r| &r.ty == name && self.active.get(*id) == Some(caps))
                .unwrap_or(false),
            _ => false,
        }
    }
    fn discard(&self, value: Value, span: Span) -> Result<(), Diagnostic> {
        let mut resources = Vec::new();
        self.resources(&value, &mut resources);
        if resources
            .iter()
            .all(|id| self.active.get(*id).is_some_and(BTreeSet::is_empty))
        {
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
        self.active.push(caps.clone());
        self.issued.push(Resource {
            id,
            ty: name.clone(),
            capabilities: caps.clone(),
        });
        Ok(Value::Resource(id))
    }
    fn check_result(
        &self,
        function: usize,
        audit: &CallAudit,
        result: &Value,
        span: Span,
        frames: &[Frame],
    ) -> Result<(), Diagnostic> {
        if !audit.required.iter().all(|(resource, caps)| {
            caps.iter()
                .all(|cap| self.cap_consumed.contains(&(*resource, cap.clone())))
        }) {
            return Err(Diagnostic::runtime(
                "E4003",
                span,
                "owned input consumption contract was not fulfilled",
            ));
        }
        let mut returned = Vec::new();
        self.resources(result, &mut returned);
        for (param, reference) in &audit.storage {
            let Ty::MutRef(inner) = &self.checked.program.functions[function].params[*param].ty
            else {
                unreachable!()
            };
            let referent = self.reference(reference, frames).ok_or_else(|| {
                Diagnostic::runtime("E4003", span, "borrowed storage is no longer alive")
            })?;
            if !self.fits(referent, inner, frames) {
                return Err(Diagnostic::runtime(
                    "E4003",
                    span,
                    "borrowed storage did not restore its fixed type",
                ));
            }
            self.resources(referent, &mut returned);
        }
        if !audit.preserved.iter().all(|(id, destination)| {
            let selected = match destination {
                crate::ownership::Destination::Return(path) => self.owned_resource(result, path),
                crate::ownership::Destination::ReturnCases(paths) => {
                    let mut selected = paths
                        .iter()
                        .filter_map(|path| self.owned_resource(result, path));
                    let first = selected.next();
                    if selected.next().is_some() {
                        None
                    } else {
                        first
                    }
                }
                crate::ownership::Destination::Storage { param, path } => self
                    .reference(&audit.storage[param], frames)
                    .and_then(|value| self.owned_resource(value, path)),
            };
            selected == Some(*id)
                && returned.iter().filter(|returned| *returned == id).count() == 1
                && !self.consumed.contains(id)
        }) {
            return Err(Diagnostic::runtime(
                "E4003",
                span,
                "owned input identity was not preserved at its declared output location",
            ));
        }
        if !self.fits(
            result,
            &self.checked.program.functions[function].result,
            frames,
        ) {
            return Err(Diagnostic::runtime(
                "E4003",
                span,
                "runtime result does not match the checked signature",
            ));
        }
        Ok(())
    }
    fn host(&mut self, function: usize, args: Vec<Value>, span: Span) -> Result<Value, Diagnostic> {
        let signature = &self.checked.program.functions[function];
        match self.config.bindings[&signature.name] {
            HostOp::Issue => {
                let ty = signature.result.clone();
                let value = self.issue(&ty, span)?;
                if matches!(ty, Ty::Option(_, _)) && value != Value::None {
                    Ok(Value::Some(Box::new(value)))
                } else {
                    Ok(value)
                }
            }
            HostOp::Consume => {
                let Value::Resource(resource) = args.into_iter().next().unwrap() else {
                    unreachable!()
                };
                let caps = &signature.contract[0].consumed;
                if !caps.is_subset(&self.active[resource]) {
                    return Err(Diagnostic::runtime(
                        "E4003",
                        span,
                        "capability was absent or consumed twice",
                    ));
                }
                for cap in caps {
                    self.active[resource].remove(cap);
                    self.cap_consumed.insert((resource, cap.clone()));
                    self.cap_consumption_order.push((resource, cap.clone()));
                }
                if self.active[resource].is_empty() {
                    self.consumed.insert(resource);
                    self.consumption_order.push(resource);
                }
                if signature.result == Ty::Unit {
                    Ok(Value::Unit)
                } else {
                    Ok(Value::Resource(resource))
                }
            }
            HostOp::Unit => Ok(Value::Unit),
            HostOp::Observe => {
                let Value::Integer(tag, IntTy::Usize) = args[0] else {
                    unreachable!("checked observer argument");
                };
                self.events.push(RuntimeEvent::Observed(tag as usize));
                Ok(Value::Unit)
            }
        }
    }
    fn execute(&mut self, entry: usize, span: Span) -> Result<Value, Diagnostic> {
        let program = &self.checked.program;
        let mut tasks = vec![Task::Invoke(entry, span)];
        let mut values: Vec<Value> = Vec::new();
        let mut frames: Vec<Frame> = Vec::new();
        let mut next_frame = 0usize;
        let mut temporaries = Vec::new();
        let mut cleanup_depth = 0;
        let mut call_depth = 0;
        while let Some(task) = tasks.pop() {
            match task {
                Task::Eval(expr) => {
                    self.tick(expr.span)?;
                    if matches!(expr.checked_ty, Some(Ty::SharedRef(_)))
                        && !matches!(
                            expr.kind,
                            ExprKind::BorrowPlace { mutable: false, .. }
                                | ExprKind::Read {
                                    copy: Some(true),
                                    ..
                                }
                                | ExprKind::ReadPlace { copy: true, .. }
                        )
                    {
                        tasks.push(Task::Weaken);
                    }
                    match &expr.kind {
                        ExprKind::Vector { op, element, args } => {
                            let item = if matches!(
                                *op,
                                crate::vector::Op::SetExit | crate::vector::Op::ArgCount
                            ) {
                                &Ty::Unit
                            } else {
                                element.as_deref().unwrap_or_else(|| {
                                    crate::vector::operand_item(
                                        *op,
                                        args[0].checked_ty.as_ref().unwrap(),
                                    )
                                    .unwrap()
                                })
                            };
                            tasks.push(Task::Vector(*op, item, expr.span));
                            tasks.extend(args.iter().rev().map(Task::Eval));
                        }
                        ExprKind::Alloc { op, args } => {
                            tasks.push(Task::Alloc(*op, expr.span));
                            tasks.extend(args.iter().rev().map(Task::Eval));
                        }
                        ExprKind::HeapReserve(item) => {
                            values.push(self.reserve_heap(item, expr.span)?)
                        }
                        ExprKind::HeapInit { slot, value } => {
                            let Some(Ty::Owned(item)) = &expr.checked_ty else {
                                unreachable!()
                            };
                            tasks.push(Task::HeapInit(item, expr.span));
                            tasks.push(Task::Eval(value));
                            tasks.push(Task::Eval(slot));
                        }
                        ExprKind::HeapTake(owner) => {
                            let Some(Ty::Owned(item)) = &owner.checked_ty else {
                                unreachable!()
                            };
                            tasks.push(Task::HeapTake(item, expr.span));
                            tasks.push(Task::Eval(owner));
                        }
                        ExprKind::HeapBorrow { owner, mutable } => {
                            tasks.push(Task::HeapBorrow {
                                mutable: *mutable,
                                span: expr.span,
                            });
                            tasks.push(Task::Eval(owner));
                        }
                        ExprKind::Replace { target, value } => {
                            tasks.push(Task::Replace(expr.span));
                            tasks.push(Task::Eval(value));
                            tasks.push(Task::Eval(target));
                        }
                        ExprKind::Borrow(_) | ExprKind::BorrowMut(_) => {
                            unreachable!("checked reference places")
                        }
                        ExprKind::BorrowPlace {
                            mutable,
                            local,
                            path,
                            indirect,
                            base_spans,
                        } => {
                            for span in base_spans {
                                self.tick(*span)?;
                            }
                            let frame = frames.last().unwrap();
                            if *indirect {
                                if let Some(Value::StaticByte(byte)) = &frame.slots[*local] {
                                    if *mutable {
                                        return Err(Diagnostic::runtime(
                                            "E4003",
                                            expr.span,
                                            "exclusive reborrow of a shared reference",
                                        ));
                                    }
                                    if !path.is_empty() {
                                        return Err(Diagnostic::runtime(
                                            "E4003",
                                            expr.span,
                                            "borrowed place is no longer initialized or alive",
                                        ));
                                    }
                                    values.push(Value::StaticByte(*byte));
                                    continue;
                                }
                            }
                            let reference = if *indirect {
                                let Some(Value::Reference {
                                    frame: owner,
                                    local: slot,
                                    path: base,
                                    mutable: parent_mutable,
                                }) = &frame.slots[*local]
                                else {
                                    unreachable!()
                                };
                                if *mutable && !*parent_mutable {
                                    return Err(Diagnostic::runtime(
                                        "E4003",
                                        expr.span,
                                        "exclusive reborrow of a shared reference",
                                    ));
                                }
                                let mut projected = base.clone();
                                projected.extend(path.iter().copied().map(Step::Field));
                                Value::Reference {
                                    mutable: *mutable,
                                    frame: *owner,
                                    local: *slot,
                                    path: projected,
                                }
                            } else {
                                Value::Reference {
                                    mutable: *mutable,
                                    frame: frame.id,
                                    local: *local,
                                    path: path.iter().copied().map(Step::Field).collect(),
                                }
                            };
                            if self.reference(&reference, &frames).is_none() {
                                return Err(Diagnostic::runtime(
                                    "E4003",
                                    expr.span,
                                    "borrowed place is no longer initialized or alive",
                                ));
                            }
                            values.push(reference);
                        }
                        ExprKind::ReadRef {
                            local,
                            path,
                            base_spans,
                        } => {
                            for span in base_spans {
                                self.tick(*span)?;
                            }
                            let reference = frames.last().unwrap().slots[*local].as_ref().unwrap();
                            values.push(self.read_reference(reference, path, &frames, expr.span)?);
                        }
                        ExprKind::ReadPlace {
                            local,
                            path,
                            copy,
                            base_spans,
                        } => {
                            for span in base_spans {
                                self.tick(*span)?;
                            }
                            let slot = &mut frames.last_mut().unwrap().slots[*local];
                            values.push(Value::read_place(slot, path, *copy, expr.span)?);
                        }
                        ExprKind::Construct { .. } => unreachable!(),
                        ExprKind::Record { record, fields } => {
                            tasks.push(Task::BuildRecord(record, fields));
                            tasks.extend(fields.iter().rev().map(|(_, value)| Task::Eval(value)));
                        }
                        ExprKind::Field { value, path, .. } => {
                            tasks.push(Task::Field(
                                path,
                                value.checked_ty.as_ref().unwrap(),
                                expr.checked_ty.as_ref().unwrap(),
                                expr.span,
                            ));
                            tasks.push(Task::Eval(value));
                        }
                        ExprKind::Deref(value) => {
                            tasks.push(Task::Deref(expr.span));
                            tasks.push(Task::Eval(value));
                        }
                        ExprKind::Unit => values.push(Value::Unit),
                        ExprKind::Boolean(value) => values.push(Value::Boolean(*value)),
                        ExprKind::ByteString(bytes) => values.push(Value::StaticSlice {
                            bytes: std::sync::Arc::from(bytes.as_slice()),
                            start: 0,
                            len: bytes.len(),
                        }),
                        ExprKind::Integer { value, .. } => {
                            let Some(Ty::Int(kind)) = expr.checked_ty else {
                                unreachable!()
                            };
                            values.push(Value::Integer(*value, kind));
                        }
                        ExprKind::None => values.push(Value::None),
                        ExprKind::Some(inner) => {
                            tasks.push(Task::Wrap);
                            tasks.push(Task::Eval(inner));
                        }
                        ExprKind::Unary { op, value } => {
                            tasks.push(Task::Unary(*op, expr.span));
                            tasks.push(Task::Eval(value));
                        }
                        ExprKind::Binary { op, left, right } => {
                            tasks.push(Task::BinaryLeft(*op, right, expr.span));
                            tasks.push(Task::Eval(left));
                        }
                        ExprKind::Read { local, copy } => {
                            let slot = &mut frames.last_mut().unwrap().slots[*local];
                            let copy = copy.ok_or_else(|| {
                                Diagnostic::runtime(
                                    "E4003",
                                    expr.span,
                                    "executed an unchecked, unreachable expression",
                                )
                            })?;
                            let value = Value::read_place(slot, &[], copy, expr.span)?;
                            values.push(value);
                        }
                        ExprKind::Call { function, args, .. } => {
                            tasks.push(Task::Invoke(*function, expr.span));
                            tasks.extend(args.iter().rev().map(Task::Eval));
                        }
                        ExprKind::Name(_)
                        | ExprKind::CallName { .. }
                        | ExprKind::MatchValue(_)
                        | ExprKind::Hoisted { .. } => unreachable!(),
                    }
                }
                Task::Wrap => {
                    let value = values.pop().unwrap();
                    values.push(Value::Some(Box::new(value)));
                }
                Task::Weaken => {
                    if let Some(Value::Reference { mutable, .. }) = values.last_mut() {
                        *mutable = false;
                    }
                }
                Task::BuildRecord(record, fields) => {
                    if record.is_union {
                        let active = record.projections[&fields[0].0][0];
                        let member = Box::new(Some(values.pop().unwrap()));
                        values.push(Value::Union { active, member });
                        continue;
                    }
                    let base = values.len() - fields.len();
                    let mut inputs: Vec<_> = values.split_off(base).into_iter().map(Some).collect();
                    let result = record
                        .fields
                        .iter()
                        .map(|field| {
                            let index = fields
                                .iter()
                                .position(|(name, _)| *name == field.name)
                                .unwrap();
                            (field.name.clone(), inputs[index].take())
                        })
                        .collect();
                    values.push(Value::Record(result));
                }
                Task::Field(path, owner_ty, field_ty, span) => {
                    let value = values.pop().unwrap();
                    if matches!(value, Value::Reference { .. }) {
                        values.push(self.read_reference(&value, path, &frames, span)?);
                    } else {
                        let mut owner = Some(value);
                        let field = Value::read_place(&mut owner, path, field_ty.copyable(), span)?;
                        if let Some(value) = owner {
                            temporaries.push(Task::DropValue {
                                value,
                                ty: owner_ty.clone(),
                                span,
                            });
                        }
                        values.push(field);
                    }
                }
                Task::Replace(span) => {
                    let replacement = values.pop().unwrap();
                    let reference = values.pop().unwrap();
                    let Value::Reference {
                        mutable: true,
                        frame,
                        local,
                        path,
                    } = reference
                    else {
                        return Err(Diagnostic::runtime(
                            "E4003",
                            span,
                            "replace requires exclusive storage",
                        ));
                    };
                    let slot = self
                        .reference_mut(&mut frames, frame, local, &path, true)
                        .ok_or_else(|| {
                            Diagnostic::runtime("E4003", span, "replace target is uninitialized")
                        })?;
                    values.push(std::mem::replace(slot, replacement));
                }
                Task::Deref(span) => {
                    let value = values.pop().unwrap();
                    values.push(self.read_reference(&value, &[], &frames, span)?);
                }
                Task::Unary(op, span) => {
                    let value = match (op, values.pop().unwrap()) {
                        (UnaryOp::Not, Value::Boolean(value)) => Value::Boolean(!value),
                        (UnaryOp::Neg, Value::Integer(value, kind)) => {
                            if !kind.contains(-value) {
                                return Err(crate::scalar::trap(span));
                            }
                            Value::Integer(-value, kind)
                        }
                        (UnaryOp::Cast(kind), Value::Integer(value, _)) => {
                            if !kind.contains(value) {
                                return Err(crate::scalar::trap(span));
                            }
                            Value::Integer(value, kind)
                        }
                        _ => unreachable!(),
                    };
                    values.push(value);
                }
                Task::BinaryLeft(op, right, span) => {
                    let left = values.pop().unwrap();
                    if matches!(
                        (&left, op),
                        (Value::Boolean(false), BinaryOp::And)
                            | (Value::Boolean(true), BinaryOp::Or)
                    ) {
                        values.push(left);
                    } else {
                        tasks.push(Task::BinaryRight(op, left, span));
                        tasks.push(Task::Eval(right));
                    }
                }
                Task::BinaryRight(op, left, span) => {
                    let right = values.pop().unwrap();
                    values.push(scalar_result(op, left, right, span)?);
                }
                Task::Stmt(stmt) => {
                    self.tick(stmt.span)?;
                    let base = temporaries.len();
                    match &stmt.kind {
                        StmtKind::AssignName { .. } | StmtKind::AssignPlace { .. } => {
                            unreachable!()
                        }
                        StmtKind::Store { value, .. } => {
                            tasks.push(Task::Store(stmt));
                            tasks.push(Task::EndExpression(base));
                            tasks.push(Task::Eval(value));
                        }
                        StmtKind::Assign { local, value } => {
                            tasks.push(Task::Assign(*local, stmt.span));
                            tasks.push(Task::EndExpression(base));
                            tasks.push(Task::Eval(value));
                        }
                        StmtKind::If {
                            condition,
                            then_body,
                            else_body,
                        } => {
                            tasks.push(Task::If(then_body, else_body));
                            tasks.push(Task::EndExpression(base));
                            tasks.push(Task::Eval(condition));
                        }
                        StmtKind::While { condition, body } => {
                            tasks.push(Task::While(condition, body))
                        }
                        StmtKind::WhileLet { value, arm } => {
                            tasks.push(Task::WhileLet(value, arm, stmt.span))
                        }
                        StmtKind::Let {
                            name, local, value, ..
                        } => {
                            tasks.push(Task::EndExpression(base));
                            tasks.push(Task::Bind {
                                local: *local,
                                discard: name == "_",
                                ty: value.checked_ty.as_ref().unwrap(),
                                span: stmt.span,
                            });
                            tasks.push(Task::Eval(value));
                        }
                        StmtKind::Eval(value) => {
                            tasks.push(Task::EndExpression(base));
                            tasks.push(Task::Drop(value.checked_ty.as_ref().unwrap(), stmt.span));
                            tasks.push(Task::Eval(value));
                        }
                        StmtKind::Return(value) => {
                            tasks.push(Task::Return);
                            tasks.push(Task::EndExpression(base));
                            tasks.push(Task::Eval(value));
                        }
                        StmtKind::Block(body) => tasks.push(Task::Block(body)),
                        // The slot stays empty until an arm stores the result.
                        StmtKind::Declare { .. } => {}
                        StmtKind::Match { value, arms, .. } => {
                            tasks.push(Task::Match(
                                arms,
                                value.checked_ty.as_ref().unwrap(),
                                base,
                                stmt.span,
                            ));
                            tasks.push(Task::Eval(value));
                        }
                    }
                }
                Task::Block(body) => {
                    tasks.push(Task::ScopeEnd(body));
                    tasks.extend(body.iter().rev().map(Task::Stmt));
                }
                Task::ScopeEnd(body) => {
                    let frame = frames.last_mut().unwrap();
                    let types = &self.checked.cleanup_locals[frame.function];
                    for statement in body {
                        match &statement.kind {
                            StmtKind::Let { name, local, .. } if name != "_" => {
                                drop_slot(frame, types, &mut tasks, *local, statement.span);
                            }
                            StmtKind::Declare { local, .. } => {
                                drop_slot(frame, types, &mut tasks, *local, statement.span);
                            }
                            _ => {}
                        }
                    }
                }
                Task::EndExpression(base) => tasks.extend(temporaries.drain(base..)),
                Task::Bind {
                    local,
                    discard,
                    ty,
                    span,
                } => {
                    let value = values.pop().unwrap();
                    if discard {
                        tasks.push(Task::DropValue {
                            value,
                            ty: ty.clone(),
                            span,
                        });
                    } else {
                        frames.last_mut().unwrap().slots[local] = Some(value);
                    }
                }
                Task::Drop(ty, span) => tasks.push(Task::DropValue {
                    value: values.pop().unwrap(),
                    ty: ty.clone(),
                    span,
                }),
                Task::Vector(op, item, span) => {
                    let result = self.vector_operation(op, item, span, &frames, &mut values)?;
                    values.push(result);
                }
                Task::Alloc(op, span) => {
                    let result = self.alloc_operation(op, span, &frames, &mut values)?;
                    values.push(result);
                }
                Task::VectorRelease(allocation) => self.release_allocation(allocation),
                Task::HeapInit(item, span) => {
                    let payload = values.pop().unwrap();
                    let Some(Value::HeapSlot(id)) = values.pop() else {
                        return Err(Diagnostic::runtime(
                            "E4003",
                            span,
                            "expected an empty heap slot",
                        ));
                    };
                    self.initialize_heap(id, item, payload, span, &frames)?;
                    values.push(Value::HeapOwned(id));
                }
                Task::HeapTake(item, span) => {
                    let Some(Value::HeapOwned(id)) = values.pop() else {
                        return Err(Diagnostic::runtime(
                            "E4003",
                            span,
                            "expected an initialized heap owner",
                        ));
                    };
                    let payload = self.take_heap_payload(id, item, span)?;
                    self.release_heap(id, item, span)?;
                    values.push(payload);
                }
                Task::HeapBorrow { mutable, span } => {
                    let mut reference = values.pop().unwrap();
                    let Value::Reference {
                        mutable: parent,
                        path,
                        ..
                    } = &mut reference
                    else {
                        return Err(Diagnostic::runtime(
                            "E4003",
                            span,
                            "heap borrow requires an owner reference",
                        ));
                    };
                    if mutable && !*parent {
                        return Err(Diagnostic::runtime(
                            "E4003",
                            span,
                            "exclusive heap borrow requires exclusive access",
                        ));
                    }
                    *parent = mutable;
                    path.push(Step::HeapPayload);
                    if self.reference(&reference, &frames).is_none() {
                        return Err(Diagnostic::runtime(
                            "E4003",
                            span,
                            "heap payload is unavailable",
                        ));
                    }
                    values.push(reference);
                }
                Task::HeapRelease { id, item, span } => self.release_heap(id, &item, span)?,
                Task::DropValue { value, ty, span } => match (&ty, value) {
                    (Ty::Vector(item, _), Value::Vector(id)) => {
                        let vector = self
                            .vectors
                            .remove(&id)
                            .filter(|v| v.item.same_shape(item))
                            .ok_or_else(|| {
                                Diagnostic::runtime("E4003", span, "invalid vector release")
                            })?;
                        tasks.push(Task::VectorRelease(vector.allocation));
                        for value in vector.elements {
                            tasks.push(Task::DropValue {
                                value,
                                ty: (**item).clone(),
                                span,
                            });
                        }
                    }
                    (Ty::Owned(item), Value::HeapOwned(id)) => {
                        if !item.droppable() {
                            return Err(Diagnostic::runtime(
                                "E4003",
                                span,
                                "heap payload is not droppable",
                            ));
                        }
                        let payload = self.take_heap_payload(id, item, span)?;
                        tasks.push(Task::HeapRelease {
                            id,
                            item: (**item).clone(),
                            span,
                        });
                        tasks.push(Task::DropValue {
                            value: payload,
                            ty: (**item).clone(),
                            span,
                        });
                    }
                    (Ty::HeapSlot(item), Value::HeapSlot(id)) => {
                        self.release_heap(id, item, span)?
                    }
                    (Ty::Arena(_), Value::Arena(id)) => self.release_arena(id, span)?,
                    (Ty::Record(record), Value::Union { active, member }) if record.is_union => {
                        if let Some(value) = *member {
                            tasks.push(Task::DropValue {
                                value,
                                ty: record.fields[active].ty.clone(),
                                span,
                            });
                        }
                    }
                    (Ty::Record(record), value @ Value::Record(_)) => {
                        if let Some(drop) = &record.destructor {
                            let function = self
                                .checked
                                .destructors
                                .get(&record.id)
                                .copied()
                                .filter(|_| drop.enabled)
                                .ok_or_else(|| {
                                    Diagnostic::runtime(
                                        "E4003",
                                        span,
                                        "cleanup has no enabled destructor instance",
                                    )
                                })?;
                            if cleanup_depth == crate::destruction::CLEANUP_DEPTH_LIMIT {
                                return Err(Diagnostic::runtime(
                                    "E4005",
                                    span,
                                    "destructor depth limit exceeded",
                                ));
                            }
                            cleanup_depth += 1;
                            let owner = next_frame;
                            next_frame = next_frame.checked_add(1).ok_or_else(|| {
                                Diagnostic::runtime(
                                    "E4005",
                                    span,
                                    "reference frame identity limit exceeded",
                                )
                            })?;
                            // The scratch frame owns the dying value until the
                            // exclusive receiver has returned. Its fields may
                            // have changed and are read back for member cleanup.
                            frames.push(Frame {
                                id: owner,
                                function,
                                slots: vec![Some(value)],
                                value_base: values.len(),
                                task_base: tasks.len(),
                                audit: CallAudit::default(),
                                span,
                            });
                            tasks.push(Task::AfterDestructor(ty, span));
                            values.push(Value::Reference {
                                mutable: true,
                                frame: owner,
                                local: 0,
                                path: Vec::new(),
                            });
                            tasks.push(Task::Invoke(function, span));
                        } else {
                            drop_members(value, &ty, &mut tasks, span);
                        }
                    }
                    (Ty::Option(inner, _), Value::Some(payload)) => tasks.push(Task::DropValue {
                        value: *payload,
                        ty: *inner.clone(),
                        span,
                    }),
                    (_, value) => self.discard(value, span)?,
                },
                Task::AfterDestructor(ty, span) => {
                    cleanup_depth -= 1;
                    let result = values.pop().unwrap();
                    debug_assert_eq!(result, Value::Unit);
                    let mut owner = frames.pop().unwrap();
                    let value = owner.slots[0].take().expect("destructor receiver retained");
                    drop_members(value, &ty, &mut tasks, span);
                }
                Task::Match(arms, ty, base, span) => {
                    let mut value = values.pop().unwrap();
                    if let Some(crate::tagged::MatchOperand::Borrowed { record, exclusive }) =
                        crate::tagged::MatchOperand::of(ty)
                    {
                        if exclusive && !matches!(&value, Value::Reference { mutable: true, .. }) {
                            return Err(Diagnostic::runtime(
                                "E4003",
                                span,
                                "exclusive borrowed match needs an exclusive reference",
                            ));
                        }
                        let rule = record.invariant.as_ref().expect("checked tagged match");
                        let object = self.reference(&value, &frames).ok_or_else(|| {
                            Diagnostic::runtime(
                                "E4003",
                                span,
                                "borrowed match through an invalid reference",
                            )
                        })?;
                        let member = active_case(object, rule).ok_or_else(|| {
                            Diagnostic::runtime(
                                "E4003",
                                span,
                                "invalid tag or active member in match",
                            )
                        })?;
                        let arm = arms
                            .iter()
                            .find(|arm| arm.members.contains(&member))
                            .ok_or_else(|| {
                                Diagnostic::runtime(
                                    "E4003",
                                    span,
                                    "reached a statically impossible match arm",
                                )
                            })?;
                        let local = arm.pattern.local();
                        if let Some(local) = local {
                            let Value::Reference { path, .. } = &mut value else {
                                unreachable!("borrowed match operand")
                            };
                            path.extend([Step::Field(rule.payload), Step::Field(member)]);
                            frames.last_mut().unwrap().slots[local] = Some(value);
                        }
                        tasks.push(Task::ArmEnd(local, arm.span));
                        tasks.push(Task::Block(&arm.body));
                        tasks.extend(temporaries.drain(base..));
                        continue;
                    }
                    if let Ty::Record(record) = ty {
                        let rule = record.invariant.as_ref().expect("checked tagged match");
                        let member = active_case(&value, rule).ok_or_else(|| {
                            Diagnostic::runtime(
                                "E4003",
                                span,
                                "invalid tag or active member in match",
                            )
                        })?;
                        let arm = arms
                            .iter()
                            .find(|arm| arm.members.contains(&member))
                            .ok_or_else(|| {
                                Diagnostic::runtime(
                                    "E4003",
                                    span,
                                    "reached a statically impossible match arm",
                                )
                            })?;
                        let local = arm.pattern.local();
                        if let Some(local) = local {
                            let payload = value
                                .member_slot(rule.payload)
                                .unwrap()
                                .as_mut()
                                .unwrap()
                                .member_slot(member)
                                .unwrap()
                                .take()
                                .unwrap();
                            frames.last_mut().unwrap().slots[local] = Some(payload);
                        }
                        tasks.push(Task::ArmEnd(local, arm.span));
                        tasks.push(Task::Block(&arm.body));
                        tasks.extend(temporaries.drain(base..));
                        tasks.push(Task::DropValue {
                            value,
                            ty: ty.clone(),
                            span: arm.span,
                        });
                        continue;
                    }
                    let Ty::Option(inner, _) = ty else {
                        unreachable!("checked match")
                    };
                    let some = matches!(value, Value::Some(_));
                    let arm = arms
                        .iter()
                        .find(|arm| arm.pattern.matches_option(some))
                        .ok_or_else(|| {
                            Diagnostic::runtime("E4003", span, "non-exhaustive checked match")
                        })?;
                    if !arm.reachable {
                        return Err(Diagnostic::runtime(
                            "E4003",
                            arm.span,
                            "reached a statically impossible match arm",
                        ));
                    }
                    let mut bound = None;
                    let mut unbound = None;
                    if let Value::Some(payload) = value {
                        if let Some(local) = arm.pattern.local() {
                            frames.last_mut().unwrap().slots[local] = Some(*payload);
                            bound = Some(local);
                        } else {
                            unbound = Some(*payload);
                        }
                    }
                    tasks.push(Task::ArmEnd(bound, arm.span));
                    tasks.push(Task::Block(&arm.body));
                    tasks.extend(temporaries.drain(base..));
                    if let Some(value) = unbound {
                        tasks.push(Task::DropValue {
                            value,
                            ty: *inner.clone(),
                            span: arm.span,
                        });
                    }
                }
                Task::ArmEnd(local, span) => {
                    if let Some(local) = local {
                        let frame = frames.last_mut().unwrap();
                        let types = &self.checked.cleanup_locals[frame.function];
                        drop_slot(frame, types, &mut tasks, local, span);
                    }
                }
                Task::Invoke(function, span) => {
                    self.tick(span)?;
                    let signature = &program.functions[function];
                    if signature.body.is_some()
                        && call_depth == crate::destruction::CALL_DEPTH_LIMIT
                    {
                        return Err(Diagnostic::runtime(
                            "E4005",
                            span,
                            "source call depth limit exceeded",
                        ));
                    }

                    let base = values
                        .len()
                        .checked_sub(signature.params.len())
                        .ok_or_else(|| {
                            Diagnostic::runtime("E4003", span, "runtime argument count mismatch")
                        })?;
                    let mut args = values.split_off(base);
                    if !args
                        .iter()
                        .zip(&signature.params)
                        .all(|(v, p)| self.fits(v, &p.ty, &frames))
                    {
                        return Err(Diagnostic::runtime(
                            "E4003",
                            span,
                            "runtime argument does not match the checked signature",
                        ));
                    }
                    for (arg, param) in args.iter_mut().zip(&signature.params) {
                        if matches!(param.ty, Ty::SharedRef(_)) {
                            if let Value::Reference { mutable, .. } = arg {
                                *mutable = false;
                            }
                        }
                    }
                    let mut audit = CallAudit::default();
                    for param in &signature.storage_params {
                        let reference = args[*param].clone();
                        let Ty::MutRef(inner) = &signature.params[*param].ty else {
                            unreachable!()
                        };
                        if !self
                            .reference(&reference, &frames)
                            .is_some_and(|value| self.fits(value, inner, &frames))
                        {
                            return Err(Diagnostic::runtime(
                                "E4003",
                                span,
                                "storage transfer requires the complete input type",
                            ));
                        }
                        audit.storage.insert(*param, reference);
                    }
                    for leaf in &signature.contract {
                        let input = if leaf.borrowed {
                            self.reference(&args[leaf.param], &frames)
                        } else {
                            Some(&args[leaf.param])
                        };
                        if let Some(id) =
                            input.and_then(|value| self.owned_resource(value, &leaf.path))
                        {
                            if let Some(output) = &leaf.output {
                                audit.preserved.push((id, output.clone()));
                            }
                            if !leaf.consumed.is_empty() {
                                audit.required.push((id, leaf.consumed.clone()));
                            }
                        }
                    }
                    audit.return_reference =
                        signature.borrow_contract.as_ref().and_then(|source| {
                            let crate::borrow::ReturnSource::Param { param, path } = source else {
                                return None;
                            };
                            if matches!(signature.result, Ty::Slice(_)) {
                                return None;
                            }
                            let mut reference = args[*param].clone();
                            if matches!(reference, Value::StaticByte(_)) {
                                debug_assert!(path.is_empty());
                                return Some(reference);
                            }
                            let Value::Reference {
                                path: ref_path,
                                mutable,
                                ..
                            } = &mut reference
                            else {
                                unreachable!()
                            };
                            ref_path.extend_from_slice(path);
                            *mutable = matches!(signature.result, Ty::MutRef(_));
                            Some(reference)
                        });
                    for leaf in &signature.borrow_leaves {
                        let mut leaf_ty = &signature.result;
                        for index in &leaf.output {
                            let Ty::Record(record) = leaf_ty else {
                                unreachable!()
                            };
                            leaf_ty = &record.fields[*index].ty;
                        }
                        // Slice leaves keep their element range unaudited,
                        // like direct slice results.
                        if !matches!(leaf_ty, Ty::SharedRef(_) | Ty::MutRef(_)) {
                            continue;
                        }
                        let mut reference = args[leaf.param].clone();
                        if let Value::Reference { path, .. } = &mut reference {
                            path.extend_from_slice(&leaf.path);
                        } else {
                            debug_assert!(leaf.path.is_empty(), "static byte source");
                        }
                        audit.return_leaves.push((leaf.output.clone(), reference));
                    }
                    if let Some(body) = &signature.body {
                        call_depth += 1;
                        let mut slots = vec![None; signature.locals.len()];
                        for (param, value) in signature.params.iter().zip(args) {
                            slots[param.local] = Some(value);
                        }
                        frames.push(Frame {
                            id: next_frame,
                            function,
                            slots,
                            value_base: base,
                            task_base: tasks.len(),
                            audit,
                            span,
                        });
                        next_frame = next_frame.checked_add(1).ok_or_else(|| {
                            Diagnostic::runtime(
                                "E4005",
                                span,
                                "reference frame identity limit exceeded",
                            )
                        })?;
                        tasks.push(Task::MissingReturn(span));
                        tasks.push(Task::Block(body));
                    } else {
                        let result = self.host(function, args, span)?;
                        self.check_result(function, &audit, &result, span, &frames)?;
                        values.push(result);
                    }
                }
                Task::Return => {
                    let result = values.pop().unwrap();
                    let frame = frames.last_mut().unwrap();
                    tasks.truncate(frame.task_base);
                    values.truncate(frame.value_base);
                    tasks.push(Task::FinishReturn(result));
                    let types = &self.checked.cleanup_locals[frame.function];
                    for local in 0..frame.slots.len() {
                        drop_slot(frame, types, &mut tasks, local, frame.span);
                    }
                }
                Task::FinishReturn(mut result) => {
                    call_depth -= 1;
                    let frame = frames.pop().unwrap();
                    if matches!(program.functions[frame.function].result, Ty::SharedRef(_)) {
                        if let Value::Reference { mutable, .. } = &mut result {
                            *mutable = false;
                        }
                    }
                    if frame
                        .audit
                        .return_reference
                        .as_ref()
                        .is_some_and(|expected| expected != &result)
                    {
                        return Err(Diagnostic::runtime(
                            "E4003",
                            frame.span,
                            "returned reference does not match the public source path",
                        ));
                    }
                    for (output, expected) in &frame.audit.return_leaves {
                        let mut leaf = Some(&result);
                        for index in output {
                            leaf = match leaf {
                                Some(Value::Record(fields)) => {
                                    fields.get(*index).and_then(|(_, v)| v.as_ref())
                                }
                                _ => None,
                            };
                        }
                        let matches = match (leaf, expected) {
                            (
                                Some(Value::Reference {
                                    frame, local, path, ..
                                }),
                                Value::Reference {
                                    frame: f,
                                    local: l,
                                    path: p,
                                    ..
                                },
                            ) => (frame, local, path) == (f, l, p),
                            (Some(actual), expected) => actual == expected,
                            (None, _) => false,
                        };
                        if !matches {
                            return Err(Diagnostic::runtime(
                                "E4003",
                                frame.span,
                                "returned reference leaf does not match the public source path",
                            ));
                        }
                    }
                    self.check_result(frame.function, &frame.audit, &result, frame.span, &frames)?;
                    values.push(result);
                }
                Task::MissingReturn(span) => {
                    return Err(Diagnostic::runtime(
                        "E4003",
                        span,
                        "checked function did not return",
                    ))
                }
                Task::Assign(local, span) => {
                    tasks.push(Task::Install(local, values.pop().unwrap()));
                    let frame = frames.last_mut().unwrap();
                    let types = &self.checked.cleanup_locals[frame.function];
                    drop_slot(frame, types, &mut tasks, local, span);
                }
                Task::Install(local, value) => {
                    frames.last_mut().unwrap().slots[local] = Some(value)
                }
                Task::Store(stmt) => {
                    let StmtKind::Store {
                        local,
                        path,
                        indirect,
                        base_spans,
                        union_member,
                        value: stored,
                    } = &stmt.kind
                    else {
                        unreachable!()
                    };
                    for span in base_spans {
                        self.tick(*span)?;
                    }
                    let (owner, slot, mut selected_path) = if *indirect {
                        let Some(Value::Reference {
                            frame,
                            local: slot,
                            path,
                            mutable: true,
                        }) = &frames.last().unwrap().slots[*local]
                        else {
                            return Err(Diagnostic::runtime(
                                "E4003",
                                stmt.span,
                                "write requires an exclusive reference",
                            ));
                        };
                        (*frame, *slot, path.clone())
                    } else {
                        (frames.last().unwrap().id, *local, Vec::new())
                    };
                    let value = values.pop().unwrap();
                    if *union_member {
                        let (active, prefix) = path.split_last().unwrap();
                        selected_path.extend(prefix.iter().copied().map(Step::Field));
                        let selected = self
                            .reference_mut(&mut frames, owner, slot, &selected_path, false)
                            .ok_or_else(|| {
                                Diagnostic::runtime("E4003", stmt.span, "invalid union storage")
                            })?;
                        let old = std::mem::replace(
                            selected,
                            Value::Union {
                                active: *active,
                                member: Box::new(Some(value)),
                            },
                        );
                        self.discard(old, stmt.span)?;
                        continue;
                    }
                    let checked = stored.checked_ty.as_ref().expect("checked store value");
                    if !checked.copyable() {
                        // Ordinary non-Copy field assignment (§2.3.1): the
                        // field may have been moved out; a present old value
                        // is cleaned up with its destructors.
                        let (field, parent) = path.split_last().unwrap();
                        selected_path.extend(parent.iter().copied().map(Step::Field));
                        let parent = self
                            .reference_mut(&mut frames, owner, slot, &selected_path, false)
                            .and_then(|parent| parent.member_slot(*field))
                            .ok_or_else(|| {
                                Diagnostic::runtime(
                                    "E4003",
                                    stmt.span,
                                    "write through an invalid reference",
                                )
                            })?;
                        if let Some(old) = parent.replace(value) {
                            tasks.push(Task::DropValue {
                                value: old,
                                ty: checked.widened(),
                                span: stmt.span,
                            });
                        }
                        continue;
                    }
                    selected_path.extend(path.iter().copied().map(Step::Field));
                    let selected = self
                        .reference_mut(&mut frames, owner, slot, &selected_path, true)
                        .ok_or_else(|| {
                            Diagnostic::runtime(
                                "E4003",
                                stmt.span,
                                "write through an invalid reference",
                            )
                        })?;
                    if !selected.copyable() {
                        return Err(Diagnostic::runtime(
                            "E4003",
                            stmt.span,
                            "replacement of a non-Copy borrowed value",
                        ));
                    }
                    let old = std::mem::replace(selected, value);
                    self.discard(old, stmt.span)?;
                }
                Task::If(then_body, else_body) => {
                    let Value::Boolean(truth) = values.pop().unwrap() else {
                        unreachable!()
                    };
                    tasks.push(Task::Block(if truth { then_body } else { else_body }));
                }
                Task::While(condition, body) => {
                    tasks.push(Task::WhileTest(condition, body));
                    tasks.push(Task::EndExpression(temporaries.len()));
                    tasks.push(Task::Eval(condition));
                }
                Task::WhileLet(value, arm, span) => {
                    tasks.push(Task::WhileLetTest(value, arm, temporaries.len(), span));
                    tasks.push(Task::Eval(value));
                }
                Task::WhileLetTest(scrutinee, arm, base, span) => match values.pop().unwrap() {
                    Value::Some(payload) => {
                        tasks.push(Task::WhileLet(scrutinee, arm, span));
                        let local = arm.pattern.local();
                        let mut unbound = None;
                        match local {
                            Some(local) => frames.last_mut().unwrap().slots[local] = Some(*payload),
                            None => unbound = Some(*payload),
                        }
                        tasks.push(Task::ArmEnd(local, arm.span));
                        tasks.push(Task::Block(&arm.body));
                        tasks.extend(temporaries.drain(base..));
                        if let Some(value) = unbound {
                            let Some(Ty::Option(inner, _)) = &scrutinee.checked_ty else {
                                unreachable!("checked while let")
                            };
                            tasks.push(Task::DropValue {
                                value,
                                ty: *inner.clone(),
                                span: arm.span,
                            });
                        }
                    }
                    Value::None => tasks.extend(temporaries.drain(base..)),
                    _ => {
                        return Err(Diagnostic::runtime(
                            "E4003",
                            span,
                            "while let expects an Option",
                        ))
                    }
                },
                Task::WhileTest(condition, body) => {
                    let Value::Boolean(truth) = values.pop().unwrap() else {
                        unreachable!()
                    };
                    if truth {
                        tasks.push(Task::While(condition, body));
                        tasks.push(Task::Block(body));
                    }
                }
            }
        }
        if values.len() != 1 || !frames.is_empty() {
            return Err(Diagnostic::runtime(
                "E4003",
                span,
                "unbalanced execution stack",
            ));
        }
        Ok(values.pop().unwrap())
    }
}

/// Host bindings name an extern by its source spelling. In a project, a
/// root-package extern is named `module::function`, without the internal
/// package marker that source code can never spell.
pub(crate) fn resolve_bindings(
    program: &Program,
    bindings: &BTreeMap<String, HostOp>,
) -> Result<BTreeMap<String, HostOp>, Diagnostic> {
    let project = program.functions.iter().any(|f| f.name.starts_with("$p"));
    let mut resolved = BTreeMap::new();
    for (name, op) in bindings {
        if name.contains('$') {
            return Err(Diagnostic::runtime(
                "E4001",
                Span::default(),
                format!("binding '{name}' must use the source spelling of an extern"),
            ));
        }
        let internal = if project {
            format!("$p0::{name}")
        } else {
            name.clone()
        };
        if resolved.insert(internal, *op).is_some() {
            return Err(Diagnostic::runtime(
                "E4001",
                Span::default(),
                format!("duplicate host binding for '{name}'"),
            ));
        }
    }
    Ok(resolved)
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
                format!(
                    "binding '{}' is not an extern declaration",
                    crate::c11::display_name(name)
                ),
            ));
        }
    }
    for function in program.functions.iter().filter(|f| f.body.is_none()) {
        if function.name.starts_with("$p") && !function.name.starts_with("$p0::") {
            return Err(Diagnostic::unsupported(
                function.span,
                "externs of dependency packages cannot be bound yet",
            ));
        }
        let op = bindings.get(&function.name).ok_or_else(|| {
            Diagnostic::runtime(
                "E4001",
                function.span,
                format!(
                    "extern '{}' needs an explicit host binding",
                    crate::c11::display_name(&function.name)
                ),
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
                    && matches!(&function.params[0].ty, Ty::Resource(_, caps) if !caps.is_empty())
                    && function.contract.len() == 1
                    && function.contract[0].path.is_empty()
                    && !function.contract[0].consumed.is_empty()
                    && ((function.result == Ty::Unit && function.contract[0].output.is_none())
                        || function.result == function.contract[0].remaining_ty())
            }
            HostOp::Unit => function.params.is_empty() && function.result == Ty::Unit,
            HostOp::Observe => {
                function.params.len() == 1
                    && function.params[0].ty == Ty::Int(IntTy::Usize)
                    && function.result == Ty::Unit
            }
        };
        if !valid {
            return Err(Diagnostic::runtime(
                "E4001",
                function.span,
                format!(
                    "host binding {op:?} does not match extern '{}' signature",
                    crate::c11::display_name(&function.name)
                ),
            ));
        }
    }
    Ok(())
}

/// An entry result crosses an observation-only boundary and is rendered
/// without source-level access privileges or an active-member contract.
pub(crate) fn check_entry_result(ty: &Ty, span: Span) -> Result<(), Diagnostic> {
    // Even an `@static` view has no JSON form; the entry boundary rejects it
    // on both backends before execution instead of reaching the printers.
    if ty.contains_reference() {
        return Err(Diagnostic::runtime(
            "E4001",
            span,
            "entry result cannot display a borrowed reference",
        ));
    }
    if crate::records::contains_untagged_union(ty) {
        return Err(Diagnostic::runtime(
            "E4001",
            span,
            "entry result cannot display an untagged union without an active-member contract",
        ));
    }
    if crate::heap::owns_heap(ty) {
        return Err(Diagnostic::runtime(
            "E4001",
            span,
            "entry result cannot transfer a private heap owner",
        ));
    }
    if crate::visibility::has_private_field(ty) {
        return Err(Diagnostic::runtime(
            "E4001",
            span,
            "entry result cannot display a private field",
        ));
    }
    Ok(())
}

impl CheckedProgram {
    pub fn run(&self, entry: &str, config: Config) -> Result<Outcome, Diagnostic> {
        self.run_with_events(entry, config, HeapOptions::default(), &mut Vec::new())
    }

    /// Run with an explicit test observer that retains events even on Trap.
    pub fn run_with_observations(
        &self,
        entry: &str,
        config: Config,
        observations: &mut Vec<usize>,
    ) -> Result<Outcome, Diagnostic> {
        let mut events = Vec::new();
        let outcome = self.run_with_events(entry, config, HeapOptions::default(), &mut events);
        observations.extend(events.into_iter().filter_map(|event| match event {
            RuntimeEvent::Observed(tag) => Some(tag),
            _ => None,
        }));
        outcome
    }

    /// Retain explicit observer and heap events even when execution traps.
    pub fn run_with_events(
        &self,
        entry: &str,
        config: Config,
        heap: HeapOptions,
        events: &mut Vec<RuntimeEvent>,
    ) -> Result<Outcome, Diagnostic> {
        self.run_with_io(entry, config, heap, IoOptions::default(), events)
    }

    /// Expose explicitly configured file endpoints to byte I/O operations.
    pub fn run_with_io(
        &self,
        entry: &str,
        config: Config,
        heap: HeapOptions,
        io: IoOptions,
        events: &mut Vec<RuntimeEvent>,
    ) -> Result<Outcome, Diagnostic> {
        let mut config = config;
        config.bindings = resolve_bindings(&self.program, &config.bindings)?;
        validate_bindings(&self.program, &config.bindings)?;
        let id = self.entry_index(entry).ok_or_else(|| {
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
        let header = &self.program.functions[id];
        check_entry_result(&header.result, header.span)?;
        let mut vm = Vm {
            exit_status: 0,
            checked: self,
            config,
            events,
            heap,
            io,
            heap_slots: BTreeMap::new(),
            vectors: BTreeMap::new(),
            blocks: BTreeMap::new(),
            arenas: BTreeMap::new(),
            next_heap_id: 0,
            issued: Vec::new(),
            active: Vec::new(),
            cap_consumed: BTreeSet::new(),
            cap_consumption_order: Vec::new(),
            consumed: BTreeSet::new(),
            consumption_order: Vec::new(),
            choices_used: 0,
        };
        let value = vm.execute(id, self.program.functions[id].span)?;
        if !vm.heap_slots.is_empty() || !vm.vectors.is_empty() || !vm.arenas.is_empty() {
            return Err(Diagnostic::runtime(
                "E4003",
                Span::default(),
                "normal exit retains private heap storage",
            ));
        }

        let mut held = Vec::new();
        vm.resources(&value, &mut held);
        for resource in &vm.issued {
            for cap in &resource.capabilities {
                let owners = if vm.active[resource.id].contains(cap) {
                    held.iter().filter(|id| **id == resource.id).count()
                } else {
                    0
                };
                let count =
                    owners + usize::from(vm.cap_consumed.contains(&(resource.id, cap.clone())));
                if count != 1 {
                    return Err(Diagnostic::runtime(
                        "E4003",
                        Span::default(),
                        format!(
                            "capability {cap} on resource {} has {count} owners/consumptions",
                            resource.id
                        ),
                    ));
                }
            }
        }
        Ok(Outcome {
            exit_status: vm.exit_status,
            value,
            issued: vm.issued,
            consumed: vm.consumption_order,
            capabilities_consumed: vm.cap_consumption_order,
            choices_used: vm.choices_used,
        })
    }
}
