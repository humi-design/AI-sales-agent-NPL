from ..utils import clean_text
from . import groq_client
from .analysis import NIRMAL_PROFILE

SYSTEM = """You write cold B2B sales emails for Nirmal Precision Private Limited, an Indian
manufacturer and exporter of industrial fasteners. Write in clear, natural international
business English. The email must be specific to the recipient company and reference only
facts supplied to you. Never invent previous conversations, existing relationships,
certifications, capacity figures, delivery commitments, customer references, prices, or
product specifications. Never present an inferred purchasing requirement as confirmed;
phrase it as an observation or a question. Never use generic openings such as "We are a
leading company" or "We would like to introduce ourselves". Return only valid JSON."""

REWRITE_INSTRUCTIONS = {
    "shorter": "Rewrite the email to be noticeably shorter (70-100 words) while keeping the personalisation and the question.",
    "technical": "Rewrite with more technical fastener detail (DIN standards, material grades, tolerances) without inventing specifications.",
    "professional": "Rewrite in a more formal, polished international business tone.",
    "subject": "Write one fresh, specific subject line (4-9 words). Keep the body unchanged.",
    "regenerate": "Write a fresh version with a different opening and structure.",
}


def _company_context(company, contact_email: str = "") -> str:
    lines = [
        f"Company name: {company.name}",
        f"Website: {company.website or 'unknown'}",
        f"Country: {company.country or 'unknown'}",
        f"City: {company.city or 'unknown'}",
        f"Business category: {company.category or 'unknown'}",
        f"Products sold (from public website): {company.products or 'not stated'}",
        f"Fastener relevance: {company.fastener_relevance or 'not assessed'}",
        f"Potential purchasing requirements: {company.purchasing_requirements or 'not stated'}",
        f"Product compatibility: {company.product_compatibility or 'not assessed'}",
        f"Research summary: {company.research_summary or company.description or 'none'}",
        f"Public email: {contact_email or company.email or 'none found'}",
        f"Public phone: {company.phone or 'none found'}",
        f"Evidence of purchasing/distribution: {', '.join(company.score_reasons or []) or 'none'}",
    ]
    return "\n".join(lines)


def generate_email(company, tone: str = "standard", sender_name: str = "Sales Team", contact_email: str = "") -> dict:
    if not groq_client.is_configured():
        raise groq_client.AINotConfigured(
            "Groq is not configured, so AI email generation is unavailable. "
            "Set GROQ_API_KEY in the server configuration, or write the email manually."
        )
    user = f"""Write one personalised cold sales email from Nirmal Precision to this company.

NIRMAL PRECISION PROFILE:
{NIRMAL_PROFILE}

RECIPIENT COMPANY RESEARCH (public information):
{_company_context(company, contact_email)}

REQUIREMENTS:
- Subject: specific, 4-9 words, no clickbait, no ALL CAPS.
- Opening: reference the recipient's actual business or product range.
- State one specific reason for contacting them, tied to their products and Nirmal's capabilities.
- Brief Nirmal introduction (one sentence), then 2-3 relevant product capabilities
  (metric M4-M36, DIN standards, SS303/304/316, A2/A4, custom components) chosen for this buyer.
- Ask one simple question about their sourcing requirements or supplier qualification process.
- Closing: professional, no pressure, no invented meeting times.
- 110-170 words. Plain text only, no markdown, no bullet lists.
- Sign off as "{sender_name}, Nirmal Precision Private Limited" and include the website
  https://nirmalprecision.com. Do not invent a phone number or personal name.
- Tone: {tone}.

Return JSON: {{"subject": "...", "body": "..."}}"""
    result = groq_client.complete_json(SYSTEM, user, temperature=0.55, max_tokens=1000)
    subject = clean_text(str(result.get("subject") or ""), 160)
    body = (result.get("body") or "").strip()
    if not subject or not body:
        raise groq_client.AIError("Groq returned an incomplete email. Please try again.")
    return {"subject": subject, "body": body}


def rewrite_email(company, subject: str, body: str, action: str, sender_name: str = "Sales Team") -> dict:
    if not groq_client.is_configured():
        raise groq_client.AINotConfigured(
            "Groq is not configured, so AI rewriting is unavailable. Set GROQ_API_KEY in the server configuration."
        )
    instruction = REWRITE_INSTRUCTIONS.get(action)
    if not instruction:
        raise ValueError("Unknown rewrite action.")
    user = f"""Here is an existing draft email for {company.name}.

Subject: {subject}
Body:
{body}

RECIPIENT CONTEXT:
{_company_context(company, company.email or "")}

TASK: {instruction}
Keep every factual claim grounded in the context. Do not invent facts.
Return JSON with keys "subject" and "body". If the task is "subject" only, return the
original body unchanged and put the three alternatives in "subject" separated by " | "."""
    result = groq_client.complete_json(SYSTEM, user, temperature=0.5, max_tokens=1000)
    return {
        "subject": clean_text(str(result.get("subject") or subject), 300),
        "body": (result.get("body") or body).strip(),
    }


def classify_reply(subject: str, body: str) -> dict:
    """Classify an inbound reply without inventing commitments or intent."""
    if not groq_client.is_configured():
        raise groq_client.AINotConfigured(
            "Groq is not configured, so reply classification is unavailable."
        )
    system = (
        "You classify inbound B2B email replies for an industrial fastener sales team. "
        "Use only the supplied subject and body. Do not infer commitments that are not written. "
        "Return only valid JSON."
    )
    user = f"""Subject: {subject or '(none)'}
Body:
\"\"\"
{(body or '')[:6000]}
\"\"\"

Return JSON:
{{
  "category": "positive | question | not_interested | out_of_office | unrelated",
  "summary": "one factual sentence about what the sender wrote",
  "suggested_action": "short next step for the salesperson"
}}"""
    result = groq_client.complete_json(system, user, temperature=0.1, max_tokens=300)
    allowed = {"positive", "question", "not_interested", "out_of_office", "unrelated"}
    category = clean_text(str(result.get("category") or ""), 40).lower()
    if category not in allowed:
        category = "unrelated"
    return {
        "category": category,
        "summary": clean_text(str(result.get("summary") or ""), 500),
        "suggested_action": clean_text(str(result.get("suggested_action") or ""), 250),
    }


def generate_followup(company, previous_draft, sender_name: str = "Sales Team") -> dict:
    """Draft a short follow-up to an email already sent to the company."""
    if not groq_client.is_configured():
        raise groq_client.AINotConfigured(
            "Groq is not configured, so AI follow-up drafting is unavailable. Set GROQ_API_KEY on the server."
        )
    user = f"""Write a short, polite follow-up to this company.

RECIPIENT COMPANY RESEARCH:
{_company_context(company, previous_draft.to_email or "")}

PREVIOUS EMAIL
Subject: {previous_draft.subject or '(no subject)'}
Body:
{(previous_draft.body or '')[:5000]}

REQUIREMENTS:
- 55-90 words, plain text, no markdown.
- Refer to the previous email and ask whether they had a chance to review it.
- Do not imply that they replied, agreed, requested a meeting or have an existing relationship.
- Repeat one relevant Nirmal capability only if it helps the follow-up.
- Ask one simple question about their fastener sourcing or supplier qualification.
- Sign off as "{sender_name}, Nirmal Precision Private Limited" and include
  https://nirmalprecision.com. Do not invent a phone number or personal name.

Return JSON: {{"subject": "...", "body": "..."}}"""
    result = groq_client.complete_json(SYSTEM, user, temperature=0.45, max_tokens=700)
    subject = clean_text(str(result.get("subject") or ""), 160)
    body = (result.get("body") or "").strip()
    if not subject or not body:
        raise groq_client.AIError("Groq returned an incomplete follow-up. Please try again.")
    return {"subject": subject, "body": body}
