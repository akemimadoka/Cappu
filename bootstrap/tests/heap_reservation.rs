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
    let path = common::directory("typed heap reservation")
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
            match storage { Some(slot)=>{return true;},None=>{return false;}, }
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
        struct Aligned { prefix:bool, item:usize }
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
        struct Pair { left: Option<HeapSlot<u32>>, right: Option<HeapSlot<u32>> }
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
    let mut source = "struct Large0{v:usize}".to_owned();
    let exponent = usize::BITS - 1 - size_of::<usize>().trailing_zeros();
    for i in 1..=exponent {
        let prior = i - 1;
        write!(source, "struct Large{i}{{a:Large{prior},b:Large{prior}}}").unwrap();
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
        ("struct HeapSlot<T>{x:T} fn main(){}", "E1001"),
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
        "fn main(){let _: Option<HeapSlot<u32>> = None;}",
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
