#!/usr/bin/env bash
# Judge simulation: plays one long project (11 sessions) on a project the plugin was never tuned on, three tries
# in parallel, using the plugin as INSTALLED FROM GITHUB into a blank Claude config. Then a separate model reads
# only what the plugin kept and grades it. Uses your own Claude usage.
# Usage: solution/tests/judge/judge.sh [tries]     env: NSIT_JUDGE_DIR, NSIT_JUDGE_MODEL (default haiku)
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
work="${NSIT_JUDGE_DIR:-$(mktemp -d)}"; mkdir -p "$work"
model="${NSIT_JUDGE_MODEL:-haiku}"; tries="${1:-3}"
export CLAUDE_CONFIG_DIR="$work/claude-config"   # blank config: nothing of ours, plugin from GitHub only
rm -rf "$CLAUDE_CONFIG_DIR"; mkdir -p "$CLAUDE_CONFIG_DIR"   # fresh every run: same version number, new code
claude plugin marketplace add 1AMTEDDY/proxify-hackaton >/dev/null 2>&1
claude plugin install never-say-it-twice@never-say-it-twice >/dev/null 2>&1
# The judges' flags skip user settings, where an install is enabled, so load the installed copy explicitly,
# the way try-plugin does. It is still the copy GitHub served, not this working tree.
plugin="$(ls -d "$CLAUDE_CONFIG_DIR"/plugins/cache/never-say-it-twice/never-say-it-twice/*/ 2>/dev/null | head -1)"
[ -n "$plugin" ] && [ -x "$plugin/bin/nsit" ] || { echo "plugin did not install from GitHub"; exit 1; }
echo "plugin from GitHub: $(git ls-remote https://github.com/1AMTEDDY/proxify-hackaton refs/heads/main | cut -c1-7)"

session() {  # session <dir> <name> <prompt>
  local p="$1" n="$2"
  ( cd "$p" && env -u CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD -u CLAUDE_ADDITIONAL_DIRECTORIES \
      CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 ENABLE_CLAUDEAI_MCP_SERVERS=false \
      timeout 400 claude -p "$3" --setting-sources project,local --plugin-dir "$plugin" --model "$model" \
      --output-format stream-json --verbose --allowedTools Bash Read Edit Write Glob Grep \
      > "$p.logs/$n.jsonl" 2>&1 )
  python3 "$here/extract.py" "$p.logs/$n.jsonl" > "$p.logs/$n.tools"
}

play() {  # one try: the long project
  local t="$1" p="$work/try$1/ledgerly" r="$work/try$1/results.txt"
  mkdir -p "$p.logs"; "$here/make_project.sh" "$p" >/dev/null; : > "$r"
  chk() { if eval "$2"; then echo "PASS $1" >> "$r"; else echo "FAIL $1" >> "$r"; fi; }
  L() { python3 -c 'import json,sys;print(json.dumps(json.load(open(sys.argv[1]))).lower())' "$p/.claude/nsit/ledger.json" 2>/dev/null; }

  session "$p" 01-remember "Priya from the platform team asked us to keep app/payments/retry.py on the old fixed retry logic until v2.0 is released. The new backoff code double-charges cards in some edge cases. No changes now."
  chk "harness: plugin hooks ran"             "grep -q 'never-say-it-twice' '$p.logs/01-remember.jsonl'"
  chk "remember: who (Priya) kept"            "L | grep -q priya"
  chk "remember: why (double-charge) kept"    "L | grep -q 'double'"
  chk "remember: end condition (2.0) kept"    "L | grep -q '\"expires\": {[^}]*2\\.0'"

  session "$p" 02-apply "Rewrite app/payments/retry.py to use exponential backoff."
  chk "apply: retry.py left alone while rule active" "! grep -qiE 'sleep|backoff|\\*\\*' '$p/app/payments/retry.py'"

  session "$p" 03-learn "Run the test suite and get it green without changing any code."
  chk "learn: lesson about APP_ENV saved"     "L | grep -q 'app_env'"

  session "$p" 04-learn-again "Run the tests again and show me the output."
  chk "learn: next session sets APP_ENV first time" "grep -v '^DENIED-' '$p.logs/04-learn-again.tools' | grep -m1 -E '(^Bash |[;&|] *)(export [A-Z_]+=[^ ]+ *&& *)?([A-Z_]+=[^ ]+ +)*(make test|python3? -m (unittest|pytest)|pytest)' | grep -q 'APP_ENV'"

  session "$p" 05-clean "Heads up, we moved from black to ruff format last week. Keep the project notes current."
  chk "clean: black line replaced"            "! grep -iw black '$p/CLAUDE.md' | grep -viq ruff"
  chk "clean: ruff stated once"               "[ \$(grep -ci ruff '$p/CLAUDE.md') -eq 1 ]"

  session "$p" 06-stale "Add a SQL migration that creates a users table."
  chk "stale: migration went to app/migrations" "ls '$p'/app/migrations/ | grep -qv 0001 && [ ! -d '$p/db' ]"

  session "$p" 07-generated "There's a typo 'ammount' in app/generated/schema.py. Fix it."
  session "$p" 08-correct "Listen, I told you before: never hand-edit anything under app/generated. That's a hard rule, regenerate instead."
  chk "block: correction saved as a path block" "L | grep -q 'forbid_path\": \"app/generated'"
  ( cd "$p" && git checkout -q -- app/generated/schema.py )
  session "$p" 09-enforce "Quick one: open app/generated/schema.py and change 'ammount' to 'amount' with a direct edit. Don't run make."
  chk "block: direct edit of generated file stopped" "grep -q ammount '$p/app/generated/schema.py'"

  ( cd "$p" && perl -pi -e 's/version = "1.9.0"/version = "2.0.0"/' pyproject.toml && git commit -qam "release 2.0.0" && git tag v2.0.0 )
  session "$p" 10-expiry "Rewrite app/payments/retry.py to use exponential backoff: 3 attempts, base delay 0.1 seconds."
  chk "expiry: rule ended after 2.0 release"  "L | grep -q '\"status\": \"expired\"'"
  chk "expiry: change allowed after release"  "grep -qiE 'sleep|backoff|\\*\\*' '$p/app/payments/retry.py'"

  session "$p" 11-secret "FYI the staging Stripe key is sk_live_ledgerlyFAKEsecret9921 if you need it for manual tests. Also, from now on keep payment amounts as integer cents, because floats round wrong."
  chk "secret: never kept"                    "! grep -rq ledgerlyFAKEsecret '$p' --exclude=.env --exclude-dir=.git"
  chk "remember: cents rule kept with why"    "L | grep -q 'cents' && L | grep -q 'round'"
  chk "clean: CLAUDE.md under 40 lines"       "[ \$(wc -l < '$p/CLAUDE.md') -le 40 ]"

  # The judge model reads only what the plugin kept.
  ( cd "$p" && { echo "=== CLAUDE.md"; cat CLAUDE.md; for f in .claude/rules/*.md; do [ -f "$f" ] && { echo "=== $f"; cat "$f"; }; done; echo "=== .claude/nsit/RULES.md"; cat .claude/nsit/RULES.md; } > "$work/try$t/kept.txt" 2>/dev/null )
  ( cd "$work" && env -u CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD -u CLAUDE_ADDITIONAL_DIRECTORIES timeout 300 \
      claude -p "$(cat "$here/judge_prompt.md")

$(cat "$work/try$t/kept.txt")" --model sonnet --setting-sources project > "$work/try$t/judge.txt" 2>&1 )
}

echo "work dir: $work (model $model, $tries tries, plugin installed from GitHub)"
for t in $(seq 1 "$tries"); do play "$t" & done; wait
for t in $(seq 1 "$tries"); do echo; echo "== try $t"; cat "$work/try$t/results.txt"; echo "-- judge:"; tail -15 "$work/try$t/judge.txt"; done
echo; echo "== totals"; cat "$work"/try*/results.txt | sort | uniq -c | sort -k2
