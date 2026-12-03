from __future__ import annotations

import re

LANGUAGE_TERMS = {
    "de": {
        "fastener": "Schrauben",
        "fasteners": "Verbindungselemente",
        "distributor": "Händler",
        "wholesale": "Großhandel",
        "importer": "Importeur",
        "stainless": "Edelstahl",
        "industrial": "Industrie",
        "supplier": "Lieferant",
    },
    "fr": {
        "fastener": "vis",
        "fasteners": "fixations industrielles",
        "distributor": "distributeur",
        "wholesale": "grossiste",
        "importer": "importateur",
        "stainless": "inox",
        "industrial": "industriel",
        "supplier": "fournisseur",
    },
    "pl": {
        "fastener": "śruby",
        "fasteners": "elementy złączne",
        "distributor": "dystrybutor",
        "wholesale": "hurt",
        "importer": "importer",
        "stainless": "stal nierdzewna",
        "industrial": "przemysłowy",
        "supplier": "dostawca",
    },
    "pt": {
        "fastener": "parafusos",
        "fasteners": "fixadores",
        "distributor": "distribuidor",
        "wholesale": "atacado",
        "importer": "importador",
        "stainless": "inox",
        "industrial": "industrial",
        "supplier": "fornecedor",
    },
    "ja": {
        "fastener": "ファスナー",
        "fasteners": "締結部品",
        "distributor": "販売店",
        "wholesale": "卸売",
        "importer": "輸入業者",
        "stainless": "ステンレス",
        "industrial": "産業用",
        "supplier": "サプライヤー",
    },
    "it": {
        "fastener": "viti",
        "fasteners": "elementi di fissaggio",
        "distributor": "distributore",
        "wholesale": "ingrosso",
        "importer": "importatore",
        "stainless": "inox",
        "industrial": "industriale",
        "supplier": "fornitore",
    },
    "nl": {
        "fastener": "schroeven",
        "fasteners": "bevestigingsmiddelen",
        "distributor": "distributeur",
        "wholesale": "groothandel",
        "importer": "importeur",
        "stainless": "roestvrij staal",
        "industrial": "industrieel",
        "supplier": "leverancier",
    },
    "es": {
        "fastener": "tornillos",
        "fasteners": "elementos de fijación",
        "distributor": "distribuidor",
        "wholesale": "mayorista",
        "importer": "importador",
        "stainless": "inoxidable",
        "industrial": "industrial",
        "supplier": "proveedor",
    },
    "en": {
        "fastener": "fastener",
        "fasteners": "fasteners",
        "distributor": "distributor",
        "wholesale": "wholesaler",
        "importer": "importer",
        "stainless": "stainless steel",
        "industrial": "industrial",
        "supplier": "supplier",
    },
}


def _profile(code, name, local_name, languages, aliases, phone_codes, legal_forms, address_patterns):
    return {
        "code": code,
        "name": name,
        "local_name": local_name,
        "languages": languages,
        "aliases": aliases,
        "phone_codes": phone_codes,
        "legal_forms": legal_forms,
        "address_patterns": address_patterns,
    }


COUNTRY_PROFILES = {
    "Germany": _profile(
        "DE", "Germany", "Deutschland", ["de", "en"],
        ["germany", "deutschland", "german", "allemagne", "alemania", "germania"],
        ["+49"], ["GmbH", "GmbH & Co. KG", "AG", "KG", "UG", "OHG", "e.K."],
        [r"\b\d{5}\s+[A-ZÄÖÜ][\w.\-]+"],
    ),
    "France": _profile(
        "FR", "France", "France", ["fr", "en"],
        ["france", "french", "francia", "franciaország"],
        ["+33"], ["SARL", "SAS", "SA", "EURL", "SNC"],
        [r"\b\d{5}\s+[A-ZÀÂÇÉÈÊËÎÏÔÛÙÜŸ][\w.\-]+"],
    ),
    "United States": _profile(
        "US", "United States", "USA", ["en", "es"],
        ["united states", "usa", "u.s.", "u.s.a.", "america", "american"],
        ["+1"], ["Inc.", "LLC", "Corp.", "Corporation", "Co.", "LP", "Ltd."],
        [r"\b[A-Z]{2}\s+\d{5}(?:-\d{4})?\b", r"\b\d{5}(?:-\d{4})?\b"],
    ),
    "Poland": _profile(
        "PL", "Poland", "Polska", ["pl", "en"],
        ["poland", "polska", "polish", "pologne", "polonia"],
        ["+48"], ["Sp. z o.o.", "S.A.", "sp.k.", "s.c."],
        [r"\b\d{2}-\d{3}\s+[A-ZĄĆĘŁŃÓŚŹŻ][\w.\-]+"],
    ),
    "Brazil": _profile(
        "BR", "Brazil", "Brasil", ["pt", "en"],
        ["brazil", "brasil", "brazilian", "brésil", "brasil"],
        ["+55"], ["Ltda.", "S.A.", "ME", "EPP"],
        [r"\b\d{5}-\d{3}\b", r"\b\d{8}\b"],
    ),
    "Japan": _profile(
        "JP", "Japan", "日本", ["ja", "en"],
        ["japan", "japanese", "japón", "japon", "日本"],
        ["+81"], ["株式会社", "有限会社", "合同会社", "K.K.", "Co., Ltd."],
        [r"〒\s?\d{3}-\d{4}", r"\b\d{3}-\d{4}\b"],
    ),
    "Canada": _profile(
        "CA", "Canada", "Canada", ["en", "fr"],
        ["canada", "canadian", "canadá"],
        ["+1"], ["Inc.", "Ltd.", "Corp.", "ULC", "LP"],
        [r"\b[A-Z]\d[A-Z]\s?\d[A-Z]\d\b"],
    ),
    "Italy": _profile(
        "IT", "Italy", "Italia", ["it", "en"],
        ["italy", "italia", "italian", "italie", "italia"],
        ["+39"], ["S.r.l.", "S.p.A.", "S.n.c.", "S.a.s."],
        [r"\b\d{5}\s+[A-Z][\w.\-]+"],
    ),
    "Netherlands": _profile(
        "NL", "Netherlands", "Nederland", ["nl", "en"],
        ["netherlands", "nederland", "holland", "dutch", "pays-bas", "países bajos"],
        ["+31"], ["B.V.", "N.V.", "V.O.F.", "C.V."],
        [r"\b\d{4}\s?[A-Z]{2}\s+[A-Z][\w.\-]+"],
    ),
    "United Kingdom": _profile(
        "GB", "United Kingdom", "United Kingdom", ["en"],
        ["united kingdom", "uk", "great britain", "britain", "england", "scotland", "wales"],
        ["+44"], ["Ltd", "Limited", "PLC", "LLP"],
        [r"\b[A-Z]{1,2}\d[A-Z\d]?\s?\d[A-Z]{2}\b"],
    ),
    "Spain": _profile(
        "ES", "Spain", "España", ["es", "en"],
        ["spain", "españa", "espana", "spanish", "espagne"],
        ["+34"], ["S.L.", "S.A.", "S.L.U."],
        [r"\b\d{5}\s+[A-Z][\w.\-]+"],
    ),
    "Belgium": _profile(
        "BE", "Belgium", "België", ["nl", "fr", "en"],
        ["belgium", "belgië", "belgique", "belgian", "bélgica"],
        ["+32"], ["BVBA", "NV", "SA", "SPRL"],
        [r"\b\d{4}\s+[A-Z][\w.\-]+"],
    ),
    "Austria": _profile(
        "AT", "Austria", "Österreich", ["de", "en"],
        ["austria", "österreich", "osterreich", "austrian", "autriche"],
        ["+43"], ["GmbH", "AG", "KG", "OG"],
        [r"\b\d{4}\s+[A-ZÄÖÜ][\w.\-]+"],
    ),
    "Switzerland": _profile(
        "CH", "Switzerland", "Schweiz", ["de", "fr", "it", "en"],
        ["switzerland", "schweiz", "suisse", "svizzera", "swiss"],
        ["+41"], ["GmbH", "AG", "SA", "Sagl"],
        [r"\b\d{4}\s+[A-ZÄÖÜ][\w.\-]+"],
    ),
    "Sweden": _profile(
        "SE", "Sweden", "Sverige", ["sv", "en"],
        ["sweden", "sverige", "swedish", "suède"],
        ["+46"], ["AB", "HB"],
        [r"\b\d{3}\s?\d{2}\s+[A-ZÅÄÖ][\w.\-]+"],
    ),
    "Denmark": _profile(
        "DK", "Denmark", "Danmark", ["da", "en"],
        ["denmark", "danmark", "danish", "danemark"],
        ["+45"], ["A/S", "ApS", "I/S"],
        [r"\b\d{4}\s+[A-ZÆØÅ][\w.\-]+"],
    ),
    "Czechia": _profile(
        "CZ", "Czechia", "Česko", ["cs", "en"],
        ["czechia", "czech republic", "česko", "czech", "tchéquie"],
        ["+420"], ["s.r.o.", "a.s.", "v.o.s."],
        [r"\b\d{3}\s?\d{2}\s+[A-ZČŘŠŽ][\w.\-]+"],
    ),
    "Portugal": _profile(
        "PT", "Portugal", "Portugal", ["pt", "en"],
        ["portugal", "portuguese", "português"],
        ["+351"], ["Lda.", "S.A.", "Unipessoal Lda."],
        [r"\b\d{4}-\d{3}\s+[A-Z][\w.\-]+"],
    ),
    "Ireland": _profile(
        "IE", "Ireland", "Ireland", ["en", "ga"],
        ["ireland", "irish", "éire", "eire"],
        ["+353"], ["Ltd", "DAC", "CLG"],
        [r"\b[A-Z]\d{2}\s?[A-Z\d]{4}\b"],
    ),
    "Mexico": _profile(
        "MX", "Mexico", "México", ["es", "en"],
        ["mexico", "méxico", "mexican", "mexique"],
        ["+52"], ["S.A. de C.V.", "S. de R.L.", "S.A.P.I."],
        [r"\b\d{5}\b"],
    ),
    "Australia": _profile(
        "AU", "Australia", "Australia", ["en"],
        ["australia", "australian", "australie"],
        ["+61"], ["Pty Ltd", "Ltd", "Inc."],
        [r"\b\d{4}\b"],
    ),
    "India": _profile(
        "IN", "India", "India", ["en", "hi"],
        ["india", "indian", "inde", "indien"],
        ["+91"], ["Pvt Ltd", "Private Limited", "Ltd", "LLP"],
        [r"\b\d{6}\b"],
    ),
    "China": _profile(
        "CN", "China", "China", ["zh", "en"],
        ["china", "chinese", "中国", "chine"],
        ["+86"], ["Co., Ltd.", "Ltd.", "有限公司"],
        [r"\b\d{6}\b"],
    ),
    "Turkey": _profile(
        "TR", "Turkey", "Türkiye", ["tr", "en"],
        ["turkey", "türkiye", "turkiye", "turkish", "turquie"],
        ["+90"], ["A.Ş.", "Ltd. Şti.", "AS"],
        [r"\b\d{5}\b"],
    ),
    "United Arab Emirates": _profile(
        "AE", "United Arab Emirates", "UAE", ["en", "ar"],
        ["united arab emirates", "uae", "emirates", "dubai", "abu dhabi"],
        ["+971"], ["LLC", "FZE", "FZCO", "PJSC"],
        [r"\bP\.?O\.?\s?Box\s?\d+\b"],
    ),
    "South Korea": _profile(
        "KR", "South Korea", "대한민국", ["ko", "en"],
        ["south korea", "korea", "republic of korea", "korean", "corée du sud"],
        ["+82"], ["Co., Ltd.", "Ltd.", "주식회사"],
        [r"\b\d{5}\b"],
    ),
    "Taiwan": _profile(
        "TW", "Taiwan", "台灣", ["zh", "en"],
        ["taiwan", "taiwanese", "台灣", "formosa"],
        ["+886"], ["Co., Ltd.", "Ltd.", "股份有限公司"],
        [r"\b\d{3}\b"],
    ),
    "Vietnam": _profile(
        "VN", "Vietnam", "Việt Nam", ["vi", "en"],
        ["vietnam", "viet nam", "vietnamese", "việt nam"],
        ["+84"], ["Co., Ltd.", "JSC", "LLC"],
        [r"\b\d{5,6}\b"],
    ),
    "South Africa": _profile(
        "ZA", "South Africa", "South Africa", ["en", "af"],
        ["south africa", "south african", "afrique du sud"],
        ["+27"], ["Pty Ltd", "Ltd", "CC"],
        [r"\b\d{4}\b"],
    ),
    "Argentina": _profile(
        "AR", "Argentina", "Argentina", ["es", "en"],
        ["argentina", "argentinian", "argentine"],
        ["+54"], ["S.A.", "S.R.L.", "S.A.S."],
        [r"\b[A-Z]\d{4}[A-Z]{3}\b"],
    ),
    "Chile": _profile(
        "CL", "Chile", "Chile", ["es", "en"],
        ["chile", "chilean", "chili"],
        ["+56"], ["S.A.", "SpA", "Ltda."],
        [r"\b\d{7}\b"],
    ),
    "Colombia": _profile(
        "CO", "Colombia", "Colombia", ["es", "en"],
        ["colombia", "colombian", "colombie"],
        ["+57"], ["S.A.S.", "S.A.", "Ltda."],
        [r"\b\d{6}\b"],
    ),
    "Romania": _profile(
        "RO", "Romania", "România", ["ro", "en"],
        ["romania", "românia", "romanian", "roumanie"],
        ["+40"], ["S.R.L.", "S.A.", "PFA"],
        [r"\b\d{6}\b"],
    ),
    "Hungary": _profile(
        "HU", "Hungary", "Magyarország", ["hu", "en"],
        ["hungary", "magyarország", "hungarian", "hongrie"],
        ["+36"], ["Kft.", "Zrt.", "Bt."],
        [r"\b\d{4}\b"],
    ),
    "Greece": _profile(
        "GR", "Greece", "Ελλάδα", ["el", "en"],
        ["greece", "ελλάδα", "greek", "grèce"],
        ["+30"], ["A.E.", "E.P.E.", "I.K.E."],
        [r"\b\d{3}\s?\d{2}\b"],
    ),
}


def _normalize(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def profile_for(country: str) -> dict:
    """Return a country profile, or a safe English fallback for any country."""
    raw = (country or "").strip()
    key = _normalize(raw)
    if key:
        for name, profile in COUNTRY_PROFILES.items():
            if key == _normalize(name) or key in {_normalize(a) for a in profile["aliases"]}:
                return profile
    return {
        "code": "",
        "name": raw or "Unknown",
        "local_name": raw or "Unknown",
        "languages": ["en"],
        "aliases": [key] if key else [],
        "phone_codes": [],
        "legal_forms": [],
        "address_patterns": [],
    }


def country_names() -> list[str]:
    return list(COUNTRY_PROFILES)


def detect_country(text: str) -> str:
    lower = (text or "").lower()
    for name, profile in sorted(
        COUNTRY_PROFILES.items(), key=lambda item: max(len(a) for a in item[1]["aliases"]), reverse=True
    ):
        for alias in sorted(profile["aliases"], key=len, reverse=True):
            if re.search(rf"\b{re.escape(alias)}\b", lower):
                return name
    # Fallback for a country not in the registry: "in Brazil", "for Vietnam", etc.
    match = re.search(r"\b(?:in|for|from|into)\s+([A-Z][A-Za-zÀ-ÿ' .-]{2,40})", text or "")
    if match:
        candidate = match.group(1).strip(" .,-")
        if candidate and candidate.lower() not in {"the", "this", "that", "any"}:
            return candidate.title()
    return ""


def localized_queries(country: str, keywords: list[str] | None = None, technical: list[str] | None = None,
                      limit: int = 4) -> list[str]:
    """Generate local-language and English queries without country-specific branches."""
    profile = profile_for(country)
    local_name = profile["local_name"]
    queries: list[str] = []
    english_query = f"fastener distributors {profile['name']}"
    if profile["languages"] and profile["languages"][0] == "en":
        queries.append(english_query)
    for language in profile["languages"]:
        terms = LANGUAGE_TERMS.get(language)
        if not terms:
            continue
        if language == "en":
            continue
        queries.extend([
            f"{terms['fastener']} {terms['wholesale']} {local_name}",
            f"{terms['fasteners']} {terms['distributor']} {local_name}",
            f"{terms['stainless']} {terms['fasteners']} {terms['importer']} {local_name}",
            f"DIN {terms['fastener']} {terms['distributor']} {local_name}",
        ])
    if english_query not in queries:
        queries.append(english_query)
    if technical:
        queries.append(f"{technical[0]} distributor {profile['name']}")
    # Preserve order, remove duplicates and cap the result.
    return list(dict.fromkeys(q for q in queries if q.strip()))[:limit]
