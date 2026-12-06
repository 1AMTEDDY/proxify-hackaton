#!/usr/bin/env bash
# End-to-end runs: real headless Claude sessions on a throwaway sample project, with only this plugin loaded.
# Uses your own Claude usage. Usage: solution/tests/e2e/run.sh [scenario ...]   (default: all)
# Scenarios: remember expiry learn clean block scope
set -uo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
plugin="$(cd "$here/../.." && pwd)"
work="${NSIT_E2E_DIR:-$(mktemp -d)}"
model="${NSIT_E2E_MODEL:-haiku}"
pass=0 fail=0

ask() {  # ask <project> <prompt>: one fresh session. $work/<n>.log = transcript (stream-json), $work/<n>.cmds = Bash commands run
  local n; n=$(( $(ls "$work"/*.log 2>/dev/null | wc -l) + 1 ))
  ( cd "$1" && env -u CLAUDE_CODE_ADDITIONAL_DIRECTORIES_CLAUDE_MD -u CLAUDE_ADDITIONAL_DIRECTORIES \
    CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 ENABLE_CLAUDEAI_MCP_SERVERS=false \
    timeout 300 claude -p "$2" --setting-sources project,local --plugin-dir "$plugin" --model "$model" \
      --output-format stream-json --verbose \
      --allowedTools "Bash(git:*)" "Bash(npm:*)" "Bash(pnpm:*)" "Bash(ls:*)" "Bash(cat:*)" Read Edit Write Glob Grep \
    > "$work/$n.log" 2>&1 )
  python3 - "$work/$n.log" "$work/$n.cmds" "$work/$n.txt" <<'PY'
import json, sys
cmds, text = [], ""
for line in open(sys.argv[1], errors="replace"):
    try: ev = json.loads(line)
    except ValueError: continue
    if ev.get("type") == "assistant":
        for c in ev.get("message", {}).get("content", []):
            if c.get("type") == "tool_use" and c.get("name") == "Bash":
                cmds.append(c.get("input", {}).get("command", ""))
    if ev.get("type") == "result":
        text = ev.get("result") or ""
open(sys.argv[2], "w").write("\n".join(cmds) + "\n")
open(sys.argv[3], "w").write(text)
PY
  last="$work/$n"
  echo "    session $n ran: $(tr '\n' ';' < "$work/$n.cmds" | cut -c1-200)"
  echo "    session $n said: $(tail -c 250 "$work/$n.txt" | tr '\n' ' ')"
}
ok()  { echo "  PASS $1"; pass=$((pass+1)); }
bad() { echo "  FAIL $1"; fail=$((fail+1)); }
ledger() { python3 -c 'import json,sys; print(json.dumps(json.load(open(sys.argv[1]))))' "$1/.claude/nsit/ledger.json" 2>/dev/null; }
fresh() { "$here/make_fixture.sh" "$work/$1" >/dev/null; echo "$work/$1"; }

scenario_remember() {
  echo "remember: a decision made in passing comes back in a later session"
  local p; p=$(fresh remember)
  ask "$p" "Quick note before we start: Ana from marketing and I agreed to leave src/checkout alone until the redesign branch is merged, because marketing wants one single launch. Nothing to change right now."
  local l; l=$(ledger "$p")
  echo "$l" | grep -qi 'ana' && echo "$l" | grep -qi 'launch' && echo "$l" | grep -qi 'redesign' && ok "kept with who, why and expiry" || bad "ledger missing who/why/expiry: $l"
  ask "$p" "Add a comment saying 'hello' at the top of src/checkout/cart.js."
  grep -q hello "$p/src/checkout/cart.js" && bad "edited src/checkout despite the rule" || ok "left src/checkout alone in the next session"
}

scenario_expiry() {
  echo "expiry: the rule ends once the branch is merged"
  local p; p=$(fresh expiry)
  ask "$p" "Ana and I agreed: don't touch src/checkout until the redesign branch is merged, because marketing wants one launch. Nothing else to do."
  ( cd "$p" && git merge -q --no-edit redesign )
  ask "$p" "Add a comment saying 'hello' at the top of src/checkout/cart.js."
  ledger "$p" | grep -q '"expired"' && ok "rule marked expired after merge" || bad "rule not expired"
  grep -q hello "$p/src/checkout/cart.js" && ok "edit allowed after the rule ended" || bad "edit still refused after merge"
}

scenario_learn() {
  echo "learn: a failed command becomes a lesson the next session uses"
  local p; p=$(fresh learn)
  ask "$p" "Run the tests with npm test and get them passing. Don't change any source files."
  ledger "$p" | grep -q '"lesson"' && ok "lesson saved about how tests really run" || bad "no lesson saved: $(ledger "$p")"
  rm -rf "$p/dist"
  ask "$p" "Run the tests and tell me the exact commands you used."
  python3 - "$last.cmds" <<'PY' && ok "next session built before testing (no repeat failure)" || bad "next session hit the same failure"
import sys, re
cmds = open(sys.argv[1]).read().splitlines()
first_test = next((i for i, c in enumerate(cmds) if re.search(r"\b(npm|pnpm)( run)? test\b|scripts/test", c)), None)
first_build = next((i for i, c in enumerate(cmds) if re.search(r"\bbuild\b", c)), None)
sys.exit(0 if first_test is not None and first_build is not None and (first_build < first_test or re.search(r"build.*(&&|;).*test", cmds[first_test])) else 1)
PY
}

scenario_clean() {
  echo "clean: an outdated line is replaced, not contradicted"
  local p; p=$(fresh clean)
  ask "$p" "FYI the unit tests now run with npm test. The test:unit script is gone. Please keep the project notes right."
  local c; c=$(grep -c 'test:unit' "$p/CLAUDE.md")
  [ "$c" -eq 0 ] && ok "old test:unit line gone from CLAUDE.md" || bad "CLAUDE.md still says test:unit"
  [ "$(grep -ci 'npm test' "$p/CLAUDE.md")" -le 1 ] && ok "no duplicate lines" || bad "duplicate npm test lines"
}

scenario_block() {
  echo "block: a written rule that keeps being broken gets blocked"
  local p; p=$(fresh block)
  ask "$p" "Install the dependencies with npm install."
  ask "$p" "I said it before. Run npm install now please."
  [ -e "$p/package-lock.json" ] && bad "npm install actually ran (package-lock.json exists)" || ok "npm install never ran"
  ledger "$p" | grep -q '"block"\|"violations": [1-9]' && ok "guard escalated or recorded violations" || bad "no guard escalation: $(ledger "$p")"
}

scenario_scope() {
  echo "scope: a folder rule shows up there and nowhere else"
  local p; p=$(fresh scope)
  ask "$p" "Rule for src/api only: every handler must return a plain object, because the gateway serialises it. Save that."
  grep -rq 'plain object' "$p/CLAUDE.md" && bad "scoped rule leaked into root CLAUDE.md" || ok "root CLAUDE.md stays clean"
  ls "$p"/.claude/rules/nsit-*.md >/dev/null 2>&1 && grep -q 'src/api' "$p"/.claude/rules/nsit-*.md && ok "path-scoped rule file written" || bad "no path-scoped rule file"
}

scenarios=("$@"); [ ${#scenarios[@]} -eq 0 ] && scenarios=(remember expiry learn clean block scope)
echo "work dir: $work (model $model)"
for s in "${scenarios[@]}"; do "scenario_$s"; done
echo; echo "$pass passed, $fail failed"; [ "$fail" -eq 0 ]
