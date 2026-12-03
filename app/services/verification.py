from __future__ import annotations

import re

from .country_profiles import COUNTRY_PROFILES, profile_for
from .source_classifier import classify_source

COUNTRY_TLDS = {
    "Germany": "de", "France": "fr", "Italy": "it", "Poland": "pl",
    "Netherlands": "nl", "United Kingdom": "uk", "United States": "us",
    "Canada": "ca", "Brazil": "br", "Japan": "jp", "Spain": "es",
    "Belgium": "be", "Austria": "at", "Switzerland": "ch", "Sweden": "se",
    "Denmark": "dk", "Czechia": "cz", "Portugal": "pt", "Ireland": "ie",
    "Mexico": "mx", "Australia": "au", "India": "in", "China": "cn",
    "Turkey": "tr", "South Korea": "kr", "Taiwan": "tw", "Vietnam": "vn",
    "South Africa": "za", "Argentina": "ar", "Chile": "cl", "Colombia": "co",
    "Romania": "ro", "Hungary": "hu", "Greece": "gr",
}
TLD_COUNTRY = {value: key for key, value in COUNTRY_TLDS.items()}


def _domain_country(website: str) -> str:
    host = (website or "").split("://")[-1].split("/")[0].lower()
    tld = host.rsplit(".", 1)[-1] if "." in host else ""
    return TLD_COUNTRY.get(tld, "")


def _text(research: dict) -> str:
    return " ".join(str(research.get(key) or "") for key in ("name", "description", "text")).lower()


def _has_target_name(text: str, country: str) -> bool:
    profile = profile_for(country)
    names = {country.lower(), profile.get("local_name", "").lower()}
    names.update(str(alias).lower() for alias in profile.get("aliases", []))
    return any(name and re.search(rf"\b{re.escape(name)}\b", text) for name in names)


def _has_target_phone(phones: list[str], country: str) -> bool:
    codes = profile_for(country).get("phone_codes") or []
    joined = " ".join(phones or [])
    return any(code in joined for code in codes)


def _has_foreign_phone(phones: list[str], country: str) -> bool:
    codes = set(profile_for(country).get("phone_codes") or [])
    joined = " ".join(phones or [])
    for profile in COUNTRY_PROFILES.values():
        for code in profile.get("phone_codes", []):
            if code not in codes and code in joined:
                return True
    return False


def _has_target_address(text: str, country: str) -> bool:
    profile = profile_for(country)
    return any(re.search(pattern, text, re.IGNORECASE) for pattern in profile.get("address_patterns", []))


def _has_target_legal_form(text: str, country: str) -> bool:
    return any(legal.lower() in text for legal in profile_for(country).get("legal_forms", []))


def verify_company_country(research: dict, analysis: dict, target_country: str) -> dict:
    """Verify a company's target-country presence from public evidence.

    A TLD is a weak signal and is never sufficient on its own. The result is
    deliberately conservative: unverified companies are not saved as leads.
    """
    target = (target_country or "").strip()
    if not target:
        return {
            "status": "unverified", "country": "", "confidence": "none",
            "evidence": ["No target country was supplied."],
        }

    text = _text(research)
    phones = research.get("phones") or []
    website = research.get("website") or ""
    domain_country = _domain_country(website) or research.get("country") or ""
    analysis_country = (analysis.get("country") or "").strip()
    target_name = _has_target_name(text, target)
    target_phone = _has_target_phone(phones, target)
    target_address = _has_target_address(text, target)
    target_legal = _has_target_legal_form(text, target)
    target_tld = bool(domain_country) and domain_country == target
    foreign_phone = _has_foreign_phone(phones, target)

    evidence: list[str] = []
    if target_address:
        evidence.append("registered/contact address matches the target country format")
    if target_phone:
        evidence.append("telephone number uses the target country code")
    if target_legal:
        evidence.append("company legal form is consistent with the target country")
    if target_name:
        evidence.append("company page explicitly names the target country")
    if target_tld:
        evidence.append("website uses the target country TLD")
    if analysis_country:
        evidence.append(f"AI assessment reports country: {analysis_country}")

    # Strong deterministic evidence wins.
    if target_address or target_phone or (target_legal and target_name):
        if foreign_phone and not target_phone:
            return {
                "status": "foreign", "country": domain_country or "",
                "confidence": "medium",
                "evidence": evidence + ["foreign telephone country code detected"],
            }
        return {
            "status": "verified", "country": target, "confidence": "high",
            "evidence": evidence,
        }

    # A foreign TLD plus foreign phone or address is a negative signal.
    if domain_country and domain_country != target:
        return {
            "status": "foreign", "country": domain_country, "confidence": "medium",
            "evidence": evidence + [f"website is associated with {domain_country}, not {target}"],
        }

    # A country TLD alone is not enough. Require a second independent signal.
    if target_tld and target_legal:
        return {
            "status": "verified", "country": target, "confidence": "medium",
            "evidence": evidence,
        }

    if analysis_country and analysis_country != target:
        return {
            "status": "foreign", "country": analysis_country, "confidence": "low",
            "evidence": evidence,
        }

    # For countries without a registered address/phone profile, require an
    # explicit country name plus a plausible postal code. This is still
    # conservative and is marked medium confidence.
    if target_name and re.search(r"\b\d{3,6}\b", text):
        return {
            "status": "verified", "country": target, "confidence": "medium",
            "evidence": evidence + ["country name and postal code found on company page"],
        }

    return {
        "status": "unverified", "country": "", "confidence": "none",
        "evidence": evidence or ["No deterministic country evidence found."],
    }


def source_is_company(url: str, title: str = "", snippet: str = "") -> bool:
    return classify_source(url, title, snippet)["is_company"]
