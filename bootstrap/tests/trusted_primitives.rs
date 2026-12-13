//! L78 / L79: capability primitives are private `unsafe extern fn`
//! declarations of the module that declares the capability.
mod common;

use cappu_bootstrap::{
    compile,
    project::compile_project,
    runtime::{Config, HostOp},
    Category,
};
use std::{
    collections::BTreeMap,
    fs,
    path::{Path, PathBuf},
    process::Command,
};

const PROTOCOL: &str = include_str!("../examples/trusted_protocol/protocol.cappu");
const MAIN: &str = include_str!("../examples/trusted_protocol/main.cappu");
const BINDINGS: [&str; 4] = [
    "--bind",
    "protocol::issue_raw=issue",
    "--bind",
    "protocol::release_raw=consume",
];

fn cli(args: &[&str]) -> std::process::Output {
    Command::new(env!("CARGO_BIN_EXE_cappu"))
        .args(args)
        .output()
        .unwrap()
}

/// A project with the default main and protocol modules, plus overrides.
fn project(files: &[(&str, &str)]) -> PathBuf {
    let directory = common::directory("trusted primitives");
    let mut sources = BTreeMap::from([("main.cappu", MAIN), ("protocol.cappu", PROTOCOL)]);
    sources.extend(files.iter().copied());
    let mut manifest = String::from("[modules]\n");
    for name in sources.keys() {
        let module = name.trim_end_matches(".cappu").replace('/', "::");
        manifest.push_str(&format!("\"{module}\" = \"{name}\"\n"));
    }
    fs::write(directory.join("cappu.toml"), manifest).unwrap();
    for (name, source) in sources {
        let path = directory.join(name);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, source).unwrap();
    }
    directory
}

fn rejects(directory: &Path, code: &str) -> String {
    let error = compile_project(&directory.join("cappu.toml"))
        .err()
        .expect("rejected project");
    assert_eq!(error.diagnostic.code, code, "{error:?}");
    error.diagnostic.message
}

const EXPECTED: &str = r#"{"status":"returned","value":42,"issued":[{"id":0,"type":"protocol::Ticket","capabilities":["protocol::Live"]},{"id":1,"type":"protocol::Ticket","capabilities":["protocol::Live"]}],"consumed":[1, 0],"capabilities_consumed":[{"resource":1,"capability":"protocol::Live"},{"resource":0,"capability":"protocol::Live"}],"choices_used":0}"#;

#[test]
fn checked_wrappers_issue_and_release_through_trusted_bindings() {
    let manifest =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("examples/trusted_protocol/cappu.toml");
    let manifest = manifest.to_str().unwrap();
    let run = cli(&[&["run", manifest][..], &BINDINGS].concat());
    assert!(run.status.success(), "{run:?}");
    assert_eq!(String::from_utf8_lossy(&run.stdout).trim(), EXPECTED);
    let binary = common::directory("trusted primitives native")
        .join(format!("app{}", std::env::consts::EXE_SUFFIX));
    let build = cli(&[
        &["build", manifest, "-o", binary.to_str().unwrap()][..],
        &BINDINGS,
    ]
    .concat());
    assert!(build.status.success(), "{build:?}");
    let native = Command::new(&binary).output().unwrap();
    assert!(native.status.success(), "{native:?}");
    assert_eq!(String::from_utf8_lossy(&native.stdout).trim(), EXPECTED);
}

#[test]
fn every_primitive_needs_a_matching_trusted_binding() {
    let manifest =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("examples/trusted_protocol/cappu.toml");
    let manifest = manifest.to_str().unwrap();
    for (bindings, message) in [
        (
            vec!["--bind", "protocol::issue_raw=issue"],
            "extern 'protocol::release_raw' needs an explicit host binding",
        ),
        (
            vec![
                "--bind",
                "protocol::issue_raw=issue",
                "--bind",
                "protocol::release_raw=issue",
            ],
            "does not match extern 'protocol::release_raw' signature",
        ),
        (
            vec![
                "--bind",
                "protocol::issue=issue",
                "--bind",
                "protocol::issue_raw=issue",
                "--bind",
                "protocol::release_raw=consume",
            ],
            "binding 'protocol::issue' is not an extern declaration",
        ),
    ] {
        let run = cli(&[&["run", manifest][..], &bindings].concat());
        assert_eq!(run.status.code(), Some(3), "{run:?}");
        let stderr = String::from_utf8_lossy(&run.stderr);
        assert!(
            stderr.contains("E4001") && stderr.contains(message),
            "{stderr}"
        );
    }
}

#[test]
fn primitives_belong_to_the_capability_module_and_stay_private() {
    let public = PROTOCOL.replace(
        "unsafe extern fn issue_raw",
        "pub unsafe extern fn issue_raw",
    );
    assert!(rejects(&project(&[("protocol.cappu", &public)]), "E1013").contains("private"));
    for (module, source) in [
        (
            "client.cappu",
            "import root::protocol as api;\nunsafe extern fn mint() -> api::Ticket +api::Live;\n",
        ),
        (
            "protocol/child.cappu",
            "import root::protocol as api;\nunsafe extern fn revoke(t: api::Ticket ~api::Live);\n",
        ),
    ] {
        let message = rejects(&project(&[(module, source)]), "E1013");
        assert!(message.contains("another module declares"), "{message}");
    }
    // A primitive may still pass a foreign capability through unchanged.
    let forward = "import root::protocol as api;
linear concept Local {}
unsafe extern fn tag(t: api::Ticket +api::Live) -> api::Ticket +api::Live
    ensures ownership { return <- t; };
";
    compile_project(&project(&[("client.cappu", forward)]).join("cappu.toml")).unwrap();
}

#[test]
fn ordinary_externs_and_functions_cannot_change_capabilities() {
    let ordinary = PROTOCOL
        .replace("unsafe extern fn issue_raw", "extern fn issue_raw")
        .replace("unsafe { return issue_raw(); }", "return issue_raw();");
    let message = rejects(&project(&[("protocol.cappu", &ordinary)]), "E1013");
    assert!(message.contains("unsafe extern fn"), "{message}");
    // Calling the primitive with a ticket that lacks the consumed capability.
    let weak = PROTOCOL.replace(
        "pub fn release(ticket: Ticket ~Live)",
        "pub fn release(ticket: Ticket)",
    );
    rejects(
        &project(&[
            ("protocol.cappu", &weak),
            ("main.cappu", "fn main() -> u32 { return 0; }\n"),
        ]),
        "E2001",
    );
    // A checked function cannot promise a capability it never received.
    let promise =
        format!("{PROTOCOL}pub fn fake(ticket: Ticket) -> Ticket +Live {{ return ticket; }}\n");
    rejects(
        &project(&[
            ("protocol.cappu", &promise),
            ("main.cappu", "fn main() -> u32 { return 0; }\n"),
        ]),
        "E2001",
    );
}

#[test]
fn only_unsafe_blocks_of_the_defining_module_call_primitives() {
    let direct = PROTOCOL.replace("unsafe { return issue_raw(); }", "return issue_raw();");
    let message = rejects(&project(&[("protocol.cappu", &direct)]), "E1014");
    assert!(message.contains("requires an unsafe block"), "{message}");
    // An import alias and an unsafe block in another module grant nothing.
    let foreign = "import root::protocol as api;
fn main() -> u32 { unsafe { let t = api::issue_raw(); api::release(t); } return 0; }
";
    rejects(&project(&[("main.cappu", foreign)]), "E1012");
    // The unsafe context covers nested blocks inside the unsafe block.
    let nested = PROTOCOL.replace(
        "unsafe { return issue_raw(); }",
        "unsafe { if true { let t = issue_raw(); return t; } return issue_raw(); }",
    );
    compile_project(&project(&[("protocol.cappu", &nested)]).join("cappu.toml")).unwrap();
}

fn single_rejection(source: &str) -> cappu_bootstrap::Diagnostic {
    let Err(error) = compile(source) else {
        panic!("accepted {source}");
    };
    error
}

#[test]
fn single_files_use_the_same_unsafe_call_rule() {
    let source = "linear concept Live {}
class Ticket {}
unsafe extern fn issue_raw() -> Ticket +Live;
unsafe extern fn release_raw(t: Ticket ~Live);
fn issue() -> Ticket +Live { unsafe { return issue_raw(); } }
fn main() -> u32 { let t = issue(); unsafe { release_raw(t); } return 7; }
";
    let config = Config {
        bindings: BTreeMap::from([
            ("issue_raw".into(), HostOp::Issue),
            ("release_raw".into(), HostOp::Consume),
        ]),
        ..Config::default()
    };
    let outcome = compile(source).unwrap().run("main", config).unwrap();
    assert_eq!(outcome.consumed, vec![0]);
    let error = single_rejection(&source.replace("unsafe { release_raw(t); }", "release_raw(t);"));
    assert_eq!(
        (error.category, error.code),
        (Category::InvalidProgram, "E1014")
    );
    // Legacy single-file externs keep their explicit host binding behavior.
    compile(
        "linear concept Live {} class Ticket {} extern fn issue() -> Ticket +Live; fn main() {}",
    )
    .unwrap();
    // `unsafe` at item level only introduces an extern primitive.
    let error = single_rejection("unsafe fn f() {} fn main() {}");
    assert_eq!(error.code, "E0002");
}

/// Review of #5: capabilities are accounted per result leaf, so forwarding
/// one capability cannot cover a second copy, another host type, or a value
/// that exists only when an optional input is present.
#[test]
fn forwarding_one_capability_does_not_cover_other_result_leaves() {
    for primitive in [
        // A second copy beside the forwarded original.
        "type Pair = { a: api::Ticket +api::Live, b: api::Ticket +api::Live };
unsafe extern fn dupe(t: api::Ticket +api::Live) -> Pair ensures ownership { return.a <- t; };",
        // A conditional input cannot vouch for an unconditional result.
        "unsafe extern fn conjure(o: Option<api::Ticket +api::Live>) -> api::Ticket +api::Live
    ensures ownership { return <- o.Some; };",
    ] {
        let source = format!("import root::protocol as api;\n{primitive}\n");
        let message = rejects(&project(&[("client.cappu", &source)]), "E1013");
        assert!(message.contains("another module declares"), "{message}");
    }
    // Storage write-back routes (review of #5, second round): moving a slot's
    // ticket out, or refilling the slot from a conditional input, would leave
    // a written-back leaf uncovered. Externs cannot take reference parameters
    // yet, so these are rejected at resolution; trust.rs also accounts the
    // slot leaves per path, for when external references are allowed.
    for primitive in [
        "unsafe extern fn clone_from_mut(slot: &mut api::Ticket +api::Live) -> api::Ticket +api::Live
    ensures ownership { return <- slot; };",
        "unsafe extern fn conjure_into_slot(slot: &mut api::Ticket +api::Live, o: Option<api::Ticket +api::Live>)
    -> api::Ticket +api::Live
    ensures ownership { return <- slot; slot <- o.Some; };",
        "extern fn plain_clone(slot: &mut api::Ticket +api::Live) -> api::Ticket +api::Live
    ensures ownership { return <- slot; };",
    ] {
        let source = format!("import root::protocol as api;\n{primitive}\n");
        let message = rejects(&project(&[("client.cappu", &source)]), "E0002");
        assert!(message.contains("reference parameters"), "{message}");
    }
    // A different host type with the same capability is a new grant even when
    // the input's route is implicit.
    let protocol = PROTOCOL.replace(
        "pub class Ticket {}",
        "pub class Ticket {}\npub class Admin {}",
    );
    let escalate = "import root::protocol as api;
type Pair = { a: api::Ticket +api::Live, b: api::Admin +api::Live };
unsafe extern fn escalate(t: api::Ticket +api::Live) -> Pair;
";
    let directory = project(&[("protocol.cappu", &protocol), ("client.cappu", escalate)]);
    let Err(error) = compile_project(&directory.join("cappu.toml")) else {
        panic!("accepted a primitive granting a foreign capability");
    };
    assert_eq!(
        error.diagnostic.category,
        Category::InvalidProgram,
        "{error:?}"
    );
}

#[test]
fn optional_and_aggregate_results_are_classified_after_resolution() {
    // An optional result type no longer panics while parsing a project.
    let optional = PROTOCOL.replace(
        "unsafe extern fn release_raw",
        "unsafe extern fn try_issue_raw() -> Option<Ticket +Live>;\nunsafe extern fn release_raw",
    );
    compile_project(&project(&[("protocol.cappu", &optional)]).join("cappu.toml")).unwrap();
    // Ordinary externs: a capability in an aggregate result is a change; a
    // pure pass-through is not, and stays an unsupported FFI form.
    let wrapped = "import root::protocol as api;
type Wrap = { t: api::Ticket +api::Live };
extern fn wrap() -> Wrap;
";
    rejects(&project(&[("client.cappu", wrapped)]), "E1013");
    let identity = "import root::protocol as api;
extern fn id(t: api::Ticket +api::Live) -> api::Ticket +api::Live;
";
    let Err(error) = compile_project(&project(&[("client.cappu", identity)]).join("cappu.toml"))
    else {
        panic!("accepted a project extern");
    };
    assert_eq!(error.diagnostic.code, "E0002", "{error:?}");
}

#[test]
fn bindings_use_source_spellings_and_externs_are_not_entries() {
    let manifest =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("examples/trusted_protocol/cappu.toml");
    let manifest = manifest.to_str().unwrap();
    for (extra, message) in [
        (
            vec![
                "--bind",
                "$p0::protocol::issue_raw=issue",
                "--bind",
                "protocol::release_raw=consume",
            ],
            "must use the source spelling",
        ),
        (
            vec![
                "--bind",
                "protocol::issue_raw=issue",
                "--bind",
                "protocol::release_raw=consume",
                "--entry",
                "protocol::issue_raw",
            ],
            "unknown entry function",
        ),
    ] {
        let run = cli(&[&["run", manifest][..], &extra].concat());
        assert!(!run.status.success(), "{run:?}");
        let stderr = String::from_utf8_lossy(&run.stderr);
        assert!(stderr.contains(message), "{stderr}");
    }
}
