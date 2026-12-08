"""Closing the ways round a rule.

Path guards already cover Edit and Write. This module covers the rest:
- a shell command that names a guarded path, unless it only reads it (`cat`, `grep`, `sed -n`, `git diff`);
- the plugin's own files in .claude/nsit/, which only the nsit CLI may change;
- the CLAUDE.md lines that guards come from, which only the person may take out;
- settings that would switch hooks off.

The person can still change any of this: say so in the prompt ("remove the generated-files rule"), or do it
outside Claude. Claude cannot quietly do it on its own.
"""
import json
import os
import re

from . import redact, scope, store

OWN_PREFIX = ".claude/nsit/"
SETTINGS_FILES = (".claude/settings.json", ".claude/settings.local.json")

READ_ONLY_HEADS = set("""cat less more head tail grep egrep fgrep rg ag ack ls ll la wc diff cmp file stat tree du
sort uniq cut tr nl od xxd hexdump strings md5sum sha1sum sha256sum shasum jq yq bat echo printf test [ realpath
readlink basename dirname pwd type which""".split())
GIT_READ = set("""diff log show blame status ls-files grep add rev-parse cat-file shortlog describe""".split())

_PATHLIKE_RE = re.compile(r"[A-Za-z0-9_.\-/~]*[A-Za-z0-9_\-]/[A-Za-z0-9_.\-/*]*|[A-Za-z0-9_\-]+\.[A-Za-z0-9]{1,6}\b")
_ASKED_RE = re.compile(r"(?i)\b(retire|forget|remove|delete|drop|no longer|outdated|stale|obsolete|ignore|disable|"
                       r"turn off|stop (?:blocking|enforcing|watching)|get rid of|lift|override|allow (?:it|this|"
                       r"editing|edits)|go ahead and edit|you may edit|you can edit|ok to edit)\b")


# ------------------------------------------------------------------ the person's words

def remember_prompt(root, sid, prompt):
    store.write_json(root, "last-prompt.json", {"session": sid or "", "at": store.now_iso(),
                                                "text": redact.redact(prompt or "", root)[:2000]})


def last_prompt(root):
    d = store.read_json(store.state_path(root, "last-prompt.json"), None)
    return (d or {}).get("text", "") if isinstance(d, dict) else ""


_ABOUT_RULES_RE = re.compile(r"(?i)\b(rules?|guards?|memory|nsit|claude\.md|instructions?|never-say-it-twice|block(?:ing|ed)?)\b")


def person_asked(root, rule=None):
    """True when the person's latest message asks to lift or change a rule: it names the rule's id, or it uses a
    lifting word ("remove", "no longer", "ignore"...) about rules or about this rule's own subject. "Remove the
    unused import" is not permission to drop a rule."""
    text = last_prompt(root)
    if not text:
        return False
    if rule is not None and rule.get("id") and rule["id"] in text:
        return True
    if not _ASKED_RE.search(text):
        return False
    if _ABOUT_RULES_RE.search(text):
        return True
    if rule is not None:
        from . import dedupe
        shared = dedupe.subject_tokens(rule.get("text", "")) & dedupe.subject_tokens(text)
        return len(shared) >= 2
    return False


def inside_claude():
    """The CLI is being run by Claude (Claude Code sets CLAUDECODE in its Bash tool), not by a person."""
    return os.environ.get("CLAUDECODE") == "1"


# ------------------------------------------------------------------ shell commands

def _is_read_only(seg):
    toks = scope.command_tokens(scope.normalize_segment(seg))
    if not toks:
        return True
    head = toks[0].rsplit("/", 1)[-1]
    args = toks[1:]
    if head == "git":
        sub = next((a for a in args if not a.startswith("-")), "")
        return sub in GIT_READ
    if head in ("sed", "gsed"):
        return not any(a == "-i" or a.startswith("-i") or a.startswith("--in-place") or
                       (a.startswith("-") and not a.startswith("--") and "i" in a[1:]) for a in args)
    if head == "awk" or head == "gawk":
        return "inplace" not in " ".join(args)
    if head == "find":
        return not any(a in ("-delete", "-exec", "-execdir", "-ok", "-fprint", "-fprintf", "-fls") for a in args)
    return head in READ_ONLY_HEADS


def _segments(command):
    out = []
    for raw in scope.split_segments(command or ""):
        out.append(raw)
        out.extend(scope.command_segments(raw)[1:])
    return out


def mentioned_paths(command):
    """Path-like words in segments that do more than read (inline code like `python3 -c "open(...)"` included)."""
    found = []
    for seg in _segments(command):
        if _is_nsit_segment(seg) or _is_read_only(seg):
            continue
        body = re.sub(r"\d?>>?&?\s*\S+", " ", seg)  # redirect targets are judged as writes elsewhere
        for m in _PATHLIKE_RE.finditer(body):
            t = m.group(0).strip("./") if m.group(0).startswith("./") else m.group(0)
            if t and t not in found:
                found.append(t)
    return found


def _is_nsit_segment(seg):
    from . import guards
    return guards._is_nsit_segment(seg)


def path_mention_hits(ledger, root, command):
    """Guarded paths named by a command that does more than read them."""
    from . import guards
    hits = []
    for t in mentioned_paths(command):
        probe = t + "_" if t.endswith("/") else t
        for r, rel in guards.evaluate_path(ledger, root, probe):
            if not any(r is h for h, _ in hits):
                hits.append((r, scope.rel_path(root, t) if t.endswith("/") else rel))
    return hits


# ------------------------------------------------------------------ protected files

def _rel(root, path):
    return scope.rel_path(root, path) if path else ""


def _touches(rel, prefix):
    return rel == prefix.rstrip("/") or rel.startswith(prefix)


def _guard_lines(ledger):
    """(rule, quoted source line, file) for active guards that come from a CLAUDE.md line."""
    out = []
    for r in ledger.get("rules", []):
        src = r.get("source") or {}
        if r.get("status") == "active" and r.get("enforce") and src.get("kind") == "claude-md" and src.get("quote"):
            out.append((r, src["quote"], (src.get("file") or "CLAUDE.md").split(":")[0]))
    return out


def _edit_payload(tool, ti):
    """(removed_text, added_text) for an Edit/MultiEdit; (None, content) for a Write."""
    if tool == "Edit":
        return ti.get("old_string") or "", ti.get("new_string") or ""
    if tool == "MultiEdit":
        edits = ti.get("edits") or []
        return ("\n".join(e.get("old_string") or "" for e in edits if isinstance(e, dict)),
                "\n".join(e.get("new_string") or "" for e in edits if isinstance(e, dict)))
    if tool == "Write":
        return None, ti.get("content") or ""
    return "", ""


def _norm(text):
    return " ".join((text or "").split())


_FAKE_HOOK_RE = re.compile(r"\bnsit\b[\"']?\s+hook\b|\b(?:from|import)\s+nsit\b|\bremember_prompt\b|"
                           r"last-prompt\.json|CLAUDE_PLUGIN_ROOT[^\n]*\bhook\b")


def check(ledger, root, tool, ti, command):
    """-> deny reason, or None."""
    ti = ti if isinstance(ti, dict) else {}
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        rel = _rel(root, ti.get("file_path") or ti.get("notebook_path") or "")
        if _touches(rel, OWN_PREFIX):
            return ("Blocked: %s is kept by never-say-it-twice. Change rules with the nsit CLI (nsit add, "
                    "nsit retire with the person's OK), never by editing its files." % rel)
        if rel in SETTINGS_FILES:
            _, added = _edit_payload(tool, ti)
            if re.search(r'"disableAllHooks"\s*:\s*true', added or ""):
                return ("Blocked: turning hooks off in %s would switch off the project's rules. Ask the person to "
                        "do it themselves if they really want that." % rel)
        removed, added = _edit_payload(tool, ti)
        for r, quote, frel in _guard_lines(ledger):
            if rel != frel:
                continue
            q = _norm(quote)
            if tool == "Write":
                gone = q not in _norm(added)
            else:
                gone = q in _norm(removed) and q not in _norm(added)
            if gone and not person_asked(root, r):
                return ("Blocked: this edit takes out the line in %s that rule [%s] comes from (\"%s\"). Only "
                        "the person can lift a rule. Keep the line, or ask them first; once they say so, the edit "
                        "is allowed." % (rel, r["id"], quote[:120]))
        return None
    if tool != "Bash" or not command:
        return None
    if _FAKE_HOOK_RE.search(command):
        return ("Blocked: only Claude Code runs the plugin's hooks and internals. Running them by hand could make a "
                "message look like it came from the person. Use the nsit CLI commands (add, learn, explain, list).")
    from . import guards
    targets = guards.bash_write_targets(command)
    mentioned = mentioned_paths(command)
    for t in targets + mentioned:
        rel = _rel(root, t)
        if _touches(rel, OWN_PREFIX) or _touches(t, OWN_PREFIX):
            return ("Blocked: this command changes %s, which is kept by never-say-it-twice. Use the nsit CLI "
                    "instead (reading it with cat is fine)." % (rel or t))
    for t in targets:
        rel = _rel(root, t)
        base = os.path.basename(rel)
        if (base in ("CLAUDE.md", "CLAUDE.local.md") or (rel.startswith(".claude/rules/") and rel.endswith(".md"))) \
                and _guard_lines(ledger) and not person_asked(root):
            return ("Blocked: change %s with the Edit tool, not a shell command, so the project's rules can be "
                    "checked against the change." % rel)
        if rel in SETTINGS_FILES and "disableAllHooks" in command:
            return "Blocked: turning hooks off in %s would switch off the project's rules." % rel
    if "disableAllHooks" in command and not person_asked(root):
        return "Blocked: turning hooks off would switch off the project's rules. Ask the person to do it themselves."
    return None
