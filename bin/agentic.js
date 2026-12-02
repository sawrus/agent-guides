#!/usr/bin/env node
// Thin npm launcher for the self-contained agentic Rust binary.
// On first run it downloads the release asset matching this package version
// from GitHub Releases into a per-version cache, checks it against the
// release SHA256SUMS, then executes it.

"use strict";

const { spawnSync, execFileSync } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const https = require("node:https");
const os = require("node:os");
const path = require("node:path");

const REPO = "sawrus/agent-guides";
// AGENTIC_NPM_VERSION is test-only: it replaces the package version (download URL and cache dir), so CI can run
// this launcher against an already published release. Normal use never sets it.
const VERSION = (process.env.AGENTIC_NPM_VERSION || "").replace(/^v/, "") || require("../package.json").version;

function fail(message) {
  console.error(`[agentic][error] ${message}`);
  process.exit(1);
}

function assetName() {
  const arch = { x64: "x86_64", arm64: "aarch64" }[process.arch];
  if (!arch) fail(`Unsupported architecture: ${process.arch}`);
  switch (process.platform) {
    case "linux":
      return `agentic-${arch}-unknown-linux-musl.tar.gz`;
    case "darwin":
      return `agentic-${arch}-apple-darwin.tar.gz`;
    case "win32":
      if (arch !== "x86_64") fail(`Unsupported Windows architecture: ${process.arch}`);
      return "agentic-x86_64-pc-windows-msvc.zip";
    default:
      fail(`Unsupported platform: ${process.platform}. Download a binary from https://github.com/${REPO}/releases`);
  }
}

function cacheDir() {
  const base =
    process.env.XDG_CACHE_HOME && process.env.XDG_CACHE_HOME !== ""
      ? process.env.XDG_CACHE_HOME
      : path.join(os.homedir(), ".cache");
  return path.join(base, "agentic-npm", VERSION);
}

function binaryPath() {
  const name = process.platform === "win32" ? "agentic.exe" : "agentic";
  return path.join(cacheDir(), name);
}

function download(url, dest, redirects = 0) {
  return new Promise((resolve, reject) => {
    if (redirects > 5) return reject(new Error(`Too many redirects for ${url}`));
    https
      .get(url, { headers: { "User-Agent": `agentic-npm/${VERSION}` } }, (res) => {
        if (res.statusCode >= 300 && res.statusCode < 400 && res.headers.location) {
          res.resume();
          return resolve(download(res.headers.location, dest, redirects + 1));
        }
        if (res.statusCode !== 200) {
          res.resume();
          return reject(new Error(`HTTP ${res.statusCode} for ${url}`));
        }
        const file = fs.createWriteStream(dest);
        res.pipe(file);
        file.on("finish", () => file.close(resolve));
        file.on("error", reject);
      })
      .on("error", reject);
  });
}

// Expected lowercase SHA-256 of `asset` in a sha256sum/shasum list. Accepts uppercase hex (PowerShell),
// the `*` binary-mode marker, CRLF line ends and a UTF-8 BOM.
function expectedSha256(sums, asset) {
  for (const raw of sums.replace(/^\uFEFF/, "").split("\n")) {
    const match = /^([0-9A-Fa-f]{64})\s+\*?(.+)$/.exec(raw.trim());
    if (match && match[2] === asset) return match[1].toLowerCase();
  }
  return null;
}

function verifyArchive(archive, sumsFile, asset) {
  const expected = expectedSha256(fs.readFileSync(sumsFile, "utf8"), asset);
  if (!expected) throw new Error(`SHA256SUMS has no SHA-256 line for ${asset}`);
  const actual = crypto.createHash("sha256").update(fs.readFileSync(archive)).digest("hex");
  if (actual !== expected) {
    throw new Error(`SHA-256 of ${asset} does not match SHA256SUMS: expected ${expected}, got ${actual}`);
  }
}

// Extract `archive` into `dir`. On Windows the first `tar` on PATH can be GNU tar (Git Bash, MSYS, Cygwin): it
// reads `C:` as a remote host and cannot read zip. So use bsdtar from System32 (Windows 10+), or PowerShell.
function extractArchive(archive, dir) {
  if (process.platform !== "win32") {
    // bsdtar/GNU tar handle .tar.gz on linux and macOS.
    execFileSync("tar", ["-xf", archive, "-C", dir], { stdio: "inherit" });
    return;
  }
  const root = process.env.SystemRoot || process.env.windir || "C:\\Windows";
  const systemTar = path.join(root, "System32", "tar.exe");
  if (fs.existsSync(systemTar)) {
    execFileSync(systemTar, ["-xf", archive, "-C", dir], { stdio: "inherit" });
    return;
  }
  // Paths go through environment variables, so no quoting is needed in the command.
  execFileSync(
    "powershell",
    [
      "-NoProfile",
      "-NonInteractive",
      "-Command",
      "Expand-Archive -LiteralPath $env:AGENTIC_ZIP -DestinationPath $env:AGENTIC_DEST -Force",
    ],
    { stdio: "inherit", env: { ...process.env, AGENTIC_ZIP: archive, AGENTIC_DEST: dir } },
  );
}

async function ensureBinary() {
  const binary = binaryPath();
  if (process.env.AGENTIC_NPM_BINARY) return process.env.AGENTIC_NPM_BINARY;
  if (fs.existsSync(binary)) return binary;

  const asset = assetName();
  const base = `https://github.com/${REPO}/releases/download/v${VERSION}`;
  const url = `${base}/${asset}`;
  const dir = cacheDir();
  fs.mkdirSync(dir, { recursive: true });
  const archive = path.join(dir, asset);
  const sumsFile = path.join(dir, "SHA256SUMS");

  console.error(`[agentic] Downloading ${url}`);
  await download(url, archive);
  // Fail closed: never extract an archive that does not match the release checksums.
  try {
    await download(`${base}/SHA256SUMS`, sumsFile);
    verifyArchive(archive, sumsFile, asset);
  } catch (err) {
    fs.rmSync(archive, { force: true });
    fs.rmSync(sumsFile, { force: true });
    fail(`Checksum check failed, the binary was not installed: ${err.message}`);
  }
  fs.rmSync(sumsFile, { force: true });

  try {
    extractArchive(archive, dir);
  } catch (err) {
    fail(`Failed to extract ${archive}: ${err.message}`);
  }
  fs.rmSync(archive, { force: true });
  if (!fs.existsSync(binary)) fail(`Archive did not contain the agentic binary (${binary})`);
  if (process.platform !== "win32") fs.chmodSync(binary, 0o755);
  return binary;
}

ensureBinary()
  .then((binary) => {
    const result = spawnSync(binary, process.argv.slice(2), { stdio: "inherit" });
    if (result.error) fail(`Failed to launch ${binary}: ${result.error.message}`);
    process.exit(result.status === null ? 1 : result.status);
  })
  .catch((err) => fail(`${err.message}. You can install manually from https://github.com/${REPO}/releases`));
