from app.extensions import db
from app.models import Company


def test_main_pages_render_with_saved_company(auth_client, app):
    with app.app_context():
        company = Company()
        company.set_identity("Acme Fasteners", "https://acme.de", "Germany", "acme.de")
        company.lead_score = 70
        db.session.add(company)
        db.session.commit()

    for path in ("/companies", "/activity", "/emails", "/pipeline"):
        response = auth_client.get(path)
        assert response.status_code == 200, path
