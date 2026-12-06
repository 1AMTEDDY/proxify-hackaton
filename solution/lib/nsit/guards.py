"""Guards: rules with enforce patterns, watch-guards imported from CLAUDE.md, and evaluation."""
import re

from . import expiry, scope, store

KNOWN_COMMANDS = set("""npm npx pnpm yarn bun bunx pip pip3 pipx poetry uv pipenv conda git rm sudo curl wget docker
docker-compose podman make cmake python python3 node deno cargo go gradle mvn brew apt apt-get yum dnf kubectl helm
terraform ansible chmod chown dd eval ssh scp rsync mv cp kill pkill killall jest vitest mocha eslint prettier tsc
webpack vite pytest ruff black flake8 mypy rake bundle gem composer php ruby rustc dotnet nuget swift xcodebuild
pod flutter dart aws gcloud az heroku vercel netlify supabase prisma drizzle knex sequelize alembic psql mysql
redis-cli mongo sed awk find xargs tar unzip nano vim""".split())

_NEG_VERBS = (r"(?:never|don'?t|do not|dont|must not|should not|shouldn'?t|mustn'?t|avoid|stop|no)\s+"
              r"(?:ever\s+)?(?:run(?:ning)?|use|using|execute|executing|call|calling|invoke|invoking)\s+")
_NEVER_RE = re.compile(r"(?i)\b" + _NEG_VERBS + r"`([^`\n]+)`")
_INSTEAD_RE = re.compile(r"(?i)\b(?:use|run|prefer|using)\s+`([^`\n]+)`\s*(?:,\s*)?(?:instead of|rather than|over|not|and not|never)\s+`([^`\n]+)`")
_NOT_RE = re.compile(r"(?i)\buse\s+`([^`\n]+)`\s*,?\s*(?:but\s+)?(?:not|never)\s+`([^`\n]+)`")


_FLAG_ALIASES = {"--force": "f", "--recursive": "r", "--verbose": "v", "--yes": "y"}


def command_regex(cmd):
    """Segment-anchored regex for a literal command like `git push --force`.

    Leading words stay in order; flags may come anywhere after them (and `--force` also matches `-f`).
    """
    toks = cmd.split()
    words, flags = [], []
    for t in toks:
        (flags if t.startswith("-") and not words == [] else words).append(t)
    if not words:
        words, flags = toks, []
    look = ""
    for f in flags:
        letter = _FLAG_ALIASES.get(f)
        if f.startswith("--") and "=" not in f:
            alts = [re.escape(f)]
            if letter:
                alts.append(r"-[A-Za-z]*%s[A-Za-z]*" % letter)
            look += r"(?=.*\s(?:%s)(?:\s|=|$))" % "|".join(alts)
        elif re.match(r"^-[A-Za-z]{1,6}$", f):
            for ch in f[1:]:
                look += r"(?=.*\s-[A-Za-z]*%s[A-Za-z]*(?:\s|$))" % ch
        else:
            look += r"(?=.*\s%s(?:\s|$))" % re.escape(f)
    return "^" + look + r"\s+".join(re.escape(t) for t in words) + r"(?=\s|$)"


def exact_regex(cmd):
    """Regex matching exactly this command line (whitespace-flexible), nothing longer."""
    return "^" + r"\s+".join(re.escape(t) for t in cmd.split()) + r"\s*$"


def _alternative_in(clean, cmd):
    """'We use pnpm.' / 'use pnpm install instead' next to a prohibition -> 'pnpm'."""
    for m in re.finditer(r"(?i)\b(?:we use|use|using|prefer|run)\s+`?([A-Za-z][\w.\-]*(?: [\w.\-]+){0,2})`?", clean):
        alt = m.group(1).strip().rstrip(".,;:")
        if alt.split()[0].lower() not in ("the", "a", "an", "this", "that", "it", "any", "only", "caution", "care") \
                and alt != cmd:
            return alt
    return None


def _looks_like_command(cmd, verb_is_run):
    cmd = cmd.strip()
    if not cmd or len(cmd) > 80 or re.search(r"[<>{}]", cmd):
        return False
    if re.match(r"^[./~]", cmd) and "/" in cmd and not verb_is_run:
        return False
    first = cmd.split()[0]
    if not re.match(r"^[A-Za-z][\w.\-]*$", first):
        return False
    if first in KNOWN_COMMANDS:
        return True
    if verb_is_run:
        return True
    return len(cmd.split()) >= 2 and first.islower()


def _clean_line(line):
    t = line.strip()
    t = re.sub(r"^[-*+]\s+|^\d+[.)]\s+", "", t)
    return " ".join(t.split())


def _why_of(clean):
    m = re.search(r"(?i)\b(?:because|since|as it|so that|otherwise)\b(.*)$", clean)
    if m and len(m.group(1).strip()) > 8:
        return m.group(1).strip(" .:,;-")[:200]
    return clean[:200]


def extract_from_text(lines):
    """[(lineno, clean_line, forbidden_cmd, alternative_or_None)] from (no, text) pairs."""
    found = []
    for no, line in lines:
        clean = _clean_line(line)
        if not clean or clean.startswith("#"):
            continue
        hit = None
        m = _INSTEAD_RE.search(clean) or _NOT_RE.search(clean)
        if m:
            a, b = m.group(1).strip(), m.group(2).strip()
            if _looks_like_command(b, False) and (b.split()[0] in KNOWN_COMMANDS or a.split()[0] in KNOWN_COMMANDS):
                hit = (b, a)
        if not hit:
            for m in _NEVER_RE.finditer(clean):
                verb_is_run = bool(re.search(r"(?i)\brun(?:ning)?\s+$", clean[:m.start(1) - 1]))
                if _looks_like_command(m.group(1), verb_is_run):
                    hit = (m.group(1).strip(), None)
                    break
        if hit:
            found.append((no, clean, hit[0], hit[1]))
    return found


def import_claude_md_guards(root, ledger):
    """Create/retire watch guards from CLAUDE.md lines. Returns list of changes (strings)."""
    changes = []
    present = {}
    for rel in expiry.claude_md_files(root):
        lines = expiry.read_lines_outside_block(root + "/" + rel)
        for no, clean, cmd, alt in extract_from_text(lines):
            present[command_regex(cmd)] = (rel, no, clean, cmd, alt)
    by_pat = {}
    for r in ledger["rules"]:
        if (r.get("source") or {}).get("kind") == "claude-md" and r.get("enforce"):
            by_pat[r["enforce"].get("forbid_command")] = r
    for pat, (rel, no, clean, cmd, alt) in sorted(present.items()):
        if pat in by_pat:
            continue
        alt = alt or _alternative_in(clean, cmd)
        msg = ("Use `%s` instead of `%s`." % (alt, cmd)) if alt else ("Do not run `%s`; follow the rule in %s." % (cmd, rel))
        rule = {
            "id": store.new_id(ledger, clean),
            "type": "guard",
            "text": clean,
            "why": _why_of(clean),
            "who": "CLAUDE.md",
            "when": store.now_iso(),
            "source": {"kind": "claude-md", "quote": clean[:300], "session": "", "file": "%s:%d" % (rel, no)},
            "scope": {"paths": [], "tasks": [], "commands": []},
            "expires": None,
            "anchors": [],
            "enforce": {"forbid_command": pat, "forbid_path": "", "mode": "block", "message": msg},
            "violations": 0,
            "status": "active",
            "status_reason": "",
            "superseded_by": None,
            "history": [],
        }
        store.add_history(rule, "imported", "watch guard imported from %s line %d" % (rel, no))
        ledger["rules"].append(rule)
        changes.append("watching `%s` (from %s:%d)" % (cmd, rel, no))
    for pat, r in sorted(by_pat.items(), key=lambda kv: kv[1]["id"]):
        if r.get("status") == "active" and pat not in present:
            r["status"] = "retired"
            r["status_reason"] = "the line was removed from CLAUDE.md"
            store.add_history(r, "retired", r["status_reason"])
            changes.append("stopped watching %s (line gone from CLAUDE.md)" % r["id"])
    return changes


# --------------------------------------------------------------- evaluation

def _ago(when):
    return (when or "")[:10]


def deny_reason(rule, what):
    enf = rule.get("enforce") or {}
    src = rule.get("source") or {}
    bits = ['Blocked: %s breaks project rule [%s]: "%s".' % (what, rule["id"], rule.get("text", ""))]
    bits.append("Why: %s." % (rule.get("why") or "not recorded").rstrip("."))
    bits.append(_who_when(rule, src))
    right = enf.get("message") or ("Follow the rule: %s" % rule.get("text", ""))
    bits.append("Do it right: %s" % right)
    bits.append("If this rule is outdated, ask the user, then run `nsit retire %s --reason ...`." % rule["id"])
    return " ".join(bits)


def _who_when(rule, src):
    if src.get("kind") == "claude-md":
        return "Written in %s." % (src.get("file") or "CLAUDE.md")
    q = (' ("%s")' % src["quote"][:160]) if src.get("quote") else ""
    return "Agreed by %s on %s%s." % (rule.get("who") or "the user", _ago(rule.get("when")), q)


def warn_text(rule, what):
    enf = rule.get("enforce") or {}
    return ("Project rule [%s] was just broken (%s): \"%s\" Why: %s. %s Do it right: %s "
            "This is the warning; the next violation is blocked." %
            (rule["id"], what, rule.get("text", ""), (rule.get("why") or "").rstrip("."),
             _who_when(rule, rule.get("source") or {}), enf.get("message") or rule.get("text", "")))


def evaluate_bash(ledger, command):
    """-> list of (rule, matched_segment) whose forbid_command matches the command."""
    if not command or scope.is_nsit_cli(command):
        return []
    segs = scope.command_segments(command)
    hits = []
    for r in ledger["rules"]:
        if r.get("status") != "active":
            continue
        pat = (r.get("enforce") or {}).get("forbid_command")
        if not pat:
            continue
        try:
            rx = re.compile(pat)
        except re.error:
            continue
        for sg in segs:
            if rx.search(sg):
                hits.append((r, sg))
                break
    return hits


def evaluate_path(ledger, root, file_path):
    rel = scope.rel_path(root, file_path)
    hits = []
    for r in ledger["rules"]:
        if r.get("status") != "active":
            continue
        g = (r.get("enforce") or {}).get("forbid_path")
        if g and scope.glob_match(g, rel):
            hits.append((r, rel))
    return hits


def apply_violation(rule):
    """Record a violation. Returns 'deny' or 'warn'. Mutates the rule (escalates warn -> block)."""
    enf = rule["enforce"]
    prior = int(rule.get("violations") or 0)
    rule["violations"] = prior + 1
    if enf.get("mode") == "block":
        store.add_history(rule, "blocked", "violation #%d blocked" % rule["violations"])
        return "deny"
    if prior >= 1:
        enf["mode"] = "block"
        store.add_history(rule, "escalated", "warn -> block after repeated violation #%d" % rule["violations"])
        return "deny"
    store.add_history(rule, "violation", "first violation allowed with a warning")
    return "warn"
