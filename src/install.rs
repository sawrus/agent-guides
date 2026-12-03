//! The install pipeline (mirror of bash `run_install`).

use crate::agentsmd;
use crate::app::App;
use crate::config;
use crate::copydir::copy_dir_contents;
use crate::doctor;
use crate::manifest;
use crate::markers;
use crate::mcp;
use crate::prompt;
use crate::tomledit;
use crate::ui;
use crate::util;
use serde_json::Value;
use std::path::{Path, PathBuf};

pub fn normalize_selected_agent_os(app: &mut App) {
    let mut normalized: Vec<String> = Vec::new();
    for agent in &app.selected_agent_os {
        let agent = agent.trim();
        if agent.is_empty() {
            continue;
        }
        util::unique_append(&mut normalized, agent);
    }
    if normalized.is_empty() {
        normalized.push(crate::DEFAULT_AGENT_OS.to_string());
    }
    app.selected_agent_os = normalized;
}

/// Replace removed specializations (`kb::SPEC_ALIASES`) with their successors and add their areas.
/// A spec that still exists in the knowledge base stays as it is. Returns one warning per alias.
pub fn resolve_spec_aliases(app: &mut App) -> Vec<String> {
    let mut warnings = Vec::new();
    let mut specs: Vec<String> = Vec::new();
    for spec_key in app.selected_specs.clone() {
        let exists = spec_key
            .split_once('.')
            .is_some_and(|(area, spec)| app.kb.dir_exists(&format!("areas/{area}/{spec}")));
        match crate::kb::spec_alias(&spec_key).filter(|_| !exists) {
            Some(targets) => {
                for target in targets {
                    util::unique_append(&mut specs, target);
                    if let Some((area, _)) = target.split_once('.') {
                        util::unique_append(&mut app.selected_areas, area);
                    }
                }
                warnings.push(format!(
                    "specialization '{spec_key}' was removed; installing {} instead",
                    targets.join(", ")
                ));
            }
            None => util::unique_append(&mut specs, &spec_key),
        }
    }
    app.selected_specs = specs;
    for warning in &warnings {
        ui::warn(app, warning);
    }
    warnings
}

/// Selected specializations that the knowledge base does not have (after alias resolution).
pub fn unknown_specs(app: &App) -> Vec<String> {
    app.selected_specs
        .iter()
        .filter(|key| {
            !key.split_once('.')
                .is_some_and(|(area, spec)| app.kb.dir_exists(&format!("areas/{area}/{spec}")))
        })
        .cloned()
        .collect()
}

fn available_specs(app: &App) -> String {
    let mut all = Vec::new();
    for area in app.kb.list_areas() {
        for spec in app.kb.list_specs(&area) {
            all.push(format!("{area}.{spec}"));
        }
    }
    all.join(", ")
}

/// Error text for specializations that neither exist nor have an alias.
pub fn unknown_specs_message(app: &App, unknown: &[String]) -> String {
    format!(
        "unknown specialization(s): {}. Available: {}",
        unknown.join(", "),
        available_specs(app)
    )
}

pub fn validate_inputs(app: &mut App) -> crate::Result<()> {
    resolve_spec_aliases(app);
    let available_areas = app.kb.list_areas();

    if app.project_dir.is_empty() {
        ui::error(app, "--project-dir is required");
        return Err(crate::exit1());
    }
    if app.selected_areas.is_empty() {
        ui::error(app, "--areas is required");
        return Err(crate::exit1());
    }
    if app.selected_specs.is_empty() {
        ui::error(app, "--specializations is required");
        return Err(crate::exit1());
    }
    for area in &app.selected_areas {
        if !available_areas.contains(area) {
            ui::error(app, &format!("unknown area '{area}'"));
            return Err(crate::exit1());
        }
    }
    for spec_key in &app.selected_specs {
        let Some((area_name, spec_name)) = spec_key.split_once('.') else {
            ui::error(
                app,
                &format!("specialization must be in area.spec format: {spec_key}"),
            );
            return Err(crate::exit1());
        };
        if !app.kb.dir_exists(&format!("areas/{area_name}/{spec_name}")) {
            ui::error(
                app,
                &unknown_specs_message(app, std::slice::from_ref(spec_key)),
            );
            return Err(crate::exit1());
        }
        if !app.selected_areas.iter().any(|a| a == area_name) {
            ui::error(
                app,
                &format!("specialization '{spec_key}' not included by selected areas"),
            );
            return Err(crate::exit1());
        }
    }
    let agentos_choices = app.kb.agentos_choices();
    for agent in &app.selected_agent_os {
        if agent != crate::DEFAULT_AGENT_OS && !agentos_choices.contains(agent) {
            ui::error(app, &format!("unknown agent OS '{agent}'"));
            return Err(crate::exit1());
        }
    }
    Ok(())
}

pub fn opencode_profile_is_none(profile_id: &str) -> bool {
    matches!(
        profile_id.trim(),
        "" | "none" | "None" | "skip" | "Skip" | "no" | "No"
    )
}

pub const OPENCODE_PROFILE_IDS: [&str; 2] = ["openai", "githubcopilot"];

/// Model profile label: `models: <provider> · role→model`, so it never reads like a role profile.
pub fn opencode_profile_label(id: &str) -> String {
    match id {
        "openai" => "models: OpenAI (openai) · role→model".to_string(),
        "githubcopilot" => "models: GitHub Copilot (githubcopilot) · role→model".to_string(),
        _ => format!("models: {id} · role→model"),
    }
}

pub fn opencode_profile_id_from_label(label: &str) -> String {
    for id in OPENCODE_PROFILE_IDS {
        if label == opencode_profile_label(id) {
            return id.to_string();
        }
    }
    if let Some(id) = label
        .strip_prefix("models: ")
        .and_then(|rest| rest.strip_suffix(" · role→model"))
    {
        return id.to_string();
    }
    if let Some(stripped) = label.strip_suffix(" profile") {
        return stripped.to_string();
    }
    label.to_string()
}

pub fn opencode_plugin_label(id: &str) -> String {
    match id {
        "telegram-notification" => "Telegram Notifications".to_string(),
        "agent-model-mapper" => "Agent Model Mapping".to_string(),
        _ => id.to_string(),
    }
}

pub fn opencode_plugin_id_from_label(label: &str) -> String {
    match label {
        "Telegram Notifications" => "telegram-notification".to_string(),
        "Agent Model Mapping" => "agent-model-mapper".to_string(),
        _ => label.to_string(),
    }
}

pub fn opencode_user_profile_ids(app: &App) -> Vec<String> {
    let dir = app.opencode_user_profiles_dir();
    let mut ids: Vec<String> = Vec::new();
    if let Ok(entries) = std::fs::read_dir(&dir) {
        for entry in entries.filter_map(|e| e.ok()) {
            let path = entry.path();
            if path.is_dir() && path.join("opencode.json").is_file() {
                ids.push(entry.file_name().to_string_lossy().to_string());
            }
        }
    }
    ids.sort();
    ids
}

pub fn opencode_profile_contains(app: &App, id: &str) -> bool {
    if OPENCODE_PROFILE_IDS.contains(&id) {
        return true;
    }
    app.opencode_user_profiles_dir()
        .join(id)
        .join("opencode.json")
        .is_file()
}

pub(crate) fn opencode_profile_source(app: &App, profile_id: &str) -> Option<String> {
    if let Some(content) = app.kb.read_file(&format!(
        "extensions/opencode/profiles/{profile_id}/opencode.json"
    )) {
        return Some(content);
    }
    std::fs::read_to_string(
        app.opencode_user_profiles_dir()
            .join(profile_id)
            .join("opencode.json"),
    )
    .ok()
}

fn merge_json(base: &mut Value, incoming: &Value) {
    if let (Some(base_obj), Some(inc_obj)) = (base.as_object_mut(), incoming.as_object()) {
        for (key, value) in inc_obj {
            if value.is_object() && base_obj.get(key).map(|v| v.is_object()).unwrap_or(false) {
                merge_json(base_obj.get_mut(key).unwrap(), value);
            } else {
                base_obj.insert(key.clone(), value.clone());
            }
        }
    }
}

/// The OpenCode profile of this run: the saved one on upgrade, else `AGENTIC_OPENCODE_PROFILE` or the saved one.
fn opencode_profile_id(app: &App) -> String {
    if app.upgrade_mode {
        app.selected_opencode_profile.clone()
    } else {
        std::env::var("AGENTIC_OPENCODE_PROFILE")
            .ok()
            .filter(|v| !v.is_empty())
            .unwrap_or_else(|| app.selected_opencode_profile.clone())
    }
}

/// `data` with the OpenCode profile merged in and the keys of older releases dropped.
fn merge_opencode_profile(mut data: Value, profile: &Value) -> Value {
    merge_json(&mut data, profile);
    // Profiles saved by older releases still list local plugins as npm packages and pre-1.4 role names.
    crate::legacy::drop_local_plugin_refs(&mut data);
    crate::legacy::drop_renamed_keys(&mut data);
    data
}

/// Releases before 16.1.0 recorded the hash of `.opencode/opencode.json` before
/// `profile::apply_opencode` adjusted the agent list, so the next install took the file for a user
/// edit. True when the recorded hash belongs to a file that an older install step wrote and `current`
/// is that file with the agent list of a role profile applied. The steps: the base config, the base
/// config with any OpenCode profile (also one that changed since), and the agent model mapper on top
/// of either, with the models that `current` holds. A user edit matches none of them.
pub fn opencode_config_has_stale_hash(app: &App, current: &str, recorded_hash: &str) -> bool {
    let Ok(current) = serde_json::from_str::<Value>(current) else {
        return false;
    };
    let Some(base) = app
        .kb
        .read_file("extensions/opencode/opencode.json")
        .and_then(|text| serde_json::from_str::<Value>(&text).ok())
    else {
        return false;
    };
    let mut written = vec![base.clone()];
    let mut profile_ids: Vec<String> = OPENCODE_PROFILE_IDS.iter().map(|s| s.to_string()).collect();
    for id in opencode_user_profile_ids(app) {
        util::unique_append(&mut profile_ids, &id);
    }
    for id in &profile_ids {
        if let Some(profile) = opencode_profile_source(app, id)
            .and_then(|text| serde_json::from_str::<Value>(&text).ok())
            .filter(Value::is_object)
        {
            written.push(merge_opencode_profile(base.clone(), &profile));
        }
    }
    // The mapper sets `model` and `fallback` of the roles in `.opencode/agents`; `current` keeps them.
    let roles = crate::mapper::read_roles(&Path::new(&app.project_dir).join(".opencode/agents"));
    let mapping: Vec<(String, String, String)> = roles
        .iter()
        .filter_map(|role| {
            let entry = current.get("agent")?.get(&role.name)?;
            let model = entry.get("model")?.as_str()?.to_string();
            let fallback = entry
                .get("fallback")
                .and_then(|f| f.get(0))
                .and_then(Value::as_str)
                .unwrap_or_default()
                .to_string();
            Some((role.name.clone(), model, fallback))
        })
        .collect();
    if !mapping.is_empty() {
        for data in written.clone() {
            let mut mapped = data;
            crate::mapper::apply_mapping(&mut mapped, &roles, &mapping);
            written.push(mapped);
        }
    }
    let role_profiles: Vec<crate::profile::Profile> = crate::profile::list_ids(app, "opencode")
        .iter()
        .filter_map(|id| crate::profile::load(app, "opencode", id).ok())
        .collect();
    written.into_iter().any(|data| {
        util::sha256_hex(markers::to_pretty_json(&data).as_bytes()) == recorded_hash
            && role_profiles.iter().any(|profile| {
                let mut adjusted = data.clone();
                crate::profile::opencode_agents(&mut adjusted, profile);
                adjusted == current
            })
    })
}

pub fn configure_opencode_profile_if_needed(app: &mut App) -> crate::Result<()> {
    if !app.selected_agent_os_contains("opencode") {
        return Ok(());
    }
    let profile_id = opencode_profile_id(app).trim().to_string();
    if matches!(
        profile_id.as_str(),
        "none" | "None" | "skip" | "Skip" | "no" | "No"
    ) {
        return Ok(());
    }
    if profile_id.is_empty() {
        return Ok(());
    }
    if !opencode_profile_contains(app, &profile_id) {
        ui::warn(
            app,
            &format!("Ignoring unknown OpenCode profile '{profile_id}'"),
        );
        return Ok(());
    }
    app.selected_opencode_profile = profile_id.clone();

    let Some(profile_text) = opencode_profile_source(app, &profile_id) else {
        ui::warn(app, &format!("OpenCode profile not found: {profile_id}"));
        return Ok(());
    };
    let dest = PathBuf::from(&app.project_dir).join(".opencode/opencode.json");
    if app.dry_run {
        ui::log(
            app,
            &format!(
                "DRY-RUN apply OpenCode profile {} to {}",
                opencode_profile_label(&profile_id),
                dest.display()
            ),
        );
        app.record_copied(&dest.to_string_lossy());
        return Ok(());
    }
    if !manifest::can_write_config_file(app, &dest) {
        return Ok(());
    }
    if let Some(parent) = dest.parent() {
        app.ensure_dir(parent);
    }
    let profile: Value = serde_json::from_str(&profile_text).map_err(|e| -> crate::AnyError {
        format!("OpenCode profile must be a JSON object: {e}").into()
    })?;
    if !profile.is_object() {
        return Err("OpenCode profile must be a JSON object".into());
    }
    let existing = std::fs::read_to_string(&dest).ok();
    let mut data: Value = existing
        .as_deref()
        .and_then(|t| serde_json::from_str(t).ok())
        .unwrap_or(Value::Null);
    if app.upgrade_mode && existing.is_some() && !data.is_object() {
        return Err("Invalid OpenCode JSON configuration".into());
    }
    if !data.is_object() {
        data = serde_json::json!({});
    }
    crate::upgrade_config::record_json_keys(app, &dest, &profile);
    let data = merge_opencode_profile(data, &profile);
    let output = markers::to_pretty_json(&data);
    let source_ref = format!("generated:opencode-profile-{profile_id}");
    if existing.as_deref() == Some(output.as_str()) {
        manifest::register_managed_file(app, &dest, &source_ref, "config", false);
    } else {
        std::fs::write(&dest, &output)?;
        manifest::register_managed_file(app, &dest, &source_ref, "config", true);
    }
    ui::log(
        app,
        &format!(
            "Applied OpenCode profile: {}",
            opencode_profile_label(&profile_id)
        ),
    );
    Ok(())
}

/// Interactive credential choice for Telegram; stores valid credentials globally.
/// Returns whether notifications stay enabled.
pub fn prompt_telegram_credentials(app: &mut App) -> crate::Result<bool> {
    if config::load_global_telegram_credentials(app) {
        let saved_bot = app.opencode_telegram_bot_token.clone();
        let saved_chat = app.opencode_telegram_chat_id.clone();
        let options = vec![
            "Use saved Telegram credentials".to_string(),
            "Enter new Telegram credentials".to_string(),
            "Disable Telegram Notifications".to_string(),
        ];
        let choice = prompt::choose_single_by_index(app, "Telegram credentials:", &options)?;
        match choice.as_str() {
            "Use saved Telegram credentials" => {
                app.opencode_telegram_bot_token = saved_bot;
                app.opencode_telegram_chat_id = saved_chat;
                let file = app.app_config_json_file();
                ui::log(
                    app,
                    &format!(
                        "Telegram notifications enabled; using credentials from {}",
                        file.display()
                    ),
                );
                return Ok(true);
            }
            "Disable Telegram Notifications" => {
                app.opencode_telegram_bot_token.clear();
                app.opencode_telegram_chat_id.clear();
                return Ok(false);
            }
            _ => {
                app.opencode_telegram_bot_token =
                    prompt::prompt_text_interactive(app, "Telegram botToken", "");
                app.opencode_telegram_chat_id =
                    prompt::prompt_text_interactive(app, "Telegram chatId", "");
            }
        }
    } else {
        let bot = app.opencode_telegram_bot_token.clone();
        let chat = app.opencode_telegram_chat_id.clone();
        app.opencode_telegram_bot_token =
            prompt::prompt_text_interactive(app, "Telegram botToken", &bot);
        app.opencode_telegram_chat_id =
            prompt::prompt_text_interactive(app, "Telegram chatId", &chat);
    }
    if app.opencode_telegram_bot_token.is_empty() || app.opencode_telegram_chat_id.is_empty() {
        ui::warn(
            app,
            "Telegram credentials are incomplete; disabling Telegram notifications",
        );
        app.opencode_telegram_bot_token.clear();
        app.opencode_telegram_chat_id.clear();
        return Ok(false);
    }
    let bot = app.opencode_telegram_bot_token.clone();
    let chat = app.opencode_telegram_chat_id.clone();
    config::save_global_telegram_credentials(app, &bot, &chat);
    let file = app.app_config_json_file();
    ui::log(
        app,
        &format!(
            "Telegram notifications enabled; credentials stored in {}",
            file.display()
        ),
    );
    Ok(true)
}

pub fn configure_opencode_plugins_if_needed(app: &mut App) -> crate::Result<()> {
    if !app.selected_agent_os_contains("opencode") {
        return Ok(());
    }
    if app.dry_run {
        ui::log(app, "DRY-RUN configure optional opencode plugins");
        return Ok(());
    }
    if app.upgrade_mode {
        return Ok(());
    }
    let dir = app.app_config_dir();
    app.ensure_dir(&dir);

    if app.install_settings_replay && app.opencode_plugins_configured {
        ui::log(app, "OpenCode plugin settings loaded from .agentic.json");
        return Ok(());
    }
    if app.install_settings_replay && app.opencode_plugin_config_file().is_file() {
        let _ = config::load_opencode_plugin_config_globals(app);
        ui::log(
            app,
            "OpenCode plugin config already exists; keeping current settings",
        );
        return Ok(());
    }
    if !app.is_interactive_terminal() {
        if !app.opencode_plugin_config_file().is_file() {
            config::write_default_opencode_plugin_config(app);
        } else {
            let _ = config::load_opencode_plugin_config_globals(app);
        }
        return Ok(());
    }

    let mut plugin_options = vec![
        opencode_plugin_label("telegram-notification"),
        opencode_plugin_label("agent-model-mapper"),
        opencode_profile_label("openai"),
        opencode_profile_label("githubcopilot"),
    ];
    for user_profile in opencode_user_profile_ids(app) {
        if OPENCODE_PROFILE_IDS.contains(&user_profile.as_str()) {
            continue;
        }
        plugin_options.push(opencode_profile_label(&user_profile));
    }

    let selected_plugins =
        prompt::choose_multi_by_index(app, "Select optional OpenCode plugin(s):", &plugin_options)?;

    let mut enable_telegram = false;
    let mut enable_mapper = false;
    for selected in selected_plugins {
        let id = opencode_plugin_id_from_label(&selected);
        match id.as_str() {
            "telegram-notification" | "telegram-opencode-notifier" => enable_telegram = true,
            "agent-model-mapper" => enable_mapper = true,
            other => {
                let profile_id = opencode_profile_id_from_label(other);
                if opencode_profile_contains(app, &profile_id) {
                    app.selected_opencode_profile = profile_id;
                }
            }
        }
    }

    if let Some(explicit) = app.telegram_cli {
        enable_telegram = explicit;
    }
    if enable_telegram {
        enable_telegram = prompt_telegram_credentials(app)?;
    }
    app.opencode_telegram_enabled = enable_telegram.to_string();
    app.opencode_agent_model_mapper_enabled = enable_mapper.to_string();
    app.opencode_plugins_configured = true;
    config::write_opencode_plugin_config(app, enable_telegram, enable_mapper);
    Ok(())
}

/// Project directory of a host extension: `.<host>`, except Copilot, which reads `.github/`.
pub fn extension_dest(agent_os: &str) -> String {
    match agent_os {
        "copilot" => ".github".to_string(),
        other => format!(".{other}"),
    }
}

pub fn copy_extensions(app: &mut App, project_dir: &Path) -> crate::Result<()> {
    for agent_os in app.selected_agent_os.clone() {
        if agent_os == crate::DEFAULT_AGENT_OS || agent_os == "agents" {
            continue;
        }
        let src_rel = format!("extensions/{agent_os}");
        if !app.kb.dir_exists(&src_rel) {
            ui::warn(
                app,
                &format!("No extension directory found for '{agent_os}' (skipped)"),
            );
            continue;
        }
        let dest = project_dir.join(extension_dest(&agent_os));
        let mut skip_opencode_base_config = false;
        if agent_os == "opencode" {
            let profile_id = opencode_profile_id(app);
            if opencode_profile_is_none(&profile_id)
                && app.opencode_telegram_enabled != "true"
                && app.opencode_agent_model_mapper_enabled != "true"
            {
                skip_opencode_base_config = true;
            }
        }
        copy_dir_contents(app, &src_rel, &dest, skip_opencode_base_config)?;
    }
    Ok(())
}

pub fn copy_specialization_assets(app: &mut App, project_dir: &Path) -> crate::Result<()> {
    for spec_key in app.selected_specs.clone() {
        let (area, spec) = spec_key.split_once('.').unwrap_or((spec_key.as_str(), ""));
        let src_root = format!("areas/{area}/{spec}");
        if !app.kb.dir_exists(&src_root) {
            ui::warn(app, &format!("Specialization path not found: {src_root}"));
            continue;
        }
        for bucket in crate::INSTALL_DIRS {
            let src = format!("{src_root}/{bucket}");
            if !app.kb.dir_exists(&src) {
                continue;
            }
            let mut targets: Vec<String> = Vec::new();
            for target in &app.selected_agent_os {
                util::unique_append(&mut targets, target);
            }
            util::unique_append(&mut targets, "agents");

            let mut dest_dirs: Vec<String> = Vec::new();
            for target in &targets {
                let dest_dir = agentsmd::get_dest_dir(target, bucket);
                if dest_dir == "-" {
                    continue;
                }
                util::unique_append(&mut dest_dirs, &dest_dir);
            }
            for resolved in dest_dirs {
                let dest = project_dir.join(&resolved);
                copy_dir_contents(app, &src, &dest, false)?;
            }
        }
    }
    Ok(())
}

pub fn write_codex_features_config(app: &mut App) -> crate::Result<()> {
    let dest = PathBuf::from(&app.project_dir).join(".codex/config.toml");
    let existing = std::fs::read_to_string(&dest).ok();
    let text = existing.clone().unwrap_or_default();
    // Codex memories add the user's cross-project memory to every request; only `team` uses them.
    let mut body = if crate::profile::is_team_for(app, "codex") {
        tomledit::enable_codex_memories(&text)
    } else if crate::upgrade_config::owns_key(app, ".codex/config.toml", "features.memories") {
        crate::util::unique_append(
            app.config_released_keys
                .entry(".codex/config.toml".into())
                .or_default(),
            "features.memories",
        );
        tomledit::remove_table_key(&text, "features", "memories")
    } else {
        text.clone()
    };
    if existing.is_none() && body.is_empty() {
        return Ok(());
    }
    // Only the JEV role team needs extra threads; lean keeps the Codex default.
    let wants_capacity = crate::profile::is_team_for(app, "codex") && app.jev_enabled == Some(true);
    let add_capacity = wants_capacity
        && !tomledit::has_table_key(&text, "agents", "max_threads")
        && !tomledit::has_table_key(&text, "agents", "max_concurrent_threads_per_session");
    if add_capacity {
        // Six SDLC roles plus two post-task specialists must fit without
        // consolidating roles or replacing live agents to change models.
        body = tomledit::set_table_key(&body, "agents", "max_threads", "8");
    } else if !crate::profile::is_team_for(app, "codex")
        && crate::upgrade_config::owns_key(app, ".codex/config.toml", "agents.max_threads")
    {
        // A team -> lean switch drops the capacity agentic added; team keeps it as before.
        crate::util::unique_append(
            app.config_released_keys
                .entry(".codex/config.toml".into())
                .or_default(),
            "agents.max_threads",
        );
        body = tomledit::remove_table_key(&body, "agents", "max_threads");
    }
    manifest::write_text_config_file(app, &dest, "generated:codex-features-config", &body)?;
    if add_capacity {
        let rel = app.project_rel_path(&dest);
        crate::util::unique_append(
            app.config_owned_keys.entry(rel).or_default(),
            "agents.max_threads",
        );
    }
    Ok(())
}

fn print_report(app: &mut App) {
    ui::write_changed_paths_report(app);
    ui::out(app, "");
    ui::out_color(
        app,
        "=== Installation report ===",
        &app.colors.header.clone(),
    );
    ui::out(
        app,
        &format!("Agentic version: {}", crate::app_version_label()),
    );
    ui::out(app, &format!("Project dir: {}", app.project_dir));
    ui::out(
        app,
        &format!("Knowledge base repo: {}", app.kb.root_label()),
    );
    ui::out(
        app,
        &format!("Config file: {}", app.app_config_file().display()),
    );
    ui::out(
        app,
        &format!("JSON config file: {}", app.app_config_json_file().display()),
    );
    ui::out(
        app,
        &format!("Agent OS targets: {}", app.selected_agent_os.join(" ")),
    );
    ui::out(app, &format!("Areas: {}", app.selected_areas.join(" ")));
    ui::out(
        app,
        &format!("Specializations: {}", app.selected_specs.join(" ")),
    );
    ui::out(app, "");
    ui::out(
        app,
        &format!("Created directories: {}", app.created_paths.len()),
    );
    ui::out(
        app,
        &format!("Copied/generated paths: {}", app.copied_paths.len()),
    );
    ui::out(
        app,
        &format!("Changed paths report: {}", app.changed_paths_report_file),
    );
    ui::out(app, "");
    ui::out(app, "Warnings:");
    if app.warnings.is_empty() {
        ui::out(app, "- (none)");
    } else {
        for warning in app.warnings.clone() {
            ui::out(app, &format!("- {warning}"));
        }
    }
}

pub fn get_agent_binary_name(agent_os: &str) -> &'static str {
    match agent_os {
        "codex" => "codex",
        "claude" => "claude",
        "opencode" => "opencode",
        "cursor" => "cursor-agent",
        "gemini" => "gemini",
        "antigravity" => "antigravity",
        _ => "",
    }
}

fn binary_available(name: &str) -> bool {
    let Ok(path_var) = std::env::var("PATH") else {
        return false;
    };
    std::env::split_paths(&path_var).any(|dir| {
        let candidate = dir.join(name);
        candidate.is_file()
    })
}

fn print_missing_agent_binary_guides(app: &mut App) {
    let platform_label = crate::app::detect_runtime_platform_label();
    let mut missing_lines: Vec<String> = Vec::new();
    for agent_os in app.selected_agent_os.clone() {
        let binary = get_agent_binary_name(&agent_os);
        if binary.is_empty() || binary_available(binary) {
            continue;
        }
        let install_link = match agent_os.as_str() {
            "codex" => "https://github.com/openai/codex",
            "claude" => "https://docs.anthropic.com/en/docs/claude-code/quickstart",
            "opencode" => "https://opencode.ai/docs",
            "cursor" => "https://docs.cursor.com/get-started/installation",
            "gemini" => "https://github.com/google-gemini/gemini-cli",
            "antigravity" => "https://github.com/getantigravity/antigravity",
            _ => "",
        };
        missing_lines.push(format!(
            "- {agent_os}: binary '{binary}' is not installed on {platform_label}."
        ));
        if !install_link.is_empty() {
            missing_lines.push(format!("  Install guide: {install_link}"));
        }
    }
    if missing_lines.is_empty() {
        return;
    }
    ui::out(app, "");
    ui::out_color(
        app,
        "=== Agent binary setup recommendations ===",
        &app.colors.header.clone(),
    );
    for line in missing_lines {
        ui::out(app, &line);
    }
}

pub fn changelog_section(changelog: &str, version_label: &str) -> Option<String> {
    let wanted = format!("## {version_label}");
    let mut in_section = false;
    let mut lines: Vec<&str> = Vec::new();
    for line in changelog.lines() {
        // Accept a status suffix such as `## v1.4.0 (unreleased)`.
        if line == wanted || line.starts_with(&format!("{wanted} ")) {
            in_section = true;
            lines.push(line);
            continue;
        }
        if in_section && line.starts_with("## ") {
            break;
        }
        if in_section {
            lines.push(line);
        }
    }
    if lines.is_empty() {
        None
    } else {
        Some(lines.join("\n"))
    }
}

fn print_current_changelog(app: &mut App) {
    let version = crate::app_version_label();
    let Some(changelog) = app.kb.read_file("CHANGELOG.md") else {
        ui::warn(app, "CHANGELOG.md not found; skipping changelog output");
        return;
    };
    let Some(section) = changelog_section(&changelog, &version) else {
        ui::warn(app, &format!("No changelog section found for {version}"));
        return;
    };
    ui::out(app, "");
    ui::out_color(
        app,
        &format!("=== Changelog {version} ==="),
        &app.colors.header.clone(),
    );
    for line in section.lines() {
        if line == format!("## {version}") {
            continue;
        }
        ui::out(app, line);
    }
}

pub fn run_install(app: &mut App) -> crate::Result<()> {
    if !app.upgrade_mode {
        ui::init_run_logging(app);
    }
    normalize_selected_agent_os(app);
    validate_inputs(app)?;
    crate::profile::validate_selected(app)?;
    agentsmd::resolve_mode(app);

    app.project_dir = util::normalize_project_dir_path(&app.project_dir);
    let project_dir = PathBuf::from(&app.project_dir);
    let first_install = !app.upgrade_mode && !app.project_manifest_path().exists();
    app.ensure_dir(&project_dir);

    mcp::sync_selected_mcps_from_env(app);
    crate::jev_hooks::configure(app)?;
    crate::jev_hooks::ensure_ignores(app, &project_dir)?;

    configure_opencode_plugins_if_needed(app)?;
    crate::notify::configure(app)?;
    crate::profile::prepare(app)?;
    crate::claude::configure_profile(app)?;
    crate::legacy::migrate_renamed_roles(app, &project_dir)?;
    crate::legacy::remove_mempalace(app, &project_dir)?;
    copy_extensions(app, &project_dir)?;
    configure_opencode_profile_if_needed(app)?;
    crate::mapper::configure_opencode_agent_model_mapper_if_needed(app)?;
    crate::profile::apply_opencode(app, &project_dir)?;
    let company = crate::company::prepare(app)?;
    let skill_packs = crate::skill_packs::prepare(app, &company)?;
    copy_specialization_assets(app, &project_dir)?;
    crate::company::install(app, &project_dir, &company)?;
    crate::skill_packs::install(app, &project_dir, &skill_packs)?;
    crate::claude::generate_commands(app, &project_dir)?;
    crate::profile::install_commands(app, &project_dir)?;
    agentsmd::generate_agents_md(app, &project_dir)?;
    agentsmd::copy_memory_md(app, &project_dir)?;
    agentsmd::copy_review_pipeline(app, &project_dir)?;
    if app.selected_agent_os_contains("codex") {
        write_codex_features_config(app)?;
    }
    crate::jev_hooks::install(app, &project_dir)?;
    crate::notify::install(app, &project_dir)?;
    crate::gate::install(app, &project_dir)?;
    mcp::sync_selected_mcps_from_env(app);
    mcp::sync_legacy_mcp_env_from_selected(app);
    mcp::configure_context7_if_needed(app)?;
    mcp::configure_selected_mcps_if_needed(app)?;
    crate::claude::write_settings(app, &project_dir)?;
    if !app.upgrade_mode {
        mcp::check_selected_mcp_runtime_prerequisites(app);
    }
    manifest::write_agentic_manifest(app, &project_dir)?;
    if app.upgrade_mode {
        return Ok(());
    }
    if first_install {
        crate::project_update::retire_legacy_artifacts(app, &project_dir)?;
    }
    crate::gate::write_baseline(app, &project_dir)?;
    crate::gitstate::report(app, &project_dir);
    print_report(app);
    agentsmd::print_keep_hint(app);
    crate::company::report_duplicates(app, &project_dir);
    print_missing_agent_binary_guides(app);
    print_current_changelog(app);
    doctor::run_agentic_doctor(app);
    ui::out(app, &format!("Agentic log file: {}", app.run_log_file));
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::Value;

    fn test_app(project: &Path) -> App {
        let mut app = App::new().unwrap();
        app.project_dir = project.to_string_lossy().to_string();
        app.selected_agent_os = vec!["default".to_string()];
        app.selected_areas = vec!["software".to_string()];
        app.selected_specs = vec!["software.backend".to_string()];
        app
    }

    #[test]
    fn normalize_agent_os_defaults() {
        let mut app = App::new().unwrap();
        app.selected_agent_os = vec![" ".to_string(), "".to_string()];
        normalize_selected_agent_os(&mut app);
        assert_eq!(app.selected_agent_os, vec!["default"]);
        app.selected_agent_os = vec!["opencode".to_string(), "opencode".to_string()];
        normalize_selected_agent_os(&mut app);
        assert_eq!(app.selected_agent_os, vec!["opencode"]);
    }

    #[test]
    fn spec_aliases_apply_only_to_missing_specs() {
        let tmp = tempfile::tempdir().unwrap();
        let mut app = test_app(tmp.path());
        app.selected_specs = vec!["software.backend".into(), "software.ghost".into()];
        assert!(resolve_spec_aliases(&mut app).is_empty());
        assert_eq!(unknown_specs(&app), vec!["software.ghost"]);
        assert!(unknown_specs_message(&app, &unknown_specs(&app)).contains("Available:"));
        for (id, targets) in crate::kb::SPEC_ALIASES {
            assert!(!targets.is_empty() && !targets.contains(id));
            for target in *targets {
                let (area, spec) = target.split_once('.').unwrap();
                assert!(
                    app.kb.dir_exists(&format!("areas/{area}/{spec}")),
                    "{target}"
                );
            }
        }
        assert!(crate::kb::spec_alias("software.backend").is_none());
    }

    #[test]
    fn validate_rejects_bad_inputs() {
        let tmp = tempfile::tempdir().unwrap();
        let mut app = test_app(tmp.path());
        app.selected_areas = vec!["ghost".to_string()];
        assert!(validate_inputs(&mut app).is_err());

        let mut app = test_app(tmp.path());
        app.selected_specs = vec!["nodot".to_string()];
        assert!(validate_inputs(&mut app).is_err());

        let mut app = test_app(tmp.path());
        app.selected_specs = vec!["software.ghost".to_string()];
        assert!(validate_inputs(&mut app).is_err());

        let mut app = test_app(tmp.path());
        app.selected_specs = vec!["devops.sre".to_string()];
        assert!(validate_inputs(&mut app).is_err());

        let mut app = test_app(tmp.path());
        app.selected_agent_os = vec!["ghostos".to_string()];
        assert!(validate_inputs(&mut app).is_err());

        let mut app = test_app(tmp.path());
        assert!(validate_inputs(&mut app).is_ok());
    }

    #[test]
    fn profile_labels_roundtrip() {
        assert_eq!(
            opencode_profile_label("openai"),
            "models: OpenAI (openai) · role→model"
        );
        assert_eq!(
            opencode_profile_id_from_label(&opencode_profile_label("openai")),
            "openai"
        );
        assert_eq!(
            opencode_profile_id_from_label(&opencode_profile_label("custom")),
            "custom"
        );
        assert_eq!(opencode_profile_id_from_label("custom profile"), "custom");
        assert_eq!(
            opencode_plugin_id_from_label("Telegram Notifications"),
            "telegram-notification"
        );
        assert_eq!(
            opencode_plugin_label("agent-model-mapper"),
            "Agent Model Mapping"
        );
        assert!(opencode_profile_is_none(""));
        assert!(opencode_profile_is_none("none"));
        assert!(!opencode_profile_is_none("openai"));
    }

    #[test]
    fn changelog_section_extraction() {
        let changelog = "# Changelog\n\n## v2.0.0\n- new\n\n## v1.0.0\n- old\n";
        let section = changelog_section(changelog, "v2.0.0").unwrap();
        assert!(section.contains("- new"));
        assert!(!section.contains("- old"));
        assert!(changelog_section(changelog, "v9.9.9").is_none());
        let unreleased = "## v1.4.0 (unreleased)\n- next\n\n## v1.4.01\n- other\n";
        assert!(changelog_section(unreleased, "v1.4.0")
            .unwrap()
            .contains("- next"));
        assert!(changelog_section(unreleased, "v1.4").is_none());
    }

    #[test]
    fn full_install_non_interactive() {
        let tmp = tempfile::tempdir().unwrap();
        let config_home = tempfile::tempdir().unwrap();
        let mut app = test_app(tmp.path());
        app.config_home_override = Some(config_home.path().to_path_buf());
        app.home = config_home.path().to_path_buf();
        app.doctor_enabled_env = false;
        run_install(&mut app).unwrap();
        assert!(tmp.path().join("AGENTS.md").is_file());
        assert!(tmp.path().join("MEMORY.md").is_file());
        assert!(tmp.path().join(".agent/rules").is_dir());
        assert!(tmp.path().join(".agentic.json").is_file());
    }

    #[test]
    fn codex_features_written() {
        let tmp = tempfile::tempdir().unwrap();
        let config = tmp.path().join(".codex/config.toml");
        let mut app = test_app(tmp.path());
        app.install_profile = crate::profile::TEAM.into();
        write_codex_features_config(&mut app).unwrap();
        assert_eq!(
            std::fs::read_to_string(&config).unwrap(),
            "[features]\nmemories = true\n"
        );

        // team -> lean upgrade drops the key that agentic owns.
        crate::manifest::write_agentic_manifest(&mut app, tmp.path()).unwrap();
        app.install_profile = crate::profile::LEAN.into();
        write_codex_features_config(&mut app).unwrap();
        assert_eq!(std::fs::read_to_string(&config).unwrap(), "");
        // The manifest stops claiming the key, so a later user value survives upgrades.
        crate::manifest::write_agentic_manifest(&mut app, tmp.path()).unwrap();
        assert!(!crate::upgrade_config::owns_key(
            &app,
            ".codex/config.toml",
            "features.memories"
        ));
    }

    #[test]
    fn jev_thread_capacity_is_team_only() {
        let tmp = tempfile::tempdir().unwrap();
        let config = tmp.path().join(".codex/config.toml");
        let mut app = test_app(tmp.path());
        app.jev_enabled = Some(true);
        app.install_profile = crate::profile::LEAN.into();
        write_codex_features_config(&mut app).unwrap();
        assert!(!config.exists());
        app.install_profile = crate::profile::TEAM.into();
        write_codex_features_config(&mut app).unwrap();
        assert!(std::fs::read_to_string(&config)
            .unwrap()
            .contains("max_threads = 8"));
        // team + JEV -> lean + JEV drops the capacity agentic added.
        crate::manifest::write_agentic_manifest(&mut app, tmp.path()).unwrap();
        app.install_profile = crate::profile::LEAN.into();
        write_codex_features_config(&mut app).unwrap();
        assert!(!std::fs::read_to_string(&config)
            .unwrap()
            .contains("max_threads"));
    }

    #[test]
    fn lean_codex_features_keep_user_memories() {
        let tmp = tempfile::tempdir().unwrap();
        let config = tmp.path().join(".codex/config.toml");
        let mut app = test_app(tmp.path());
        app.install_profile = crate::profile::LEAN.into();
        write_codex_features_config(&mut app).unwrap();
        assert!(!config.exists());
        std::fs::create_dir_all(config.parent().unwrap()).unwrap();
        std::fs::write(&config, "[features]\nmemories = true\n").unwrap();
        write_codex_features_config(&mut app).unwrap();
        assert_eq!(
            std::fs::read_to_string(&config).unwrap(),
            "[features]\nmemories = true\n"
        );
        // A user value is never recorded as agentic-owned.
        crate::manifest::write_agentic_manifest(&mut app, tmp.path()).unwrap();
        assert!(!crate::upgrade_config::owns_key(
            &app,
            ".codex/config.toml",
            "features.memories"
        ));
    }

    #[test]
    fn extension_copy_targets() {
        let tmp = tempfile::tempdir().unwrap();
        let mut app = test_app(tmp.path());
        app.selected_agent_os = vec!["codex".to_string(), "default".to_string()];
        copy_extensions(&mut app, tmp.path()).unwrap();
        assert!(tmp.path().join(".codex").is_dir());
        assert!(!tmp.path().join(".default").exists());
    }

    #[test]
    fn interactive_plugins_telegram_and_mapper() {
        let tmp = tempfile::tempdir().unwrap();
        let home = tempfile::tempdir().unwrap();
        let mut app = test_app(tmp.path());
        app.selected_agent_os = vec!["opencode".to_string()];
        app.home = home.path().to_path_buf();
        app.config_home_override = Some(home.path().to_path_buf());
        app.interactive_override = Some(true);
        crate::prompt::set_test_answers(&["1,2", "tok", "chat"]);
        configure_opencode_plugins_if_needed(&mut app).unwrap();
        assert_eq!(app.opencode_telegram_enabled, "true");
        assert_eq!(app.opencode_agent_model_mapper_enabled, "true");
        assert_eq!(app.opencode_telegram_bot_token, "tok");
        let plugin_file = app.opencode_plugin_config_file();
        let data: Value =
            serde_json::from_str(&std::fs::read_to_string(&plugin_file).unwrap()).unwrap();
        assert_eq!(data["telegram"]["enabled"], serde_json::json!(true));
        // saved credentials flow on second run
        let mut app2 = test_app(tmp.path());
        app2.selected_agent_os = vec!["opencode".to_string()];
        app2.home = home.path().to_path_buf();
        app2.config_home_override = Some(home.path().to_path_buf());
        app2.interactive_override = Some(true);
        crate::prompt::set_test_answers(&["1", "1"]);
        configure_opencode_plugins_if_needed(&mut app2).unwrap();
        assert_eq!(app2.opencode_telegram_bot_token, "tok");
        assert_eq!(app2.opencode_telegram_chat_id, "chat");
    }

    #[test]
    fn interactive_plugins_incomplete_credentials_disable_telegram() {
        let tmp = tempfile::tempdir().unwrap();
        let home = tempfile::tempdir().unwrap();
        let mut app = test_app(tmp.path());
        app.selected_agent_os = vec!["opencode".to_string()];
        app.home = home.path().to_path_buf();
        app.config_home_override = Some(home.path().to_path_buf());
        app.interactive_override = Some(true);
        crate::prompt::set_test_answers(&["1", "", ""]);
        configure_opencode_plugins_if_needed(&mut app).unwrap();
        assert_eq!(app.opencode_telegram_enabled, "false");
        assert!(app.warnings.iter().any(|w| w.contains("incomplete")));
    }

    #[test]
    fn interactive_plugins_profile_selection() {
        let tmp = tempfile::tempdir().unwrap();
        let home = tempfile::tempdir().unwrap();
        let mut app = test_app(tmp.path());
        app.selected_agent_os = vec!["opencode".to_string()];
        app.home = home.path().to_path_buf();
        app.config_home_override = Some(home.path().to_path_buf());
        app.interactive_override = Some(true);
        crate::prompt::set_test_answers(&["3"]);
        configure_opencode_plugins_if_needed(&mut app).unwrap();
        assert_eq!(app.selected_opencode_profile, "openai");
    }

    /// The bytes that an older release wrote for `data` (`markers::to_pretty_json`, also for the
    /// copied base config) and the file after its `profile::apply_opencode` step.
    fn old_release_file(app: &App, data: &Value) -> (String, String) {
        let written = markers::to_pretty_json(data);
        let mut adjusted = data.clone();
        crate::profile::opencode_agents(&mut adjusted, &crate::profile::resolve(app, "opencode"));
        (
            util::sha256_hex(written.as_bytes()),
            markers::to_pretty_json(&adjusted),
        )
    }

    fn assert_stale_but_edit_detected(app: &App, data: &Value, case: &str) {
        let (hash, current) = old_release_file(app, data);
        assert_ne!(markers::to_pretty_json(data), current, "{case}");
        assert!(
            opencode_config_has_stale_hash(app, &current, &hash),
            "{case}"
        );
        // A user edit, or a hash of other content, is still a user edit.
        let mut edited: Value = serde_json::from_str(&current).unwrap();
        edited["small_model"] = serde_json::json!("mine/edit");
        let edited = markers::to_pretty_json(&edited);
        assert!(
            !opencode_config_has_stale_hash(app, &edited, &hash),
            "{case}"
        );
        assert!(
            !opencode_config_has_stale_hash(app, &current, &"0".repeat(64)),
            "{case}"
        );
    }

    #[test]
    fn stale_opencode_config_hash_of_an_older_release_is_not_a_user_edit() {
        // Before 16.1.0 the manifest kept the hash of the step before `profile::apply_opencode`,
        // which changed the agent list after that.
        let tmp = tempfile::tempdir().unwrap();
        let mut app = test_app(tmp.path());
        app.selected_agent_os = vec!["opencode".to_string()];
        app.selected_opencode_profile = "openai".to_string();
        let base: Value = serde_json::from_str(
            &app.kb
                .read_file("extensions/opencode/opencode.json")
                .unwrap(),
        )
        .unwrap();
        let profile = |id: &str| -> Value {
            serde_json::from_str(&opencode_profile_source(&app, id).unwrap()).unwrap()
        };
        let openai = merge_opencode_profile(base.clone(), &profile("openai"));
        assert_stale_but_edit_detected(&app, &base, "base config (telegram plugin)");
        assert_stale_but_edit_detected(&app, &openai, "openai profile");
        // The profile changed after the old install: it was githubcopilot, now it is openai.
        let copilot = merge_opencode_profile(base.clone(), &profile("githubcopilot"));
        assert_stale_but_edit_detected(&app, &copilot, "changed profile");
        // The agent model mapper wrote the file last; its models stay in the current file.
        let agents = tmp.path().join(".opencode/agents");
        std::fs::create_dir_all(&agents).unwrap();
        std::fs::write(
            agents.join("explorer.md"),
            "---\ndescription: Read-only explorer\nmode: subagent\n---\n\nExplore.\n",
        )
        .unwrap();
        let roles = crate::mapper::read_roles(&agents);
        for data in [&base, &openai] {
            let mut mapped = data.clone();
            crate::mapper::apply_mapping(
                &mut mapped,
                &roles,
                &[(
                    "explorer".into(),
                    "acme/main".into(),
                    "acme/fallback".into(),
                )],
            );
            assert_eq!(mapped["agent"]["explorer"]["model"], "acme/main");
            assert_stale_but_edit_detected(&app, &mapped, "agent model mapper");
        }
    }

    #[test]
    fn profile_applied_and_merged() {
        let tmp = tempfile::tempdir().unwrap();
        let mut app = test_app(tmp.path());
        app.selected_agent_os = vec!["opencode".to_string()];
        app.selected_opencode_profile = "openai".to_string();
        std::fs::create_dir_all(tmp.path().join(".opencode")).unwrap();
        std::fs::write(
            tmp.path().join(".opencode/opencode.json"),
            r#"{"keepme": 1}"#,
        )
        .unwrap();
        configure_opencode_profile_if_needed(&mut app).unwrap();
        let data: Value = serde_json::from_str(
            &std::fs::read_to_string(tmp.path().join(".opencode/opencode.json")).unwrap(),
        )
        .unwrap();
        assert_eq!(data["keepme"], serde_json::json!(1));
        assert!(data.as_object().unwrap().len() > 1);
    }

    #[test]
    fn user_profile_drops_local_plugin_refs() {
        let tmp = tempfile::tempdir().unwrap();
        let home = tempfile::tempdir().unwrap();
        let mut app = test_app(tmp.path());
        app.home = home.path().to_path_buf();
        app.selected_agent_os = vec!["opencode".to_string()];
        app.selected_opencode_profile = "legacy".to_string();
        let dir = app.opencode_user_profiles_dir().join("legacy");
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(
            dir.join("opencode.json"),
            r#"{"plugin": ["telegram-notification", "custom-plugin"], "agent": {"designer": {}, "mine": {}}}"#,
        )
        .unwrap();
        configure_opencode_profile_if_needed(&mut app).unwrap();
        let data: Value = serde_json::from_str(
            &std::fs::read_to_string(tmp.path().join(".opencode/opencode.json")).unwrap(),
        )
        .unwrap();
        assert_eq!(data["plugin"], serde_json::json!(["custom-plugin"]));
        assert!(data["agent"].get("designer").is_none());
        assert!(data["agent"].get("mine").is_some());
    }

    #[test]
    fn user_profile_discovery() {
        let home = tempfile::tempdir().unwrap();
        let mut app = App::new().unwrap();
        app.home = home.path().to_path_buf();
        assert!(opencode_user_profile_ids(&app).is_empty());
        let dir = app.opencode_user_profiles_dir().join("custom");
        std::fs::create_dir_all(&dir).unwrap();
        std::fs::write(dir.join("opencode.json"), "{}").unwrap();
        assert_eq!(opencode_user_profile_ids(&app), vec!["custom"]);
        assert!(opencode_profile_contains(&app, "custom"));
        assert!(opencode_profile_contains(&app, "openai"));
        assert!(!opencode_profile_contains(&app, "ghost"));
    }

    #[test]
    fn spec_assets_multi_target_dedup() {
        let tmp = tempfile::tempdir().unwrap();
        let mut app = test_app(tmp.path());
        app.selected_agent_os = vec!["kilocode".to_string(), "antigravity".to_string()];
        copy_specialization_assets(&mut app, tmp.path()).unwrap();
        assert!(tmp.path().join(".kilocode/rules").is_dir());
        assert!(tmp.path().join(".agent/rules").is_dir());
    }
}
