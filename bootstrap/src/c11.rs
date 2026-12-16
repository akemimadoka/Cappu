//! Direct, typed C11 lowering for the checked M0 subset.
use crate::{
    destruction::{needs_cleanup, CALL_DEPTH_LIMIT},
    ownership::{Path, Step},
    runtime::HostOp,
    scalar::{BinaryOp, IntTy, UnaryOp},
    syntax::*,
    CheckedProgram, Diagnostic,
};
use std::{
    collections::{BTreeMap, BTreeSet},
    fmt::Write,
};

mod cleanup;
use crate::c11_types::Types;
use cleanup::Cleanup;

/// The spelling a reader uses for a resolved name: root-package items drop
/// the internal package marker, which source code can never spell, so the
/// rendered names stay distinct from those of dependency packages.
pub(crate) fn display_name(name: &str) -> &str {
    name.strip_prefix("$p0::").unwrap_or(name)
}

pub(crate) fn quoted(value: &str) -> String {
    let mut out = String::from("\"");
    for byte in value.bytes() {
        match byte {
            b'"' => out.push_str("\\\""),
            b'\\' => out.push_str("\\\\"),
            32..=126 => out.push(char::from(byte)),
            _ => write!(out, "\\{byte:03o}").unwrap(),
        }
    }
    out.push('"');
    out
}

fn integer_literal(kind: IntTy, value: i128) -> String {
    match kind {
        IntTy::I32 if value == i32::MIN as i128 => "INT32_MIN".into(),
        IntTy::I32 if value < 0 => format!("(-INT32_C({}))", -value),
        IntTy::I32 => format!("INT32_C({value})"),
        IntTy::U8 => format!("UINT8_C({value})"),
        IntTy::U32 => format!("UINT32_C({value})"),
        IntTy::Usize => format!("((size_t)UINT64_C({value}))"),
    }
}

struct Emitter<'a> {
    program: &'a Program,
    checked: &'a CheckedProgram,
    types: Types,
    out: String,
    temporary: usize,
    function: usize,
    cap_names: Vec<String>,
    cap_checks: Vec<(Ty, String)>,
    /// Non-empty byte string constants with the function whose body names
    /// them; only constants of reachable functions are emitted.
    byte_strings: Vec<(usize, Vec<u8>)>,
    cleanup: Cleanup,
}

impl Emitter<'_> {
    fn cap_mask(&self, caps: &BTreeSet<String>) -> String {
        let entries = caps
            .iter()
            .map(|cap| format!("[{}]=1", self.cap_names.binary_search(cap).unwrap()))
            .collect::<Vec<_>>()
            .join(",");
        format!(
            "(const unsigned char[CP_CAP_STORAGE]){{{}}}",
            if entries.is_empty() { "0" } else { &entries }
        )
    }
    // Keep checked source types distinct from capability-erased physical types.
    // Sharing one helper per type avoids expanding shared record DAGs.
    fn check_name(&mut self, ty: &Ty) -> Option<String> {
        if matches!(ty, Ty::Record(record) if record.is_union)
            || !ty.has_storage()
            || (ty.copyable() && !matches!(ty, Ty::SharedRef(_) | Ty::MutRef(_)))
            || matches!(ty, Ty::SliceMut(_))
        {
            return None;
        }
        if let Some(id) = self.cap_checks.iter().position(|(known, _)| known == ty) {
            return Some(format!("cp_check_{id}"));
        }
        let id = self.cap_checks.len();
        self.cap_checks.push((ty.clone(), String::new()));
        let mut body = String::new();
        match ty {
            Ty::Vector(item, _) => {
                let data = if item.has_storage() {
                    "((value.cap == 0) != (value.data == NULL))"
                } else {
                    "(value.data != NULL)"
                };
                writeln!(body, "if (value.len > value.cap || {data}) cp_fail(ctx, line, column, \"E4003\", \"invalid vector descriptor\");").unwrap();
            }
            Ty::HeapSlot(_) => body.push_str(
                "if (!value) cp_fail(ctx, line, column, \"E4003\", \"null heap owner\");\n",
            ),
            Ty::Owned(inner) => {
                body.push_str(
                    "if (!value) cp_fail(ctx, line, column, \"E4003\", \"null heap owner\");\n",
                );
                if let Some(child) = self.check_name(inner) {
                    let payload = self.heap_payload(inner, "value");
                    writeln!(body, "{child}(ctx, {payload}, line, column);").unwrap();
                }
            }
            Ty::SharedRef(inner) | Ty::MutRef(inner) => {
                writeln!(
                    body,
                    "if (!value) cp_fail(ctx, line, column, \"E4003\", \"null reference\");"
                )
                .unwrap();
                if let Ty::Resource(name, caps) = inner.as_ref() {
                    writeln!(
                        body,
                        "cp_require_borrowed_caps(ctx, value->id, {}, {}, line, column);",
                        quoted(display_name(name)),
                        self.cap_mask(caps)
                    )
                    .unwrap();
                } else if let Some(child) = self.check_name(inner) {
                    writeln!(body, "{child}(ctx, *value, line, column);").unwrap();
                }
            }
            Ty::Resource(name, caps) => {
                writeln!(
                    body,
                    "cp_require_caps(ctx, value.id, {}, {}, line, column);",
                    quoted(display_name(name)),
                    self.cap_mask(caps)
                )
                .unwrap();
            }
            Ty::Option(inner, cases) => {
                writeln!(body, "if ((value.tag == 0 && !{}) || (value.tag == 1 && !{}) || value.tag > 1) cp_fail(ctx, line, column, \"E4003\", \"runtime result has an invalid option tag\");", u8::from(cases.none()), u8::from(cases.some())).unwrap();
                if let Some(child) = self.check_name(inner) {
                    writeln!(
                        body,
                        "if (value.tag == 1) {child}(ctx, value.payload.some, line, column);"
                    )
                    .unwrap();
                }
            }
            Ty::Record(record) => {
                for (index, field) in record.fields.iter().enumerate() {
                    if let Some(child) = self.check_name(&field.ty) {
                        writeln!(body, "{child}(ctx, value.f{index}, line, column);").unwrap();
                    }
                }
            }
            // An arena descriptor is any chunk list the runtime built.
            Ty::Arena(_) => {}
            Ty::Block => body.push_str(
                "if (!value.data || !cp_layout_valid(value.size, value.align)) cp_fail(ctx, line, column, \"E4003\", \"invalid block descriptor\");\n",
            ),
            _ => unreachable!(),
        }
        if body.is_empty() {
            body.push_str("(void)ctx; (void)value; (void)line; (void)column;\n");
        }
        self.cap_checks[id].1 = body;
        Some(format!("cp_check_{id}"))
    }
    fn check_value(&mut self, ty: &Ty, value: &str) {
        if let Some(check) = self.check_name(ty) {
            self.line(format!("{check}(ctx, {value}, line, column);"));
        }
    }
    fn heap_payload(&mut self, item: &Ty, owner: &str) -> String {
        assert!(item.has_storage());
        let c_item = self.types.name(item);
        format!("(*(({c_item} *)({owner})))")
    }

    fn project_path(
        &mut self,
        mut base: String,
        mut ty: &Ty,
        path: &Path,
    ) -> (String, Vec<String>) {
        let mut conditions = Vec::new();
        for step in path {
            ty = match (step, ty) {
                (Step::Field(index), Ty::Record(record)) => {
                    write!(base, ".f{index}").unwrap();
                    &record.fields[*index].ty
                }
                (Step::Some, Ty::Option(inner, _)) => {
                    conditions.push(format!("{base}.tag == 1"));
                    base.push_str(".payload.some");
                    inner
                }
                (
                    Step::Variant {
                        tag,
                        payload,
                        value,
                        member,
                    },
                    Ty::Record(record),
                ) => {
                    let Ty::Int(kind) = record.fields[*tag].ty else {
                        unreachable!("tag field type")
                    };
                    let Ty::Record(union) = &record.fields[*payload].ty else {
                        unreachable!("tagged payload type")
                    };
                    conditions.push(format!(
                        "{base}.f{tag} == {}",
                        integer_literal(kind, *value)
                    ));
                    write!(base, ".f{payload}.f{member}").unwrap();
                    &union.fields[*member].ty
                }
                (Step::HeapPayload, Ty::Owned(inner)) => {
                    base = self.heap_payload(inner, &base);
                    inner
                }
                _ => unreachable!("checked projection path"),
            };
        }
        (base, conditions)
    }

    fn snapshot_input_contracts(&mut self) {
        let function = &self.program.functions[self.function];
        for (index, leaf) in function.contract.iter().enumerate() {
            let param = &function.params[leaf.param];
            let (base, ty) = if leaf.borrowed {
                let Ty::MutRef(inner) = &param.ty else {
                    unreachable!()
                };
                (format!("(*v{})", param.local), inner.as_ref())
            } else {
                (format!("v{}", param.local), &param.ty)
            };
            let (input, conditions) = self.project_path(base, ty, &leaf.path);
            let present = if conditions.is_empty() {
                "1".to_owned()
            } else {
                conditions.join(" && ")
            };
            // The body may take a payload and release its allocation before returning.
            self.line(format!("int cp_in_present{index} = {present};\nsize_t cp_in_id{index} = 0;\nif (cp_in_present{index}) cp_in_id{index} = {input}.id;\n(void)cp_in_id{index};"));
        }
    }

    fn return_contract(&mut self, value: Option<&str>) {
        let function = &self.program.functions[self.function];
        if let Some(crate::borrow::ReturnSource::Param { param, path }) = &function.borrow_contract
        {
            if !matches!(function.result, Ty::Slice(_)) {
                let param = &function.params[*param];
                let root = param.local;
                let expected = if path.is_empty() {
                    format!("v{root}")
                } else {
                    let (Ty::SharedRef(ty) | Ty::MutRef(ty)) = &param.ty else {
                        unreachable!()
                    };
                    let (place, conditions) = self.project_path(format!("(*v{root})"), ty, path);
                    debug_assert!(
                        conditions.is_empty(),
                        "borrow sources must be unconditional"
                    );
                    format!("&({place})")
                };
                let returned = value.expect("reference return value");
                self.line(format!(
                    "cp_require_reference(ctx, {returned}, {expected}, line, column);"
                ));
            }
        }
        // Direct pointer leaves of a record result (D077); slice leaves keep
        // their element range unaudited, like direct slice results.
        for leaf in &function.borrow_leaves {
            let mut leaf_ty = &function.result;
            let mut returned = value.expect("record return value").to_string();
            for index in &leaf.output {
                let Ty::Record(record) = leaf_ty else {
                    unreachable!()
                };
                write!(returned, ".f{index}").unwrap();
                leaf_ty = &record.fields[*index].ty;
            }
            if !matches!(leaf_ty, Ty::SharedRef(_) | Ty::MutRef(_)) {
                continue;
            }
            let param = &function.params[leaf.param];
            let root = param.local;
            let expected = if leaf.path.is_empty() {
                format!("v{root}")
            } else {
                let (Ty::SharedRef(ty) | Ty::MutRef(ty)) = &param.ty else {
                    unreachable!()
                };
                let (place, conditions) = self.project_path(format!("(*v{root})"), ty, &leaf.path);
                debug_assert!(
                    conditions.is_empty(),
                    "borrow sources must be unconditional"
                );
                format!("&({place})")
            };
            self.line(format!(
                "cp_require_reference(ctx, {returned}, {expected}, line, column);"
            ));
        }
        for param in &function.storage_params {
            let Ty::MutRef(inner) = &function.params[*param].ty else {
                unreachable!()
            };
            self.check_value(inner, &format!("(*v{})", function.params[*param].local));
        }
        for (index, leaf) in function.contract.iter().enumerate() {
            self.line(format!("if (cp_in_present{index}) {{"));
            let input_id = format!("cp_in_id{index}");
            if !leaf.consumed.is_empty() {
                self.line(format!(
                    "cp_require_consumed(ctx, {input_id}, {}, line, column);",
                    self.cap_mask(&leaf.consumed)
                ));
            }
            if let Some(output) = &leaf.output {
                let Ty::Resource(name, caps) = leaf.remaining_ty() else {
                    unreachable!()
                };
                let resource = quoted(display_name(&name));
                let mask = self.cap_mask(&caps);
                if let crate::ownership::Destination::ReturnCases(paths) = output {
                    let base = value.expect("case routes have a return value");
                    self.line(format!("int cp_out_matches{index} = 0;"));
                    for path in paths {
                        let (result, conditions) =
                            self.project_path(base.to_owned(), &function.result, path);
                        self.line(format!("if ({}) {{", conditions.join(" && ")));
                        self.line(format!("++cp_out_matches{index};"));
                        self.line(format!("cp_require_preserved(ctx, {input_id}, {result}.id, {resource}, {mask}, line, column);"));
                        self.line("}");
                    }
                    self.line(format!("if (cp_out_matches{index} != 1) cp_fail(ctx, line, column, \"E4003\", \"preserved return cases do not select exactly one route\");"));
                    self.line("}");
                    continue;
                }
                let (base, ty, path) = match output {
                    crate::ownership::Destination::Return(path) => (
                        value
                            .expect("preserved input has a return route")
                            .to_owned(),
                        &function.result,
                        path,
                    ),
                    crate::ownership::Destination::Storage { param, path } => {
                        let param = &function.params[*param];
                        let Ty::MutRef(inner) = &param.ty else {
                            unreachable!()
                        };
                        (format!("(*v{})", param.local), inner.as_ref(), path)
                    }
                    crate::ownership::Destination::ReturnCases(_) => unreachable!("handled above"),
                };
                let (result, result_conditions) = self.project_path(base, ty, path);
                if !result_conditions.is_empty() {
                    self.line(format!("if (!({})) cp_fail(ctx, line, column, \"E4003\", \"preserved return path is absent\");", result_conditions.join(" && ")));
                }
                self.line(format!(
                    "cp_require_preserved(ctx, {input_id}, {result}.id, {resource}, {mask}, line, column);",
                ));
            }
            self.line("}");
        }
    }
    fn line(&mut self, line: impl AsRef<str>) {
        self.out.push_str(line.as_ref());
        self.out.push('\n');
    }

    fn tick(&mut self, span: Span) {
        self.line(format!("cp_tick(ctx, {}, {});", span.line, span.column));
    }

    fn temporary(&mut self, ty: &Ty, value: &str) -> String {
        let name = format!("tmp{}", self.temporary);
        self.temporary += 1;
        let ty = self.types.name(ty);
        self.line(format!("{ty} {name} = {value};\n(void){name};"));
        name
    }

    fn alloc_operation(
        &mut self,
        op: crate::alloc::Op,
        args: &[Expr],
        ty: &Ty,
        span: Span,
    ) -> Option<String> {
        use crate::alloc::Op;
        let location = format!("{}, {}", span.line, span.column);
        match op {
            Op::Global => None,
            Op::ArenaNew => Some(self.temporary(ty, "{0}")),
            // A handle points at the inline arena; the lease keeps it in place.
            Op::ArenaHandle => {
                let arena = self.expression(&args[0]).unwrap();
                Some(self.temporary(ty, &format!("(cp_arena *)({arena})")))
            }
            Op::ArenaReset => {
                let old = self.expression(&args[0]).unwrap();
                let old = self.temporary(ty, &old);
                self.line(format!("cp_arena_release(ctx, &{old}, {location});"));
                Some(self.temporary(ty, "{0}"))
            }
            Op::LayoutValid => {
                let size = self.expression(&args[0]).unwrap();
                let align = self.expression(&args[1]).unwrap();
                Some(self.temporary(ty, &format!("(cp_layout_valid({size}, {align}) != 0)")))
            }
            Op::BlockAlloc => {
                let _ = self.expression(&args[0]);
                let size = self.expression(&args[1]).unwrap();
                let align = self.expression(&args[2]).unwrap();
                let option_ty = self.types.name(ty);
                let out = format!("cp_blk{}", self.temporary);
                self.temporary += 1;
                let res = format!("cp_blk_opt{}", self.temporary);
                self.temporary += 1;
                self.line(format!("cp_block {out} = {{0}};"));
                self.line(format!("{option_ty} {res} = {{0}};"));
                self.line(format!(
                    "if (cp_block_alloc(ctx, {size}, {align}, &{out}) == 0) {{ {res}.tag = 1; {res}.payload.some = {out}; }}"
                ));
                Some(res)
            }
            Op::BlockTryGrow => {
                let blk = self.expression(&args[0]).unwrap();
                let new_size = self.expression(&args[1]).unwrap();
                let new_align = self.expression(&args[2]).unwrap();
                Some(self.temporary(
                    ty,
                    &format!("cp_block_try_grow(ctx, {blk}, {new_size}, {new_align}, {location})"),
                ))
            }
            Op::BlockDealloc => {
                let blk = self.expression(&args[0]).unwrap();
                self.line(format!("cp_block_dealloc(ctx, {blk}, {location});"));
                None
            }
            Op::BlockSize => {
                let blk = self.expression(&args[0]).unwrap();
                Some(self.temporary(ty, &format!("({blk})->size")))
            }
            Op::BlockAlign => {
                let blk = self.expression(&args[0]).unwrap();
                Some(self.temporary(ty, &format!("({blk})->align")))
            }
        }
    }

    fn vector_operation(
        &mut self,
        op: crate::vector::Op,
        args: &[Expr],
        ty: &Ty,
        span: Span,
    ) -> Option<String> {
        use crate::vector::Op;
        if op == Op::SetExit {
            let code = self.expression(&args[0]).unwrap();
            self.line(format!("ctx->exit_status = {code};"));
            return None;
        }
        if op == Op::ArgCount {
            return Some(self.temporary(ty, "cp_arg_count(ctx)"));
        }
        if op == Op::New {
            let name = self.types.name(ty);
            return Some(self.temporary(ty, &format!("({name}){{0}}")));
        }
        if op == Op::NewIn {
            let handle = self.expression(&args[0]).unwrap();
            let name = self.types.name(ty);
            return Some(self.temporary(ty, &format!("({name}){{NULL, 0, 0, {handle}}}")));
        }
        let owner = self.expression(&args[0]).unwrap();
        let item = crate::vector::operand_item(op, args[0].checked_ty.as_ref().unwrap()).unwrap();
        let location = format!("{}, {}", span.line, span.column);
        if op == Op::IntoEmpty {
            // The checker proved the length zero; the native check guards the
            // descriptor. Region-backed storage stays with its arena.
            self.line(format!("if ({owner}.len != 0) cp_fail(ctx, {location}, \"E4003\", \"vec_into_empty received a nonempty vector\");"));
            if matches!(args[0].checked_ty, Some(Ty::Vector(_, None))) {
                self.line(format!(
                    "if ({owner}.data) cp_heap_release(ctx, {owner}.data, {location});"
                ));
            }
            return None;
        }
        match op {
            Op::AsSlice | Op::AsMutSlice => {
                // `&mut [T]` shares the `&[T]` descriptor; writes cast the
                // const away from storage that is itself mutable (D057).
                let name = self.types.name(ty);
                let element = self.types.name(item);
                Some(self.temporary(
                    ty,
                    &format!("({name}){{(const {element} *){owner}->data, {owner}->len}}"),
                ))
            }
            Op::SliceLen => Some(self.temporary(ty, &format!("{owner}.len"))),
            Op::SliceAsSlice => Some(self.temporary(ty, &owner)),
            Op::SliceGet | Op::SliceGetMut => {
                let index = self.expression(&args[1]).unwrap();
                self.line(format!("if ({index} >= {owner}.len) cp_fail(ctx, {location}, \"E4006\", \"slice index out of bounds\");"));
                let address = if op == Op::SliceGetMut {
                    let element = self.types.name(item);
                    format!("({element} *)&{owner}.data[{index}]")
                } else {
                    format!("&{owner}.data[{index}]")
                };
                Some(self.temporary(ty, &address))
            }
            Op::SliceSwap => {
                let first = self.expression(&args[1]).unwrap();
                let second = self.expression(&args[2]).unwrap();
                // Both indices are checked before any element moves.
                self.line(format!("if ({first} >= {owner}.len || {second} >= {owner}.len) cp_fail(ctx, {location}, \"E4006\", \"slice index out of bounds\");"));
                if item.has_storage() {
                    let element = self.types.name(item);
                    self.line(format!("{{ {element} *cp_data = ({element} *){owner}.data; {element} cp_tmp = cp_data[{first}]; cp_data[{first}] = cp_data[{second}]; cp_data[{second}] = cp_tmp; }}"));
                }
                None
            }
            Op::SliceRange | Op::SliceRangeMut => {
                let first = self.expression(&args[1]).unwrap();
                let end = self.expression(&args[2]).unwrap();
                self.line(format!("if ({first} > {end} || {end} > {owner}.len) cp_fail(ctx, {location}, \"E4006\", \"slice range out of bounds\");"));
                let name = self.types.name(ty);
                // Zero-storage elements have no addresses to advance. An empty
                // vector that never allocated has a null data pointer, and C11
                // leaves even `NULL + 0` undefined, so only advance from 1 on.
                let data = if item.has_storage() {
                    format!("({first} ? {owner}.data + {first} : {owner}.data)")
                } else {
                    format!("{owner}.data")
                };
                Some(self.temporary(ty, &format!("({name}){{{data}, {end} - {first}}}")))
            }
            Op::SliceSplitMut => {
                let mid = self.expression(&args[1]).unwrap();
                self.line(format!("if ({mid} > {owner}.len) cp_fail(ctx, {location}, \"E4006\", \"slice split point out of bounds\");"));
                let name = self.types.name(ty);
                let half = self.types.name(&Ty::SliceMut(Box::new(item.clone())));
                // As for subslices, never advance a possibly null pointer.
                let right = if item.has_storage() {
                    format!("({mid} ? {owner}.data + {mid} : {owner}.data)")
                } else {
                    format!("{owner}.data")
                };
                Some(self.temporary(
                    ty,
                    &format!("({name}){{({half}){{{owner}.data, {mid}}}, ({half}){{{right}, {owner}.len - {mid}}}}}"),
                ))
            }
            Op::ReadInput => {
                Some(self.temporary(ty, &format!("cp_read_input(ctx, {owner}, {location})")))
            }
            Op::WriteOutput => Some(self.temporary(ty, &format!("cp_write_output(ctx, {owner})"))),
            Op::ArgRead => {
                let index = self.expression(&args[1]).unwrap();
                Some(self.temporary(
                    ty,
                    &format!("cp_arg_read(ctx, {owner}, {index}, {location})"),
                ))
            }
            Op::ReadFile => {
                let path = self.expression(&args[1]).unwrap();
                Some(self.temporary(
                    ty,
                    &format!("cp_read_file(ctx, {owner}, {path}, {location})"),
                ))
            }
            Op::WriteFile => {
                let path = self.expression(&args[1]).unwrap();
                Some(self.temporary(ty, &format!("cp_write_file({owner}, {path})")))
            }
            Op::WriteStdout => Some(self.temporary(ty, &format!("cp_write_stdout({owner})"))),
            Op::WriteStderr => Some(self.temporary(ty, &format!("cp_write_stderr({owner})"))),
            Op::Mkdir => Some(self.temporary(ty, &format!("cp_mkdir({owner})"))),
            Op::RemoveFile => Some(self.temporary(ty, &format!("cp_remove_file({owner})"))),
            Op::Rename => {
                let to = self.expression(&args[1]).unwrap();
                Some(self.temporary(ty, &format!("cp_rename({owner}, {to})")))
            }
            Op::Len => Some(self.temporary(ty, &format!("{owner}->len"))),
            Op::GetCopy => {
                let index = self.expression(&args[1]).unwrap();
                self.line(format!("if ({index} >= {owner}->len) cp_fail(ctx, {location}, \"E4006\", \"vector index out of bounds\");"));
                item.has_storage().then(|| {
                    let element = self.types.name(item);
                    self.temporary(ty, &format!("((const {element} *){owner}->data)[{index}]"))
                })
            }
            Op::SetCopy => {
                let index = self.expression(&args[1]).unwrap();
                let value = self.expression(&args[2]);
                self.line(format!("if ({index} >= {owner}->len) cp_fail(ctx, {location}, \"E4006\", \"vector index out of bounds\");"));
                if let Some(value) = value {
                    let element = self.types.name(item);
                    self.line(format!("(({element} *){owner}->data)[{index}] = {value};"));
                }
                None
            }
            Op::TryPush => {
                let value = self.expression(&args[1]);
                let layout = crate::layout::Layout::of(item).unwrap();
                let name = self.types.name(ty);
                let result = self.temporary(ty, &format!("({name}){{0}}"));
                let grow =
                    match crate::vector::reference_vector(args[0].checked_ty.as_ref().unwrap()) {
                        Some(Ty::Vector(_, Some(_))) => "cp_arena_vec_grow",
                        _ => "cp_vec_grow",
                    };
                self.line(format!(
                    "if ({grow}(ctx, {owner}, (size_t)UINT64_C({}), {}, {location})) {{",
                    layout.size, layout.align
                ));
                if let Some(value) = &value {
                    let element = self.types.name(item);
                    self.line(format!(
                        "(({element} *){owner}->data)[{owner}->len] = {value};"
                    ));
                }
                self.line(format!("++{owner}->len;\n}} else {{\n{result}.tag = 1;"));
                if let Some(value) = &value {
                    self.line(format!("{result}.payload.some = {value};"));
                }
                self.line("}");
                Some(result)
            }
            Op::SwapRemove => {
                let index = self.expression(&args[1]).unwrap();
                self.line(format!("if ({index} >= {owner}->len) cp_fail(ctx, {location}, \"E4006\", \"vector index out of bounds\");"));
                let result = item.has_storage().then(|| {
                    let element = self.types.name(item);
                    let result =
                        self.temporary(ty, &format!("(({element} *){owner}->data)[{index}]"));
                    self.line(format!("(({element} *){owner}->data)[{index}] = (({element} *){owner}->data)[{owner}->len - 1];"));
                    result
                });
                self.line(format!("--{owner}->len;"));
                result
            }
            Op::Pop => {
                let name = self.types.name(ty);
                let result = self.temporary(ty, &format!("({name}){{0}}"));
                self.line(format!(
                    "if ({owner}->len != 0) {{\n--{owner}->len;\n{result}.tag = 1;"
                ));
                if item.has_storage() {
                    let element = self.types.name(item);
                    self.line(format!(
                        "{result}.payload.some = (({element} *){owner}->data)[{owner}->len];"
                    ));
                }
                self.line("}");
                Some(result)
            }
            Op::New | Op::NewIn | Op::SetExit | Op::ArgCount | Op::IntoEmpty => unreachable!(),
        }
    }

    fn expression(&mut self, expr: &Expr) -> Option<String> {
        let ty = expr
            .checked_ty
            .as_ref()
            .expect("reachable checked expression");
        self.tick(expr.span);
        match &expr.kind {
            ExprKind::Vector { op, args, .. } => self.vector_operation(*op, args, ty, expr.span),
            ExprKind::Alloc { op, args } => self.alloc_operation(*op, args, ty, expr.span),
            ExprKind::HeapReserve(item) => {
                let layout = crate::layout::Layout::of(item).expect("checked heap element layout");
                let size = layout.size;
                let align = layout.align;
                if size != 0 && size <= isize::MAX as usize {
                    let name = self.types.name(item);
                    self.line(format!("_Static_assert(sizeof({name}) == {size} && _Alignof({name}) == {align}, \"Cappu heap payload layout mismatch\");"));
                }
                let pointer = format!("cp_reserved{}", self.temporary);
                self.temporary += 1;
                self.line(format!(
                    "void *{pointer} = cp_heap_reserve(ctx, (size_t)UINT64_C({size}), {align});"
                ));
                let result = self.types.name(ty);
                Some(self.temporary(
                    ty,
                    &format!(
                        "({result}){{.tag = {pointer} != NULL, .payload = {{.some = {pointer}}}}}"
                    ),
                ))
            }
            ExprKind::HeapInit { slot, value } => {
                let owner = self.expression(slot).unwrap();
                if let Some(payload) = self.expression(value) {
                    let Ty::Owned(item) = ty else { unreachable!() };
                    let place = self.heap_payload(item, &owner);
                    self.line(format!("{place} = {payload};"));
                }
                Some(owner)
            }
            ExprKind::HeapTake(owner) => {
                let owner = self.expression(owner).unwrap();
                let payload = ty.has_storage().then(|| {
                    let place = self.heap_payload(ty, &owner);
                    self.temporary(ty, &place)
                });
                self.line(format!(
                    "cp_heap_release(ctx, {owner}, {}, {});",
                    expr.span.line, expr.span.column
                ));
                payload
            }
            ExprKind::HeapBorrow { owner, .. } => {
                let owner = self.expression(owner).unwrap();
                let (Ty::SharedRef(item) | Ty::MutRef(item)) = ty else {
                    unreachable!()
                };
                let payload = self.heap_payload(item, &format!("(*{owner})"));
                Some(self.temporary(ty, &format!("&({payload})")))
            }
            ExprKind::Replace { target, value } => {
                let target = self.expression(target).unwrap();
                let value = self.expression(value);
                if !ty.has_storage() {
                    return None;
                }
                let old = self.temporary(ty, &format!("(*{target})"));
                self.line(format!("*{target} = {};", value.unwrap()));
                Some(old)
            }
            ExprKind::Borrow(_) | ExprKind::BorrowMut(_) => {
                unreachable!("checked reference places")
            }
            ExprKind::BorrowPlace {
                local,
                path,
                indirect,
                base_spans,
                ..
            } => {
                for span in base_spans {
                    self.tick(*span);
                }
                let base = if *indirect {
                    format!("(*v{local})")
                } else {
                    format!("v{local}")
                };
                let suffix = path
                    .iter()
                    .map(|index| format!(".f{index}"))
                    .collect::<String>();
                Some(self.temporary(ty, &format!("&({base}{suffix})")))
            }
            ExprKind::ReadRef {
                local,
                path,
                base_spans,
            } => {
                for span in base_spans {
                    self.tick(*span);
                }
                if !ty.has_storage() {
                    None
                } else {
                    let suffix = path
                        .iter()
                        .map(|index| format!(".f{index}"))
                        .collect::<String>();
                    Some(self.temporary(ty, &format!("(*v{local}){suffix}")))
                }
            }
            ExprKind::ReadPlace {
                local,
                path,
                base_spans,
                copy,
            } => {
                for span in base_spans {
                    self.tick(*span);
                }
                if !*copy {
                    self.mark_moved(*local, path, expr.span);
                }
                if !ty.has_storage() {
                    None
                } else {
                    let suffix = path
                        .iter()
                        .map(|index| format!(".f{index}"))
                        .collect::<String>();
                    Some(self.temporary(ty, &format!("v{local}{suffix}")))
                }
            }
            ExprKind::Construct { .. } => unreachable!(),
            ExprKind::Record { record, fields } => {
                let mut values = BTreeMap::new();
                for (name, value) in fields {
                    if let Some(value) = self.expression(value) {
                        values.insert(name, value);
                    }
                }
                if !ty.has_storage() {
                    None
                } else {
                    let name = self.types.name(ty);
                    let fields = record
                        .fields
                        .iter()
                        .enumerate()
                        .filter_map(|(index, field)| {
                            values
                                .get(&field.name)
                                .map(|value| format!(".f{index} = {value}"))
                        })
                        .collect::<Vec<_>>()
                        .join(", ");
                    let initializer = if fields.is_empty() { "0" } else { &fields };
                    Some(self.temporary(ty, &format!("({name}){{{initializer}}}")))
                }
            }
            ExprKind::Field { value, path, .. } => {
                let base = self.expression(value);
                let owner = value.checked_ty.as_ref().unwrap();
                if needs_cleanup(owner) {
                    self.defer_projection(
                        owner,
                        base.as_deref(),
                        (!ty.copyable()).then_some(path),
                        expr.span,
                    );
                }
                if !ty.has_storage() {
                    None
                } else {
                    let projection = path
                        .iter()
                        .map(|index| format!(".f{index}"))
                        .collect::<String>();
                    let base = base.unwrap();
                    let base = if matches!(value.checked_ty, Some(Ty::SharedRef(_) | Ty::MutRef(_)))
                    {
                        format!("(*{base})")
                    } else {
                        base
                    };
                    Some(self.temporary(ty, &format!("{base}{projection}")))
                }
            }
            ExprKind::Deref(value) => {
                let value = self.expression(value);
                ty.has_storage()
                    .then(|| self.temporary(ty, &format!("(*{})", value.unwrap())))
            }
            ExprKind::Unit => None,
            ExprKind::Boolean(value) => Some(self.temporary(ty, if *value { "1" } else { "0" })),
            ExprKind::ByteString(bytes) => {
                let c_ty = self.types.name(ty);
                let init = if bytes.is_empty() {
                    format!("({c_ty}){{NULL, 0}}")
                } else {
                    let id = self.byte_strings.len();
                    self.byte_strings.push((self.function, bytes.clone()));
                    format!("({c_ty}){{cp_bs{id}, (size_t)UINT64_C({})}}", bytes.len())
                };
                Some(self.temporary(ty, &init))
            }
            ExprKind::Integer { value, .. } => {
                let Ty::Int(kind) = ty else {
                    unreachable!("typed integer")
                };
                Some(self.temporary(ty, &integer_literal(*kind, *value)))
            }
            ExprKind::Unary { op, value } => {
                let source_type = value.checked_ty.as_ref().unwrap();
                let value = self.expression(value).unwrap();
                let expression = match op {
                    UnaryOp::Not => format!("!{value}"),
                    UnaryOp::Neg => format!(
                        "cp_i32_neg(ctx, {value}, {}, {})",
                        expr.span.line, expr.span.column
                    ),
                    UnaryOp::Cast(target) => {
                        let Ty::Int(source) = source_type else {
                            unreachable!("checked integer cast");
                        };
                        let (source_minimum, source_maximum) = source.bounds();
                        let (target_minimum, target_maximum) = target.bounds();
                        let line = expr.span.line;
                        let column = expr.span.column;
                        if source_minimum < target_minimum {
                            self.line(format!(
                                "if ({value} < 0) cp_scalar_trap(ctx, {line}, {column});"
                            ));
                        }
                        if source_maximum > target_maximum {
                            let limit = match target {
                                IntTy::I32 => "INT32_MAX",
                                IntTy::U8 => "UINT8_MAX",
                                IntTy::U32 => "UINT32_MAX",
                                IntTy::Usize => "SIZE_MAX",
                            };
                            self.line(format!(
                                "if ((uintmax_t){value} > {limit}) cp_scalar_trap(ctx, {line}, {column});"
                            ));
                        }
                        let target = self.types.name(ty);
                        format!("({target}){value}")
                    }
                };
                Some(self.temporary(ty, &expression))
            }
            ExprKind::Binary { op, left, right } => {
                let left_value = self.expression(left).unwrap();
                if op.logical() {
                    let result = self.temporary(ty, &left_value);
                    self.line(format!(
                        "if ({}{result}) {{",
                        if *op == BinaryOp::Or { "!" } else { "" }
                    ));
                    let right = self.expression(right).unwrap();
                    self.line(format!("{result} = {right};\n}}"));
                    return Some(result);
                }
                let right_value = self.expression(right).unwrap();
                let expression = if op.comparison() {
                    format!("({left_value} {} {right_value})", op.text())
                } else {
                    let Ty::Int(kind) = left.checked_ty.as_ref().unwrap() else {
                        unreachable!()
                    };
                    let operation = match op {
                        BinaryOp::Add => "add",
                        BinaryOp::Sub => "sub",
                        BinaryOp::Mul => "mul",
                        BinaryOp::Div => "div",
                        BinaryOp::Rem => "rem",
                        _ => unreachable!(),
                    };
                    format!(
                        "cp_{}_{operation}(ctx, {left_value}, {right_value}, {}, {})",
                        kind.name(),
                        expr.span.line,
                        expr.span.column
                    )
                };
                Some(self.temporary(ty, &expression))
            }
            ExprKind::Read { local, copy } => {
                if *copy == Some(false) {
                    self.mark_moved(*local, &[], expr.span);
                }
                ty.has_storage().then(|| {
                    let place = format!("v{local}");
                    if *copy == Some(true) {
                        // Later operands can mutate the local after this read.
                        self.temporary(ty, &place)
                    } else {
                        place
                    }
                })
            }
            ExprKind::None => {
                let name = self.types.name(ty);
                Some(self.temporary(ty, &format!("({name}){{.tag = 0}}")))
            }
            ExprKind::Some(inner) => {
                let value = self.expression(inner);
                let name = self.types.name(ty);
                let initializer = match value {
                    Some(value) => format!("({name}){{.tag = 1, .payload = {{.some = {value}}}}}"),
                    None => format!("({name}){{.tag = 1}}"),
                };
                Some(self.temporary(ty, &initializer))
            }
            ExprKind::Call { function, args, .. } => {
                // C11 leaves argument evaluation order unspecified; lower effects first.
                let values: Vec<_> = args.iter().filter_map(|arg| self.expression(arg)).collect();
                let suffix = values.iter().map(|v| format!(", {v}")).collect::<String>();
                let call = format!(
                    "cp_fn_{function}(ctx, {}, {}{suffix})",
                    expr.span.line, expr.span.column
                );
                if !ty.has_storage() {
                    self.line(format!("{call};"));
                    None
                } else {
                    Some(self.temporary(ty, &call))
                }
            }
            ExprKind::Name(_)
            | ExprKind::CallName { .. }
            | ExprKind::MatchValue(_)
            | ExprKind::Hoisted { .. } => unreachable!(),
        }
    }

    fn block(&mut self, body: &Block) -> bool {
        let base = self.cleanup.slots.len();
        let normal = self.statements(body);
        if normal {
            self.cleanup_scope(base, false);
        }
        self.cleanup.slots.truncate(base);
        normal
    }

    fn tagged_match(
        &mut self,
        operand: &str,
        ty: &Ty,
        arms: &[Arm],
        cleanup: &[String],
        span: Span,
    ) -> bool {
        let operand_kind = crate::tagged::MatchOperand::of(ty).expect("checked tagged match");
        let borrowed = matches!(operand_kind, crate::tagged::MatchOperand::Borrowed { .. });
        let record = operand_kind.record();
        // A borrowed operand is a pointer to the variant; arms bind payload addresses.
        let name = if borrowed {
            format!("(*{operand})")
        } else {
            operand.to_owned()
        };
        let rule = record.invariant.as_ref().expect("checked tagged match");
        let Ty::Int(kind) = record.fields[rule.tag].ty else {
            unreachable!("tag integer")
        };
        self.line(format!("switch ({name}.f{}) {{", rule.tag));
        let mut normal = false;
        for arm in arms {
            for member in &arm.members {
                let tag = rule
                    .members
                    .iter()
                    .find_map(|(tag, candidate)| (member == candidate).then_some(*tag))
                    .unwrap();
                let literal = integer_literal(kind, tag);
                self.line(format!("case {literal}: {{"));
                let base = self.cleanup.slots.len();
                if borrowed {
                    if let Some(local) = arm.pattern.local() {
                        let binding = operand_kind.binding_type(*member);
                        let binding_ty = self.types.name(&binding);
                        self.line(format!(
                            "{binding_ty} v{local} = &({name}.f{}.f{member});\n(void)v{local};",
                            rule.payload
                        ));
                    }
                } else if let Some(local) = arm.pattern.local() {
                    let inner = rule.payload_type(record, *member);
                    if inner.has_storage() {
                        let name_ty = self.types.name(inner);
                        self.line(format!(
                            "{name_ty} v{local} = {name}.f{}.f{member};\n(void)v{local};",
                            rule.payload
                        ));
                    }
                    self.initialize_cleanup(local, arm.span, true);
                    self.drop_match_remainder(ty, &name, &[rule.payload, *member], arm.span);
                } else {
                    self.drop_expression(ty, Some(&name), arm.span);
                }
                self.finish_expression(cleanup);
                let arm_normal = self.block(&arm.body);
                if arm_normal {
                    self.cleanup_scope(base, false);
                    self.line("break;");
                }
                self.cleanup.slots.truncate(base);
                normal |= arm_normal;
                self.line("}");
            }
        }
        self.line(format!("default: cp_fail(ctx, {}, {}, \"E4003\", \"invalid or impossible tagged match case\");\n}}", span.line, span.column));
        normal
    }

    fn statements(&mut self, body: &Block) -> bool {
        for stmt in body {
            self.tick(stmt.span);
            let normal = match &stmt.kind {
                StmtKind::AssignName { .. } | StmtKind::AssignPlace { .. } => unreachable!(),
                StmtKind::Store {
                    local,
                    path,
                    indirect,
                    base_spans,
                    value: stored,
                    ..
                } => {
                    let (value, cleanup) = self.full_expression(stored);
                    self.finish_expression(&cleanup);
                    for span in base_spans {
                        self.tick(*span);
                    }
                    let base = if *indirect {
                        format!("(*v{local})")
                    } else {
                        format!("v{local}")
                    };
                    let suffix = path
                        .iter()
                        .map(|index| format!(".f{index}"))
                        .collect::<String>();
                    let ty = stored.checked_ty.as_ref().unwrap();
                    let refill = !ty.copyable();
                    if refill {
                        self.drop_stored_field(*local, path, *indirect, ty, stmt.span);
                    }
                    if let Some(value) = value {
                        self.line(format!("{base}{suffix} = {value};"));
                    }
                    if refill && !*indirect {
                        self.mark_filled(*local, path, stmt.span);
                    }
                    true
                }
                StmtKind::Assign { local, value } => {
                    let (value, cleanup) = self.full_expression(value);
                    self.finish_expression(&cleanup);
                    let location = format!("{}, {}", stmt.span.line, stmt.span.column);
                    self.cleanup_local(*local, stmt.span, &location);
                    if let Some(value) = value {
                        self.line(format!("v{local} = {value};"));
                    }
                    self.initialize_cleanup(*local, stmt.span, false);
                    true
                }
                StmtKind::If {
                    condition,
                    then_body,
                    else_body,
                } => {
                    let (value, cleanup) = self.full_expression(condition);
                    let value = value.unwrap();
                    self.finish_expression(&cleanup);
                    if let Some(truth) = known_bool(condition) {
                        self.line("{");
                        let normal = self.block(if truth { then_body } else { else_body });
                        self.line("}");
                        normal
                    } else {
                        self.line(format!("if ({value}) {{"));
                        let then_normal = self.block(then_body);
                        self.line("} else {");
                        let else_normal = self.block(else_body);
                        self.line("}");
                        then_normal || else_normal
                    }
                }
                StmtKind::While { condition, body } => {
                    self.line("for (;;) {");
                    let (value, cleanup) = self.full_expression(condition);
                    let value = value.unwrap();
                    self.finish_expression(&cleanup);
                    self.line(format!("if (!{value}) break;"));
                    if known_bool(condition) != Some(false) {
                        self.block(body);
                    }
                    self.line("}");
                    known_bool(condition) != Some(true)
                }
                StmtKind::WhileLet { value, arm } => {
                    self.line("for (;;) {");
                    let (name, cleanup) = self.full_expression(value);
                    let name = name.unwrap();
                    let Some(Ty::Option(inner, _)) = value.checked_ty.as_ref() else {
                        unreachable!("checked while let")
                    };
                    self.line(format!("if ({name}.tag != 1) {{"));
                    self.finish_expression(&cleanup);
                    self.line("break;\n}");
                    let base = self.cleanup.slots.len();
                    let payload = format!("{name}.payload.some");
                    if let Some(local) = arm.pattern.local() {
                        if inner.has_storage() {
                            let ty = self.types.name(inner);
                            self.line(format!("{ty} v{local} = {payload};\n(void)v{local};"));
                        }
                        self.initialize_cleanup(local, arm.span, true);
                    } else {
                        self.drop_expression(inner, Some(&payload), arm.span);
                    }
                    self.finish_expression(&cleanup);
                    if self.block(&arm.body) {
                        self.cleanup_scope(base, false);
                    }
                    self.cleanup.slots.truncate(base);
                    self.line("}");
                    true
                }
                StmtKind::Let {
                    name, local, value, ..
                } => {
                    let (result, cleanup) = self.full_expression(value);
                    let ty = value.checked_ty.as_ref().unwrap();
                    if name == "_" {
                        self.drop_expression(ty, result.as_deref(), stmt.span);
                    } else {
                        if let Some(value_name) = result {
                            let ty = self.types.name(ty);
                            self.line(format!("{ty} v{local} = {value_name};\n(void)v{local};"));
                        }
                        self.initialize_cleanup(*local, stmt.span, true);
                    }
                    self.finish_expression(&cleanup);
                    true
                }
                StmtKind::Eval(value) => {
                    let (result, cleanup) = self.full_expression(value);
                    self.drop_expression(
                        value.checked_ty.as_ref().unwrap(),
                        result.as_deref(),
                        stmt.span,
                    );
                    self.finish_expression(&cleanup);
                    true
                }
                StmtKind::Return(value) => {
                    let (value, cleanup) = self.full_expression(value);
                    self.finish_expression(&cleanup);
                    self.cleanup_scope(0, true);
                    if let Some(value) = &value {
                        self.check_value(&self.program.functions[self.function].result, value);
                    }
                    self.return_contract(value.as_deref());
                    self.line("--ctx->call_depth;");
                    self.line(match value {
                        Some(value) => format!("return {value};"),
                        None => "return;".into(),
                    });
                    false
                }
                StmtKind::Block(body) => {
                    self.line("{");
                    let normal = self.block(body);
                    self.line("}");
                    normal
                }
                StmtKind::Declare { local, ty, .. } => {
                    // Zeroed storage with clear initialization flags; an arm
                    // stores the result through the ordinary assignment path.
                    let ty = ty.as_ref().expect("checked match result");
                    if ty.has_storage() {
                        let ty = self.types.name(ty);
                        self.line(format!(
                            "{ty} v{local};\nmemset(&v{local}, 0, sizeof v{local});"
                        ));
                    }
                    self.declare_cleanup(*local, stmt.span);
                    true
                }
                StmtKind::Match { value, arms, .. } => {
                    let (name, cleanup) = self.full_expression(value);
                    let name = name.unwrap();
                    let ty = value.checked_ty.as_ref().unwrap();
                    if crate::tagged::MatchOperand::of(ty).is_some() {
                        if !self.tagged_match(&name, ty, arms, &cleanup, stmt.span) {
                            return false;
                        }
                        continue;
                    }
                    let Ty::Option(inner, cases) = ty else {
                        unreachable!()
                    };
                    let mut normal = false;
                    for some in [true, false] {
                        self.line(format!(
                            "{}if ({name}.tag == {}) {{",
                            if some { "" } else { "} else " },
                            u8::from(some)
                        ));
                        let arm = arms.iter().find(|arm| arm.pattern.matches_option(some));
                        if let Some(arm) = arm.filter(|arm| {
                            arm.reachable && if some { cases.some() } else { cases.none() }
                        }) {
                            let base = self.cleanup.slots.len();
                            if some {
                                let payload = format!("{name}.payload.some");
                                if let Some(local) = arm.pattern.local() {
                                    if inner.has_storage() {
                                        let ty = self.types.name(inner);
                                        self.line(format!(
                                            "{ty} v{local} = {payload};\n(void)v{local};"
                                        ));
                                    }
                                    self.initialize_cleanup(local, arm.span, true);
                                } else {
                                    self.drop_expression(inner, Some(&payload), arm.span);
                                }
                            }
                            self.finish_expression(&cleanup);
                            let arm_normal = self.block(&arm.body);
                            if arm_normal {
                                self.cleanup_scope(base, false);
                            }
                            self.cleanup.slots.truncate(base);
                            normal |= arm_normal;
                        } else {
                            self.line("cp_fail(ctx, 1, 1, \"E4003\", \"reached a statically impossible match arm\");");
                        }
                    }
                    self.line("} else cp_fail(ctx, 1, 1, \"E4003\", \"invalid Option tag\");");
                    normal
                }
            };
            if !normal {
                return false;
            }
        }
        true
    }

    fn signature(&mut self, id: usize) -> String {
        let function = &self.program.functions[id];
        let result = self.types.name(&function.result);
        let mut out = format!("{result} cp_fn_{id}(cp_context *ctx, size_t line, size_t column");
        for param in &function.params {
            if param.ty.has_storage() {
                let ty = self.types.name(&param.ty);
                write!(out, ", {ty} v{}", param.local).unwrap();
            }
        }
        out.push(')');
        out
    }

    fn host(&mut self, id: usize, op: HostOp) {
        let function = &self.program.functions[id];
        match op {
            HostOp::Unit => self.line("return;"),
            HostOp::Observe => self.line(format!(
                "fprintf(stderr, \"observe[%zu]\\n\", v{});\nreturn;",
                function.params[0].local
            )),
            HostOp::Consume => {
                self.line(format!(
                    "cp_consume(ctx, v{}.id, {}, line, column);",
                    function.params[0].local,
                    self.cap_mask(&function.contract[0].consumed)
                ));
                if function.result == Ty::Unit {
                    self.return_contract(None);
                    self.line("return;");
                } else {
                    let value = format!("v{}", function.params[0].local);
                    self.check_value(&function.result, &value);
                    self.return_contract(Some(&value));
                    self.line(format!("return v{};", function.params[0].local));
                }
            }
            HostOp::Issue => {
                let (resource, optional) = match &function.result {
                    Ty::Option(inner, _) => (inner.as_ref(), true),
                    resource => (resource, false),
                };
                let Ty::Resource(name, caps) = resource else {
                    unreachable!()
                };
                let result = self.types.name(&function.result);
                let ticket = self.types.name(resource);
                if optional {
                    self.line(format!(
                        "if (!cp_choice(ctx, line, column)) return ({result}){{.tag = 0}};"
                    ));
                }
                let mask = self.cap_mask(caps);
                let caps = format!(
                    "[{}]",
                    caps.iter()
                        .map(|c| format!("\"{}\"", display_name(c)))
                        .collect::<Vec<_>>()
                        .join(",")
                );
                let issue = format!(
                    "({ticket}){{.id = cp_issue(ctx, {}, {}, {mask})}}",
                    quoted(display_name(name)),
                    quoted(&caps)
                );
                if optional {
                    self.line(format!(
                        "return ({result}){{.tag = 1, .payload = {{.some = {issue}}}}};"
                    ));
                } else {
                    self.line(format!("return {issue};"));
                }
            }
        }
    }
}

/// Function IDs named by `cp_fn_<id>(` calls in generated C text.
fn function_references(text: &str) -> impl Iterator<Item = usize> + '_ {
    text.match_indices("cp_fn_").filter_map(|(at, _)| {
        let digits = &text[at + "cp_fn_".len()..];
        let end = digits
            .find(|c: char| !c.is_ascii_digit())
            .unwrap_or(digits.len());
        if end == 0 || !digits[end..].starts_with('(') {
            return None;
        }
        digits[..end].parse().ok()
    })
}

/// Functions reachable from `roots` through the calls in their emitted bodies,
/// in ascending ID order. Every function that the kept text names is kept, so
/// pruning only drops definitions the translation unit never refers to.
fn reachable_functions(roots: Vec<usize>, bodies: &[String]) -> Vec<usize> {
    let mut seen = vec![false; bodies.len()];
    let mut pending = roots;
    while let Some(id) = pending.pop() {
        if std::mem::replace(&mut seen[id], true) {
            continue;
        }
        pending.extend(function_references(&bodies[id]).filter(|next| !seen[*next]));
    }
    (0..bodies.len()).filter(|&id| seen[id]).collect()
}

impl CheckedProgram {
    /// Emit one standalone C11 translation unit. Bindings and entry are fixed at build time.
    pub fn emit_c11(
        &self,
        entry: &str,
        bindings: &BTreeMap<String, HostOp>,
        source_name: &str,
    ) -> Result<String, Diagnostic> {
        crate::compiler_stack::run(|| self.emit_c11_inner(entry, bindings, source_name))
    }
    fn emit_c11_inner(
        &self,
        entry: &str,
        bindings: &BTreeMap<String, HostOp>,
        source_name: &str,
    ) -> Result<String, Diagnostic> {
        let bindings = &crate::runtime::resolve_bindings(&self.program, bindings)?;
        crate::runtime::validate_bindings(&self.program, bindings)?;
        let entry_id = self.entry_index(entry).ok_or_else(|| {
            Diagnostic::runtime(
                "E4001",
                Span::default(),
                format!("unknown entry function '{entry}'"),
            )
        })?;
        let function = &self.program.functions[entry_id];
        if !function.params.is_empty() {
            return Err(Diagnostic::runtime(
                "E4001",
                function.span,
                "entry function must have no parameters",
            ));
        }
        crate::runtime::check_entry_result(&function.result, function.span)?;
        let mut emitter = Emitter {
            program: &self.program,
            checked: self,
            types: Types::default(),
            out: String::new(),
            temporary: 0,
            function: 0,
            cap_checks: Vec::new(),
            byte_strings: Vec::new(),
            cleanup: Cleanup::default(),
            cap_names: self
                .program
                .types
                .iter()
                .filter(|decl| decl.kind == DeclKind::Linear)
                .map(|decl| decl.name.clone())
                .collect::<BTreeSet<_>>()
                .into_iter()
                .collect(),
        };
        // Each function is emitted into its own buffer so that functions the
        // entry cannot reach are left out of the translation unit.
        let prototypes = (0..self.program.functions.len())
            .map(|id| emitter.signature(id))
            .collect::<Vec<_>>();
        let mut bodies = Vec::with_capacity(self.program.functions.len());
        for (id, function) in self.program.functions.iter().enumerate() {
            let start = emitter.out.len();
            emitter.function = id;
            emitter.cleanup.slots.clear();
            emitter.line(format!("\n/* Cappu function {} */", function.name));
            let signature = emitter.signature(id);
            emitter.line(format!("{signature} {{\ncp_tick(ctx, line, column);"));
            if function.body.is_some() {
                emitter.line(format!("if (ctx->call_depth == {CALL_DEPTH_LIMIT}) cp_fail(ctx, line, column, \"E4005\", \"source call depth limit exceeded\");\n++ctx->call_depth;"));
            }

            for param in &function.params {
                emitter.check_value(&param.ty, &format!("v{}", param.local));
                if param.ty.has_storage() {
                    emitter.line(format!("(void)v{};", param.local));
                }
            }
            for param in &function.storage_params {
                let Ty::MutRef(inner) = &function.params[*param].ty else {
                    unreachable!()
                };
                emitter.check_value(inner, &format!("(*v{})", function.params[*param].local));
            }
            emitter.snapshot_input_contracts();
            if let Some(body) = &function.body {
                for param in &function.params {
                    emitter.initialize_cleanup(param.local, param.span, true);
                }
                emitter.block(body);
            } else {
                emitter.host(id, bindings[&function.name]);
            }
            emitter.line(
                "cp_fail(ctx, line, column, \"E4003\", \"checked function did not return\");\n}",
            );
            bodies.push(emitter.out.split_off(start));
        }
        // Cleanup helpers and capability checks may call destructors, so every
        // function they name is a root alongside the entry.
        let helpers_start = emitter.out.len();
        emitter.emit_cleanup_helpers(helpers_start)?;
        let helpers = emitter.out.split_off(helpers_start);
        let roots = std::iter::once(entry_id)
            .chain(function_references(&helpers))
            .chain(
                emitter
                    .cap_checks
                    .iter()
                    .flat_map(|(_, body)| function_references(body)),
            )
            .collect::<Vec<_>>();
        let reachable = reachable_functions(roots, &bodies);
        for &id in &reachable {
            emitter.line(format!("{};", prototypes[id]));
        }
        emitter.out.push_str(&helpers);
        for &id in &reachable {
            emitter.out.push_str(&bodies[id]);
        }
        emitter.line("\nint main(int argc, char **argv) {");
        emitter.line(format!("cp_context storage = {{.source = {}, .choices = \"\", .fuel = 100000}};\ncp_context *ctx = &storage;\ncp_arguments(ctx, argc, argv);", quoted(source_name)));
        let call = format!(
            "cp_fn_{entry_id}(ctx, {}, {})",
            function.span.line, function.span.column
        );
        if !function.result.has_storage() {
            emitter.line(format!("{call};\ncp_validate(ctx);\nfputs(\"{{\\\"status\\\":\\\"returned\\\",\\\"value\\\":\", stdout);"));
            if function.result == Ty::Unit {
                emitter.line("fputs(\"null\", stdout);");
            } else {
                let name = emitter.types.name(&function.result);
                let id = name.trim_start_matches("cp_t");
                emitter.line(format!("cp_show_{id}(ctx);"));
            }
        } else {
            let ty = emitter.types.name(&function.result);
            let id = ty.trim_start_matches("cp_t");
            emitter.line(format!("{ty} result = {call};\ncp_hold_{id}(ctx, result);\ncp_validate(ctx);\nfputs(\"{{\\\"status\\\":\\\"returned\\\",\\\"value\\\":\", stdout);\ncp_show_{id}(ctx, result);"));
        }
        emitter.line("cp_outcome_tail(ctx);\nreturn ctx->exit_status;\n}");
        let cap_names = emitter
            .cap_names
            .iter()
            .map(|name| quoted(display_name(name)))
            .collect::<Vec<_>>()
            .join(",");
        let config = format!(
            "#define CP_CAP_COUNT {}\n#define CP_CAP_STORAGE {}\nstatic const char *const cp_cap_names[CP_CAP_STORAGE] = {{{}}};",
            emitter.cap_names.len(),
            emitter.cap_names.len().max(1),
            if cap_names.is_empty() { "\"\"" } else { &cap_names }
        );
        let mut checks = String::from(
            "void cp_source_at(const char **source, size_t *line) {\n(void)source; (void)line;\n",
        );
        for (start, path) in self.source_map.iter().rev() {
            writeln!(
                checks,
                "if (*line >= {start}) {{ *source = {}; *line -= {}; return; }}",
                quoted(path),
                start - 1
            )
            .unwrap();
        }
        checks.push_str("}\n");
        for (id, (ty, _)) in emitter.cap_checks.iter().enumerate() {
            writeln!(
                checks,
                "void cp_check_{id}(cp_context *ctx, {} value, size_t line, size_t column);",
                emitter.types.name(ty)
            )
            .unwrap();
        }
        for (id, (ty, body)) in emitter.cap_checks.iter().enumerate() {
            writeln!(checks, "void cp_check_{id}(cp_context *ctx, {} value, size_t line, size_t column) {{\n{body}}}", emitter.types.name(ty)).unwrap();
        }
        for (id, (_, bytes)) in emitter
            .byte_strings
            .iter()
            .enumerate()
            .filter(|(_, (function, _))| reachable.contains(function))
        {
            let init = bytes
                .iter()
                .map(|b| format!("UINT8_C({b})"))
                .collect::<Vec<_>>()
                .join(",");
            writeln!(
                checks,
                "static const uint8_t cp_bs{id}[{}] = {{{init}}};",
                bytes.len()
            )
            .unwrap();
        }
        Ok(format!("/* Generated by Cappu. Experimental subset ABI; no source translation proof. */\n{config}\n{}\n{}\n_Static_assert(sizeof(size_t) * CHAR_BIT == {}, \"Cappu target usize width mismatch\");\n{}\n{checks}\n{}", include_str!("native_runtime.c"), include_str!("native_scalar.c"), usize::BITS, emitter.types.declarations(), emitter.out))
    }
}
