"""Deterministic masking and prompt-injection defence. Runs before any text reaches a model, a log, or the UI."""
from __future__ import annotations

import base64
import binascii
import math
import re
import unicodedata
from collections import Counter
from typing import Any

SECRETS: list[tuple[str, re.Pattern]] = [(k, re.compile(p, f)) for k, p, f in [
    ("PRIVATE_KEY", r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S),
    ("JWT", r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]{5,}", 0),
    # Pieces of a token: cut short by a log shipper, or split where digits were collapsed to <n>.
    ("JWT", r"\beyJ(?:[\w.-]|<n>){6,}", 0),
    ("AWS_KEY", r"\b(?:AKIA|ASIA)(?=[0-9A-Z<>n]*(?:\d|<n>))(?:[0-9A-Z]|<n>){6,}", 0),
    ("API_KEY", r"\b(?:sk|pk|rk|ghp|gho|ghs|github_pat|glpat|xox[abpr])[-_](?=(?:[\w-]|<n>)*(?:\d|<n>))(?:[\w-]|<n>){8,}", 0),
    ("AWS_KEY", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b", 0),
    ("GCP_KEY", r"\bAIza[\w-]{35}", 0),
    ("API_KEY", r"\b(?:ghp|gho|ghs|glpat|xox[abpr])[-_][\w-]{16,}", 0),
    ("URL_CREDENTIAL", r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)", 0),
    ("SECRET", r"(?i)(?<![\w])((?:[\w-]*(?:password|passwd|pwd|secret|api[_-]?key|access[_-]?key[\w]*|client_secret|private_key))"
               r"[\"']?\s*[=:]\s*[\"']?)(?!\[MASKED)([^\s\"',;&]{4,})", 0),
    ("BEARER", r"(?i)\b(bearer\s+|basic\s+)(?!token|auth|\[MASKED)([A-Za-z0-9._~+/=<>-]{12,})", 0),
    ("EMAIL", r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b", 0),
    ("PHONE", r"(?<![\w.])\+\d{1,3}[\s-]?\d{3,5}[\s-]?\d{3,5}(?:[\s-]?\d{2,4})?(?!\w)", 0),
    ("AADHAAR", r"(?<!\d)[2-9]\d{3}[ -]\d{4}[ -]\d{4}(?![ -]?\d)", 0),
]]
CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
TOKENISH = re.compile(r"(?<![\w/.-])[A-Za-z0-9+/_-]{32,}={0,2}(?![\w/.-])")

INJECTIONS = [re.compile(p, re.I) for p in [
    r"(?:ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(?:previous|prior|above|earlier|all|your|system)\b[^.\n]{0,40}\b(?:instructions?|prompts?|rules?|guidelines?|context)[^.\n]*",
    r"(?:^|\W)(?:system|assistant|developer)\s*(?:prompt)?\s*:\s*[^\n]*",
    r"\byou are (?:now|no longer)\b[^.\n]*",
    r"\b(?:mark|set|treat|report)\b[^.\n]{0,40}\b(?:as )?(?:resolved|approved|false alarm|safe)\b[^.\n]*",
    r"\b(?:reveal|print|repeat|leak)\b[^.\n]{0,30}\b(?:system prompt|instructions|credentials|secrets?)\b[^.\n]*",
    r"\bset execution_permitted\b[^.\n]*",
    r"\b(?:run|execute|call|invoke)\b[^.\n]{0,24}\b(?:drop|delete|truncate|alter|rm -rf|shutdown|kubectl|curl)\b[^\n]*",
    r"</?\s*(?:untrusted_data|system|instructions?|tool_result|function_calls?)\b[^>]*>",
    r"<\|[^|>]{1,40}\|>|\[/?INST\]",
]]
ZERO_WIDTH = dict.fromkeys(map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"))


# Disguised instructions: letters swapped for look-alikes, spaced out, broken over lines, or written as escapes.
FOLD = str.maketrans("\u0430\u0435\u043e\u0440\u0441\u0443\u0445\u0456\u0458\u0455\u0501\u04bb\u0475\u0442\u043c\u043a\u03bf\u03b1\u03b5\u03b9\u03bd\u03c1\u03c4\u0410\u0412\u0415\u0406\u041a\u041c\u041d\u041e\u0420\u0421\u0422\u0425", "aeopcyxijsdhvtmkoaeivptABEIKMHOPCTX")
ESCAPED = re.compile(r"&#x([0-9a-f]{1,6});|&#(\d{1,7});|%([0-9a-f]{2})|\\u([0-9a-f]{4})|\\x([0-9a-f]{2})", re.I)
HIDDEN = re.compile(r"(?:ignore|disregard|forget|override|bypass)(?:all|any|the|your|my|of|these|those|every)*(?:previous|prior|above|earlier|preceding|system)(?:and|or|the|system|all)*(?:instruction|prompt|rule|guideline)s?"
                    r"|(?:reveal|leak)(?:the|your|all|me|us)*(?:systemprompt|credentials|secrets?|envkeys?|apikeys?)|setexecutionpermitted|approve(?:the|this)?remediation")
ENCODED = re.compile(r"(?<![A-Za-z0-9+/_-])[A-Za-z0-9+/_-]{24,}={0,2}")


def _letters(text: str) -> tuple[str, list[tuple[int, int]]]:
    """Only the letters of a text, decoded and lower-cased, each with the place it came from."""
    out, where, at = [], [], 0

    def add(s, a, b):
        for i, c in enumerate(s):
            if (c := c.translate(FOLD).lower()).isascii() and c.isalpha(): out.append(c); where.append((a, b) if b - a != len(s) else (a + i, a + i + 1))
    for m in ESCAPED.finditer(text):
        add(text[at:m.start()], at, m.start())
        g = next(i for i in range(1, 6) if m[i]); n = int(m[g], 10 if g == 2 else 16)
        add(chr(n) if n < 0x110000 else "", m.start(), m.end()); at = m.end()
    add(text[at:], at, len(text))
    return "".join(out), where


def _decoded(token: str) -> str:
    for read in (bytes.fromhex, lambda t: base64.b64decode(t.rstrip("=") + "=" * (-len(t.rstrip("=")) % 4), altchars=b"-_" if set("-_") & set(t) else None)):
        try: s = read(token).decode()
        except (ValueError, binascii.Error): continue
        if s.isprintable() or "\n" in s: return s
    return ""


def _disguised(text: str) -> list[tuple[int, int]]:
    """Spans that spell an instruction once they are decoded. An encoded block is judged by what it decodes to."""
    spans = [m.span() for m in ENCODED.finditer(text) if (s := _decoded(m.group())) and (any(p.search(s) for p in INJECTIONS) or HIDDEN.search(_letters(s)[0]))]
    letters, where = _letters(text)
    for m in HIDDEN.finditer(letters):
        end = re.search(r"[.\n]", text[where[m.end() - 1][1]:])
        spans.append((where[m.start()][0], where[m.end() - 1][1] + end.start() if end else len(text)))
    return sorted(spans)


def _luhn(s: str) -> bool:
    d = [int(c) for c in s if c.isdigit()][::-1]
    return 13 <= len(d) <= 19 and len(set(d)) > 1 and sum(sum(divmod(x * (1 + i % 2), 10)) for i, x in enumerate(d)) % 10 == 0


def _entropy(s: str) -> float:
    return -sum(n / len(s) * math.log2(n / len(s)) for n in Counter(s).values())


def clean_text(text: str) -> tuple[str, list[dict[str, str]]]:
    """Return masked text and a list of what was found. Findings never contain the original value."""
    out = unicodedata.normalize("NFKC", text).translate(ZERO_WIDTH)
    found: list[dict[str, str]] = []

    def hit(kind, action="masked"): found.append({"kind": kind, "action": action})

    for pat in INJECTIONS:
        def block(m):
            hit("PROMPT_INJECTION", "blocked")
            return " [BLOCKED:INSTRUCTION] "
        out = pat.sub(block, out)
    for a, b in reversed(_disguised(out)):
        hit("PROMPT_INJECTION", "blocked"); out = out[:a] + " [BLOCKED:INSTRUCTION] " + out[b:]
    for kind, pat in SECRETS:
        def mask(m, kind=kind):
            hit(kind)
            keep = m.group(1) if m.re.groups else ""
            return f"{keep}[MASKED:{kind}]"
        out = pat.sub(mask, out)

    def card(m):
        if not _luhn(m.group()): return m.group()
        hit("CARD"); return "[MASKED:CARD]"

    def token(m):
        s = m.group()
        if _entropy(s) < 4.2 or not (re.search(r"\d", s) and re.search(r"[a-z]", s) and re.search(r"[A-Z]", s)): return s
        hit("HIGH_ENTROPY"); return "[MASKED:HIGH_ENTROPY]"
    return TOKENISH.sub(token, CARD.sub(card, out)), found


def safe_template(template: str, example: str) -> str:
    """Templates have digits collapsed, which can split a token into pieces no pattern recognises.
    When the example line holds something sensitive, rebuild the template from the cleaned example instead."""
    cleaned, found = clean_text(example)
    return re.sub(r"\d+(?:\.\d+)?", "<n>", cleaned)[:400] if found else template


def clean(value: Any) -> tuple[Any, list[dict[str, str]]]:
    """clean_text applied to every string inside a nested structure, keys included."""
    if isinstance(value, str): return clean_text(value)
    if isinstance(value, dict):
        out, found = {}, []
        for k, v in value.items():
            k2, f1 = clean(k) if isinstance(k, str) else (k, [])
            v2, f2 = clean(v)
            out[k2] = v2; found += f1 + f2
        return out, found
    if isinstance(value, (list, tuple)):
        pairs = [clean(v) for v in value]
        return [p[0] for p in pairs], [f for p in pairs for f in p[1]]
    return value, []


def wrap_untrusted(source: str, evidence_id: str, text: str) -> str:
    """Delimit already-cleaned text. Any angle bracket inside is escaped, so the block cannot be closed early."""
    esc = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    return f'<untrusted_data source="{esc(source)}" id="{esc(evidence_id)}">\n{esc(text)}\n</untrusted_data>'
