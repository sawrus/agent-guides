# Agentic (Rust) development Makefile.
# Rust binary targets plus content-tooling targets for areas/docs.

CARGO ?= cargo
COVERAGE_MIN ?= 80

.PHONY: help install dev build release-build test test-unit test-integration \
	e2e test-coverage lint fmt clean check-no-pycache check-version-sync \
	lint-content test-content build-docs assess-areas jev-rnd-verify blackbox blackbox-codex blackbox-opencode blackbox-claude test-jev-hooks test-notify test-jev-sdk test-gate \
	test-repo-scan repo-scan repo-scan-check repo-scan-tools repo-scan-skill context-budget check-artifacts \
	check-docs-coverage bench-v1 bench-prepare bench bench-selftest bench-report bench-regrade

help:
	@echo "Agentic Makefile targets:"
	@echo "  build            - cargo build (debug)"
	@echo "  release-build    - cargo build --release (self-contained binary)"
	@echo "  test             - all tests: unit + integration + e2e blackbox"
	@echo "  test-unit        - unit tests only (cargo test --bin agentic)"
	@echo "  test-integration - CLI integration tests (tests/cli.rs)"
	@echo "  test-content     - post-task review content contract tests"
	@echo "  e2e              - offline e2e tests with fake agent CLIs"
	@echo "  test-coverage    - coverage with $(COVERAGE_MIN)% line gate (cargo llvm-cov)"
	@echo "  lint             - cargo fmt --check + clippy -D warnings + content lint"
	@echo "  fmt              - cargo fmt"
	@echo "  clean            - cargo clean + report cleanup"
	@echo "  install          - install release binary to ~/.local/bin"
	@echo "  build-docs       - build docs catalog (content tooling)"
	@echo "  assess-areas     - area quality scorecards (content tooling)"
	@echo "  jev-rnd-verify   - inspect saved research results offline"
	@echo "  test-notify      - offline Telegram notifier tests (fake Bot API)"
	@echo "  test-gate        - offline quality gate tests (Stop checks, PreToolUse guard)"
	@echo "  test-repo-scan   - offline tests of tools/repo-scan on fixture repositories"
	@echo "  repo-scan        - static scan of REPO_SCAN_ROOTS into REPO_SCAN_OUT (no network, no repo code runs)"
	@echo "  repo-scan-check  - check repo-scan requirements (python3 >= 3.11, git; offers to install scc)"
	@echo "  repo-scan-tools  - install optional repo-scan tools (REPO_SCAN_TOOLS, default scc) into ~/.local/bin"
	@echo "  repo-scan-skill  - install the repo-scan skill into SKILL_TARGET (default ~/.claude/skills)"
	@echo "  blackbox         - real local Codex/OpenCode/Claude + JEV calculator checks (paid)"
	@echo "  blackbox-codex   - real Codex + JEV calculator check"
	@echo "  blackbox-opencode - real OpenCode V2 + JEV calculator check"
	@echo "  blackbox-claude  - real Claude Code + JEV + Telegram hook calculator check"
	@echo "  context-budget   - offline always-on context tokens per host (K1)"
	@echo "  check-artifacts  - rules/skills/workflows vs docs/artifact-standard.md (ARTIFACTS_ARGS=--write-baseline|--project <dir>)"
	@echo "  check-docs-coverage - changed code is covered by changed docs pages (BASE=origin/main)"
	@echo "  bench-selftest   - offline check of the SDLC benchmark graders and agentic bench scoring"
	@echo "  bench-v1         - build the v1 baseline binary from BENCH_V1_REF"
	@echo "  bench-prepare    - create benchmark projects and installs, no model calls"
	@echo "  bench            - real plain/v1/lean SDLC benchmark (paid, BENCH_ARGS)"
	@echo "  bench-regrade    - offline: grade saved benchmark cells with the current tasks.json"
	@echo "  bench-report     - offline Markdown report from saved benchmark results"

build:
	$(CARGO) build

jev-rnd-verify:
	$(MAKE) -f docs/jev-rnd/Makefile verify

# Live tests consume JEV quota and the locally authenticated agent's quota.
BLACKBOX_ARGS ?=
blackbox: build
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/blackbox_jev.py --host all $(BLACKBOX_ARGS)

blackbox-codex: build
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/blackbox_jev.py --host codex $(BLACKBOX_ARGS)

blackbox-opencode: build
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/blackbox_jev.py --host opencode $(BLACKBOX_ARGS)

blackbox-claude: build
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/blackbox_jev.py --host claude $(BLACKBOX_ARGS)

# Offline: always-on context estimate; set CONTEXT_BUDGET_MAX to fail above a token budget.
CONTEXT_BUDGET_MAX ?=
context-budget: build
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/context_budget.py $(if $(CONTEXT_BUDGET_MAX),--max-tokens $(CONTEXT_BUDGET_MAX))

# Artifact standard (docs/artifact-standard.md). ART-B1 installs the pack, so it needs the debug binary.
ARTIFACTS_ARGS ?=
check-artifacts: build
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/check_artifacts.py $(ARTIFACTS_ARGS)

# Docs coverage of a change (docs/regulation.md, DOC-4).
BASE ?= origin/main
DOCS_COVERAGE_ARGS ?=
check-docs-coverage:
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/check_docs_coverage.py --base $(BASE) $(DOCS_COVERAGE_ARGS)

# SDLC benchmark (docs/agentic-v2-lean/README.md). Only `bench` calls models and spends quota.
BENCH_V1_REF ?= b92d7ef
BENCH_OUT ?= .agentic-blackbox/bench
BENCH_ARGS ?=
bench-selftest:
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/bench_sdlc.py --selftest
	PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests/bench_user

bench-v1:
	@test -d target/bench-v1 || git worktree add --detach target/bench-v1 $(BENCH_V1_REF)
	cd target/bench-v1 && $(CARGO) build -q

bench-prepare: build
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/bench_sdlc.py --prepare-only --out $(BENCH_OUT) $(BENCH_ARGS)

bench: build
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/bench_sdlc.py --out $(BENCH_OUT) $(BENCH_ARGS)

bench-regrade:
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/bench_sdlc.py --out $(BENCH_OUT) --regrade

bench-report:
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/bench_sdlc.py --out $(BENCH_OUT) --report $(BENCH_OUT)/report.md

test-jev-hooks:
	PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=extensions/codex/hooks/jev:tests/notify python3 -m unittest discover -s tests/jev

test-gate:
	PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=extensions/codex/hooks/gate python3 -m unittest discover -s tests/gate

# Repository analysis (tools/repo-scan/README.md). `scan` reads files and git metadata only.
REPO_SCAN_ROOTS ?=
REPO_SCAN_OUT ?= .agentic-blackbox/repo-scan
REPO_SCAN_ARGS ?=
REPO_SCAN_TOOLS ?= scc
repo-scan-check:
	@sh tools/repo-scan/check-tools.sh

repo-scan-tools:
	sh tools/repo-scan/install-tools.sh $(REPO_SCAN_TOOLS)

SKILL_TARGET ?= $(HOME)/.claude/skills
repo-scan-skill:
	mkdir -p "$(SKILL_TARGET)/repo-scan" "$${XDG_CONFIG_HOME:-$(HOME)/.config}/agentic"
	cp -R tools/repo-scan/skill/repo-scan/. "$(SKILL_TARGET)/repo-scan/"
	echo "$(CURDIR)" > "$${XDG_CONFIG_HOME:-$(HOME)/.config}/agentic/agent-guides-home"
	@echo "installed $(SKILL_TARGET)/repo-scan (agent-guides: $(CURDIR))"

repo-scan: repo-scan-check
	@test -n "$(REPO_SCAN_ROOTS)" || (echo "set REPO_SCAN_ROOTS='<dir> [<dir>...]'" >&2; exit 2)
	PYTHONDONTWRITEBYTECODE=1 python3 tools/repo-scan/repo_scan.py scan $(REPO_SCAN_ROOTS) --out $(REPO_SCAN_OUT) $(REPO_SCAN_ARGS)

test-repo-scan:
	PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests/repo_scan

test-notify:
	PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=extensions/codex/hooks/notify:tests/notify python3 -m unittest discover -s tests/notify

release-build:
	$(CARGO) build --release

install: release-build
	./target/release/agentic self-install --force

dev:
	@echo "Run: cargo run -- tui"

test: test-unit test-integration e2e test-content test-jev-hooks test-notify test-gate test-repo-scan bench-selftest

test-content:
	PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=scripts python3 -m unittest discover -s tests/content

test-unit:
	$(CARGO) test --bin agentic

test-integration:
	$(CARGO) test --test cli

e2e:
	$(CARGO) test --test e2e_blackbox

test-coverage:
	$(CARGO) llvm-cov --fail-under-lines $(COVERAGE_MIN) --summary-only

lint:
	$(CARGO) fmt --check
	$(CARGO) clippy --all-targets -- -D warnings
	$(MAKE) check-version-sync
	$(MAKE) lint-content
	$(MAKE) check-plugin
	$(MAKE) context-budget CONTEXT_BUDGET_MAX=4000

fmt:
	$(CARGO) fmt

clean:
	$(CARGO) clean
	rm -f reports/area-quality.json reports/area-quality.md

# --- Content tooling (areas/docs payload, unchanged from the bash era) ---

lint-content:
	PYTHONPYCACHEPREFIX=/tmp/agentic-pycache-check python3 -m py_compile extensions/codex/hooks/gate/gate.py scripts/check_plugin.py scripts/context_budget.py scripts/check_artifacts.py scripts/check_docs_coverage.py scripts/bench_sdlc.py scripts/bench_user.py scripts/build_docs_catalog.py scripts/lint_prompts.py scripts/lint_review_pipeline.py scripts/assess_area_quality.py \
		tools/repo-scan/repo_scan.py tools/repo-scan/reposcan/*.py
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/lint_prompts.py --strict
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/lint_review_pipeline.py
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/build_docs_catalog.py --validate --output /tmp/agentic-catalog-check.json
	$(MAKE) check-artifacts ARTIFACTS_ARGS=
	$(MAKE) check-no-pycache

check-version-sync:
	@cargo_version=$$(sed -n 's/^version = "\(.*\)"/\1/p' Cargo.toml | head -n1); \
	npm_version=$$(node -p "require('./package.json').version" 2>/dev/null || \
		sed -n 's/.*"version"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' package.json | head -n1); \
	if [ "$$cargo_version" != "$$npm_version" ]; then \
		echo "[agentic][error] version mismatch: Cargo.toml=$$cargo_version package.json=$$npm_version"; exit 1; \
	fi

check-no-pycache:
	@if find . -path ./target -prune -o -name '__pycache__' -print -o -name '*.pyc' -print | grep -q .; then \
		echo "[agentic][error] __pycache__/*.pyc artifacts found"; exit 1; \
	fi

build-docs:
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/build_docs_catalog.py --output docs/site/catalog.json --validate

assess-areas:
	python3 scripts/assess_area_quality.py --json-output reports/area-quality.json --markdown-output reports/area-quality.md

# Pinned SDK check; install dependencies into SDK_DIR, outside the project.
SDK_DIR ?= /tmp/agentic-jev-sdk
test-jev-sdk:
	PYTHONDONTWRITEBYTECODE=1 python3 scripts/check_jev_sdk.py --sdk-dir $(SDK_DIR)

# --- Claude Code plugin (docs/claude-code/plugin.md) ---

plugin-sync:
	cp extensions/codex/hooks/gate/gate.py plugins/agentic-gate/hooks/gate.py
	python3 scripts/check_plugin.py --write-version

check-plugin:
	@python3 scripts/check_plugin.py
