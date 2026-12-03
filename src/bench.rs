//! `agentic bench`: a small A/B of the agentic install on the user's own repository (docs/user-bench.md).
//!
//! This module reads the tasks file, checks the setup, prints the plan, and asks for confirmation. The runs
//! themselves use the SDLC benchmark harness (`scripts/bench_sdlc.py` and `scripts/bench_user.py`), which the
//! binary embeds and writes to `<out>/harness/`. The user's checkout is only read: every run works in a clone.

use crate::{hookmerge, ui};
use serde_json::{json, Map, Value};
use std::io::{IsTerminal, Write};
use std::path::{Path, PathBuf};
use std::process::Command;

pub const TASKS_REL: &str = ".agentic/bench/tasks.yml";
const TEMPLATE: &str = include_str!("bench/tasks.yml");
const HOSTS: [&str; 3] = ["claude", "codex", "opencode"];
/// The `--agent-cmd` host: a stub or wrapper command instead of a host CLI.
const CUSTOM_HOST: &str = "custom";
const DEFAULT_SECONDS: u64 = 480;
const MAX_RUNS: u32 = 5;
/// Written into every out directory; the harness removes paths only below a directory with this file.
const OUT_MARKER: &str = ".agentic-bench-out";

/// Harness files, at their repository paths (the scripts find each other through them).
const HARNESS: [(&str, &str); 7] = [
    (
        "scripts/bench_user.py",
        include_str!("../scripts/bench_user.py"),
    ),
    (
        "scripts/bench_sdlc.py",
        include_str!("../scripts/bench_sdlc.py"),
    ),
    (
        "scripts/pilot_jev.py",
        include_str!("../scripts/pilot_jev.py"),
    ),
    (
        "scripts/blackbox_jev.py",
        include_str!("../scripts/blackbox_jev.py"),
    ),
    (
        "extensions/codex/hooks/jev/api.py",
        include_str!("../extensions/codex/hooks/jev/api.py"),
    ),
    (
        "tests/notify/fake_telegram.py",
        include_str!("../tests/notify/fake_telegram.py"),
    ),
    (
        "tests/bench/prices.json",
        include_str!("../tests/bench/prices.json"),
    ),
];

const USAGE: &str =
    "Usage: agentic bench [--project-dir <dir>] [--tasks <file>] [--hosts claude|codex|opencode] \
[--runs 1..5] [--out <dir>] [--timeout <seconds>] [--agent-cmd <cmd>] [--dry-run] [--yes]\n       \
agentic bench --init [--project-dir <dir>] [--force]";

#[derive(Debug, Default, PartialEq)]
struct Opts {
    project_dir: String,
    tasks: Option<String>,
    hosts: Option<Vec<String>>,
    runs: u32,
    out: Option<String>,
    seconds: u64,
    agent_cmd: Option<String>,
    dry_run: bool,
    yes: bool,
    init: bool,
    force: bool,
}

fn parse_args(rest: &[String]) -> Result<Opts, String> {
    let mut o = Opts {
        project_dir: ".".into(),
        runs: 1,
        seconds: DEFAULT_SECONDS,
        ..Opts::default()
    };
    let mut i = 0;
    while i < rest.len() {
        let arg = rest[i].as_str();
        let (name, inline) = match arg.split_once('=') {
            Some((n, v)) if n.starts_with("--") => (n, Some(v.to_string())),
            _ => (arg, None),
        };
        let mut value = || -> Result<String, String> {
            if let Some(v) = inline.clone() {
                return Ok(v);
            }
            i += 1;
            rest.get(i)
                .filter(|v| !v.starts_with("--"))
                .cloned()
                .ok_or_else(|| format!("{name} requires a value"))
        };
        match name {
            "--project-dir" => o.project_dir = value()?,
            "--tasks" => o.tasks = Some(value()?),
            "--out" => o.out = Some(value()?),
            "--agent-cmd" => o.agent_cmd = Some(value()?),
            "--hosts" => {
                let hosts: Vec<String> = value()?
                    .split(',')
                    .map(|h| h.trim().to_string())
                    .filter(|h| !h.is_empty())
                    .collect();
                if let Some(bad) = hosts.iter().find(|h| !HOSTS.contains(&h.as_str())) {
                    return Err(format!(
                        "--hosts: unknown host '{bad}' (supported: {})",
                        HOSTS.join(", ")
                    ));
                }
                if hosts.is_empty() {
                    return Err("--hosts needs at least one host".into());
                }
                o.hosts = Some(hosts);
            }
            "--runs" => {
                let v = value()?;
                o.runs = v
                    .parse()
                    .ok()
                    .filter(|n| (1..=MAX_RUNS).contains(n))
                    .ok_or_else(|| format!("--runs must be 1..{MAX_RUNS}, got '{v}'"))?;
            }
            "--timeout" => {
                let v = value()?;
                o.seconds = v
                    .parse()
                    .ok()
                    .filter(|n| (10..=3600).contains(n))
                    .ok_or_else(|| format!("--timeout must be 10..3600 seconds, got '{v}'"))?;
            }
            "--dry-run" => o.dry_run = true,
            "--yes" | "-y" => o.yes = true,
            "--init" => o.init = true,
            "--force" => o.force = true,
            _ => return Err(format!("Unknown bench option: {arg}\n{USAGE}")),
        }
        i += 1;
    }
    if o.agent_cmd.is_some() && o.hosts.is_some() {
        return Err("--agent-cmd replaces the host CLI; do not combine it with --hosts".into());
    }
    if o.force && !o.init {
        return Err("--force works only with --init".into());
    }
    Ok(o)
}

impl Opts {
    fn hosts(&self) -> Vec<String> {
        if self.agent_cmd.is_some() {
            return vec![CUSTOM_HOST.into()];
        }
        self.hosts.clone().unwrap_or_else(|| vec!["claude".into()])
    }
}

// ---------------------------------------------------------------------------------------------------------------
// Tasks file: JSON, or a small YAML subset (mappings, lists, quoted and plain scalars, `|`/`>` blocks, `[a, b]`).

#[derive(Debug, Clone, PartialEq)]
pub struct Task {
    pub id: String,
    pub prompt: String,
    pub acceptance: Vec<String>,
    pub diff_contains: Vec<String>,
    pub diff_excludes: Vec<String>,
    pub changed: Vec<String>,
    pub unchanged: Vec<String>,
}

impl Task {
    fn checks(&self) -> usize {
        self.diff_contains.len()
            + self.diff_excludes.len()
            + self.changed.len()
            + self.unchanged.len()
    }

    fn to_json(&self) -> Value {
        json!({
            "id": self.id, "prompt": self.prompt, "acceptance": self.acceptance,
            "diff_contains": self.diff_contains, "diff_excludes": self.diff_excludes,
            "changed": self.changed, "unchanged": self.unchanged,
        })
    }
}

#[derive(Debug, Clone, PartialEq)]
pub struct TaskFile {
    pub setup: Vec<String>,
    pub tasks: Vec<Task>,
}

pub fn parse_tasks(text: &str) -> Result<TaskFile, String> {
    let trimmed = text.trim_start_matches('\u{feff}').trim_start();
    let value = if trimmed.starts_with('{') {
        serde_json::from_str(trimmed).map_err(|e| format!("invalid JSON: {e}"))?
    } else {
        yaml::parse(text)?
    };
    validate(&value)
}

fn string_list(value: &Value, what: &str) -> Result<Vec<String>, String> {
    match value {
        Value::String(s) if s.trim().is_empty() => Ok(Vec::new()),
        Value::String(s) => Ok(vec![s.clone()]),
        Value::Array(items) => items
            .iter()
            .map(|item| match item {
                Value::String(s) if !s.trim().is_empty() => Ok(s.clone()),
                _ => Err(format!("{what}: every item must be a non-empty string")),
            })
            .collect(),
        Value::Null => Ok(Vec::new()),
        _ => Err(format!("{what}: expected a list of strings")),
    }
}

fn validate(value: &Value) -> Result<TaskFile, String> {
    let top = value
        .as_object()
        .ok_or("the tasks file must be a mapping with a `tasks` list")?;
    if let Some(key) = top
        .keys()
        .find(|k| !["setup", "tasks"].contains(&k.as_str()))
    {
        return Err(format!(
            "unknown top-level key '{key}' (allowed: setup, tasks)"
        ));
    }
    let setup = string_list(top.get("setup").unwrap_or(&Value::Null), "setup")?;
    let items = top
        .get("tasks")
        .and_then(Value::as_array)
        .filter(|t| !t.is_empty())
        .ok_or("`tasks` must be a non-empty list")?;
    let id_re = regex::Regex::new(r"^[a-z0-9][a-z0-9_-]{0,39}$").unwrap();
    let mut tasks: Vec<Task> = Vec::new();
    for (index, item) in items.iter().enumerate() {
        let n = index + 1;
        let map = item
            .as_object()
            .ok_or(format!("task {n}: expected a mapping"))?;
        const KEYS: [&str; 7] = [
            "id",
            "prompt",
            "acceptance",
            "diff_contains",
            "diff_excludes",
            "changed",
            "unchanged",
        ];
        if let Some(key) = map.keys().find(|k| !KEYS.contains(&k.as_str())) {
            return Err(format!(
                "task {n}: unknown key '{key}' (allowed: {})",
                KEYS.join(", ")
            ));
        }
        let text = |key: &str| map.get(key).and_then(Value::as_str).unwrap_or("").trim();
        let id = text("id").to_string();
        if !id_re.is_match(&id) {
            return Err(format!(
                "task {n}: `id` must be 1-40 characters of a-z, 0-9, '-', '_' (got '{id}')"
            ));
        }
        if tasks.iter().any(|t| t.id == id) {
            return Err(format!("task {n}: duplicate id '{id}'"));
        }
        let prompt = map
            .get("prompt")
            .and_then(Value::as_str)
            .filter(|p| !p.trim().is_empty())
            .ok_or(format!("task '{id}': `prompt` is required"))?
            .to_string();
        let list = |key: &str| {
            string_list(
                map.get(key).unwrap_or(&Value::Null),
                &format!("task '{id}': {key}"),
            )
        };
        let task = Task {
            acceptance: list("acceptance")?,
            diff_contains: list("diff_contains")?,
            diff_excludes: list("diff_excludes")?,
            changed: list("changed")?,
            unchanged: list("unchanged")?,
            id,
            prompt,
        };
        if task.acceptance.is_empty() && task.checks() == 0 {
            return Err(format!(
                "task '{}': give at least one `acceptance` command or diff check",
                task.id
            ));
        }
        tasks.push(task);
    }
    Ok(TaskFile { setup, tasks })
}

mod yaml {
    //! The YAML subset of a tasks file. Errors name the line; unsupported syntax (anchors, tags, multi-document
    //! streams, flow mappings) is an error rather than a guess.
    use serde_json::{Map, Value};

    struct Line {
        no: usize,
        indent: usize,
        text: String,
    }

    pub fn parse(text: &str) -> Result<Value, String> {
        let mut lines = Vec::new();
        for (index, raw) in text.lines().enumerate() {
            let raw = raw.trim_end_matches('\r');
            let body = raw.trim_start_matches(' ');
            if body.starts_with('\t') {
                return Err(format!(
                    "line {}: use spaces, not tabs, for indentation",
                    index + 1
                ));
            }
            lines.push(Line {
                no: index + 1,
                indent: raw.len() - body.len(),
                text: body.trim_end().to_string(),
            });
        }
        let mut parser = Parser { lines, pos: 0 };
        parser.skip_blank();
        if parser.pos >= parser.lines.len() {
            return Err("the tasks file is empty".into());
        }
        if parser.lines[parser.pos].text == "---" {
            parser.pos += 1;
            parser.skip_blank();
        }
        let indent = parser.lines.get(parser.pos).map_or(0, |l| l.indent);
        let value = parser.block(indent)?;
        parser.skip_blank();
        if let Some(line) = parser.lines.get(parser.pos) {
            return Err(format!("line {}: unexpected indentation", line.no));
        }
        Ok(value)
    }

    struct Parser {
        lines: Vec<Line>,
        pos: usize,
    }

    fn significant(line: &Line) -> bool {
        !line.text.is_empty() && !line.text.starts_with('#')
    }

    impl Parser {
        fn skip_blank(&mut self) {
            while self.pos < self.lines.len() && !significant(&self.lines[self.pos]) {
                self.pos += 1;
            }
        }

        fn block(&mut self, indent: usize) -> Result<Value, String> {
            self.skip_blank();
            let line = &self.lines[self.pos];
            if line.text == "-" || line.text.starts_with("- ") {
                self.sequence(indent)
            } else {
                self.mapping(indent)
            }
        }

        fn sequence(&mut self, indent: usize) -> Result<Value, String> {
            let mut items = Vec::new();
            loop {
                self.skip_blank();
                let Some(line) = self.lines.get(self.pos) else {
                    break;
                };
                if line.indent < indent {
                    break;
                }
                if line.indent > indent || !(line.text == "-" || line.text.starts_with("- ")) {
                    return Err(format!("line {}: expected a `- ` list item", line.no));
                }
                let rest = line.text[1..].trim_start().to_string();
                if rest.is_empty() {
                    self.pos += 1;
                    self.skip_blank();
                    match self.lines.get(self.pos) {
                        Some(next) if next.indent > indent => {
                            let inner = next.indent;
                            items.push(self.block(inner)?);
                        }
                        _ => items.push(Value::Null),
                    }
                } else if key_value(&rest).is_some() {
                    // `- key: value` opens a mapping whose keys align with `key`.
                    let offset = line.text.len() - rest.len();
                    let inner = indent + offset;
                    self.lines[self.pos].indent = inner;
                    self.lines[self.pos].text = rest;
                    items.push(self.mapping(inner)?);
                } else {
                    let no = line.no;
                    self.pos += 1;
                    items.push(Value::String(scalar(&rest, no)?));
                }
            }
            Ok(Value::Array(items))
        }

        fn mapping(&mut self, indent: usize) -> Result<Value, String> {
            let mut map = Map::new();
            loop {
                self.skip_blank();
                let Some(line) = self.lines.get(self.pos) else {
                    break;
                };
                if line.indent < indent || (line.indent == indent && line.text.starts_with('-')) {
                    break;
                }
                let no = line.no;
                if line.indent > indent {
                    return Err(format!("line {no}: unexpected indentation"));
                }
                let (key, rest) =
                    key_value(&line.text).ok_or(format!("line {no}: expected `key: value`"))?;
                if map.contains_key(&key) {
                    return Err(format!("line {no}: duplicate key '{key}'"));
                }
                self.pos += 1;
                let rest = strip_comment(&rest).trim().to_string();
                let value = if rest.is_empty() {
                    self.skip_blank();
                    match self.lines.get(self.pos) {
                        Some(next) if next.indent > indent => {
                            let inner = next.indent;
                            self.block(inner)?
                        }
                        // YAML allows a list at the key's own indentation.
                        Some(next) if next.indent == indent && next.text.starts_with("- ") => {
                            self.sequence(indent)?
                        }
                        _ => Value::Null,
                    }
                } else if rest.starts_with('|') || rest.starts_with('>') {
                    Value::String(self.block_scalar(indent, &rest, no)?)
                } else if rest.starts_with('[') {
                    Value::Array(flow_list(&rest, no)?)
                } else if rest.starts_with(['{', '&', '*', '!']) {
                    return Err(format!("line {no}: unsupported YAML syntax '{rest}'"));
                } else {
                    Value::String(scalar(&rest, no)?)
                };
                map.insert(key, value);
            }
            Ok(Value::Object(map))
        }

        fn block_scalar(
            &mut self,
            indent: usize,
            header: &str,
            no: usize,
        ) -> Result<String, String> {
            let folded = header.starts_with('>');
            let chomp = &header[1..];
            if !["", "-", "+"].contains(&chomp) {
                return Err(format!("line {no}: unsupported block header '{header}'"));
            }
            let mut body: Vec<String> = Vec::new();
            let mut block_indent = None;
            while let Some(line) = self.lines.get(self.pos) {
                if line.text.is_empty() {
                    body.push(String::new());
                    self.pos += 1;
                    continue;
                }
                if line.indent <= indent {
                    break;
                }
                let at = *block_indent.get_or_insert(line.indent);
                if line.indent < at {
                    return Err(format!(
                        "line {}: block text is less indented than its first line",
                        line.no
                    ));
                }
                body.push(format!("{}{}", " ".repeat(line.indent - at), line.text));
                self.pos += 1;
            }
            while body.last().is_some_and(|l| l.is_empty()) {
                body.pop();
            }
            let mut text = if folded {
                let mut out = String::new();
                for line in &body {
                    if line.is_empty() {
                        out.push('\n');
                    } else {
                        if !out.is_empty() && !out.ends_with('\n') {
                            out.push(' ');
                        }
                        out.push_str(line);
                    }
                }
                out
            } else {
                body.join("\n")
            };
            if chomp != "-" && !text.is_empty() {
                text.push('\n');
            }
            Ok(text)
        }
    }

    /// `key: rest` or `key:` with a simple key; None for anything else.
    fn key_value(text: &str) -> Option<(String, String)> {
        let (key, rest) = match text.split_once(": ") {
            Some((k, r)) => (k, r.to_string()),
            None => (text.strip_suffix(':')?, String::new()),
        };
        let ok = !key.is_empty()
            && key
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-');
        ok.then(|| (key.to_string(), rest))
    }

    /// Text before a ` #` comment outside quotes.
    fn strip_comment(text: &str) -> &str {
        let mut quote: Option<char> = None;
        let mut previous = ' ';
        for (index, c) in text.char_indices() {
            match quote {
                Some('"') if c == '\\' => {}
                Some(q) if c == q && previous != '\\' => quote = None,
                Some(_) => {}
                None if c == '"' || c == '\'' => quote = Some(c),
                None if c == '#' && previous.is_whitespace() => return &text[..index],
                None => {}
            }
            previous = c;
        }
        text
    }

    fn scalar(text: &str, no: usize) -> Result<String, String> {
        let value = strip_comment(text).trim();
        if let Some(inner) = value.strip_prefix('\'') {
            let inner = inner
                .strip_suffix('\'')
                .ok_or(format!("line {no}: unclosed single quote"))?;
            return Ok(inner.replace("''", "'"));
        }
        if let Some(inner) = value.strip_prefix('"') {
            let inner = inner
                .strip_suffix('"')
                .ok_or(format!("line {no}: unclosed double quote"))?;
            let mut out = String::new();
            let mut chars = inner.chars();
            while let Some(c) = chars.next() {
                if c != '\\' {
                    out.push(c);
                    continue;
                }
                match chars.next() {
                    Some('n') => out.push('\n'),
                    Some('t') => out.push('\t'),
                    Some(other) => out.push(other),
                    None => return Err(format!("line {no}: bad escape at the end of a string")),
                }
            }
            return Ok(out);
        }
        Ok(value.to_string())
    }

    fn flow_list(text: &str, no: usize) -> Result<Vec<Value>, String> {
        let inner = strip_comment(text)
            .trim()
            .strip_prefix('[')
            .and_then(|r| r.strip_suffix(']'))
            .ok_or(format!("line {no}: a `[` list must close on the same line"))?;
        let mut items = Vec::new();
        let (mut current, mut quote) = (String::new(), None::<char>);
        for c in inner.chars() {
            match (quote, c) {
                (Some(q), _) if c == q => {
                    quote = None;
                    current.push(c);
                }
                (Some(_), _) => current.push(c),
                (None, '"' | '\'') => {
                    quote = Some(c);
                    current.push(c);
                }
                (None, ',') => items.push(std::mem::take(&mut current)),
                _ => current.push(c),
            }
        }
        items.push(current);
        items
            .iter()
            .filter(|item| !item.trim().is_empty())
            .map(|item| scalar(item, no).map(Value::String))
            .collect()
    }
}

// ---------------------------------------------------------------------------------------------------------------
// Plan and run.

fn git(dir: &Path, args: &[&str]) -> Option<String> {
    let out = Command::new("git")
        .arg("-C")
        .arg(dir)
        .args(args)
        .output()
        .ok()?;
    out.status
        .success()
        .then(|| String::from_utf8_lossy(&out.stdout).trim_end().to_string())
}

fn on_path(name: &str) -> bool {
    std::env::var_os("PATH")
        .is_some_and(|paths| std::env::split_paths(&paths).any(|dir| dir.join(name).is_file()))
}

/// An absolute path without `.` and `..`; the existing part has its symlinks resolved, so it compares with the
/// canonical project path.
fn resolve(path: &str) -> std::io::Result<PathBuf> {
    let mut clean = PathBuf::new();
    for part in std::path::absolute(path)?.components() {
        match part {
            std::path::Component::ParentDir => {
                clean.pop();
            }
            std::path::Component::CurDir => {}
            other => clean.push(other),
        }
    }
    let mut base = clean.clone();
    let mut rest = Vec::new();
    while !base.exists() {
        let Some(name) = base.file_name().map(|n| n.to_os_string()) else {
            break;
        };
        rest.push(name);
        base.pop();
    }
    let mut out = std::fs::canonicalize(&base).unwrap_or(base);
    out.extend(rest.iter().rev());
    Ok(out)
}

/// The git work tree that contains `path` (or its nearest existing ancestor), if any.
fn enclosing_repo(path: &Path) -> Option<String> {
    let mut probe = path.to_path_buf();
    while !probe.exists() {
        probe = probe.parent()?.to_path_buf();
    }
    git(&probe, &["rev-parse", "--show-toplevel"])
}

fn default_out(project: &Path, head: &str) -> PathBuf {
    let name: String = project
        .file_name()
        .map(|n| n.to_string_lossy().to_string())
        .unwrap_or_else(|| "project".into())
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '-' || c == '_' {
                c
            } else {
                '-'
            }
        })
        .collect();
    std::env::temp_dir()
        .join("agentic-user-bench")
        .join(format!("{name}-{}", &head[..head.len().min(12)]))
}

/// What the agentic variant installs: `config` (the project's `.agentic.json`) or `default`.
fn install_summary(
    project: &Path,
    head: &str,
    hosts: &[String],
) -> Result<(String, String, Vec<String>), String> {
    let mut notes = Vec::new();
    let name = crate::PROJECT_MANIFEST_NAME;
    // Both variants come from HEAD, so the selection must too: an uncommitted manifest would measure an install
    // that the plain variant cannot strip.
    let committed = git(project, &["show", &format!("{head}:{name}")]);
    let local = std::fs::read_to_string(project.join(name)).ok();
    match (&committed, &local) {
        (None, Some(_)) => {
            return Err(format!(
                "{name} is not committed; the bench copies HEAD. Commit it, or move it away to bench a default install."
            ))
        }
        (Some(c), Some(l)) if c.trim_end() != l.trim_end() => {
            return Err(format!(
                "{name} has uncommitted changes; the bench copies HEAD. Commit or revert them first."
            ))
        }
        _ => {}
    }
    if committed.is_none()
        && git(project, &["ls-tree", "--name-only", head, ".agent/"]).is_some_and(|s| !s.is_empty())
    {
        notes.push(format!(
            "HEAD has agentic files (.agent/) but no committed {name}: the plain variant keeps them"
        ));
    }
    let manifest = committed.and_then(|t| serde_json::from_str::<Value>(&t).ok());
    let Some(manifest) = manifest else {
        let real: Vec<&str> = hosts
            .iter()
            .map(String::as_str)
            .filter(|h| *h != CUSTOM_HOST)
            .collect();
        let agent_os = if real.is_empty() {
            "claude".to_string()
        } else {
            real.join(",")
        };
        notes.push(format!(
            "no {} in the project: the agentic variant uses a default install",
            crate::PROJECT_MANIFEST_NAME
        ));
        return Ok((
            "default".into(),
            format!(
                "agentic install --agent-os {agent_os} --areas software \
                 --specializations software.backend,software.general"
            ),
            notes,
        ));
    };
    let settings = &manifest["settings"];
    let list = |key: &str| -> Vec<String> {
        settings[key]
            .as_array()
            .map(|a| {
                a.iter()
                    .filter_map(|v| v.as_str().map(String::from))
                    .collect()
            })
            .unwrap_or_default()
    };
    let agent_os = list("agent_os");
    for host in hosts.iter().filter(|h| h.as_str() != CUSTOM_HOST) {
        if !agent_os.contains(host) {
            notes.push(format!(
                "the project's install has no `{host}` files (agent_os: {}); the agentic variant adds little for {host}",
                agent_os.join(",")
            ));
        }
    }
    Ok((
        "config".into(),
        format!(
            "the project's {} selection: agent_os {}, areas {}, specializations {}, profile {}",
            crate::PROJECT_MANIFEST_NAME,
            agent_os.join(","),
            list("areas").join(","),
            list("specializations").join(","),
            settings["profile"].as_str().unwrap_or("lean"),
        ),
        notes,
    ))
}

struct Plan {
    project: PathBuf,
    head: String,
    /// The tasks file, relative to the project, when it lies inside it.
    tasks_rel: Option<String>,
    tasks_path: PathBuf,
    file: TaskFile,
    hosts: Vec<String>,
    out: PathBuf,
    install: String,
    install_text: String,
    notes: Vec<String>,
}

impl Plan {
    fn agent_runs(&self, runs: u32) -> usize {
        self.file.tasks.len() * 2 * self.hosts.len() * runs as usize
    }

    fn render(&self, o: &Opts) -> String {
        let runs = self.agent_runs(o.runs);
        let worst = (runs as u64 * o.seconds).div_ceil(60);
        let mut s = String::new();
        s.push_str("agentic bench plan\n");
        s.push_str(&format!(
            "  project:    {} (HEAD {})\n",
            self.project.display(),
            &self.head[..12]
        ));
        s.push_str(&format!(
            "  tasks:      {} ({} task(s))\n",
            self.tasks_path.display(),
            self.file.tasks.len()
        ));
        s.push_str("  variants:   plain = HEAD without agentic files\n");
        s.push_str(&format!(
            "              agentic = HEAD + {}\n",
            self.install_text
        ));
        match &o.agent_cmd {
            Some(cmd) => s.push_str(&format!(
                "  agent:      custom command `{cmd}` (prompt on stdin)\n"
            )),
            None => s.push_str(&format!("  hosts:      {}\n", self.hosts.join(", "))),
        }
        s.push_str(&format!(
            "  runs:       {} per task, variant and host\n",
            o.runs
        ));
        s.push_str(&format!("  out:        {}\n", self.out.display()));
        s.push_str(&format!(
            "  agent runs: {runs} ({} task(s) x 2 variants x {} host(s) x {} run(s))\n",
            self.file.tasks.len(),
            self.hosts.len(),
            o.runs
        ));
        s.push_str(&format!(
            "  time cap:   {} s per run; worst case about {worst} min in total\n",
            o.seconds
        ));
        if o.agent_cmd.is_none() {
            s.push_str(
                "  cost:       every run is a headless agent session on your account; it spends tokens or money.\n",
            );
        }
        if !self.file.setup.is_empty() {
            s.push_str(&format!("  setup:      {}\n", self.file.setup.join(" && ")));
        }
        for task in &self.file.tasks {
            let accept = if task.acceptance.is_empty() {
                "no commands".to_string()
            } else {
                task.acceptance
                    .iter()
                    .map(|c| format!("`{c}`"))
                    .collect::<Vec<_>>()
                    .join(", ")
            };
            s.push_str(&format!(
                "  - {}: acceptance {accept}; {} diff check(s)\n",
                task.id,
                task.checks()
            ));
        }
        for note in &self.notes {
            s.push_str(&format!("  note: {note}\n"));
        }
        s
    }
}

fn build_plan(o: &Opts) -> Result<Plan, String> {
    let project = std::fs::canonicalize(&o.project_dir)
        .map_err(|e| format!("--project-dir {}: {e}", o.project_dir))?;
    let top = git(&project, &["rev-parse", "--show-toplevel"])
        .ok_or_else(|| format!("{} is not a git repository", project.display()))?;
    let top = std::fs::canonicalize(&top).unwrap_or_else(|_| PathBuf::from(&top));
    if top != project {
        return Err(format!(
            "run the bench on the repository root ({}), not a subdirectory",
            top.display()
        ));
    }
    let head = git(&project, &["rev-parse", "HEAD"])
        .ok_or("the repository has no commit yet; the bench copies HEAD")?;
    let mut notes = Vec::new();
    // The tasks file usually lives in `.agentic/`; it is not project work.
    let dirty = git(&project, &["status", "--porcelain", "-z"]).is_some_and(|s| {
        s.split('\0')
            .any(|e| e.len() > 3 && !e[3..].starts_with(".agentic/"))
    });
    if dirty {
        notes.push("the checkout has uncommitted changes; the bench uses HEAD only".into());
    }
    let tasks_path = match &o.tasks {
        Some(t) => resolve(t).map_err(|e| format!("--tasks {t}: {e}"))?,
        None => project.join(TASKS_REL),
    };
    let text = std::fs::read_to_string(&tasks_path).map_err(|e| {
        if o.tasks.is_none() {
            format!(
                "no tasks file at {} ({e}). Run `agentic bench --init` to write a starter file.",
                tasks_path.display()
            )
        } else {
            format!("{}: {e}", tasks_path.display())
        }
    })?;
    let file = parse_tasks(&text).map_err(|e| format!("{}: {e}", tasks_path.display()))?;
    if let Some(errors) = python_pattern_errors(&file) {
        if !errors.is_empty() {
            return Err(format!("{}: {}", tasks_path.display(), errors.join("; ")));
        }
    } else {
        notes.push("regular expressions not checked: Python 3 is missing".into());
    }
    let tasks_rel = tasks_path
        .strip_prefix(&project)
        .ok()
        .map(|r| r.to_string_lossy().to_string());
    let hosts = o.hosts();
    let out = match &o.out {
        Some(out) => resolve(out).map_err(|e| format!("--out {out}: {e}"))?,
        None => default_out(&project, &head),
    };
    if out.starts_with(&project) {
        return Err(
            "--out must be outside the project: the runs must not change your checkout".into(),
        );
    }
    if project.starts_with(&out) {
        return Err("--out must not contain the project".into());
    }
    let used = std::fs::read_dir(&out).is_ok_and(|mut d| d.next().is_some());
    if used && !out.join(OUT_MARKER).is_file() {
        return Err(format!(
            "--out {} is not empty and was not made by agentic bench; use a new or empty directory",
            out.display()
        ));
    }
    if let Some(repo) = enclosing_repo(&out) {
        return Err(format!(
            "--out {} is inside the git repository {repo}; agents there would read its guidance. \
             Use a directory outside any repository.",
            out.display()
        ));
    }
    let (install, install_text, more) = install_summary(&project, &head, &hosts)?;
    notes.extend(more);
    for host in hosts.iter().filter(|h| h.as_str() != CUSTOM_HOST) {
        if !on_path(host) {
            notes.push(format!("`{host}` is not on PATH; a real run needs it"));
        }
    }
    Ok(Plan {
        project,
        head,
        tasks_rel,
        tasks_path,
        file,
        hosts,
        out,
        install,
        install_text,
        notes,
    })
}

fn init(o: &Opts) -> crate::Result<()> {
    let project = PathBuf::from(&o.project_dir);
    if !project.is_dir() {
        return Err(format!("--project-dir {}: not a directory", o.project_dir).into());
    }
    let path = project.join(TASKS_REL);
    if path.exists() && !o.force {
        return Err(format!("{} exists; add --force to replace it", path.display()).into());
    }
    if o.dry_run {
        println!(
            "Dry run: would write {} ({} bytes). Nothing was written.",
            path.display(),
            TEMPLATE.len()
        );
        return Ok(());
    }
    std::fs::create_dir_all(path.parent().unwrap())?;
    std::fs::write(&path, TEMPLATE)?;
    println!(
        "Wrote {}. Change the acceptance commands to your project's commands, then run `agentic bench --dry-run`.",
        path.display()
    );
    Ok(())
}

fn confirm(runs: usize) -> crate::Result<bool> {
    if !std::io::stdin().is_terminal() {
        return Err(format!(
            "a real run starts {runs} agent session(s); add --yes to confirm without a terminal"
        )
        .into());
    }
    print!("Start {runs} agent run(s)? [y/N] ");
    std::io::stdout().flush()?;
    let mut answer = String::new();
    std::io::stdin().read_line(&mut answer)?;
    Ok(matches!(answer.trim(), "y" | "Y" | "yes" | "Yes"))
}

fn write_harness(dir: &Path) -> crate::Result<PathBuf> {
    for (rel, text) in HARNESS {
        let path = dir.join(rel);
        std::fs::create_dir_all(path.parent().unwrap())?;
        std::fs::write(&path, text)?;
    }
    Ok(dir.join("scripts/bench_user.py"))
}

fn plan_json(plan: &Plan, o: &Opts) -> crate::Result<Value> {
    let mut map = Map::new();
    map.insert("version".into(), json!(1));
    map.insert("project".into(), json!(plan.project.to_string_lossy()));
    map.insert("head".into(), json!(plan.head));
    map.insert(
        "agentic".into(),
        json!(std::env::current_exe()?.to_string_lossy()),
    );
    map.insert("out".into(), json!(plan.out.to_string_lossy()));
    map.insert("hosts".into(), json!(plan.hosts));
    map.insert("runs".into(), json!(o.runs));
    map.insert("seconds".into(), json!(o.seconds));
    map.insert("seed".into(), json!(0));
    map.insert("agent_cmd".into(), json!(o.agent_cmd));
    map.insert("install".into(), json!(plan.install));
    map.insert("agentic_version".into(), json!(crate::app_version_label()));
    map.insert("tasks_rel".into(), json!(plan.tasks_rel));
    map.insert("setup".into(), json!(plan.file.setup));
    map.insert(
        "tasks".into(),
        Value::Array(plan.file.tasks.iter().map(Task::to_json).collect()),
    );
    Ok(Value::Object(map))
}

/// Diff-check patterns that Python `re` rejects (the harness uses Python). None when Python is missing.
fn python_pattern_errors(file: &TaskFile) -> Option<Vec<String>> {
    const SCRIPT: &str = "import json, re, sys\nfor task in json.load(sys.stdin):\n    for key in ('diff_contains', 'diff_excludes', 'changed', 'unchanged'):\n        for p in task[key]:\n            try:\n                re.compile(p)\n            except re.error as e:\n                print(f\"task '{task['id']}': {key}: bad regular expression '{p}': {e}\")\n";
    let tasks: Vec<Value> = file.tasks.iter().map(Task::to_json).collect();
    let mut child = Command::new(hookmerge::python())
        .args(["-c", SCRIPT])
        .stdin(std::process::Stdio::piped())
        .stdout(std::process::Stdio::piped())
        .stderr(std::process::Stdio::null())
        .spawn()
        .ok()?;
    child
        .stdin
        .take()?
        .write_all(Value::Array(tasks).to_string().as_bytes())
        .ok()?;
    let out = child.wait_with_output().ok()?;
    if !out.status.success() {
        return None;
    }
    Some(
        String::from_utf8_lossy(&out.stdout)
            .lines()
            .map(String::from)
            .collect(),
    )
}

fn python_ok() -> bool {
    Command::new(hookmerge::python())
        .args(["-c", "import sys; sys.exit(sys.version_info < (3, 11))"])
        .output()
        .is_ok_and(|o| o.status.success())
}

fn execute(o: &Opts) -> crate::Result<()> {
    if o.init {
        return init(o);
    }
    let plan = build_plan(o)?;
    print!("{}", plan.render(o));
    let runs = plan.agent_runs(o.runs);
    if o.dry_run {
        println!("Dry run: no agent was started and nothing was written.");
        return Ok(());
    }
    if cfg!(windows) {
        return Err(
            "agentic bench runs on Linux and macOS only (POSIX process groups and `sh`)".into(),
        );
    }
    if let Some(host) = plan
        .hosts
        .iter()
        .find(|h| h.as_str() != CUSTOM_HOST && !on_path(h))
    {
        return Err(format!("`{host}` is not on PATH").into());
    }
    if !python_ok() {
        return Err(format!(
            "agentic bench needs Python 3.11 or newer as `{}`",
            hookmerge::python()
        )
        .into());
    }
    if !o.yes && !confirm(runs)? {
        println!("Cancelled.");
        return Ok(());
    }
    std::fs::create_dir_all(&plan.out)?;
    std::fs::write(
        plan.out.join(OUT_MARKER),
        "Output of `agentic bench`; the bench removes files only below a directory with this file.\n",
    )?;
    let script = write_harness(&plan.out.join("harness"))?;
    let plan_path = plan.out.join("plan.json");
    std::fs::write(
        &plan_path,
        crate::markers::to_pretty_json(&plan_json(&plan, o)?),
    )?;
    let status = Command::new(hookmerge::python())
        .arg(&script)
        .arg("--plan")
        .arg(&plan_path)
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .env("PYTHONUTF8", "1")
        .env("AGENTIC_UPDATE_CHECK", "0")
        .stdin(std::process::Stdio::null())
        .status()?;
    match status.code() {
        Some(0) => Ok(()),
        code => Err(Box::new(crate::upgrade::ChildExit(code.unwrap_or(2)))),
    }
}

/// `agentic bench`: exit 0 on success, 2 on a usage or setup error, else the harness exit code.
pub fn run_cli(rest: &[String]) -> crate::Result<()> {
    if rest.iter().any(|a| a == "-h" || a == "--help") {
        println!("{USAGE}\n\nSee docs/user-bench.md.");
        return Ok(());
    }
    let result = parse_args(rest)
        .map_err(Into::into)
        .and_then(|o| execute(&o));
    match result {
        Err(err) if err.downcast_ref::<crate::upgrade::ChildExit>().is_none() => {
            ui::error_plain(&format!("agentic bench: {err}"));
            Err(Box::new(crate::upgrade::ChildExit(2)))
        }
        other => other,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn strings(args: &[&str]) -> Vec<String> {
        args.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn template_parses_into_three_generic_tasks() {
        let file = parse_tasks(TEMPLATE).unwrap();
        let ids: Vec<&str> = file.tasks.iter().map(|t| t.id.as_str()).collect();
        assert_eq!(ids, ["add-unit-test", "fix-lint-issue", "small-feature"]);
        assert!(file.setup.is_empty());
        let unit = &file.tasks[0];
        assert!(unit.prompt.starts_with("Find one small function"));
        assert!(unit.prompt.ends_with("before you finish.\n"));
        assert_eq!(unit.acceptance, ["make test"]);
        assert_eq!(unit.diff_contains, ["(?i)test"]);
        assert_eq!(file.tasks[1].acceptance, ["make lint", "make test"]);
        assert_eq!(file.tasks[2].changed, [r"(^|/)CHANGELOG\.md$"]);
    }

    #[test]
    fn yaml_subset_scalars_blocks_and_lists() {
        let text = "setup: [npm ci, 'make deps']\ntasks:\n- id: a  # comment\n  prompt: >-\n    one\n    two\n\n    three\n  acceptance: \"echo \\\"hi\\\" # not a comment\"\n  diff_excludes:\n  - 'it''s'\n  - \"x\"\n";
        let file = parse_tasks(text).unwrap();
        assert_eq!(file.setup, ["npm ci", "make deps"]);
        let task = &file.tasks[0];
        assert_eq!(task.id, "a");
        assert_eq!(task.prompt, "one two\nthree");
        assert_eq!(task.acceptance, ["echo \"hi\" # not a comment"]);
        assert_eq!(task.diff_excludes, ["it's", "x"]);
    }

    #[test]
    fn json_tasks_file() {
        let file =
            parse_tasks(r#"{"tasks": [{"id": "j", "prompt": "p", "acceptance": ["true"]}]}"#)
                .unwrap();
        assert_eq!(file.tasks[0].acceptance, ["true"]);
    }

    #[test]
    fn tasks_file_errors_are_specific() {
        let err = |text: &str| parse_tasks(text).unwrap_err();
        assert!(err("tasks: []\n").contains("non-empty list"));
        assert!(err("task:\n  - id: a\n").contains("unknown top-level key 'task'"));
        assert!(err("tasks:\n  - id: A b\n    prompt: p\n    acceptance: [x]\n").contains("`id`"));
        assert!(err("tasks:\n  - id: a\n    acceptance: [x]\n").contains("`prompt` is required"));
        assert!(err("tasks:\n  - id: a\n    prompt: p\n").contains("at least one"));
        assert!(
            err("tasks:\n  - id: a\n    prompt: p\n    acceptnce: [x]\n")
                .contains("unknown key 'acceptnce'")
        );
        // Patterns are Python `re`; the harness checks them, not the Rust parser.
        assert!(
            parse_tasks("tasks:\n  - id: a\n    prompt: p\n    changed: ['(?P<x>a)']\n").is_ok()
        );
        assert!(err("tasks:\n  - id: a\n    prompt: p\n    acceptance: [x]\n  - id: a\n    prompt: q\n    acceptance: [y]\n")
            .contains("duplicate id"));
        assert!(err("tasks:\n\t- id: a\n").contains("tabs"));
        assert!(err("tasks:\n  - id: a\n    prompt: &anchor p\n").contains("unsupported"));
        assert!(err("tasks:\n  - id: a\n     prompt: p\n").contains("line 3"));
        assert!(err("{\"tasks\": ").contains("invalid JSON"));
    }

    #[test]
    fn args_defaults_and_limits() {
        let o = parse_args(&[]).unwrap();
        assert_eq!(
            (o.project_dir.as_str(), o.runs, o.seconds),
            (".", 1, DEFAULT_SECONDS)
        );
        assert_eq!(o.hosts(), ["claude"]);
        let o = parse_args(&strings(&[
            "--hosts",
            "codex,claude",
            "--runs=5",
            "--dry-run",
        ]))
        .unwrap();
        assert_eq!(o.hosts(), ["codex", "claude"]);
        assert!(o.dry_run && o.runs == 5);
        let o = parse_args(&strings(&["--agent-cmd", "sh stub.sh", "--yes"])).unwrap();
        assert_eq!(o.hosts(), [CUSTOM_HOST]);
        assert!(parse_args(&strings(&["--runs", "6"])).is_err());
        assert!(parse_args(&strings(&["--runs", "0"])).is_err());
        assert!(parse_args(&strings(&["--hosts", "copilot"])).is_err());
        assert!(parse_args(&strings(&["--agent-cmd", "x", "--hosts", "claude"])).is_err());
        assert!(parse_args(&strings(&["--force"])).is_err());
        assert!(parse_args(&strings(&["--out"])).is_err());
        assert!(parse_args(&strings(&["--push"])).is_err());
    }
}
