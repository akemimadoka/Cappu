mod common;

use cappu_bootstrap::{
    compile, emit_call_coq, emit_coq,
    native::BuildConfig,
    runtime::{Config, HeapOptions, HostOp, Outcome, RuntimeEvent, Value},
    Category, IntTy,
};
use std::{collections::BTreeMap, process::Command};

fn parity(source: &str, config: Config, events: &[RuntimeEvent]) -> (Outcome, String) {
    let program = compile(source).unwrap();
    let mut vm_events = Vec::new();
    let result = program
        .run_with_events(
            "main",
            config.clone(),
            HeapOptions {
                trace: true,
                budget: None,
            },
            &mut vm_events,
        )
        .unwrap();
    assert_eq!(vm_events, events);
    let artifact = common::directory("untagged unions")
        .join(format!("native{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "union.cappu",
            &artifact,
            &BuildConfig {
                bindings: config.bindings,
                ..BuildConfig::default()
            },
        )
        .unwrap();
    let native = Command::new(&artifact)
        .args(["--trace-heap", "yes"])
        .output()
        .unwrap();
    assert!(
        native.status.success(),
        "{}",
        String::from_utf8_lossy(&native.stderr)
    );
    assert_eq!(
        String::from_utf8(native.stdout).unwrap().trim(),
        result.to_json()
    );
    let stderr = String::from_utf8(native.stderr).unwrap();
    let native_events: Vec<_> = stderr.lines().collect();
    assert_eq!(
        native_events,
        events.iter().map(ToString::to_string).collect::<Vec<_>>()
    );
    (
        result,
        std::fs::read_to_string(artifact.with_extension("c")).unwrap(),
    )
}

#[test]
fn take_and_reinitialize_a_union_preserves_the_original_ticket() {
    let source = include_str!("../examples/untagged_union.cappu");
    let config = Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    };
    let (result, native) = parity(source, config, &[]);
    assert_eq!(result.value, Value::Integer(42, IntTy::Usize));
    assert_eq!(result.issued[0].id, 0);
    assert_eq!(result.consumed, [0]);
    assert_eq!(result.capabilities_consumed, [(0, "Live".into())]);
    assert!(native.contains("typedef union {"));
}

#[test]
fn native_union_uses_maximum_member_layout_and_offset_zero() {
    let source = r"
        type Aligned = { flag: bool, code: usize };
        type Payload = union { small: u32, nested: Aligned, empty: void };
        fn main() -> usize {
            let mut v = Payload { empty: () };
            v.nested = Aligned { flag:true, code:13 };
            let answer = v.nested.code;
            match heap_reserve::<Payload>() {
                Some(slot) => { let _ = heap_init(slot, v); },
                None => {},
            };
            return answer;
        }";
    let word = size_of::<usize>();
    let (result, native) = parity(
        source,
        Config::default(),
        &[
            RuntimeEvent::HeapAllocated {
                size: 2 * word,
                align: align_of::<usize>(),
            },
            RuntimeEvent::HeapReleased,
        ],
    );
    assert_eq!(result.value, Value::Integer(13, IntTy::Usize));
    let union = native.split_once("typedef union {").unwrap().1;
    let (declaration, suffix) = union.split_once('}').unwrap();
    assert_eq!(
        declaration
            .lines()
            .filter(|line| line.trim_end().ends_with(';'))
            .count(),
        2
    );
    assert!(!declaration.contains("tag"));
    let name = suffix.split_once(';').unwrap().0.trim();
    for member in ["f0", "f1"] {
        assert!(native.contains(&format!("offsetof({name}, {member}) == 0")));
    }
}

#[test]
fn a_byte_tag_and_untagged_payload_use_the_explicit_c11_layout() {
    let (result, native) = parity(
        include_str!("../examples/byte_tags.cappu"),
        Config::default(),
        &[],
    );
    assert_eq!(result.value, Value::Integer(42, IntTy::U32));
    let record = native
        .split("typedef struct {")
        .skip(1)
        .find_map(|declaration| {
            let (fields, rest) = declaration.split_once('}')?;
            (fields.lines().any(|l| l.contains(" f0;"))
                && fields.lines().any(|l| l.contains(" f1;")))
            .then(|| rest.split_once(';').unwrap().0.trim())
        })
        .unwrap();
    assert!(native.contains(&format!("sizeof({record}) == 8")));
    assert!(native.contains(&format!("_Alignof({record}) == 4")));
    assert!(native.contains(&format!("offsetof({record}, f0) == 0")));
    assert!(native.contains(&format!("offsetof({record}, f1) == 4")));
}

#[test]
fn switches_across_branches_and_loop_backedges_preserve_selected_members() {
    let source = r"
        type Choice<T> = union { left:T, right:T };
        fn select(flag:bool)->u32 {
            let mut value = Choice::<u32>{left:0};
            if flag { value.right=2; } else { value.left=3; }
            value.left=11;
            let mut i:usize=0;
            while i<3 {
                value.right=value.left+1;
                value.left=value.right;
                i=i+1;
            }
            return value.left;
        }
        fn main()->u32 { return select(false)+select(true); }";
    let (result, _) = parity(source, Config::default(), &[]);
    assert_eq!(result.value, Value::Integer(28, IntTy::U32));
}

#[test]
fn opaque_writes_erase_active_facts_but_writing_through_a_proven_member_keeps_them() {
    let source = r"
        type U = union { x:i32,y:i32 };
        fn bump(p:&mut i32){*p=*p+1;}
        fn identity(p:&U)->&U ensures borrows {return <- p;} {return p;}
        fn choose(p:&mut U)->i32 { p.y=25; return p.y; }
        fn main()->i32 {
            let mut value=U{x:11};
            bump(&mut value.x);
            let before=identity(&value).x;
            return before+choose(&mut value);
        }";
    let (result, _) = parity(source, Config::default(), &[]);
    assert_eq!(result.value, Value::Integer(37, IntTy::I32));
    let source = r"
        type U = union { x:i32,y:i32 };
        fn switch(p:&mut U){p.y=11;}
        fn main()->i32 { let mut value=U{x:2}; switch(&mut value); return value.x; }
    ";
    assert_eq!(compile(source).unwrap_err().code, "E3013");
}

#[test]
fn inactive_or_unknown_members_have_no_proof_even_with_the_same_type() {
    for source in [
        include_str!("acceptance/union_wrong_member.cappu"),
        "type U = union { x:i32,y:i32 }; fn main()->i32{return U{x:3}.y;}",
        "type U = union { x:i32,y:i32 }; fn read(v:U)->i32{return v.x;} fn main(){}",
        r"type U = union {x:i32,y:i32};
          fn read(flag:bool)->i32 {
            let mut v=U{x:0}; if flag { v.y=1; } return v.x;
          }
          fn main(){}",
    ] {
        assert_eq!(compile(source).unwrap_err().code, "E3013", "{source}");
    }
}

#[test]
fn construction_and_storage_reject_invalid_union_operations() {
    let preamble = "linear concept Live {} class Ticket {}
        extern fn issue()->Ticket +Live; extern fn release(t:Ticket ~Live);
        type Slot = union {t:Ticket +Live,n:i32};";
    for (body, code) in [
        ("fn main(){let _=Slot{};}", "E2008"),
        ("fn main(){let _=Slot{t:issue(),n:0};}", "E2008"),
        ("fn main(){let mut v=Slot{t:issue()}; v.n=1;}", "E3002"),
        (
            "fn main(){let v=Slot{t:issue()}; release(v.t); release(v.t);}",
            "E3013",
        ),
        ("fn main(){let mut v=Slot{n:0}; v.t=issue();}", "E3002"),
        ("fn main(){let v=Slot{n:0}; v.n=1;}", "E2007"),
        ("fn bad(p:Slot){} fn main(){}", "E0002"),
    ] {
        let source = format!("{preamble}\n{body}");
        assert_eq!(compile(&source).unwrap_err().code, code, "{source}");
    }
    assert_eq!(
        compile("type U = {x:i32}; type W = union {x:i32}; fn f(a:U){} fn main(){f(W{x:3});}")
            .unwrap_err()
            .code,
        "E2001",
    );
}

#[test]
fn overlapping_borrows_lock_the_whole_union() {
    for source in [
        include_str!("acceptance/union_switch_live_borrow.cappu"),
        r"type Pair = {x:i32,y:i32}; type Choice = union {p:Pair,n:i32};
          fn main()->i32{
            let mut value=Choice{p:Pair{x:1,y:2}};
            let first=&mut value.p.x;
            let second=&mut value.p.y;
            return *first+*second;
          }",
    ] {
        assert_eq!(compile(source).unwrap_err().code, "E3006", "{source}");
    }
}

#[test]
fn layouts_requiring_dynamic_cleanup_and_entry_serialization_report_boundaries() {
    for source in [
        "class T { drop(&mut self) {} } type U = union { t:T, n:i32 }; fn take(u:U){} fn main(){}",
        "type U = union { t:Owned<i32>, n:i32 }; fn main(){let _=U{n:1};}",
        "type Slot<T> = union {item:T, n:i32}; fn main(){heap_reserve::<Slot<Owned<i32>>>();}",
    ] {
        assert_eq!(compile(source).unwrap_err().code, "E0002", "{source}");
    }
    for source in [
        "type U = union {x:i32,y:i32}; fn main()->U {return U{x:3};}",
        "type U = union {x:i32,y:i32}; fn main()->Option<U> {return Some(U{x:3});}",
    ] {
        let program = compile(source).unwrap();
        assert_eq!(
            program.run("main", Config::default()).unwrap_err().code,
            "E4001"
        );
        assert_eq!(
            program
                .emit_c11("main", &BTreeMap::new(), "union.cappu")
                .unwrap_err()
                .code,
            "E4001"
        );
    }
    let boundary = include_str!("coq/untagged_union_boundary.cappu");
    compile(boundary).unwrap();
    for result in [
        emit_coq(boundary, &BTreeMap::new()),
        emit_call_coq(boundary, &BTreeMap::new()),
    ] {
        assert_eq!(result.unwrap_err().category, Category::Unsupported);
    }
}
