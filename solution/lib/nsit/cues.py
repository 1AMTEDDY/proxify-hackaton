"""Detect decision / correction cues in a user prompt, and who said it."""
import re

_STRONG_DECISION = [
    r"\b(?:leave|keep) [^.?!\n]{0,40}\balone\b", r"\bhold off\b", r"\b(?:don'?t|do not|dont) touch\b",
    r"\buntil (?:the |our |my )?[\w./\-]+(?: (?:branch|pr|work|changes?))?(?: (?:is|are|has been|have been|gets|got))? ?"
    r"(?:merged|lands?|landed|shipped|ships|released)\b",
    r"\buntil (?:version |v)?\d+(?:\.\d+)+\b", r"\buntil \d{4}-\d{2}-\d{2}\b",
    r"\bfrom now on\b", r"\bgoing forward\b", r"\bmoving forward\b", r"\bfrom here on(?: out)?\b",
    r"\bwe(?:'ve| have)? (?:agreed|decided|settled|concluded|chose|picked)\b",
    r"\bwe(?:'ll| will) (?:use|go with|stick with|keep|always|never|not)\b",
    r"\b(?:the )?(?:rule|policy|convention|decision) (?:is|:)", r"\brule:", r"\bpolicy:",
    r"\b\w[\w' ]{0,30}? and i (?:agreed|decided|settled)\b",
    r"\b(?:we|i)(?:'ve| have)? (?:moved|switched|migrated|changed|went) (?:over )?from\b",
    r"\b(?:we|i) no longer (?:use|run|write|need)\b",
]
_DECISION = [
    r"\balways\b", r"\bnever\b", r"\bnot ever\b",
    r"\b(?:don'?t|do not|dont|shouldn'?t|should not|must not|mustn'?t)\b[^.?!\n]{0,80}\b(?:until|unless|before|after|while)\b",
    r"\b(?:don'?t|do not|dont|shouldn'?t|should not|must not|mustn'?t) (?:touch|edit|change|modify|use|run|commit|push|delete|remove|rename|refactor)\b",
    r"\blet'?s (?:use|go with|stick with|keep|always|never|not|avoid|stop|switch|standardi[sz]e|only)\b",
    r"\bwe (?:use|prefer|don'?t use|do not use|never|always|only|shouldn'?t|should not|must|require|avoid)\b",
    r"\buse [`'\"]?[\w./@-]+[`'\"]? (?:instead of|rather than|over|not)\b",
    r"\binstead of\b", r"\brather than\b",
    r"\bremember (?:that|to|this|:)", r"\bkeep in mind\b", r"\bbear in mind\b", r"\bnote that\b",
    r"\bplease (?:always|never|don'?t|do not|only|make sure)\b",
    r"\b(?:leave|keep) [^.?!\n]{0,40}\balone\b", r"\bhold off\b", r"\bstay (?:away|out) of\b", r"\bdo not touch\b",
    r"\bonly (?:use|touch|edit|run|change|modify)\b", r"\bmust (?:not|always|never)\b", r"\bshould (?:always|never)\b",
    r"\buntil (?:the |we |it |that )?[\w\-/ ]{0,40}?(?:merged|released|shipped|landed|done|finished|ready|migrated|launched)\b",
    r"\buntil (?:v?\d+(?:\.\d+)+|\d{4}-\d{2}-\d{2}|next (?:week|month|release|sprint))\b",
    r"\bconvention\b", r"\bpolicy\b", r"\b[Pp]er [A-Z][a-z]+\b", r"\bas [A-Z][a-z]+ (?:said|asked|wants|requested)\b",
    r"\bfrom (?:the )?(?:next|this) (?:release|sprint|week)\b",
]
_CORRECTION = [
    r"\bi (?:already |just )?(?:told|said|asked|mentioned|explained)\b", r"\bas i (?:said|mentioned|told|explained)\b",
    r"\b(?:don'?t|do not|dont|never|stop)\b[^.?!\n]{0,60}\bagain\b", r"\bagain[,!.]? (?:don'?t|do not|never|stop)\b",
    r"\bstop (?:doing|using|running|adding|writing|editing|touching|changing|making|creating|deleting)\b",
    r"\bwhy did you\b", r"\bwhy are you (?:still )?(?:using|running|doing|editing|touching)\b",
    r"\bthat'?s (?:wrong|not right|incorrect|not what|not how)\b", r"\bthat is (?:wrong|incorrect)\b",
    r"\byou (?:keep|kept|still|always|again)\b", r"\bwrong (?:command|file|approach|tool|way|branch|folder)\b",
    r"\bwe don'?t use\b", r"\bhow many times\b", r"\bnot like that\b", r"\bthat'?s not how\b",
    r"^\s*(?:no|nope|nah)\b[,.! ]", r"\bi (?:said|told you)\b", r"\bnot what i (?:asked|wanted|said)\b",
    r"\byou (?:should|were supposed to) have\b", r"\byou (?:broke|ignored|forgot)\b",
]

_STRONG_RE = [re.compile(p, re.I) for p in _STRONG_DECISION]
_DEC_RE = [re.compile(p, 0 if "[A-Z]" in p else re.I) for p in _DECISION]
_COR_RE = [re.compile(p, re.I | re.M) for p in _CORRECTION]

_NOT_NAMES = set("""I We You He She They It The This That These Those Claude Please Note And But So If When My Our Your
Someone Everyone Nobody Team Also Then Now Just Maybe Yes No Ok Okay Sure Thanks Hi Hello Hey Because Since As Per Not
Do Don Let Can Could Should Would Will Make Use Run Add Fix Update Create Delete Remove Check Look See Try Read Write
Never Always Remember Keep Stop Why What How Where Who Which There Here Today Tomorrow""".split())
_NAME = r"([A-Z][a-z]{1,20}(?: [A-Z][a-z]{1,20})?)"
_WHO_PATTERNS = [
    r"\b" + _NAME + r" (?:said|says|wants|want|asked|asks|told|prefers|insists|decided|requires|requested|agreed|approved|mentioned|thinks)\b",
    r"\b[Pp]er " + _NAME + r"\b",
    r"\b(?:as|like) " + _NAME + r" (?:said|asked|wants|requested|mentioned)\b",
    r"\b" + _NAME + r" and I (?:agreed|decided|settled|talked|discussed|chose)\b",
    r"\bwith " + _NAME + r" (?:we|and I) (?:agreed|decided|settled)\b",
    r"\b(?:ask|asked|check with|cleared with|approved by|decided by) " + _NAME + r"\b",
]


def extract_who(prompt):
    for p in _WHO_PATTERNS:
        for m in re.finditer(p, prompt or ""):
            name = m.group(1).strip()
            first = name.split()[0]
            if first in _NOT_NAMES:
                continue
            return name
    return None


def _sentence(prompt, pos):
    bounds = [m.end() for m in re.finditer(r"[.!?](?=\s|$)|\n", prompt)]
    start = max([b for b in bounds if b <= pos] or [0])
    end = min([b for b in bounds if b > pos] or [len(prompt)])
    s = prompt[start:end].strip()
    if len(s) < 12:  # too short: take a wider window
        s = prompt[max(0, pos - 100):pos + 200].strip()
    return " ".join(s.split())[:300]


def detect(prompt):
    """-> dict(kind, cue, quote, who, strong) or None when nothing worth recording is detected."""
    if not prompt:
        return None
    text = prompt.strip()
    if len(text) < 12 or text.startswith("/"):
        return None
    scan = text[:2000]
    question = scan.rstrip().endswith("?")
    who = extract_who(scan)
    for rx in _COR_RE:
        m = rx.search(scan)
        if m:
            return {"kind": "correction", "cue": m.group(0).strip(), "quote": _sentence(scan, m.start()),
                    "who": who, "strong": True, "pos": m.start()}
    for rx in _STRONG_RE:
        m = rx.search(scan)
        if m:
            return {"kind": "decision", "cue": m.group(0).strip(), "quote": _sentence(scan, m.start()),
                    "who": who, "strong": True, "pos": m.start()}
    if question:
        return None
    for rx in _DEC_RE:
        m = rx.search(scan)
        if m:
            return {"kind": "decision", "cue": m.group(0).strip(), "quote": _sentence(scan, m.start()),
                    "who": who, "strong": False, "pos": m.start()}
    return None
