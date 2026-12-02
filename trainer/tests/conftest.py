from __future__ import annotations

import pytest
import requests

from support import BASE_URL, Api, Hooks


def pytest_sessionstart(session: pytest.Session) -> None:
    try:
        requests.get(BASE_URL + "/health", timeout=5).raise_for_status()
    except requests.RequestException as exc:
        pytest.exit(f"Serenity is not reachable at {BASE_URL}: {exc}", returncode=3)


@pytest.fixture
def hooks() -> Hooks:
    h = Hooks()
    h.reset()
    return h


@pytest.fixture
def api(hooks: Hooks) -> Api:
    """Anonymous client on a freshly reset shop."""
    return Api()


@pytest.fixture
def guest(hooks: Hooks) -> Api:
    return Api().guest()


@pytest.fixture
def anna(hooks: Hooks) -> Api:
    a = Api()
    assert a.login("anna@serenity.test").status_code == 200
    return a


@pytest.fixture
def vera(hooks: Hooks) -> Api:
    v = Api()
    assert v.login("vera@serenity.test").status_code == 200
    return v
