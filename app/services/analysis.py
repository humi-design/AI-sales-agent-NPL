from __future__ import annotations
import re

from ..models import DEFAULT_BUYER_CATEGORIES, DEFAULT_COUNTRIES
from ..utils import clean_text
from . import groq_client
from .country_profiles import detect_country, localized_queries, profile_for
from .qualification import BUYER_STATUSES, qualify_buyer

NIRMAL_PROFILE = """
Nirmal Precision Private Limited (https://nirmalprecision.com) is an Indian manufacturer
and exporter of industrial fasteners. Products: metric fasteners M4-M36, DIN-standard
fasteners and components, carbon steel fasteners, stainless steel SS303/SS304/SS316,
A2 and A4 stainless steel grades, and custom / drawing-based components.
Target markets: Germany, Italy, France, Poland, Netherlands, United Kingdom, USA, Canada
and other European / North American markets.
Target buyers: fastener importers, fastener distributors, industrial wholesalers,
fastener stockists, OEM manufacturers, automotive component manufacturers, industrial
suppliers and engineering procurement companies.
""".strip()

COUNTRY_ALIASES = {
    "germany": "Germany", "deutschland": "Germany", "de": "Germany", "german": "Germany",
    "italy": "Italy", "italia": "Italy", "it": "Italy", "italian": "Italy",
    "france": "France", "fr": "France", "french": "France",
    "poland": "Poland", "polska": "Poland", "pl": "Poland", "polish": "Poland",
    "netherlands": "Netherlands", "holland": "Netherlands", "nl": "Netherlands",
    "dutch": "Netherlands",
    "uk": "United Kingdom", "united kingdom": "United Kingdom", "england": "United Kingdom",
    "britain": "United Kingdom", "gb": "United Kingdom",
    "usa": "United States", "us": "United States", "united states": "United States",
    "america": "United States", "u.s.": "United States", "u.s.a.": "United States",
    "canada": "Canada", "ca": "Canada", "canadian": "Canada",
    "austria": "Austria", "switzerland": "Switzerland", "belgium": "Belgium",
    "spain": "Spain", "sweden": "Sweden", "denmark": "Denmark", "finland": "Finland",
    "norway": "Norway", "czechia": "Czechia", "czech republic": "Czechia",
    "portugal": "Portugal", "ireland": "Ireland",
}

CATEGORY_HINTS = {
    "Fastener importer": ("importer", "import", "einfuhr", "importatore", "importateur", "importeur", "importator"),
    "Fastener distributor": ("distributor", "distribution", "distributore", "distributeur", "dystrybutor"),
    "Industrial wholesaler": ("wholesaler", "wholesale", "grosshandel", "großhandel", "ingrosso", "grossiste", "hurt"),
    "Fastener stockist": ("stockist", "stock", "lager", "magazzino", "stockage", "magazyn"),
    "OEM manufacturer": ("oem", "manufacturer", "hersteller", "produttore", "fabricant", "producent"),
    "Automotive component manufacturer": ("automotive", "automobil", "vehicle", "fahrzeug"),
    "Industrial supplier": ("industrial supplier", "industrial supplies", "industriebedarf", "forniture industriali"),
    "Engineering procurement company": ("procurement", "purchasing", "einkauf", "acquisti", "achats", "zakupy", "sourcing"),
}

PRODUCT_TERMS = (
    "fastener", "fasteners", "screw", "screws", "bolt", "bolts", "nut", "nuts",
    "washer", "washers", "din ", "din9", "metric", "stainless", "a2", "a4",
    "ss304", "ss316", "thread", "fixing", "fixings", "schrauben", "muttern",
    "befestigung", "viti", "bulloni", "visserie", "boulons", "śruby", "nakrętki",
    "bouten", "moeren", "bevestiging",
)
DISTRIBUTOR_TERMS = (
    "distributor", "importer", "wholesale", "wholesaler", "stockist", "supplier",
    "trader", "trade", "handel", "großhandel", "grosshandel", "importeur",
    "distributeur", "grossiste", "importateur", "distributore", "importatore",
    "grossista", "dystrybutor", "hurtownia", "groothandel",
)
NON_COMPANY_TERMS = (
    "software", "erp", "saas", "marketplace", "directory",
    "magazine", "recruitment", "job board", "cloud platform",
)
PURCHASING_TERMS = (
    "purchasing", "procurement", "sourcing", "supplier", "lieferant", "einkauf",
    "acquisti", "approvvigionamento", "achats", "zakupy", "inkoop", "rfq",
    "request for quotation",
)

ANALYSIS_SYSTEM = """You are a B2B sales research analyst for Nirmal Precision, an Indian
industrial fastener manufacturer. Analyse only the supplied public website text and search
snippet. Never invent contact names, email addresses, phone numbers, import volumes,
customer relationships, certifications or product availability. You may describe potential
purchasing requirements or product compatibility only when the supplied text supports the
inference; otherwise say it is not stated. If a fact is not present in the supplied text,
list it under missing_information instead.
Return only valid JSON."""

ANALYSIS_SCHEMA = """{
  "is_relevant": true|false,
  "company_name": "official company name if visible, else empty string",
  "country": "country if visible, else empty string",
  "city": "city if visible, else empty string",
  "buyer_category": "one of: Fastener importer, Fastener distributor, Industrial wholesaler, Fastener stockist, OEM manufacturer, Automotive component manufacturer, Industrial supplier, Engineering procurement company, Not a fastener buyer",
  "buyer_status": "one of: confirmed_buyer, potential_buyer, manufacturer, not_a_buyer, unverified",
  "products_sold": "products mentioned in the supplied text, or empty string",
  "fastener_relevance": "assessment grounded in quoted product evidence",
  "potential_purchasing_requirements": "potential sourcing needs implied by the supplied text; say 'not stated' when not evidenced",
  "product_compatibility": "which Nirmal product families could match this buyer, grounded only in supplied evidence",
  "description": "1-2 factual sentences using only supplied facts",
  "scores": {
    "product_relevance": 0-30,
    "buyer_relevance": 0-25,
    "geographic_fit": 0-15,
    "purchasing_evidence": 0-15,
    "contact_availability": 0-10,
    "information_quality": 0-5
  },
  "score_reasons": ["short evidence-based reason", "..."],
  "missing_information": ["what could not be verified", "..."],
  "recommended_action": "short next step",
  "summary": "2-3 sentence research summary for a salesperson"
}"""


def _norm_country(value: str) -> str:
    key = clean_text(value).lower().strip(".")
    if not key:
        return ""
    profile = profile_for(key)
    if profile.get("name") and profile["name"] != "Unknown":
        return profile["name"]
    return COUNTRY_ALIASES.get(key, "")


def _detect_countries(text: str) -> list[str]:
    lower = text.lower()
    found = []
    for alias, country in COUNTRY_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", lower) and country not in found:
            found.append(country)
    return found


def _detect_category(text: str) -> str:
    lower = text.lower()
    for category, hints in CATEGORY_HINTS.items():
        if any(hint in lower for hint in hints):
            return category
    return ""


def heuristic_interpret(text: str, defaults: dict | None = None) -> dict:
    defaults = defaults or {}
    countries = _detect_countries(text)
    detected = detect_country(text)
    if detected and detected not in countries:
        countries.insert(0, detected)
    category = _detect_category(text)
    keywords = [k for k in defaults.get("product_keywords", []) if k.lower() in text.lower()]
    if not keywords:
        keywords = ["Fastener distributor", "Fastener importer"]
    product_terms = re.findall(r"\b(?:DIN\s?\d{3,4}|A2|A4|SS\s?30[34]|SS\s?316|M\d{1,2})\b", text, re.I)
    return {
        "countries": countries,
        "buyer_categories": [category] if category else [],
        "product_keywords": keywords[:4],
        "technical_terms": [t.upper().replace(" ", "") for t in product_terms][:6],
        "search_queries": [],
        "interpreted_by": "heuristic",
        "notes": "Parsed without AI (Groq not configured).",
    }


def interpret_query(text: str, settings) -> dict:
    defaults = {
        "countries": settings.countries(),
        "buyer_categories": settings.categories(),
        "product_keywords": settings.keywords(),
    }
    if not groq_client.is_configured():
        result = heuristic_interpret(text, defaults)
        if not result["countries"]:
            result["countries"] = settings.countries()[:3]
        return result

    system = (
        "You convert a natural-language B2B buyer-search request into structured search "
        "parameters for an industrial fastener manufacturer. Use only these target countries: "
        f"{', '.join(DEFAULT_COUNTRIES + ['Austria', 'Switzerland', 'Belgium', 'Spain', 'Sweden', 'Denmark', 'Czechia', 'Portugal', 'Ireland'])}. "
        "Return only valid JSON."
    )
    user = f"""Request: "{text}"

Nirmal Precision sells: metric M4-M36, DIN standard, carbon steel, SS303/304/316,
A2/A4 stainless steel fasteners and custom components.

Return JSON with this shape:
{{
  "countries": ["..."],
  "buyer_categories": ["one or more of: {', '.join(DEFAULT_BUYER_CATEGORIES)}"],
  "product_keywords": ["specific fastener / product terms from the request or implied, e.g. DIN 933, A2 stainless steel"],
  "technical_terms": ["DIN 933", "A2", "M8"],
  "search_queries": ["4-6 concise web search queries combining product, buyer type and country. Use the target country's primary business language first, then supplementary English queries. Do not use site: operators or social media."],
  "notes": "one sentence on how you interpreted the request"
}}
If the request names no country, choose the 3 most relevant default markets and say so in notes.
If the request names no product, use generic fastener distributor/importer terms."""
    try:
        result = groq_client.complete_json(system, user, temperature=0.1, max_tokens=900)
    except Exception:
        result = heuristic_interpret(text, defaults)
        if not result["countries"]:
            result["countries"] = settings.countries()[:3]
        return result

    countries = []
    for value in result.get("countries") or []:
        country = _norm_country(str(value))
        if country and country not in countries:
            countries.append(country)
    if not countries:
        countries = settings.countries()[:3]
    categories = [str(c) for c in (result.get("buyer_categories") or []) if str(c).strip()]
    keywords = [clean_text(str(k), 120) for k in (result.get("product_keywords") or []) if str(k).strip()]
    queries = [clean_text(str(q), 220) for q in (result.get("search_queries") or []) if str(q).strip()]
    return {
        "countries": countries[:6],
        "buyer_categories": categories[:4],
        "product_keywords": keywords[:5],
        "technical_terms": [clean_text(str(t), 40) for t in (result.get("technical_terms") or [])][:6],
        "search_queries": queries[:6],
        "interpreted_by": "groq",
        "notes": clean_text(str(result.get("notes") or ""), 300),
    }


def build_queries(params: dict, max_queries: int = 6) -> list[str]:
    queries = [q for q in params.get("search_queries", []) if q]
    if queries:
        return queries[:max_queries]
    countries = params.get("countries") or DEFAULT_COUNTRIES[:3]
    keywords = params.get("product_keywords") or ["Fastener distributor"]
    technical = params.get("technical_terms") or []
    for country in countries:
        for query in localized_queries(country, keywords, technical, limit=max_queries):
            if query not in queries:
                queries.append(query)
            if len(queries) >= max_queries:
                return queries[:max_queries]
    return queries[:max_queries]


def _clamp(value, maximum: int) -> int:
    try:
        number = int(round(float(value)))
    except (TypeError, ValueError):
        return 0
    return max(0, min(maximum, number))


def qualification_for(score: int) -> str:
    if score >= 75:
        return "High"
    if score >= 55:
        return "Medium"
    if score >= 35:
        return "Low"
    return "Not a fit"


def analyze_company(research: dict, params: dict, source_type: str = "company") -> dict:
    """Return a normalized analysis dict. Uses Groq; falls back to a transparent heuristic."""
    if groq_client.is_configured():
        try:
            result = _groq_analysis(research, params)
        except Exception as exc:
            from flask import current_app

            current_app.logger.warning("Groq company analysis failed, using heuristic: %s", exc)
            result = _heuristic_analysis(research, params)
            result["notes"] = "Heuristic assessment only: Groq AI is not configured or unavailable."
    else:
        result = _heuristic_analysis(research, params)
        result["notes"] = "Heuristic assessment only: Groq AI is not configured or unavailable."
    if source_type != "company":
        result["is_relevant"] = False
        result["buyer_status"] = "not_a_buyer"
        result["score"] = min(int(result.get("score") or 0), 25)
    elif result.get("buyer_status") not in BUYER_STATUSES:
        result["buyer_status"] = "unverified"
    return result


def _groq_analysis(research: dict, params: dict) -> dict:
    text = clean_text(research.get("text", ""), 6000)
    user = f"""Target search parameters: {params.get('countries')} / {params.get('buyer_categories')} / {params.get('product_keywords')}

Company website: {research.get('website')}
Page title: {research.get('name')}
Meta description: {research.get('description')}
Public emails found on site: {', '.join(research.get('emails') or []) or 'none'}
Public phones found on site: {', '.join(research.get('phones') or []) or 'none'}
Website text (truncated):
\"\"\"
{text}
\"\"\"

Score with this rubric (max points): product_relevance 30, buyer_relevance 25,
geographic_fit 15, purchasing_evidence 15, contact_availability 10, information_quality 5.
Set is_relevant=false if the site is not an actual company that could buy or distribute fasteners.
Return JSON exactly matching:
{ANALYSIS_SCHEMA}"""
    raw = groq_client.complete_json(ANALYSIS_SYSTEM, user, temperature=0.15, max_tokens=1400)
    scores = raw.get("scores") or {}
    components = {
        "product_relevance": _clamp(scores.get("product_relevance"), 30),
        "buyer_relevance": _clamp(scores.get("buyer_relevance"), 25),
        "geographic_fit": _clamp(scores.get("geographic_fit"), 15),
        "purchasing_evidence": _clamp(scores.get("purchasing_evidence"), 15),
        "contact_availability": _clamp(scores.get("contact_availability"), 10),
        "information_quality": _clamp(scores.get("information_quality"), 5),
    }
    total = sum(components.values())
    is_relevant = bool(raw.get("is_relevant")) and total >= 30
    return {
        "is_relevant": is_relevant,
        "company_name": clean_text(str(raw.get("company_name") or ""), 200),
        "country": _norm_country(str(raw.get("country") or "")) or clean_text(str(raw.get("country") or ""), 80),
        "city": clean_text(str(raw.get("city") or ""), 120),
        "buyer_category": clean_text(str(raw.get("buyer_category") or ""), 120),
        "buyer_status": (
            str(raw.get("buyer_status") or "unverified")
            if str(raw.get("buyer_status") or "unverified") in BUYER_STATUSES else "unverified"
        ),
        "products_sold": clean_text(str(raw.get("products_sold") or ""), 600),
        "fastener_relevance": clean_text(str(raw.get("fastener_relevance") or ""), 800),
        "potential_purchasing_requirements": clean_text(str(raw.get("potential_purchasing_requirements") or ""), 800),
        "product_compatibility": clean_text(str(raw.get("product_compatibility") or ""), 800),
        "description": clean_text(str(raw.get("description") or ""), 700),
        "scores": components,
        "score": total,
        "qualification": qualification_for(total) if is_relevant else "Not a fit",
        "score_reasons": [clean_text(str(r), 300) for r in (raw.get("score_reasons") or [])][:8],
        "missing_information": [clean_text(str(r), 200) for r in (raw.get("missing_information") or [])][:8],
        "recommended_action": clean_text(str(raw.get("recommended_action") or ""), 250),
        "summary": clean_text(str(raw.get("summary") or ""), 1200),
        "analysis_source": "groq",
        "notes": "",
    }


def _heuristic_analysis(research: dict, params: dict) -> dict:
    text = (research.get("text") or "").lower()
    name = research.get("name") or research.get("domain") or ""
    description = research.get("description") or ""

    product_hits = sorted({term.strip() for term in PRODUCT_TERMS if term in text})
    distributor_hits = sorted({term for term in DISTRIBUTOR_TERMS if term in text})
    purchasing_hits = sorted({term for term in PURCHASING_TERMS if term in text})
    non_company_hits = sorted({term for term in NON_COMPANY_TERMS if term in text})
    country = research.get("country") or ""
    target_countries = params.get("countries") or []
    emails = research.get("emails") or []
    phones = research.get("phones") or []

    product_score = min(30, len(product_hits) * 5)
    if re.search(r"\b(din\s?\d{3,4}|a2|a4|ss\s?30[34]|ss\s?316|m\d{1,2})\b", text):
        product_score = min(30, product_score + 6)
    buyer_score = min(25, len(distributor_hits) * 6)
    if not distributor_hits:
        buyer_score = min(buyer_score, 6)
    if not country:
        geo_score = 0
    elif not target_countries or country in target_countries:
        geo_score = 15
    else:
        geo_score = 3
    purchasing_score = min(15, len(purchasing_hits) * 4)
    contact_score = (6 if emails else 0) + (2 if phones else 0) + (2 if research.get("contact_page") else 0)
    quality_score = (2 if description else 0) + (2 if research.get("pages_fetched", 0) > 1 else 0) + (1 if name else 0)
    components = {
        "product_relevance": product_score,
        "buyer_relevance": buyer_score,
        "geographic_fit": geo_score,
        "purchasing_evidence": purchasing_score,
        "contact_availability": contact_score,
        "information_quality": quality_score,
    }
    total = sum(components.values())
    is_non_company = bool(non_company_hits)
    buyer_status = qualify_buyer(research, {"buyer_category": _detect_category(text) or "Industrial supplier", "score": total})["status"]
    is_relevant = (
        total >= 40
        and product_score >= 10
        and buyer_score >= 6
        and buyer_status in ("confirmed_buyer", "potential_buyer")
        and not is_non_company
    )
    if is_non_company:
        total = min(total, 25)
    reasons = []
    if product_hits:
        reasons.append("Website mentions fastener-related terms: " + ", ".join(product_hits[:8]) + ".")
    if distributor_hits:
        reasons.append("Website mentions distribution/trading terms: " + ", ".join(distributor_hits[:6]) + ".")
    if country:
        reasons.append(f"Country detected from public website: {country}.")
    if emails:
        reasons.append("Public business email found on the website.")
    if purchasing_hits:
        reasons.append("Website mentions purchasing/sourcing terms: " + ", ".join(purchasing_hits[:5]) + ".")
    if non_company_hits:
        reasons.append("Website appears to be a service/platform rather than a fastener buyer: " + ", ".join(non_company_hits[:4]) + ".")
    missing = []
    if not emails:
        missing.append("No public business email found")
    if not phones:
        missing.append("No public phone number found")
    if not country:
        missing.append("Country not confirmed")
    if not research.get("contact_page"):
        missing.append("No contact page detected")
    missing.append("Purchasing intent not verified")
    return {
        "is_relevant": is_relevant,
        "company_name": clean_text(name, 200),
        "country": country,
        "city": "",
        "buyer_category": _detect_category(text) or "Industrial supplier",
        "buyer_status": buyer_status,
        "products_sold": ", ".join(product_hits[:10]),
        "fastener_relevance": (
            "Public website text contains fastener product terms." if product_hits
            else "No fastener product terms were found in the public website text."
        ),
        "potential_purchasing_requirements": (
            "Public text mentions purchasing/sourcing terms: " + ", ".join(purchasing_hits[:6]) + ". Specific requirements are not confirmed."
            if purchasing_hits else "Not stated in the public website text."
        ),
        "product_compatibility": (
            "Public text mentions " + ", ".join(product_hits[:8]) + "; possible overlap with Nirmal's metric, DIN, carbon steel or stainless steel ranges. Confirm against drawings and specifications."
            if product_hits else "No fastener product overlap could be established from the public text."
        ),
        "description": description,
        "scores": components,
        "score": total,
        "qualification": qualification_for(total) if is_relevant else "Not a fit",
        "score_reasons": reasons or ["Limited public information available for assessment."],
        "missing_information": missing[:6],
        "recommended_action": "Review the website and look for a named purchasing contact before emailing."
        if emails else "Find a public purchasing contact before outreach.",
        "summary": clean_text(
            (f"{name} is a company based in {country}. " if country
             else f"{name} is a company whose country could not be confirmed. ")
            + f"Public website text {'mentions' if product_hits else 'does not mention'} fastener products"
            + (f" and lists the public email {emails[0]}." if emails else " and lists no public email."),
            600,
        ),
        "analysis_source": "heuristic",
        "notes": "",
    }
