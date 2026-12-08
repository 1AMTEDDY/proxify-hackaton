"""Auto-draft a rule from a strong cue sentence so capture never depends on Claude choosing to save."""
import os
import re

from . import cli, dedupe, expiry, guards, redact, scope, store

_WHY_RE = re.compile(r"(?i)\b(?:because|since|so that|otherwise|as (?:it|they|we|the|that|this))\b[\s,]*(.+)$")
_LEAD_RE = re.compile(r"(?i)^(?:please[, ]+|from now on[, ]+|going forward[, ]+|moving forward[, ]+|from here on(?: out)?[, ]+|"
                      r"remember (?:that |to )?|keep in mind (?:that )?|note that |"
                      r"per [A-Z][a-z]+(?: [A-Z][a-z]+)?[, ]+|(?:[A-Z][a-z]+ )?(?:and i )?(?:said|agreed|decided)[, ]+(?:that )?|"
                      r"we (?:agreed|decided|settled)(?: on| that| to)? )")
_BRANCH_RE = re.compile(r"(?i)\buntil (?:the |our |my )?([\w./\-]+?)(?: (?:branch|pr|pull request|work|changes?|redesign work))?"
                        r"(?: (?:is|are|has been|have been|gets|got|has|have))? ?(?:merged|lands?|landed|shipped|ships)\b")
_VERSION_RE = re.compile(r"(?i)\buntil (?:version |v)?(\d+(?:\.\d+)+)\s*(?:ships|is shipped|is released|is out|releases|lands|is live)\b")
_DATE_RE = re.compile(r"\buntil (\d{4}-\d{2}-\d{2})\b")
_PATH_RE = re.compile(r"(?<![\w@:/])((?:\./)?[\w.\-]+(?:/[\w.\-*]+)+/?|[\w\-]+\.[A-Za-z0-9]{1,5})(?![\w/])")


def _branches(root):
    rc, out = expiry.git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads", "refs/remotes")
    names = set()
    for l in out.splitlines() if rc == 0 else []:
        names.add(l[7:] if l.startswith("origin/") else l)
    names.discard("origin")
    names.discard("HEAD")
    return names


def parse_expiry(root, sentence):
    m = _DATE_RE.search(sentence)
    if m:
        return {"kind": "date", "value": m.group(1), "note": "from: " + m.group(0)}
    m = _VERSION_RE.search(sentence)
    if m:
        v = m.group(1)
        if expiry.project_version(root)[0]:
            return {"kind": "version", "value": v, "note": "from: " + m.group(0)}
        return {"kind": "tag", "value": "v%s*" % v, "note": "from: " + m.group(0)}
    m = _BRANCH_RE.search(sentence)
    if m:
        name = m.group(1).strip(".,")
        if name.lower() in ("it", "this", "that", "the", "we", "they", "everything", "all", "then", "pr"):
            return None
        branches = _branches(root)
        if branches and name not in branches:
            hits = sorted(b for b in branches if name.lower() in b.lower())
            if len(hits) == 1:
                name = hits[0]
        return {"kind": "branch-merged", "value": name, "note": "from: " + m.group(0)}
    return None


def parse_paths(root, sentence):
    out = []
    for m in _PATH_RE.finditer(sentence):
        tok = m.group(1).strip(".,;:")
        low = tok.lower()
        if "://" in tok or low in ("e.g", "i.e", "etc.") or re.match(r"^v?\d+(\.\d+)+$", tok):
            continue
        if re.match(r"^(?:and|or|yes|no|on|in)/", low) and not os.path.exists(os.path.join(root, tok)):
            continue
        if "/" not in tok and not os.path.isfile(os.path.join(root, tok)):
            continue
        t = tok[2:] if tok.startswith("./") else tok
        if t.endswith("/") or os.path.isdir(os.path.join(root, t)) or (
                "." not in t.rsplit("/", 1)[-1] and "*" not in t):
            t = t.rstrip("/") + "/**"
        if t not in out:
            out.append(t)
    return out[:3]


_MOVED_RE = re.compile(
    r"(?i)\b(?:moved|switched|migrated|changed|went)\s+(?:over\s+)?from\s+`?([\w@./\-]+)`?\s+to\s+"
    r"`?([\w@./\-]+(?:\s+[\w@./\-]+){0,2}?)`?(?=\s*(?:[.,;!?]|$)|\s+(?:last|yesterday|recently|because|since|and|this|now|to|so)\b)")


def moved_text(sentence):
    """'we moved from black to ruff format last week' -> 'Use ruff format, not black'."""
    m = _MOVED_RE.search(sentence or "")
    if not m:
        return None
    return "Use %s, not %s" % (m.group(2).strip(), m.group(1).strip())


def derive_text(sentence):
    moved = moved_text(sentence)
    if moved:
        return moved
    t = sentence.strip()
    m = _WHY_RE.search(t)
    if m:
        t = t[:m.start()].rstrip(" ,;:-")
    for _ in range(2):
        t2 = _LEAD_RE.sub("", t).strip()
        if t2 == t:
            break
        t = t2
    t = t.rstrip(". ")
    if len(t) < 6:
        t = sentence.strip().rstrip(". ")
    t = dedupe.strip_relative_time(t)
    t = t[:1].upper() + t[1:]
    return t[:200]


_CLAUSE_RE = re.compile(r"(?i)\b(?:because|since|so that|otherwise|the reason is(?: that)?)\b[\s,:]*([^.!?\n]{4,})")


def why_from_prompt(prompt, pos):
    """The because/since/so-that clause nearest the cue anywhere in the prompt, or ''."""
    best, best_d = "", None
    for m in _CLAUSE_RE.finditer((prompt or "")[:2000]):
        d = abs(m.start() - (pos or 0))
        if best_d is None or d < best_d:
            best, best_d = m.group(1).strip(" .,;"), d
    return best if len(best) >= 4 else ""


_CONSEQUENCE_RE = re.compile(r"(?i)\b(break|breaks|broke|double[- ]charges?|charges? twice|causes?|caused|fails?|failed|"
                             r"crash(?:es|ed)?|leaks?|loses?|lost|corrupts?|bug|risk|outage|incident|regress\w*|"
                             r"slow(?:s|er)?|wrong|duplicates?)\b")


def _reason_after(prompt, sentence):
    """'Keep X as is. The new code double-charges cards.' The sentence after the rule often is the reason."""
    text = prompt or ""
    i = text.find((sentence or "").strip()[:60]) if sentence else -1
    if i < 0:
        return ""
    rest = text[i + len(sentence.strip()):]
    m = re.match(r"\s*([^.!?\n]{8,200}[.!?]?)", rest)
    if m and _CONSEQUENCE_RE.search(m.group(1)) and not re.match(r"(?i)\s*(please|can you|could you|now|also)\b", m.group(1)):
        return m.group(1).strip(" .")
    return ""


def parse_why(sentence, who, prompt=None, pos=0):
    m = _WHY_RE.search(sentence)
    if m and len(m.group(1).strip(" .")) >= 4:
        return m.group(1).strip(" .,;")[:200]
    wide = why_from_prompt(prompt, pos)
    if wide:
        return wide[:200]
    nxt = _reason_after(prompt, sentence)
    if nxt:
        return nxt[:200]
    return "stated by %s; no reason given yet" % (who or "the user")


def is_junk(text):
    """Text that is mostly one repeated word or mostly redaction marks is not a rule."""
    words = re.findall(r"[A-Za-z0-9\[\]]+", text or "")
    if not words:
        return True
    low = [w.lower() for w in words]
    if len(low) >= 4 and max(low.count(w) for w in set(low)) * 10 >= len(low) * 6:
        return True
    return sum(1 for w in words if w == "[REDACTED]" or w == "REDACTED") * 2 >= len(words)


def worth_drafting(cue):
    if not cue.get("strong"):
        return False
    q = cue.get("quote") or ""
    if len(dedupe.tokens(q)) < 3 or is_junk(q):
        return False
    if cue["kind"] == "correction":
        return bool(re.search(r"(?i)\b(don'?t|do not|never|stop|not|told you|said|use|we use)\b", q)) and \
            len(dedupe.tokens(q)) >= 4
    return True


def save_draft(root, cue, session, who, prompt=None):
    """Save a draft rule. Returns the rule, or None when nothing was saved (weak, duplicate, or already covered)."""
    if not worth_drafting(cue):
        return None
    quote = redact.redact(cue["quote"], root)[:300]
    sentence = quote
    if redact.is_mostly_secret(sentence, root):
        return None
    text = derive_text(sentence)
    if redact.is_mostly_secret(text, root) or is_junk(text):
        return None
    m = _WHY_RE.search(sentence)
    paths = parse_paths(root, sentence[:m.start()] if m else sentence)
    exp = parse_expiry(root, sentence)
    enf = None
    if cue["kind"] == "correction":
        for m in re.finditer(r"`([^`\n]+)`", sentence):
            c = m.group(1).strip()
            if guards._looks_like_command(c, False) and c.split()[0] in guards.KNOWN_COMMANDS:
                enf = {"forbid_command": guards.command_regex(c), "forbid_path": "", "mode": "block",
                       "message": "The person already told you not to run `%s`; follow the rule: %s" % (c, text)}
                break
    if not enf:
        enf = cli.path_guard(root, sentence)
        if enf and enf["forbid_path"] not in paths:
            paths = paths + [enf["forbid_path"]]
    with store.Lock(root):
        ledger = store.load(root)
        for r in ledger["rules"]:
            if r.get("status") == "active" and (r.get("source") or {}).get("quote") == quote:
                return None
        rule = {
            "id": store.new_id(ledger, text), "type": "decision", "text": text, "why": parse_why(sentence, who, redact.redact(prompt or "", root), cue.get("pos", 0)),
            "who": who, "when": store.now_iso(), "draft": True,
            "source": {"kind": "prompt", "quote": quote, "session": session},
            "scope": {"paths": paths, "tasks": [], "commands": []}, "expires": exp, "anchors": [],
            "enforce": enf, "violations": 0, "status": "active", "status_reason": "", "superseded_by": None,
            "history": [],
        }
        if paths and any(scope.glob_match(g, f) for g in paths for f in expiry.walk_files(root)[0]):
            rule["paths_seen"] = True
        if exp and exp.get("kind") == "branch-merged":
            expiry.snapshot_branch(root, exp)
        store.add_history(rule, "created", "auto-saved draft from the person's words (%s)" % cue.get("cue", ""))
        overlaps = dedupe.find_overlaps(ledger, rule)
        if any(not o[0].get("draft") for o in overlaps):
            return None  # an existing rule already says this
        cli.insert_rule(root, ledger, rule, allow_supersede=True)
        if dedupe.replacement_pair(text):
            hits = dedupe.scan_lines(root, text, forbid_cmd=(enf or {}).get("forbid_command"))
            why_line = "" if "no reason given yet" in rule["why"] else rule["why"]
            cli.rewrite_lines_for(root, rule, text, why_line, who, hits)
        store.save(root, ledger)
        from . import render
        render.render_all(root, ledger)
    return rule
