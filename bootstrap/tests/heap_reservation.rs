mod common;

use cappu_bootstrap::{
    compile, emit_call_coq, emit_coq,
    native::BuildConfig,
    runtime::{
        Config, HeapOptions, HostOp,
        RuntimeEvent::{self, HeapAllocated, HeapFailed, HeapReleased, Observed},
        Value,
    },
    Category, CheckedProgram, IntTy,
};
use std::{collections::BTreeMap, path::PathBuf, process::Command};

fn config() -> Config {
    Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    }
}

fn artifact(source: &str, config: &Config) -> (CheckedProgram, PathBuf) {
    let program = compile(source).unwrap();
    let path = common::directory("typed heap storage")
        .join(format!("program{}", std::env::consts::EXE_SUFFIX));
    let out = program
        .build_native(
            "heap.cappu",
            &path,
            &BuildConfig {
                bindings: config.bindings.clone(),
                ..BuildConfig::default()
            },
        )
        .unwrap();
    (program, out.executable)
}

fn execute(path: &std::path::Path, budget: Option<usize>) -> std::process::Output {
    let mut command = Command::new(path);
    command.args(["--trace-heap", "yes"]);
    if let Some(value) = budget {
        command.args(["--heap-budget", &value.to_string()]);
    }
    command.output().unwrap()
}

fn compare(
    program: &CheckedProgram,
    path: &std::path::Path,
    config: Config,
    budget: Option<usize>,
    expected: &[RuntimeEvent],
) -> cappu_bootstrap::runtime::Outcome {
    let mut events = Vec::new();
    let vm = program
        .run_with_events(
            "main",
            config,
            HeapOptions {
                budget,
                trace: true,
            },
            &mut events,
        )
        .unwrap();
    assert_eq!(events, expected);
    let native = execute(path, budget);
    assert!(
        native.status.success(),
        "{}",
        String::from_utf8_lossy(&native.stderr)
    );
    assert_eq!(String::from_utf8_lossy(&native.stdout).trim(), vm.to_json());
    assert_eq!(
        String::from_utf8_lossy(&native.stderr)
            .lines()
            .collect::<Vec<_>>(),
        expected
            .iter()
            .map(RuntimeEvent::to_string)
            .collect::<Vec<_>>()
    );
    vm
}

fn observed_config() -> Config {
    Config {
        bindings: BTreeMap::from([("observe".into(), HostOp::Observe)]),
        ..Config::default()
    }
}

#[test]
fn vector_growth_is_contiguous_and_keeps_the_order_of_all_nine_values() {
    let config = Config::default();
    let (program, binary) = artifact(include_str!("../examples/vector_storage.cappu"), &config);
    let mut expected = Vec::new();
    for size in [4, 8, 16, 32, 64] {
        expected.push(HeapAllocated { size, align: 4 });
        if size > 4 {
            expected.push(HeapReleased);
        }
    }
    expected.push(HeapReleased);
    assert_eq!(
        compare(&program, &binary, config, None, &expected).value,
        Value::Integer(42, IntTy::U32)
    );
}

#[test]
fn vector_failure_returns_the_input_and_preserves_old_elements() {
    let source = r"
        class Item { number:u32 }
        fn main()->u32 {
            let mut values=vec_new::<Item>();
            match vec_try_push(&mut values,Item{number:21}) {
                Some(first)=>{return first.number + 21 + (vec_len(&values) as u32);},
                None=>{},
            };
            match vec_try_push(&mut values,Item{number:22}) {
                Some(second)=>{
                    match vec_pop(&mut values) {
                        Some(first)=>{return first.number + second.number - 1 + (vec_len(&values) as u32);},
                        None=>{return 0;},
                    };
                },
                None=>{return 0;},
            };
        }
    ";
    let config = Config::default();
    let (program, binary) = artifact(source, &config);
    for (budget, expected) in [
        (0, vec![HeapFailed { size: 4, align: 4 }]),
        (
            1,
            vec![
                HeapAllocated { size: 4, align: 4 },
                HeapFailed { size: 8, align: 4 },
                HeapReleased,
            ],
        ),
    ] {
        assert_eq!(
            compare(&program, &binary, config.clone(), Some(budget), &expected).value,
            Value::Integer(42, IntTy::U32)
        );
    }
}

#[test]
fn vector_cleanup_is_reverse_order_without_double_cleanup_after_pop() {
    let source = r"
        class Item {
            number:u32,
            drop(&mut self) {
                if self.number==1 { let _=heap_reserve::<u8>(); }
                if self.number==2 { let _=heap_reserve::<u32>(); }
                if self.number==3 { let _=heap_reserve::<usize>(); }
            }
        }
        fn main()->u32 {
            let mut v=vec_new::<Item>();
            let _=vec_try_push(&mut v,Item{number:1});
            let _=vec_try_push(&mut v,Item{number:2});
            let _=vec_try_push(&mut v,Item{number:3});
            match vec_pop(&mut v) {
                Some(item)=>{return 39+item.number;},
                None=>{return 0;},
            };
        }
    ";
    let config = Config::default();
    let (program, binary) = artifact(source, &config);
    let events = [
        HeapAllocated { size: 4, align: 4 },
        HeapAllocated { size: 8, align: 4 },
        HeapReleased,
        HeapAllocated { size: 16, align: 4 },
        HeapReleased,
        HeapAllocated {
            size: size_of::<usize>(),
            align: align_of::<usize>(),
        },
        HeapReleased,
        HeapAllocated { size: 4, align: 4 },
        HeapReleased,
        HeapAllocated { size: 1, align: 1 },
        HeapReleased,
        HeapReleased,
    ];
    assert_eq!(
        compare(&program, &binary, config, None, &events).value,
        Value::Integer(42, IntTy::U32)
    );
}

#[test]
fn zero_storage_vector_grows_and_pops_without_backing_bytes() {
    let source = r"
        fn main()->u32 {
            let mut v=vec_new::<void>();
            if vec_len(&v)!=0 {return 0;}
            let _=vec_try_push(&mut v,());
            let _=vec_try_push(&mut v,());
            vec_get_copy(&v,1);
            match vec_pop(&mut v) { Some(_)=>{}, None=>{return 0;} };
            match vec_pop(&mut v) { Some(_)=>{}, None=>{return 0;} };
            match vec_pop(&mut v) { Some(_)=>{return 0;}, None=>{return 42;} };
        }
    ";
    let config = Config::default();
    let (program, binary) = artifact(source, &config);
    assert_eq!(
        compare(&program, &binary, config, Some(0), &[]).value,
        Value::Integer(42, IntTy::U32)
    );
}

#[test]
fn vector_checks_bounds_types_and_conflicting_loans() {
    for (source, code) in [
        ("fn main(){let v=vec_new::<u32>();let _=vec_pop(&v);}", "E2007"),
        ("class Item{n:u32} fn main(){let v=vec_new::<Item>();let _=vec_get_copy(&v,0);}", "E2013"),
        // B5: a vector of linear elements has no implicit drop.
        ("linear concept Live{} class Ticket{} fn main(){let _=vec_new::<Ticket +Live>();}", "E3002"),
        ("fn main(){let mut v=vec_new::<u32>();let view=&v;let _=vec_try_push(&mut v,42);let _=vec_len(view);}", "E3006"),
    ] {
        assert_eq!(compile(source).unwrap_err().code, code, "{source}");
    }
    let source = "fn main()->u32{let mut v=vec_new::<u32>();let _=vec_try_push(&mut v,42);return vec_get_copy(&v,1);}";
    let config = Config::default();
    let (program, binary) = artifact(source, &config);
    let interpreted = program.run("main", config).unwrap_err();
    assert_eq!(interpreted.code, "E4006");
    let native = execute(&binary, None);
    assert_eq!(native.status.code(), Some(3));
    let error = String::from_utf8_lossy(&native.stderr);
    assert!(
        error.contains(&format!(
            ":{}:{}: error[E4006]: vector index out of bounds",
            interpreted.span.line, interpreted.span.column
        )),
        "{error}"
    );
}

#[test]
fn success_and_failure_preserve_the_same_input_and_both_capabilities() {
    let config = config();
    let source = include_str!("../examples/heap_reservation.cappu");
    let (program, path) = artifact(source, &config);
    let size = size_of::<usize>();
    let align = align_of::<usize>();
    let success = compare(
        &program,
        &path,
        config.clone(),
        None,
        &[HeapAllocated { size, align }, HeapReleased],
    );
    let failed = compare(
        &program,
        &path,
        config,
        Some(0),
        &[HeapFailed { size, align }],
    );
    assert_eq!(success.value, Value::Integer(1, IntTy::Usize));
    assert_eq!(failed.value, Value::Integer(0, IntTy::Usize));
    for outcome in [success, failed] {
        assert_eq!(outcome.issued.len(), 1);
        assert_eq!(outcome.issued[0].id, 0);
        assert_eq!(outcome.consumed, [0]);
        assert_eq!(
            outcome.capabilities_consumed,
            [(0, "A".into()), (0, "B".into())]
        );
    }
}

#[test]
fn zero_storage_owns_a_logical_slot_without_allocating_or_dropping_a_payload() {
    let source = "
        extern fn observe(tag:usize);
        class Zero { drop(&mut self) { observe(9); } }
        fn main()->bool {
            let storage=heap_reserve::<Zero>();
            match storage { Some(slot)=>{return true;},None=>{return false;}, };
        }";
    let config = observed_config();
    let (program, path) = artifact(source, &config);
    let outcome = compare(&program, &path, config, Some(0), &[]);
    assert_eq!(outcome.value, Value::Boolean(true));
}

#[test]
fn empty_slot_cleanup_observes_native_size_alignment_and_lexical_order() {
    let source = "
        extern fn observe(tag:usize);
        type Aligned = { prefix:bool, item:usize };
        fn main(){
            { let slot = heap_reserve::<Aligned>(); observe(1); }
            observe(2);
        }";
    let config = observed_config();
    let (program, path) = artifact(source, &config);
    let size = size_of::<usize>() * 2;
    let align = align_of::<usize>();
    compare(
        &program,
        &path,
        config,
        None,
        &[
            HeapAllocated { size, align },
            Observed(1),
            HeapReleased,
            Observed(2),
        ],
    );
}

#[test]
fn replacement_and_partial_moves_release_each_allocation_once() {
    let source = "
        extern fn observe(tag:usize);
        type Pair = { left: Option<HeapSlot<u32>>, right: Option<HeapSlot<u32>> };
        fn drop_value<T: allow drop>(value:T){}
        fn main(){
            let mut pair=Pair{left:heap_reserve::<u32>(),right:heap_reserve::<u32>()};
            let left = pair.left;
            pair=Pair{left:None,right:heap_reserve::<u32>()};
            observe(7);
            drop_value(left);
        }";
    let config = observed_config();
    let (program, path) = artifact(source, &config);
    let a = HeapAllocated { size: 4, align: 4 };
    compare(
        &program,
        &path,
        config,
        None,
        &[
            a.clone(),
            a.clone(),
            a,
            HeapReleased,
            Observed(7),
            HeapReleased,
            HeapReleased,
        ],
    );
}

#[test]
fn failure_budget_counts_physical_successes_and_is_not_restored_by_release() {
    let source = "
        fn main(){
            heap_reserve::<void>();
            heap_reserve::<u32>();
            heap_reserve::<u32>();
        }";
    let config = Config::default();
    let (program, path) = artifact(source, &config);
    compare(
        &program,
        &path,
        config,
        Some(1),
        &[
            HeapAllocated { size: 4, align: 4 },
            HeapReleased,
            HeapFailed { size: 4, align: 4 },
        ],
    );
}

#[test]
fn trap_does_not_execute_language_heap_release() {
    let source = "
        fn main()->i32{
            let held=heap_reserve::<u32>();
            let zero:i32=0; return 1/zero;
        }";
    let config = Config::default();
    let (program, path) = artifact(source, &config);
    let mut events = Vec::new();
    let vm = program
        .run_with_events(
            "main",
            config,
            HeapOptions {
                budget: None,
                trace: true,
            },
            &mut events,
        )
        .unwrap_err();
    assert_eq!(vm.code, "E4010");
    assert_eq!(events, [HeapAllocated { size: 4, align: 4 }]);
    let native = execute(&path, None);
    assert_eq!(native.status.code(), Some(3));
    assert!(native.stdout.is_empty());
    let lines = String::from_utf8_lossy(&native.stderr);
    assert_eq!(lines.lines().next(), Some("heap[allocated:4:4]"));
    assert!(lines.contains(&format!(
        ":{}:{}: error[E4010]:",
        vm.span.line, vm.span.column
    )));
    assert!(!lines.contains("heap[released]"));
}

#[test]
fn layouts_beyond_pointer_difference_range_fail_without_emitting_a_giant_c_type() {
    use std::fmt::Write;
    let mut source = "type Large0 = {v:usize};".to_owned();
    let exponent = usize::BITS - 1 - size_of::<usize>().trailing_zeros();
    for i in 1..=exponent {
        let prior = i - 1;
        write!(source, "type Large{i} = {{a:Large{prior},b:Large{prior}}};").unwrap();
    }
    write!(source, "fn main(){{heap_reserve::<Large{exponent}>();}}").unwrap();
    let config = Config::default();
    let (program, path) = artifact(&source, &config);
    compare(
        &program,
        &path,
        config,
        None,
        &[HeapFailed {
            size: isize::MAX as usize + 1,
            align: align_of::<usize>(),
        }],
    );
}

#[test]
fn descriptors_cannot_be_forged_copied_read_as_payload_or_reused() {
    for (source, code) in [
        ("type HeapSlot<T> = {x:T}; fn main(){}", "E1001"),
        ("fn main(){let f=HeapSlot::<u32>{};}", "E1003"),
        ("fn main(){let _:HeapSlot<u32>=1;}", "E2001"),
        ("fn main(){heap_reserve::<u32>(1);}", "E2012"),
        ("fn main(){heap_reserve();}", "E2012"),
        (
            "fn copy<T:Copy>(p:T){} fn main(){copy(heap_reserve::<u32>());}",
            "E2013",
        ),
        ("fn main(){let x=heap_reserve::<u32>(); x; x;}", "E3001"),
        (
            "fn bad(x:HeapSlot<u32>)->u32{return x.value;} fn main(){}",
            "E2008",
        ),
        (
            "fn f(x:Option<HeapSlot<u32>>){} fn main(){f(heap_reserve::<i32>());}",
            "E2001",
        ),
    ] {
        let error = compile(source).unwrap_err();
        assert_eq!(error.code, code, "{source}: {error:?}");
    }
}

#[test]
fn entry_boundary_rejects_exporting_private_heap_owners() {
    let program =
        compile("fn main()->Option<HeapSlot<u32>>{return heap_reserve::<u32>();}").unwrap();
    let vm = program.run("main", Config::default()).unwrap_err();
    let native = program
        .emit_c11("main", &BTreeMap::new(), "private-heap.cappu")
        .unwrap_err();
    assert_eq!(vm.code, "E4001");
    assert_eq!(native.code, "E4001");
    assert_eq!(native.message, vm.message);
}

#[test]
fn heap_storage_is_an_explicit_boundary_in_both_proof_profiles() {
    for source in [
        include_str!("coq/heap_storage_boundary.cappu"),
        include_str!("coq/heap_owned_boundary.cappu"),
        include_str!("coq/owned_borrow_boundary.cappu"),
        "fn main(){let _: Option<HeapSlot<u32>> = None;}",
        "fn main(){let _: Option<Owned<u32>> = None;}",
    ] {
        compile(source).unwrap();
        for result in [
            emit_coq(source, &BTreeMap::new()),
            emit_call_coq(source, &BTreeMap::new()),
        ] {
            assert_eq!(result.unwrap_err().category, Category::Unsupported);
        }
    }
}

#[test]
fn initialized_heap_preserves_each_original_identity_through_generic_calls() {
    let config = config();
    let source = include_str!("../examples/owned_payload.cappu");
    let (program, path) = artifact(source, &config);
    let size = size_of::<usize>() * 3;
    let align = align_of::<usize>();
    let success = compare(
        &program,
        &path,
        config.clone(),
        Some(1),
        &[HeapAllocated { size, align }, HeapReleased],
    );
    let failed = compare(
        &program,
        &path,
        config,
        Some(0),
        &[HeapFailed { size, align }],
    );
    assert_eq!(success.value, Value::Integer(1, IntTy::Usize));
    assert_eq!(failed.value, Value::Integer(0, IntTy::Usize));
    for outcome in [success, failed] {
        assert_eq!(
            outcome.issued.iter().map(|r| r.id).collect::<Vec<_>>(),
            [0, 1],
        );
        assert_eq!(outcome.consumed, [1, 0]);
        assert_eq!(
            outcome.capabilities_consumed,
            [
                (1, "A".into()),
                (1, "B".into()),
                (0, "A".into()),
                (0, "B".into())
            ]
        );
    }
}

#[test]
fn nested_payloads_clean_inside_out_and_take_transfers_cleanup_to_the_result() {
    let source = r"
        extern fn observe(tag:usize);
        class Item { tag:usize, drop(&mut self) { observe(self.tag); } }

        fn make(slot:HeapSlot<Item>) -> Owned<Item> {
            observe(1);
            return heap_init(slot, Item{tag:2});
        }

        fn outer(slot:HeapSlot<Owned<Item>>, inner:Owned<Item>) {
            let both = heap_init(slot, inner);
        }

        fn main() {
            match heap_reserve::<Item>() {
                Some(first) => {
                    match heap_reserve::<Owned<Item>>() {
                        Some(second) => { outer(second, make(first)); },
                        None => {},
                    };
                },
                None => {},
            };
            match heap_reserve::<Item>() {
                Some(slot) => {
                    let value = owned_into_inner(heap_init(slot, Item{tag:3}));
                    observe(4);
                },
                None => {},
            };
        }";
    let config = observed_config();
    let (program, path) = artifact(source, &config);
    let allocated = HeapAllocated {
        size: size_of::<usize>(),
        align: align_of::<usize>(),
    };
    compare(
        &program,
        &path,
        config,
        Some(3),
        &[
            allocated.clone(),
            allocated.clone(),
            Observed(1),
            Observed(2),
            HeapReleased,
            HeapReleased,
            allocated,
            HeapReleased,
            Observed(4),
            Observed(3),
        ],
    );
}

#[test]
fn zero_sized_payload_cleanup_runs_once_per_owner_without_physical_storage() {
    let source = r"
        extern fn observe(tag:usize);
        class Zero { drop(&mut self) { observe(8); } }
        fn main() {
            match heap_reserve::<Zero>() {
                Some(slot) => { let _ = heap_init(slot, Zero{}); },
                None => { observe(90); },
            };
            match heap_reserve::<Zero>() {
                Some(slot) => {
                    let zero = owned_into_inner(heap_init(slot, Zero{}));
                    observe(7);
                },
                None => { observe(91); },
            };
        }";
    let config = observed_config();
    let (program, path) = artifact(source, &config);
    compare(
        &program,
        &path,
        config,
        Some(0),
        &[Observed(8), Observed(7), Observed(8)],
    );
}

#[test]
fn trap_while_dropping_owned_payload_prevents_release_and_outer_cleanup() {
    let source = r"
        extern fn observe(tag:usize);
        class Item {
            value:i32,
            drop(&mut self) {
                observe(1);
                let _ = 1 / self.value;
            }
        }
        class Outer { drop(&mut self) { observe(2); } }
        fn main() {
            let outer = Outer{};
            match heap_reserve::<Item>() {
                Some(slot) => { let owned = heap_init(slot, Item{value:0}); },
                None => {},
            };
        }";
    let config = observed_config();
    let (program, path) = artifact(source, &config);
    let mut events = Vec::new();
    let vm = program
        .run_with_events(
            "main",
            config,
            HeapOptions {
                trace: true,
                budget: Some(1),
            },
            &mut events,
        )
        .unwrap_err();
    assert_eq!(vm.code, "E4010");
    assert_eq!(events, [HeapAllocated { size: 4, align: 4 }, Observed(1)]);
    let native = execute(&path, Some(1));
    assert_eq!(native.status.code(), Some(3));
    assert!(native.stdout.is_empty());
    let stderr = String::from_utf8_lossy(&native.stderr);
    let lines: Vec<_> = stderr.lines().collect();
    assert_eq!(lines.len(), 3, "{stderr}");
    for (line, event) in lines.iter().zip(events) {
        assert_eq!(*line, event.to_string());
    }
    assert!(lines[2].contains(&format!(
        ":{}:{}: error[E4010]:",
        vm.span.line, vm.span.column
    )));
}

#[test]
fn initialized_descriptors_reject_invalid_transfers_and_incomplete_payloads() {
    for (source, code) in [
        (
            "type Owned<T> = {x:T}; fn main(){owned_into_inner(Owned::<u32>{x:1});}",
            "E2001",
        ),
        ("fn main(){let x=Owned::<u32>{};}", "E1003"),
        (
            "fn f(s:HeapSlot<u32>){ owned_into_inner(s); } fn main(){}",
            "E2001",
        ),
        (
            "fn f(s:HeapSlot<u32>, v:i32){ heap_init(s, v); } fn main(){}",
            "E2001",
        ),
        (
            "fn f(s:HeapSlot<u32>){ heap_init(s, 1); heap_init(s, 2); } fn main(){}",
            "E3001",
        ),
        (
            "fn f(o:Owned<u32>){ owned_into_inner(o); owned_into_inner(o); } fn main(){}",
            "E3001",
        ),
        (
            "fn f(o:Owned<u32>)->u32{return o.payload;} fn main(){}",
            "E2008",
        ),
        (
            "fn copy<T:Copy>(p:T){} fn f(o:Owned<u32>){copy(o);} fn main(){}",
            "E2013",
        ),
        (
            "linear concept Live {} class Ticket {}
             extern fn issue()->Ticket +Live; extern fn release(t:Ticket ~Live);
             type Pair = { ticket:Ticket +Live, count:u32 };
             fn main() {
                 match heap_reserve::<Pair>() {
                     Some(s) => {
                         let pair=Pair{ticket:issue(), count:1};
                         release(pair.ticket);
                         heap_init(s,pair);
                     },
                     None => {},
                 };
             }",
            "E3001",
        ),
        (include_str!("acceptance/owned_payload_leak.cappu"), "E3002"),
    ] {
        let error = compile(source).unwrap_err();
        assert_eq!(error.code, code, "{source}: {error:?}");
    }
    let program = compile(
        r"
        fn main()->Option<Owned<u32>> {
            match heap_reserve::<u32>() {
                Some(slot) => { return Some(heap_init(slot, 1)); },
                None => { return None; },
            };
        }
    ",
    )
    .unwrap();
    let vm = program.run("main", Config::default()).unwrap_err();
    let native = program
        .emit_c11("main", &BTreeMap::new(), "private-owned.cappu")
        .unwrap_err();
    assert_eq!(vm.code, "E4001");
    assert_eq!(native.code, "E4001");
    assert_eq!(native.message, vm.message);
}

#[test]
fn borrowed_owner_exchange_preserves_the_old_payload_and_restores_storage() {
    let source = r"
        linear concept A {}
        linear concept B {}
        class Ticket {}
        extern fn issue() -> Ticket +A +B;
        extern fn release(ticket: Ticket ~A ~B);

        fn exchange<T>(slot: &mut Owned<T>, incoming: Owned<T>) -> Owned<T>
            ensures ownership { return.payload <- slot.payload; slot.payload <- incoming.payload; }
        {
            return replace(slot, incoming);
        }

        fn main() {
            match heap_reserve::<Option<Ticket +A +B>>() {
                Some(first) => {
                    match heap_reserve::<Option<Ticket +A +B>>() {
                        Some(second) => {
                            let mut slot = heap_init(first, None);
                            let incoming = heap_init(second, Some(issue()));
                            let old = exchange(&mut slot, incoming);
                            match owned_into_inner(old) {
                                Some(ticket) => { release(ticket); },
                                None => {},
                            };
                            match owned_into_inner(slot) {
                                Some(ticket) => { release(ticket); },
                                None => {},
                            };
                        },
                        None => {},
                    };
                },
                None => {},
            };
        }";
    let config = config();
    let (program, path) = artifact(source, &config);
    let allocated = HeapAllocated {
        size: size_of::<usize>() * 2,
        align: align_of::<usize>(),
    };
    let outcome = compare(
        &program,
        &path,
        config,
        Some(2),
        &[allocated.clone(), allocated, HeapReleased, HeapReleased],
    );
    assert_eq!(outcome.issued.len(), 1);
    assert_eq!(
        outcome.capabilities_consumed,
        [(0, "A".into()), (0, "B".into())]
    );
}

#[test]
fn user_defined_owned_takes_precedence_without_forging_a_heap_owner() {
    let source = r"
        type Owned<T> = { value:T };
        fn main()->u32 {
            let label:Owned<u32> = Owned::<u32>{value:7};
            match heap_reserve::<u32>() {
                Some(slot) => { return owned_into_inner(heap_init(slot, label.value)); },
                None => { return label.value; },
            };
        }";
    let config = Config::default();
    let (program, path) = artifact(source, &config);
    let outcome = compare(
        &program,
        &path,
        config,
        Some(1),
        &[HeapAllocated { size: 4, align: 4 }, HeapReleased],
    );
    assert_eq!(outcome.value, Value::Integer(7, IntTy::U32));
}

#[test]
fn a_nested_public_borrow_updates_the_real_heap_and_ends_before_extraction() {
    let source = include_str!("../examples/owned_borrows.cappu");
    let config = Config::default();
    let (program, path) = artifact(source, &config);
    let layout = HeapAllocated {
        size: size_of::<usize>() * 2,
        align: align_of::<usize>(),
    };
    let success = compare(
        &program,
        &path,
        config.clone(),
        Some(2),
        &[layout.clone(), layout.clone(), HeapReleased, HeapReleased],
    );
    assert_eq!(success.value, Value::Integer(58, IntTy::Usize));
    let failure = compare(
        &program,
        &path,
        config,
        Some(1),
        &[
            layout,
            HeapFailed {
                size: size_of::<usize>() * 2,
                align: align_of::<usize>(),
            },
            HeapReleased,
        ],
    );
    assert_eq!(failure.value, Value::Integer(0, IntTy::Usize));
}

#[test]
fn replacing_a_complete_heap_payload_transfers_the_original_linear_ticket() {
    let source = r"
        linear concept A {}
        linear concept B {}
        class Ticket {}
        extern fn issue() -> Ticket +A +B;
        extern fn release(ticket: Ticket ~A ~B);

        fn view<T>(owner: &mut Owned<T>) -> &mut T
            ensures borrows { return <- owner.payload; }
        { return owned_borrow_mut(owner); }

        fn main() {
            match heap_reserve::<Ticket +A +B>() {
                Some(slot) => {
                    let mut owner = heap_init(slot, issue());
                    let old = replace(view(&mut owner), issue());
                    release(old);
                    release(owned_into_inner(owner));
                },
                None => {},
            };
        }";
    let config = config();
    let (program, path) = artifact(source, &config);
    let outcome = compare(
        &program,
        &path,
        config,
        Some(1),
        &[
            HeapAllocated {
                size: size_of::<usize>(),
                align: align_of::<usize>(),
            },
            HeapReleased,
        ],
    );
    assert_eq!(outcome.consumed, [0, 1]);
    assert_eq!(
        outcome.capabilities_consumed,
        [
            (0, "A".into()),
            (0, "B".into()),
            (1, "A".into()),
            (1, "B".into())
        ],
    );
}

#[test]
fn heap_borrow_conflicts_cover_ancestors_and_publicly_returned_loans() {
    for (source, code) in [
        (
            include_str!("acceptance/owned_borrow_live_take.cappu"),
            "E3006",
        ),
        (
            r"
            fn bad(o: Owned<i32>) {
                let p = owned_borrow(&o);
                let _ = o;
                let _ = *p;
            }
            fn main(){}
        ",
            "E3006",
        ),
        (
            r"
            fn bad(old: Owned<i32>, new: Owned<i32>) -> i32 {
                let mut owner = old;
                let p = owned_borrow(&owner);
                owner = new;
                return *p;
            }
            fn main(){}
        ",
            "E3006",
        ),
        (
            r"
            type Box = { value: Owned<i32> };
            fn view(p: &Box) -> &i32 ensures borrows { return <- p.value.payload; }
            { return owned_borrow(&p.value); }
            fn bad(o: Box) -> i32 {
                let p = view(&o);
                let value = owned_into_inner(o.value);
                return *p + value;
            }
            fn main(){}
        ",
            "E3006",
        ),
        (
            r"
            fn bad(o: Owned<i32>) -> i32 {
                let mut owner = o;
                let p = owned_borrow_mut(&mut owner);
                let q = owned_borrow(&owner);
                return *p + *q;
            }
            fn main(){}
        ",
            "E3006",
        ),
        (
            r"
            fn consume(p:&i32, n:i32)->i32{return *p+n;}
            fn bad(o:Owned<i32>)->i32{
                return consume(owned_borrow(&o),owned_into_inner(o));
            }
            fn main(){}
        ",
            "E3006",
        ),
        (
            r"
            fn bad(o:&Owned<i32>) {
                let p = owned_borrow(o);
                *p = 9;
            }
            fn main(){}
        ",
            "E2007",
        ),
        (
            r"
            fn bad(o:&Owned<i32>){ let _ = owned_borrow_mut(o); }
            fn main(){}
        ",
            "E2007",
        ),
        (
            r"
            linear concept Live {}
            class Ticket {}
            fn bad(o:&Owned<Ticket +Live>) -> Ticket +Live {
                return *owned_borrow(o);
            }
            fn main(){}
        ",
            "E3005",
        ),
    ] {
        let error = compile(source).unwrap_err();
        assert_eq!(error.code, code, "{source}: {error:?}");
    }
}

#[test]
fn a_heap_return_borrow_must_match_the_exact_public_source() {
    for (source, code) in [
        (
            r"
            fn bad(left:&Owned<i32>,right:&Owned<i32>)->&i32
                ensures borrows { return <- left.payload; }
            { return owned_borrow(right); }
            fn main(){}
        ",
            "E3010",
        ),
        (
            r"
            fn bad(input:&Owned<i32>,local:Owned<i32>)->&i32
                ensures borrows { return <- input.payload; }
            { return owned_borrow(&local); }
            fn main(){}
        ",
            "E3010",
        ),
        (
            r"
            type Pair = {x:i32,y:i32};
            fn bad(owner:&Owned<Pair>)->&i32
                ensures borrows { return <- owner.payload.x; }
            { let pair=owned_borrow(owner); return &pair.y; }
            fn main(){}
        ",
            "E3010",
        ),
        (
            r"
            fn bad(o:&HeapSlot<i32>){ let _ = owned_borrow(o); }
            fn main(){}
        ",
            "E2001",
        ),
        (
            r"
            fn bad(o:&Owned<void>){ let _ = owned_borrow(o); }
            fn main(){}
        ",
            "E0002",
        ),
        (
            r"
            fn view<T>(o:&Owned<T>)->&T ensures borrows { return <- o.payload; }
            { return owned_borrow(o); }
            fn bad(o:&Owned<void>) { let _ = view(o); }
            fn main(){}
        ",
            "E0002",
        ),
    ] {
        let error = compile(source).unwrap_err();
        assert_eq!(error.code, code, "{source}: {error:?}");
    }
}

#[test]
fn copy_updates_through_a_heap_borrow_preserve_ownership_at_loop_and_branch_joins() {
    let source = r"
        fn update(owner: Owned<i32>, n: usize, flag: bool) -> i32 {
            let mut current = owner;
            if flag {
                let payload = owned_borrow_mut(&mut current);
                *payload = *payload + 2;
            }
            let mut i: usize = 0;
            while i < n {
                let payload = owned_borrow_mut(&mut current);
                *payload = *payload + 1;
                i = i + 1;
            }
            return owned_into_inner(current);
        }
        fn main() -> i32 {
            match heap_reserve::<i32>() {
                Some(s) => { return update(heap_init(s, 7), 3, true); },
                None => { return 0; },
            };
        }";
    let config = Config::default();
    let (program, path) = artifact(source, &config);
    let outcome = compare(
        &program,
        &path,
        config,
        Some(1),
        &[HeapAllocated { size: 4, align: 4 }, HeapReleased],
    );
    assert_eq!(outcome.value, Value::Integer(12, IntTy::I32));
}
