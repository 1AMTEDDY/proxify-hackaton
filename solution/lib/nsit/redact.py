"""Secret redaction and detection. Every string nsit persists goes through here first."""
import os
import re

PLACEHOLDER = "[REDACTED]"

# Full-match token patterns: the whole match is replaced.
_TOKEN_PATTERNS = [
    r"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|$)",
    r"sk-(?:ant-|proj-|live-|test-)?[A-Za-z0-9_\-]{16,}",
    r"gh[pousr]_[A-Za-z0-9]{20,}",
    r"github_pat_[A-Za-z0-9_]{20,}",
    r"npm_[A-Za-z0-9]{20,}",
    r"\b(?:AKIA|ASIA|AGPA|AIDA|AROA)[A-Z0-9]{12,}\b",
    r"\bxox[abprs]-[A-Za-z0-9\-]{10,}",
    r"\bAIza[0-9A-Za-z_\-]{30,}",
    r"\bglpat-[A-Za-z0-9_\-]{16,}",
    r"\b(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{16,}",
    r"\beyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{6,}",
    r"\b(?i:bearer)\s+[A-Za-z0-9._~+/=\-]{12,}",
]
_TOKEN_RE = re.compile("|".join("(?:%s)" % p for p in _TOKEN_PATTERNS))

# scheme://user:password@host  -> keep scheme/user/host
_URL_CRED_RE = re.compile(r"(\b[a-zA-Z][a-zA-Z0-9+.\-]*://[^\s:/@]+:)([^\s@/]+)(@)")

# NAME=value / NAME: value where NAME mentions a secret word: keep key, redact value.
_KV_RE = re.compile(
    r"""(?ix)
    ( [A-Za-z0-9_.\-]*
      (?:password|passwd|passphrase|secret|token|api[_-]?key|apikey|access[_-]?key|private[_-]?key|auth[_-]?key|client[_-]?secret|credential)
      [A-Za-z0-9_.\-]* ["']? \s* [:=] \s* )
    ( "[^"\n]*" | '[^'\n]*' | [^\s"',;]+ )
    """
)

# "the password is hunter2" / "key: Zx81..." prose shapes
_SAYS_RE = re.compile(r"(?i)\b((?:pass(?:word|wd|phrase)|secret|token|api[ _-]?key|access[ _-]?key|private[ _-]?key|key)"
                      r"\s*(?:is|was|=|:)\s*)([^\s\"',;]{4,})")

# curl -u user:pass / --user user:pass
_USERPASS_RE = re.compile(r"((?:^|\s)(?:-u|--user)[ =]['\"]?[^\s:'\"]+:)([^\s'\"]{3,})")

_HEX_RE = re.compile(r"(?<![A-Za-z0-9])[0-9a-fA-F]{32,}(?![A-Za-z0-9])")
_B64_RE = re.compile(r"(?<![A-Za-z0-9+/_=\-])[A-Za-z0-9+/_\-=]{32,}(?![A-Za-z0-9+/_=\-])")

_BORING_ENV_VALUES = {
    "development", "production", "localhost", "staging", "testing", "false", "true", "default",
    "undefined", "password",
}

_env_cache = {}


def _is_high_entropy(tok):
    if not (re.search(r"[A-Z]", tok) and re.search(r"[a-z]", tok) and re.search(r"[0-9]", tok)):
        return False
    # filenames/paths with many separators are not secrets
    if tok.count("/") >= 2 and "=" not in tok:
        return False
    return True


def env_values(root):
    """Values found in .env* files at the project root (read only to redact them)."""
    if not root:
        return []
    try:
        names = sorted(n for n in os.listdir(root) if n == ".env" or n.startswith(".env."))
    except OSError:
        return []
    sig = []
    for n in names:
        try:
            st = os.stat(os.path.join(root, n))
            sig.append((n, st.st_mtime_ns if hasattr(st, "st_mtime_ns") else st.st_mtime, st.st_size))
        except OSError:
            pass
    key = (root, tuple(sig))
    if key in _env_cache:
        return _env_cache[key]
    vals = set()
    for n, _, _ in sig:
        try:
            with open(os.path.join(root, n), "r", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    v = line.split("=", 1)[1].strip()
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                        v = v[1:-1]
                    if len(v) >= 6 and v.lower() not in _BORING_ENV_VALUES:
                        vals.add(v)
        except OSError:
            pass
    out = sorted(vals, key=lambda s: (-len(s), s))
    _env_cache.clear()
    _env_cache[key] = out
    return out


def redact(text, root=None, extra=()):
    """Return text with every secret-looking substring replaced by [REDACTED]."""
    if not isinstance(text, str) or not text:
        return text
    out = text
    values = list(extra) + env_values(root)
    for v in values:
        if v and v in out:
            out = out.replace(v, PLACEHOLDER)
    out = _TOKEN_RE.sub(PLACEHOLDER, out)
    out = _URL_CRED_RE.sub(lambda m: m.group(1) + PLACEHOLDER + m.group(3), out)

    def _kv(m):
        val = m.group(2)
        if PLACEHOLDER in val:
            return m.group(0)
        if len(val.strip("\"'")) < 4:
            return m.group(0)
        return m.group(1) + PLACEHOLDER

    out = _KV_RE.sub(_kv, out)

    def _says(m):
        val = m.group(2)
        if PLACEHOLDER in val:
            return m.group(0)
        if re.search(r"[0-9!@#$%^&*_\-]", val) or len(val) >= 12:
            return m.group(1) + PLACEHOLDER
        return m.group(0)

    out = _SAYS_RE.sub(_says, out)
    out = _USERPASS_RE.sub(lambda m: m.group(1) + PLACEHOLDER, out)
    out = _HEX_RE.sub(PLACEHOLDER, out)
    out = _B64_RE.sub(lambda m: PLACEHOLDER if _is_high_entropy(m.group(0)) else m.group(0), out)
    return out


def redact_deep(obj, root=None):
    """Redact every string inside nested dict/list structures (keys untouched)."""
    if isinstance(obj, str):
        return redact(obj, root)
    if isinstance(obj, list):
        return [redact_deep(x, root) for x in obj]
    if isinstance(obj, dict):
        return dict((k, redact_deep(v, root)) for k, v in obj.items())
    return obj


def secret_fraction(text, root=None):
    """Share (0..1) of the text that is redacted material."""
    if not text:
        return 0.0
    red = redact(text, root)
    if red == text:
        return 0.0
    kept = len(red.replace(PLACEHOLDER, ""))
    marks = red.count(PLACEHOLDER)
    # estimate the redacted length as the characters that disappeared plus placeholders
    removed = len(text) - kept
    del marks
    return max(0.0, min(1.0, float(removed) / float(len(text))))


def is_mostly_secret(text, root=None):
    """True when the text is (almost) nothing but a secret, so no rule can be kept."""
    if not text or not text.strip():
        return False
    red = redact(text, root)
    if red == text:
        return False
    if secret_fraction(text, root) >= 0.6:
        return True
    words = re.findall(r"[A-Za-z]{3,}", red.replace(PLACEHOLDER, " "))
    return len(words) < 2
