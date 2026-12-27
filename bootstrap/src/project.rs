//! Load a closed project, then bind names against explicit imports.
mod discover;
mod file_id;
mod manifest;

use crate::{syntax::*, CheckedProgram, Diagnostic};
use std::{
    collections::{BTreeMap, BTreeSet, VecDeque},
    fs::{self, File},
    io::Read,
    path::{Path, PathBuf},
};

#[derive(Debug)]
pub struct ProjectError {
    pub path: PathBuf,
    pub text: String,
    pub diagnostic: Box<Diagnostic>,
}

pub struct ProjectProgram {
    pub program: CheckedProgram,
    manifests: Vec<PathBuf>,
    inputs: Vec<(u64, u128)>,
    sources: Vec<Source>,
}

impl ProjectProgram {
    pub fn location(&self, diagnostic: Diagnostic) -> Option<ProjectError> {
        source_error(&self.sources, diagnostic)
    }

    pub fn module_count(&self) -> usize {
        self.sources.len()
    }

    /// Existing output paths must not alias the manifest or any input file.
    pub fn check_output(&self, path: &Path) -> Result<(), Diagnostic> {
        for output in [path.to_owned(), path.with_extension("c")] {
            let io_error = |failure| Diagnostic::build(format!("{}: {failure}", output.display()));
            let canonical = match fs::canonicalize(&output) {
                Ok(path) => path,
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => continue,
                Err(error) => return Err(io_error(error)),
            };
            if self.manifests.contains(&canonical)
                || self.sources.iter().any(|source| source.path == canonical)
            {
                return Err(Diagnostic::build(
                    "build output would overwrite a project input",
                ));
            }
            let id = File::open(&canonical)
                .and_then(|file| file_id::file_id(&file))
                .map_err(io_error)?;
            if self.inputs.contains(&id) {
                return Err(Diagnostic::build("build output aliases a project input"));
            }
        }
        Ok(())
    }
}

struct Source {
    path: PathBuf,
    text: String,
    first_line: usize,
}

fn source_error(sources: &[Source], mut diagnostic: Diagnostic) -> Option<ProjectError> {
    let index = sources.partition_point(|source| source.first_line <= diagnostic.span.line);
    let source = sources.get(index.checked_sub(1)?)?;
    diagnostic.span.line -= source.first_line - 1;
    Some(ProjectError {
        path: source.path.clone(),
        text: source.text.clone(),
        diagnostic: Box::new(diagnostic),
    })
}

#[derive(Default)]
struct Package {
    modules: BTreeMap<String, usize>,
    dependencies: BTreeMap<String, usize>,
}

struct Module {
    package: usize,
    path: String,
    program: Program,
    stub: Stub,
}

/// B6: how an imported module of an interface check answers for a name it
/// does not define.
#[derive(Clone, Debug, Default)]
pub(crate) enum Stub {
    /// A real module, or a declared dependency whose interface is not read:
    /// an unknown item is outside the subset (E1002).
    #[default]
    Open,
    /// A module the build does not declare as a dependency: E1012.
    Undeclared,
    /// Built from the dependency's interface: `text` declares what the slice
    /// supports and `deferred` names its other public items (E1002); any
    /// other name is absent from the interface (E1012).
    Interface {
        text: String,
        deferred: BTreeSet<String>,
    },
}

#[derive(Default)]
struct Loader {
    /// B6 interface check: other modules are stubs, so an item import that
    /// names nothing is an error only where the item is used.
    stubs: bool,
    packages: Vec<Package>,
    manifests: Vec<PathBuf>,
    package_ids: BTreeMap<PathBuf, usize>,
    manifest_ids: BTreeMap<(u64, u128), PathBuf>,
    source_ids: BTreeSet<(u64, u128)>,
    sources: Vec<Source>,
    modules: Vec<Module>,
    next_parameter: usize,
}

fn error(path: &Path, text: &str, diagnostic: Diagnostic) -> ProjectError {
    ProjectError {
        path: path.to_owned(),
        text: text.to_owned(),
        diagnostic: Box::new(diagnostic),
    }
}

fn read_file(path: &Path) -> std::io::Result<((u64, u128), String)> {
    let mut file = File::open(path)?;
    if !file.metadata()?.is_file() {
        return Err(std::io::Error::new(
            std::io::ErrorKind::InvalidInput,
            "expected a regular file",
        ));
    }
    let id = file_id::file_id(&file)?;
    let mut text = String::new();
    file.read_to_string(&mut text)?;
    Ok((id, text))
}

impl Loader {
    fn package(&mut self, path: &Path, depth: usize) -> Result<usize, ProjectError> {
        let io_error = |failure| error(path, "", Diagnostic::build(format!("{failure}")));
        let path = fs::canonicalize(path).map_err(io_error)?;
        if let Some(id) = self.package_ids.get(&path) {
            return Ok(*id);
        }
        if depth > 128 {
            return Err(error(
                &path,
                "",
                Diagnostic::unsupported(Span::default(), "project dependency depth limit exceeded"),
            ));
        }
        let (file_id, text) =
            read_file(&path).map_err(|e| error(&path, "", Diagnostic::build(e.to_string())))?;
        if self.manifest_ids.insert(file_id, path.clone()).is_some()
            || self.source_ids.contains(&file_id)
        {
            return Err(error(
                &path,
                &text,
                Diagnostic::error(
                    "E1010",
                    Span::default(),
                    "a package manifest aliases another project input",
                ),
            ));
        }
        let manifest = manifest::parse(&text).map_err(|e| error(&path, &text, e))?;
        let root = path.parent().expect("canonical manifest parent");
        let id = self.packages.len();
        self.packages.push(Package::default());
        self.package_ids.insert(path.clone(), id);
        self.manifests.push(path.clone());

        let modules: Vec<(String, PathBuf, Span)> = match &manifest.source {
            None => (manifest.modules.into_iter())
                .map(|(name, (location, span))| (name, root.join(location), span))
                .collect(),
            Some((source, span)) => discover::modules(root, source)
                .map_err(|e| error(&path, &text, Diagnostic::error("E1010", *span, e)))?
                .into_iter()
                .map(|(name, candidate)| (name, candidate, *span))
                .collect(),
        };
        for (name, candidate, span) in modules {
            let source_path = fs::canonicalize(&candidate).map_err(|e| {
                error(
                    &path,
                    &text,
                    Diagnostic::error("E1010", span, format!("{}: {e}", candidate.display())),
                )
            })?;
            if !source_path.starts_with(root) {
                return Err(error(
                    &path,
                    &text,
                    Diagnostic::error(
                        "E1010",
                        span,
                        format!("module '{name}' resolves outside its package root"),
                    ),
                ));
            }
            let (file, source) = read_file(&source_path).map_err(|e| {
                error(
                    &path,
                    &text,
                    Diagnostic::error("E1010", span, format!("{}: {e}", source_path.display())),
                )
            })?;
            if !self.source_ids.insert(file) || self.manifest_ids.contains_key(&file) {
                return Err(error(
                    &path,
                    &text,
                    Diagnostic::error(
                        "E1010",
                        span,
                        format!("module '{name}' aliases another project input file"),
                    ),
                ));
            }
            let first_line = self.sources.last().map_or(2, |previous| {
                previous.first_line + previous.text.bytes().filter(|b| *b == b'\n').count() + 1
            });
            let module_id = self.modules.len();
            self.sources.push(Source {
                path: source_path,
                text: source,
                first_line,
            });
            let program = crate::syntax::parse_module(
                &self.sources[module_id].text,
                first_line,
                &mut self.next_parameter,
            )
            .map_err(|e| self.diagnostic(&path, &text, e))?;
            self.packages[id].modules.insert(name.clone(), module_id);
            self.modules.push(Module {
                package: id,
                path: name,
                program,
                stub: Stub::Open,
            });
        }
        for (alias, (location, _)) in manifest.dependencies {
            let dependency = self.package(&root.join(location), depth + 1)?;
            self.packages[id].dependencies.insert(alias, dependency);
        }
        Ok(id)
    }

    fn diagnostic(&self, path: &Path, text: &str, diagnostic: Diagnostic) -> ProjectError {
        source_error(&self.sources, diagnostic.clone())
            .unwrap_or_else(|| error(path, text, diagnostic))
    }

    fn scopes(&self) -> Result<Scopes, Diagnostic> {
        let mut scopes = Vec::new();
        let mut users = vec![Vec::new(); self.modules.len()];
        let mut remaining = vec![0; self.modules.len()];
        // Import targets in source order, for item lookup and cycle spans.
        let mut targets = Vec::new();
        for (id, module) in self.modules.iter().enumerate() {
            let package = &self.packages[module.package];
            let mut imports = BTreeMap::new();
            let mut unique_targets = BTreeSet::new();
            let mut module_targets = Vec::new();
            for import in &module.program.imports {
                let origin = if import.package == "root" {
                    module.package
                } else {
                    *package.dependencies.get(&import.package).ok_or_else(|| {
                        Diagnostic::error(
                            "E1011",
                            import.span,
                            format!("unknown dependency alias '{}'", import.package),
                        )
                    })?
                };
                let target = *self.packages[origin]
                    .modules
                    .get(&import.module)
                    .ok_or_else(|| {
                        Diagnostic::error(
                            "E1011",
                            import.span,
                            format!("unknown module '{}::{}'", import.package, import.module),
                        )
                    })?;
                if target == id {
                    return Err(Diagnostic::error(
                        "E1011",
                        import.span,
                        "a module cannot import itself",
                    ));
                }
                if let ImportBinding::Module(alias) = &import.binding {
                    if imports.insert(alias.clone(), target).is_some() {
                        return Err(Diagnostic::error(
                            "E1011",
                            import.span,
                            format!("duplicate import alias '{alias}'"),
                        ));
                    }
                }
                module_targets.push(target);
                if unique_targets.insert(target) {
                    users[target].push(id);
                    remaining[id] += 1;
                }
            }
            targets.push(module_targets);
            let mut types = BTreeMap::new();
            for declaration in &module.program.types {
                crate::resolve::validate_type_name(&declaration.name, declaration.span)?;
                if types
                    .insert(declaration.name.clone(), declaration.public)
                    .is_some()
                {
                    return Err(Diagnostic::error(
                        "E1001",
                        declaration.span,
                        format!("duplicate type-level name '{}'", declaration.name),
                    ));
                }
            }
            let mut values = BTreeMap::new();
            for function in &module.program.functions {
                if values
                    .insert(function.name.clone(), function.public)
                    .is_some()
                {
                    return Err(Diagnostic::error(
                        "E1001",
                        function.span,
                        format!("duplicate function '{}'", function.name),
                    ));
                }
            }
            scopes.push(Scope {
                first_line: self.sources[id].first_line,
                prefix: format!("{}::{}", module.package, module.path),
                stub: module.stub.clone(),
                imports,
                types,
                values,
                imported_types: BTreeMap::new(),
                imported_values: BTreeMap::new(),
                missing_imports: BTreeMap::new(),
            });
        }
        // Item imports need every module's own declarations first.
        for (id, module) in self.modules.iter().enumerate() {
            for (import, target) in module.program.imports.iter().zip(&targets[id]) {
                let ImportBinding::Items(items) = &import.binding else {
                    continue;
                };
                for item in items {
                    let exports = scopes[*target].exports(import, item);
                    let scope = &mut scopes[id];
                    let (types, values) = match exports {
                        Err(diagnostic) if self.stubs => {
                            (scope.missing_imports)
                                .entry(item.local.clone())
                                .or_insert(diagnostic);
                            continue;
                        }
                        exports => exports?,
                    };
                    if let Some(qualified) = types {
                        if crate::resolve::reserved_import_type(&item.local) {
                            return Err(Diagnostic::error(
                                "E1001",
                                item.span,
                                format!("'{}' is a reserved built-in type", item.local),
                            ));
                        }
                        if scope.types.contains_key(&item.local)
                            || scope
                                .imported_types
                                .insert(item.local.clone(), qualified)
                                .is_some()
                        {
                            return Err(Diagnostic::error(
                                "E1001",
                                item.span,
                                format!("duplicate type-level name '{}'", item.local),
                            ));
                        }
                    }
                    if let Some(qualified) = values {
                        if crate::resolve::builtin_call(&item.local) {
                            return Err(Diagnostic::error(
                                "E1001",
                                item.span,
                                format!("'{}' is a built-in operation", item.local),
                            ));
                        }
                        if scope.values.contains_key(&item.local)
                            || scope
                                .imported_values
                                .insert(item.local.clone(), qualified)
                                .is_some()
                        {
                            return Err(Diagnostic::error(
                                "E1001",
                                item.span,
                                format!("duplicate function '{}'", item.local),
                            ));
                        }
                    }
                }
            }
        }
        let mut ready: VecDeque<_> = remaining
            .iter()
            .enumerate()
            .filter_map(|(id, count)| (*count == 0).then_some(id))
            .collect();
        let mut checked = 0;
        while let Some(id) = ready.pop_front() {
            checked += 1;
            for user in &users[id] {
                remaining[*user] -= 1;
                if remaining[*user] == 0 {
                    ready.push_back(*user);
                }
            }
        }
        if checked != self.modules.len() {
            let member = remaining.iter().position(|count| *count != 0).unwrap();
            let position = targets[member]
                .iter()
                .position(|target| remaining[*target] != 0)
                .unwrap();
            let span = self.modules[member].program.imports[position].span;
            return Err(Diagnostic::error("E1011", span, "cyclic module imports"));
        }
        Ok(Scopes(scopes))
    }
}

struct Scope {
    first_line: usize,
    prefix: String,
    stub: Stub,
    /// Module aliases: a separate namespace used only before `::`.
    imports: BTreeMap<String, usize>,
    types: BTreeMap<String, bool>,
    values: BTreeMap<String, bool>,
    /// Item imports: local name to the defining module's qualified name.
    imported_types: BTreeMap<String, String>,
    imported_values: BTreeMap<String, String>,
    /// Item imports a stub cannot supply, reported at the first use.
    missing_imports: BTreeMap<String, Diagnostic>,
}

impl Scope {
    /// The public type-level and value-level declarations named by an item
    /// import. A private declaration is never exposed; the item must be
    /// public on at least one side.
    fn exports(
        &self,
        import: &Import,
        item: &ImportItem,
    ) -> Result<(Option<String>, Option<String>), Diagnostic> {
        let public = |names: &BTreeMap<String, bool>| {
            (names.get(&item.name) == Some(&true)).then(|| self.qualified(&item.name))
        };
        let (types, values) = (public(&self.types), public(&self.values));
        if types.is_none() && values.is_none() {
            let path = format!("{}::{}::{}", import.package, import.module, item.name);
            return Err(
                if self.types.contains_key(&item.name) || self.values.contains_key(&item.name) {
                    Diagnostic::error("E1012", item.span, format!("'{path}' is module-private"))
                } else {
                    self.missing(item.span, &path, &item.name)
                },
            );
        }
        Ok((types, values))
    }

    /// An item this module does not define, by what kind of stub it is.
    fn missing(&self, span: Span, path: &str, item: &str) -> Diagnostic {
        match &self.stub {
            Stub::Undeclared => Diagnostic::error(
                "E1012",
                span,
                format!("'{path}' belongs to a module the build does not declare as a dependency"),
            ),
            Stub::Interface { deferred, .. } if !deferred.contains(item) => Diagnostic::error(
                "E1012",
                span,
                format!("'{path}' is not public in its dependency interface"),
            ),
            _ => Diagnostic::error("E1002", span, format!("unknown imported item '{path}'")),
        }
    }

    fn qualified(&self, name: &str) -> String {
        // '$' cannot occur in a source name; an authored name cannot bypass
        // the public export lookup by spelling an internal identity.
        format!("$p{}::{name}", self.prefix)
    }
}

/// A scope's own declarations (with their visibility) and its item imports
/// in one namespace.
type Names = fn(&Scope) -> (&BTreeMap<String, bool>, &BTreeMap<String, String>);

pub(crate) struct Scopes(Vec<Scope>);

impl Scopes {
    fn scope(&self, span: Span) -> &Scope {
        let index = self
            .0
            .partition_point(|scope| scope.first_line <= span.line);
        &self.0[index - 1]
    }

    pub fn function(&self, name: &mut String, span: Span) -> Result<(), Diagnostic> {
        self.name(name, span, |scope| (&scope.values, &scope.imported_values))
    }

    pub fn constructor(
        &self,
        name: &mut String,
        generics: &[GenericParam],
        span: Span,
    ) -> Result<(), Diagnostic> {
        if !generics.iter().any(|parameter| &parameter.name == name) {
            self.name(name, span, |scope| (&scope.types, &scope.imported_types))?;
        }
        Ok(())
    }

    fn name(&self, name: &mut String, span: Span, names: Names) -> Result<(), Diagnostic> {
        let source = self.scope(span);
        if let Some((alias, item)) = name.split_once("::") {
            let scope = &self.0[*source.imports.get(alias).ok_or_else(|| {
                Diagnostic::error("E1011", span, format!("unknown import alias '{alias}'"))
            })?];
            // Only the target's own declarations: imports are not re-exported.
            match names(scope).0.get(item) {
                Some(true) => *name = scope.qualified(item),
                Some(false) => {
                    return Err(Diagnostic::error(
                        "E1012",
                        span,
                        format!("'{name}' is module-private"),
                    ))
                }
                None => return Err(scope.missing(span, name, item)),
            }
        } else if names(source).0.contains_key(name) {
            *name = source.qualified(name);
        } else if let Some(qualified) = names(source).1.get(name) {
            name.clone_from(qualified);
        } else if let Some(diagnostic) = source.missing_imports.get(name) {
            return Err(diagnostic.clone());
        }
        Ok(())
    }

    pub fn caps(&self, caps: &mut BTreeSet<String>, span: Span) -> Result<(), Diagnostic> {
        for mut cap in std::mem::take(caps) {
            self.name(&mut cap, span, |scope| {
                (&scope.types, &scope.imported_types)
            })?;
            if !caps.insert(cap) {
                return Err(Diagnostic::error(
                    "E2002",
                    span,
                    "duplicate capability via an import alias",
                ));
            }
        }
        Ok(())
    }

    pub fn ty(&self, ty: &mut Ty, generics: &[GenericParam], span: Span) -> Result<(), Diagnostic> {
        match ty {
            Ty::Resource(name, caps) => {
                if !generics.iter().any(|parameter| &parameter.name == name) {
                    self.name(name, span, |scope| (&scope.types, &scope.imported_types))?;
                }
                self.caps(caps, span)?;
            }
            Ty::Apply(name, args) => {
                if !generics.iter().any(|parameter| &parameter.name == name) {
                    self.name(name, span, |scope| (&scope.types, &scope.imported_types))?;
                }
                for arg in args.iter_mut() {
                    self.ty(arg, generics, span)?;
                }
                // The unqualified M0 spelling remains available in modules
                // without a local Option declaration. Imports resolve normally.
                if name == "Option" {
                    let [inner]: [Ty; 1] = std::mem::take(args).try_into().map_err(|_| {
                        Diagnostic::error("E2012", span, "'Option' requires 1 type argument")
                    })?;
                    *ty = Ty::Option(Box::new(inner), Cases::BOTH);
                }
            }
            Ty::SharedRef(inner)
            | Ty::MutRef(inner)
            | Ty::Slice(inner)
            | Ty::SliceMut(inner)
            | Ty::Option(inner, _) => self.ty(inner, generics, span)?,
            _ => {}
        }
        Ok(())
    }

    fn merge(&self, modules: Vec<Module>) -> Result<Program, Diagnostic> {
        let mut output = Program {
            module_lines: self.0.iter().map(|scope| scope.first_line).collect(),
            records: Default::default(),
            types: Vec::new(),
            functions: Vec::new(),
            imports: Vec::new(),
        };
        for (id, module) in modules.into_iter().enumerate() {
            let base = output.functions.len();
            let scope = &self.0[id];
            for mut declaration in module.program.types {
                declaration.name = scope.qualified(&declaration.name);
                if let Some(destructor) = &mut declaration.destructor {
                    destructor.function += base;
                }
                for field in &mut declaration.fields {
                    self.ty(&mut field.ty, &declaration.generics, field.span)?;
                }
                output.types.push(declaration);
            }
            for mut function in module.program.functions {
                function.name = scope.qualified(&function.name);
                if let Some(owner) = &mut function.destructor {
                    *owner = scope.qualified(owner);
                }
                for param in &mut function.params {
                    self.ty(&mut param.ty, &function.generics, param.span)?;
                    self.caps(&mut param.consumed, param.span)?;
                }
                self.ty(&mut function.result, &function.generics, function.span)?;
                if let Some(clauses) = &mut function.ownership {
                    for clause in clauses {
                        if let crate::ownership::Clause::Consume { input, caps } = clause {
                            self.caps(caps, input.span)?;
                        }
                    }
                }
                output.functions.push(function);
            }
        }
        Ok(output)
    }
}

/// B6: check one in-memory module of its own package at `module_path` (the
/// requested identity without the package), for interface export.
///
/// `scope` sees the parsed module before name resolution and may reject
/// declarations outside the interface subset. Each imported module becomes a
/// stub chosen by `stub(alias, module)`: empty, or declaring what the
/// dependency's interface supplies. Returns the module's parsed functions
/// (source names), the checked program, whose functions keep that order, and
/// the package alias of each internal package number (`root` first).
pub(crate) fn check_module_source(
    source: &str,
    module_path: &str,
    scope: impl FnOnce(&Program) -> Result<(), Diagnostic> + Send,
    stub: impl Fn(&str, &str) -> Stub + Send,
) -> Result<(Vec<Function>, CheckedProgram, Vec<String>), Diagnostic> {
    crate::compiler_stack::run(|| check_module_inner(source, module_path, scope, stub))
}

fn check_module_inner(
    source: &str,
    module_path: &str,
    scope: impl FnOnce(&Program) -> Result<(), Diagnostic> + Send,
    stub: impl Fn(&str, &str) -> Stub,
) -> Result<(Vec<Function>, CheckedProgram, Vec<String>), Diagnostic> {
    let mut loader = Loader {
        stubs: true,
        ..Loader::default()
    };
    loader.packages.push(Package::default());
    let first_line = 2;
    let program = crate::syntax::parse_module(source, first_line, &mut loader.next_parameter)?;
    scope(&program)?;
    let functions = program.functions.clone();
    let imports: Vec<(String, String)> = program
        .imports
        .iter()
        .map(|import| (import.package.clone(), import.module.clone()))
        .collect();
    loader.sources.push(Source {
        path: PathBuf::from("<interface>"),
        text: source.to_owned(),
        first_line,
    });
    // `root::` in an import names the importing module's own package.
    loader.packages[0].modules.insert(module_path.to_owned(), 0);
    loader.modules.push(Module {
        package: 0,
        path: module_path.to_owned(),
        program,
        stub: Stub::Open,
    });
    let mut aliases = vec!["root".to_owned()];
    for (alias, module) in imports {
        let kind = stub(&alias, &module);
        let package = if alias == "root" {
            0
        } else if let Some(id) = loader.packages[0].dependencies.get(&alias) {
            *id
        } else {
            let id = loader.packages.len();
            loader.packages.push(Package::default());
            loader.packages[0].dependencies.insert(alias.clone(), id);
            aliases.push(alias);
            id
        };
        if loader.packages[package].modules.contains_key(&module) {
            continue;
        }
        let previous = loader.sources.last().expect("target source");
        let first_line =
            previous.first_line + previous.text.bytes().filter(|b| *b == b'\n').count() + 1;
        let id = loader.modules.len();
        let text = match &kind {
            Stub::Interface { text, .. } => text.clone(),
            _ => String::new(),
        };
        let program = crate::syntax::parse_module(&text, first_line, &mut loader.next_parameter)?;
        loader.sources.push(Source {
            path: PathBuf::from("<stub>"),
            text,
            first_line,
        });
        loader.packages[package].modules.insert(module.clone(), id);
        loader.modules.push(Module {
            package,
            path: module,
            program,
            stub: kind,
        });
    }
    let scopes = loader.scopes()?;
    let program = scopes.merge(std::mem::take(&mut loader.modules))?;
    let checked = crate::check_program(program, Some(&scopes))?;
    Ok((functions, checked, aliases))
}

pub fn compile_project(path: &Path) -> Result<ProjectProgram, ProjectError> {
    crate::compiler_stack::run(|| Ok(compile_project_inner(path)))
        .map_err(|diagnostic| error(path, "", diagnostic))?
}

fn compile_project_inner(path: &Path) -> Result<ProjectProgram, ProjectError> {
    let mut loader = Loader::default();
    let root = loader.package(path, 0)?;
    let scopes = loader
        .scopes()
        .map_err(|e| loader.diagnostic(path, "", e))?;
    let entries = loader.packages[root]
        .modules
        .get("main")
        .map(|id| {
            let scope = &scopes.0[*id];
            scope
                .values
                .keys()
                .filter(|name| !name.starts_with('$'))
                .map(|name| (name.clone(), scope.qualified(name)))
                .collect()
        })
        .unwrap_or_default();
    let program = scopes
        .merge(std::mem::take(&mut loader.modules))
        .and_then(|program| crate::check_program(program, Some(&scopes)))
        .map_err(|e| loader.diagnostic(path, "", e))?;
    let mut program = program;
    program.project_entries = Some(entries);
    program.source_map = loader
        .sources
        .iter()
        .map(|source| {
            (
                source.first_line,
                source.path.to_string_lossy().into_owned(),
            )
        })
        .collect();
    let inputs = loader
        .source_ids
        .into_iter()
        .chain(loader.manifest_ids.into_keys())
        .collect();
    Ok(ProjectProgram {
        program,
        manifests: loader.manifests,
        inputs,
        sources: loader.sources,
    })
}
