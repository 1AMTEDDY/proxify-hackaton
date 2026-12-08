"""Deterministic renders: CLAUDE.md managed block, .claude/rules/nsit-*.md, .claude/nsit/RULES.md."""
import os
import re

from . import expiry, scope, store

BEGIN, END = expiry.BEGIN, expiry.END
HEADER = "## Project memory (kept by never-say-it-twice)"
BLOCK_CAP = 15
WHY_CAP = 160
STATUS_ORDER = ["active", "expired", "stale", "superseded", "retired"]


def _one(s, n=None):
    s = " ".join(str(s or "").split())
    if n and len(s) > n:
        cut = s[:n - 3]
        if s[n - 3:n - 2] not in (" ", "") and " " in cut and len(cut) - cut.rfind(" ") <= 25:
            cut = cut[:cut.rfind(" ")]  # never mid-word
        s = cut.rstrip(" ,;:-") + "..."
    return s


def expiry_text(r):
    e = r.get("expires")
    if not e:
        return ""
    k, v = e.get("kind"), e.get("value")
    return {"branch-merged": "branch %s is merged", "tag": "tag %s exists", "version": "version %s ships (project version or release tag)",
            "date": "date %s", "file-exists": "%s exists", "file-missing": "%s is gone"}.get(k, "%s") % v \
        if k != "manual" else "manual"


def rule_line(r):
    meta = ["why: %s" % _one(r.get("why"), WHY_CAP), "%s, %s" % (r.get("who") or "the user", (r.get("when") or "")[:10])]
    ex = expiry_text(r)
    if ex:
        meta.append("until %s" % ex)
    return "- %s (%s) [%s]" % (_one(r.get("text")), "; ".join(meta), r.get("id"))


def _is_lesson_line(r):
    p, t, c = scope.scope_of(r)
    return r.get("type") == "lesson" and not p and not t and bool(c)


def _already_said(outside_lines, r):
    from . import dedupe
    if r.get("rewrote"):
        return True  # the rule was written into the person's own line, in place
    rt = dedupe.tokset(r.get("text", ""))
    if len(rt) < 2:
        return False
    return any(dedupe.jaccard(rt, dedupe.tokset(l)) >= 0.7 for l in outside_lines)


def managed_block(ledger, outside_lines=()):
    cands = [r for r in store.active_rules(ledger)
             if (r.get("source") or {}).get("kind") != "claude-md"
             and (scope.is_global(r) or _is_lesson_line(r))
             and not _already_said(outside_lines, r)]
    # newest and most-violated first when we have to cut
    ranked = sorted(cands, key=lambda r: (-int(r.get("violations") or 0), r.get("when") or "", r.get("id")),
                    reverse=False)
    ranked = sorted(ranked, key=lambda r: (int(r.get("violations") or 0), r.get("when") or ""), reverse=True)
    keep = ranked[:BLOCK_CAP]
    if not keep:
        return ""
    keep_ids = set(r["id"] for r in keep)
    glob = sorted([r for r in cands if r["id"] in keep_ids and not _is_lesson_line(r)],
                  key=lambda r: (r.get("when") or "", r.get("id")))
    lessons = sorted([r for r in cands if r["id"] in keep_ids and _is_lesson_line(r)],
                     key=lambda r: (r.get("when") or "", r.get("id")))
    lines = [BEGIN, HEADER,
             "Full list with sources and history: .claude/nsit/RULES.md. Scoped rules load only where they apply."]
    for r in glob:
        lines.append(rule_line(r))
    if lessons:
        lines.append("### How this project really works")
        for r in lessons:
            lines.append(rule_line(r))
    if len(cands) > len(keep):
        lines.append("- ... %d more in .claude/nsit/RULES.md" % (len(cands) - len(keep)))
    lines.append(END)
    return "\n".join(lines)


def _split_block(text):
    """-> (before, block_or_None, after)."""
    i = text.find(BEGIN)
    j = text.find(END)
    if i == -1 or j == -1 or j < i:
        return text, None, ""
    return text[:i], text[i:j + len(END)], text[j + len(END):]


def render_claude_md(root, ledger):
    """Returns (changed: bool). Creates/updates/removes only the managed block."""
    path = os.path.join(root, "CLAUDE.md")
    try:
        with open(path, "r", encoding="utf-8") as f:
            text = f.read()
        exists = True
    except (OSError, UnicodeDecodeError):
        text, exists = "", False
    before, old, after = _split_block(text)
    outside = [l for l in (before + after).split("\n") if l.strip() and not l.startswith("#")]
    block = managed_block(ledger, outside)
    if block:
        if old is not None:
            new = before + block + after
        elif not text.strip():
            new = block + "\n"
        else:
            new = text.rstrip("\n") + "\n\n" + block + "\n"
    else:
        if old is None:
            return False
        new = (before.rstrip("\n") + ("\n" + after.lstrip("\n") if after.strip() else "\n")) if before.strip() \
            else after.lstrip("\n")
        if not new.strip():
            try:
                os.unlink(path)
            except OSError:
                pass
            return True
    if exists and new == text:
        return False
    store.atomic_write(path, new)
    return True


def _yaml_quote(p):
    """A double-quoted YAML scalar on one line. json.dumps escapes quotes, backslashes and control characters,
    so a path can never end the frontmatter early."""
    import json
    return json.dumps(" ".join(str(p).split()), ensure_ascii=True)


def rule_filename(r):
    slug = re.sub(r"^r-", "", r.get("id", "rule"))
    return "nsit-%s.md" % re.sub(r"[^a-z0-9\-]", "-", slug.lower())


def _root_claude_md_lines(root):
    out = []
    for name in ("CLAUDE.md", "CLAUDE.local.md", os.path.join(".claude", "CLAUDE.md")):
        try:
            with open(os.path.join(root, name), "r", encoding="utf-8") as f:
                text = f.read()
        except (OSError, UnicodeDecodeError):
            continue
        before, _, after = _split_block(text)
        out += [l for l in (before + after).split("\n") if l.strip() and not l.startswith("#")]
    return out


def said_in_claude_md(lines, r):
    """True when the person's own CLAUDE.md line already carries this rule, so it needs no second copy."""
    from . import dedupe
    if _already_said(lines, r):
        return True
    rt = dedupe.tokset(r.get("text", ""))
    if len(rt) >= 2 and any(dedupe.soft_jaccard(rt, dedupe.tokset(l)) >= 0.5 for l in lines):
        return True
    globs = list(scope.scope_of(r)[0]) + [(r.get("enforce") or {}).get("forbid_path") or ""]
    for g in globs:
        base = g.replace("/**", "").rstrip("*/").lower()
        if base and "/" in base and any(base in l.lower() and dedupe.NEG_RE.search(l) for l in lines):
            return True
    return False


def render_rules_files(root, ledger):
    rd = os.path.join(root, ".claude", "rules")
    wanted = {}
    said = _root_claude_md_lines(root)
    for r in sorted(store.active_rules(ledger), key=lambda r: r.get("id")):
        paths = scope.scope_of(r)[0]
        if not paths:
            continue
        if said and (r.get("source") or {}).get("kind") != "claude-md" and said_in_claude_md(said, r):
            continue
        body = ["---", "paths:"] + ["  - %s" % _yaml_quote(p) for p in paths] + ["---", "",
                "# Project rule (kept by never-say-it-twice)", "", rule_line(r), ""]
        wanted[rule_filename(r)] = "\n".join(body)
    changed = False
    if wanted:
        os.makedirs(rd, exist_ok=True)
    for name, text in sorted(wanted.items()):
        changed |= store.write_if_changed(os.path.join(rd, name), text)
    if os.path.isdir(rd):
        for name in sorted(os.listdir(rd)):
            if name.startswith("nsit-") and name.endswith(".md") and name not in wanted:
                try:
                    os.unlink(os.path.join(rd, name))
                    changed = True
                except OSError:
                    pass
        try:
            if not os.listdir(rd):
                os.rmdir(rd)
        except OSError:
            pass
    return changed


def _rule_section(r):
    src = r.get("source") or {}
    enf = r.get("enforce")
    out = ["### %s" % r.get("id"), "",
           "- **Rule:** %s" % _one(r.get("text")),
           "- **Type:** %s" % r.get("type"),
           "- **Why:** %s" % _one(r.get("why")),
           "- **Who:** %s" % (r.get("who") or "the user"),
           "- **When:** %s" % r.get("when"),
           "- **Source:** %s%s" % (src.get("kind") or "manual",
                                    (' (session %s)' % src.get("session")) if src.get("session") else ""),
           '- **Quote:** "%s"' % _one(src.get("quote")) if src.get("quote") else "- **Quote:** (none recorded)",
           "- **Applies to:** %s" % scope.describe_scope(r),
           "- **Expires:** %s" % (expiry_text(r) or "never"),
           ]
    if r.get("anchors"):
        out.append("- **Anchors:** %s" % ", ".join(r["anchors"]))
    if enf:
        bits = []
        if enf.get("forbid_command"):
            bits.append("forbid command `%s`" % enf["forbid_command"])
        if enf.get("forbid_path"):
            bits.append("forbid path `%s`" % enf["forbid_path"])
        bits.append("mode: %s" % enf.get("mode"))
        if enf.get("message"):
            bits.append("do instead: %s" % _one(enf["message"], 160))
        out.append("- **Enforcement:** %s" % "; ".join(bits))
    else:
        out.append("- **Enforcement:** none (reminder only)")
    if r.get("draft"):
        out.append("- **Draft:** yes (saved automatically from the person's words; refine with `nsit add --replaces`)")
    out.append("- **Violations:** %d" % int(r.get("violations") or 0))
    if r.get("status") != "active":
        out.append("- **Status:** %s - %s" % (r.get("status"), _one(r.get("status_reason"))))
    if r.get("superseded_by"):
        out.append("- **Superseded by:** %s" % r["superseded_by"])
    hist = r.get("history") or []
    if hist:
        out.append("- **History:**")
        for h in hist:
            out.append("  - %s %s: %s" % (h.get("at"), h.get("event"), _one(h.get("detail"), 240)))
    out.append("")
    return out


def rules_md(ledger):
    lines = ["# Project rules (kept by never-say-it-twice)", "",
             "Generated from `.claude/nsit/ledger.json`. Do not edit by hand; use the `nsit` CLI.", ""]
    rules = ledger["rules"]
    if not rules:
        lines += ["No rules recorded yet.", ""]
    active = sorted([r for r in rules if r.get("status") == "active"], key=lambda r: (r.get("when") or "", r.get("id")))
    if active:
        lines += ["## Active (%d)" % len(active), ""]
        for r in active:
            lines += _rule_section(r)
    past = sorted([r for r in rules if r.get("status") in STATUS_ORDER and r.get("status") != "active"],
                  key=lambda r: (STATUS_ORDER.index(r.get("status")), r.get("when") or "", r.get("id")))
    if past:
        lines += ["## History (%d)" % len(past), "",
                  "Rules that no longer apply. Full detail is in `.claude/nsit/ledger.json`.", ""]
        for r in past:
            why = _one(r.get("status_reason"), 120)
            by = (", by %s" % r["superseded_by"]) if r.get("superseded_by") and r["superseded_by"] not in why else ""
            lines.append("- %s: %s (%s%s%s)" % (r.get("id"), _one(r.get("text"), 100), r.get("status"),
                                                (": " + why) if why else "", by))
        lines.append("")
    changes = ledger.get("doc_changes") or []
    if changes:
        lines += ["## Changes made to instruction files (%d)" % len(changes), ""]
        for ch in changes:
            lines.append("- %s %s:%s %s: `%s` -> `%s`" % ((ch.get("at") or "")[:10], ch.get("file"), ch.get("line"),
                                                         ch.get("kind"), ch.get("old"), ch.get("new")))
        lines.append("")
    others = [r for r in rules if r.get("status") not in STATUS_ORDER]
    if others:
        lines += ["## Other (%d)" % len(others), ""]
        for r in others:
            lines += _rule_section(r)
    return "\n".join(lines).rstrip("\n") + "\n"


def render_all(root, ledger):
    """Render everything. Returns dict of which outputs changed."""
    res = {}
    if ledger["rules"] or ledger.get("doc_changes") or os.path.exists(store.rules_md_path(root)):
        from . import redact
        res["rules_md"] = store.write_if_changed(store.rules_md_path(root), redact.redact(rules_md(ledger), root))
    res["claude_md"] = render_claude_md(root, ledger)
    res["rules_files"] = render_rules_files(root, ledger)
    return res
