//! Self-upgrade from GitHub Releases and post-upgrade project re-sync.

use crate::app::App;
use crate::ui;
use serde_json::Value;

pub const RELEASES_LATEST_API: &str =
    "https://api.github.com/repos/sawrus/agent-guides/releases/latest";
/// The releases page redirects to `.../releases/tag/<latest>`. It is not under the REST API rate limit.
pub const RELEASES_LATEST_PAGE: &str = "https://github.com/sawrus/agent-guides/releases/latest";
const RELEASES_DOWNLOAD: &str = "https://github.com/sawrus/agent-guides/releases/download";

/// The latest stable release tag (`vX.Y.Z`) and, when the releases page failed, why the API was used.
#[derive(Debug)]
pub struct LatestRelease {
    pub tag: String,
    pub page_error: Option<String>,
}

/// Optional authentication against the GitHub API rate limit: `GITHUB_TOKEN` or `GH_TOKEN`, only for
/// github.com (not with another `GH_HOST`). The value is never printed or stored.
fn github_api_token() -> Option<String> {
    let host_ok = std::env::var("GH_HOST")
        .map(|h| h.is_empty() || h == "github.com")
        .unwrap_or(true);
    ["GITHUB_TOKEN", "GH_TOKEN"]
        .iter()
        .find_map(|k| std::env::var(k).ok().filter(|v| !v.trim().is_empty()))
        .map(|v| v.trim().to_string())
        .filter(|_| host_ok)
}

fn http_client(
    timeout: Option<std::time::Duration>,
    follow_redirects: bool,
) -> Result<reqwest::blocking::Client, String> {
    let mut builder = reqwest::blocking::Client::builder()
        .user_agent(format!("agentic/{}", crate::app_version()));
    if let Some(timeout) = timeout {
        builder = builder.timeout(timeout).connect_timeout(timeout);
    }
    if !follow_redirects {
        builder = builder.redirect(reqwest::redirect::Policy::none());
    }
    builder.build().map_err(|e| e.to_string())
}

fn latest_tag_from_api(timeout: Option<std::time::Duration>) -> Result<String, String> {
    let client = http_client(timeout, true)?;
    let token = github_api_token();
    let get = |token: Option<&String>| {
        let mut request = client.get(RELEASES_LATEST_API);
        if let Some(token) = token {
            request = request.bearer_auth(token);
        }
        request.send().map_err(|e| e.to_string())
    };
    let mut response = get(token.as_ref())?;
    // A bad or foreign token: retry once without it.
    if token.is_some() && matches!(response.status().as_u16(), 401 | 403) {
        response = get(None)?;
    }
    let release: Value = response
        .error_for_status()
        .map_err(|e| e.to_string())?
        .json()
        .map_err(|e| e.to_string())?;
    crate::update_check::latest_from_release(&release)
        .map(|v| format!("v{v}"))
        .ok_or_else(|| "no stable release tag in the API answer".to_string())
}

/// Tag from the `Location` of the releases page redirect (`.../releases/tag/v1.2.3`).
pub fn tag_from_redirect(location: &str) -> Option<String> {
    let rest = location.split_once("/releases/tag/")?.1;
    let tag = rest.split(['?', '#', '/']).next()?;
    crate::update_check::release_version(tag).map(|v| format!("v{v}"))
}

fn latest_tag_from_page(timeout: Option<std::time::Duration>) -> Result<String, String> {
    let response = http_client(timeout, false)?
        .head(RELEASES_LATEST_PAGE)
        .send()
        .map_err(|e| e.to_string())?;
    let status = response.status();
    let location = response
        .headers()
        .get(reqwest::header::LOCATION)
        .and_then(|v| v.to_str().ok())
        .unwrap_or("");
    if !status.is_redirection() {
        return Err(format!("expected a redirect, got HTTP {status}"));
    }
    tag_from_redirect(location).ok_or_else(|| format!("no release tag in redirect to '{location}'"))
}

/// The latest stable release. The redirect of the releases page comes first: it has no API rate limit
/// (60 requests per hour per IP without a token). The GitHub API is the fallback when the page fails.
pub fn latest_release(timeout: Option<std::time::Duration>) -> Result<LatestRelease, String> {
    match latest_tag_from_page(timeout) {
        Ok(tag) => Ok(LatestRelease {
            tag,
            page_error: None,
        }),
        Err(page_error) => match latest_tag_from_api(timeout) {
            Ok(tag) => Ok(LatestRelease {
                tag,
                page_error: Some(page_error),
            }),
            Err(api_error) => Err(format!(
                "releases page: {page_error}; GitHub API: {api_error}"
            )),
        },
    }
}

/// The oldest release with the hidden `__sync-project` command (v1.2.0). `upgrade --version` syncs the project
/// by running the installed release, so an older one would be installed and then fail the sync.
const MIN_PINNED_VERSION: (u64, u64, u64) = (1, 2, 0);

fn parse_semver(text: &str) -> Option<(u64, u64, u64)> {
    let mut parts = text.split('.');
    let mut next = || -> Option<u64> {
        let p = parts.next()?;
        if p.is_empty() || !p.bytes().all(|b| b.is_ascii_digit()) {
            return None;
        }
        p.parse().ok()
    };
    let version = (next()?, next()?, next()?);
    parts.next().is_none().then_some(version)
}

/// Validate the value of `upgrade --version` (`X.Y.Z` or `vX.Y.Z`, digits only) and return the tag `vX.Y.Z`.
/// Rejects releases before 1.2.0: they cannot synchronize the project after the install.
pub fn parse_release_tag(value: &str) -> Result<String, String> {
    let digits = value.strip_prefix('v').unwrap_or(value);
    let version = parse_semver(digits).ok_or_else(|| {
        format!("Invalid --version '{value}': use X.Y.Z or vX.Y.Z with digits only, for example v16.5.0")
    })?;
    if version < MIN_PINNED_VERSION {
        return Err(format!(
            "Release v{digits} is too old for --version: releases before v1.2.0 cannot synchronize the \
             project after the install (no `__sync-project` command). Releases v0.7.0 and newer have \
             SHA256SUMS, but only v1.2.0 and newer are supported for --version."
        ));
    }
    Ok(format!("v{digits}"))
}

/// Direct download link of this platform's asset; github.com/.../releases/download has no API rate limit.
pub fn release_asset_url(tag: &str) -> String {
    format!("{RELEASES_DOWNLOAD}/{tag}/{}", release_asset_name())
}

/// Direct download link of the release checksum list (`<hex>  <asset>` per line, written by `release.yml`).
pub fn release_sums_url(tag: &str) -> String {
    format!("{RELEASES_DOWNLOAD}/{tag}/{RELEASE_SUMS}")
}

const RELEASE_SUMS: &str = "SHA256SUMS";

/// The expected SHA-256 (lowercase hex) of `asset` in a `sha256sum`/`shasum -a 256` list. Accepts uppercase
/// hex (PowerShell `Get-FileHash`), the `*` binary-mode marker, CRLF line ends, and a UTF-8 BOM.
pub fn expected_sha256(sums: &str, asset: &str) -> Option<String> {
    sums.trim_start_matches('\u{feff}')
        .lines()
        .find_map(|line| {
            let (hash, name) = line.trim().split_once(char::is_whitespace)?;
            let name = name.trim_start();
            let name = name.strip_prefix('*').unwrap_or(name);
            let valid = hash.len() == 64 && hash.chars().all(|c| c.is_ascii_hexdigit());
            (valid && name == asset).then(|| hash.to_ascii_lowercase())
        })
}

/// Checks the archive bytes against the release checksum list. An asset without a line fails.
pub fn verify_asset_checksum(sums: &str, asset: &str, bytes: &[u8]) -> Result<(), String> {
    let expected = expected_sha256(sums, asset)
        .ok_or_else(|| format!("{RELEASE_SUMS} has no SHA-256 line for '{asset}'"))?;
    let actual = crate::util::sha256_hex(bytes);
    if actual != expected {
        return Err(format!(
            "SHA-256 of '{asset}' does not match {RELEASE_SUMS}: expected {expected}, got {actual}"
        ));
    }
    Ok(())
}

fn download_release_sums(client: &reqwest::blocking::Client, tag: &str) -> crate::Result<String> {
    let url = release_sums_url(tag);
    let failed = |e: String| -> crate::AnyError {
        format!(
            "Failed to download {url}: {e}. The binary was not replaced: agentic installs only an archive \
             that matches the release checksums."
        )
        .into()
    };
    let response = client.get(&url).send().map_err(|e| failed(e.to_string()))?;
    let response = response
        .error_for_status()
        .map_err(|e| failed(e.to_string()))?;
    response.text().map_err(|e| failed(e.to_string()))
}

pub fn release_asset_name() -> String {
    let os = match std::env::consts::OS {
        "macos" => "apple-darwin",
        "windows" => "pc-windows-msvc",
        _ => "unknown-linux-musl",
    };
    let arch = match std::env::consts::ARCH {
        "aarch64" => "aarch64",
        _ => "x86_64",
    };
    let ext = if std::env::consts::OS == "windows" {
        "zip"
    } else {
        "tar.gz"
    };
    format!("agentic-{arch}-{os}.{ext}")
}

/// Compare "1.2.3"-style versions; returns true when `remote` is newer.
pub fn is_newer_version(current: &str, remote: &str) -> bool {
    let parse = |v: &str| -> Vec<u64> {
        v.trim_start_matches('v')
            .split('.')
            .map(|p| {
                p.chars()
                    .take_while(|c| c.is_ascii_digit())
                    .collect::<String>()
            })
            .map(|p| p.parse::<u64>().unwrap_or(0))
            .collect()
    };
    let cur = parse(current);
    let rem = parse(remote);
    for i in 0..cur.len().max(rem.len()) {
        let c = cur.get(i).copied().unwrap_or(0);
        let r = rem.get(i).copied().unwrap_or(0);
        if r != c {
            return r > c;
        }
    }
    false
}

fn extract_binary_from_tar_gz(bytes: &[u8]) -> crate::Result<Vec<u8>> {
    let tmp = tempfile::tempdir()?;
    let archive = tmp.path().join("asset.tar.gz");
    std::fs::write(&archive, bytes)?;
    let listing = std::process::Command::new("tar")
        .arg("-tzf")
        .arg(&archive)
        .output()?;
    let names = String::from_utf8(listing.stdout)?;
    let names: Vec<_> = names.lines().collect();
    if !listing.status.success() || names.len() != 1 || !matches!(names[0], "agentic" | "./agentic")
    {
        return Err("release archive must contain exactly the agentic executable".into());
    }
    // Stream the member: archive paths and links cannot write outside a temp directory.
    let output = std::process::Command::new("tar")
        .arg("-xOzf")
        .arg(&archive)
        .arg(names[0])
        .output()?;
    if !output.status.success() || output.stdout.is_empty() {
        return Err("failed to extract release executable".into());
    }
    Ok(output.stdout)
}

fn extract_binary_from_zip(bytes: &[u8]) -> crate::Result<Vec<u8>> {
    use std::io::Read;
    let mut archive = zip::ZipArchive::new(std::io::Cursor::new(bytes))?;
    if archive.len() != 1 {
        return Err("release ZIP must contain exactly agentic.exe".into());
    }
    let mut entry = archive.by_index(0)?;
    if entry.name() != "agentic.exe" || entry.is_dir() || entry.size() > 256 * 1024 * 1024 {
        return Err("invalid release ZIP executable".into());
    }
    let mut binary = Vec::new();
    entry.read_to_end(&mut binary)?;
    Ok(binary)
}

fn validate_binary(binary: &[u8]) -> crate::Result<()> {
    let valid = binary.len() >= 64
        && match std::env::consts::OS {
            "windows" => binary.starts_with(b"MZ"),
            "macos" => binary.get(..4).is_some_and(|magic| {
                matches!(
                    magic,
                    [0xcf, 0xfa, 0xed, 0xfe]
                        | [0xfe, 0xed, 0xfa, 0xcf]
                        | [0xca, 0xfe, 0xba, 0xbe]
                        | [0xca, 0xfe, 0xba, 0xbf]
                )
            }),
            _ => binary.starts_with(b"\x7fELF"),
        };
    if !valid {
        return Err("release asset is not a platform executable".into());
    }
    Ok(())
}

pub fn upgrade_binary(app: &mut App) -> crate::Result<Option<std::path::PathBuf>> {
    ui::log(
        app,
        &format!("Current version: {}", crate::app_version_label()),
    );
    let pinned = app.upgrade_version.clone();
    if let Some(tag) = &pinned {
        ui::log(app, &format!("Pinned release: {tag}"));
    } else {
        ui::log(app, "Checking latest release on GitHub...");
    }

    if app.dry_run && pinned.is_some() {
        let tag = pinned.as_deref().unwrap_or_default();
        ui::log(app, &format!("DRY-RUN download {}", release_asset_url(tag)));
        ui::log(
            app,
            &format!("DRY-RUN check it against {}", release_sums_url(tag)),
        );
        return Ok(None);
    }
    if app.dry_run {
        ui::log(
            app,
            &format!("DRY-RUN query {RELEASES_LATEST_PAGE} (fallback {RELEASES_LATEST_API})"),
        );
        ui::log(
            app,
            &format!(
                "DRY-RUN download asset {} and check it against {RELEASE_SUMS}",
                release_asset_name()
            ),
        );
        return Ok(None);
    }

    let tag = if let Some(tag) = pinned.clone() {
        let current = crate::app_version();
        if parse_semver(&current) == parse_semver(tag.trim_start_matches('v')) {
            ui::log(app, &format!("Already at {tag}"));
            return Ok(None);
        }
        if is_newer_version(&tag, &current) {
            ui::log(
                app,
                &format!("Downgrade: {tag} is older than the installed v{current}"),
            );
        }
        tag
    } else {
        let latest = latest_release(None).map_err(|e| -> crate::AnyError {
            format!(
                "Failed to find the latest GitHub release: {e}. Set GITHUB_TOKEN or GH_TOKEN to raise the \
                 GitHub API rate limit, or AGENTIC_SKIP_BINARY_UPGRADE=1 to refresh only the project."
            )
            .into()
        })?;
        if let Some(page_error) = &latest.page_error {
            ui::warn(
                app,
                &format!("{RELEASES_LATEST_PAGE} unavailable ({page_error}); took the latest release from the GitHub API"),
            );
        }
        if !is_newer_version(&crate::app_version(), &latest.tag) {
            ui::log(app, &format!("Already up to date ({})", latest.tag));
            return Ok(None);
        }
        latest.tag
    };

    let asset_name = release_asset_name();
    let asset_url = release_asset_url(&tag);
    ui::log(app, &format!("Downloading {asset_url}"));
    let client = http_client(None, true)?;
    let response = client
        .get(&asset_url)
        .send()
        .map_err(|e| -> crate::AnyError {
            format!("Failed to download release asset: {e}").into()
        })?;
    if response.status() == reqwest::StatusCode::NOT_FOUND {
        if pinned.is_some() {
            return Err(format!(
                "Release {tag} or its asset '{asset_name}' was not found at {asset_url}. \
                 The binary was not replaced."
            )
            .into());
        }
        ui::warn(
            app,
            &format!("Release {tag} has no asset '{asset_name}'; skipping binary upgrade"),
        );
        return Ok(None);
    }
    let bytes = response
        .error_for_status()
        .map_err(|e| -> crate::AnyError {
            format!("Failed to download release asset: {e}").into()
        })?
        .bytes()?;

    // Check the archive before extraction; any failure keeps the installed binary.
    let sums = download_release_sums(&client, &tag)?;
    verify_asset_checksum(&sums, &asset_name, &bytes)
        .map_err(|e| -> crate::AnyError { format!("{e}. The binary was not replaced.").into() })?;
    ui::log(app, &format!("Checked {asset_name} against {RELEASE_SUMS}"));

    let binary = if asset_name.ends_with(".tar.gz") {
        extract_binary_from_tar_gz(&bytes)?
    } else {
        extract_binary_from_zip(&bytes)?
    };

    validate_binary(&binary)?;
    let tmp = tempfile::Builder::new()
        .suffix(if cfg!(windows) { ".exe" } else { "" })
        .tempfile_in(crate::util::tmp_dir())?;
    std::fs::write(tmp.path(), &binary)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        std::fs::set_permissions(tmp.path(), std::fs::Permissions::from_mode(0o755))?;
    }
    let tmp = tmp.into_temp_path();
    let executable: &std::path::Path = tmp.as_ref();
    let version = std::process::Command::new(executable)
        .arg("--version")
        .output()
        .map_err(|e| -> crate::AnyError {
            format!("Downloaded executable cannot run: {e}").into()
        })?;
    if !version.status.success()
        || String::from_utf8_lossy(&version.stdout)
            .trim()
            .trim_start_matches('v')
            != tag.trim_start_matches('v')
    {
        return Err("Downloaded executable version does not match release tag".into());
    }
    let installed = std::env::current_exe()?;
    self_replace::self_replace(executable)
        .map_err(|e| -> crate::AnyError { format!("Failed to replace binary: {e}").into() })?;
    ui::log(app, &format!("Updated installed binary to {tag}"));
    Ok(Some(installed))
}

pub fn sync_current_project_after_upgrade(app: &mut App) -> crate::Result<()> {
    crate::project_update::synchronize(app)
}

#[derive(Debug)]
pub struct ChildExit(pub i32);
impl std::fmt::Display for ChildExit {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "project synchronization exited with {}", self.0)
    }
}
impl std::error::Error for ChildExit {}

fn run_sync_binary(app: &App, executable: &std::path::Path) -> crate::Result<()> {
    let mut command = std::process::Command::new(executable);
    command.arg("__sync-project");
    if !app.project_dir.is_empty() {
        command.args(["--project-dir", &app.project_dir]);
    }
    if app.upgrade_force {
        command.arg("--force");
    }
    if app.dry_run {
        command.arg("--dry-run");
    }
    // The environment variable reaches a new binary of any version; `--no-doctor` sets it too.
    if !app.doctor_enabled_env {
        command.env("AGENTIC_DOCTOR", "0");
    }
    // Avoid accidentally selecting an adjacent old development checkout after replacement.
    command.env("AGENTIC_UPGRADED_PROCESS", "1");
    let status = command.status()?;
    if !status.success() {
        return Err(Box::new(ChildExit(status.code().unwrap_or(1))));
    }
    Ok(())
}

pub fn sync_with_new_binary(app: &App, executable: &std::path::Path) -> crate::Result<()> {
    run_sync_binary(app, executable)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn release_tag_parsing() {
        assert_eq!(parse_release_tag("16.5.0").unwrap(), "v16.5.0");
        assert_eq!(parse_release_tag("v16.5.0").unwrap(), "v16.5.0");
        assert_eq!(parse_release_tag("v1.2.0").unwrap(), "v1.2.0");
        assert_eq!(parse_release_tag("1.10.3").unwrap(), "v1.10.3");
        for bad in [
            "",
            "v",
            "16",
            "16.5",
            "16.5.0.1",
            "v16.5.x",
            "latest",
            "vv16.5.0",
            "16.5.0-rc1",
            "+1.2.3",
            "1..3",
            " 16.5.0",
            "../1.2.3",
            "v-1.2.3",
        ] {
            assert!(parse_release_tag(bad).is_err(), "{bad}");
        }
        let old = parse_release_tag("v1.1.9").unwrap_err();
        assert!(old.contains("v1.2.0"), "{old}");
        assert!(parse_release_tag("0.6.99").is_err());
        assert!(parse_release_tag("0.7.0").is_err());
    }

    #[test]
    fn zip_extraction_and_executable_validation() {
        use std::io::Write;
        let mut writer = zip::ZipWriter::new(std::io::Cursor::new(Vec::new()));
        writer
            .start_file("agentic.exe", zip::write::SimpleFileOptions::default())
            .unwrap();
        writer.write_all(b"MZfake-executable").unwrap();
        let bytes = writer.finish().unwrap().into_inner();
        assert_eq!(
            extract_binary_from_zip(&bytes).unwrap(),
            b"MZfake-executable"
        );
        assert!(extract_binary_from_zip(b"not a zip").is_err());
        assert!(validate_binary(b"not executable").is_err());
        assert!(validate_binary(&std::fs::read(std::env::current_exe().unwrap()).unwrap()).is_ok());
        let mut writer = zip::ZipWriter::new(std::io::Cursor::new(Vec::new()));
        writer
            .start_file("../agentic.exe", zip::write::SimpleFileOptions::default())
            .unwrap();
        writer.write_all(b"MZbad").unwrap();
        assert!(extract_binary_from_zip(&writer.finish().unwrap().into_inner()).is_err());
    }

    #[cfg(unix)]
    #[test]
    fn synchronization_uses_the_new_executable_and_propagates_status() {
        use std::os::unix::fs::PermissionsExt;
        let root = tempfile::tempdir().unwrap();
        let executable = root.path().join("new-agentic");
        std::fs::write(
            &executable,
            r#"#!/bin/sh
[ "$1" = __sync-project ] || exit 8
[ "$AGENTIC_UPGRADED_PROCESS" = 1 ] || exit 9
[ "$AGENTIC_DOCTOR" = 0 ] || exit 10
printf 'new embedded instructions' > "$3/AGENTS.md"
exit 7
"#,
        )
        .unwrap();
        std::fs::set_permissions(&executable, std::fs::Permissions::from_mode(0o755)).unwrap();
        let mut app = App::new().unwrap();
        app.project_dir = root.path().to_string_lossy().into();
        app.upgrade_force = true;
        app.doctor_enabled_env = false;
        let error = run_sync_binary(&app, &executable).unwrap_err();
        assert_eq!(error.downcast_ref::<ChildExit>().unwrap().0, 7);
        assert_eq!(
            std::fs::read_to_string(root.path().join("AGENTS.md")).unwrap(),
            "new embedded instructions"
        );
    }

    #[test]
    fn version_comparison() {
        assert!(is_newer_version("0.6.3", "v0.7.0"));
        assert!(is_newer_version("0.7.0", "0.7.1"));
        assert!(!is_newer_version("0.7.0", "v0.7.0"));
        assert!(!is_newer_version("0.7.1", "0.7.0"));
        assert!(is_newer_version("0.9.9", "1.0.0"));
        assert!(!is_newer_version("1.0.0", "0.9.9"));
        assert!(is_newer_version("1.0", "1.0.1"));
    }

    #[test]
    fn tar_gz_extraction_roundtrip() {
        let tmp = tempfile::tempdir().unwrap();
        std::fs::write(tmp.path().join("agentic"), b"fake-binary-content").unwrap();
        let archive = tmp.path().join("asset.tar.gz");
        let status = std::process::Command::new("tar")
            .arg("-czf")
            .arg(&archive)
            .arg("-C")
            .arg(tmp.path())
            .arg("agentic")
            .status()
            .unwrap();
        assert!(status.success());
        let bytes = std::fs::read(&archive).unwrap();
        let extracted = extract_binary_from_tar_gz(&bytes).unwrap();
        assert_eq!(extracted, b"fake-binary-content");
        assert!(extract_binary_from_tar_gz(b"not an archive").is_err());
    }

    #[test]
    fn tag_from_releases_page_redirect() {
        let base = "https://github.com/sawrus/agent-guides/releases";
        assert_eq!(
            tag_from_redirect(&format!("{base}/tag/v16.2.0")).as_deref(),
            Some("v16.2.0")
        );
        assert_eq!(
            tag_from_redirect(&format!("{base}/tag/16.2.0?x=1")).as_deref(),
            Some("v16.2.0")
        );
        // No release yet: GitHub redirects to the release list.
        assert_eq!(tag_from_redirect(base), None);
        assert_eq!(tag_from_redirect(&format!("{base}/tag/v17.0.0-rc.1")), None);
        assert_eq!(tag_from_redirect(""), None);
    }

    #[test]
    fn asset_url_points_to_direct_download() {
        assert_eq!(
            release_asset_url("v16.2.0"),
            format!(
                "https://github.com/sawrus/agent-guides/releases/download/v16.2.0/{}",
                release_asset_name()
            )
        );
    }

    const ASSET: &str = "agentic-x86_64-unknown-linux-musl.tar.gz";

    #[test]
    fn checksum_list_parsing() {
        let lower = "a".repeat(64);
        let upper = "AB".repeat(32);
        let sums = format!(
            "\u{feff}{lower}  agentic-aarch64-apple-darwin.tar.gz\r\n\
             {upper}  agentic-x86_64-pc-windows-msvc.zip\r\n\
             \n\
             not-a-hash  {ASSET}\n\
             {}  agentic-x86_64-unknown-linux-musl.tar.gz.sha256\n\
             {} *{ASSET}\n",
            "c".repeat(64),
            "d".repeat(64),
        );
        assert_eq!(
            expected_sha256(&sums, "agentic-aarch64-apple-darwin.tar.gz"),
            Some(lower)
        );
        assert_eq!(
            expected_sha256(&sums, "agentic-x86_64-pc-windows-msvc.zip"),
            Some("ab".repeat(32))
        );
        // The binary marker is tolerated; a bad hash and a similar name never match.
        assert_eq!(expected_sha256(&sums, ASSET), Some("d".repeat(64)));
        assert_eq!(expected_sha256(&sums, "agentic"), None);
        assert_eq!(expected_sha256("", ASSET), None);
        assert_eq!(
            expected_sha256(&format!("{}  {ASSET}", "e".repeat(63)), ASSET),
            None
        );
    }

    #[test]
    fn checksum_verification_fails_closed() {
        let bytes = b"release archive bytes";
        let good = crate::util::sha256_hex(bytes);
        assert!(verify_asset_checksum(&format!("{good}  {ASSET}\n"), ASSET, bytes).is_ok());
        assert!(verify_asset_checksum(
            &format!("{}  {ASSET}\r\n", good.to_ascii_uppercase()),
            ASSET,
            bytes
        )
        .is_ok());
        let mismatch =
            verify_asset_checksum(&format!("{}  {ASSET}\n", "0".repeat(64)), ASSET, bytes)
                .unwrap_err();
        assert!(mismatch.contains("does not match"), "{mismatch}");
        let missing =
            verify_asset_checksum(&format!("{good}  other.tar.gz\n"), ASSET, bytes).unwrap_err();
        assert!(missing.contains("no SHA-256 line"), "{missing}");
    }

    /// Live check against a published release: `AGENTIC_LIVE_CHECKSUM_TAG=v16.5.0 cargo test --bin agentic
    /// live_release_checksum -- --ignored`. Not part of the default suite (network).
    #[test]
    #[ignore]
    fn live_release_checksum() {
        let tag = std::env::var("AGENTIC_LIVE_CHECKSUM_TAG").unwrap_or_else(|_| "v16.5.0".into());
        let client = http_client(None, true).unwrap();
        let sums = download_release_sums(&client, &tag).unwrap();
        let asset = release_asset_name();
        let bytes = client
            .get(release_asset_url(&tag))
            .send()
            .unwrap()
            .error_for_status()
            .unwrap()
            .bytes()
            .unwrap();
        verify_asset_checksum(&sums, &asset, &bytes).unwrap();
        let mut tampered = bytes.to_vec();
        tampered[0] ^= 1;
        assert!(verify_asset_checksum(&sums, &asset, &tampered).is_err());
        validate_binary(&extract_binary_from_tar_gz_or_zip(&asset, &bytes)).unwrap();
    }

    fn extract_binary_from_tar_gz_or_zip(asset: &str, bytes: &[u8]) -> Vec<u8> {
        if asset.ends_with(".tar.gz") {
            extract_binary_from_tar_gz(bytes).unwrap()
        } else {
            extract_binary_from_zip(bytes).unwrap()
        }
    }

    #[test]
    fn sums_url_points_to_direct_download() {
        assert_eq!(
            release_sums_url("v16.2.0"),
            "https://github.com/sawrus/agent-guides/releases/download/v16.2.0/SHA256SUMS"
        );
    }

    #[test]
    fn asset_name_matches_platform() {
        let name = release_asset_name();
        assert!(name.starts_with("agentic-"));
        assert!(name.ends_with(".tar.gz") || name.ends_with(".zip"));
    }
}
