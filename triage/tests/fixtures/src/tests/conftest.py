import pytest


@pytest.fixture
def api():
    resp = login()
    assert resp.status_code == 200, f"login: {resp.status_code}"
    return resp
