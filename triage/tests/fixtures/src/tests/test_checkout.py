def test_min_order_700(api):
    resp = api_request(api, "POST", "/orders", json={"delivery": "standard"})
    assert resp.status_code == 201


def test_cart_view(api):
    assert api_request(api, "GET", "/cart").status_code == 200
