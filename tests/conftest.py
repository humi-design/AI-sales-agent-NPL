import pytest

from app import create_app
from app.extensions import db as _db


@pytest.fixture
def app(tmp_path):
    application = create_app({
        "TESTING": True,
        "WTF_CSRF_ENABLED": False,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{tmp_path / 'test.db'}",
        "DISABLE_BACKGROUND_JOBS": True,
        "SECRET_KEY": "test-secret-key-not-for-production",
        "ADMIN_USERNAME": "tester",
        "ADMIN_PASSWORD_HASH": "",
        "ADMIN_PASSWORD": "test-password-123",
        "SERVER_NAME": "localhost",
    })
    yield application
    with application.app_context():
        _db.session.remove()
        _db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def auth_client(client):
    response = client.post("/login", data={"username": "tester", "password": "test-password-123"})
    assert response.status_code == 302
    return client
