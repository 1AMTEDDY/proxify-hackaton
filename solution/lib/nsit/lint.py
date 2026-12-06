"""Lint one instruction file (CLAUDE.md or .claude/rules/*.md): duplicates, contradictions, stale lines."""
import os
import re

from . import dedupe, expiry, store

MAX_LINES = 250


def lint_file(root, rel, ledger=None):
    """Short human findings for the lines of `rel` outside the managed block."""
    path = os.path.join(root, rel)
    lines = [(n, l) for n, l in expiry.read_lines_outside_block(path) if _content(l)][:MAX_LINES]
    out, seen = [], {}
    infos = []
    for no, line in lines:
        key = " ".join(re.findall(r"\w+", line.lower()))
        if key in seen:
            out.append('%s:%d repeats line %d: "%s". Delete one.' % (rel, no, seen[key], _t(line)))
            continue
        seen[key] = no
        infos.append((no, line, dedupe.tokset(line), dedupe.polarity(line), dedupe.subject_tokens(line)))
    for i in range(len(infos)):
        for j in range(i + 1, len(infos)):
            a, b = infos[i], infos[j]
            if a[3] and b[3] and a[3] != b[3] and dedupe.jaccard(a[4], b[4]) >= 0.5:
                out.append('%s:%d contradicts line %d: "%s" vs "%s". Keep one.' % (rel, b[0], a[0], _t(a[1]), _t(b[1])))
            elif dedupe.soft_jaccard(a[2], b[2]) >= 0.7 and not _differ_by_identifier(a[1], b[1]):
                out.append('%s:%d nearly duplicates line %d: "%s". Merge them.' % (rel, b[0], a[0], _t(b[1])))
    if ledger:
        for r in store.active_rules(ledger):
            if (r.get("source") or {}).get("kind") == "claude-md":
                continue
            for h in dedupe.scan_lines(root, r.get("text", ""), (r.get("enforce") or {}).get("forbid_command")):
                if h["file"] == rel:
                    out.append('%s:%d "%s" %s rule %s. Update or remove the line.' % (rel, h["line"], _t(h["text"]), h["reason"], r["id"]))
    if rel.endswith("CLAUDE.md") or rel.endswith("CLAUDE.local.md"):
        for it in expiry.scan_stale_references(root):
            if it["file"] == rel:
                out.append('%s:%d possibly stale, update or remove this line: "%s" -> %s' %
                           (rel, it["line"], _t(it["text"]), "; ".join(it["problems"])))
    uniq = []
    for f in out:
        if f not in uniq:
            uniq.append(f)
    return uniq


def _differ_by_identifier(a, b):
    """One differing number, path or `code` token makes two lines different rules, not paraphrases."""
    ids = dedupe._identifier_tokens(a) | dedupe._identifier_tokens(b)
    return bool((dedupe.tokset(a) ^ dedupe.tokset(b)) & ids)


def _content(line):
    t = line.strip()
    if not t or t.startswith(("#", "```", "---", "<!--", "~~~")):
        return False
    return len(t.split()) >= 3


def _t(s, n=70):
    s = " ".join(s.split())
    return s if len(s) <= n else s[:n - 3] + "..."


def is_instruction_file(root, path):
    """Project-relative path when `path` is CLAUDE.md / CLAUDE.local.md / .claude/rules/*.md (not ours)."""
    from . import scope
    rel = scope.rel_path(root, path)
    if rel.startswith("/") or rel.startswith(".."):
        return ""
    base = os.path.basename(rel)
    if base in ("CLAUDE.md", "CLAUDE.local.md"):
        return rel
    if rel.startswith(".claude/rules/") and rel.endswith(".md") and not base.startswith("nsit-"):
        return rel
    return ""
