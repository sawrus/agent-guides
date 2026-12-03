//! `agentic report`: summarize gate records for a team lead (docs/team-report.md).
//! Read-only. It reads the JSON records of `agentic gate --ci` and of the Stop hook
//! (schema: docs/gate-ci.md) and prints totals and breakdowns. No network.

use crate::ui;
use chrono::NaiveDateTime;
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, HashSet};
use std::path::{Path, PathBuf};

const DEFAULT_DIR: &str = ".agentic/gate";
const SCHEMA_VERSION: i64 = 1;
const DEFAULT_NEWEST: usize = 10;
const TOP_FINDINGS: usize = 10;

#[derive(Debug, PartialEq)]
pub struct Options {
    pub paths: Vec<PathBuf>,
    pub json: bool,
    pub since: Option<NaiveDateTime>,
    pub newest: usize,
}

/// One not accepted record, reduced to what a lead needs to follow up.
#[derive(Debug, Clone, PartialEq)]
pub struct Failure {
    pub time: String,
    pub reason_code: String,
    pub mode: String,
    pub host: Option<String>,
    pub agent: Option<String>,
    pub provider: Option<String>,
    pub repository: Option<String>,
    pub change_id: Option<i64>,
    pub run_url: Option<String>,
    pub head: Option<String>,
}

#[derive(Debug, Default)]
pub struct Report {
    pub records: usize,
    pub accepted: usize,
    pub by_reason: BTreeMap<String, usize>,
    pub by_mode: BTreeMap<String, usize>,
    pub by_host: BTreeMap<String, usize>,
    pub by_agent: BTreeMap<String, usize>,
    pub by_provider: BTreeMap<String, usize>,
    pub findings: BTreeMap<String, usize>,
    pub failures: Vec<Failure>,
    pub skipped: usize,
    pub filtered: usize,
    pub duplicates: usize,
    seen: HashSet<String>,
}

fn str_of(v: &Value, key: &str) -> Option<String> {
    v.get(key)
        .and_then(Value::as_str)
        .filter(|s| !s.is_empty())
        .map(str::to_string)
}

/// `time_utc` first, then the older local `time`. Both sort as text.
fn record_time(v: &Value) -> String {
    str_of(v, "time_utc")
        .or_else(|| str_of(v, "time"))
        .unwrap_or_default()
}

/// A gate record has a string `reason_code` and a boolean `accepted`.
fn is_record(v: &Value) -> bool {
    v.get("reason_code").is_some_and(Value::is_string)
        && v.get("accepted").is_some_and(Value::is_boolean)
}

/// Err(reason) when the version is unknown; Ok(()) for version 1 and for older records.
fn check_schema(v: &Value) -> Result<(), String> {
    match v.get("schema_version") {
        None | Some(Value::Null) => Ok(()),
        Some(s) if s.as_i64() == Some(SCHEMA_VERSION) => Ok(()),
        Some(s) => Err(format!("unknown schema_version {s}")),
    }
}

fn count(map: &mut BTreeMap<String, usize>, key: Option<String>, unknown: &str) {
    *map.entry(key.unwrap_or_else(|| unknown.to_string()))
        .or_insert(0) += 1;
}

impl Report {
    /// Add one record. Records older than `since` are filtered out.
    pub fn add(&mut self, v: &Value, since: Option<&NaiveDateTime>) {
        // The same record can come from last.json and history.jsonl: count it once.
        if let Some(id) = str_of(v, "record_id") {
            if !self.seen.insert(id) {
                self.duplicates += 1;
                return;
            }
        }
        let time = record_time(v);
        if let Some(since) = since {
            if time.is_empty() || time_before(&time, since) {
                self.filtered += 1;
                return;
            }
        }
        let accepted = v["accepted"].as_bool().unwrap_or(false);
        let reason = str_of(v, "reason_code").unwrap_or_default();
        let ci = v.get("ci").filter(|c| c.is_object());
        let provider = ci.and_then(|c| str_of(c, "provider"));
        self.records += 1;
        if accepted {
            self.accepted += 1;
        }
        count(&mut self.by_reason, Some(reason.clone()), "unknown");
        count(&mut self.by_mode, str_of(v, "mode"), "stop");
        count(&mut self.by_host, str_of(v, "host"), "unknown");
        count(&mut self.by_agent, str_of(v, "agent"), "unknown");
        if ci.is_some() {
            count(&mut self.by_provider, provider.clone(), "other");
        }
        if let Some(list) = v.get("findings").and_then(Value::as_array) {
            for f in list {
                count(&mut self.findings, str_of(f, "code"), "unknown");
            }
        }
        if !accepted {
            self.failures.push(Failure {
                time,
                reason_code: reason,
                mode: str_of(v, "mode").unwrap_or_else(|| "stop".into()),
                host: str_of(v, "host"),
                agent: str_of(v, "agent"),
                provider,
                repository: ci.and_then(|c| str_of(c, "repository")),
                change_id: ci.and_then(|c| c.get("change_id")).and_then(Value::as_i64),
                run_url: ci.and_then(|c| str_of(c, "run_url")),
                head: str_of(v, "head"),
            });
        }
    }

    pub fn rate(&self) -> f64 {
        if self.records == 0 {
            0.0
        } else {
            self.accepted as f64 * 100.0 / self.records as f64
        }
    }

    /// Counts sorted by count (high first), then by name.
    fn sorted(map: &BTreeMap<String, usize>) -> Vec<(&String, &usize)> {
        let mut items: Vec<_> = map.iter().collect();
        items.sort_by(|a, b| b.1.cmp(a.1).then(a.0.cmp(b.0)));
        items
    }

    fn newest_failures(&self, n: usize) -> Vec<&Failure> {
        let mut items: Vec<&Failure> = self.failures.iter().collect();
        items.sort_by(|a, b| b.time.cmp(&a.time));
        items.truncate(n);
        items
    }

    pub fn to_json(&self, newest: usize) -> Value {
        let table = |m: &BTreeMap<String, usize>| {
            let mut o = Map::new();
            for (k, v) in Self::sorted(m) {
                o.insert(k.clone(), json!(v));
            }
            Value::Object(o)
        };
        let top: Vec<Value> = Self::sorted(&self.findings)
            .into_iter()
            .take(TOP_FINDINGS)
            .map(|(code, n)| json!({"code": code, "count": n}))
            .collect();
        let failures: Vec<Value> = self
            .newest_failures(newest)
            .into_iter()
            .map(|f| {
                json!({
                    "time": f.time, "reason_code": f.reason_code, "mode": f.mode,
                    "host": f.host, "agent": f.agent, "provider": f.provider, "repository": f.repository,
                    "change_id": f.change_id, "run_url": f.run_url, "head": f.head,
                })
            })
            .collect();
        json!({
            "records": self.records,
            "accepted": self.accepted,
            "not_accepted": self.records - self.accepted,
            "acceptance_rate": (self.rate() * 10.0).round() / 10.0,
            "skipped": self.skipped,
            "duplicates": self.duplicates,
            "filtered_by_since": self.filtered,
            "by_reason_code": table(&self.by_reason),
            "by_mode": table(&self.by_mode),
            "by_host": table(&self.by_host),
            "by_agent": table(&self.by_agent),
            "by_ci_provider": table(&self.by_provider),
            "top_findings": top,
            "newest_not_accepted": failures,
        })
    }

    pub fn to_markdown(&self, newest: usize) -> String {
        let mut out = String::from("# Agentic gate report\n\n");
        out.push_str(&format!(
            "- Records: {}\n- Accepted: {}\n- Not accepted: {}\n- Acceptance rate: {:.1}%\n",
            self.records,
            self.accepted,
            self.records - self.accepted,
            self.rate()
        ));
        if self.skipped > 0 {
            out.push_str(&format!("- Skipped files: {}\n", self.skipped));
        }
        if self.duplicates > 0 {
            out.push_str(&format!(
                "- Duplicate records ignored: {}\n",
                self.duplicates
            ));
        }
        if self.filtered > 0 {
            out.push_str(&format!("- Older than `--since`: {}\n", self.filtered));
        }
        let table = |out: &mut String, title: &str, head: &str, m: &BTreeMap<String, usize>| {
            if m.is_empty() {
                return;
            }
            out.push_str(&format!(
                "\n## {title}\n\n| {head} | Records |\n|---|---:|\n"
            ));
            for (k, n) in Self::sorted(m) {
                out.push_str(&format!("| `{k}` | {n} |\n"));
            }
        };
        table(&mut out, "By reason", "Reason code", &self.by_reason);
        table(&mut out, "By mode", "Mode", &self.by_mode);
        table(&mut out, "By host", "Host", &self.by_host);
        table(&mut out, "By agent", "Agent", &self.by_agent);
        table(&mut out, "By CI provider", "Provider", &self.by_provider);
        if !self.findings.is_empty() {
            out.push_str("\n## Top findings\n\n| Finding code | Count |\n|---|---:|\n");
            for (k, n) in Self::sorted(&self.findings).into_iter().take(TOP_FINDINGS) {
                out.push_str(&format!("| `{k}` | {n} |\n"));
            }
        }
        let failures = self.newest_failures(newest);
        if !failures.is_empty() {
            out.push_str(&format!("\n## Newest not accepted (up to {newest})\n\n"));
            out.push_str(
                "| Time (UTC) | Reason | Mode | Agent | Where | Change | Link |\n|---|---|---|---|---|---|---|\n",
            );
            for f in failures {
                let place = f
                    .repository
                    .clone()
                    .or_else(|| f.host.clone())
                    .unwrap_or_else(|| "-".into());
                let change = match (f.change_id, &f.head) {
                    (Some(id), _) => format!("#{id}"),
                    (None, Some(h)) => h.chars().take(8).collect(),
                    _ => "-".into(),
                };
                out.push_str(&format!(
                    "| {} | `{}` | {} | {} | {} | {} | {} |\n",
                    if f.time.is_empty() { "-" } else { &f.time },
                    f.reason_code,
                    f.mode,
                    f.agent.as_deref().unwrap_or("unknown"),
                    place,
                    change,
                    f.run_url.as_deref().unwrap_or("-")
                ));
            }
        }
        out
    }
}

/// All `*.json` files under `path` (or `path` itself when it is a file), sorted.
fn collect_files(path: &Path, out: &mut Vec<PathBuf>) -> std::io::Result<()> {
    if path.is_dir() {
        let mut entries: Vec<_> = std::fs::read_dir(path)?.collect::<Result<_, _>>()?;
        entries.sort_by_key(|e| e.path());
        for e in entries {
            let p = e.path();
            // file_type() does not follow symlinks: no loops.
            if e.file_type()?.is_dir() {
                collect_files(&p, out)?;
            } else if p.extension().is_some_and(|x| x == "json" || x == "jsonl") {
                out.push(p);
            }
        }
    } else if path.is_file() {
        out.push(path.to_path_buf());
    } else {
        return Err(std::io::Error::new(
            std::io::ErrorKind::NotFound,
            format!("{}: no such file or directory", path.display()),
        ));
    }
    Ok(())
}

const TIME_FORMAT: &str = "%Y-%m-%dT%H:%M:%S";

/// Parse a record time (`time_utc` or the older local `time`); None when it is not a datetime.
fn parse_time(t: &str) -> Option<NaiveDateTime> {
    NaiveDateTime::parse_from_str(t.trim_end_matches('Z'), TIME_FORMAT).ok()
}

/// Compare as datetimes. A time that does not parse falls back to a text comparison.
fn time_before(time: &str, since: &NaiveDateTime) -> bool {
    match parse_time(time) {
        Some(t) => t < *since,
        None => time < since.format(TIME_FORMAT).to_string().as_str(),
    }
}

/// Accept a date (`2026-11-05`, `2026-1-5`) or `YYYY-MM-DDTHH:MM[:SS][Z]`.
fn parse_since(s: &str) -> Result<NaiveDateTime, String> {
    let t = s.trim_end_matches('Z');
    chrono::NaiveDate::parse_from_str(t, "%Y-%m-%d")
        .ok()
        .and_then(|d| d.and_hms_opt(0, 0, 0))
        .or_else(|| NaiveDateTime::parse_from_str(t, TIME_FORMAT).ok())
        .or_else(|| NaiveDateTime::parse_from_str(t, "%Y-%m-%dT%H:%M").ok())
        .ok_or_else(|| format!("bad --since value `{s}`: use YYYY-MM-DD or YYYY-MM-DDTHH:MM:SS"))
}

pub fn parse_args(rest: &[String]) -> Result<Options, String> {
    let mut o = Options {
        paths: Vec::new(),
        json: false,
        since: None,
        newest: DEFAULT_NEWEST,
    };
    let mut i = 0;
    while i < rest.len() {
        let arg = rest[i].as_str();
        let (name, inline) = match arg.split_once('=') {
            Some((n, v)) if n.starts_with("--") => (n, Some(v.to_string())),
            _ => (arg, None),
        };
        let value = |i: &mut usize| -> Result<String, String> {
            if let Some(v) = inline.clone() {
                return Ok(v);
            }
            *i += 1;
            rest.get(*i)
                .cloned()
                .ok_or_else(|| format!("{name} needs a value"))
        };
        match name {
            "--format" => match value(&mut i)?.as_str() {
                "markdown" => o.json = false,
                "json" => o.json = true,
                other => return Err(format!("bad --format `{other}`: use markdown or json")),
            },
            "--since" => o.since = Some(parse_since(&value(&mut i)?)?),
            "--newest" => {
                o.newest = value(&mut i)?
                    .parse()
                    .map_err(|_| "--newest needs a number".to_string())?
            }
            _ if name.starts_with("--") => return Err(format!("unknown option {name}")),
            _ => o.paths.push(PathBuf::from(arg)),
        }
        i += 1;
    }
    if o.paths.is_empty() {
        o.paths.push(PathBuf::from(DEFAULT_DIR));
    }
    Ok(o)
}

/// Files of the gate folder that are state, not records. They are skipped without a warning.
const STATE_FILES: [&str; 2] = ["state.json", "baseline.json"];

/// Read the records under the paths. Warnings go to `warn`. A `.jsonl` file holds one record per line.
pub fn build(o: &Options, warn: &mut dyn FnMut(&str)) -> std::io::Result<Report> {
    let mut files = Vec::new();
    for p in &o.paths {
        collect_files(p, &mut files)?;
    }
    let mut report = Report::default();
    for f in files {
        let name = f.file_name().and_then(|n| n.to_str()).unwrap_or("");
        if STATE_FILES.contains(&name) {
            continue;
        }
        let text = match std::fs::read_to_string(&f) {
            Ok(t) => t,
            Err(e) => {
                warn(&format!("skip {}: {e}", f.display()));
                report.skipped += 1;
                continue;
            }
        };
        let text = text.trim_start_matches('\u{feff}');
        let lines = f.extension().is_some_and(|x| x == "jsonl");
        let units: Vec<(String, &str)> = if lines {
            text.lines()
                .enumerate()
                .filter(|(_, l)| !l.trim().is_empty())
                .map(|(n, l)| (format!("{}:{}", f.display(), n + 1), l))
                .collect()
        } else {
            vec![(f.display().to_string(), text)]
        };
        for (label, unit) in units {
            let v: Value = match serde_json::from_str(unit) {
                Ok(v) => v,
                Err(e) => {
                    warn(&format!("skip {label}: not JSON ({e})"));
                    report.skipped += 1;
                    continue;
                }
            };
            if !is_record(&v) {
                warn(&format!("skip {label}: not a gate record"));
                report.skipped += 1;
            } else if let Err(why) = check_schema(&v) {
                warn(&format!("skip {label}: {why}"));
                report.skipped += 1;
            } else {
                report.add(&v, o.since.as_ref());
            }
        }
    }
    Ok(report)
}

pub fn run_cli(rest: &[String]) -> crate::Result<()> {
    let fail = |msg: &str| -> crate::Result<()> {
        ui::error_plain(msg);
        Err(Box::new(crate::upgrade::ChildExit(2)))
    };
    let o = match parse_args(rest) {
        Ok(o) => o,
        Err(e) => return fail(&e),
    };
    let mut warn = |m: &str| eprintln!("warning: {m}");
    let report = match build(&o, &mut warn) {
        Ok(r) => r,
        Err(e) => return fail(&format!("agentic report: {e}")),
    };
    if o.json {
        println!(
            "{}",
            serde_json::to_string_pretty(&report.to_json(o.newest))?
        );
    } else {
        print!("{}", report.to_markdown(o.newest));
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rec(reason: &str, accepted: bool, extra: Value) -> Value {
        let mut v = json!({
            "schema_version": 1, "mode": "stop", "time_utc": "2026-11-02T10:00:00Z",
            "host": "claude", "reason_code": reason, "accepted": accepted,
            "findings": [], "ci": null,
        });
        for (k, val) in extra.as_object().unwrap() {
            v[k] = val.clone();
        }
        v
    }

    #[test]
    fn aggregates_totals_and_breakdowns() {
        let mut r = Report::default();
        r.add(&rec("checks_passed", true, json!({})), None);
        r.add(
            &rec(
                "checks_failed",
                false,
                json!({"findings": [{"code": "check_failed"}, {"code": "check_failed"}]}),
            ),
            None,
        );
        r.add(
            &rec(
                "secret_added",
                false,
                json!({"mode": "ci", "host": null, "time_utc": "2026-11-03T10:00:00Z",
                       "findings": [{"code": "secret_added"}],
                       "ci": {"provider": "github", "repository": "o/r", "change_id": 7,
                              "run_url": "https://x/run/1"}}),
            ),
            None,
        );
        assert_eq!((r.records, r.accepted), (3, 1));
        assert!((r.rate() - 33.333).abs() < 0.01);
        assert_eq!(r.by_mode["stop"], 2);
        assert_eq!(r.by_mode["ci"], 1);
        assert_eq!(r.by_host["claude"], 2);
        assert_eq!(r.by_host["unknown"], 1);
        assert_eq!(r.by_provider["github"], 1);
        assert_eq!(r.findings["check_failed"], 2);
        let newest = r.newest_failures(1);
        assert_eq!(newest[0].reason_code, "secret_added");
        assert_eq!(newest[0].change_id, Some(7));
    }

    #[test]
    fn since_filters_by_time_and_falls_back_to_local_time() {
        let mut r = Report::default();
        let old = rec(
            "checks_passed",
            true,
            json!({"time_utc": "2026-10-01T00:00:00Z"}),
        );
        let mut legacy = rec("checks_passed", true, json!({}));
        legacy.as_object_mut().unwrap().remove("time_utc");
        legacy["time"] = json!("2026-11-05T09:00:00");
        let since = parse_since("2026-11-01").unwrap();
        r.add(&old, Some(&since));
        r.add(&legacy, Some(&since));
        assert_eq!((r.records, r.filtered), (1, 1));
    }

    #[test]
    fn since_accepts_unpadded_dates_and_compares_datetimes() {
        let since = parse_since("2026-1-5").unwrap();
        assert_eq!(since, parse_since("2026-01-05T00:00:00Z").unwrap());
        assert!(!time_before("2026-01-05T00:00:00Z", &since));
        assert!(time_before("2026-01-04T23:59:59Z", &since));
        let noon = parse_since("2026-01-05T12:00").unwrap();
        assert!(time_before("2026-01-05T11:59:59Z", &noon));
        assert!(time_before("2025-12-31", &since));
        let mut r = Report::default();
        r.add(
            &rec(
                "checks_passed",
                true,
                json!({"time_utc": "2026-01-05T10:00:00Z"}),
            ),
            Some(&since),
        );
        assert_eq!(r.records, 1);
    }

    #[test]
    fn schema_and_record_checks() {
        assert!(is_record(&rec("checks_passed", true, json!({}))));
        assert!(!is_record(&json!({"a": 1})));
        assert!(check_schema(&json!({})).is_ok());
        assert!(check_schema(&json!({"schema_version": 1})).is_ok());
        assert!(check_schema(&json!({"schema_version": 2})).is_err());
    }

    #[test]
    fn empty_report_has_zero_rate() {
        let r = Report::default();
        assert_eq!(r.rate(), 0.0);
        assert!(r.to_markdown(5).contains("Records: 0"));
    }

    #[test]
    fn args_parse() {
        let s = |a: &[&str]| a.iter().map(|x| x.to_string()).collect::<Vec<_>>();
        let o = parse_args(&s(&[
            "dir",
            "--format=json",
            "--since",
            "2026-11-01",
            "--newest",
            "3",
        ]))
        .unwrap();
        assert!(o.json);
        assert_eq!(o.newest, 3);
        assert_eq!(o.paths, vec![PathBuf::from("dir")]);
        assert!(o.since.is_some());
        assert_eq!(
            parse_args(&[]).unwrap().paths,
            vec![PathBuf::from(DEFAULT_DIR)]
        );
        assert!(parse_args(&s(&["--format", "xml"])).is_err());
        assert!(parse_args(&s(&["--since", "yesterday"])).is_err());
        assert!(parse_args(&s(&["--bogus"])).is_err());
    }

    #[test]
    fn dedupes_by_record_id_and_counts_agents() {
        let mut r = Report::default();
        let a = rec(
            "checks_passed",
            true,
            json!({"record_id": "x1", "agent": "claude"}),
        );
        r.add(&a, None);
        r.add(&a, None);
        r.add(&rec("checks_passed", true, json!({})), None);
        r.add(&rec("checks_passed", true, json!({})), None);
        assert_eq!((r.records, r.duplicates), (3, 1));
        assert_eq!(r.by_agent["claude"], 1);
        assert_eq!(r.by_agent["unknown"], 2);
    }
}
