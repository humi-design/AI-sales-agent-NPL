from __future__ import annotations

BUYER_STATUSES = (
    "confirmed_buyer", "potential_buyer", "manufacturer", "not_a_buyer", "unverified",
)

BUYER_TERMS = (
    "distributor", "importer", "wholesale", "wholesaler", "stockist", "supplier",
    "trade", "trading", "handel", "großhandel", "grosshandel", "importeur",
    "distributeur", "grossiste", "importateur", "distributore", "importatore",
    "grossista", "dystrybutor", "hurtownia", "groothandel", "importador",
    "distribuidor", "atacado", "fornecedor", "卸売", "輸入業者", "販売店",
)
MANUFACTURER_TERMS = (
    "manufacturer", "manufacturing", "factory", "producer", "production",
    "hersteller", "fertigung", "produzent", "fabricant", "fabrication",
    "produttore", "produzione", "producent", "produkcja", "fabricante",
    "fabricação", "製造", "メーカー", "제조", "制造商", "üretici",
)
PURCHASING_TERMS = (
    "purchasing", "procurement", "sourcing", "supplier", "lieferant", "einkauf",
    "acquisti", "approvvigionamento", "achats", "zakupy", "inkoop", "rfq",
    "request for quotation", "buyer", "einkäufer", "acheteur", "compras",
)


def _contains(text: str, terms: tuple[str, ...]) -> bool:
    return any(term in text for term in terms)


def qualify_buyer(research: dict, analysis: dict, source_type: str = "company") -> dict:
    """Return a conservative buyer status based on public website evidence."""
    if source_type != "company":
        return {
            "status": "not_a_buyer",
            "reason": "The URL is a directory, data platform, marketplace or other non-company source.",
            "signals": [],
        }

    text = " ".join(
        str(research.get(key) or "") for key in ("name", "description", "text")
    ).lower()
    buyer_hits = sorted({term for term in BUYER_TERMS if term in text})
    manufacturer_hits = sorted({term for term in MANUFACTURER_TERMS if term in text})
    purchasing_hits = sorted({term for term in PURCHASING_TERMS if term in text})
    category = str(analysis.get("buyer_category") or "").lower()
    score = int(analysis.get("score") or 0)

    signals = []
    if buyer_hits:
        signals.append("buyer/distribution terms: " + ", ".join(buyer_hits[:6]))
    if manufacturer_hits:
        signals.append("manufacturing terms: " + ", ".join(manufacturer_hits[:5]))
    if purchasing_hits:
        signals.append("purchasing/procurement terms: " + ", ".join(purchasing_hits[:5]))
    if category:
        signals.append("buyer category: " + category)

    # A manufacturer is not automatically a buyer. It needs explicit
    # distribution, purchasing or procurement evidence.
    if manufacturer_hits and not (buyer_hits or purchasing_hits):
        return {
            "status": "manufacturer",
            "reason": "Public evidence describes manufacturing but not distribution or purchasing.",
            "signals": signals,
        }

    if buyer_hits:
        if score >= 55 or "distributor" in category or "importer" in category:
            return {
                "status": "confirmed_buyer",
                "reason": "Public evidence explicitly describes a distributor, importer, wholesaler or stockist.",
                "signals": signals,
            }
        return {
            "status": "potential_buyer",
            "reason": "Public evidence suggests a buyer role, but the evidence is limited.",
            "signals": signals,
        }

    if purchasing_hits:
        return {
            "status": "potential_buyer",
            "reason": "Public evidence mentions purchasing or procurement, without a clear distribution role.",
            "signals": signals,
        }

    return {
        "status": "unverified",
        "reason": "No clear buyer, distribution or purchasing evidence was found.",
        "signals": signals,
    }


def buyer_status_label(status: str) -> str:
    return {
        "confirmed_buyer": "Confirmed buyer",
        "potential_buyer": "Potential buyer",
        "manufacturer": "Manufacturer",
        "not_a_buyer": "Not a buyer",
        "unverified": "Unverified",
    }.get(status, status or "Unverified")
