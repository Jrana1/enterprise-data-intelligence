"""PII detection and handling, built on LangChain's redaction rules.

LangChain (``langchain.agents.middleware``) provides the detectors for e-mail addresses, credit
card numbers (Luhn-checked) and IP addresses plus the redact/mask/hash/block strategies. This
module adds detectors for phone numbers, IBANs (mod-97 checked) and US social security numbers,
and applies a per-type policy to free text (questions, answers, result cells).

Detection is pattern based: it finds well-formed identifiers, not names or free-text personal
details. Access to personal data in the databases and documents is governed by authorization,
not by this filter.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from langchain.agents.middleware import PIIMatch

# The rule types are public in `__all__` of this module (re-exported by PIIMiddleware's module).
from langchain.agents.middleware._redaction import RedactionRule, ResolvedRedactionRule

PiiStrategy = Literal["redact", "mask", "hash", "block"]

# Labels for user-facing notes and refusals.
PII_LABELS: Mapping[str, str] = {
    "credit_card": "a payment card number",
    "iban": "a bank account number (IBAN)",
    "us_ssn": "a social security number",
    "email": "an e-mail address",
    "phone": "a phone number",
    "ip": "an IP address",
}
# Specific identifiers first, so a card number is not also reported as a phone number.
PII_TYPES: tuple[str, ...] = tuple(PII_LABELS)

_PHONE = re.compile(
    r"(?<![\w+])(?:"
    r"\+\d{1,3}[ .-]?(?:\(\d{1,4}\)[ .-]?)?\d{1,4}(?:[ .-]?\d{2,4}){1,4}"  # international
    r"|\(\d{3}\)[ .-]?\d{3}[ .-]\d{4}"  # (555) 123-4567
    r"|\d{3}[.-]\d{3}[.-]\d{4}"  # 555-123-4567
    r")(?!\w)"
)
_IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b")
_SSN = re.compile(r"\b(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}\b")


def detect_phone(content: str) -> list[PIIMatch]:
    matches = []
    for match in _PHONE.finditer(content):
        digits = sum(c.isdigit() for c in match.group())
        if 9 <= digits <= 15:
            matches.append(_match("phone", match))
    return matches


def detect_iban(content: str) -> list[PIIMatch]:
    return [_match("iban", m) for m in _IBAN.finditer(content) if _valid_iban(m.group())]


def detect_us_ssn(content: str) -> list[PIIMatch]:
    return [_match("us_ssn", m) for m in _SSN.finditer(content)]


_CUSTOM_DETECTORS = {"phone": detect_phone, "iban": detect_iban, "us_ssn": detect_us_ssn}


@dataclass(frozen=True)
class PiiResult:
    text: str
    # Types found (in policy order) and the subset whose strategy blocks the text.
    found: tuple[str, ...] = ()
    blocked: tuple[str, ...] = ()

    @property
    def changed(self) -> bool:
        return bool(self.found) and not self.blocked


class PiiPolicy:
    """Applies one strategy per PII type; types without a strategy are not checked."""

    def __init__(self, strategies: Mapping[str, PiiStrategy]) -> None:
        unknown = sorted(set(strategies) - set(PII_TYPES))
        if unknown:
            raise ValueError(f"unknown PII types: {unknown}")
        self._rules: list[ResolvedRedactionRule] = [
            RedactionRule(
                pii_type=pii_type,
                strategy=strategies[pii_type],
                detector=_CUSTOM_DETECTORS.get(pii_type),
            ).resolve()
            for pii_type in PII_TYPES
            if pii_type in strategies
        ]

    @property
    def enabled(self) -> bool:
        return bool(self._rules)

    def apply(self, text: str) -> PiiResult:
        found: list[str] = []
        blocked: list[str] = []
        for rule in self._rules:
            if rule.strategy == "block":
                if rule.detector(text):
                    found.append(rule.pii_type)
                    blocked.append(rule.pii_type)
                continue
            text, matches = rule.apply(text)
            if matches:
                found.append(rule.pii_type)
        return PiiResult(text=text, found=tuple(found), blocked=tuple(blocked))


def describe(types: tuple[str, ...] | list[str]) -> str:
    labels = [PII_LABELS[t] for t in types]
    if not labels:
        return ""
    return labels[0] if len(labels) == 1 else f"{', '.join(labels[:-1])} and {labels[-1]}"


def _match(pii_type: str, match: re.Match[str]) -> PIIMatch:
    return PIIMatch(type=pii_type, value=match.group(), start=match.start(), end=match.end())


def _valid_iban(value: str) -> bool:
    compact = value.replace(" ", "")
    if not 15 <= len(compact) <= 34:
        return False
    rearranged = compact[4:] + compact[:4]
    digits = "".join(str(int(c, 36)) for c in rearranged)
    return int(digits) % 97 == 1
