use std::process::ExitCode;

mod agentsmd;
mod app;
mod bench;
mod claude;
mod company;
mod config;
mod copydir;
mod doctor;
mod doctor_cleanup;
mod gate;
mod github_stars;
mod gitstate;
mod hookmerge;
mod install;
mod jev_defaults;
mod jev_hooks;
mod kb;
mod legacy;
mod manifest;
mod mapper;
mod markers;
mod mcp;
mod notify;
mod pocock_setup;
mod profile;
mod project_inventory;
mod project_transaction;
mod project_update;
mod prompt;
mod report;
mod selfinstall;
mod skill_packs;
mod source;
mod theme;
mod tomledit;
mod tui;
mod ui;
mod update_check;
mod upgrade;
mod upgrade_config;
mod util;

use app::App;

pub const APP_NAME: &str = "agentic";
pub const APP_TITLE: &str = "Agentic Installer";
pub const APP_TUI_TITLE: &str = "Agentic installer (TUI mode)";
pub const APP_REPO_LINK: &str = "https://github.com/sawrus/agent-guides";
pub const PROJECT_MANIFEST_NAME: &str = ".agentic.json";
pub const DEFAULT_AGENT_OS: &str = "default";
/// Knowledge-base buckets copied per specialization. Prompt files are no longer installed;
/// an upgrade removes previously installed ones as obsolete artifacts.
pub const INSTALL_DIRS: [&str; 3] = ["rules", "skills", "workflows"];
pub const THEME_CHOICES: [&str; 3] = ["auto", "dark", "light"];

pub fn app_version() -> String {
    env!("CARGO_PKG_VERSION").to_string()
}

pub fn app_version_label() -> String {
    format!("v{}", app_version())
}

pub fn usage() -> String {
    format!(
        r#"{title} {version}

Usage:
  {name} list [agentos|areas|specs --area <name>]
  {name} install --project-dir <dir> [--agent-os <comma_list>] --areas <comma_list> --specializations <comma_list> [--theme auto|dark|light]
  {name} tui [--theme auto|dark|light]
  {name} upgrade [--project-dir <path>] [--version <vX.Y.Z>] [--force] [--dry-run] [--no-doctor]
  {name} profile list|show <id>|use <id> [--project DIR]|create <id> --from lean|team [--host claude|codex|opencode]
  {name} skills add <git-url[#ref][:skills_root]|dir> [--id <id>] [--select a,b] [--exclude x] | list | remove <id> | update [<id>]
  {name} self-install [--bin-dir <dir>] [--force] [--dry-run]
  {name} gate --ci [--base <ref>] [--format markdown|json] [--out <path>] [--command <cmd>]... [--project-dir <dir>]
  {name} report [<path>...] [--format markdown|json] [--since <date>] [--newest <n>]
  {name} bench [--project-dir <dir>] [--tasks <file>] [--hosts claude] [--runs 1..5] [--out <dir>] [--dry-run] [--yes] | --init
  {name} --version

Behavior:
  - No arguments in interactive terminal: runs TUI mode
  - No arguments in non-interactive mode: prints usage and exits with code 1
  - Knowledge base is embedded in the binary; no external checkout is required

Options:
  --project-dir         Target project directory (created if missing)
  --agent-os            Comma-separated agent OS list (default: default)
  --areas               Comma-separated area list (example: software)
  --specializations     Comma-separated specializations in area.spec format (example: software.backend,software.frontend)
  --theme               Interface theme: auto|dark|light (default: config value or auto)
  --profile             Role profile: lean (two helper subagents, default) | team (v1 SDLC role team) | <custom id>;
                        per host: claude=team,codex=lean (custom ids come from ~/.config/agentic/<host>/profiles)
  --no-doctor           Skip real agent smoke checks after install
  --disable-gate        Do not install the quality gate hooks (Stop checks, PreToolUse guard)
  --enable-gate         Install the quality gate hooks again (default: on)
  --enable-jev          Enable the optional JEV native hooks
  --disable-jev         Disable JEV decisions (overrides saved enablement)
  --jev-api-url         Override JEV API URL (default: official TypeSafe API)
  --enable-telegram     Enable Telegram notifications (OpenCode plugin, Claude/Codex hooks)
  --disable-telegram    Disable Telegram notifications
  --claude-profile      Claude model profile: anthropic|none (default: anthropic)
  --company-rules-path  Company rules directory, relative to the project or absolute (repeatable)
  --company-rules-git   Company rules git repository: <url>[#ref][:subdir] (repeatable; subdir without ref: <url>#:<subdir>)
  --company-rules-exclude
                        Pack rule <area>/<spec>/<rule> to skip (repeatable or comma-separated)
  --skill-pack          Skill pack: <git-url>[#ref][:skills_root] or a directory (repeatable; docs/skill-packs.md)
  --issue-tracker       Issue tracker of the pocock skill pack setup: local (default) | github | gitlab
  --agents-md           Root AGENTS.md: generate (default) | keep (the project owns it; generated guidance goes
                        to .agent/AGENTS.md, AGENTS.override.md for Codex, an OpenCode plugin)
  --bin-dir             Installation directory for self-install (default: ~/.local/bin)
  --version <vX.Y.Z>    upgrade only: install this exact release, also an older one (rollback); 1.2.0 or newer
  --force               Reset Agentic project artifacts for upgrade; overwrite binary for self-install
  --dry-run             Show actions without writing files
  -h, --help            Show this help
  -V, --version         Show agentic version

Examples:
  {name} list agentos
  {name} install --project-dir /tmp/demo --agent-os opencode,codex --areas software --specializations software.backend,software.frontend
  {name} tui --theme dark
  {name} upgrade
  {name} upgrade --version v16.5.0
  {name} self-install --force
  {name} gate --ci --base origin/main
  {name} report records/ --since 2026-11-01
  {name} bench --dry-run
"#,
        title = APP_TITLE,
        version = app_version_label(),
        name = APP_NAME,
    )
}

fn print_usage() {
    print!("{}", usage());
}

fn main() -> ExitCode {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match run(args) {
        Ok(()) => ExitCode::SUCCESS,
        Err(err) => {
            if let Some(status) = err.downcast_ref::<upgrade::ChildExit>() {
                return ExitCode::from(status.0 as u8);
            }
            let msg = err.to_string();
            if !msg.is_empty() && msg != "__exit1__" {
                ui::error_plain(&msg);
            }
            ExitCode::from(1)
        }
    }
}

pub type AnyError = Box<dyn std::error::Error>;
pub type Result<T> = std::result::Result<T, AnyError>;

/// Signal a silent exit code 1 (error message already printed).
pub fn exit1() -> AnyError {
    "__exit1__".into()
}

fn run(args: Vec<String>) -> Result<()> {
    // Hidden hook command: quiet, fast, never fails (docs/upgrade-reminder.md).
    if args.first().map(String::as_str) == Some("__update-check") {
        update_check::run_hook(&args[1..]);
        return Ok(());
    }
    // CI quality gate: no installer state, exit code from the gate runtime (docs/gate-ci.md).
    if args.first().map(String::as_str) == Some("gate") {
        return gate::run_ci_cli(&args[1..]);
    }
    // Team report over gate records: read-only, no installer state (docs/team-report.md).
    if args.first().map(String::as_str) == Some("report") {
        return report::run_cli(&args[1..]);
    }
    // A/B of the agentic install on the user's repository: runs agents in clones only (docs/user-bench.md).
    if args.first().map(String::as_str) == Some("bench") {
        return bench::run_cli(&args[1..]);
    }
    let mut app = App::new()?;
    app.load_user_config();
    app.set_theme_colors();

    if args.is_empty() {
        if app.is_interactive_terminal() {
            tui::run_tui(&mut app)?;
            return Ok(());
        }
        print_usage();
        return Err(exit1());
    }

    let command = args[0].as_str();
    let rest = &args[1..];

    match command {
        "list" => cmd_list(&mut app, rest),
        "install" => cmd_install(&mut app, rest),
        "tui" => cmd_tui(&mut app, rest),
        "upgrade" => cmd_upgrade(&mut app, rest),
        "profile" => profile::run_cli(&mut app, rest),
        "skills" => skill_packs::run_cli(&mut app, rest),
        "__sync-project" => {
            app.upgrade_mode = true;
            cmd_upgrade(&mut app, rest)
        }
        "self-install" => cmd_self_install(&mut app, rest),
        "-h" | "--help" => {
            print_usage();
            Ok(())
        }
        "-V" | "--version" | "version" => {
            println!("{}", app_version_label());
            Ok(())
        }
        _ => {
            print_usage();
            Err(exit1())
        }
    }
}

fn cmd_list(app: &mut App, rest: &[String]) -> Result<()> {
    match rest.first().map(String::as_str) {
        Some("agentos") => {
            for choice in app.kb.agentos_choices() {
                println!("{choice}");
            }
            Ok(())
        }
        Some("areas") => {
            for area in app.kb.list_areas() {
                println!("{area}");
            }
            Ok(())
        }
        Some("specs") => {
            if rest.get(1).map(String::as_str) != Some("--area")
                || rest.get(2).map(|s| s.is_empty()).unwrap_or(true)
            {
                ui::error(app, &format!("Usage: {APP_NAME} list specs --area <name>"));
                return Err(exit1());
            }
            for spec in app.kb.list_specs(&rest[2]) {
                println!("{spec}");
            }
            Ok(())
        }
        _ => {
            print_usage();
            Err(exit1())
        }
    }
}

fn parse_theme_option(app: &mut App, value: Option<&str>) -> Result<()> {
    let value = value.unwrap_or("");
    if value.is_empty() {
        ui::error(app, "Missing --theme value. Allowed: auto|dark|light");
        return Err(exit1());
    }
    if !THEME_CHOICES.contains(&value) {
        ui::error(
            app,
            &format!("Invalid --theme value '{value}'. Allowed: auto|dark|light"),
        );
        return Err(exit1());
    }
    app.theme = value.to_string();
    app.theme_explicit = true;
    Ok(())
}

fn unknown_option(app: &mut App, opt: &str) -> AnyError {
    ui::error(app, &format!("Unknown option: {opt}"));
    print_usage();
    exit1()
}

fn cmd_install(app: &mut App, rest: &[String]) -> Result<()> {
    let mut i = 0;
    while i < rest.len() {
        match rest[i].as_str() {
            "--project-dir" => {
                app.project_dir = rest.get(i + 1).cloned().unwrap_or_default();
                i += 2;
            }
            "--agent-os" => {
                if app.selected_agent_os == vec![DEFAULT_AGENT_OS.to_string()] {
                    app.selected_agent_os.clear();
                }
                let raw = rest.get(i + 1).cloned().unwrap_or_default();
                for part in util::split_csv(&raw) {
                    app.selected_agent_os.push(part);
                }
                i += 2;
            }
            "--areas" => {
                let raw = rest.get(i + 1).cloned().unwrap_or_default();
                app.selected_areas.extend(util::split_csv(&raw));
                i += 2;
            }
            "--specializations" => {
                let raw = rest.get(i + 1).cloned().unwrap_or_default();
                app.selected_specs.extend(util::split_csv(&raw));
                i += 2;
            }
            "--theme" => {
                parse_theme_option(app, rest.get(i + 1).map(String::as_str))?;
                i += 2;
            }
            s if s.starts_with("--theme=") => {
                parse_theme_option(app, Some(&s["--theme=".len()..]))?;
                i += 1;
            }
            "--dry-run" => {
                app.dry_run = true;
                i += 1;
            }
            "--no-doctor" => {
                app.doctor_enabled_env = false;
                i += 1;
            }
            "--profile" => {
                let value = rest
                    .get(i + 1)
                    .filter(|v| !v.starts_with("--"))
                    .ok_or("--profile requires lean, team, a custom id, or host=id pairs")?;
                parse_profile_option(app, value)?;
                i += 2;
            }
            "--agents-md" => {
                let value = rest
                    .get(i + 1)
                    .filter(|v| !v.starts_with("--"))
                    .ok_or("--agents-md requires generate or keep")?;
                app.agents_md_mode = Some(agentsmd::parse_mode(value)?);
                i += 2;
            }
            s if s.starts_with("--agents-md=") => {
                app.agents_md_mode = Some(agentsmd::parse_mode(&s["--agents-md=".len()..])?);
                i += 1;
            }
            "--disable-gate" => {
                app.gate_enabled = Some(false);
                i += 1;
            }
            "--enable-gate" => {
                app.gate_enabled = Some(true);
                i += 1;
            }
            "--enable-jev" => {
                app.jev_enabled = Some(true);
                i += 1;
            }
            "--disable-jev" => {
                app.jev_enabled = Some(false);
                i += 1;
            }
            "--jev-api-url" => {
                app.jev_api_url = Some(
                    rest.get(i + 1)
                        .filter(|v| !v.starts_with("--"))
                        .ok_or("--jev-api-url requires an HTTPS URL")?
                        .clone(),
                );
                i += 2;
            }
            "--enable-telegram" => {
                app.telegram_cli = Some(true);
                i += 1;
            }
            "--disable-telegram" => {
                app.telegram_cli = Some(false);
                i += 1;
            }
            "--claude-profile" => {
                app.selected_claude_profile = rest
                    .get(i + 1)
                    .filter(|v| !v.starts_with("--"))
                    .ok_or("--claude-profile requires a profile id (anthropic|none)")?
                    .clone();
                app.claude_profile_explicit = true;
                i += 2;
            }
            "--company-rules-path" | "--company-rules-git" | "--company-rules-exclude" => {
                let flag = rest[i].as_str();
                let value = rest
                    .get(i + 1)
                    .filter(|v| !v.starts_with("--") && !v.trim().is_empty())
                    .ok_or_else(|| format!("{flag} requires a value"))?;
                let rules = app.company_rules.get_or_insert_with(Default::default);
                match flag {
                    "--company-rules-path" => rules
                        .sources
                        .push(company::Source::Path(value.trim().to_string())),
                    "--company-rules-git" => rules.sources.push(company::parse_git_spec(value)?),
                    _ => {
                        for id in util::split_csv(value) {
                            util::unique_append(
                                &mut rules.exclude,
                                &company::normalize_rule_id(&id),
                            );
                        }
                    }
                }
                i += 2;
            }
            "--issue-tracker" => {
                let value = rest
                    .get(i + 1)
                    .filter(|v| !v.starts_with("--"))
                    .ok_or("--issue-tracker requires local, github, or gitlab")?;
                app.issue_tracker = Some(pocock_setup::parse_tracker(value)?);
                i += 2;
            }
            "--skill-pack" => {
                let value = rest
                    .get(i + 1)
                    .filter(|v| !v.starts_with("--") && !v.trim().is_empty())
                    .ok_or("--skill-pack requires a git URL or a directory")?;
                let pack = skill_packs::parse_spec(value)?;
                skill_packs::upsert(&mut app.skill_packs, pack);
                i += 2;
            }
            "-h" | "--help" => {
                print_usage();
                return Ok(());
            }
            other => return Err(unknown_option(app, other)),
        }
    }

    if rest.iter().any(|v| v == "--disable-jev") {
        app.jev_enabled = Some(false);
    }
    if rest.iter().any(|v| v == "--disable-telegram") {
        app.telegram_cli = Some(false);
    }
    let cwd = std::env::current_dir()?;
    if app.project_dir.is_empty() && cwd.join(PROJECT_MANIFEST_NAME).is_file() {
        app.project_dir = cwd.to_string_lossy().to_string();
        let manifest = cwd.join(PROJECT_MANIFEST_NAME);
        manifest::load_install_settings_from_manifest(app, &manifest)?;
    } else if !app.project_dir.is_empty() {
        let manifest = std::path::Path::new(&app.project_dir).join(PROJECT_MANIFEST_NAME);
        if manifest.is_file() {
            manifest::load_install_settings_from_manifest(app, &manifest)?;
        }
    }

    app.set_theme_colors();
    install::run_install(app)?;
    if app.theme_explicit {
        config::save_user_config(app);
    }
    Ok(())
}

/// `--profile <id>` sets every host; `--profile claude=team,codex=lean` sets single hosts.
fn parse_profile_option(app: &mut App, value: &str) -> Result<()> {
    for part in util::split_csv(value) {
        let (host, id) = match part.split_once('=') {
            Some((host, id)) if profile::HOSTS.contains(&host) => (Some(host), id),
            Some(_) => return Err(format!("--profile: unknown host in '{part}'").into()),
            None => (None, part.as_str()),
        };
        if !profile::valid_id(id) {
            return Err(format!("--profile: invalid profile id '{id}'").into());
        }
        match host {
            Some(host) => {
                app.host_profiles.insert(host.into(), id.into());
            }
            None => app.install_profile = id.into(),
        }
    }
    Ok(())
}

fn cmd_tui(app: &mut App, rest: &[String]) -> Result<()> {
    let mut i = 0;
    while i < rest.len() {
        match rest[i].as_str() {
            "--theme" => {
                parse_theme_option(app, rest.get(i + 1).map(String::as_str))?;
                i += 2;
            }
            s if s.starts_with("--theme=") => {
                parse_theme_option(app, Some(&s["--theme=".len()..]))?;
                i += 1;
            }
            "--jev-api-url" => {
                app.jev_api_url = Some(
                    rest.get(i + 1)
                        .filter(|v| !v.starts_with("--"))
                        .ok_or("--jev-api-url requires an HTTPS URL")?
                        .clone(),
                );
                i += 2;
            }
            "--dry-run" => {
                app.dry_run = true;
                i += 1;
            }
            "--no-doctor" => {
                app.doctor_enabled_env = false;
                i += 1;
            }
            "-h" | "--help" => {
                print_usage();
                return Ok(());
            }
            other => return Err(unknown_option(app, other)),
        }
    }
    tui::run_tui(app)
}

fn cmd_upgrade(app: &mut App, rest: &[String]) -> Result<()> {
    let mut i = 0;
    while i < rest.len() {
        match rest[i].as_str() {
            "--project-dir" => {
                app.project_dir = rest
                    .get(i + 1)
                    .filter(|s| !s.starts_with('-'))
                    .ok_or("--project-dir requires a path")?
                    .clone();
                i += 2;
            }
            "--version" => {
                let value = rest
                    .get(i + 1)
                    .filter(|s| !s.starts_with('-'))
                    .ok_or("--version requires a release tag, for example v16.5.0")?;
                app.upgrade_version = Some(upgrade::parse_release_tag(value)?);
                i += 2;
            }
            s if s.starts_with("--version=") => {
                app.upgrade_version = Some(upgrade::parse_release_tag(&s["--version=".len()..])?);
                i += 1;
            }
            "--force" => {
                app.upgrade_force = true;
                i += 1;
            }
            "--dry-run" => {
                app.dry_run = true;
                i += 1;
            }
            "--no-doctor" => {
                app.doctor_enabled_env = false;
                i += 1;
            }
            "-h" | "--help" => {
                print_usage();
                return Ok(());
            }
            other => return Err(unknown_option(app, other)),
        }
    }
    if app.upgrade_mode {
        return upgrade::sync_current_project_after_upgrade(app);
    }
    // AGENTIC_SKIP_BINARY_UPGRADE=1: refresh the project only (offline, CI, pinned binary); no GitHub query
    if std::env::var("AGENTIC_SKIP_BINARY_UPGRADE").as_deref() == Ok("1") {
        if app.upgrade_version.is_some() {
            return Err(
                "--version installs a release binary; AGENTIC_SKIP_BINARY_UPGRADE=1 forbids it. \
                 Unset the variable or drop --version."
                    .into(),
            );
        }
    } else {
        if let Some(executable) = upgrade::upgrade_binary(app)? {
            return upgrade::sync_with_new_binary(app, &executable);
        }
    }
    upgrade::sync_current_project_after_upgrade(app)
}

fn cmd_self_install(app: &mut App, rest: &[String]) -> Result<()> {
    let mut i = 0;
    while i < rest.len() {
        match rest[i].as_str() {
            "--bin-dir" => {
                app.self_install_bin_dir = rest.get(i + 1).cloned().unwrap_or_default();
                i += 2;
            }
            "--force" => {
                app.self_install_force = true;
                i += 1;
            }
            "--theme" => {
                parse_theme_option(app, rest.get(i + 1).map(String::as_str))?;
                i += 2;
            }
            s if s.starts_with("--theme=") => {
                parse_theme_option(app, Some(&s["--theme=".len()..]))?;
                i += 1;
            }
            "--dry-run" => {
                app.dry_run = true;
                i += 1;
            }
            "-h" | "--help" => {
                print_usage();
                return Ok(());
            }
            other => return Err(unknown_option(app, other)),
        }
    }
    app.set_theme_colors();
    selfinstall::self_install(app)?;
    if app.theme_explicit {
        config::save_user_config(app);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn v(args: &[&str]) -> Vec<String> {
        args.iter().map(|s| s.to_string()).collect()
    }

    #[test]
    fn usage_mentions_all_commands() {
        let text = usage();
        for needle in [
            "list",
            "install",
            "tui",
            "upgrade",
            "profile",
            "skills",
            "--skill-pack",
            "self-install",
            "bench",
            "--version",
        ] {
            assert!(text.contains(needle), "{needle}");
        }
        assert!(text.contains(&app_version_label()));
    }

    #[test]
    fn run_list_commands() {
        assert!(run(v(&["list", "areas"])).is_ok());
        assert!(run(v(&["list", "agentos"])).is_ok());
        assert!(run(v(&["list", "specs", "--area", "software"])).is_ok());
        assert!(run(v(&["list", "specs"])).is_err());
        assert!(run(v(&["list"])).is_err());
        assert!(run(v(&["list", "junk"])).is_err());
    }

    #[test]
    fn run_help_and_version() {
        assert!(run(v(&["--help"])).is_ok());
        assert!(run(v(&["-h"])).is_ok());
        assert!(run(v(&["--version"])).is_ok());
        assert!(run(v(&["version"])).is_ok());
        assert!(run(v(&["install", "--help"])).is_ok());
        assert!(run(v(&["tui", "--help"])).is_ok());
        assert!(run(v(&["upgrade", "--help"])).is_ok());
        assert!(run(v(&["self-install", "--help"])).is_ok());
        assert!(run(v(&["skills", "--help"])).is_ok());
    }

    #[test]
    fn run_rejects_bad_input() {
        assert!(run(v(&["bogus"])).is_err());
        assert!(run(v(&["install", "--nope"])).is_err());
        assert!(run(v(&["install", "--theme", "neon"])).is_err());
        assert!(run(v(&["install", "--theme"])).is_err());
        assert!(run(v(&["tui", "--junk"])).is_err());
        assert!(run(v(&["upgrade", "--junk"])).is_err());
        assert!(run(v(&["upgrade", "--version"])).is_err());
        assert!(run(v(&["upgrade", "--version", "latest"])).is_err());
        assert!(run(v(&["upgrade", "--version=0.6.9"])).is_err());
        assert!(run(v(&["self-install", "--junk"])).is_err());
        assert!(run(v(&["skills"])).is_err());
        assert!(run(v(&["skills", "bogus"])).is_err());
        assert!(run(v(&["skills", "add", "--junk"])).is_err());
        assert!(run(v(&["install", "--skill-pack"])).is_err());
    }

    #[test]
    fn theme_equals_form_accepted() {
        // install with valid theme but missing project dir fails later with
        // a validation error, proving --theme=dark parsed fine
        let err = run(v(&["install", "--theme=dark"])).unwrap_err();
        assert_eq!(err.to_string(), "__exit1__");
    }
}
