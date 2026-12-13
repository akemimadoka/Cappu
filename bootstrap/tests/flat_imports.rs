//! B8 / S4 flat imports (spec v0.4.29 §2.9.1, L93): `as` is optional for a
//! module import, and `import origin::path::{item, item as local,};` binds
//! unqualified names from one module without re-exporting them.
mod common;

use cappu_bootstrap::{
    project::{compile_project, ProjectError},
    runtime::{Config, HostOp, Value},
    IntTy,
};
use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
    process::Command,
};

const PROTOCOL: &str = "pub linear concept Live {}
pub class Ticket {}
pub class Secret { tag: u32 }
pub fn secret() -> Secret { return Secret { tag: 3 }; }
unsafe extern fn issue_raw() -> Ticket +Live;
unsafe extern fn release_raw(ticket: Ticket ~Live);
pub fn issue() -> Ticket +Live { unsafe { return issue_raw(); } }
pub fn release(ticket: Ticket ~Live) { unsafe { release_raw(ticket); } }
pub fn ping() -> u32 { return 1; }
fn hidden() -> u32 { return 2; }
";

/// A project whose manifest lists every file under its module path.
fn project(files: &[(&str, &str)]) -> PathBuf {
    let directory = common::directory("flat imports");
    let mut manifest = String::from("[modules]\n");
    for (module, source) in files {
        let file = format!("{}.cappu", module.replace("::", "_"));
        manifest.push_str(&format!("\"{module}\" = \"{file}\"\n"));
        fs::write(directory.join(&file), source).unwrap();
    }
    fs::write(directory.join("cappu.toml"), manifest).unwrap();
    directory
}

/// The protocol's primitives, bound by their module-qualified names when
/// the project contains the protocol module.
fn config(files: &[(&str, &str)]) -> Config {
    let mut bindings = BTreeMap::new();
    if files.iter().any(|(module, _)| *module == "protocol") {
        bindings.insert("protocol::issue_raw".into(), HostOp::Issue);
        bindings.insert("protocol::release_raw".into(), HostOp::Consume);
    }
    Config {
        bindings,
        ..Config::default()
    }
}

fn compile(directory: &Path) -> Result<cappu_bootstrap::project::ProjectProgram, ProjectError> {
    compile_project(&directory.join("cappu.toml"))
}

fn runs(files: &[(&str, &str)], expected: u32) -> PathBuf {
    let directory = project(files);
    let program = compile(&directory).unwrap_or_else(|error| panic!("{error:?}"));
    assert_eq!(
        program.program.run("main", config(files)).unwrap().value,
        Value::Integer(expected.into(), IntTy::U32)
    );
    directory
}

fn rejects(files: &[(&str, &str)], code: &str) -> String {
    let error = compile(&project(files)).err().expect("rejected project");
    assert_eq!(error.diagnostic.code, code, "{error:?}");
    error.diagnostic.message.clone()
}

#[test]
fn module_imports_default_to_the_last_segment() {
    let directory = runs(
        &[
            (
                "main",
                "import root::protocol;
import root::protocol::child;
import root::a::util;
import root::b::util as other;
import root::bind;
fn bind() -> u32 { return 100; }
fn main() -> u32 {
    protocol::release(protocol::issue());
    return protocol::ping() + child::helper() + util::get() + other::get() + bind::get() + bind();
}",
            ),
            ("protocol", PROTOCOL),
            ("protocol::child", "pub fn helper() -> u32 { return 2; }"),
            ("a::util", "pub fn get() -> u32 { return 4; }"),
            ("b::util", "pub fn get() -> u32 { return 8; }"),
            ("bind", "pub fn get() -> u32 { return 16; }"),
        ],
        131,
    );
    // The same project builds a native binary with the same result.
    let output = directory.join(format!("app{}", std::env::consts::EXE_SUFFIX));
    let build = Command::new(env!("CARGO_BIN_EXE_cappu"))
        .args([
            "build",
            directory.join("cappu.toml").to_str().unwrap(),
            "-o",
            output.to_str().unwrap(),
            "--bind",
            "protocol::issue_raw=issue",
            "--bind",
            "protocol::release_raw=consume",
        ])
        .output()
        .unwrap();
    assert!(build.status.success(), "{build:?}");
    let native = Command::new(&output).output().unwrap();
    assert!(native.status.success(), "{native:?}");
    assert!(String::from_utf8_lossy(&native.stdout).contains(r#""value":131"#));
    // Two default aliases with the same last segment collide.
    let message = rejects(
        &[
            (
                "main",
                "import root::a::util; import root::b::util; fn main() -> u32 { return 0; }",
            ),
            ("a::util", "pub fn get() -> u32 { return 4; }"),
            ("b::util", "pub fn get() -> u32 { return 8; }"),
        ],
        "E1011",
    );
    assert!(
        message.contains("duplicate import alias 'util'"),
        "{message}"
    );
}

#[test]
fn item_imports_keep_the_original_identity() {
    runs(
        &[
            (
                "main",
                "import root::protocol::{Ticket as Tok, Live, issue, release,};
import root::protocol;
fn keep(ticket: Tok +Live) -> protocol::Ticket +protocol::Live { return ticket; }
fn main() -> u32 { release(keep(issue())); protocol::release(issue()); return 7; }",
            ),
            ("protocol", PROTOCOL),
        ],
        7,
    );
    // The import and the module alias name one capability.
    rejects(
        &[
            (
                "main",
                "import root::protocol::{Ticket, Live};
import root::protocol;
fn f(ticket: Ticket +Live +protocol::Live) -> Ticket +Live { return ticket; }
fn main() -> u32 { return 0; }",
            ),
            ("protocol", PROTOCOL),
        ],
        "E2002",
    );
    // An import grants no private field access and no primitive authority:
    // each use is rejected exactly as through a module alias.
    for (alias, item) in [
        (
            "import root::protocol as p; fn f(s: p::Secret) -> u32 { return s.tag; }",
            "import root::protocol::{Secret}; fn f(s: Secret) -> u32 { return s.tag; }",
        ),
        (
            "import root::protocol as p; fn f() { unsafe { p::release_raw(p::issue()); } }",
            "import root::protocol::{issue, release_raw}; fn f() { unsafe { release_raw(issue()); } }",
        ),
    ] {
        let expected = |source: &str| {
            let error = compile(&project(&[
                ("main", &format!("{source} fn main() -> u32 {{ return 0; }}")),
                ("protocol", PROTOCOL),
            ]))
            .err()
            .expect("rejected project");
            error.diagnostic.code
        };
        // Both private fields and primitives (which cannot be `pub`) stay
        // private to the protocol module.
        assert_eq!(expected(alias), "E1012", "{alias}");
        assert_eq!(expected(item), "E1012", "{item}");
    }
}

#[test]
fn malformed_item_lists_are_syntax_errors() {
    for import in [
        "import root::protocol::{};",
        "import root::protocol::{child::f};",
        "import root::protocol::{child::{f}};",
        "import root::protocol::{self, issue};",
        "import root::protocol::*;",
        "import root::protocol::{*};",
        "import root::*;",
        "import root::protocol::{issue} as p;",
        "import root::protocol::{issue,,};",
    ] {
        rejects(
            &[
                (
                    "main",
                    &format!("{import} fn main() -> u32 {{ return 0; }}"),
                ),
                ("protocol", PROTOCOL),
            ],
            "E0001",
        );
    }
}

#[test]
fn private_unknown_reexported_and_cyclic_items_are_rejected() {
    let main = |import: &str| format!("{import} fn main() -> u32 {{ return 0; }}");
    rejects(
        &[
            ("main", &main("import root::protocol::{hidden};")),
            ("protocol", PROTOCOL),
        ],
        "E1012",
    );
    rejects(
        &[
            ("main", &main("import root::protocol::{missing};")),
            ("protocol", PROTOCOL),
        ],
        "E1002",
    );
    // `relay` only imports `ping`; it does not re-export it either way.
    let relay = "import root::protocol::{ping}; pub fn own() -> u32 { return ping(); }";
    for import in [
        "import root::relay::{ping};",
        "import root::relay; fn g() -> u32 { return relay::ping(); }",
    ] {
        rejects(
            &[
                ("main", &main(import)),
                ("relay", relay),
                ("protocol", PROTOCOL),
            ],
            "E1002",
        );
    }
    rejects(
        &[
            ("main", &main("import root::a::{f};")),
            (
                "a",
                "import root::b::{g}; pub fn f() -> u32 { return g(); }",
            ),
            ("b", "import root::a::{f}; pub fn g() -> u32 { return 1; }"),
        ],
        "E1011",
    );
    rejects(
        &[(
            "main",
            "import root::main::{f}; pub fn f() -> u32 { return 1; } fn main() -> u32 { return 0; }",
        )],
        "E1011",
    );
}

#[test]
fn names_collide_only_within_one_namespace() {
    let library = "pub class T {} pub fn f() -> u32 { return 3; }";
    for import in [
        "import root::lib::{f, f};",
        "import root::lib::{f}; fn f() -> u32 { return 0; }",
        "import root::lib::{T}; type T = {};",
        "import root::lib::{T as u32};",
        "import root::lib::{T as Vec};",
        "import root::lib::{T as i128};",
        "import root::lib::{f as vec_new};",
        "import root::lib::{f as io_set_exit};",
        "import root::lib::{f as replace};",
    ] {
        rejects(
            &[
                (
                    "main",
                    &format!("{import} fn main() -> u32 {{ return 0; }}"),
                ),
                ("lib", library),
            ],
            "E1001",
        );
    }
    // A type-level import and a local function share a name; the target's
    // private function of the same name stays hidden.
    runs(
        &[
            (
                "main",
                "import root::lib::{Foo};
fn Foo() -> u32 { return 5; }
fn make() -> Foo { return Foo {}; }
fn main() -> u32 { let x = make(); return Foo(); }",
            ),
            ("lib", "pub type Foo = {}; fn Foo() -> u32 { return 9; }"),
        ],
        5,
    );
    rejects(
        &[
            (
                "main",
                "import root::lib::{Foo}; fn main() -> u32 { return Foo(); }",
            ),
            ("lib", "pub type Foo = {}; fn Foo() -> u32 { return 9; }"),
        ],
        "E1002",
    );
    // Generic parameters shadow imported type names; parameters and lets
    // shadow imported value names.
    runs(
        &[
            (
                "main",
                "import root::lib::{T, f};
fn id<T>(x: T) -> T { return x; }
fn g(f: u32) -> u32 { let T = f; return T; }
fn main() -> u32 { return id(g(f())) + id(1u32); }",
            ),
            ("lib", library),
        ],
        4,
    );
}

/// A project with one `main` module that depends on the real standard library.
fn std_project(source: &str) -> PathBuf {
    let directory = common::directory("flat imports std");
    let dependency = Path::new(env!("CARGO_MANIFEST_DIR"))
        .join("../stdlib/cappu.toml")
        .to_string_lossy()
        .replace('\\', "/");
    fs::write(
        directory.join("cappu.toml"),
        format!("[modules]\nmain = \"main.cappu\"\n[dependencies]\nstd = \"{dependency}\"\n"),
    )
    .unwrap();
    fs::write(directory.join("main.cappu"), source).unwrap();
    directory
}

fn std_runs(source: &str, expected: u32) {
    let program = compile(&std_project(source)).unwrap_or_else(|error| panic!("{error:?}"));
    assert_eq!(
        program
            .program
            .run("main", Config::default())
            .unwrap()
            .value,
        Value::Integer(expected.into(), IntTy::U32)
    );
}

#[test]
fn library_option_imports_by_name_like_any_public_class() {
    // D053: Option is an ordinary public class, so it imports by name and
    // can be renamed. The imported name resolves to the library class,
    // not to the unqualified M0 Option.
    std_runs(
        "import std::option::{Option, some, none,};
fn pick(flag: bool) -> Option<u32> { if flag { return some(40u32); } return none::<u32>(); }
fn main() -> u32 {
    let value: Option<u32> = pick(true);
    match value { Some(x) => { return x + 2; }, None => { return 0; }, };
}",
        42,
    );
    std_runs(
        "import std::option::{Option as Maybe, some as wrap};
fn main() -> u32 {
    let value: Maybe<u32> = wrap(7u32);
    match value { Some(x) => { return x; }, None => { return 0; }, };
}",
        7,
    );
    // Without the import the same spelling still means the M0 Option, which
    // is a different type from the library class.
    let error = compile(&std_project(
        "import std::option;
fn main() -> u32 { let value: Option<u32> = option::some(42u32); return 0; }",
    ))
    .err()
    .expect("M0 Option is not the library Option");
    assert_eq!(error.diagnostic.code, "E2001", "{error:?}");
    // Module-qualified access is unchanged.
    std_runs(
        "import std::option;
fn main() -> u32 {
    let value: option::Option<u32> = option::some(9u32);
    match value { Some(x) => { return x; }, None => { return 0; }, };
}",
        9,
    );
    // Any class may be bound under the local name Option, which then
    // shadows M0 Option in this module, as a local declaration would.
    std_runs(
        "import std::result::{Result as Option, ok};
fn main() -> u32 {
    let value: Option<u32, u8> = ok::<u32, u8>(5u32);
    match value { Ok(x) => { return x; }, Err(_) => { return 0; }, };
}",
        5,
    );
}
