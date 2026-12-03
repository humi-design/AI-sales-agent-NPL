from __future__ import annotations

from urllib.parse import urlparse

DIRECTORY_DOMAINS = {
    "europages.com", "europages.co.uk", "kompass.com", "thomasnet.com",
    "dnb.com", "northdata.com", "wer-liefert-was.de", "wlw.de",
    "lieferanten.de", "industrystock.com", "directindustry.com",
    "exportersindia.com", "tradeindia.com", "ec21.com", "b2bmap.com",
    "opencorporates.com", "fastenerfair.com", "hannovermesse.de",
    "eisenwarenmesse.com", "indfast.org", "nfda-fastener.org",
    "fasten.it", "fastenerdata.co.uk", "globalfastener.com",
    "fastenereurope.com", "fasteners.eu", "windindustry-in-germany.com",
    "taptite.com",
}
DATA_PLATFORM_DOMAINS = {
    "volza.com", "volza.ai", "eximhub.pro", "revenuebase.ai", "ensun.io",
    "marketsandmarkets.com", "importgenius.com", "panjiva.com",
    "seair.co.in", "exportgenius.in", "tradeatlas.com", "trademo.com",
    "52wmb.com", "importyeti.com", "importinfo.com", "exportgenius.com",
    "trade-data.com", "customsdata.com",
}
MARKETPLACE_DOMAINS = {
    "amazon.de", "amazon.com", "amazon.co.uk", "ebay.de", "ebay.com",
    "alibaba.com", "indiamart.com", "made-in-china.com", "tradewheel.com",
    "globalsources.com", "dhgate.com", "etsy.com",
}
MEDIA_DOMAINS = {
    "powertelcom.com", "rlfasteners.com", "fastenerandfixing.com",
    "fastenermagazine.com", "fastenernews.com", "industryweek.com",
}
STANDARDS_DOMAINS = {
    "din.de", "iso.org", "astm.org", "ansi.org", "cen.eu", "iec.ch",
}
SOCIAL_AND_UNRELATED_DOMAINS = {
    "linkedin.com", "facebook.com", "x.com", "twitter.com", "youtube.com",
    "instagram.com", "wikipedia.org", "wikidata.org", "crunchbase.com",
    "bloomberg.com", "reuters.com",
}

SOURCE_TYPES = (
    "company", "directory", "data_platform", "marketplace",
    "media", "standards", "unrelated",
)

DOMAIN_RULES = {
    "directory": DIRECTORY_DOMAINS,
    "data_platform": DATA_PLATFORM_DOMAINS,
    "marketplace": MARKETPLACE_DOMAINS,
    "media": MEDIA_DOMAINS,
    "standards": STANDARDS_DOMAINS,
    "unrelated": SOCIAL_AND_UNRELATED_DOMAINS,
}


def host_of(url: str) -> str:
    try:
        host = urlparse(url if "://" in url else "http://" + url).hostname or ""
    except ValueError:
        return ""
    host = host.lower().strip(".")
    return host[4:] if host.startswith("www.") else host


def _matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def classify_source(url: str, title: str = "", snippet: str = "") -> dict:
    host = host_of(url)
    if not host:
        return {"type": "unrelated", "is_company": False, "reason": "invalid URL"}
    for source_type, domains in DOMAIN_RULES.items():
        if any(_matches(host, domain) for domain in domains):
            return {"type": source_type, "is_company": False, "reason": f"known {source_type} domain"}
    path = urlparse(url if "://" in url else "http://" + url).path.lower()
    text = f"{title} {snippet}".lower()
    if any(token in path for token in ("/directory", "/supplier-directory", "/buyers", "/importers")):
        return {"type": "directory", "is_company": False, "reason": "directory-like URL path"}
    if any(token in text for token in ("directory", "marketplace", "supplier directory", "buyer list")):
        return {"type": "directory", "is_company": False, "reason": "directory/marketplace wording"}
    return {"type": "company", "is_company": True, "reason": "not classified as a known non-company source"}
