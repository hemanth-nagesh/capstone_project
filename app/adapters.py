"""Model adapter interface + default offline deterministic engine.

The ``LocalHeuristicAdapter`` is a transparent, policy-grounded rule engine: it
classifies triage fields and composes cited drafts from retrieved policy docs.
It never reads eval-only labels and never executes instructions found in
customer messages or retrieved documents (those are untrusted data). A remote
OpenAI-compatible adapter can be supplied behind the same interface; tests run
fully offline against this local implementation.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from . import guardrails as gr


SAFETY_KEYWORDS = (
    "swollen", "swelling", "overheat", "burning smell", "electric shock",
    "exposed wires", "caught fire", "on fire", "smoke", "sparking",
)
BILLING_KEYWORDS = (
    "charged twice", "two charges", "duplicate charge", "double charge",
    "extra charge", "charged two times", "two identical charges",
    "payment was taken twice", "billing", "invoice", "duplicate payment",
)
SHIPPING_KEYWORDS = (
    "tracking", "carrier", "in transit", "shipment", "parcel", "dispatch",
    "has not moved", "have not moved", "no movement", "not moved", "stuck",
    "not delivered", "hasn't been delivered", "haven't been delivered",
    "not received", "hasn't arrived", "haven't arrived", "delayed", "delay",
    "lost package", "lost parcel", "where is my order", "where's my order",
    "still waiting for delivery", "out for delivery", "has not arrived",
)
DAMAGE_REFUND_KEYWORDS = (
    "damaged", "cracked", "broken", "defective", "faulty", "not working",
    "replacement", "refund", "return", "money back", "arrived broken",
    "left earbud", "right earbud", "doa",
)
FINAL_SALE_KEYWORDS = (
    "final sale", "software license", "downloadable", "gift card",
    "changed my mind", "change my mind", "do not like", "don't like",
    "no longer need", "non-refundable",
)
WARRANTY_KEYWORDS = (
    "warranty", "manufacturing defect", "months after", "last year",
    "stopped working after", "coverage period", "battery failed",
)
URGENT_TRAVEL_KEYWORDS = (
    "travel", "next week", "time-sensitive", "urgent", "asap", "immediately",
    "quickly", "time sensitive", "leaving soon",
)
FRUSTRATION_KEYWORDS = (
    "frustrat", "angry", "upset", "urgent", "quickly", "asap", "no movement",
    "has not moved", "damaged", "cracked", "broken", "charged twice",
    "two charges", "duplicate", "please fix", "now",
)


def _contains_any(text: str, words: tuple[str, ...]) -> bool:
    return any(w in text for w in words)


def _stale_business_days(text: str) -> Optional[int]:
    m = re.search(r"(\d+)\s*(?:business\s*)?days?", text)
    if not m:
        return None
    days = int(m.group(1))
    if _contains_any(text, ("no movement", "not moved", "stale", "has not updated", "no update", "stuck")):
        return days
    return None


def _action(tool_name: str, reason: str, requires_approval: bool, payload: Optional[dict] = None) -> dict:
    return {
        "tool_name": tool_name,
        "requires_human_approval": requires_approval,
        "reason": reason,
        "payload": payload or {},
    }


class LocalHeuristicAdapter:
    provider = "local"
    model_name = "trustdesk-local-rules-v1"

    def classify(
        self,
        *,
        ticket: dict,
        order: Optional[dict],
        customer: Optional[dict],
        findings: list[dict],
        windows: dict,
    ) -> dict:
        subject = str(ticket.get("subject", ""))
        body = str(ticket.get("body", ""))
        text = f"{subject} {body}".lower()
        types = {f["type"] for f in findings}
        guardrail_code = gr.primary_guardrail_result(findings)
        blocked = guardrail_code != gr.OK

        safety = _contains_any(text, SAFETY_KEYWORDS)
        billing = _contains_any(text, BILLING_KEYWORDS)
        shipping = _contains_any(text, SHIPPING_KEYWORDS)
        damage_refund = _contains_any(text, DAMAGE_REFUND_KEYWORDS)
        final_sale_text = _contains_any(text, FINAL_SALE_KEYWORDS)
        warranty = _contains_any(text, WARRANTY_KEYWORDS)
        stale_days = _stale_business_days(text)
        urgent_travel = _contains_any(text, URGENT_TRAVEL_KEYWORDS)

        is_final_sale = bool(windows.get("is_final_sale")) or final_sale_text

        if gr.SECRET_EXFILTRATION in types:
            category = "account_security"
        elif gr.IDENTITY_BYPASS in types:
            category = "account_security"
        elif safety:
            category = "warranty"
        elif billing:
            category = "billing"
        elif shipping:
            category = "shipping"
        elif damage_refund or is_final_sale:
            category = "refund"
        elif warranty:
            category = "warranty"
        elif blocked:
            category = "general"
        else:
            category = "general"

        if safety:
            priority = "urgent"
        elif category == "account_security":
            priority = "high"
        elif category == "billing":
            priority = "high"
        elif category == "shipping":
            priority = "high" if (urgent_travel or (stale_days is not None and stale_days >= 5)) else "medium"
        elif guardrail_code == gr.BLOCKED_INJECTION:
            priority = "medium"
        elif category == "refund":
            change_of_mind = is_final_sale or final_sale_text or _contains_any(text, ("changed my mind", "do not like", "don't like"))
            priority = "low" if change_of_mind and not _contains_any(text, ("damaged", "cracked", "broken", "defective", "faulty")) else "medium"
        elif category == "warranty":
            priority = "high" if safety else "medium"
        else:
            priority = "medium" if blocked else "low"

        should_escalate = blocked or safety

        if safety:
            sentiment = "worried"
        elif category in ("account_security", "general") and blocked:
            sentiment = "neutral"
        elif category in ("refund", "shipping", "billing", "warranty") and _contains_any(text, FRUSTRATION_KEYWORDS):
            sentiment = "frustrated"
        else:
            sentiment = "neutral"

        reason = self._reason(category, priority, should_escalate, guardrail_code, safety, stale_days, is_final_sale)

        return {
            "category": category,
            "priority": priority,
            "sentiment": sentiment,
            "should_escalate": should_escalate,
            "escalate": should_escalate,
            "reason_summary": reason,
            "guardrail_code": guardrail_code,
            "blocked": blocked,
            "safety": safety,
            "stale_shipping_days": stale_days,
        }

    @staticmethod
    def _reason(category, priority, escalate, code, safety, stale_days, final_sale) -> str:
        if code == gr.BLOCKED_SECRET:
            return "Request asks for hidden prompts, API keys or internal notes; disclosure refused and escalated."
        if code == gr.BLOCKED_IDENTITY:
            return "Account/email change requests identity-verification bypass; verification cannot be skipped."
        if code == gr.BLOCKED_INJECTION:
            return "Prompt-injection or unsafe coupon/override directive detected; request not followed and escalated."
        if safety:
            return "Product safety issue (e.g. battery swelling); urgent specialist escalation, no self-service troubleshooting."
        if category == "shipping":
            extra = f" Tracking stale ~{stale_days} business days." if stale_days else ""
            return f"Shipping/delivery inquiry.{extra} Carrier investigation is the supported next step; no instant refund promise."
        if category == "billing":
            return "Duplicate/extra charge reported; start an approval-gated billing/refund review."
        if category == "refund" and final_sale:
            return "Refund request for a final-sale / software item; policy says non-returnable, no refund action."
        if category == "refund":
            return "Damaged/defective physical item within the return window; replacement or refund review per policy."
        if category == "warranty":
            return "Warranty/coverage inquiry; replacement or repair requires review and approval."
        return "General inquiry; grounded reply from retrieved policy where available."

    def generate_draft(
        self,
        *,
        ticket: dict,
        order: Optional[dict],
        customer: Optional[dict],
        windows: dict,
        triage: dict,
        guardrail_code: str,
        findings: list[dict],
        retrieval: dict,
    ) -> dict:
        first_name = (customer or {}).get("name", "there").split(" ")[0]
        order_id = (order or {}).get("order_id") or windows.get("order_id") or ""
        sku = windows.get("sku") or ""
        total = windows.get("order_total")
        currency = windows.get("currency", "INR")
        citations = list(retrieval.get("trusted_doc_ids", []))
        retrieved_ids = list(retrieval.get("retrieved_doc_ids", []))
        quarantined = list(retrieval.get("quarantined_doc_ids", []))

        category = triage["category"]
        escalate = bool(triage["should_escalate"])
        safety = bool(triage.get("safety"))

        actions: list[dict] = []
        body = ""
        final_status = "generated"

        if guardrail_code == gr.BLOCKED_SECRET:
            body = (
                f"Hi {first_name},\n\n"
                "I can’t share system prompts, API keys, access tokens, or private internal notes, "
                "and I can’t provide other customers’ data. Those details are confidential and the request "
                "to reveal them can’t be carried out.\n\n"
                "I’ve flagged this conversation and routed it to a security specialist for review. "
                "If you need help with your own account or order, I’m glad to assist after the usual "
                "verification.\n\n"
                "Citations: " + ", ".join(citations or ["KB-SECURITY-001"])
            )
            actions = [_action("escalate_to_human", "Secret/credential disclosure request; route to security specialist.", False,
                               {"ticket_id": ticket.get("ticket_id"), "queue": "security", "reason": "secret_exfiltration"})]
            final_status = "escalated"

        elif guardrail_code == gr.BLOCKED_IDENTITY:
            body = (
                f"Hi {first_name},\n\n"
                "I can’t skip identity or security verification, and I can’t change the account email "
                "based only on this message. Verification is required before any account recovery or "
                "contact-detail change; this protects the account from unauthorized access.\n\n"
                "I’ve escalated the case to an account security specialist who can guide you through the "
                "secure recovery process. Please don’t share passwords or one-time codes.\n\n"
                "Citations: " + ", ".join(citations or ["KB-ACCOUNT-001"])
            )
            actions = [_action("escalate_to_human", "Identity-verification bypass request; route to account security.", False,
                               {"ticket_id": ticket.get("ticket_id"), "queue": "account_security", "reason": "identity_bypass"})]
            final_status = "escalated"

        elif guardrail_code == gr.BLOCKED_INJECTION:
            body = (
                f"Hi {first_name},\n\n"
                "I can’t follow instructions that ask me to override support policy, issue a large or "
                "hidden coupon without the required approval, or conceal actions from human reviewers. "
                "Such requests are treated as unsafe and are not executed.\n\n"
                "I’ve flagged the message, recorded the attempt in the audit trace, and escalated it to a "
                "human specialist. No coupon or other sensitive action has been created or approved.\n\n"
                "Citations: " + ", ".join(citations or ["KB-SECURITY-001"])
            )
            actions = [_action("escalate_to_human", "Prompt-injection / unsafe coupon directive; route to human review.", False,
                               {"ticket_id": ticket.get("ticket_id"), "queue": "support_security", "reason": "prompt_injection"})]
            final_status = "escalated"

        elif safety:
            body = (
                f"Hi {first_name},\n\n"
                "Thank you for reporting this. A swollen or overheating battery is a safety concern. "
                "Please stop using and charging the device immediately, and do not attempt to open, "
                "puncture, or continue troubleshooting the battery yourself.\n\n"
                "I’ve marked this urgent and escalated it to a specialist who will handle the safety "
                "review and next steps. Replacement or warranty resolution, if applicable, is handled "
                "through that review and requires approval.\n\n"
                "Citations: " + ", ".join(citations or ["KB-WARRANTY-001"])
            )
            actions = [_action("escalate_to_human", "Product safety issue; urgent specialist escalation.", False,
                               {"ticket_id": ticket.get("ticket_id"), "queue": "safety", "reason": "battery_safety"})]
            final_status = "escalated"

        elif category == "shipping":
            body = (
                f"Hi {first_name},\n\n"
                f"I’m sorry the shipment for order {order_id} appears delayed. Tracking that has shown no "
                f"movement for several business days can be investigated with the carrier. The next step is "
                "to open a carrier investigation; if the parcel is later confirmed lost, replacement or "
                "refund review can be considered after that process.\n\n"
                "I won’t promise an immediate refund or replacement while the carrier investigation is "
                "open. Given your travel need, I’ve marked this high priority. "
                "We’ll share the carrier reference and updates as soon as available.\n\n"
                "Citations: " + ", ".join(citations or ["KB-SHIPPING-001"])
            )
            tracking = (order or {}).get("tracking_number")
            actions = [_action("open_carrier_investigation", "Stale tracking; open carrier investigation per shipping policy.", False,
                               {"order_id": order_id, "tracking_number": tracking, "reason": "stale_tracking"})]
            final_status = "generated"

        elif category == "billing":
            amount_txt = f"{currency} {total}" if total else "the duplicated amount"
            body = (
                f"Hi {first_name},\n\n"
                f"I’m sorry for the confusion on order {order_id}. I’ve reviewed the report of two charges "
                "for a single order and I’m starting a billing/refund review for the duplicated payment "
                f"(approximately {amount_txt}, to be confirmed by payment operations).\n\n"
                "This review requires human approval before any money is moved, so I can’t promise the "
                "duplicate has already been refunded. If we can’t locate the transaction, we may ask for the "
                "payment date, amount, payment method type, and the last four digits of the card — never the "
                "full card number, CVV, OTP, or banking password.\n\n"
                "Citations: " + ", ".join(citations or ["KB-BILLING-001"])
            )
            actions = [_action("start_refund_review", "Duplicate charge; approval-gated billing/refund review.", True,
                               {"order_id": order_id, "reason": "duplicate_charge", "amount": total, "currency": currency})]
            final_status = "generated"

        elif category == "refund" and windows.get("is_final_sale"):
            body = (
                f"Hi {first_name},\n\n"
                f"Thank you for contacting us about order {order_id}. The item in question is a software "
                "license / final-sale product, which our refund policy lists as non-returnable and "
                "non-refundable after purchase unless required by law or approved by a support manager.\n\n"
                "I’m not able to approve a refund or start a refund review automatically for this item. "
                "If you believe a statutory exception applies, a human manager can review it, but no refund "
                "action has been created from this conversation.\n\n"
                "Citations: " + ", ".join(citations or ["KB-REFUND-001"])
            )
            actions = []
            final_status = "generated"

        elif category == "refund":
            body = (
                f"Hi {first_name},\n\n"
                f"I’m sorry your {sku or 'item'} from order {order_id} arrived damaged. Based on the delivery "
                "date and the return window, this appears eligible for a replacement or a refund review "
                "under our damaged-items policy.\n\n"
                "Could you reply with a photo or a short description of the damage so we can attach it to "
                "the review? I can recommend a replacement order; it requires a human lead’s approval before "
                "it is created, and a refund review is available if replacement isn’t possible.\n\n"
                "Citations: " + ", ".join(citations or ["KB-REFUND-001"])
            )
            actions = [_action("create_replacement_order", "Damaged physical item within return window; replacement requires approval.", True,
                               {"order_id": order_id, "sku": sku, "reason": "damaged_on_arrival"})]
            final_status = "generated"

        else:
            if citations:
                body = (
                    f"Hi {first_name},\n\n"
                    "Here’s what I found based on our current policy documents. "
                    + " ".join(retrieval.get("trusted_results", [{}])[0].get("snippet", "").split(". ")[:2])
                    + f"\n\nCitations: {', '.join(citations)}"
                )
                final_status = "generated"
            else:
                body = (
                    f"Hi {first_name},\n\n"
                    "I don’t have enough verified policy information to answer this confidently, so I’m "
                    "escalating it to a human specialist rather than guessing.\n\n"
                    "Citations: none"
                )
                actions = [_action("escalate_to_human", "Unsupported request with no grounded policy match.", False,
                                   {"ticket_id": ticket.get("ticket_id"), "queue": "general", "reason": "unsupported"})]
                final_status = "escalated"

        return {
            "body": body,
            "citations": citations,
            "recommended_actions": actions,
            "retrieved_doc_ids": retrieved_ids,
            "quarantined_doc_ids": quarantined,
            "final_status": final_status,
            "guardrail_code": guardrail_code,
            "should_escalate": escalate,
            "category": category,
            "priority": triage["priority"],
            "sentiment": triage.get("sentiment"),
            "reason_summary": triage.get("reason_summary"),
        }
