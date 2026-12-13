//! B2 / R09 conditional Copy: a class is Copy only through its own
//! `copy [where T: Copy && ...]` declaration, checked once at definition.
mod common;

use cappu_bootstrap::{compile, native::BuildConfig, runtime::Config, Category};
use std::{fs, path::Path, process::Command};

const OPT: &str = "
type Payload<T> = union { none: void, some: T };
class Opt<T> {
    priv tag: u8,
    priv payload: Payload<T>,
    invariant((self.tag == 0 && active(self.payload.none))
        || (self.tag == 1 && active(self.payload.some)))
    pub match { None: none, Some: some }
    copy where T: Copy
}
class Item { number: u32 }
fn some<T>(value: T) -> Opt<T> ensures case Some
    ensures ownership { return.payload.some <- value; }
{
    return Opt::<T> { tag: 1, payload: Payload::<T> { some: value } };
}
fn none<T>() -> Opt<T> ensures case None {
    return Opt::<T> { tag: 0, payload: Payload::<T> { none: () } };
}
fn get(o: Opt<u32>) -> u32 {
    match o { Some(n) => { return n; }, None => { return 0; } };
}
fn peek(o: &Opt<u32>) -> u32 {
    match &*o { Some(n) => { return *n; }, None => { return 0; } };
}
";

fn opt(main: &str) -> String {
    format!("{OPT}{main}")
}

/// Run the interpreter and an actual native binary; both must agree.
fn parity(source: &str, name: &str) -> String {
    let program = compile(source).unwrap();
    let expected = program.run("main", Config::default()).unwrap().to_json();
    let artifact = common::directory(name).join(format!("native{}", std::env::consts::EXE_SUFFIX));
    program
        .build_native("conditional_copy.cappu", &artifact, &BuildConfig::default())
        .unwrap();
    let native = Command::new(&artifact).output().unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(String::from_utf8(native.stdout).unwrap().trim(), expected);
    expected
}

fn rejects(source: &str, category: Category, code: &str) -> String {
    let Err(error) = compile(source) else {
        panic!("accepted a rejected program");
    };
    assert_eq!((error.category, error.code), (category, code), "{error:?}");
    error.message
}

#[test]
fn a_copy_instance_is_copied_and_each_copy_matched_by_value() {
    let result = parity(
        &opt("fn main() -> u32 {
    let a = some::<u32>(7);
    let b = a;
    let c = a;
    let empty = none::<u32>();
    let again = empty;
    return get(a) + get(b) * 10 + get(c) * 100 + peek(&a) * 1000 + get(empty) + get(again);
}"),
        "conditional copy values",
    );
    assert!(result.contains("\"value\":7777"), "{result}");
}

#[test]
fn copy_classes_satisfy_copy_bounds_and_definition_time_templates() {
    let result = parity(
        &opt("fn dup<T: Copy>(x: T) -> T { let y = x; return x; }
fn pass<T: Copy>(o: Opt<T>) -> Opt<T> { let p = o; return o; }
fn main() -> u32 {
    let a = some::<u32>(5);
    let b = dup::<Opt<u32>>(a);
    let c = pass::<u32>(a);
    return peek(&a) + peek(&b) * 10 + peek(&c) * 100;
}"),
        "conditional copy templates",
    );
    assert!(result.contains("\"value\":555"), "{result}");
}

#[test]
fn an_instance_outside_its_condition_still_moves() {
    rejects(
        &opt("fn main() -> u32 {
    let a = some::<Item>(Item { number: 1 });
    let b = a;
    let c = a;
    return 0;
}"),
        Category::InvalidProgram,
        "E3001",
    );
    rejects(
        &opt("fn dup<T: Copy>(x: T) -> T { return x; }
fn main() -> u32 { let a = dup::<Opt<Item>>(none::<Item>()); return 0; }"),
        Category::InvalidProgram,
        "E2013",
    );
    // Without a declaration a class is never Copy, whatever its fields (D026).
    rejects(
        "class Plain { number: u32 }
fn main() -> u32 { let a = Plain { number: 1 }; let b = a; let c = a; return 0; }",
        Category::InvalidProgram,
        "E3001",
    );
}

#[test]
fn copy_declarations_are_checked_at_definition() {
    let main = "fn main() -> u32 { return 0; }";
    for (declaration, fragment) in [
        ("class B<T> { priv v: T, copy }", "field 'v'"),
        (
            "class B<T, U> { priv v: T, priv w: U, copy where T: Copy }",
            "field 'w'",
        ),
        (
            "class I { priv v: u32 }\nclass B { priv v: I, copy }",
            "field 'v'",
        ),
        (
            "linear concept Live {}\nclass Ticket {}\nclass B { priv t: Ticket +Live, copy }",
            "field 't'",
        ),
        (
            "class B<T: Copy> { priv v: T, copy where U: Copy }",
            "class type parameter",
        ),
        (
            "class B<T> { priv v: T, copy where T: allow drop }",
            "only Copy bounds",
        ),
        (
            "class B<T> { priv v: T, copy where T: Copy && T: Copy }",
            "duplicate",
        ),
        ("class B { priv v: u32, copy, copy }", "only once"),
        (
            "class B { priv v: u32, copy, drop(&mut self) { return; } }",
            "destructor",
        ),
        ("class E { drop(&mut self) { return; } copy }", "destructor"),
        (
            "class B<T> { priv v: T, copy where T: Copy, drop(&mut self) where T: Copy { return; } }",
            "destructor",
        ),
        ("class B<T: allow drop> { priv v: T, copy }", "field 'v'"),
        ("class B<T: allow drop> { priv v: Vec<T>, copy where T: Copy }", "field 'v'"),
        ("class B<T> { priv v: Owned<T>, copy where T: Copy }", "field 'v'"),
        ("class B<T> { priv v: HeapSlot<T>, copy where T: Copy }", "field 'v'"),
    ] {
        let message = rejects(
            &format!("{declaration}\n{main}"),
            Category::InvalidProgram,
            "E2017",
        );
        assert!(message.contains(fragment), "{declaration}: {message}");
    }
}

#[test]
fn copy_stays_a_field_name_and_bounded_parameters_need_no_condition() {
    let result = parity(
        "class K { pub copy: u32 }
class B<T: Copy> { priv v: T, copy }
fn main() -> u32 {
    let k = K { copy: 3 };
    let b = B::<u32> { v: 1 };
    let c = b;
    let d = b;
    return k.copy;
}",
        "conditional copy field names",
    );
    assert!(result.contains("\"value\":3"), "{result}");
}

fn project(name: &str, main: &str) -> (std::path::PathBuf, std::process::Output) {
    let directory = common::directory(name);
    let stdlib = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../stdlib/cappu.toml")
        .canonicalize()
        .unwrap();
    let stdlib = stdlib.to_str().unwrap().replace('\\', "/");
    let stdlib = stdlib.strip_prefix("//?/").unwrap_or(&stdlib);
    fs::write(
        directory.join("cappu.toml"),
        format!(
            "[modules]\nmain = \"main.cappu\"\nlib = \"lib.cappu\"\n\n[dependencies]\nstd = \"{stdlib}\"\n"
        ),
    )
    .unwrap();
    fs::write(directory.join("main.cappu"), main).unwrap();
    fs::write(
        directory.join("lib.cappu"),
        "pub class Counter { priv n: u32, pub copy }
pub fn counter(n: u32) -> Counter { return Counter { n: n }; }
pub fn count(c: Counter) -> u32 { return c.n; }
",
    )
    .unwrap();
    let manifest = directory.join("cappu.toml");
    let run = Command::new(env!("CARGO_BIN_EXE_cappu"))
        .args(["run", manifest.to_str().unwrap()])
        .output()
        .unwrap();
    (directory, run)
}

#[test]
fn library_variants_are_copy_for_copy_payloads_across_packages() {
    let (directory, run) = project(
        "conditional copy project",
        "import std::option as option;
import std::either as either;
import std::result as result;
import root::lib as lib;
fn get(o: option::Option<u32>) -> u32 {
    match o { Some(n) => { return n; }, None => { return 0; } };
}
fn main() -> u32 {
    let a = option::some::<u32>(4);
    let b = a;
    let e = either::left::<u32, bool>(20);
    let f = e;
    let r = result::ok::<u32, bool>(300);
    let s = r;
    let c = lib::counter(1000);
    let d = c;
    let mut total = get(a) + get(b) + lib::count(c) + lib::count(d);
    match e { Left(n) => { total = total + n; }, Right(_) => {} };
    match f { Left(n) => { total = total + n; }, Right(_) => {} };
    match r { Ok(n) => { total = total + n; }, Err(_) => {} };
    match s { Ok(n) => { total = total + n; }, Err(_) => {} };
    return total;
}
",
    );
    assert!(run.status.success(), "{run:?}");
    let interpreted = String::from_utf8(run.stdout).unwrap();
    assert!(interpreted.contains("\"value\":2648"), "{interpreted}");
    let manifest = directory.join("cappu.toml");
    let binary = directory.join(format!("app{}", std::env::consts::EXE_SUFFIX));
    let build = Command::new(env!("CARGO_BIN_EXE_cappu"))
        .args([
            "build",
            manifest.to_str().unwrap(),
            "-o",
            binary.to_str().unwrap(),
        ])
        .output()
        .unwrap();
    assert!(build.status.success(), "{build:?}");
    let native = Command::new(&binary).output().unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(
        String::from_utf8(native.stdout).unwrap().trim(),
        interpreted.trim()
    );
}

#[test]
fn copying_grants_no_field_access_and_non_copy_payloads_still_move() {
    let (_, run) = project(
        "conditional copy private",
        "import root::lib as lib;
fn main() -> u32 { let c = lib::counter(1); let d = c; return d.n; }
",
    );
    assert!(!run.status.success(), "{run:?}");
    assert!(
        String::from_utf8_lossy(&run.stderr).contains("E1012"),
        "{run:?}"
    );
    let (_, run) = project(
        "conditional copy library move",
        "import std::option as option;
class Item { number: u32 }
fn main() -> u32 {
    let a = option::some::<Item>(Item { number: 1 });
    let b = a;
    let c = a;
    return 0;
}
",
    );
    assert!(!run.status.success(), "{run:?}");
    assert!(
        String::from_utf8_lossy(&run.stderr).contains("E3001"),
        "{run:?}"
    );
}

#[test]
fn a_public_class_must_publish_its_copy_declaration() {
    let directory = common::directory("conditional copy public");
    fs::write(
        directory.join("cappu.toml"),
        "[modules]\nmain = \"main.cappu\"\n",
    )
    .unwrap();
    fs::write(
        directory.join("main.cappu"),
        "pub class Counter { priv n: u32, copy }\nfn main() -> u32 { return 0; }\n",
    )
    .unwrap();
    let check = Command::new(env!("CARGO_BIN_EXE_cappu"))
        .args(["check", directory.join("cappu.toml").to_str().unwrap()])
        .output()
        .unwrap();
    assert!(!check.status.success(), "{check:?}");
    let out = String::from_utf8_lossy(&check.stdout).into_owned()
        + &String::from_utf8_lossy(&check.stderr);
    assert!(out.contains("E2017") && out.contains("pub copy"), "{out}");
}

/// Review of #37: a field-less class is not a data declaration yet, so its
/// Copy declaration would otherwise be accepted without effect.
#[test]
fn copy_on_a_field_less_class_is_reported_unsupported() {
    for source in [
        "class Empty { copy }
fn main() -> u32 { return 0; }",
        "class Empty { copy }
fn need<T: Copy>() {}
fn main() -> u32 { need::<Empty>(); return 0; }",
    ] {
        rejects(source, Category::Unsupported, "E0002");
    }
}

/// Review of #37 (lane C): nested and forward-declared conditional Copy
/// classes, copies through a shared reference, and Copy vector elements.
#[test]
fn nested_classes_references_and_vector_elements_copy() {
    let result = parity(
        &opt(
            "class Outer<T> { priv inner: Inner<T>, priv extra: u32, copy where T: Copy }
class Inner<T> { priv value: Opt<T>, copy where T: Copy }
fn outer(v: u32) -> Outer<u32> {
    return Outer::<u32> { inner: Inner::<u32> { value: some::<u32>(v) }, extra: 1 };
}
fn read(o: Outer<u32>) -> u32 { return peek(&o.inner.value) + o.extra; }
fn main() -> u32 {
    let o = outer(6);
    let p = o;
    let a = some::<u32>(3);
    let r = &a;
    let copied = *r;
    let mut items = vec_new::<Opt<u32>>();
    match vec_try_push(&mut items, a) { Some(_) => { return 0; }, None => {} };
    match vec_try_push(&mut items, none::<u32>()) { Some(_) => { return 0; }, None => {} };
    vec_set_copy(&mut items, 1, copied);
    let first = vec_get_copy(&items, 0);
    let second = vec_get_copy(&items, 1);
    return read(o) * 1000 + read(p) * 100 + get(first) * 10 + get(second);
}",
        ),
        "conditional copy nested",
    );
    assert!(result.contains("\"value\":7733"), "{result}");
}

#[test]
fn linear_and_partially_copy_arguments_still_move() {
    rejects(
        &opt("linear concept Live {}
class Ticket {}
fn main() -> u32 {
    let a = none::<Ticket +Live>();
    let b = a;
    let c = a;
    return 0;
}"),
        Category::InvalidProgram,
        "E3001",
    );
    for (ty, value) in [
        ("result::Result<u32, Item>", "result::ok::<u32, Item>(1)"),
        ("either::Either<Item, u32>", "either::right::<Item, u32>(1)"),
    ] {
        let (_, run) = project(
            "conditional copy partial",
            &format!(
                "import std::either as either;
import std::result as result;
class Item {{ number: u32 }}
fn main() -> u32 {{
    let a: {ty} = {value};
    let b = a;
    let c = a;
    return 0;
}}
"
            ),
        );
        assert!(!run.status.success(), "{ty}: {run:?}");
        assert!(
            String::from_utf8_lossy(&run.stderr).contains("E3001"),
            "{ty}: {run:?}"
        );
    }
}
