"""Catalog, cart, promo codes, delivery options (BR-5, BR-7, BR-8, BR-12, BR-22)."""

from support import Api, err_code


def test_catalog_pages(api: Api):
    p1 = api.get("/catalog/products").json()
    p2 = api.get("/catalog/products", params={"page": 2}).json()
    assert len(p1) == 20 and len(p2) == 10
    assert {p["id"] for p in p1}.isdisjoint({p["id"] for p in p2})
    assert api.get("/catalog/products", params={"page": 3}).json() == []


def test_catalog_search_and_blank_query(api: Api):
    found = api.get("/catalog/products", params={"query": "секатор"}).json()
    assert [p["id"] for p in found] == ["SR-1004"]
    assert len(api.get("/catalog/products", params={"query": "   "}).json()) == 20


def test_catalog_bad_page(api: Api):
    assert err_code(api.get("/catalog/products", params={"page": 0})) == "VALIDATION_ERROR"
    assert api.get("/catalog/products", params={"page": "x"}).status_code == 422


def test_product_card(api: Api):
    card = api.get("/catalog/products/SR-1004").json()
    assert card["price"] == 1500 and card["discount_price"] is None and card["bulky"] is False
    assert len(card["reviews"]) == 2  # unmoderated review is hidden (BR-18)
    assert err_code(api.get("/catalog/products/SR-9999")) == "NOT_FOUND"


def test_out_of_stock_product_card(api: Api):
    assert api.get("/catalog/products/SR-1013").json()["in_stock"] is False


def test_cart_requires_identity(api: Api):
    assert err_code(api.get("/cart")) == "UNAUTHORIZED"
    api.session_id = "bad id!"
    assert err_code(api.get("/cart")) == "UNAUTHORIZED"


def test_guest_cart_add_merge_delete(guest: Api):
    assert guest.get("/cart").json() == {"items": [], "subtotal": 0, "promo_code": None, "promo_discount": 0, "total": 0}
    guest.post("/cart/items", json={"product_id": "SR-1004", "quantity": 1})
    cart = guest.post("/cart/items", json={"product_id": "SR-1004", "quantity": 2}).json()
    assert cart["items"][0]["quantity"] == 3 and cart["total"] == 4500
    item_id = cart["items"][0]["id"]
    assert guest.delete(f"/cart/items/{item_id}").status_code == 204
    assert guest.get("/cart").json()["items"] == []
    assert err_code(guest.delete(f"/cart/items/{item_id}")) == "NOT_FOUND"


def test_cart_validation(guest: Api):
    assert err_code(guest.post("/cart/items", json={"product_id": "SR-9999", "quantity": 1})) == "NOT_FOUND"
    for q in (0, 100, -1, 1.5, None):
        assert guest.post("/cart/items", json={"product_id": "SR-1004", "quantity": q}).status_code == 422, q
    assert guest.post("/cart/items", json={"product_id": "SR-1004"}).status_code == 422


def test_cart_out_of_stock(guest: Api):
    r = guest.post("/cart/items", json={"product_id": "SR-1013", "quantity": 1})
    assert r.status_code == 409 and err_code(r) == "OUT_OF_STOCK"
    assert err_code(guest.post("/cart/items", json={"product_id": "SR-1012", "quantity": 2})) == "OUT_OF_STOCK"


def test_promo_percent_and_fixed(guest: Api):
    guest.post("/cart/items", json={"product_id": "SR-1004", "quantity": 2})
    cart = guest.post("/cart/promo", json={"code": "serenity10"}).json()
    assert cart["promo_code"] == "SERENITY10" and cart["promo_discount"] == 300 and cart["total"] == 2700
    cart = guest.post("/cart/promo", json={"code": "GARDEN300"}).json()
    assert cart["promo_code"] == "GARDEN300" and cart["total"] == 2700


def test_promo_invalid(guest: Api):
    guest.post("/cart/items", json={"product_id": "SR-1004", "quantity": 1})
    for code in ("NOPE", "WINTER2025"):
        r = guest.post("/cart/promo", json={"code": code})
        assert r.status_code == 422 and err_code(r) == "PROMO_INVALID"


def test_cart_of_saved_user_and_merge_of_new_items(hooks):
    g = Api().guest()
    g.post("/cart/items", json={"product_id": "SR-1004", "quantity": 1})
    assert g.login("gleb@serenity.test").status_code == 200
    items = {i["product_id"]: i["quantity"] for i in g.get("/cart").json()["items"]}
    assert items == {"SR-1001": 2, "SR-1019": 1, "SR-1004": 1}


def test_delivery_options_base(api: Api):
    opts = {o["option"]: o for o in api.get("/delivery/options").json()}
    assert opts["standard"]["price"] == 299 and opts["standard"]["days"] == 3
    assert opts["express"]["price"] == 499 and opts["express"]["days"] == 1


def test_delivery_options_for_cart(guest: Api):
    guest.post("/cart/items", json={"product_id": "SR-1004", "quantity": 1})
    opts = {o["option"]: o["price"] for o in guest.get("/delivery/options").json()}
    assert opts == {"standard": 299, "express": 499}
    guest.post("/cart/items", json={"product_id": "SR-1025", "quantity": 1})
    opts = {o["option"]: o["price"] for o in guest.get("/delivery/options").json()}
    assert opts == {"standard": 0, "express": 499}
