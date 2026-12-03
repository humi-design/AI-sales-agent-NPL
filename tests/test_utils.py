from app.utils import (
    dedupe_key, extract_emails, extract_phones, mask_secret, normalize_domain,
)


def test_normalize_domain_strips_www_and_lowercases():
    assert normalize_domain("https://WWW.Example-DE.com/path") == "example-de.com"
    assert normalize_domain("example.de") == "example.de"


def test_normalize_domain_rejects_directories_and_social():
    assert normalize_domain("https://www.linkedin.com/company/acme") == ""
    assert normalize_domain("https://europages.com/company/acme") == ""
    assert normalize_domain("not a domain") == ""


def test_dedupe_key_prefers_domain():
    assert dedupe_key("acme.de", "Acme GmbH", "Germany") == "domain:acme.de"


def test_dedupe_key_falls_back_to_name_and_country():
    assert dedupe_key("", "Acme GmbH", "Germany") == "name:acme-gmbh|germany"


def test_extract_emails_filters_assets():
    text = "Contact sales@acme.de or logo@2x.png and info@acme.de"
    assert extract_emails(text) == ["sales@acme.de", "info@acme.de"]


def test_extract_phones():
    phones = extract_phones("Call +49 30 12345678 or +1 (555) 123-4567")
    assert any("49" in phone for phone in phones)


def test_mask_secret_never_returns_full_value():
    assert "abcdef" not in mask_secret("abcdef")
    assert mask_secret("supersecretvalue") != "supersecretvalue"
