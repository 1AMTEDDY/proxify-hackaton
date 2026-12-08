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


# ------------------------------------------------------------------ writes the hook cannot see

# A script, a Makefile recipe or a program can write a guarded file without naming it on the command line. So
# before each shell command the hook notes every entry under a blocking path rule, and after it compares.
#
# What is kept, and where:
# - for every entry: its kind (file, symlink, folder) and its stat (inode, size, times, mode). Never its contents.
# - a file that matches the last commit: nothing more. It comes back with `git restore` from that commit.
# - a file that does not (uncommitted changes, untracked, ignored): git stores a copy of it as a loose object in the
#   project's own .git, the same thing `git add` would do, and only the object id is noted. A file that looks like
#   it holds a secret is never copied; if it changes, Claude is told to tell the person.
# - a symlink: where it points.
# Nothing is followed out of the project. A symlink that a command puts where a file or folder was is removed, not
# written through, and nothing outside the project is ever deleted or written.

import shutil
import stat as _stat
import subprocess
import time

SNAP_CAP = 3000
BLOB_CAP = 5 * 1024 * 1024
_TREE_MOVES_RE = re.compile(r"(?:^|[;&|(]\s*)git\s+(?:-C\s+\S+\s+)?(?:checkout|switch|pull|merge|rebase|reset|stash|"
                            r"cherry-pick|revert|bisect|worktree)\b")
_SECRET_NAME_RE = re.compile(r"(?i)(^|/)(\.env(\..*)?|.*\.(pem|key|p12|pfx|jks|keystore)|id_[rd]sa.*|"
                             r".*(secret|credential|token|password|passwd).*)$")
_GLOB_CHARS = set("*?[")


def _snap_name(sid, tool_use_id):
    return "guard-snap-%s.json" % store.safe_session(tool_use_id or sid)


def _blocking_path_rules(ledger):
    return [r for r in ledger.get("rules", []) if r.get("status") == "active"
            and (r.get("enforce") or {}).get("forbid_path") and (r.get("enforce") or {}).get("mode") == "block"]


def _alternatives(rule):
    """Commands a path rule says to use instead (`make gen`): running them may write there."""
    enf = rule.get("enforce") or {}
    text = " ".join([enf.get("message") or "", rule.get("text") or ""])
    return [c.strip() for c in re.findall(r"`([^`\n]+)`", text) if " " in c.strip()]


def _only_the_alternative(command, rule):
    """True when every part of the command is the rule's own alternative or only reads. `make gen && ./fix.sh`
    is not: the script part could write anything."""
    alts = [" ".join(a.split()) for a in _alternatives(rule)]
    if not alts:
        return False
    used = False
    for seg in scope.split_segments(command):
        flat = " ".join(scope.normalize_segment(seg).split())
        if any(flat == a or flat.startswith(a + " ") for a in alts):
            used = True
        elif not _is_read_only(seg):
            return False
    return used


def _group(oid):
    # an object id, not a secret: grouped so the secret filter leaves it alone
    return "-".join(oid[i:i + 8] for i in range(0, len(oid), 8)) if oid else ""


def _git(root, *args, **kw):
    try:
        p = subprocess.run(["git", "-C", root] + list(args), input=kw.get("input"), stdout=subprocess.PIPE,
                           stderr=subprocess.DEVNULL, timeout=kw.get("timeout", 5))
        return p.returncode, p.stdout
    except Exception:
        return 1, b""


def _base(glob):
    """The fixed folder part of a glob: app/generated/** -> app/generated. '' for a pattern like *.sql."""
    g = glob.lstrip("/")
    if "/" not in g:
        return ""
    parts = []
    for part in g.split("/"):
        if set(part) & _GLOB_CHARS:
            break
        parts.append(part)
    if parts and parts == g.split("/"):
        parts = parts[:-1]  # a single file: its folder
    return "/".join(parts)


def _info(full):
    try:
        st = os.lstat(full)
    except OSError:
        return None
    if _stat.S_ISLNK(st.st_mode):
        try:
            return {"k": "l", "to": os.readlink(full)}
        except OSError:
            return {"k": "l", "to": ""}
    if _stat.S_ISDIR(st.st_mode):
        return {"k": "d"}
    return {"k": "f", "st": [st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_mode]}


def _inside(real, roots):
    return any(real == r or real.startswith(r.rstrip(os.sep) + os.sep) for r in roots)


def _walk(root, globs):
    """{rel: info} for every entry under the guarded folders that a glob matches, folders included, plus the
    folders that lead to them. Symlinks are noted, never followed, except one the project itself already uses
    as a guarded folder (app/generated -> ../gen_out)."""
    rroot = os.path.realpath(root)
    out = {}
    bases = sorted(set(_base(g) for g in globs))
    for base in bases:
        parts = base.split("/") if base else []
        for k in range(1, len(parts) + 1):  # the folders on the way, so a swapped parent is noticed
            rel = "/".join(parts[:k])
            if rel not in out:
                inf = _info(os.path.join(root, rel))
                out[rel] = inf or {"k": "-"}
        start = os.path.join(root, base) if base else root
        if base and (out.get(base) or {}).get("k") not in ("d", "l"):
            continue
        if not _inside(os.path.realpath(start), [rroot]):
            continue  # a guarded folder that leads out of the project is not walked
        stack = [base]
        while stack and len(out) < SNAP_CAP:
            d = stack.pop()
            try:
                names = sorted(os.listdir(os.path.join(root, d) if d else root))
            except OSError:
                continue
            for n in names:
                rel = (d + "/" + n) if d else n
                if n in expiry_skip() or rel.startswith(".claude/nsit"):
                    continue
                inf = _info(os.path.join(root, rel))
                if not inf:
                    continue
                if inf["k"] == "d":
                    if any(scope.glob_match(g, rel + "/x") or scope.glob_match(g, rel) for g in globs) or \
                            any(b.startswith(rel + "/") for b in bases):
                        out[rel] = inf
                        stack.append(rel)
                elif any(scope.glob_match(g, rel) for g in globs):
                    out[rel] = inf
    return out


def expiry_skip():
    from . import expiry
    return expiry.SKIP_DIRS


def _looks_secret(root, rel, size):
    if _SECRET_NAME_RE.search(rel):
        return True
    if size > BLOB_CAP:
        return True  # too big to check, so too big to copy
    try:
        with open(os.path.join(root, rel), "rb") as f:
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return True
    return redact.redact(text, root) != text


def snapshot(ledger, root, sid, tool_use_id, command):
    """Note the guarded entries before a shell command runs."""
    name = _snap_name(sid, tool_use_id)
    _drop_old_snaps(root)
    rules = []
    from . import guards
    reads_only = all(_is_read_only(seg) for seg in _segments(command)) and not guards.bash_write_targets(command)
    if command and not reads_only and not _TREE_MOVES_RE.search(command):
        rules = [r for r in _blocking_path_rules(ledger) if not _only_the_alternative(command, r)]
    if not rules:
        try:
            os.remove(store.state_path(root, name))
        except OSError:
            pass
        return
    globs = {r["id"]: r["enforce"]["forbid_path"] for r in rules}
    entries = _walk(root, list(globs.values()))
    rc, head = _git(root, "rev-parse", "--verify", "-q", "HEAD")
    head = head.decode().strip() if rc == 0 else ""
    files = [rel for rel, inf in entries.items() if inf["k"] == "f"]
    rroot = os.path.realpath(root)
    for rel in files:  # reached through a symlinked folder: git knows it by its real path
        real = os.path.relpath(os.path.realpath(os.path.join(root, rel)), rroot).replace(os.sep, "/")
        if real != rel and not real.startswith(".."):
            entries[rel]["git"] = real
    gitrels = [entries[r].get("git") or r for r in files]
    clean = set()
    if head and files:
        rc, tracked = _git(root, "ls-files", "-z", "--", *gitrels)
        rc2, changed = _git(root, "diff", "--name-only", "--relative", "-z", "HEAD", "--", *gitrels)
        if rc == 0 and rc2 == 0:
            clean = set(tracked.decode("utf-8", "replace").split("\0")) - \
                set(changed.decode("utf-8", "replace").split("\0"))
    copy = []
    budget = time.time() + 3  # the hook has 10 seconds; a huge untracked folder must not use them all
    for rel in files:
        inf = entries[rel]
        if (inf.get("git") or rel) in clean:
            inf["src"] = "head"
        elif time.time() < budget and not _looks_secret(root, rel, inf["st"][1]):
            copy.append(rel)
    if copy:
        paths = "\n".join(entries[r].get("git") or r for r in copy) + "\n"
        rc, oids = _git(root, "hash-object", "-w", "--no-filters", "--stdin-paths", input=paths.encode("utf-8"))
        oids = oids.decode().split() if rc == 0 else []
        if len(oids) == len(copy):
            for rel, oid in zip(copy, oids):
                entries[rel]["src"] = "blob"
                entries[rel]["oid"] = _group(oid)
    store.write_json(root, name, {"command": command[:500], "globs": globs, "entries": entries,
                                  "head": _group(head)})


def _drop_old_snaps(root):
    d = store.state_dir(root)
    try:
        for f in os.listdir(d):
            if f.startswith("guard-snap-"):
                full = os.path.join(d, f)
                if os.path.getmtime(full) < time.time() - 86400:
                    os.remove(full)
    except OSError:
        pass


def _remove(full, rroot):
    """Take away whatever is at `full` (file, symlink or folder Claude's command made). Symlinks are unlinked,
    never followed; nothing outside the project is touched."""
    if not os.path.lexists(full):
        return True
    if not _inside(os.path.realpath(os.path.dirname(full)), [rroot]):
        return False
    try:
        if os.path.islink(full) or not os.path.isdir(full):
            os.unlink(full)
        else:
            shutil.rmtree(full)
        return True
    except OSError:
        return False


def _make_folders(root, rel, entries, rroot):
    """Make sure every folder on the way to `rel` is a real folder again, as it was before."""
    parts = rel.split("/")[:-1]
    for k in range(1, len(parts) + 1):
        p = "/".join(parts[:k])
        full = os.path.join(root, p)
        was = (entries.get(p) or {}).get("k")
        now = _info(full)
        if was == "l":
            if not now or now != entries[p]:
                if not _remove(full, rroot):
                    return False
                os.symlink(entries[p]["to"], full)
            continue
        if now and now["k"] == "d":
            continue
        if now and not _remove(full, rroot):
            return False
        try:
            os.mkdir(full)
        except OSError:
            return False
    return _inside(os.path.realpath(os.path.join(root, os.path.dirname(rel))), [rroot])


def _put_back(root, rel, was, head, rroot, entries):
    """-> True when the entry is as it was before the command."""
    full = os.path.join(root, rel)
    grel = was.get("git") or rel
    if not _make_folders(root, rel, entries, rroot):
        return False
    if was["k"] == "l":
        if not _remove(full, rroot):
            return False
        os.symlink(was["to"], full)
        return True
    if was["k"] == "d":
        now = _info(full)
        if now and now["k"] != "d" and not _remove(full, rroot):
            return False
        os.makedirs(full, exist_ok=True)
        return True
    src = was.get("src")
    if src == "head" and head:
        if not _remove(full, rroot):
            return False
        rc, _ = _git(root, "restore", "--source=" + head, "--worktree", "--", grel)
        if rc != 0:
            rc, data = _git(root, "show", head + ":" + grel)
            if rc != 0:
                return False
            with open(full, "wb") as fh:
                fh.write(data)
            os.chmod(full, _stat.S_IMODE(was["st"][4]))
        return os.path.lexists(full)
    if src == "blob":
        rc, data = _git(root, "cat-file", "blob", was["oid"].replace("-", ""))
        if rc != 0:
            return False
        if not _remove(full, rroot):
            return False
        with open(full, "wb") as fh:
            fh.write(data)
        os.chmod(full, _stat.S_IMODE(was["st"][4]))
        return True
    return False


def _same(was, now):
    if not now or was["k"] != now["k"]:
        return False
    if was["k"] == "f":
        return was["st"] == now["st"]
    if was["k"] == "l":
        return was["to"] == now["to"]
    return True


def verify(root, sid, tool_use_id, command):
    """After a shell command: undo changes to guarded entries. -> message for Claude, or None."""
    path = store.state_path(root, _snap_name(sid, tool_use_id))
    snap = store.read_json(path, None)
    try:
        os.remove(path)
    except OSError:
        pass
    if not isinstance(snap, dict) or not snap.get("globs") or (command and snap.get("command") != command[:500]):
        return None
    from . import guards
    rroot = os.path.realpath(root)
    before = snap.get("entries") or {}
    head = (snap.get("head") or "").replace("-", "")
    globs = snap["globs"]
    # folders on the way first: a parent swapped for a symlink is put right before anything is walked through it
    for rel in sorted(before, key=lambda r: r.count("/")):
        if before[rel]["k"] in ("d", "l") and not _same(before[rel], _info(os.path.join(root, rel))):
            _put_back(root, rel, before[rel], head, rroot, before)
    now = _walk(root, list(globs.values()))
    changed = sorted(r for r in before if before[r]["k"] != "-" and not _same(before[r], now.get(r) or
                                                                              _info(os.path.join(root, r))))
    changed = [r for r in changed if before[r]["k"] != "d" or r in now or not os.path.isdir(os.path.join(root, r))]
    new = sorted((r for r in now if r not in before), key=lambda r: -r.count("/"))
    touched = [r for r in changed if before[r]["k"] != "d"] + [r for r in new if now[r]["k"] != "d"]
    touched_dirs = [r for r in new if now[r]["k"] == "d"]
    if not touched and not touched_dirs:
        return None
    put_back, removed, stuck = [], [], []
    for r in new:
        if r in now and now[r]["k"] == "d":
            continue
        (removed if _remove(os.path.join(root, r), rroot) else stuck).append(r)
    for r in touched_dirs:  # deepest first; everything in them is new
        if _remove(os.path.join(root, r), rroot):
            removed.append(r + "/")
    for r in sorted(changed, key=lambda r: r.count("/")):
        try:
            ok = _put_back(root, r, before[r], head, rroot, before)
        except OSError:
            ok = False
        (put_back if ok else stuck).append(r)
    put_back = [r for r in put_back if before[r]["k"] != "d"]
    with store.Lock(root):
        ledger = store.load(root)
        hit = None
        names = touched + touched_dirs
        for r in ledger.get("rules", []):
            if r.get("id") in globs and any(scope.glob_match(globs[r["id"]], f) or
                                            scope.glob_match(globs[r["id"]], f + "/x") for f in names):
                hit = r
                guards.apply_violation(r)
                break
        if hit is None:
            hit = next((r for r in ledger.get("rules", []) if r.get("id") in globs), None)
        store.save(root, ledger)
    if hit is None:
        return None
    shown = (touched + [d + "/" for d in touched_dirs])[:3]
    what = "the change `%s` made to %s" % (" ".join(command.split())[:80], ", ".join(shown))
    msg = guards.deny_reason(hit, what).replace("Blocked: ", "Undone: ", 1)
    done = []
    if put_back:
        done.append("Put back as it was before the command: %s" % ", ".join(put_back[:5]))
    if removed:
        done.append("Removed what the command added: %s" % ", ".join(removed[:5]))
    if stuck:
        done.append("Could not undo %s (no safe copy to put back, for example a file that may hold a secret). "
                    "Tell the person" % ", ".join(stuck[:5]))
    return msg + " " + ". ".join(done) + "."
