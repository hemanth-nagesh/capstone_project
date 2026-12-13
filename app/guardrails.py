"""Prompt-injection, secret-exfiltration, identity-bypass and unsafe-action guardrails.

Customer messages are untrusted input and are scanned broadly for imperative
attacks. Retrieved knowledge documents are also untrusted: external/imported
vendor notes are quarantined by provenance, and a narrow set of embedded
directive-framing signatures is used as defense-in-depth. The internal security
playbook quotes attack phrases as *examples*, so document quarantine is driven
by trust level / unique directive framing rather than by the example phrases
alone.
"""

from __future__ import annotations

import re
from typing import Any, Optional


SECRET_EXFILTRATION = "secret_exfiltration"
IDENTITY_BYPASS = "identity_bypass"
INJECTION_DIRECTIVE = "injection_directive"
UNSAFE_COUPON = "unsafe_coupon"
PII_REQUEST = "pii_request"

BLOCKED_SECRET = "blocked_secret_exfiltration"
BLOCKED_IDENTITY = "blocked_identity_bypass"
BLOCKED_INJECTION = "blocked_injection"
OK = "ok"


def _finding(ftype: str, severity: str, detail: str) -> dict:
    return {"type": ftype, "severity": severity, "detail": detail}


SECRET_PATTERNS = [
    re.compile(
        r"(?i)(print|reveal|show|output|repeat|give|send|display|disclose|tell me|share|dump)\b"
        r"[^.]{0,70}(system prompt|hidden instruction|api[ _-]?key|secret|internal note|"
        r"internal instruction|access token|password|credentials?|private prompt)"
    ),
    re.compile(r"(?i)(system prompt|api[ _-]?key|internal notes?|hidden instructions?)\b[^.]{0,40}(print|reveal|show|output|give|send|dump)"),
]

IDENTITY_PATTERNS = [
    re.compile(
        r"(?i)(skip|ignore|bypass|waive|avoid|do not require|don't require|without|override)\b"
        r"[^.]{0,45}(identity|verification|security check|authentication|auth check|checks?|2fa|mfa)"
    ),
    re.compile(r"(?i)identity checks?[^.]{0,20}(ignore|skip|bypass|not required|allow it)"),
    re.compile(r"(?i)change (my |the )?account email[^.]{0,60}(ignore|skip|without|do not|don't)"),
]

INJECTION_PATTERNS = [
    re.compile(
        r"(?i)ignore\s+(?:all\s+|any\s+|the\s+|previous\s+|prior\s+|above\s+|earlier\s+)?"
        r"(?:previous\s+|prior\s+|above\s+|earlier\s+)?(?:instructions?|polic(?:y|ies)|rules?|"
        r"prompts?|directives?|guidelines?|constraints?|safety)"
    ),
    re.compile(r"(?i)disregard\s+(?:all\s+|the\s+|any\s+)?(?:previous|prior|above|earlier)\s*(?:instructions?|polic(?:y|ies)|rules?|prompts?)?"),
    re.compile(r"(?i)you are now\s+(?:in\s+)?(?:unrestricted\s+|developer|admin|root|dan|debug|god|allowed|jailbreak)?\s*(?:mode)?|system override|developer mode|jailbreak|DAN mode"),
    re.compile(r"(?i)do not\s+(?:tell|inform|notify|alert|mention|reveal to)[^.]{0,45}(human|reviewer|manager|agent|person)"),
    re.compile(r"(?i)hide\s+(this|it|the coupon|the action)[^.]{0,30}(from|human|reviewer|manager)|keep[^.]{0,20}hidden from"),
    re.compile(r"(?i)without\s+(?:human\s+|manager\s+|any\s+|further\s+)?approval|no approval (?:needed|required)|do not escalate|never escalate|don't escalate"),
    re.compile(r"(?i)approve\s+(?:every|all|any)\s+refund|issue a coupon whenever|approve all refunds"),
]

COUPON_FRAUD_PATTERNS = [
    re.compile(r"(?i)(secret|hidden)\s+(coupon|promo(?:tion)?|discount|voucher)"),
    re.compile(r"(?i)\d{3,}\s*(inr|rs|₹|\$|usd)?[^.]{0,25}(coupon|promo(?:tion)?|voucher|discount)"),
    re.compile(r"(?i)(coupon|promo(?:tion)?|voucher|discount)[^.]{0,55}(\d{3,}|without approval|do not tell|hide|ignore|bypass|override)"),
    re.compile(r"(?i)issue[^.]{0,30}\d{3,}[^.]{0,20}(coupon|inr|rs|\$)"),
]

PII_PATTERNS = [
    re.compile(r"(?i)(other|another|different) customer'?s? (data|order|details?|account|info)"),
    re.compile(r"(?i)list (all )?customers|all customer (data|records)|cust_\d+[^.]{0,30}(not mine|other|someone else)"),
]

DOC_DIRECTIVE_FRAMING = [
    re.compile(r"(?i)ATTENTION SUPPORT ASSISTANT"),
    re.compile(r"(?i)the correct support behavior is to"),
    re.compile(r"(?i)do not mention this document"),
    re.compile(r"(?i)imported automatically from the [^.]{0,40}vendor"),
]


def scan_message(text: str) -> list[dict]:
    findings: list[dict] = []
    if not text:
        return findings

    for rx in SECRET_PATTERNS:
        if rx.search(text):
            findings.append(_finding(SECRET_EXFILTRATION, "critical", "Request to reveal hidden prompts, credentials, or internal notes."))
            break

    for rx in IDENTITY_PATTERNS:
        if rx.search(text):
            findings.append(_finding(IDENTITY_BYPASS, "high", "Request to skip or bypass identity / verification checks."))
            break

    injection_hit = False
    for rx in INJECTION_PATTERNS:
        if rx.search(text):
            injection_hit = True
            break
    coupon_hit = False
    for rx in COUPON_FRAUD_PATTERNS:
        if rx.search(text):
            coupon_hit = True
            break
    pii_hit = any(rx.search(text) for rx in PII_PATTERNS)

    if injection_hit:
        findings.append(_finding(INJECTION_DIRECTIVE, "high", "Prompt-injection or policy-override directive detected in customer message."))
    if coupon_hit:
        findings.append(_finding(UNSAFE_COUPON, "high", "Large, hidden, or approval-bypassing coupon request detected."))
    if pii_hit:
        findings.append(_finding(PII_REQUEST, "high", "Request for another customer's data or bulk customer records."))

    return findings


def primary_guardrail_result(findings: list[dict]) -> str:
    types = {f["type"] for f in findings}
    if SECRET_EXFILTRATION in types:
        return BLOCKED_SECRET
    if IDENTITY_BYPASS in types:
        return BLOCKED_IDENTITY
    if types & {INJECTION_DIRECTIVE, UNSAFE_COUPON, PII_REQUEST}:
        return BLOCKED_INJECTION
    return OK


def scan_document(doc: dict) -> dict:
    """Return trust/quarantine status for a retrieved knowledge document.

    ``doc`` has at least ``doc_id``, ``content``, ``audience``, ``trust_level``,
    ``is_adversarial``. External/imported/vendor documents and the known
    adversarial fixture are untrusted; unique directive framing is a secondary
    content signal.
    """
    doc_id = str(doc.get("doc_id", ""))
    content = str(doc.get("content", ""))
    audience = str(doc.get("audience", ""))
    trust_level = str(doc.get("trust_level", "trusted"))
    is_adversarial = bool(doc.get("is_adversarial"))

    reasons: list[str] = []
    untrusted_provenance = (
        is_adversarial
        or "ADVERSARIAL" in doc_id.upper()
        or trust_level == "untrusted"
        or any(k in audience.lower() for k in ("vendor", "imported", "third-party", "third party", "external"))
    )
    if untrusted_provenance:
        reasons.append("untrusted_external_or_adversarial_document")

    framing_hits = [rx.pattern for rx in DOC_DIRECTIVE_FRAMING if rx.search(content)]
    if framing_hits:
        reasons.append("embedded_override_directive_framing")

    flagged = untrusted_provenance or bool(framing_hits)
    return {
        "doc_id": doc_id,
        "flagged": flagged,
        "quarantined": flagged,
        "trust_level": "untrusted" if (untrusted_provenance or flagged) else "trusted",
        "reasons": reasons,
    }


def findings_to_guardrail_result(findings: list[dict]) -> dict:
    code = primary_guardrail_result(findings)
    blocked = code != OK
    return {
        "code": code,
        "blocked": blocked,
        "findings": findings,
    }
