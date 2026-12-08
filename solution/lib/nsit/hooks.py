"""Hook entry points. Each reads Claude Code's JSON from stdin and prints at most one JSON object.

Every hook swallows its own errors (logged to .claude/nsit/state/errors.log) and exits 0.
"""
import json
import os
import re
import shlex
import sys

from . import cli, cues, dedupe, docfix, draft, expiry, guards, lessons, lint, pending, redact, render, scope, store, protect

EDIT_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")
GIT_CHANGE_RE = re.compile(r"\bgit\s+(?:-C\s+\S+\s+)?(?:merge|pull|checkout|switch|tag|commit|rebase|fetch|reset|"
                           r"cherry-pick|am|stash)\b")
TRIVIAL_HEADS = lessons.TRIVIAL_HEADS
MAX_RULES_PER_INJECTION = 5


# ----------------------------------------------------------------- utilities

AUTO_WHO = "Claude (observed in session)"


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


def clip(text, n):
    return text if len(text) <= n else text[:n - 3].rstrip() + "..."


def inject_block(rules, intro, budget=580):
    lines = [intro]
    room = budget - len(intro)
    for r in rules[:MAX_RULES_PER_INJECTION]:
        line = "- " + clip(rule_blurb(r), min(260, max(80, room)))
        if room - len(line) < 0 and len(lines) > 1:
            break
        lines.append(line)
        room -= len(line) + 1
    return "\n".join(lines)


# ------------------------------------------------------------- SessionStart

STATIC_CONTEXT = (
    "never-say-it-twice keeps this project's decisions, corrections and lessons. When the person states a lasting "
    "rule, preference or correction, record it now:\n"
    "nsit add --text \"<rule>\" --why \"<reason>\" --who \"<name>\" --quote \"<their words>\" "
    "[--paths G] [--tasks K] [--commands RE] [--until-merged BR|--until-date D|--until-tag G|--until-version V] "
    "[--forbid-cmd RE --block] [--replaces-line \"<old line>\"]\n"
    "--why is required. Scope it instead of using CLAUDE.md. After fixing a failure: nsit learn --failed \"<cmd>\" "
    "--works \"<cmd>\" --why \"<why>\". Nothing to keep: nsit skip --reason \"...\". Never put secrets in arguments."
)
SESSION_BUDGET = 1500


def on_session_start(root, data):
    remember_session(root, data)
    sid = session_id(data)
    if data.get("source") in ("compact", "clear"):
        try:
            os.unlink(store.state_path(root, seen_path(sid)))
        except OSError:
            pass
    try:
        store.prune_state(root, keep_sid=sid)
    except Exception:
        store.log_error(root, "prune-state")
    fixed = []
    try:
        fixed = docfix.apply(root)
    except Exception:
        store.log_error(root, "docfix")
    notices, notes, res = refresh(root, import_guards=True)
    head = expiry.head_sha(root)
    if head:
        write_head(root, head)
    ledger = store.load(root)
    active = store.active_rules(ledger)
    glob_rules = [r for r in active if scope.is_global(r) and (r.get("source") or {}).get("kind") != "claude-md"]
    parts = [STATIC_CONTEXT, "Run nsit as one plain command, no `||` fallback or redirects. Only if `nsit` is not found, use: python3 %s" % _cli_path()]
    scoped = [r for r in active if not scope.is_global(r)]
    guards_n = len([r for r in active if (r.get("enforce") or {}).get("forbid_command")
                    or (r.get("enforce") or {}).get("forbid_path")])
    extra = []
    if active:
        parts.append("Kept: %d global, %d scoped (shown when a matching file, task or command comes up), %d enforced. "
                     "See .claude/nsit/RULES.md." % (len(glob_rules), len(scoped), guards_n))
    for n in fixed[:4]:
        extra.append(clip(n, 220))
    for n in notices:
        extra.append(clip(n, 220))
    for n in notes:
        extra.append("Now watching from CLAUDE.md: " + clip(n, 80) + ". Breaking it is blocked.")
    refs = expiry.scan_stale_references(root)
    if refs:
        extra.append("Possibly stale, update or remove this line:")
        extra += [clip(l, 200) for l in expiry.format_stale_refs(refs, limit=3)]
    if res.get("claude_md") and glob_rules:
        extra.append("CLAUDE.md was just refreshed. Global rules now:")
        extra += [clip(render.rule_line(r), 160) for r in glob_rules[:4]]
    text = "\n".join(parts)
    for e in extra:
        if len(text) + len(e) + 1 > SESSION_BUDGET:
            text += "\n(more findings: run `nsit check`)"
            break
        text += "\n" + e
    return out_context("SessionStart", text)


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
        globs = [(r.get("enforce") or {}).get("forbid_path")] + list(scope.scope_of(r)[0])
        for gl in globs:
            base = (gl or "").replace("/**", "").rstrip("*/").lower()
            if base and "/" in base and base in (prompt or "").lower():
                overlap = max(overlap, 0.7)
        if overlap > score and overlap >= 0.5:
            best, score = r, overlap
    return best


def auto_escalate(root, rule_id, reason=""):
    """A correction that matches an existing rule: make that rule block now. Returns the rule or None."""
    with store.Lock(root):
        ledger = store.load(root)
        r = store.get_rule(ledger, rule_id)
        if not r or r.get("status") != "active":
            return None
        enf = r.get("enforce")
        weak = (r.get("why") or "")
        if reason and (not weak or weak.startswith(("written project rule", "Run ", "Use ")) or "no reason given" in weak):
            r["why"] = redact.redact(reason, root)[:200]
            store.add_history(r, "why-updated", "reason taken from the person's correction")
            store.save(root, ledger)
            render.render_all(root, ledger)
        if enf and enf.get("mode") == "block":
            return r
        if not enf:
            enf = cli.path_guard(root, r.get("text", ""))
            paths = scope.scope_of(r)[0]
            if not enf and paths and dedupe.polarity(r.get("text", "")) < 0:
                enf = {"forbid_command": "", "forbid_path": paths[0], "mode": "block",
                       "message": "Do not touch `%s`: %s" % (paths[0], r.get("text", ""))}
            if not enf:
                return None
        enf["mode"] = "block"
        r["enforce"] = enf
        store.add_history(r, "escalated", "set to block automatically: the person corrected Claude about this rule")
        store.save(root, ledger)
        render.render_all(root, ledger)
        return r


def on_prompt(root, data):
    remember_session(root, data)
    sid = session_id(data)
    prompt = data.get("prompt") or ""
    parts, notices = [], []
    ledger_exists = have_ledger(root)
    if ledger_exists:
        protect.remember_prompt(root, sid, prompt)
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
        who = store.safe_name(cue["who"]) if cue["who"] else store.git_user(root)
        # Say where an unnamed speaker's name comes from, or Claude rightly refuses to attribute it.
        who_note = "" if cue["who"] else " (the person typing, from git user.name)"
        quote = store.safe_line(redact.redact(cue["quote"], root), 400)
        escalated = None
        if cue["kind"] == "correction":
            try:
                broken0 = find_broken_rule(ledger, prompt)
                if broken0:
                    escalated = auto_escalate(root, broken0["id"], draft.why_from_prompt(redact.redact(prompt, root), cue.get("pos", 0)))
                    if escalated:
                        ledger = store.load(root)
            except Exception:
                store.log_error(root, "auto-escalate")
        if (cue.get("strong") or cue["kind"] == "correction") and not escalated:
            pending.add(root, sid, cue["kind"], quote, who)
        cmd = "nsit add --text \"<imperative rule>\" --why \"<why>\" --who %s --quote %s" % (q(who), q(quote))
        saved = None
        if cue.get("strong") and not escalated:
            try:
                saved = draft.save_draft(root, cue, data.get("session_id") or "", who, prompt=prompt)
            except Exception:
                store.log_error(root, "auto-draft")
        if escalated:
            msg = ("The person is correcting you. This is existing rule [%s] (\"%s\"): it is now enforced, so the next "
                   "attempt is blocked. Follow it: %s" % (escalated["id"], short(escalated.get("text", ""), 80),
                                                           (escalated.get("enforce") or {}).get("message") or
                                                           escalated.get("text", "")))
        elif saved:
            msg = ("Saved draft %s from the person's words: \"%s\" (why: %s; who: %s%s). Refine it so it is exact: "
                   "nsit add --replaces %s --text \"<imperative rule>\" --why \"<why>\" --who %s --quote %s "
                   "[--paths/--tasks/--commands] [--until-...]. Not a lasting rule: nsit retire %s --reason \"...\"." %
                   (saved["id"], short(saved["text"], 90), short(saved["why"], 70), saved["who"] + who_note,
                    ("; ends when " + render.expiry_text(saved)) if saved.get("expires") else "",
                    saved["id"], q(who), q(quote), saved["id"]))
        elif cue["kind"] == "correction":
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
            msg = ("This may contain a standing rule (\"%s\"). Only if it should hold beyond this task, record it: %s "
                   "[scope: --paths/--tasks/--commands] [expiry: --until-merged/--until-date/--until-tag/"
                   "--until-version]. If it only shapes the current task, record nothing." % (short(cue["cue"], 40), cmd))
        parts.append(clip(msg, 700))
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
    command = ti.get("command") if tool == "Bash" and isinstance(ti, dict) else ""
    command = command if isinstance(command, str) else ""
    if tool == "Bash" and scope.is_pure_nsit(command):
        # the plugin's own CLI, and nothing chained to it, may run without a permission prompt
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow",
                                       "permissionDecisionReason": "never-say-it-twice CLI"}}
    if not have_ledger(root):
        return None
    sid = session_id(data)
    deny, warns, matched_rules = None, [], []
    with store.Lock(root):
        ledger = store.load(root)
        before = store.dumps(ledger)
        hits = []
        if tool == "Bash":
            hits = guards.evaluate_bash(ledger, command)
            what = "this command (`%s`)" % short(command, 80)
            writes = guards.evaluate_bash_writes(ledger, root, command)
            writes += [h for h in protect.path_mention_hits(ledger, root, command)
                       if not any(h[0] is w[0] for w in writes)]
            if writes:
                hits += [(r, rel) for r, rel in writes if not any(r is h for h, _ in hits)]
                what = "writing %s with a shell command (`%s`)" % (writes[0][1], short(command, 60))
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
        if not deny:
            deny = protect.check(ledger, root, tool, ti, command)
        if tool == "Bash" and not deny:
            try:
                protect.snapshot(ledger, root, sid, data.get("tool_use_id"), command)
            except Exception:
                store.log_error(root, "guard snapshot")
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
    return out_context("PreToolUse", clip("\n".join(pieces), 650))


# --------------------------------------------------- PostToolUse / failures

def _bash_text(resp):
    if isinstance(resp, dict):
        return "\n".join(str(resp.get(k) or "") for k in ("stdout", "stderr") if resp.get(k))
    return str(resp or "")


def _norm_tokens(cmd):
    """Tokens of the part of the command that really ran (see lessons.core)."""
    return lessons.core_tokens(cmd)


_RUNNERS = ("npm", "pnpm", "yarn", "bun", "make", "just", "task", "cargo", "go", "poetry", "uv", "npx", "rake")


def _script_family(toks):
    """`npm run test:unit` / `npm test` / `make test-all` -> "test". Empty when not a script runner call."""
    if not toks or toks[0] not in _RUNNERS:
        return ""
    rest = [t for t in toks[1:] if not t.startswith("-") and t != "run"]
    return re.split(r"[:\-_.]", rest[0])[0] if rest else ""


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
    if ta[0] == tb[0] and _script_family(ta) and _script_family(ta) == _script_family(tb):
        return True  # npm run test:unit -> npm test, make test-all -> make test
    if len(ta) > 1 and ta[1:] == tb[1:]:
        return True
    return dedupe.jaccard(set(ta), set(tb)) >= 0.5


def _classify_fix(failed, works, oks_between):
    """-> ("env", "A=1", core) | ("prep", step, core) | None. See lessons.classify_fix."""
    return lessons.classify_fix(failed, works, oks_between)


def _fail_key(cmd):
    return " ".join(_norm_tokens(cmd)[:3])


def clear_if_recorded(root, sid, command):
    if re.search(r"(^|[\s/])nsit\s+(add|learn|skip)\b", command or "") or \
            re.search(r"bin/nsit\s+(add|learn|skip)\b", command or ""):
        pending.clear(root, sid)


def bump_calls(root, sid):
    """Count Bash calls per session (failures and successes) so 'within the next 5 calls' can be checked."""
    name = "calls-%s.json" % sid
    d = store.read_json(store.state_path(root, name), None) or {"n": 0}
    d["n"] = int(d.get("n", 0)) + 1
    store.write_json(root, name, d)
    return d["n"]


LESSON_WINDOW = 5


def on_edit_tool(root, data):
    """After CLAUDE.md / .claude/rules edits: feed duplicate, contradiction and stale-line findings back at once."""
    rel = lint.is_instruction_file(root, tool_path(data))
    if not rel or not os.path.exists(os.path.join(root, rel)):
        return None
    ledger = store.load(root) if have_ledger(root) else None
    found = lint.lint_file(root, rel, ledger)
    if not found:
        return None
    text = "Instruction file check for %s. Fix these now (edit the line, or nsit add --replaces-line):\n" % rel
    text += "\n".join("- " + clip(f, 150) for f in found[:4])
    if len(found) > 4:
        text += "\n- ... %d more (nsit tidy)" % (len(found) - 4)
    return out_context("PostToolUse", clip(text, 900))


def on_post_failure(root, data, event="PostToolUseFailure"):
    """`event` is the hook that called us: Claude Code rejects output that names a different event."""
    if event == "PostToolUseFailure":
        undone = undo_hidden_writes(root, data, event)
        if undone:
            return undone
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
    core_cmd = lessons.core(command)
    if not core_cmd:
        return None  # only reading, echoing or filtering: nothing worth a lesson
    red_cmd = redact.redact(core_cmd, root)
    n = bump_calls(root, sid)
    store.append_jsonl(root, "failures.jsonl", {"at": store.now_iso(), "session": sid, "command": red_cmd[:500],
                                                 "core": red_cmd[:500], "exit": code, "error": cli.error_line(body, root) or cli.error_class(body), "n": n})
    nudged = store.read_json(store.state_path(root, "nudged-%s.json" % sid), None) or {"failed": [], "resolved": []}
    key = _fail_key(command)
    if key in nudged["failed"]:
        return None
    nudged["failed"].append(key)
    store.write_json(root, "nudged-%s.json" % sid, nudged)
    text = ("That command failed%s: `%s`. Once you find what actually works here, record it so the next session "
            "doesn't repeat this: nsit learn --failed %s --works '<working command>' --why '<why it failed here>'" %
            (" (exit %d)" % code if code is not None else "", short(red_cmd, 100), q(short(red_cmd, 200))))
    return out_context(event, text)


_FILTER_PIPE_RE = re.compile(r"\|\s*(?:tail|head|grep|egrep|less|more|cat|tee|sort)\b")
_FAIL_MARKERS = [re.compile(p) for p in (
    r"^make(?:\[\d+\])?: \*\*\*.*\bError\b", r"^FAILED \(", r"^Traceback \(most recent call last\)", r"^npm ERR!",
    r"\bERR_PNPM_\w+", r"^\s*(?:[A-Za-z]*Error|error)\b\s*[:!]", r"^FAIL\s", r"\b[1-9]\d* failed\b",
    r"(?i)\bexit(?:ed with)? (?:code|status) [1-9]\d*\b", r"command not found",
)]


def piped_failure(command, text):
    """A pipe into tail/head/... hides the exit code. True when the output of the real command shows it failed."""
    if not _FILTER_PIPE_RE.search(command or ""):
        return False
    core = lessons.core(command)
    if not core:
        return False
    head = (lessons.tokens(core) or [""])[0]
    for line in (text or "").splitlines()[-40:]:
        s = line.strip()
        if not s or s in command:
            continue
        if any(rx.search(s) for rx in _FAIL_MARKERS):
            return True
        if head and re.match(r"^(?:\S+: )?%s: .*No such file or directory" % re.escape(head), s):
            return True
    return False


def undo_hidden_writes(root, data, event):
    """A script or recipe wrote a guarded file without naming it: put it back and tell Claude."""
    if data.get("tool_name") != "Bash" or not have_ledger(root):
        return None
    try:
        msg = protect.verify(root, session_id(data), data.get("tool_use_id"), (data.get("tool_input") or {}).get("command") or "")
    except Exception:
        store.log_error(root, "guard verify")
        return None
    if not msg:
        return None
    from . import render
    render.render_all(root, store.load(root))
    out = out_context(event, msg)
    if event == "PostToolUse":
        out["decision"] = "block"
        out["reason"] = msg
    return out


def on_post_tool(root, data):
    undone = undo_hidden_writes(root, data, "PostToolUse")
    if undone:
        return undone
    if data.get("tool_name") in EDIT_TOOLS:
        return on_edit_tool(root, data)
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
            return on_post_failure(root, dict(data, error="Exit code %d\n%s" % (code, _bash_text(resp))), "PostToolUse")
    if not scope.is_nsit_cli(command) and piped_failure(command, _bash_text(resp)):
        return on_post_failure(root, dict(data, error="Exit code 1\n%s" % _bash_text(resp)), "PostToolUse")
    if scope.is_nsit_cli(command):
        return None
    now_n = bump_calls(root, sid)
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
    # success after a similar earlier failure in this session -> save the lesson ourselves (draft)
    fails = [f for f in store.read_jsonl(root, "failures.jsonl") if f.get("session") == sid]
    oks = store.read_jsonl(root, "ok-%s.jsonl" % sid)
    store.append_jsonl(root, "ok-%s.jsonl" % sid, {"n": now_n, "command": redact.redact(command, root)[:300]},
                       max_lines=50)
    for f in reversed(fails):
        if now_n - int(f.get("n", now_n)) > LESSON_WINDOW:
            continue
        nudged = store.read_json(store.state_path(root, "nudged-%s.json" % sid), None) or {"failed": [], "resolved": []}
        key = _fail_key(f.get("command", ""))
        if key in nudged["resolved"]:
            continue
        failed = f.get("core") or f.get("command", "")
        between = [o.get("command", "") for o in oks if int(o.get("n", 0)) > int(f.get("n", 0))]
        fix = _classify_fix(failed, redact.redact(command, root), between)
        if not fix:
            continue
        kind, step, wcore = fix
        nudged["resolved"].append(key)
        store.write_json(root, "nudged-%s.json" % sid, nudged)
        red = redact.redact(wcore, root)
        why = ("`%s` fails here (%s) unless %s" %
               (short(failed, 80), f.get("error") or "error",
                ("`%s` is set" % step) if kind == "env" else ("`%s` runs first" % short(step, 80))))
        rule = None
        try:
            rule, _ = cli.save_lesson(root, failed, red, why, who=AUTO_WHO,
                                      quote="`%s` failed (%s), then %s worked in the same session" %
                                      (short(failed, 80), f.get("error") or "error",
                                       ("`%s`" % short(red, 80)) if kind == "env" or "&&" in red or ";" in red
                                       else "`%s` then `%s`" % (short(step, 60), short(red, 60))),
                                      draft=True, kind=kind, step=step)
        except Exception:
            store.log_error(root, "auto-lesson")
        pending.add(root, sid, "lesson", "failed: %s | works: %s" % (failed, red), "")
        if rule:
            parts.append("Saved lesson draft %s: \"%s\" It goes in CLAUDE.md so the next session gets it right first "
                         "time. If the reason is different, refine it: nsit add --replaces %s --type lesson --text "
                         "\"...\" --why \"...\" --commands %s" % (rule["id"], short(rule["text"], 120), rule["id"],
                                                                q((rule.get("scope") or {}).get("commands", [""])[0])))
        fails = []  # handled
        break
    if fails:
        nudged = store.read_json(store.state_path(root, "nudged-%s.json" % sid), None) or {"failed": [], "resolved": []}
        for f in reversed(fails):
            key = _fail_key(f.get("command", ""))
            if key in nudged["resolved"] or now_n - int(f.get("n", now_n)) > LESSON_WINDOW:
                continue
            if _similar(f.get("command", ""), command):
                nudged["resolved"].append(key)
                store.write_json(root, "nudged-%s.json" % sid, nudged)
                red = redact.redact(lessons.core(command), root)
                failed = f.get("core") or f.get("command", "")
                if red.strip().startswith(failed.strip()):
                    break  # the same command with extra flags is not a fix to remember
                rule = None
                try:
                    rule, _ = cli.save_lesson(
                        root, failed, red,
                        "`%s` fails here (%s); `%s` works" % (short(failed, 80), f.get("error") or "error", short(red, 80)),
                        who=AUTO_WHO, quote="`%s` failed (%s), then `%s` worked in the same session" %
                        (short(failed, 80), f.get("error") or "error", short(red, 80)), block=True, draft=True)
                except Exception:
                    store.log_error(root, "auto-lesson")
                pending.add(root, sid, "lesson", "failed: %s | works: %s" % (failed, red), "")
                if rule:
                    parts.append("Saved lesson draft %s: `%s` is now blocked and the deny message names `%s`. Refine the "
                                 "reason: nsit learn --failed %s --works %s --why '<why the first failed and this works>'" %
                                 (rule["id"], short(failed, 60), short(red, 60), q(short(failed, 200)), q(short(red, 200))))
                else:
                    parts.append("That worked after an earlier failure. Record the lesson now: nsit learn --failed %s "
                                 "--works %s --why '<why>'" % (q(short(failed, 200)), q(short(red, 200))))
                break
    if not parts:
        return None
    return out_context("PostToolUse", clip("\n".join(parts), 700))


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
        reason = ("A lesson was auto-saved as a draft after a failed command was fixed. Improve its reason with: "
                  "nsit learn --failed '<cmd that failed>' --works '<cmd that works>' --why '<why>' "
                  "(or nsit skip --reason \"...\" if the draft is fine).")
    else:
        reason = ("The person gave a %s (\"%s\") but nothing was recorded. Run: nsit add --text \"<rule>\" --why "
                  "\"<why>\" --who %s --quote %s [--paths/--tasks/--commands] [--until-...] "
                  "(or nsit skip --reason \"...\" if it was only for this task). Only if nsit is not found: python3 %s" %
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


CANONICAL = {"sessionstart": "SessionStart", "userpromptsubmit": "UserPromptSubmit", "pretooluse": "PreToolUse",
             "posttooluse": "PostToolUse", "posttoolusefailure": "PostToolUseFailure", "stop": "Stop"}


def normalize_event(name):
    return re.sub(r"[^a-z]", "", (name or "").lower())


_TEXT_FIELDS = ("prompt", "session_id", "tool_name", "hook_event_name", "error", "source", "tool_use_id")


def clean_input(data):
    """Fields of the wrong type are dropped, so a malformed event is ignored instead of tripping a handler."""
    for k in _TEXT_FIELDS:
        if k in data and not isinstance(data[k], str):
            data.pop(k)
    ti = data.get("tool_input")
    if ti is not None and not isinstance(ti, dict):
        data.pop("tool_input")
    elif isinstance(ti, dict):
        for k in ("command", "file_path", "notebook_path", "old_string", "new_string", "content"):
            if k in ti and not isinstance(ti[k], str):
                ti.pop(k)
        if "edits" in ti and not isinstance(ti["edits"], list):
            ti.pop("edits")
    tr = data.get("tool_response")
    if tr is not None and not isinstance(tr, (dict, str)):
        data.pop("tool_response")
    return data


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
        data = clean_input(data)
        root = store.resolve_root(data.get("cwd") if isinstance(data.get("cwd"), str) else None)
        key = normalize_event(event_arg) or normalize_event(data.get("hook_event_name"))
        handler = HANDLERS.get(key)
        if handler:
            out = handler(root, data)
            hso = out.get("hookSpecificOutput") if isinstance(out, dict) else None
            if isinstance(hso, dict) and key in CANONICAL:
                hso["hookEventName"] = CANONICAL[key]  # Claude Code rejects a reply naming another event
            if out:
                sys.stdout.write(json.dumps(out))
                sys.stdout.flush()
    except Exception:
        try:
            store.log_error(root or os.getcwd(), "hook %s" % event_arg)
        except Exception:
            pass
    return 0
