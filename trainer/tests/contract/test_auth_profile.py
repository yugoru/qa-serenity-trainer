"""Registration, confirmation, login, lockout, profile (BR-1..BR-4, BR-26)."""

import re

from support import Api, err_code


def confirm_token(hooks, email: str) -> str:
    mail = [m for m in hooks.outbox(recipient=email) if m["kind"] == "account_confirmation"]
    assert mail, "confirmation email expected in outbox"
    return re.search(r"token=([\w-]+)", mail[-1]["body"]).group(1)


def test_register_confirm_login(api: Api, hooks):
    r = api.post("/auth/register", json={"email": "new.user@example.com", "password": "Sunflower42", "phone": "+79991234567"})
    assert r.status_code == 201
    assert r.json()["status"] == "pending_confirmation"
    assert err_code(api.login("new.user@example.com", "Sunflower42")) == "ACCOUNT_NOT_CONFIRMED"
    r = api.post("/auth/confirm", json={"token": confirm_token(hooks, "new.user@example.com")})
    assert r.status_code == 200 and r.json()["status"] == "active"
    assert api.login("new.user@example.com", "Sunflower42").status_code == 200


def test_register_duplicate_email(api: Api):
    r = api.post("/auth/register", json={"email": "Anna@serenity.test", "password": "Sunflower42"})
    assert r.status_code == 409 and err_code(r) == "EMAIL_TAKEN"


def test_register_password_rules(api: Api):
    for pw in ("short1", "onlyletterslong", "1234567890", "        "):
        r = api.post("/auth/register", json={"email": "x@example.com", "password": pw})
        assert r.status_code == 422, pw
        assert err_code(r) == "VALIDATION_ERROR"


def test_register_bad_email_and_missing_field(api: Api):
    assert api.post("/auth/register", json={"email": "not-an-email", "password": "Sunflower42"}).status_code == 422
    assert api.post("/auth/register", json={"email": "x@example.com"}).status_code == 422


def test_confirmation_expires_after_24h(api: Api, hooks):
    api.post("/auth/register", json={"email": "late@example.com", "password": "Sunflower42"})
    token = confirm_token(hooks, "late@example.com")
    hooks.advance(hours=24, minutes=1)
    r = api.post("/auth/confirm", json={"token": token})
    assert r.status_code == 400 and err_code(r) == "CONFIRMATION_INVALID"
    # the expired account was removed, so the address is free again
    assert api.post("/auth/register", json={"email": "late@example.com", "password": "Sunflower42"}).status_code == 201


def test_login_wrong_password(api: Api):
    r = api.login("anna@serenity.test", "Wrong12345")
    assert r.status_code == 401 and err_code(r) == "INVALID_CREDENTIALS"
    assert err_code(api.login("nobody@serenity.test")) == "INVALID_CREDENTIALS"


def test_lockout_after_five_failures_and_unlock_after_15_minutes(api: Api, hooks):
    for _ in range(5):
        assert api.login("boris@serenity.test", "Wrong12345").status_code == 401
    r = api.login("boris@serenity.test")
    assert r.status_code == 423 and err_code(r) == "ACCOUNT_LOCKED"
    hooks.advance(minutes=14, seconds=59)
    assert api.login("boris@serenity.test").status_code == 423
    hooks.advance(seconds=1)
    assert api.login("boris@serenity.test").status_code == 200


def test_error_language(api: Api):
    ru = api.login("anna@serenity.test", "Wrong12345").json()["error"]["message"]
    en = api.login("anna@serenity.test", "Wrong12345", headers={"Accept-Language": "en-US,en;q=0.9"}).json()["error"]
    assert re.search("[а-яА-Я]", ru)
    assert en["code"] == "INVALID_CREDENTIALS" and not re.search("[а-яА-Я]", en["message"])
    v = api.post("/auth/register", json={}, headers={"Accept-Language": "en"}).json()["error"]
    assert v["code"] == "VALIDATION_ERROR" and v["details"] and not re.search("[а-яА-Я]", v["message"])


def test_profile_and_loyalty(anna: Api):
    p = anna.get("/me")
    assert p.status_code == 200 and p.json()["loyalty_points"] == 500
    r = anna.patch("/me", json={"phone": "+79995550000", "push_notifications": False})
    assert r.status_code == 200 and r.json()["phone"] == "+79995550000" and r.json()["push_notifications"] is False
    lt = anna.get("/me/loyalty").json()
    assert lt["balance"] == 500 and lt["transactions"][0]["reason"] == "initial"
    assert anna.patch("/me", json={"push_notifications": "yes"}).status_code == 422


def test_profile_requires_token(api: Api):
    r = api.get("/me")
    assert r.status_code == 401 and err_code(r) == "UNAUTHORIZED"
    api.token = "garbage"
    assert api.get("/me/loyalty").status_code == 401
