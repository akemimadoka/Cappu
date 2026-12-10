//! Intern native storage types separately from source aliases and ghost fields.
use crate::{c11::quoted, scalar::IntTy, syntax::*};
use std::{collections::BTreeMap, fmt::Write, sync::Arc};

#[derive(Clone, Debug, PartialEq, Eq)]
struct CField {
    name: String,
    ty: String,
    stored: bool,
}

#[derive(Clone, Debug, PartialEq, Eq)]
enum Repr {
    Bool,
    Int(IntTy),
    Ticket(String),
    HeapOwner,
    Vector,
    Block,
    Arena,
    ArenaHandle,
    ArenaVector,
    SharedRef(String),
    MutRef(String),
    Slice(String),
    Option { inner: String, stored: bool },
    Record(Vec<CField>),
    Union(Vec<CField>),
}
impl Repr {
    fn stored(&self) -> bool {
        !matches!(self, Self::Record(fields) | Self::Union(fields) if fields.iter().all(|field| !field.stored))
    }
}

#[derive(Default)]
pub(crate) struct Types {
    reprs: Vec<Repr>,
    records: BTreeMap<usize, String>,
    layouts: BTreeMap<usize, (String, Arc<RecordTy>)>,
}
impl Types {
    pub fn name(&mut self, ty: &Ty) -> String {
        let repr = match ty {
            Ty::Apply(_, _) | Ty::BrandArg(_) => unreachable!("unexpanded type application"),
            Ty::Unit | Ty::GlobalAlloc => return "void".into(),
            Ty::Bool => Repr::Bool,
            Ty::Int(kind) => Repr::Int(*kind),
            Ty::Resource(name, _) => Repr::Ticket(name.clone()),
            Ty::HeapSlot(_) | Ty::Owned(_) => Repr::HeapOwner,
            Ty::Vector(_, None) => Repr::Vector,
            Ty::Vector(_, Some(_)) => Repr::ArenaVector,
            Ty::ArenaHandle(_) => Repr::ArenaHandle,
            Ty::Block => Repr::Block,
            // Brands are static: every `Arena<@r>` shares one physical type.
            Ty::Arena(_) => Repr::Arena,
            Ty::SharedRef(inner) => Repr::SharedRef(self.name(inner)),
            Ty::MutRef(inner) => Repr::MutRef(self.name(inner)),
            Ty::Slice(inner) | Ty::SliceMut(inner) => Repr::Slice(self.name(inner)),
            Ty::Option(inner, _) => Repr::Option {
                inner: self.name(inner),
                stored: inner.has_storage(),
            },
            Ty::Record(record) => {
                if let Some(name) = self.records.get(&record.id) {
                    return name.clone();
                }
                let fields = record
                    .fields
                    .iter()
                    .map(|field| CField {
                        name: field.name.clone(),
                        ty: self.name(&field.ty),
                        stored: field.ty.has_storage(),
                    })
                    .collect();
                let repr = if record.is_union {
                    Repr::Union(fields)
                } else {
                    Repr::Record(fields)
                };
                let name = self.intern(repr);
                self.records.insert(record.id, name.clone());
                self.layouts
                    .insert(record.id, (name.clone(), record.clone()));
                return name;
            }
        };
        self.intern(repr)
    }
    fn intern(&mut self, repr: Repr) -> String {
        if let Some(id) = self.reprs.iter().position(|r| *r == repr) {
            return format!("cp_t{id}");
        }
        let id = self.reprs.len();
        self.reprs.push(repr);
        format!("cp_t{id}")
    }
    fn child(out: &mut String, show: bool, ty: &str, stored: bool, value: &str) {
        if ty == "void" {
            if show {
                out.push_str("fputs(\"null\", stdout);\n");
            }
        } else {
            let operation = if show { "show" } else { "hold" };
            let id = ty.trim_start_matches("cp_t");
            let argument = if stored {
                format!(", {value}")
            } else {
                String::new()
            };
            writeln!(out, "cp_{operation}_{id}(ctx{argument});").unwrap();
        }
    }
    pub fn declarations(&self) -> String {
        let mut out = String::new();
        for (id, repr) in self.reprs.iter().enumerate() {
            match repr {
                Repr::Bool => writeln!(out, "typedef _Bool cp_t{id};").unwrap(),
                Repr::Int(kind) => writeln!(out, "typedef {} cp_t{id};", match kind {
                    IntTy::I32 => "int32_t", IntTy::U8 => "uint8_t", IntTy::U32 => "uint32_t", IntTy::Usize => "size_t",
                }).unwrap(),
                Repr::Ticket(_) => writeln!(out, "typedef struct {{ size_t id; }} cp_t{id};").unwrap(),
                Repr::HeapOwner => {
                    writeln!(out, "typedef void *cp_t{id};").unwrap();
                    writeln!(out, "_Static_assert(sizeof(cp_t{id}) == {} && _Alignof(cp_t{id}) == {}, \"Cappu heap descriptor layout mismatch\");", size_of::<usize>(), align_of::<usize>()).unwrap();
                }
                Repr::Vector => {
                    writeln!(out, "typedef cp_vector cp_t{id};").unwrap();
                    writeln!(out, "_Static_assert(sizeof(cp_t{id}) == {} && _Alignof(cp_t{id}) == {}, \"Cappu vector layout mismatch\");", 3 * size_of::<usize>(), align_of::<usize>()).unwrap();
                }
                Repr::ArenaHandle => {
                    writeln!(out, "typedef cp_arena *cp_t{id};").unwrap();
                    writeln!(out, "_Static_assert(sizeof(cp_t{id}) == {} && _Alignof(cp_t{id}) == {}, \"Cappu arena handle layout mismatch\");", size_of::<usize>(), align_of::<usize>()).unwrap();
                }
                Repr::ArenaVector => {
                    writeln!(out, "typedef cp_arena_vector cp_t{id};").unwrap();
                    writeln!(out, "_Static_assert(sizeof(cp_t{id}) == {} && _Alignof(cp_t{id}) == {}, \"Cappu arena vector layout mismatch\");", 4 * size_of::<usize>(), align_of::<usize>()).unwrap();
                }
                Repr::Block => {
                    writeln!(out, "typedef cp_block cp_t{id};").unwrap();
                    writeln!(out, "_Static_assert(sizeof(cp_t{id}) == {} && _Alignof(cp_t{id}) == {}, \"Cappu block layout mismatch\");", 3 * size_of::<usize>(), align_of::<usize>()).unwrap();
                }
                Repr::Arena => {
                    writeln!(out, "typedef cp_arena cp_t{id};").unwrap();
                    writeln!(out, "_Static_assert(sizeof(cp_t{id}) == {} && _Alignof(cp_t{id}) == {}, \"Cappu arena layout mismatch\");", size_of::<usize>(), align_of::<usize>()).unwrap();
                }
                Repr::SharedRef(inner) | Repr::MutRef(inner) => {
                    let qualifier = if matches!(repr, Repr::SharedRef(_)) { "const " } else { "" };
                    writeln!(out, "typedef {qualifier}{inner} *cp_t{id};").unwrap();
                    writeln!(out, "_Static_assert(sizeof(cp_t{id}) == {}, \"Cappu reference size mismatch\");", size_of::<usize>()).unwrap();
                    writeln!(out, "_Static_assert(_Alignof(cp_t{id}) == {}, \"Cappu reference alignment mismatch\");", align_of::<usize>()).unwrap();
                }
                Repr::Slice(inner) => {
                    writeln!(out, "typedef struct {{ const {inner} *data; size_t len; }} cp_t{id};").unwrap();
                    writeln!(out, "_Static_assert(sizeof(cp_t{id}) == {} && _Alignof(cp_t{id}) == {}, \"Cappu slice layout mismatch\");", 2 * size_of::<usize>(), align_of::<usize>()).unwrap();
                }
                Repr::Option { stored: false, .. } => writeln!(out, "typedef struct {{ uint8_t tag; }} cp_t{id};").unwrap(),
                Repr::Option { inner, stored: true } =>
                    writeln!(out, "typedef struct {{ uint8_t tag; union {{ {inner} some; }} payload; }} cp_t{id};").unwrap(),
                Repr::Record(fields) | Repr::Union(fields) => {
                    if !repr.stored() { writeln!(out, "typedef void cp_t{id};").unwrap(); }
                    else {
                        let kind = if matches!(repr, Repr::Union(_)) { "union" } else { "struct" };
                        writeln!(out, "typedef {kind} {{").unwrap();
                        for (field, member) in fields.iter().enumerate().filter(|(_, member)| member.stored) {
                            writeln!(out, "{} f{field};", member.ty).unwrap();
                        }
                        writeln!(out, "}} cp_t{id};").unwrap();
                    }
                }
            }
        }
        for (name, record) in self
            .layouts
            .values()
            .filter(|(_, record)| record.layout.size != 0)
        {
            let kind = if record.is_union { "union" } else { "struct" };
            writeln!(
                out,
                "_Static_assert(sizeof({name}) == {}, \"Cappu {kind} size mismatch\");",
                record.layout.size
            )
            .unwrap();
            writeln!(
                out,
                "_Static_assert(_Alignof({name}) == {}, \"Cappu {kind} alignment mismatch\");",
                record.layout.align
            )
            .unwrap();
            for (index, _) in record
                .fields
                .iter()
                .enumerate()
                .filter(|(_, field)| field.ty.has_storage())
            {
                writeln!(out, "_Static_assert(offsetof({name}, f{index}) == {}, \"Cappu field offset mismatch\");", record.layout.offsets[index]).unwrap();
            }
        }
        for (id, repr) in self.reprs.iter().enumerate() {
            for show in [false, true] {
                let operation = if show { "show" } else { "hold" };
                let parameter = if repr.stored() {
                    format!(", cp_t{id} value")
                } else {
                    String::new()
                };
                writeln!(
                    out,
                    "void cp_{operation}_{id}(cp_context *ctx{parameter}) {{\n(void)ctx;"
                )
                .unwrap();
                match repr {
                    Repr::HeapOwner | Repr::Vector | Repr::Block | Repr::Arena | Repr::ArenaHandle | Repr::ArenaVector => out.push_str("(void)value;\ncp_fail(ctx, 1, 1, \"E4003\", \"private heap owners cannot escape the entry result\");\n"),
                    Repr::SharedRef(_) | Repr::MutRef(_) | Repr::Slice(_) => out.push_str("(void)value;\ncp_fail(ctx, 1, 1, \"E4003\", \"borrowed references cannot escape the entry result\");\n"),
                    Repr::Bool if show => {
                        out.push_str("fputs(value ? \"true\" : \"false\", stdout);\n")
                    }
                    Repr::Int(kind) if show => out.push_str(match kind {
                        IntTy::I32 => "printf(\"%\" PRId32, value);\n",
                        IntTy::U8 => "printf(\"%u\", (unsigned int)value);\n",
                        IntTy::U32 => "printf(\"%\" PRIu32, value);\n",
                        IntTy::Usize => "printf(\"%zu\", value);\n",
                    }),
                    Repr::Bool | Repr::Int(_) => out.push_str("(void)value;\n"),
                    Repr::Ticket(_) if show => {
                        out.push_str("printf(\"{\\\"resource\\\":%zu}\", value.id);\n")
                    }
                    Repr::Ticket(_) => out.push_str("cp_hold(ctx, value.id);\n"),
                    Repr::Option { inner, stored } => {
                        out.push_str("if (value.tag == 1) {\n");
                        if show {
                            out.push_str("fputs(\"{\\\"Some\\\":\", stdout);\n");
                        }
                        Self::child(&mut out, show, inner, *stored, "value.payload.some");
                        if show {
                            out.push_str("putchar('}');\n");
                        }
                        out.push_str("} else if (value.tag == 0) {\n");
                        if show {
                            out.push_str("fputs(\"{\\\"None\\\":true}\", stdout);\n");
                        }
                        out.push_str(
                            "} else cp_fail(ctx, 1, 1, \"E4003\", \"invalid Option tag\");\n",
                        );
                    }
                    Repr::Union(_) => {
                        if repr.stored() {
                            out.push_str("(void)value;\n");
                        }
                        out.push_str("cp_fail(ctx, 1, 1, \"E4003\", \"untagged union cannot escape the entry result\");\n");
                    }
                    Repr::Record(fields) => {
                        if repr.stored() {
                            out.push_str("(void)value;\n");
                        }
                        if show {
                            out.push_str("putchar('{');\n");
                        }
                        for (index, field) in fields.iter().enumerate() {
                            if show {
                                if index != 0 {
                                    out.push_str("putchar(',');\n");
                                }
                                writeln!(
                                    out,
                                    "fputs({}, stdout);",
                                    quoted(&format!("\"{}\":", field.name))
                                )
                                .unwrap();
                            }
                            Self::child(
                                &mut out,
                                show,
                                &field.ty,
                                field.stored,
                                &format!("value.f{index}"),
                            );
                        }
                        if show {
                            out.push_str("putchar('}');\n");
                        }
                    }
                }
                out.push_str("}\n");
            }
        }
        out
    }
}
