"""Expiry conditions, staleness (anchors/globs), and CLAUDE.md stale-reference detection."""
import json
import os
import re
import subprocess

from . import scope, store

SKIP_DIRS = set([".git", "node_modules", ".venv", "venv", "__pycache__", ".next", "dist", "build", "target",
                 ".tox", ".mypy_cache", ".pytest_cache", "vendor", ".idea", ".gradle", "coverage"])
WALK_CAP = 4000

BEGIN = "<!-- nsit:begin -->"
END = "<!-- nsit:end -->"


# ------------------------------------------------------------------------ git

def git(root, *args, **kw):
    timeout = kw.get("timeout", 3)
    try:
        p = subprocess.run(["git", "-C", root] + list(args), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=timeout, universal_newlines=True)
        return p.returncode, p.stdout.strip()
    except Exception:
        return 1, ""


def is_git_repo(root):
    return os.path.exists(os.path.join(root, ".git")) or git(root, "rev-parse", "--git-dir")[0] == 0


def head_sha(root):
    rc, out = git(root, "rev-parse", "HEAD")
    return out if rc == 0 else ""


def current_branch(root):
    rc, out = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    return out if rc == 0 else ""


def default_branch(root):
    rc, out = git(root, "symbolic-ref", "--short", "refs/remotes/origin/HEAD")
    if rc == 0 and out:
        name = out.split("/", 1)[1] if "/" in out else out
        if git(root, "rev-parse", "--verify", "-q", "refs/heads/" + name)[0] == 0:
            return name
        return out
    for cand in ("main", "master", "trunk", "develop"):
        if git(root, "rev-parse", "--verify", "-q", "refs/heads/" + cand)[0] == 0:
            return cand
    for cand in ("origin/main", "origin/master"):
        if git(root, "rev-parse", "--verify", "-q", "refs/remotes/" + cand)[0] == 0:
            return cand
    return ""


def _rev(root, ref):
    rc, out = git(root, "rev-parse", "--verify", "-q", ref + "^{commit}")
    return out if rc == 0 else ""


def branch_tip(root, branch):
    """Tip sha of a local or origin branch, '' when it exists nowhere."""
    return _rev(root, "refs/heads/" + branch) or _rev(root, "refs/remotes/origin/" + branch)


def snapshot_branch(root, expires):
    """Record the branch tip (and default tip) on a branch-merged expiry once the branch exists."""
    if not expires or expires.get("kind") != "branch-merged" or expires.get("tip"):
        return False
    if not is_git_repo(root):
        return False
    tip = branch_tip(root, expires.get("value", ""))
    if not tip:
        return False
    expires["tip"] = tip[:12]  # short: a full 40-hex sha would be redacted as a secret
    expires["base"] = _rev(root, default_branch(root) or "HEAD")[:12]
    return True


def _mentions_merge(root, dflt, branch):
    """sha of a commit on the default branch whose subject says this branch was merged (merge, PR or squash)."""
    rc, out = git(root, "log", dflt, "-n", "400", "--format=%h%x09%s")
    if rc != 0:
        return ""
    name = re.escape(branch)
    word = r"(?<![\w.\-])%s(?![\w.\-])" % name
    for line in out.splitlines():
        sha, _, subj = line.partition("\t")
        if not re.search(word, subj):
            continue
        if re.match(r"(?i)(merge|squash)", subj) or re.search(r"\(#\d+\)\s*$", subj) or \
                re.search(r"(?i)pull request #\d+", subj):
            return sha
    return ""


def check_branch_merged(root, branch, expires=None):
    """(ended, detail). True when the branch is merged into the default branch."""
    if not is_git_repo(root):
        return False, ""
    dflt = default_branch(root)
    if not dflt:
        return False, ""
    dtip = _rev(root, dflt)
    if not dtip:
        return False, ""
    sha = _mentions_merge(root, dflt, branch)
    if sha:
        return True, "branch %s merged into %s at %s" % (branch, dflt, sha)
    for ref in ("refs/heads/" + branch, "refs/remotes/origin/" + branch):
        btip = _rev(root, ref)
        if not btip:
            continue
        if git(root, "merge-base", "--is-ancestor", btip, dtip)[0] != 0:
            continue
        base = (expires or {}).get("base")
        if btip == dtip and not _branch_had_commits(root, ref):
            continue  # a fresh branch that still sits on the default tip is not merged
        if btip != dtip and not _branch_had_commits(root, ref, default=True) and not (base and not btip.startswith(base)):
            continue
        return True, "branch %s merged into %s at %s" % (branch, dflt, btip[:7])
    tip = (expires or {}).get("tip")
    if tip and not branch_tip(root, branch):
        if git(root, "merge-base", "--is-ancestor", tip, dtip)[0] == 0:
            return True, "branch %s merged into %s at %s" % (branch, dflt, tip[:7])
        # Gone from every ref and not merged as far as git can tell: check_stale reports it.
    return False, ""


def branch_deleted_unmerged(root, expires):
    """Reason when a recorded branch is gone and its tip never reached the default branch, else ''."""
    expires = expires or {}
    branch, tip = str(expires.get("value") or ""), expires.get("tip")
    if expires.get("kind") != "branch-merged" or not tip or not is_git_repo(root):
        return ""
    dflt = default_branch(root)
    dtip = _rev(root, dflt) if dflt else None
    if not dtip or branch_tip(root, branch) or _mentions_merge(root, dflt, branch):
        return ""
    if git(root, "merge-base", "--is-ancestor", tip, dtip)[0] == 0:
        return ""
    return "branch %s was deleted without being merged; check if this rule still applies" % branch


def _branch_had_commits(root, ref, default=False):
    rc, out = git(root, "reflog", "show", "--format=%gs", ref)
    lines = [l for l in out.splitlines() if l.strip()] if rc == 0 else []
    if not lines:
        return default  # no reflog (e.g. a clone): best effort
    for l in lines:
        if re.match(r"(commit|merge|rebase|cherry-pick|reset|pull|am)\b", l):
            return True
    return False


def check_tag(root, pattern):
    rc, out = git(root, "tag", "--list", pattern)
    if rc == 0 and out:
        return True, "tag %s exists" % out.splitlines()[0]
    return False, ""


# -------------------------------------------------------------------- version

def _ver_tuple(s):
    s = (s or "").strip().lstrip("vV=>< ")
    parts = re.findall(r"\d+", s.split("-", 1)[0].split("+", 1)[0])
    return tuple(int(x) for x in parts[:4])


def project_version(root):
    p = os.path.join(root, "package.json")
    if os.path.isfile(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                v = json.load(f).get("version")
            if v:
                return str(v), "package.json"
        except (OSError, ValueError, AttributeError):
            pass
    for name in ("pyproject.toml", "Cargo.toml"):
        p = os.path.join(root, name)
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    txt = f.read()
            except OSError:
                continue
            m = re.search(r'(?m)^\s*version\s*=\s*["\']([^"\']+)["\']', txt)
            if m:
                return m.group(1), name
    p = os.path.join(root, "VERSION")
    if os.path.isfile(p):
        try:
            with open(p, "r", encoding="utf-8") as f:
                v = f.read().strip().splitlines()[0].strip()
            if v:
                return v, "VERSION"
        except (OSError, IndexError):
            pass
    return "", ""


def _tag_reached(root, target):
    """A release tag such as v2.0.0 at or above the target counts as shipped, even if the version file lags."""
    b = _ver_tuple(target)
    if not b:
        return False, ""
    rc, out = git(root, "tag", "--list")
    for t in (out.splitlines() if rc == 0 else []):
        if not re.match(r"^[vV]?\d", t.strip()):
            continue
        # v2.0.0-rc1, 2.0.0b1, v2.0-beta: a pre-release is not the release, so it ends nothing.
        if re.search(r"(?i)(?:[-_.+]|\d)(?:rc|alpha|beta|a|b|pre|dev|preview|snapshot)\d*(?:$|[-_.+])", t.strip()):
            continue
        a = _ver_tuple(t)
        if not a:
            continue
        n = max(len(a), len(b))
        if a + (0,) * (n - len(a)) >= b + (0,) * (n - len(b)):
            return True, "release tag %s reached %s" % (t.strip(), target)
    return False, ""


def check_version(root, target):
    ok, why = _tag_reached(root, target)
    if ok:
        return ok, why
    cur, src = project_version(root)
    if not cur:
        return False, ""
    a, b = _ver_tuple(cur), _ver_tuple(target)
    if not b or not a:
        return False, ""
    n = max(len(a), len(b))
    a = a + (0,) * (n - len(a))
    b = b + (0,) * (n - len(b))
    if a >= b:
        return True, "version %s in %s reached %s" % (cur, src, target)
    return False, ""


# ------------------------------------------------------------------- dispatch

def _exists(root, value):
    value = (value or "").strip()
    if not value:
        return False
    if any(ch in value for ch in "*?["):
        files = walk_files(root)[0]
        return any(scope.glob_match(value, f) for f in files)
    return os.path.exists(os.path.join(root, value))


def check_condition(root, expires):
    """Return (ended, reason) for an expires object."""
    if not expires:
        return False, ""
    kind, value = expires.get("kind"), str(expires.get("value") or "")
    if kind == "branch-merged":
        snapshot_branch(root, expires)
        return check_branch_merged(root, value, expires)
    if kind == "tag":
        return check_tag(root, value)
    if kind == "version":
        return check_version(root, value)
    if kind == "date":
        if store.today() >= value[:10]:
            return True, "date %s has passed" % value[:10]
        return False, ""
    if kind == "file-exists":
        if _exists(root, value):
            return True, "file %s now exists" % value
        return False, ""
    if kind == "file-missing":
        if not _exists(root, value):
            return True, "file %s no longer exists" % value
        return False, ""
    return False, ""


# ------------------------------------------------------------------ staleness

_walk_cache = {}


def walk_files(root, cap=WALK_CAP):
    """Bounded walk -> (relative file paths, truncated?). Cached for the life of the process."""
    key = (root, cap)
    if key not in _walk_cache:
        _walk_cache.clear()
        _walk_cache[key] = _walk_files(root, cap)
    return _walk_cache[key]


def _walk_files(root, cap):
    files, trunc = [], False
    for dp, dns, fns in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in SKIP_DIRS)
        rel = os.path.relpath(dp, root)
        for fn in sorted(fns):
            files.append(fn if rel == "." else (rel + "/" + fn).replace(os.sep, "/"))
            if len(files) >= cap:
                return files, True
    return files, trunc


def check_stale(root, rule):
    """Return a reason string when the rule's anchors/paths are gone, else ''."""
    gone = branch_deleted_unmerged(root, rule.get("expires"))
    if gone:
        return gone
    anchors = rule.get("anchors") or []
    if anchors and not any(os.path.exists(os.path.join(root, a)) for a in anchors):
        return "anchors no longer exist: " + ", ".join(anchors)
    paths = (rule.get("scope") or {}).get("paths") or []
    if paths:
        files, trunc = walk_files(root)
        hit = any(scope.glob_match(g, f) for g in paths for f in files)
        if hit:
            rule["paths_seen"] = True
        elif rule.get("paths_seen") and not trunc:
            return "no file matches %s any more" % ", ".join(paths)
    return ""


def run_check(root, ledger):
    """Update statuses in place. Returns list of change dicts (also flagged notice_pending)."""
    changes = []
    for r in ledger["rules"]:
        if r.get("status") != "active":
            continue
        ended, reason = check_condition(root, r.get("expires"))
        if ended:
            r["status"] = "expired"
            r["status_reason"] = reason
            store.add_history(r, "expired", reason)
            r["notice_pending"] = True
            changes.append({"id": r["id"], "status": "expired", "reason": reason, "text": r.get("text", "")})
            continue
        stale = check_stale(root, r)
        if stale:
            r["status"] = "stale"
            r["status_reason"] = stale
            store.add_history(r, "stale", stale)
            r["notice_pending"] = True
            changes.append({"id": r["id"], "status": "stale", "reason": stale, "text": r.get("text", "")})
    return changes


def format_change(c):
    if c["status"] == "expired":
        return 'Rule %s ended: %s. It is no longer applied ("%s").' % (c["id"], c["reason"], _short(c["text"]))
    return ('Rule %s looks stale: %s. It is no longer applied; run `nsit retire %s --reason ...` or re-add it '
            'if it still matters ("%s").' % (c["id"], c["reason"], c["id"], _short(c["text"])))


def _short(t, n=90):
    t = " ".join((t or "").split())
    return t if len(t) <= n else t[:n - 1] + "..."


def pop_notices(ledger):
    """Messages for rules that ended since last surfaced; clears the flag. Mutates ledger."""
    out, changed = [], False
    for r in ledger["rules"]:
        if r.get("notice_pending"):
            r.pop("notice_pending", None)
            changed = True
            out.append(format_change({"id": r["id"], "status": r.get("status"), "reason": r.get("status_reason", ""),
                                      "text": r.get("text", "")}))
    return out, changed


# ------------------------------------------------- CLAUDE.md stale references

def claude_md_files(root):
    out = []
    for rel in ("CLAUDE.md", os.path.join(".claude", "CLAUDE.md"), "CLAUDE.local.md"):
        p = os.path.join(root, rel)
        if os.path.isfile(p):
            out.append(rel)
    return out


def read_lines_outside_block(path):
    """[(lineno, text)] for lines not inside the managed block or a code fence marker."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.read().split("\n")
    except OSError:
        return []
    out, inblock = [], False
    for i, l in enumerate(lines, 1):
        if l.strip() == BEGIN:
            inblock = True
            continue
        if l.strip() == END:
            inblock = False
            continue
        if not inblock:
            out.append((i, l))
    return out


_FRAMEWORK_STEMS = set(["next", "node", "vue", "nuxt", "react", "express", "three", "d3", "chart", "socket",
                        "alpine", "ember", "backbone", "knockout", "angular", "nest", "deno", "bun", "p5", "anime",
                        "highlight", "moment", "chai", "mocha", "jquery", "lodash", "underscore", "handlebars",
                        "pug", "ejs", "solid", "svelte", "preact", "lit", "stimulus", "turbo"])
_CODE_EXT = set(["json", "toml", "yaml", "yml", "md", "lock", "ini", "cfg", "sh", "py", "ts", "tsx", "jsx", "js",
                 "mjs", "cjs", "go", "rs", "rb", "php", "java", "sql", "css", "scss", "html", "txt", "env", "conf"])
_NPM_BUILTINS = set("""install i add remove rm uninstall un update up upgrade ci link unlink audit outdated why
dlx exec init publish pack login logout whoami config cache prune dedupe rebuild store fetch import patch
list ls help version view info create x start-server env doctor self-update set-script run-script rb
prefix root bin tag team access deprecate dist-tag owner ping repo search star stars unpublish test t stop restart
start set get run npx workspace workspaces node cache licenses generate-lock-file pkg""".split())


def _walk_basenames(root):
    names = set(os.path.basename(f) for f in walk_files(root)[0])
    return names


def _package_scripts(root):
    p = os.path.join(root, "package.json")
    if not os.path.isfile(p):
        return None
    try:
        with open(p, "r", encoding="utf-8") as f:
            return set((json.load(f).get("scripts") or {}).keys())
    except (OSError, ValueError, AttributeError):
        return None


def _make_targets(root):
    for n in ("Makefile", "makefile", "GNUmakefile"):
        p = os.path.join(root, n)
        if os.path.isfile(p):
            try:
                with open(p, "r", encoding="utf-8", errors="replace") as f:
                    txt = f.read()
            except OSError:
                return None
            targets = set()
            for m in re.finditer(r"(?m)^([A-Za-z0-9_.\-/% ]+?)\s*:(?!=)", txt):
                for t in m.group(1).split():
                    targets.add(t)
            return targets
    return None


_SCRIPT_RE = re.compile(r"\b(?:(npm|pnpm|yarn|bun)\s+run|(pnpm|yarn)|(make))\s+([A-Za-z0-9_:.\-]+)")


def scan_stale_references(root):
    """[{file, line, text, problems:[...]}] for CLAUDE.md lines pointing at things that are gone."""
    results = []
    scripts = _package_scripts(root)
    targets = _make_targets(root)
    basenames = [None]

    def have_basename(b):
        if basenames[0] is None:
            basenames[0] = _walk_basenames(root)
        return b in basenames[0]

    for rel in claude_md_files(root):
        path = os.path.join(root, rel)
        fence = False
        for no, line in read_lines_outside_block(path):
            if line.strip().startswith("```") or line.strip().startswith("~~~"):
                fence = not fence
                continue
            problems = []
            snippets = []
            for m in re.finditer(r"`([^`\n]+)`", line):
                tok = m.group(1).strip()
                snippets.append(tok)
                prob = _path_problem(root, tok, have_basename)
                if prob:
                    problems.append(prob)
            bare = re.sub(r"`[^`\n]*`", " ", line)
            for tok in bare.split():
                tok = tok.strip(".,;:()\"'[]")
                if "/" not in tok or tok in snippets or not _bare_path_like(tok):
                    continue
                prob = _path_problem(root, tok, have_basename)
                if prob and prob not in problems:
                    problems.append(prob)
            # explicit "<pm> run X" counts anywhere; bare "pnpm X" / "make X" only as code
            code_text = line if fence else " ; ".join(snippets)
            seen = set()
            for text, only_run in ((line, True), (code_text, False)):
                for m in _SCRIPT_RE.finditer(text):
                    explicit_run = bool(m.group(1))
                    if only_run and not explicit_run:
                        continue
                    runner = m.group(1) or m.group(2) or m.group(3)
                    name = m.group(4).rstrip(".:")
                    if (runner, name) in seen or not name:
                        continue
                    seen.add((runner, name))
                    if runner == "make":
                        if targets is not None and name not in targets and not name.startswith("-"):
                            problems.append("make target `%s` no longer exists in the Makefile" % name)
                        continue
                    if scripts is None:
                        continue
                    if not explicit_run and name in _NPM_BUILTINS and name not in ("test", "start"):
                        continue
                    if name not in scripts:
                        problems.append("script `%s` no longer exists in package.json" % name)
            if problems:
                results.append({"file": rel, "line": no, "text": line.strip(), "problems": problems})
    return results


_KNOWN_DIRS = set(["src", "lib", "app", "apps", "docs", "doc", "config", "configs", "scripts", "test", "tests", "spec",
                   "public", "packages", "components", "pages", "bin", "cmd", "internal", "pkg", "server", "client",
                   "web", "api", "static", "assets", "migrations", "db", "infra", "deploy", "tools", "examples"])
_ls_cache = {}


def _bare_path_like(tok):
    if "://" in tok or tok.startswith(("http", "-", "@")) or len(tok) < 4:
        return False
    if not re.match(r"^[A-Za-z0-9_.\-/]+$", tok):
        return False
    base = tok.rstrip("/").rsplit("/", 1)[-1]
    m = re.match(r"^.+\.([A-Za-z0-9]{1,5})$", base)
    has_ext = bool(m and m.group(1).lower() in _CODE_EXT)
    first = tok.lstrip("./").split("/")[0]
    return has_ext or first in _KNOWN_DIRS


def tracked_files(root):
    if root not in _ls_cache:
        rc, out = git(root, "ls-files")
        _ls_cache.clear()
        _ls_cache[root] = out.splitlines() if rc == 0 and out else walk_files(root)[0]
    return _ls_cache[root]


def _suggest(root, t):
    base = t.rsplit("/", 1)[-1]
    if not base or "." not in base:
        return ""
    hits = [f for f in tracked_files(root) if f.rsplit("/", 1)[-1] == base and f != t]
    if len(hits) == 1:
        return " (moved to %s?)" % hits[0]
    if len(hits) > 1:
        return " (same name exists at %s?)" % ", ".join(hits[:2])
    return ""


def _path_problem(root, tok, have_basename):
    if " " in tok or len(tok) > 120 or len(tok) < 3:
        return ""
    if re.search(r"[*?<>{}$|\\\[\]()=,;'\"@#!]", tok) or "://" in tok or tok.startswith("-"):
        return ""
    if tok.startswith("~") or tok.startswith("/") and not tok.startswith(root):
        return ""
    t = re.sub(r":\d+(?::\d+)?$", "", tok)
    if t.startswith(root):
        t = os.path.relpath(t, root)
    while t.startswith("./"):
        t = t[2:]
    t = t.rstrip("/")
    if not t or ".." in t.split("/"):
        return ""
    if "/" in t:
        first = t.split("/")[0]
        if "." not in t and first in ("", "usr", "etc", "var", "tmp", "bin", "dev", "opt", "home"):
            return ""
        if re.match(r"^[a-z]+/[a-z]+$", t) and not os.path.isdir(os.path.join(root, first)) \
                and not tok.endswith("/"):
            return ""  # "and/or", "client/server": prose, not a path
        if os.path.exists(os.path.join(root, t)):
            return ""
        return "path `%s` does not exist%s" % (tok, _suggest(root, t))
    m = re.match(r"^[A-Za-z0-9_.\-]+\.([A-Za-z0-9]{1,5})$", t)
    if not m or m.group(1).lower() not in _CODE_EXT:
        return ""
    stem = t[:-(len(m.group(1)) + 1)]
    if stem.lower() in _FRAMEWORK_STEMS or not stem:
        return ""
    if os.path.exists(os.path.join(root, t)) or have_basename(t):
        return ""
    return "file `%s` does not exist" % tok


def format_stale_refs(items, limit=6):
    out = []
    for it in items[:limit]:
        out.append('%s:%d "%s" -> %s' % (it["file"], it["line"], _short(it["text"], 110), "; ".join(it["problems"])))
    if len(items) > limit:
        out.append("... and %d more (run `nsit tidy`)" % (len(items) - limit))
    return out
