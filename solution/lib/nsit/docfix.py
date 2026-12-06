"""Fix stale paths and script names in the person's CLAUDE.md lines when there is exactly one confident answer."""
import os
import re

from . import expiry, store

_SKIP_DIRS = set([".git", "node_modules", "vendor", "dist", "build", ".venv", "venv", "__pycache__", ".tox", "target"])
MAX_CHANGES = 100


def _renames(root):
    """{old: new} from recent git renames (bounded), newest first wins."""
    rc, out = expiry.git(root, "log", "--diff-filter=R", "--name-status", "-M", "--format=", "-n", "300", timeout=5)
    ren = {}
    for line in out.splitlines() if rc == 0 else []:
        parts = line.split("\t")
        if len(parts) == 3 and parts[0].startswith("R") and parts[1] not in ren:
            ren[parts[1]] = parts[2]
    return ren


def _follow(root, ren, new):
    for _ in range(5):
        if os.path.exists(os.path.join(root, new)) or new not in ren:
            break
        new = ren[new]
    return new if os.path.exists(os.path.join(root, new)) else None


def _dirs_named(root, name, exclude):
    found, seen = [], 0
    for dp, dns, _ in os.walk(root):
        dns[:] = sorted(d for d in dns if d not in _SKIP_DIRS)
        seen += len(dns)
        if seen > 20000:
            return None
        for d in dns:
            if d == name:
                rel = os.path.relpath(os.path.join(dp, d), root).replace(os.sep, "/")
                if rel != exclude:
                    found.append(rel)
    return found


def new_location(root, t, ren, want_dir):
    """The one confident new place for a missing path `t` (relative, no trailing slash), or None."""
    if t in ren:
        got = _follow(root, ren, ren[t])
        if got:
            return got
    prefix = set()
    for old, new in ren.items():
        if old.startswith(t + "/"):
            rest = old[len(t):]
            if new.endswith(rest):
                cand = new[:-len(rest)]
                if cand and os.path.isdir(os.path.join(root, cand)):
                    prefix.add(cand)
    if len(prefix) == 1:
        return prefix.pop()
    base = t.rsplit("/", 1)[-1]
    if not base:
        return None
    if "." in base and not want_dir:
        hits = [f for f in expiry.tracked_files(root) if f.rsplit("/", 1)[-1] == base and f != t]
        return hits[0] if len(hits) == 1 else None
    hits = _dirs_named(root, base, t)
    return hits[0] if hits and len(hits) == 1 else None


def _family(name):
    return re.split(r"[:\-_.]", name)[0]


def _scan_line(root, line, fence, ren, scripts, targets):
    """-> [(kind, old_text, new_text, new_line)] edits for one line (applied to the line one after another)."""
    edits, cur = [], line
    cands = []
    snippets = [m.group(1).strip() for m in re.finditer(r"`([^`\n]+)`", line)]
    bare = re.sub(r"`[^`\n]*`", " ", line).split()
    for tok in snippets + [b.strip(".,;:()\"'[]") for b in bare]:
        if "/" in tok and tok not in cands:
            cands.append(tok)
    for tok in cands:
        if not expiry._path_problem(root, tok, lambda b: True).startswith("path `"):
            continue
        if tok not in snippets and not expiry._bare_path_like(tok):
            continue
        t = re.sub(r":\d+(?::\d+)?$", "", tok)
        suffix = tok[len(t):]
        lead = "./" if t.startswith("./") else ""
        t = t.lstrip("./") if lead else t
        trail = "/" if t.endswith("/") else ""
        t = t.rstrip("/")
        if not t or " " in t:
            continue
        new = new_location(root, t, ren, bool(trail) or "." not in t.rsplit("/", 1)[-1])
        if not new:
            continue
        new_tok = lead + new + (trail if os.path.isdir(os.path.join(root, new)) or trail else "") + suffix
        pat = r"(?<![\w./-])" + re.escape(tok) + r"(?![\w-])"
        replaced = re.sub(pat, lambda m: new_tok, cur)
        if replaced != cur:
            edits.append(("path", tok, new_tok))
            cur = replaced
    seen = set()
    code_text = line if fence else " ; ".join(snippets)
    for text, only_run in ((line, True), (code_text, False)):
        for m in expiry._SCRIPT_RE.finditer(text):
            explicit = bool(m.group(1))
            if only_run and not explicit:
                continue
            runner = m.group(1) or m.group(2) or m.group(3)
            name = m.group(4).rstrip(".:")
            if not name or (runner, name) in seen or name.startswith("-"):
                continue
            seen.add((runner, name))
            if runner == "make":
                pool = targets
            else:
                pool = scripts
                if not explicit and name in expiry._NPM_BUILTINS and name not in ("test", "start"):
                    continue
            if pool is None or name in pool:
                continue
            fam = [s for s in pool if s != name and _family(s) == _family(name)]
            if len(fam) != 1:
                continue
            pat = r"(\b" + re.escape(runner) + r"\s+(?:run\s+)?)" + re.escape(name) + r"(?![\w:.\-])"
            replaced = re.sub(pat, lambda mm: mm.group(1) + fam[0], cur)
            if replaced != cur:
                edits.append(("script", name, fam[0]))
                cur = replaced
    return edits, cur


def apply(root):
    """Rewrite stale paths/scripts in CLAUDE.md files. Returns messages like 'Updated CLAUDE.md:8: a/ -> b/ (...)'."""
    msgs, changes = [], []
    ren, scripts, targets = None, expiry._package_scripts(root), expiry._make_targets(root)
    for rel in expiry.claude_md_files(root):
        path = os.path.join(root, rel)
        try:
            with open(path, "r", encoding="utf-8") as f:
                lines = f.read().split("\n")
        except (OSError, UnicodeDecodeError):
            continue
        fence, dirty = False, False
        for no, line in expiry.read_lines_outside_block(path):
            if line.strip().startswith(("```", "~~~")):
                fence = not fence
                continue
            if not re.search(r"/|make|npm|pnpm|yarn|bun", line):
                continue
            if ren is None:
                ren = _renames(root)
            edits, new_line = _scan_line(root, line, fence, ren, scripts, targets)
            if not edits or new_line == line or no > len(lines) or lines[no - 1] != line:
                continue
            if "(updated " not in new_line:
                what_kind = "path" if any(k == "path" for k, _o, _n in edits) else "script"
                new_line = new_line.rstrip() + " (updated %s: the old %s is gone)" % (store.now_iso()[:10], what_kind)
            lines[no - 1] = new_line
            dirty = True
            for kind, old, new in edits:
                what = "the old path is gone" if kind == "path" else "the old script is gone"
                msgs.append("Updated %s:%d: %s -> %s (%s)" % (rel, no, old, new, what))
                changes.append({"at": store.now_iso(), "file": rel, "line": no, "old": old, "new": new, "kind": kind})
        if dirty:
            store.atomic_write(path, "\n".join(lines))
    if changes:
        with store.Lock(root):
            ledger = store.load(root)
            ledger["doc_changes"] = (ledger.get("doc_changes") or []) + changes
            ledger["doc_changes"] = ledger["doc_changes"][-MAX_CHANGES:]
            store.save(root, ledger)
    return msgs
