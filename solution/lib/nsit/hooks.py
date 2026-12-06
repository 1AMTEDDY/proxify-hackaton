"""Hook entry points. Each reads Claude Code's JSON from stdin and prints at most one JSON object.

Every hook swallows its own errors (logged to .claude/nsit/state/errors.log) and exits 0.
"""
import json
import os
import re
import shlex
import sys

from . import cues, dedupe, expiry, guards, pending, redact, render, scope, store

EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
GIT_CHANGE_RE = re.compile(r"\bgit\s+(?:-C\s+\S+\s+)?(?:merge|pull|checkout|switch|tag|commit|rebase|fetch|reset|"
                           r"cherry-pick|am|stash)\b")
TRIVIAL_HEADS = set(["cd", "ls", "echo", "pwd", "cat", "true", "false", "printf", "export", "set", "source", "which",
                     "type", "sleep", "clear", "head", "tail", "wc", "mkdir", "touch", "date", "whoami", "env"])
MAX_RULES_PER_INJECTION = 5


# ----------------------------------------------------------------- utilities

def q(s):
    return shlex.quote(s)


def short(t, n=160):
    t = " ".join((t or "").split())
    return t if len(t) <= n else t[:n - 3] + "..."


def cli_name():
    return "nsit"


def out_context(event, text):
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}


def session_id(data):
    return store.safe_session(data.get("session_id"))


def seen_path(sid):
    return "seen-%s.json" % sid


def seen_get(root, sid):
    d = store.read_json(store.state_path(root, seen_path(sid)), None) or {}
    return set(d.get("rules", []))


def seen_add(root, sid, ids):
    s = seen_get(root, sid) | set(ids)
    store.write_json(root, seen_path(sid), {"rules": sorted(s)})


def remember_session(root, data):
    sid = data.get("session_id")
    if not sid:
        return
    cur = store.read_json(store.state_path(root, "session.json"), None) or {}
    if cur.get("session_id") != sid:
        store.write_json(root, "session.json", {"session_id": sid})


def read_head(root):
    try:
        with open(store.state_path(root, "head.txt"), "r") as f:
            return f.read().strip()
    except OSError:
        return ""


def write_head(root, sha):
    sd = store.state_dir(root, create=True)
    store.atomic_write(os.path.join(sd, "head.txt"), sha + "\n")


def have_ledger(root):
    return os.path.exists(store.ledger_path(root))


def refresh(root, import_guards=False):
    """Run expiry/staleness (and optionally guard import), save+render if anything changed, pop notices.

    Returns (notices, import_notes, render_result).
    """
    notes, res = [], {}
    with store.Lock(root):
        ledger = store.load(root)
        before = store.dumps(ledger)
        if import_guards:
            notes = guards.import_claude_md_guards(root, ledger)
        expiry.run_check(root, ledger)
        notices, _ = expiry.pop_notices(ledger)
        if store.dumps(ledger) != before:
            store.save(root, ledger)
        if ledger["rules"] or have_ledger(root):
            res = render.render_all(root, ledger)
    return notices, notes, res


def rule_blurb(r):
    src = r.get("source") or {}
    quote = src.get("quote") or ""
    bits = ["[%s] %s" % (r["id"], r.get("text", "")), "Why: %s" % (r.get("why") or "not recorded").rstrip(".")]
    bits.append("%s, %s" % (r.get("who") or "the user", (r.get("when") or "")[:10]))
    if quote and src.get("kind") != "claude-md":
        bits.append('said: "%s"' % short(quote, 110))
    if r.get("expires"):
        bits.append("until %s" % render.expiry_text(r))
    return ". ".join(bits)


def inject_block(rules, intro):
    lines = [intro] + ["- " + rule_blurb(r) for r in rules[:MAX_RULES_PER_INJECTION]]
    return "\n".join(lines)


# ------------------------------------------------------------- SessionStart

STATIC_CONTEXT = (
    "never-say-it-twice is active: this project keeps decisions, corrections and lessons so nobody has to say "
    "them twice. When the person states a lasting rule, preference, correction or agreement, record it right away:\n"
    "  nsit add --text \"<imperative rule>\" --why \"<reason>\" --who \"<who said it>\" --quote \"<their exact words>\" "
    "[--paths \"glob\"] [--tasks \"kw\"] [--commands \"regex\"] "
    "[--until-merged BRANCH | --until-date YYYY-MM-DD | --until-tag GLOB | --until-version X.Y.Z] "
    "[--forbid-cmd \"^regex\" --block]\n"
    "--why is required. Scope it (--paths/--tasks/--commands) instead of putting it in CLAUDE.md. After a failure "
    "you resolved: nsit learn --failed \"<cmd>\" --works \"<cmd>\" --why \"<why>\". "
    "One-off remark, nothing to keep: nsit skip --reason \"...\". "
    "Replacing a line in CLAUDE.md: add --replaces-line \"<exact old line>\". "
    "Never put secret values in any argument."
)


def on_session_start(root, data):
    remember_session(root, data)
    sid = session_id(data)
    if data.get("source") in ("compact", "clear"):
        try:
            os.unlink(store.state_path(root, seen_path(sid)))
        except OSError:
            pass
    notices, notes, res = refresh(root, import_guards=True)
    head = expiry.head_sha(root)
    if head:
        write_head(root, head)
    ledger = store.load(root)
    active = store.active_rules(ledger)
    glob_rules = [r for r in active if scope.is_global(r) and (r.get("source") or {}).get("kind") != "claude-md"]
    parts = [STATIC_CONTEXT, "CLI fallback if `nsit` is not on PATH: python3 %s" % _cli_path()]
    scoped = [r for r in active if not scope.is_global(r)]
    guards_n = len([r for r in active if (r.get("enforce") or {}).get("forbid_command")
                    or (r.get("enforce") or {}).get("forbid_path")])
    if active:
        parts.append("Kept so far: %d global (listed in CLAUDE.md), %d scoped (shown when a matching file, task or "
                     "command comes up), %d enforced. Details: .claude/nsit/RULES.md." %
                     (len(glob_rules), len(scoped), guards_n))
    if res.get("claude_md") and glob_rules:
        parts.append("CLAUDE.md was just refreshed; current global rules:\n" +
                     "\n".join(render.rule_line(r) for r in glob_rules[:12]))
    for n in notes:
        parts.append("Now watching, from CLAUDE.md: " + n + ". First break warns, the next is blocked.")
    for n in notices:
        parts.append(n)
    refs = expiry.scan_stale_references(root)
    if refs:
        parts.append("Possibly stale, update or remove this line (fix with `nsit add ... --replaces-line` or edit it):\n"
                     + "\n".join(expiry.format_stale_refs(refs)))
    return out_context("SessionStart", "\n".join(parts))


def _cli_path():
    here = os.path.dirname(os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    return os.path.join(here, "bin", "nsit")


# ----------------------------------------------------------- UserPromptSubmit

def find_broken_rule(ledger, prompt):
    """An active rule the prompt seems to say was broken again."""
    ptok = dedupe.tokset(prompt)
    best, score = None, 0.0
    for r in store.active_rules(ledger):
        if (r.get("source") or {}).get("kind") == "claude-md" and not r.get("enforce"):
            continue
        rt = dedupe.tokset(r.get("text", ""))
        if len(rt) < 2:
            continue
        overlap = float(len(rt & ptok)) / float(len(rt))
        enf = (r.get("enforce") or {}).get("forbid_command")
        if enf:
            for w in re.findall(r"[a-z][a-z0-9_\-]+", re.sub(r"\\.", " ", enf.lower())):
                if w in ptok and w not in ("s", "b", "d"):
                    overlap = max(overlap, 0.6)
        if overlap > score and overlap >= 0.5:
            best, score = r, overlap
    return best


def on_prompt(root, data):
    remember_session(root, data)
    sid = session_id(data)
    prompt = data.get("prompt") or ""
    parts, notices = [], []
    ledger_exists = have_ledger(root)
    if ledger_exists:
        head = expiry.head_sha(root)
        if head and head != read_head(root):
            n, _, _ = refresh(root)
            notices += n
            write_head(root, head)
        else:
            with store.Lock(root):
                ledger = store.load(root)
                n, changed = expiry.pop_notices(ledger)
                if changed:
                    store.save(root, ledger)
                    render.render_all(root, ledger)
            notices += n
    ledger = store.load(root) if ledger_exists else store.empty_ledger()
    for n in notices:
        parts.append(n)
    # task-scoped rules
    seen = seen_get(root, sid)
    hits = [r for r in store.active_rules(ledger)
            if scope.scope_of(r)[1] and r["id"] not in seen and scope.match_task(r, prompt)]
    if hits:
        parts.append(inject_block(hits, "Project rules for this task (apply them):"))
        seen_add(root, sid, [r["id"] for r in hits[:MAX_RULES_PER_INJECTION]])
    cue = cues.detect(prompt)
    if cue:
        who = cue["who"] or store.git_user(root)
        quote = redact.redact(cue["quote"], root)
        pending.add(root, sid, cue["kind"], quote, who)
        cmd = "nsit add --text \"<imperative rule>\" --why \"<why>\" --who %s --quote %s" % (q(who), q(quote))
        if cue["kind"] == "correction":
            broken = find_broken_rule(ledger, prompt)
            msg = ("The person is correcting you (\"%s\"). That is a repeat mistake: make it stick now, before "
                   "continuing. " % short(cue["cue"], 40))
            if broken:
                msg += ("This looks like existing rule [%s] (\"%s\") being broken again: run `nsit escalate %s` "
                        "%s so it is blocked from now on. " %
                        (broken["id"], short(broken.get("text", ""), 80), broken["id"],
                         "" if (broken.get("enforce") or {}).get("forbid_command") else
                         "--forbid-cmd \"^<regex of the bad command>\""))
            else:
                msg += ("If a command or file is involved, add --forbid-cmd \"^<regex>\" (or --forbid-path GLOB) "
                        "--block. ")
            msg += "Record: " + cmd + " --type decision. If it is only about this one task: nsit skip --reason \"...\"."
        else:
            msg = ("A decision or standing preference was stated (\"%s\"). Record it NOW, before other work: %s "
                   "[scope: --paths/--tasks/--commands] [expiry: --until-merged/--until-date/--until-tag/"
                   "--until-version]. "
                   "If it is a one-off for this task only: nsit skip --reason \"...\"." % (short(cue["cue"], 40), cmd))
        parts.append(msg)
    if not parts:
        return None
    return out_context("UserPromptSubmit", "\n".join(parts))


# ---------------------------------------------------------------- PreToolUse

def tool_path(data):
    ti = data.get("tool_input") or {}
    return ti.get("file_path") or ti.get("notebook_path") or ti.get("path") or ""


def on_pre_tool(root, data):
    tool = data.get("tool_name") or ""
    ti = data.get("tool_input") or {}
    if not have_ledger(root):
        return None
    sid = session_id(data)
    command = ti.get("command") or "" if tool == "Bash" else ""
    if tool == "Bash" and scope.is_nsit_cli(command):
        return None
    deny, warns, matched_rules = None, [], []
    with store.Lock(root):
        ledger = store.load(root)
        before = store.dumps(ledger)
        hits = []
        if tool == "Bash":
            hits = guards.evaluate_bash(ledger, command)
            what = "this command (`%s`)" % short(command, 80)
        elif tool in EDIT_TOOLS:
            hits = guards.evaluate_path(ledger, root, tool_path(data))
            what = "editing %s" % scope.rel_path(root, tool_path(data))
        else:
            what = ""
        for r, _seg in hits:
            decision = guards.apply_violation(r)
            if decision == "deny":
                deny = deny or guards.deny_reason(r, what)
            else:
                warns.append(guards.warn_text(r, what))
        if store.dumps(ledger) != before:
            store.save(root, ledger)
            render.render_all(root, ledger)
        if deny:
            return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                           "permissionDecisionReason": deny}}
        # scoped injection (once per session per rule)
        seen = seen_get(root, sid)
        warned_ids = set(r["id"] for r, _ in hits)
        rp = scope.rel_path(root, tool_path(data)) if tool_path(data) else ""
        cand_paths = [rp] if rp else (scope.paths_in_command(command, root) if command else [])
        for r in sorted(store.active_rules(ledger), key=lambda r: r["id"]):
            if r["id"] in seen or r["id"] in warned_ids or scope.is_global(r):
                continue
            ok = False
            if scope.scope_of(r)[0] and any(scope.match_path(r, p) for p in cand_paths):
                ok = True
            if command and scope.scope_of(r)[2] and scope.match_command(r, command):
                ok = True
            if ok:
                matched_rules.append(r)
    pieces = list(warns)
    if matched_rules:
        pieces.append(inject_block(matched_rules, "Project rules that apply here:"))
        seen_add(root, sid, [r["id"] for r in matched_rules[:MAX_RULES_PER_INJECTION]])
    if not pieces:
        return None
    return out_context("PreToolUse", "\n".join(pieces))


# --------------------------------------------------- PostToolUse / failures

def _bash_text(resp):
    if isinstance(resp, dict):
        return "\n".join(str(resp.get(k) or "") for k in ("stdout", "stderr") if resp.get(k))
    return str(resp or "")


def _norm_tokens(cmd):
    segs = scope.command_segments(cmd)
    first = segs[-1] if segs else cmd
    return scope.command_tokens(first)


def _similar(a, b):
    ta, tb = _norm_tokens(a), _norm_tokens(b)
    if not ta or not tb:
        return False
    if ta[0] in TRIVIAL_HEADS or tb[0] in TRIVIAL_HEADS:
        return False
    if ta == tb:
        return False  # the very same command: not a "fix"
    if ta[0] == tb[0] and ta[1:2] == tb[1:2]:
        return True
    if len(ta) > 1 and ta[1:] == tb[1:]:
        return True
    return dedupe.jaccard(set(ta), set(tb)) >= 0.5


def _fail_key(cmd):
    return " ".join(_norm_tokens(cmd)[:3])


def clear_if_recorded(root, sid, command):
    if re.search(r"(^|[\s/])nsit\s+(add|learn|skip)\b", command or "") or \
            re.search(r"bin/nsit\s+(add|learn|skip)\b", command or ""):
        pending.clear(root, sid)


def on_post_failure(root, data):
    ti = data.get("tool_input") or {}
    command = ti.get("command") or ""
    if (data.get("tool_name") != "Bash") or not command or scope.is_nsit_cli(command) or data.get("is_interrupt"):
        return None
    sid = session_id(data)
    err = str(data.get("error") or "")
    m = re.match(r"\s*Exit code (\d+)", err)
    code = int(m.group(1)) if m else None
    body = re.sub(r"^\s*Exit code \d+\s*\n?", "", err).strip()
    if code == 1 and not body:
        return None  # grep/diff/test style "no match" result
    head = (_norm_tokens(command) or [""])[0]
    if head in TRIVIAL_HEADS:
        return None
    red_cmd = redact.redact(command, root)
    store.append_jsonl(root, "failures.jsonl", {"at": store.now_iso(), "session": sid, "command": red_cmd[:500],
                                                 "exit": code, "error": body[:800]})
    nudged = store.read_json(store.state_path(root, "nudged-%s.json" % sid), None) or {"failed": [], "resolved": []}
    key = _fail_key(command)
    if key in nudged["failed"]:
        return None
    nudged["failed"].append(key)
    store.write_json(root, "nudged-%s.json" % sid, nudged)
    text = ("That command failed%s: `%s`. Once you find what actually works here, record it so the next session "
            "doesn't repeat this: nsit learn --failed %s --works '<working command>' --why '<why it failed here>'" %
            (" (exit %d)" % code if code is not None else "", short(red_cmd, 100), q(short(red_cmd, 200))))
    return out_context("PostToolUseFailure", text)


def on_post_tool(root, data):
    if data.get("tool_name") != "Bash":
        return None
    ti = data.get("tool_input") or {}
    command = ti.get("command") or ""
    if not command:
        return None
    sid = session_id(data)
    clear_if_recorded(root, sid, command)
    parts = []
    resp = data.get("tool_response")
    if isinstance(resp, dict):
        code = resp.get("exit_code", resp.get("exitCode", resp.get("returncode")))
        if isinstance(code, int) and code != 0:
            return on_post_failure(root, dict(data, error="Exit code %d\n%s" % (code, _bash_text(resp))))
    if scope.is_nsit_cli(command):
        return None
    if have_ledger(root) and GIT_CHANGE_RE.search(command):
        n, _, _ = refresh(root)
        head = expiry.head_sha(root)
        if head:
            write_head(root, head)
        parts += n
    elif have_ledger(root):
        with store.Lock(root):
            ledger = store.load(root)
            n, changed = expiry.pop_notices(ledger)
            if changed:
                store.save(root, ledger)
                render.render_all(root, ledger)
        parts += n
    # success after a similar earlier failure in this session -> push for a lesson
    fails = [f for f in store.read_jsonl(root, "failures.jsonl") if f.get("session") == sid]
    if fails:
        nudged = store.read_json(store.state_path(root, "nudged-%s.json" % sid), None) or {"failed": [], "resolved": []}
        for f in reversed(fails):
            key = _fail_key(f.get("command", ""))
            if key in nudged["resolved"]:
                continue
            if _similar(f.get("command", ""), command):
                nudged["resolved"].append(key)
                store.write_json(root, "nudged-%s.json" % sid, nudged)
                red = redact.redact(command, root)
                pending.add(root, sid, "lesson", "failed: %s | works: %s" % (f.get("command", ""), red), "")
                parts.append("That worked after an earlier failure. Record the lesson now so it is never rediscovered: "
                             "nsit learn --failed %s --works %s --why '<why the first failed and this works>'" %
                             (q(short(f.get("command", ""), 200)), q(short(red, 200))))
                break
    if not parts:
        return None
    return out_context("PostToolUse", "\n".join(parts))


# --------------------------------------------------------------------- Stop

def on_stop(root, data):
    if data.get("stop_hook_active"):
        return None
    sid = session_id(data)
    p = pending.get(root, sid)
    if not p or p.get("blocked"):
        return None
    pending.mark_blocked(root, sid)
    item = p["items"][-1]
    kind = item.get("kind")
    quote = item.get("quote") or ""
    if kind == "lesson":
        reason = ("You found a command that works after one failed, but no lesson was recorded. Run: nsit learn "
                  "--failed '<cmd that failed>' --works '<cmd that works>' --why '<why>' (or nsit skip --reason "
                  "\"...\" if it was a one-off).")
    else:
        reason = ("The person gave a %s (\"%s\") but nothing was recorded. Run: nsit add --text \"<rule>\" --why "
                  "\"<why>\" --who %s --quote %s [--paths/--tasks/--commands] [--until-...] "
                  "(or nsit skip --reason \"...\" if it was only for this task). CLI fallback: python3 %s" %
                  ("correction" if kind == "correction" else "decision or preference", short(quote, 100),
                   q(item.get("who") or "the user"), q(quote), _cli_path()))
    return {"decision": "block", "reason": reason}


HANDLERS = {
    "sessionstart": on_session_start,
    "userpromptsubmit": on_prompt,
    "pretooluse": on_pre_tool,
    "posttooluse": on_post_tool,
    "posttoolusefailure": on_post_failure,
    "stop": on_stop,
}


def normalize_event(name):
    return re.sub(r"[^a-z]", "", (name or "").lower())


def run(event_arg):
    root = None
    try:
        raw = sys.stdin.read()
        try:
            data = json.loads(raw) if raw.strip() else {}
        except ValueError:
            data = {}
        if not isinstance(data, dict):
            data = {}
        root = store.resolve_root(data.get("cwd") if isinstance(data.get("cwd"), str) else None)
        handler = HANDLERS.get(normalize_event(event_arg) or normalize_event(data.get("hook_event_name")))
        if handler:
            out = handler(root, data)
            if out:
                sys.stdout.write(json.dumps(out))
                sys.stdout.flush()
    except Exception:
        try:
            store.log_error(root or os.getcwd(), "hook %s" % event_arg)
        except Exception:
            pass
    return 0
