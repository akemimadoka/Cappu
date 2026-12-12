//! L98 / D070: a manifest without `[modules]` discovers its modules from the
//! package source root (v0.4.34 §2.9.1).
mod common;

use cappu_bootstrap::{
    project::{compile_project, ProjectError},
    runtime::{Config, Value},
    IntTy,
};
use std::{
    fs,
    path::{Path, PathBuf},
    process::{Command, Output},
};

fn cli(args: &[&str]) -> Output {
    Command::new(env!("CARGO_BIN_EXE_cappu"))
        .args(args)
        .output()
        .unwrap()
}

fn write(root: &Path, name: &str, source: &str) {
    let path = root.join(name);
    fs::create_dir_all(path.parent().unwrap()).unwrap();
    fs::write(path, source).unwrap();
}

fn project(files: &[(&str, &str)]) -> PathBuf {
    let directory = common::directory("source discovery");
    for (name, source) in files {
        write(&directory, name, source);
    }
    directory
}

fn rejection(directory: &Path, needle: &str) -> ProjectError {
    let error = compile_project(&directory.join("cappu.toml"))
        .err()
        .expect("rejected project");
    assert_eq!(error.diagnostic.code, "E1010", "{error:?}");
    assert!(
        error.diagnostic.message.contains(needle),
        "expected '{needle}' in {error:?}"
    );
    assert!(error.path.ends_with("cappu.toml"), "{error:?}");
    error
}

/// `emit-c` embeds each canonical source path for trap locations; with the
/// package root replaced, outputs of different directories are comparable.
/// `emit-ir` carries no paths and is compared byte for byte.
fn emitted(directory: &Path, command: &str) -> String {
    let output = Command::new(env!("CARGO_BIN_EXE_cappu"))
        .args([command, "cappu.toml"])
        .current_dir(directory)
        .output()
        .unwrap();
    assert!(output.status.success(), "{output:?}");
    let root = directory.to_str().unwrap().replace('\\', "\\\\");
    String::from_utf8(output.stdout)
        .unwrap()
        .replace(&root, "ROOT")
}

fn runs(directory: &Path) -> Value {
    let linked = compile_project(&directory.join("cappu.toml")).unwrap();
    linked.program.run("main", Config::default()).unwrap().value
}

const MAIN: &str =
    "import root::a;\nimport root::a::b;\nfn main()->u32{return a::outer()+b::inner();}";
const A: &str = "import root::a::b;\npub fn outer()->u32{return b::inner()*10;}";
const B: &str = "pub fn inner()->u32{return 4;}";

/// ① `main`, `a` and `a::b` from `src/`, equal to the explicit manifest that
/// writes the same mapping, whatever order the files were created in.
#[test]
fn discovered_modules_equal_the_explicit_manifest() {
    let discovered = project(&[
        ("cappu.toml", "[package]\nname = \"app\"\n"),
        ("src/main.cappu", MAIN),
        ("src/a.cappu", A),
        ("src/a/b.cappu", B),
    ]);
    let reversed = project(&[
        ("src/a/b.cappu", B),
        ("src/a.cappu", A),
        ("src/main.cappu", MAIN),
        ("cappu.toml", "[package]\nname = \"app\"\n"),
    ]);
    let explicit = project(&[
        (
            "cappu.toml",
            "[package]\nname = \"app\"\n[modules]\nmain = \"src/main.cappu\"\na = \"src/a.cappu\"\n\"a::b\" = \"src/a/b.cappu\"\n",
        ),
        ("src/main.cappu", MAIN),
        ("src/a.cappu", A),
        ("src/a/b.cappu", B),
    ]);
    let empty_manifest = project(&[
        ("cappu.toml", ""),
        ("src/main.cappu", MAIN),
        ("src/a.cappu", A),
        ("src/a/b.cappu", B),
    ]);
    for directory in [&discovered, &reversed, &explicit, &empty_manifest] {
        assert_eq!(runs(directory), Value::Integer(44, IntTy::U32));
        let linked = compile_project(&directory.join("cappu.toml")).unwrap();
        assert_eq!(linked.module_count(), 3);
    }
    for command in ["emit-ir", "emit-c"] {
        let expected = emitted(&explicit, command);
        assert!(expected.contains("a::b") && !expected.contains(explicit.to_str().unwrap()));
        for directory in [&discovered, &reversed, &empty_manifest] {
            assert_eq!(emitted(directory, command), expected, "{command}");
        }
    }
    let check = cli(&["check", discovered.join("cappu.toml").to_str().unwrap()]);
    assert!(check.status.success(), "{check:?}");
    assert!(String::from_utf8_lossy(&check.stdout).contains("in 3 modules"));
}

/// Errors inside a discovered module still point at that file.
#[test]
fn discovered_module_diagnostics_locate_the_defining_file() {
    let directory = project(&[
        ("cappu.toml", "[package]\nname = \"app\"\n"),
        ("src/main.cappu", MAIN),
        ("src/a.cappu", A),
        ("src/a/b.cappu", "pub fn inner()->u32{\nreturn true;}"),
    ]);
    let error = compile_project(&directory.join("cappu.toml"))
        .err()
        .expect("type error");
    assert!(error.path.ends_with("b.cappu"), "{error:?}");
    assert_eq!(error.diagnostic.span.line, 2);
}

/// ② A custom source root and `"."`; hidden entries, other extensions,
/// nested packages and non-identifier directories without modules take no
/// part.
#[test]
fn custom_roots_skip_hidden_entries_other_files_and_nested_packages() {
    let lib = project(&[
        ("cappu.toml", "[package]\nsource = \"lib\"\n"),
        (
            "lib/main.cappu",
            "import root::util;\nfn main()->u32{return util::seven();}",
        ),
        ("lib/util.cappu", "pub fn seven()->u32{return 7;}"),
        // Would be a second `main` if `src/` were still searched.
        ("src/main.cappu", "fn main()->u32{return 0;}"),
    ]);
    assert_eq!(runs(&lib), Value::Integer(7, IntTy::U32));
    let nested = project(&[
        ("cappu.toml", "[package]\nsource = \"code/lib\"\n"),
        ("code/lib/main.cappu", "fn main()->u32{return 9;}"),
    ]);
    assert_eq!(runs(&nested), Value::Integer(9, IntTy::U32));

    let ignored: &[(&str, &str)] = &[
        (".hidden.cappu", "not cappu"),
        (".git/HEAD.cappu", "not cappu"),
        ("notes.txt", "not cappu"),
        ("notes.CAPPU", "not cappu"),
        ("vendor/cappu.toml", "[modules]\nmain = \"main.cappu\"\n"),
        ("vendor/main.cappu", "not cappu"),
        ("my-pkg/cappu.toml", ""),
        ("my-pkg/bad-name.cappu", "not cappu"),
        ("my-assets/logo.txt", "not cappu"),
        ("tools/.cache/x.cappu", "not cappu"),
    ];
    let mut files = vec![
        ("cappu.toml", "[package]\nname = \"std\"\nsource = \".\"\n"),
        ("README.md", "# not a module"),
        (
            "main.cappu",
            "import root::tools::gen;\nfn main()->u32{return gen::one();}",
        ),
        ("tools/gen.cappu", "pub fn one()->u32{return 1;}"),
    ];
    files.extend_from_slice(ignored);
    let root = project(&files);
    assert_eq!(runs(&root), Value::Integer(1, IntTy::U32));
    assert_eq!(
        compile_project(&root.join("cappu.toml"))
            .unwrap()
            .module_count(),
        2
    );
    let mut files = vec![
        ("cappu.toml", "[package]\nname = \"app\"\n"),
        (
            "src/main.cappu",
            "import root::tools::gen;\nfn main()->u32{return gen::one();}",
        ),
        ("src/tools/gen.cappu", "pub fn one()->u32{return 1;}"),
    ];
    let prefixed: Vec<_> = ignored
        .iter()
        .map(|(name, text)| (format!("src/{name}"), *text))
        .collect();
    files.extend(prefixed.iter().map(|(name, text)| (name.as_str(), *text)));
    let src = project(&files);
    assert_eq!(runs(&src), Value::Integer(1, IntTy::U32));
}

/// ③ Mode, source-root and name rejections.
#[test]
fn malformed_sources_and_module_names_are_rejected() {
    let both = project(&[
        (
            "cappu.toml",
            "[package]\nsource = \"src\"\n[modules]\nmain = \"src/main.cappu\"\n",
        ),
        ("src/main.cappu", "fn main(){}"),
    ]);
    assert_eq!(
        rejection(&both, "cannot also set the package source")
            .diagnostic
            .span
            .line,
        2
    );
    let empty_table = project(&[
        ("cappu.toml", "[modules]\n"),
        ("src/main.cappu", "fn main(){}"),
    ]);
    rejection(&empty_table, "needs a module");

    for source in [
        "../x", "/abs", "./src", "src/", "src//a", "a/./b", "a\\b", "C:/x", "C:",
    ] {
        let directory = project(&[
            ("cappu.toml", &format!("[package]\nsource = '{source}'\n")),
            ("src/main.cappu", "fn main(){}"),
        ]);
        rejection(&directory, "package source must be");
    }
    let file_root = project(&[
        ("cappu.toml", "[package]\nsource = \"main.cappu\"\n"),
        ("main.cappu", "fn main(){}"),
    ]);
    rejection(&file_root, "is not a directory");
    let missing = project(&[("cappu.toml", "[package]\nname = \"app\"\n")]);
    rejection(&missing, "package source 'src'");
    let empty = project(&[
        ("cappu.toml", "[package]\nname = \"app\"\n"),
        ("src/README.md", "nothing here"),
        ("src/.cache/x.cappu", "fn main(){}"),
    ]);
    rejection(&empty, "contains no modules");

    for name in [
        "src/my-mod.cappu",
        "src/1st.cappu",
        "src/a-b/c.cappu",
        "src/match.cappu",
        "src/fn/x.cappu",
        "src/_.cappu",
        "src/a.b.cappu",
    ] {
        let directory = project(&[
            ("cappu.toml", "[package]\nname = \"app\"\n"),
            ("src/main.cappu", "fn main(){}"),
            (name, "fn helper(){}"),
        ]);
        let error = rejection(&directory, "does not name a module");
        assert!(error.diagnostic.message.contains(name), "{error:?}");
    }

    let hard = project(&[
        ("cappu.toml", "[package]\nname = \"app\"\n"),
        ("src/main.cappu", "fn main(){}"),
    ]);
    fs::hard_link(hard.join("src/main.cappu"), hard.join("src/other.cappu")).unwrap();
    rejection(&hard, "aliases another project input file");
}

/// ③ Prefixes that differ only in ASCII case, where the file system can hold
/// both; on a case-insensitive file system the second file is the first.
#[test]
fn case_variant_prefixes_are_rejected() {
    for (first, second) in [
        ("src/Foo.cappu", "src/foo.cappu"),
        ("src/A/x.cappu", "src/a/y.cappu"),
        ("src/a.cappu", "src/A/y.cappu"),
    ] {
        let directory = project(&[
            ("cappu.toml", "[package]\nname = \"app\"\n"),
            ("src/main.cappu", "fn main(){}"),
            (first, "fn one(){}"),
            (second, "fn two(){}"),
        ]);
        let src = fs::read_dir(directory.join("src")).unwrap().count();
        if src < 3 {
            eprintln!("case-insensitive file system: skipping {first} / {second}");
            continue;
        }
        rejection(&directory, "differ only in ASCII case");
    }
}

#[cfg(unix)]
fn link(target: &Path, link: &Path, _directory: bool) -> bool {
    std::os::unix::fs::symlink(target, link).unwrap();
    true
}

#[cfg(windows)]
fn link(target: &Path, link: &Path, directory: bool) -> bool {
    let made = if directory {
        std::os::windows::fs::symlink_dir(target, link)
    } else {
        std::os::windows::fs::symlink_file(target, link)
    };
    match made {
        Ok(()) => true,
        Err(error) => {
            eprintln!("cannot create a symbolic link here: {error}");
            false
        }
    }
}

#[cfg(windows)]
fn junction(target: &Path, link: &Path) {
    let status = Command::new("cmd")
        .args(["/C", "mklink", "/J"])
        .arg(link)
        .arg(target)
        .output()
        .unwrap();
    assert!(status.status.success(), "{status:?}");
}

/// ③ Links are not followed: a link that names a candidate, leads to a
/// directory, or lies on the source root path is an error. Hidden links and
/// links to other files are not candidates.
#[test]
fn links_are_rejected_rather_than_followed() {
    let base = || {
        project(&[
            ("cappu.toml", "[package]\nname = \"app\"\n"),
            ("src/main.cappu", "fn main()->u32{return 3;}"),
            ("elsewhere/x.cappu", "fn x(){}"),
            ("elsewhere/notes.txt", "notes"),
            ("real/main.cappu", "fn main()->u32{return 3;}"),
        ])
    };
    let cases: [(&str, &str, bool); 3] = [
        ("elsewhere/x.cappu", "src/x.cappu", false),
        ("elsewhere", "src/linked", true),
        ("elsewhere", "src/linked.cappu", true),
    ];
    for (target, name, directory) in cases {
        let project = base();
        if !link(&project.join(target), &project.join(name), directory) {
            return;
        }
        rejection(&project, "symbolic link or junction");
    }
    // A hidden link and a link to a non-candidate file are skipped.
    let project = base();
    if !link(
        &project.join("elsewhere"),
        &project.join("src/.linked"),
        true,
    ) || !link(
        &project.join("elsewhere/notes.txt"),
        &project.join("src/notes.txt"),
        false,
    ) {
        return;
    }
    assert_eq!(runs(&project), Value::Integer(3, IntTy::U32));
    // The source root itself, and a link in the middle of the source path.
    let project = base();
    fs::remove_dir_all(project.join("src")).unwrap();
    if !link(&project.join("real"), &project.join("src"), true) {
        return;
    }
    rejection(&project, "passes through a symbolic link or junction");
    write(
        &project,
        "cappu.toml",
        "[package]\nsource = \"src/inner\"\n",
    );
    fs::create_dir_all(project.join("real/inner")).unwrap();
    write(&project, "real/inner/main.cappu", "fn main(){}");
    rejection(&project, "passes through a symbolic link or junction");
}

/// ③ Windows directory junctions are links too.
#[cfg(windows)]
#[test]
fn junctions_are_rejected_rather_than_followed() {
    let project = project(&[
        ("cappu.toml", "[package]\nname = \"app\"\n"),
        ("src/main.cappu", "fn main(){}"),
        ("elsewhere/x.cappu", "fn x(){}"),
        ("real/main.cappu", "fn main(){}"),
    ]);
    junction(&project.join("elsewhere"), &project.join("src/linked"));
    rejection(&project, "symbolic link or junction");
    fs::remove_dir(project.join("src/linked")).unwrap();
    compile_project(&project.join("cappu.toml")).unwrap();
    write(&project, "cappu.toml", "[package]\nsource = \"lib\"\n");
    junction(&project.join("real"), &project.join("lib"));
    rejection(&project, "passes through a symbolic link or junction");
}

/// ④ Stage 0 discovers on every run: adding, renaming or deleting a
/// candidate changes the module set, other files do not.
#[test]
fn candidate_changes_change_the_module_set() {
    let directory = project(&[
        ("cappu.toml", "[package]\nname = \"app\"\n"),
        ("src/main.cappu", "fn main()->u32{return 1;}"),
        ("src/README.md", "first"),
    ]);
    let count = |directory: &Path| {
        compile_project(&directory.join("cappu.toml"))
            .unwrap()
            .module_count()
    };
    let before = emitted(&directory, "emit-ir");
    assert_eq!(count(&directory), 1);
    write(&directory, "src/README.md", "second");
    assert_eq!(emitted(&directory, "emit-ir"), before);
    write(
        &directory,
        "src/extra.cappu",
        "pub fn two()->u32{return 2;}",
    );
    assert_eq!(count(&directory), 2);
    let added = emitted(&directory, "emit-ir");
    assert!(added.contains("$p0::extra::two"));
    fs::rename(
        directory.join("src/extra.cappu"),
        directory.join("src/renamed.cappu"),
    )
    .unwrap();
    let renamed = emitted(&directory, "emit-ir");
    assert!(renamed.contains("$p0::renamed::two"));
    fs::remove_file(directory.join("src/renamed.cappu")).unwrap();
    assert_eq!(count(&directory), 1);
    assert_eq!(emitted(&directory, "emit-ir"), before);
}

/// ⑤ An explicit manifest keeps its mapping; unlisted files stay outside.
#[test]
fn explicit_manifests_do_not_discover() {
    let directory = project(&[
        (
            "cappu.toml",
            "[modules]\nmain = \"src/main.cappu\"\nprotocol = \"src/protocol.cappu\"\n\"protocol::child\" = \"src/child.cappu\"\n",
        ),
        (
            "src/main.cappu",
            "import root::protocol::child;\nfn main()->u32{return child::two();}",
        ),
        ("src/protocol.cappu", "pub fn one()->u32{return 1;}"),
        (
            "src/child.cappu",
            "import root::protocol;\npub fn two()->u32{return protocol::one()+1;}",
        ),
        ("src/unlisted.cappu", "this is not Cappu"),
        ("src/my-mod.cappu", "this is not Cappu"),
    ]);
    assert_eq!(runs(&directory), Value::Integer(2, IntTy::U32));
    assert_eq!(
        compile_project(&directory.join("cappu.toml"))
            .unwrap()
            .module_count(),
        3
    );
}
