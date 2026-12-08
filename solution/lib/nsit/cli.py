"""nsit command line: add, learn, list, show, retire, escalate, check, tidy, render, skip, hook."""
import argparse
import json
import os
import re
import sys

from . import dedupe, lessons, expiry, guards, pending, redact, render, scope, store, protect

RULE_TYPES = ("decision", "lesson", "guard", "preference")


class CliError(Exception):
    def __init__(self, msg, code=1):
        Exception.__init__(self, msg)
        self.code = code


def split_csv(values):
    """Split comma-separated values, ignoring commas inside {braces}."""
    out = []
    for v in values or []:
        depth, cur = 0, []
        for ch in v:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth = max(0, depth - 1)
            if ch == "," and depth == 0:
                out.append("".join(cur).strip())
                cur = []
            else:
                cur.append(ch)
        out.append("".join(cur).strip())
    return [x for x in out if x]


def clean_paths(paths):
    out = []
    for p in paths:
        p = p.strip()
        while p.startswith("./"):
            p = p[2:]
        if p and p not in out:
            out.append(p)
    return out


def cli_path():
    return os.path.realpath(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "bin", "nsit"))


def current_session(root):
    d = store.read_json(store.state_path(root, "session.json"), None) or {}
    return d.get("session_id", "")


def _expiry_from_args(args):
    opts = []
    if args.until_merged:
        opts.append(("branch-merged", args.until_merged))
    if args.until_tag:
        opts.append(("tag", args.until_tag))
    if args.until_version:
        opts.append(("version", args.until_version))
    if args.until_date:
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", args.until_date):
            raise CliError("--until-date must look like YYYY-MM-DD, got %r" % args.until_date, 2)
        opts.append(("date", args.until_date))
    if args.until_file:
        opts.append(("file-exists", args.until_file))
    if args.while_file:
        opts.append(("file-missing", args.while_file))
    if args.manual_expiry:
        opts.append(("manual", args.manual_expiry))
    if len(opts) > 1:
        raise CliError("give only one expiry condition (--until-merged/--until-tag/--until-version/--until-date/"
                       "--until-file/--while-file); got %d" % len(opts), 2)
    if not opts:
        return None
    kind, value = opts[0]
    if kind == "version" and not expiry._ver_tuple(value):
        raise CliError("--until-version needs a number like 2.0.0, got %r" % value, 2)
    return {"kind": kind, "value": value, "note": args.expiry_note or ""}


def _enforce_from_args(args):
    if not (args.forbid_cmd or args.forbid_path):
        if args.block:
            raise CliError("--block needs --forbid-cmd or --forbid-path (what should be blocked?)", 2)
        return None
    if args.forbid_cmd:
        try:
            re.compile(args.forbid_cmd)
        except re.error as e:
            raise CliError("--forbid-cmd is not a valid regex: %s" % e, 2)
    return {"forbid_command": args.forbid_cmd or "", "forbid_path": args.forbid_path or "",
            "mode": "block" if args.block else "warn", "message": args.message or ""}


def _supersede(old, new, reason):
    old["status"] = "superseded"
    old["superseded_by"] = new["id"]
    old["status_reason"] = "replaced by %s (%s)" % (new["id"], reason)
    store.add_history(old, "superseded", "replaced by %s: %s" % (new["id"], reason))
    store.add_history(new, "supersedes", "%s (%s)" % (old["id"], reason))


def insert_rule(root, ledger, rule, allow_supersede=True, replaces=None, out=print):
    """Common tail for add/learn: dedupe, supersede, save, render. Returns report lines."""
    report = []
    for k in ("text", "why"):
        if rule.get(k):
            rule[k] = store.safe_line(rule[k], 400)
    if rule.get("who"):
        rule["who"] = store.safe_name(rule["who"]) or "the user"
    sc = rule.get("scope") or {}
    for k in ("paths", "tasks", "commands"):
        if sc.get(k):
            sc[k] = [x for x in sc[k] if x and not re.search(r"[\x00-\x1f]", x)]
    src = rule.get("source") or {}
    if src.get("quote"):
        src["quote"] = store.safe_line(src["quote"], 400)
    if protect.inside_claude():
        for rid in replaces or []:
            old = store.get_rule(ledger, rid)
            if old and old.get("status") == "active" and (old.get("enforce") or {}).get("mode") == "block" \
                    and not rule.get("enforce") and not protect.person_asked(root, old):
                raise CliError("--replaces %s would drop an enforced rule's block, and the person's last message did "
                               "not ask for that. Keep the block (it carries over when the new rule says the same "
                               "thing), or ask them first." % rid, 3)
    overlaps = dedupe.find_overlaps(ledger, rule) if allow_supersede else []
    superseded = set()
    for old, reason, covered in overlaps:
        if old["id"] in (replaces or []):
            reason = "refined with --replaces"
            covered = True
        if covered:
            if not rule.get("enforce") and old.get("enforce") and dedupe.polarity(old.get("text", "")) == \
                    dedupe.polarity(rule.get("text", "")):
                rule["enforce"] = dict(old["enforce"])
                store.add_history(rule, "inherited-enforcement", "kept enforcement from %s" % old["id"])
            rule["violations"] = max(int(rule.get("violations") or 0), int(old.get("violations") or 0)) \
                if rule.get("enforce") else rule.get("violations", 0)
            _supersede(old, rule, reason)
            superseded.add(old["id"])
            report.append("Superseded %s (%s): \"%s\"" % (old["id"], reason, old.get("text", "")))
        else:
            report.append("Related rule %s has a narrower/different scope, so it was kept (%s): \"%s\"" %
                          (old["id"], reason, old.get("text", "")))
    for rid in replaces or []:
        old = store.get_rule(ledger, rid)
        if not old:
            raise CliError("--replaces: no rule with id %s" % rid, 2)
        if old["id"] not in superseded and old.get("status") == "active":
            _supersede(old, rule, "explicit --replaces")
            report.append("Superseded %s (explicit): \"%s\"" % (old["id"], old.get("text", "")))
    for old in ledger["rules"]:
        if old.get("superseded_by") == rule["id"] and old.get("rewrote") and not rule.get("rewrote"):
            taken = take_over_lines(root, rule, old)
            if taken:
                rule["rewrote"] = taken
                report.append("Rewrote %s in place with the refined rule (it keeps the person's line)." % ", ".join(taken))
            else:
                rule["rewrote"] = list(old["rewrote"])
    ledger["rules"].append(rule)
    return report


def take_over_lines(root, rule, old):
    """The new rule replaces one that lives in a CLAUDE.md line: rewrite that same line with the refined text."""
    done = []
    for loc in old.get("rewrote") or []:
        rel, _, no = loc.rpartition(":")
        try:
            no = int(no)
        except ValueError:
            continue
        lines = expiry.read_lines_outside_block(os.path.join(root, rel))
        otoks = dedupe.tokset(old.get("text", ""))
        best = None
        for n, l in lines:
            if n == no and dedupe.soft_jaccard(dedupe.tokset(dedupe.line_body(l)), otoks) >= 0.5:
                best = (n, l)
                break
        if not best:
            for n, l in lines:
                if dedupe.soft_jaccard(dedupe.tokset(dedupe.line_body(l)), otoks) >= 0.8:
                    best = (n, l)
                    break
        if not best:
            continue
        why = rule.get("why", "") if "no reason given" not in rule.get("why", "") else ""
        new = dedupe.rewrite_line(root, rel, best[0], best[1], rule["text"], why, rule.get("who", ""), rule.get("when", ""))
        if new:
            done.append("%s:%d" % (rel, best[0]))
            store.add_history(rule, "rewrote-line", "%s:%d took over from %s" % (rel, best[0], old["id"]))
    return done


def rewrite_lines_for(root, rule, text, why, who, hits):
    """Rewrite instruction lines this rule clearly replaces, in place. Returns [(file, line, old, new)]."""
    done = []
    for h in hits:
        if not dedupe.confident_replacement(text, h["text"]):
            continue
        new = dedupe.rewrite_line(root, h["file"], h["line"], h["text"], text, why, who, rule["when"])
        if new is None:
            continue
        done.append((h["file"], h["line"], h["text"], new))
        store.add_history(rule, "rewrote-line", "%s:%d: %s" % (h["file"], h["line"], redact.redact(h["text"], root)))
    if done:
        rule["rewrote"] = ["%s:%d" % (d[0], d[1]) for d in done]
    return done


def path_guard(root, text, quote=""):
    """'Do not hand-edit app/generated' -> a block-mode forbid_path guard, so Claude need not remember --forbid-path."""
    glob = guards.path_prohibition(text, root) or guards.path_prohibition(quote, root)
    if not glob:
        glob = guards.path_freeze(text, root) or guards.path_freeze(quote, root)
        if glob:
            return {"forbid_command": "", "forbid_path": glob, "mode": "block",
                    "message": "Hands off `%s` for now: %s" % (glob, text)}
        return None
    alt = guards._alternative_in(text, "")
    msg = ("Do not edit `%s` by hand. Use `%s` instead." % (glob, alt)) if alt else \
        ("Do not edit `%s`: %s" % (glob, text))
    return {"forbid_command": "", "forbid_path": glob, "mode": "block", "message": msg}


def cmd_add(args, root):
    if getattr(args, "replaces_line", None) and \
            dedupe.find_line(root, args.replaces_line, args.in_file or "CLAUDE.md") is None:
        raise CliError("--replaces-line: no line like \"%s\" in %s (outside the managed block). Nothing was saved. "
                       "Copy the line as it is in the file, or leave out --replaces-line."
                       % (args.replaces_line.strip()[:120], args.in_file or "CLAUDE.md"), 2)
    text = (args.text or "").strip()
    why = (args.why or "").strip()
    if not text:
        raise CliError("nsit add: --text is required (one imperative line).", 2)
    if not why:
        raise CliError("nsit add: refusing to record a rule without --why. Ask yourself why the person said it "
                       "(or ask them) and pass --why \"<reason>\"; a rule with no reason goes stale and gets ignored.", 2)
    if redact.is_mostly_secret(text, root):
        raise CliError("nsit add: refusing to record this rule because the text is mostly a secret (key, token or "
                       "password). Never store secrets; describe the rule without the value, e.g. "
                       "\"Read the API key from the environment, never hard-code it\".", 3)
    notes = []
    for label, val in (("text", text), ("why", why), ("quote", args.quote or "")):
        if val and redact.redact(val, root) != val:
            notes.append(label)
    text, why = redact.redact(text, root), redact.redact(why, root)
    text, why = dedupe.strip_relative_time(text), dedupe.strip_relative_time(why) or why
    quote = redact.redact((args.quote or "").strip(), root)[:300]
    who = redact.redact((args.who or "").strip(), root) or store.git_user(root)
    if args.type not in RULE_TYPES:
        raise CliError("--type must be one of %s" % ", ".join(RULE_TYPES), 2)
    paths = clean_paths(split_csv(args.paths))
    tasks = split_csv(args.tasks)
    commands = [c for c in (args.commands or []) if c.strip()]
    for c in commands:
        try:
            re.compile(c)
        except re.error as e:
            raise CliError("--commands %r is not a valid regex: %s" % (c, e), 2)
    exp = _expiry_from_args(args)
    enf = _enforce_from_args(args)
    if not enf:
        enf = path_guard(root, text, quote)
    kind = args.source or ("prompt" if quote else "manual")
    with store.Lock(root):
        ledger = store.load(root)
        rule = {
            "id": store.new_id(ledger, text),
            "type": args.type,
            "text": text,
            "why": why,
            "who": who,
            "when": store.now_iso(),
            "source": {"kind": kind, "quote": quote, "session": current_session(root)},
            "scope": {"paths": paths, "tasks": tasks, "commands": commands},
            "expires": exp,
            "anchors": clean_paths(split_csv(args.anchors)),
            "enforce": enf,
            "violations": 0,
            "status": "active",
            "status_reason": "",
            "superseded_by": None,
            "history": [],
        }
        if paths and expiry.walk_files(root)[0] and any(
                scope.glob_match(g, f) for g in paths for f in expiry.walk_files(root)[0]):
            rule["paths_seen"] = True
        store.add_history(rule, "created", "recorded by %s" % who)
        if exp and exp.get("kind") == "branch-merged":
            expiry.snapshot_branch(root, exp)
        report = insert_rule(root, ledger, rule, allow_supersede=not args.new,
                             replaces=(args.replaces or []))
        # CLAUDE.md / rules lines outside the managed block that overlap
        hits = [h for h in dedupe.scan_lines(root, text, forbid_cmd=(enf or {}).get("forbid_command"))
                if "%s:%d" % (h["file"], h["line"]) not in (rule.get("rewrote") or [])]
        removed = None
        if args.replaces_line:
            target = args.in_file or "CLAUDE.md"
            line = args.replaces_line.strip()
            gone = dedupe.remove_exact_line(root, line, target)
            if gone is not None:
                removed = line = gone.strip()
                store.add_history(rule, "replaced-line", "removed from %s: %s" % (target, redact.redact(line, root)))
                hits = [h for h in hits if not (h["file"] == target and h["text"] == line)]
            else:
                report.append("WARNING: --replaces-line text was not found as an exact line in %s (outside the "
                              "managed block); nothing was removed." % target)
        rewritten = [] if args.no_rewrite else rewrite_lines_for(root, rule, text, why, who, hits)
        hits = [h for h in hits if not any(h["file"] == w[0] and h["line"] == w[1] for w in rewritten)]
        store.save(root, ledger)
        render.render_all(root, ledger)
    pending.clear(root)
    print("Recorded %s [%s]: \"%s\"" % (rule["id"], scope.describe_scope(rule), text))
    print("  why: %s | who: %s | quote: %s" % (why, who, ('"%s"' % quote) if quote else "(none, add --quote with their words)"))
    if exp:
        print("  ends when: %s" % render.expiry_text(rule))
    if enf:
        print("  enforcement: %s (%s)" % (enf["mode"], enf.get("forbid_command") or enf.get("forbid_path")))
    if notes:
        print("  note: secret-looking material in %s was redacted before saving." % ", ".join(notes))
    for r in report:
        print("  " + r)
    for rel, no, old, new in rewritten:
        print("  Rewrote %s:%d in place. Was: \"%s\" Now: \"%s\"" % (rel, no, _trim(old), _trim(new)))
    if removed:
        print("  Removed the old line from %s: %s" % (args.in_file or "CLAUDE.md", removed))
    for h in hits:
        print("  CHECK %s:%d \"%s\" %s. Update or delete it: re-run with --replaces-line \"%s\" "
              "(add --in <file> for files other than CLAUDE.md)." % (h["file"], h["line"], _trim(h["text"]), h["reason"], h["text"]))
    return 0


def _trim(t, n=100):
    t = " ".join(t.split())
    return t if len(t) <= n else t[:n - 3] + "..."


_ERR_LINE_RE = re.compile(r"\b\w*(?:Error|Exception)\b|\bFAILED\b|\berror:")


def error_line(text, root=None):
    """The last line of the output that looks like an error, redacted, max 120 chars. '' when none."""
    for line in reversed([l.strip() for l in (text or "").splitlines()[-40:]]):
        if line and _ERR_LINE_RE.search(line) and not line.startswith(("make: ***", "Traceback")):
            return _trim(redact.redact(line, root), 120)
    return ""


def error_class(text):
    """Short label for a failure (never raw output, which could hold secrets)."""
    t = (text or "").lower()
    for pat, label in (("command not found", "command not found"), ("not found", "not found"),
                       ("no such file", "no such file"), ("permission denied", "permission denied"),
                       ("cannot find module", "missing module"), ("modulenotfounderror", "missing python module"),
                       ("no module named", "missing python module"), ("importerror", "import error"),
                       ("syntaxerror", "syntax error"), ("timed out", "timed out"), ("econnrefused", "connection refused"),
                       ("connection refused", "connection refused"), ("unauthorized", "unauthorized"),
                       ("401", "unauthorized"), ("403", "forbidden"), ("404", "not found"), ("out of memory", "out of memory"),
                       ("conflict", "conflict"), ("lockfile", "lockfile mismatch"), ("version", "version mismatch"),
                       ("test", "tests failed"), ("error", "error")):
        if pat in t:
            return label
    return "failed"


def save_lesson(root, failed, works, why, who=None, quote="", paths=None, tasks=None, commands=None,
                block=True, warn=False, draft=False, allow_supersede=True, kind="replace", step=""):
    """Create a lesson rule for a failed command and the command that works. Returns (rule, report lines).

    kind "replace": the failed command is wrong; block it and name the one that works.
    kind "prep":    the failed command is right but needs `step` run first. Never blocked (it works after the step).
    kind "env":     the failed command is right but needs the settings in `step`. The bare command is blocked
                    with the working form named; any command that carries those settings (prefix, export, env)
                    passes, see guards._is_the_fix."""
    failed_r, works_r = redact.redact(failed.strip(), root), redact.redact(works.strip(), root)
    step_r = redact.redact((step or "").strip(), root)
    if kind == "prep" or (kind == "env" and not step_r):
        block = warn = False
    toks = failed_r.split()
    head = re.escape(toks[0]) if toks else ""
    if len(toks) > 2 and re.match(r"^-[A-Za-z]$", toks[1]) and re.match(r"^[A-Za-z][\w.\-]*$", toks[2]):
        # `python3 -m unittest ...`, `node -e`, `bash -c`: the flag and its word say what really runs
        regex = "^%s\\s+%s\\s+%s\\b" % (head, re.escape(toks[1]), re.escape(toks[2]))
    elif len(toks) > 1 and re.match(r"^[a-z][a-z0-9_\-]*$", toks[1]):
        regex = "^%s\\s+%s\\b" % (head, re.escape(toks[1]))
    else:
        regex = "^%s\\b" % head
    cmds = [c for c in (commands or []) if c.strip()] or [regex]
    if kind == "prep" and step_r:
        text = "Run `%s` before `%s`." % (_trim(step_r, 90), _trim(failed_r, 90))
    elif kind == "env" and step_r:
        text = "Set `%s` when running `%s`, e.g. `%s`." % (_trim(step_r, 60), _trim(failed_r, 60), _trim(works_r, 90))
    else:
        text = "Do not run `%s`; run `%s` instead." % (_trim(failed_r, 90), _trim(works_r, 90))
    enf = None
    if block or warn:
        rx = guards.exact_regex(failed_r)
        # Safety net: never forbid something the working command also matches.
        # (env lessons skip it: guards._is_the_fix lets any command carrying the settings through.)
        if kind == "env" or (not any(re.search(rx, sg) for sg in scope.command_segments(works_r)) and
                             not any(re.search(rx, sg) for sg in lessons.segments(works_r))):
            enf = {"forbid_command": rx, "forbid_path": "", "works": works_r,
                   "mode": "block" if block and not warn else "warn", "message": "Use `%s` instead." % works_r}
    who = redact.redact((who or "").strip(), root) or "Claude"
    with store.Lock(root):
        ledger = store.load(root)
        rule = {
            "id": store.new_id(ledger, text), "type": "lesson", "text": text, "why": redact.redact(why, root),
            "who": who, "when": store.now_iso(),
            "source": {"kind": "failure", "quote": redact.redact(quote, root)[:300], "session": current_session(root)},
            "scope": {"paths": clean_paths(paths or []), "tasks": list(tasks or []), "commands": cmds},
            "expires": None, "anchors": [], "enforce": enf, "violations": 0, "status": "active",
            "status_reason": "", "superseded_by": None, "history": [],
        }
        if draft:
            rule["draft"] = True
        store.add_history(rule, "created", "%s from a failed command, recorded by %s" %
                          ("auto-saved draft" if draft else "learned", who))
        report = insert_rule(root, ledger, rule, allow_supersede=allow_supersede)
        if kind in ("env", "prep") and not rule.get("rewrote"):
            done = rewrite_lines_for_lesson(root, rule, failed_r, works_r, redact.redact(why, root), who)
            report += ["Rewrote %s:%d in place to the working command." % (d[0], d[1]) for d in done]
        store.save(root, ledger)
        render.render_all(root, ledger)
    return rule, report


def rewrite_lines_for_lesson(root, rule, failed, works, why, who):
    """An env/prep lesson fixes how a command must be run: update the CLAUDE.md line that names that command."""
    from . import lessons as _l
    core = _l.core(failed) or failed.strip()
    if not core or works.strip() == core:
        return []
    done = []
    for rel in expiry.claude_md_files(root):
        for no, line in expiry.read_lines_outside_block(os.path.join(root, rel)):
            if works in line or core not in line:
                continue
            new_line = None
            tick = "`" + core + "`"
            if tick in line:
                new_line = line.replace(tick, "`" + works + "`", 1)
            else:
                m = re.search(r"(?<![\w`/.-])" + re.escape(core) + r"(?![\w`/.-])", line)
                if m:
                    new_line = line[:m.start()] + "`" + works + "`" + line[m.end():]
            if not new_line:
                continue
            meta = "; ".join(x for x in (("why: " + why.strip().rstrip(".")[:110]) if why.strip() else "",
                                          ", ".join(x for x in (who, (rule.get("when") or "")[:10]) if x)) if x)
            new_line = new_line.rstrip() + ((" (" + meta + ")") if meta else "")
            if dedupe.replace_exact_line(root, rel, no, line, new_line):
                done.append((rel, no))
                store.add_history(rule, "rewrote-line", "%s:%d: %s" % (rel, no, redact.redact(line.strip(), root)))
    if done:
        rule["rewrote"] = ["%s:%d" % d for d in done]
    return done


_PLACEHOLDER_RE = re.compile(r"<[A-Za-z_][\w\- ]*>|\.\.\.|\((?:as|when|in|on|with|without|if|from|for|via)\b[^)]*\)")


def _is_description(cmd):
    """`pg_ctl -D <data> start (as root)` describes a command; it is not one. Keep it as written and never
    turn it into a block, because a literal pattern built from it would match the wrong things or nothing."""
    return bool(_PLACEHOLDER_RE.search(cmd or ""))


def cmd_learn(args, root):
    failed, works, why = (args.failed or "").strip(), (args.works or "").strip(), (args.why or "").strip()
    if not failed or not works:
        raise CliError("nsit learn: --failed and --works are both required.", 2)
    if not why:
        raise CliError("nsit learn: refusing to record a lesson without --why (why does the failed command fail "
                       "here, and why does the other one work?).", 2)
    described = _is_description(failed)
    fix = None if described else lessons.classify_fix(failed, works, [])
    if not described:
        failed = lessons.core(failed) or failed
    failed_r = redact.redact(failed, root)
    quote = redact.redact((args.quote or "").strip(), root)
    if not quote:
        for rec in reversed(store.read_jsonl(root, "failures.jsonl")):
            if rec.get("command") == failed_r or failed_r.startswith(rec.get("command", "\0")):
                quote = "`%s` failed: %s" % (_trim(failed_r, 80), rec.get("error") or "error")
                break
    kind, step = "replace", ""
    if fix:  # same command plus a setting or a step: it is not wrong, so it must never be blocked
        kind, step, works = fix
    rule, report = save_lesson(root, failed, works, why, who=args.who, quote=quote, paths=split_csv(args.paths),
                               tasks=split_csv(args.tasks), commands=args.commands,
                               block=not (args.warn or args.no_block or described), warn=args.warn and not described,
                               allow_supersede=not args.new,
                               kind=kind, step=step)
    pending.clear(root)
    print("Recorded lesson %s [%s]: \"%s\"" % (rule["id"], scope.describe_scope(rule), rule["text"]))
    if rule.get("enforce"):
        print("  enforcement: %s the exact failed command; the deny message names `%s`" %
              (rule["enforce"]["mode"], works))
    for r in report:
        print("  " + r)
    return 0


def _fmt_rule_line(r):
    return "%s [%s/%s] %s | scope: %s | why: %s | %s, %s" % (
        r["id"], r.get("type"), r.get("status"), _trim(r.get("text", ""), 120), scope.describe_scope(r),
        _trim(r.get("why", ""), 80), r.get("who"), (r.get("when") or "")[:10])


def cmd_list(args, root):
    ledger = store.load(root)
    rules = ledger["rules"] if args.all else store.active_rules(ledger)
    if args.path:
        rp = scope.rel_path(root, args.path)
        rules = [r for r in rules if scope.is_global(r) or scope.match_path(r, rp)]
    if args.task:
        rules = [r for r in rules if scope.is_global(r) or scope.match_task(r, args.task)]
    if args.json:
        print(json.dumps(rules, indent=2, sort_keys=True))
        return 0
    if not rules:
        print("No rules.")
    for r in sorted(rules, key=lambda r: (r.get("when") or "", r["id"])):
        print(_fmt_rule_line(r))
    return 0


def _need_rule(ledger, rid):
    r = store.get_rule(ledger, rid)
    if not r:
        raise CliError("no rule with id %s (see `nsit list --all`)" % rid, 2)
    return r


def cmd_show(args, root):
    ledger = store.load(root)
    print(json.dumps(_need_rule(ledger, args.id), indent=2, sort_keys=True))
    return 0


def cmd_retire(args, root):
    if not (args.reason or "").strip():
        raise CliError("nsit retire: --reason is required.", 2)
    with store.Lock(root):
        ledger = store.load(root)
        r = _need_rule(ledger, args.id)
        if r.get("enforce") and r.get("status") == "active" and protect.inside_claude() \
                and not protect.person_asked(root, r):
            raise CliError("nsit retire: %s is an enforced rule, and the person's last message did not ask to lift "
                           "it. Ask them first; once they say so, run this again." % r["id"], 3)
        r["status"] = "retired"
        r["status_reason"] = redact.redact(args.reason, root)
        store.add_history(r, "retired", r["status_reason"])
        store.save(root, ledger)
        render.render_all(root, ledger)
    print("Retired %s: %s" % (args.id, args.reason))
    return 0


def cmd_escalate(args, root):
    with store.Lock(root):
        ledger = store.load(root)
        r = _need_rule(ledger, args.id)
        enf = r.get("enforce")
        if not enf:
            if not (args.forbid_cmd or args.forbid_path):
                raise CliError("rule %s has no forbid pattern yet; pass --forbid-cmd REGEX (or --forbid-path GLOB) "
                               "so there is something to block." % args.id, 2)
            enf = {"forbid_command": "", "forbid_path": "", "mode": "warn", "message": args.message or ""}
        if args.forbid_cmd:
            try:
                re.compile(args.forbid_cmd)
            except re.error as e:
                raise CliError("--forbid-cmd is not a valid regex: %s" % e, 2)
            enf["forbid_command"] = args.forbid_cmd
        if args.forbid_path:
            enf["forbid_path"] = args.forbid_path
        if args.message:
            enf["message"] = args.message
        enf["mode"] = "block"
        r["enforce"] = enf
        r["status"] = "active"
        store.add_history(r, "escalated", "set to block (repeat violation / user correction)")
        store.save(root, ledger)
        render.render_all(root, ledger)
    print("Rule %s now blocks violations (%s)." % (args.id, enf.get("forbid_command") or enf.get("forbid_path")))
    return 0


def run_full_check(root, ledger, quiet_import=False):
    """Import CLAUDE.md guards, run expiry/staleness. Returns (changes, import_notes)."""
    notes = guards.import_claude_md_guards(root, ledger)
    changes = expiry.run_check(root, ledger)
    return changes, notes


def cmd_explain(args, root):
    """Read-only: which rules apply to a path or command, and would the hooks allow, warn or block it."""
    target = (args.target or "").strip()
    if not target:
        raise CliError("nsit explain: give a path or a command, e.g. nsit explain app/generated/x.py", 2)
    is_cmd = args.cmd or (not args.path and (" " in target or not (
        "/" in target or os.path.exists(os.path.join(root, target)) or re.match(r"^[\w.\-]+\.\w{1,5}$", target))))
    ledger = store.load(root)
    if is_cmd:
        hits = guards.evaluate_bash(ledger, target)
        cand = scope.paths_in_command(target, root)
        print("Command: %s" % target)
    else:
        rp = scope.rel_path(root, target)
        hits = guards.evaluate_path(ledger, root, rp)
        cand = [rp]
        print("Path: %s" % rp)
    if hits:
        for r, what in hits:
            enf = r.get("enforce") or {}
            block = enf.get("mode") == "block" or int(r.get("violations") or 0) >= 1
            print("  %s by %s (matched `%s`)" % ("BLOCKED" if block else "WARNED, blocked on the next try",
                                                r["id"], _trim(what, 60)))
            print("    rule: %s" % r.get("text", ""))
            print("    why:  %s" % (r.get("why") or "(none recorded)"))
            print("    from: %s, %s" % (r.get("who"), (r.get("when") or "")[:10]))
            if enf.get("message"):
                print("    do instead: %s" % enf["message"])
    else:
        print("  Allowed: no guard matches.")
    scoped = []
    for r in store.active_rules(ledger):
        if scope.is_global(r) or any(r is h for h, _ in hits):
            continue
        if any(scope.match_path(r, p) for p in cand if p) or (is_cmd and scope.match_command(r, target)):
            scoped.append(r)
    if scoped:
        print("  Scoped rules Claude is shown here:")
        for r in scoped:
            print("    - [%s] %s (why: %s; %s, %s)" % (r["id"], _trim(r.get("text", ""), 100),
                                                     _trim(r.get("why") or "none", 80), r.get("who"),
                                                     (r.get("when") or "")[:10]))
    n_global = len([r for r in store.active_rules(ledger) if scope.is_global(r)])
    print("  Global rules in force everywhere: %d (see CLAUDE.md)" % n_global)
    return 0


def cmd_check(args, root):
    with store.Lock(root):
        ledger = store.load(root)
        changes, notes = run_full_check(root, ledger)
        store.save(root, ledger)
        render.render_all(root, ledger)
    for n in notes:
        print("guard: " + n)
    for c in changes:
        print(expiry.format_change(c))
    refs = expiry.scan_stale_references(root)
    for l in expiry.format_stale_refs(refs):
        print("possibly stale, update or remove this line: " + l)
    if not (notes or changes or refs):
        print("All %d active rules still apply." % len(store.active_rules(ledger)))
    return 0


def cmd_tidy(args, root):
    ledger = store.load(root)
    findings = []
    removable = []  # (file, line_text)
    for rel in expiry.claude_md_files(root):
        lines = expiry.read_lines_outside_block(os.path.join(root, rel))
        seen = {}
        prev = []
        total = len(lines)
        if total > 200:
            findings.append("%s is %d lines long; long files get ignored. Move scoped rules to .claude/rules/ "
                            "or trim." % (rel, total))
        sup_texts = set(" ".join(dedupe.tokens(r.get("text", ""))) for r in ledger["rules"]
                        if r.get("status") in ("superseded", "retired"))
        for no, line in lines:
            if not dedupe._is_content_line(line):
                continue
            key = " ".join(dedupe.tokens(line))
            if key in seen:
                findings.append("%s:%d duplicate of line %d: \"%s\"" % (rel, no, seen[key], _trim(line.strip())))
                removable.append((rel, line.strip()))
            else:
                from . import lint
                ts = dedupe.tokset(line)
                for pno, pline in prev:
                    if dedupe.soft_jaccard(ts, dedupe.tokset(pline)) >= 0.7 and \
                            not lint._differ_by_identifier(line, pline):
                        findings.append("%s:%d nearly duplicates line %d: \"%s\". Merge them." %
                                        (rel, no, pno, _trim(line.strip())))
                        break
                prev.append((no, line))
                seen[key] = no
            if key in sup_texts:
                findings.append("%s:%d was superseded by a newer rule: \"%s\"" % (rel, no, _trim(line.strip())))
                removable.append((rel, line.strip()))
        for r in store.active_rules(ledger):
            if (r.get("source") or {}).get("kind") == "claude-md":
                continue
            for h in dedupe.scan_lines(root, r.get("text", ""), (r.get("enforce") or {}).get("forbid_command")):
                if h["file"] == rel:
                    findings.append("%s:%d \"%s\" %s rule %s" % (rel, h["line"], _trim(h["text"]), h["reason"], r["id"]))
    for it in expiry.scan_stale_references(root):
        findings.append("%s:%d possibly stale, update or remove this line: \"%s\" -> %s" %
                        (it["file"], it["line"], _trim(it["text"]), "; ".join(it["problems"])))
    # de-duplicate findings while preserving order
    seen_f, uniq = set(), []
    for f in findings:
        if f not in seen_f:
            seen_f.add(f)
            uniq.append(f)
    if not uniq:
        print("CLAUDE.md looks tidy.")
    for f in uniq:
        print(f)
    if args.apply:
        from . import docfix
        for m in docfix.apply(root):
            print(m)
    if args.apply and removable:
        done = 0
        for rel, text in removable:
            if dedupe.remove_exact_line(root, text, rel):
                done += 1
        print("Applied: removed %d duplicate/superseded line(s). Other findings above are proposals; fix them "
              "with `nsit add ... --replaces-line`." % done)
    elif removable:
        print("Run `nsit tidy --apply` to remove the exact duplicates / superseded lines listed above.")
    return 0


def cmd_render(args, root):
    with store.Lock(root):
        ledger = store.load(root)
        res = render.render_all(root, ledger)
    print("Rendered: " + ", ".join("%s=%s" % (k, "updated" if v else "unchanged") for k, v in sorted(res.items())))
    return 0


def cmd_skip(args, root):
    reason = (args.reason or "").strip()
    if not reason:
        raise CliError("nsit skip: --reason is required (why is nothing worth recording?).", 2)
    store.append_jsonl(root, "skips.jsonl", {"at": store.now_iso(), "reason": reason})
    pending.clear(root)
    print("Skipped: nothing to record (%s)." % redact.redact(reason, root))
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="nsit", description="never-say-it-twice: project memory for Claude Code")
    sub = p.add_subparsers(dest="cmd")
    a = sub.add_parser("add", help="record a decision / preference / guard")
    a.add_argument("--text")
    a.add_argument("--why")
    a.add_argument("--who")
    a.add_argument("--quote")
    a.add_argument("--type", default="decision")
    a.add_argument("--source", choices=["prompt", "correction", "failure", "claude-md", "manual"])
    a.add_argument("--paths", action="append")
    a.add_argument("--tasks", action="append")
    a.add_argument("--commands", action="append")
    a.add_argument("--until-merged")
    a.add_argument("--until-tag")
    a.add_argument("--until-version")
    a.add_argument("--until-date")
    a.add_argument("--until-file")
    a.add_argument("--while-file")
    a.add_argument("--manual-expiry")
    a.add_argument("--expiry-note")
    a.add_argument("--anchors", action="append")
    a.add_argument("--forbid-cmd")
    a.add_argument("--forbid-path")
    a.add_argument("--block", action="store_true")
    a.add_argument("--message")
    a.add_argument("--replaces", action="append")
    a.add_argument("--replaces-line")
    a.add_argument("--in", dest="in_file")
    a.add_argument("--new", action="store_true", help="do not supersede overlapping rules")
    a.add_argument("--no-rewrite", action="store_true", help="do not rewrite CLAUDE.md lines this rule replaces")
    a.set_defaults(fn=cmd_add)
    l = sub.add_parser("learn", help="record what works after a failure")
    l.add_argument("--failed")
    l.add_argument("--works")
    l.add_argument("--why")
    l.add_argument("--who")
    l.add_argument("--quote")
    l.add_argument("--paths", action="append")
    l.add_argument("--tasks", action="append")
    l.add_argument("--commands", action="append")
    l.add_argument("--block", action="store_true")
    l.add_argument("--warn", action="store_true", help="warn first instead of blocking the failed command")
    l.add_argument("--no-block", action="store_true", help="reminder only, never block")
    l.add_argument("--new", action="store_true")
    l.set_defaults(fn=cmd_learn)
    s = sub.add_parser("list")
    s.add_argument("--all", action="store_true")
    s.add_argument("--path")
    s.add_argument("--task")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_list)
    s = sub.add_parser("show")
    s.add_argument("id")
    s.set_defaults(fn=cmd_show)
    s = sub.add_parser("retire")
    s.add_argument("id")
    s.add_argument("--reason")
    s.set_defaults(fn=cmd_retire)
    s = sub.add_parser("escalate")
    s.add_argument("id")
    s.add_argument("--forbid-cmd")
    s.add_argument("--forbid-path")
    s.add_argument("--message")
    s.set_defaults(fn=cmd_escalate)
    s = sub.add_parser("check")
    s.set_defaults(fn=cmd_check)
    s = sub.add_parser("explain", help="read-only: which rules apply to a path or command, and would it be blocked")
    s.add_argument("target")
    s.add_argument("--path", action="store_true", help="treat the target as a path")
    s.add_argument("--cmd", action="store_true", help="treat the target as a shell command")
    s.set_defaults(fn=cmd_explain)
    s = sub.add_parser("tidy")
    s.add_argument("--apply", action="store_true")
    s.set_defaults(fn=cmd_tidy)
    s = sub.add_parser("render")
    s.set_defaults(fn=cmd_render)
    s = sub.add_parser("skip")
    s.add_argument("--reason")
    s.set_defaults(fn=cmd_skip)
    s = sub.add_parser("hook")
    s.add_argument("event")
    s.set_defaults(fn=None)
    return p


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    p = build_parser()
    if argv and argv[0] == "hook":
        from . import hooks
        return hooks.run(argv[1] if len(argv) > 1 else "")
    args = p.parse_args(argv)
    if not getattr(args, "fn", None):
        p.print_help()
        return 2
    root = store.resolve_root()
    try:
        return args.fn(args, root) or 0
    except CliError as e:
        sys.stderr.write(str(e) + "\n")
        return e.code
