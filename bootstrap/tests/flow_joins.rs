mod common;

use cappu_bootstrap::{compile, native::BuildConfig, runtime::Value, IntTy};
use std::process::Command;

fn parity(source: &str, expected: i128) {
    let program = compile(source).unwrap();
    let vm = program.run("main", Default::default()).unwrap();
    assert_eq!(vm.value, Value::Integer(expected, IntTy::I32));
    let binary =
        common::directory("flow joins").join(format!("program{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native("flow.cappu", &binary, &BuildConfig::default())
        .unwrap();
    let native = Command::new(binary).output().unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(String::from_utf8_lossy(&native.stdout).trim(), vm.to_json());
}

#[test]
fn affine_option_cases_join_after_conditional_assignment_and_replace() {
    for update in [
        "value=Some(items);",
        "let _=replace(&mut value,Some(items));",
    ] {
        parity(
            &format!(
                "fn choose(flag:bool)->i32 {{
                    let mut value:Option<Vec<u8>>=None;
                    if flag {{
                        let mut items=vec_new::<u8>();
                        let _=vec_try_push(&mut items,42);
                        {update}
                    }}
                    match value {{
                        Some(items)=>{{return vec_len(&items) as i32;}},
                        None=>{{return 7;}},
                    }};
                }}
                fn main()->i32 {{return choose(false)+choose(true);}}"
            ),
            8,
        );
    }
}

#[test]
fn affine_option_cases_stabilize_after_zero_and_multiple_iterations() {
    for update in [
        "value=Some(items);",
        "let _=replace(&mut value,Some(items));",
    ] {
        parity(
            &format!(
                "fn count(n:i32)->i32 {{
                    let mut value:Option<Vec<u8>>=None;
                    let mut i=0;
                    while i<n {{
                        let mut items=vec_new::<u8>();
                        let _=vec_try_push(&mut items,i as u8);
                        {update}
                        i=i+1;
                    }}
                    match value {{
                        Some(items)=>{{return vec_len(&items) as i32;}},
                        None=>{{return 7;}},
                    }};
                }}
                fn main()->i32 {{return count(0)+count(3);}}"
            ),
            8,
        );
    }
}

#[test]
fn nested_optional_heap_payloads_join_without_losing_initialization() {
    parity(
        "fn count(n:i32)->i32 {
            let mut value:Option<Owned<Option<i32>>>=None;
            let mut i=0;
            while i<n {
                match heap_reserve::<Option<i32>>() {
                    Some(slot)=>{value=Some(heap_init(slot,Some(i)));},
                    None=>{return 0;},
                };
                i=i+1;
            }
            match value {
                Some(owner)=>{match owned_into_inner(owner) {
                    Some(number)=>{return number;},None=>{return 0;},
                };},
                None=>{return 9;},
            };
        }
        fn main()->i32 {return count(0)+count(3);}",
        11,
    );
}

#[test]
fn different_optional_cases_inside_heap_owners_join_across_branches() {
    parity(
        "fn choose(flag:bool)->i32 {
            let mut value:Option<Owned<Option<i32>>>=None;
            match heap_reserve::<Option<i32>>() {
                Some(slot)=>{
                    if flag {value=Some(heap_init(slot,Some(42)));}
                    else {value=Some(heap_init(slot,None));}
                },
                None=>{return 0;},
            };
            match value {
                Some(owner)=>{match owned_into_inner(owner) {
                    Some(number)=>{return number;},None=>{return 9;},
                };},
                None=>{return 0;},
            };
        }
        fn main()->i32 {return choose(false)+choose(true);}",
        51,
    );
}

#[test]
fn loop_body_is_rechecked_when_the_backedge_admits_another_union_member() {
    let error = compile(
        "type Choice = union {x:i32,y:i32}; fn main()->i32 {
            let mut value=Choice{x:1};let mut i=0;
            while i<2 {let previous=value.x;value.y=previous;i=i+1;}
            return 0;
        }",
    )
    .unwrap_err();
    assert_eq!(error.code, "E3013", "{error:?}");
}

#[test]
fn loop_joins_do_not_restore_a_moved_field_in_an_affine_payload() {
    let error = compile(
        "class Item{number:i32}
        type Pair = {first:Item,second:Item};
        type Choice = union {pair:Pair,other:Item};
        fn main(){
            let mut value=Choice{pair:Pair{first:Item{number:1},second:Item{number:2}}};
            let mut i=0;
            while i<2 {let moved=value.pair.first;i=i+1;}
        }",
    )
    .unwrap_err();
    assert_eq!(error.code, "E3001", "{error:?}");
}

#[test]
fn loop_backedges_preserve_input_consumption_obligations() {
    let error = compile(
        "linear concept Live{} class Ticket{}
        extern fn release(ticket:Ticket ~Live);
        fn bad(ticket:Ticket +Live,n:i32)
        ensures ownership {consume ticket ~Live;}
        {let mut i=0;while i<n {release(ticket);i=i+1;}}
        fn main(){}",
    )
    .unwrap_err();
    assert_eq!(error.code, "E3003", "{error:?}");
}

#[test]
fn joining_option_payloads_cannot_swap_two_input_identities() {
    let error = compile(
        "linear concept Live{} class Ticket{}
        type Pair = {left:Option<Ticket +Live>,right:Option<Ticket +Live>};
        fn bad(left:Ticket +Live,right:Ticket +Live,flag:bool)->Pair
        ensures ownership {return.left.Some <- left;return.right.Some <- right;}
        {
            let mut pair=Pair{left:Some(left),right:Some(right)};
            if flag {
                let first=replace(&mut pair.left,None);
                let second=replace(&mut pair.right,None);
                let _=replace(&mut pair.left,second);
                let _=replace(&mut pair.right,first);
            }
            return pair;
        }
        fn main(){}",
    )
    .unwrap_err();
    assert_eq!(error.code, "E3003", "{error:?}");
}
