//! R09 borrowed match: `match &v` / `match &mut v` on tagged classes.
mod common;

use cappu_bootstrap::{
    compile,
    native::BuildConfig,
    runtime::{Config, HostOp, Value},
    Category, IntTy,
};
use std::{collections::BTreeMap, fs, path::Path, process::Command};

const SHAPE: &str = "
type Pair = { left: u32, right: u32 };
type Payload = union { number: u32, pair: Pair, none: void };
class Shape {
    priv tag: u8,
    priv payload: Payload,
    invariant((self.tag == 0 && active(self.payload.number))
        || (self.tag == 1 && active(self.payload.pair))
        || (self.tag == 2 && active(self.payload.none)))
    pub match { Number: number, Both: pair, Empty: none }
}
fn number(n: u32) -> Shape { return Shape { tag: 0, payload: Payload { number: n } }; }
fn both(a: u32, b: u32) -> Shape {
    return Shape { tag: 1, payload: Payload { pair: Pair { left: a, right: b } } };
}
fn sum(shape: &Shape) -> u32 {
    match &*shape {
        Number(n) => { return *n; },
        Both(p) => { return p.left + p.right; },
        Empty => { return 0; },
    };
}
fn bump(shape: &mut Shape) {
    match &mut *shape {
        Number(n) => { *n = *n + 1; },
        Both(p) => { p.left = p.left + 10; },
        _ => {},
    };
}
";

const TICKET: &str = "
linear concept Live {}
class Ticket {}
class Item { count: u32 }
extern fn issue() -> Ticket +Live;
extern fn release(t: Ticket ~Live);
type Slot = union { held: Ticket +Live, item: Item };
class Holder {
    priv tag: u8,
    priv payload: Slot,
    invariant((self.tag == 0 && active(self.payload.held))
        || (self.tag == 1 && active(self.payload.item)))
    pub match { Held: held, Stored: item }
}
";

fn ticket_config() -> Config {
    Config {
        bindings: BTreeMap::from([
            ("issue".into(), HostOp::Issue),
            ("release".into(), HostOp::Consume),
        ]),
        ..Config::default()
    }
}

/// Run the interpreter and an actual native binary; both must agree.
fn parity(source: &str, config: Config) -> Value {
    let program = compile(source).unwrap();
    let expected = program.run("main", config.clone()).unwrap();
    let artifact =
        common::directory("borrowed match").join(format!("native{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native(
            "borrowed_match.cappu",
            &artifact,
            &BuildConfig {
                bindings: config.bindings,
                ..BuildConfig::default()
            },
        )
        .unwrap();
    let native = Command::new(&artifact).output().unwrap();
    assert!(
        native.status.success(),
        "{}",
        String::from_utf8_lossy(&native.stderr)
    );
    assert_eq!(
        String::from_utf8(native.stdout).unwrap().trim(),
        expected.to_json()
    );
    expected.value
}

fn rejects(source: &str, category: Category, code: &str) {
    let Err(error) = compile(source) else {
        panic!("accepted a rejected program");
    };
    assert_eq!((error.category, error.code), (category, code), "{error:?}");
}

fn shape(main: &str) -> String {
    format!("{SHAPE}{main}")
}

#[test]
fn the_fixed_example_views_updates_and_keeps_linear_ownership() {
    let source = include_str!("../examples/borrowed_match.cappu");
    let program = compile(source).unwrap();
    let outcome = program.run("main", ticket_config()).unwrap();
    assert_eq!(outcome.value, Value::Integer(42, IntTy::U32));
    assert_eq!(outcome.consumed, vec![0]);
    assert_eq!(
        parity(source, ticket_config()),
        Value::Integer(42, IntTy::U32)
    );
}

#[test]
fn views_work_through_parameters_locals_fields_and_loops() {
    let source = shape(
        "
type Two = { first: Shape, second: Shape };
fn main() -> u32 {
    let mut a = number(4);
    let b = both(5, 6);
    bump(&mut a);
    let mut total = sum(&a) + sum(&b);
    match &mut a {
        Number(n) => { *n = 20; },
        _ => {},
    };
    match &a {
        Number(n) => { total = total + *n; },
        _ => {},
    };
    let mut two = Two { first: number(0), second: both(1, 2) };
    let mut round: u32 = 0;
    while round < 5 {
        match &mut two.first {
            Number(n) => { *n = *n + 2; },
            _ => {},
        };
        round = round + 1;
    }
    let view = &mut two;
    match &mut view.second {
        Both(p) => { p.right = 100; },
        _ => {},
    };
    return total + sum(&two.first) + sum(&two.second);
}",
    );
    // 5 + 11 + 20, then 10 from the loop and 1 + 100 from the reborrow.
    assert_eq!(
        parity(&source, Config::default()),
        Value::Integer(147, IntTy::U32)
    );
}

#[test]
fn a_live_binding_borrows_the_whole_variant() {
    for body in [
        "let mut a = number(1); match &a { Number(n) => { a = number(2); return *n; }, _ => { return 0; } };",
        "let mut a = number(1); match &mut a { Number(n) => { let t = a.tag; *n = 2; return 0; }, _ => { return 1; } };",
        "let mut a = number(1); match &mut a { Number(n) => { let s = sum(&a); *n = 2; return s; }, _ => { return 1; } };",
        "let mut a = number(1); match &mut a { Number(n) => { let m = &mut a; *n = 2; bump(m); return 0; }, _ => { return 1; } };",
    ] {
        rejects(
            &shape(&format!("fn main() -> u32 {{ {body} }}")),
            Category::InvalidProgram,
            "E3006",
        );
    }
    // Once the binding is dead, the same arm may use the variant again.
    let source = shape(
        "fn main() -> u32 { let mut a = number(1); match &mut a { Number(n) => { *n = 2; bump(&mut a); return sum(&a); }, _ => { return 1; } }; }",
    );
    assert_eq!(
        parity(&source, Config::default()),
        Value::Integer(3, IntTy::U32)
    );
}

#[test]
fn shared_bindings_are_read_only_and_exclusive_ones_need_a_mutable_owner() {
    rejects(
        &shape("fn main() -> u32 { let mut a = number(1); match &a { Number(n) => { *n = 2; }, _ => {} }; return 0; }"),
        Category::InvalidProgram,
        "E2007",
    );
    rejects(
        &shape("fn main() -> u32 { let a = number(1); match &mut a { Number(n) => { *n = 2; }, _ => {} }; return 0; }"),
        Category::InvalidProgram,
        "E2007",
    );
    rejects(
        &shape("fn read(s: &Shape) { match &mut *s { Number(n) => { *n = 2; }, _ => {} }; } fn main() {}"),
        Category::InvalidProgram,
        "E2007",
    );
}

#[test]
fn borrowed_payloads_are_not_moved_out() {
    rejects(
        &format!("{TICKET}fn peek(h: &Holder) -> Item {{ match &*h {{ Stored(item) => {{ return *item; }}, Held(_) => {{ return Item {{ count: 0 }}; }} }}; }} fn main() {{}}"),
        Category::InvalidProgram,
        "E3005",
    );
    rejects(
        &format!("{TICKET}fn main() {{ let mut h = Holder {{ tag: 0, payload: Slot {{ held: issue() }} }}; match &mut h {{ Held(t) => {{ release(*t); }}, Stored(_) => {{}} }}; }}"),
        Category::Unsupported,
        "E0002",
    );
    // A view does not discharge the linear payload; the owner still must.
    rejects(
        &format!("{TICKET}fn main() {{ let h = Holder {{ tag: 0, payload: Slot {{ held: issue() }} }}; match &h {{ Held(_) => {{}}, Stored(_) => {{}} }}; }}"),
        Category::InvalidProgram,
        "E3002",
    );
    let source = format!(
        "{TICKET}fn main() -> u32 {{
    let h = Holder {{ tag: 0, payload: Slot {{ held: issue() }} }};
    let mut s = Holder {{ tag: 1, payload: Slot {{ item: Item {{ count: 40 }} }} }};
    match &mut s {{ Stored(item) => {{ item.count = item.count + 2; }}, Held(_) => {{}} }};
    match &h {{ Held(_) => {{}}, Stored(_) => {{}} }};
    match h {{ Held(t) => {{ release(t); }}, Stored(_) => {{}} }};
    match s {{ Stored(item) => {{ return item.count; }}, Held(t) => {{ release(t); return 0; }} }};
}}"
    );
    assert_eq!(
        parity(&source, ticket_config()),
        Value::Integer(42, IntTy::U32)
    );
}

#[test]
fn bindings_carry_the_selected_payload_as_their_source() {
    // The binding is exactly the declared source path through the payload.
    let source = shape(
        "fn f(s: &Shape) -> &u32 ensures borrows { return <- s.payload.number; } {
    match &*s { Number(n) => { return n; }, _ => { while true {} } };
}
fn main() -> u32 { let a = number(9); return *f(&a); }",
    );
    assert_eq!(
        parity(&source, Config::default()),
        Value::Integer(9, IntTy::U32)
    );
    rejects(
        &shape("fn f(s: &Shape) -> &u32 ensures borrows { return <- s.payload.number; } { match &*s { Both(p) => { return &p.left; }, _ => { while true {} } }; } fn main() {}"),
        Category::InvalidProgram,
        "E3010",
    );
    // Reading an inactive member beside a binding still needs proof.
    rejects(
        &shape("fn f(s: &Shape) -> u32 { match &*s { Number(n) => { return *n; }, _ => { return s.payload.number; } }; } fn main() {}"),
        Category::InvalidProgram,
        "E3013",
    );
}

#[test]
fn coverage_follows_the_current_storage_facts() {
    let known = shape(
        "fn main() -> u32 { let a = Shape { tag: 0, payload: Payload { number: 7 } }; match &a { Number(n) => { return *n; }, }; }",
    );
    assert_eq!(
        parity(&known, Config::default()),
        Value::Integer(7, IntTy::U32)
    );
    for main in [
        "fn f(s: &Shape) -> u32 { match &*s { Number(n) => { return *n; }, }; } fn main() {}",
        "fn main() -> u32 { let mut a = Shape { tag: 0, payload: Payload { number: 7 } }; bump(&mut a); match &a { Number(n) => { return *n; }, }; }",
        "fn main() -> u32 { let a = number(1); match &a { Lost(n) => { return 0; }, _ => { return 1; } }; }",
    ] {
        rejects(&shape(main), Category::InvalidProgram, "E2004");
    }
}

#[test]
fn forms_outside_the_first_subset_are_reported_as_unsupported() {
    for main in [
        // The borrowed place is named explicitly.
        "fn f(s: &Shape) -> u32 { match s { Number(n) => { return *n; }, _ => { return 0; } }; } fn main() {}",
        // A zero-storage payload has no address yet.
        "fn main() -> u32 { let a = number(1); match &a { Empty(e) => { return 0; }, _ => { return 1; } }; }",
    ] {
        rejects(&shape(main), Category::Unsupported, "E0002");
    }
    rejects(
        "fn main() -> u32 { let o = Some(3); match &o { Some(n) => { return *n; }, None => { return 0; } }; }",
        Category::Unsupported,
        "E0002",
    );
}

#[test]
fn library_variants_match_by_reference_across_packages() {
    let directory = common::directory("borrowed match project");
    let stdlib = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../stdlib/cappu.toml")
        .canonicalize()
        .unwrap();
    let stdlib = stdlib.to_str().unwrap().replace('\\', "/");
    let stdlib = stdlib.strip_prefix("//?/").unwrap_or(&stdlib);
    fs::write(
        directory.join("cappu.toml"),
        format!("[modules]\nmain = \"main.cappu\"\n\n[dependencies]\nstd = \"{stdlib}\"\n"),
    )
    .unwrap();
    fs::write(
        directory.join("main.cappu"),
        "import std::option as option;
import std::result as result;
class Item { number: u32 }
type Pair = { first: option::Option<Item>, second: result::Result<u32, Item> };
fn present<T: allow drop>(value: &option::Option<T>) -> u32 {
    match &*value { Some(_) => { return 1; }, None => { return 0; } };
}
fn peek(o: &option::Option<Item>) -> u32 {
    match &*o { Some(item) => { return item.number; }, None => { return 0; } };
}
fn grow<T: allow drop>(o: &mut option::Option<T>, replacement: T) -> bool {
    match &mut *o {
        Some(slot) => { let _ = replace(slot, replacement); return true; },
        None => { return false; },
    };
}
fn main() -> u32 {
    let mut pair = Pair {
        first: option::some::<Item>(Item { number: 3 }),
        second: result::err::<u32, Item>(Item { number: 4 }),
    };
    let grown = grow::<Item>(&mut pair.first, Item { number: 30 });
    let mut total = peek(&pair.first);
    match &mut pair.second {
        Err(item) => { item.number = item.number + 8; },
        Ok(_) => {},
    };
    match &pair.second {
        Ok(n) => { total = total + *n; },
        Err(item) => { total = total + item.number; },
    };
    if grown { total = total + 100; }
    let none = option::none::<u32>();
    return total + present::<u32>(&none) * 1000 + present::<Item>(&pair.first) * 10000;
}
",
    )
    .unwrap();
    let manifest = directory.join("cappu.toml");
    let manifest = manifest.to_str().unwrap();
    let cli = |args: &[&str]| {
        Command::new(env!("CARGO_BIN_EXE_cappu"))
            .args(args)
            .output()
            .unwrap()
    };
    let run = cli(&["run", manifest]);
    assert!(run.status.success(), "{run:?}");
    let interpreted = String::from_utf8(run.stdout).unwrap();
    assert!(interpreted.contains("\"value\":10142"), "{interpreted}");
    let binary = directory.join(format!("app{}", std::env::consts::EXE_SUFFIX));
    let build = cli(&["build", manifest, "-o", binary.to_str().unwrap()]);
    assert!(build.status.success(), "{build:?}");
    let native = Command::new(&binary).output().unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(
        String::from_utf8(native.stdout).unwrap().trim(),
        interpreted.trim()
    );
}

/// Review of #3: a generic borrowed match instantiated with a zero-storage
/// payload is checked again after instantiation, so a binding is rejected
/// before any C is generated; without a binding it runs in both backends.
#[test]
fn zero_storage_payloads_are_rechecked_after_instantiation() {
    let directory = common::directory("borrowed match zero storage");
    let stdlib = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../stdlib/cappu.toml")
        .canonicalize()
        .unwrap();
    let stdlib = stdlib.to_str().unwrap().replace('\\', "/");
    let stdlib = stdlib.strip_prefix("//?/").unwrap_or(&stdlib);
    fs::write(
        directory.join("cappu.toml"),
        format!("[modules]\nmain = \"main.cappu\"\n\n[dependencies]\nstd = \"{stdlib}\"\n"),
    )
    .unwrap();
    let program = |arm: &str| {
        format!(
            "import std::option as option;
import std::result as result;
type Empty = {{}};
fn peek<T: allow drop>(o: &option::Option<T>) -> u32 {{
    match &*o {{ {arm} => {{ return 1; }}, None => {{ return 0; }} }};
}}
fn left<T: allow drop>(r: &result::Result<T, u32>) -> u32 {{
    match &*r {{ Ok(_) => {{ return 2; }}, Err(code) => {{ return *code; }} }};
}}
fn main() -> u32 {{
    let o = option::some::<Empty>(Empty {{}});
    let r = result::ok::<Empty, u32>(Empty {{}});
    return peek::<Empty>(&o) + left::<Empty>(&r);
}}
"
        )
    };
    let manifest = directory.join("cappu.toml");
    let manifest = manifest.to_str().unwrap();
    let cli = |args: &[&str]| {
        Command::new(env!("CARGO_BIN_EXE_cappu"))
            .args(args)
            .output()
            .unwrap()
    };
    let binary = directory.join(format!("app{}", std::env::consts::EXE_SUFFIX));
    fs::write(directory.join("main.cappu"), program("Some(x)")).unwrap();
    for args in [
        vec!["run", manifest],
        vec!["build", manifest, "-o", binary.to_str().unwrap()],
    ] {
        let output = cli(&args);
        assert_eq!(output.status.code(), Some(2), "{output:?}");
        assert!(String::from_utf8_lossy(&output.stderr).contains("zero-storage case payload"));
    }
    assert!(!binary.exists() && !binary.with_extension("c").exists());
    fs::write(directory.join("main.cappu"), program("Some(_)")).unwrap();
    let run = cli(&["run", manifest]);
    assert!(run.status.success(), "{run:?}");
    let interpreted = String::from_utf8(run.stdout).unwrap();
    assert!(interpreted.contains("\"value\":3"), "{interpreted}");
    let build = cli(&["build", manifest, "-o", binary.to_str().unwrap()]);
    assert!(build.status.success(), "{build:?}");
    let native = Command::new(&binary).output().unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(
        String::from_utf8(native.stdout).unwrap().trim(),
        interpreted.trim()
    );
}
