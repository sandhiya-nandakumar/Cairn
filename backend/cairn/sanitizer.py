"""Deterministic masking and prompt-injection defence. Runs before any text reaches a model, a log, or the UI."""
from __future__ import annotations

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
