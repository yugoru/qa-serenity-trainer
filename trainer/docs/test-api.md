# Serenity trainer: test API and seed data

The product API is described in `product-docs/openapi.yaml` (v2.9.1) and served as
Swagger UI at `/docs` (RU) and `/docs/en`. Tasks: `/trainer`, see `tasks.md`.
The endpoints below are **not** part of the product: they exist only in the
trainer so that tests can control time, data and the payment gateway. They are
enabled by default; set `TRAINER_TEST_API=0` to switch them off.

All hooks act on one shop instance (see "Instances" below) and need no auth.

| Method | Path | Body | What it does |
|---|---|---|---|
| POST | `/trainer/test-api/reset` | - | Wipes the instance and loads the seed data again. Clock offset goes back to 0. |
| GET | `/trainer/test-api/clock` | - | Current shop time and offset: `{"now": "...", "offset_seconds": 0}` |
| POST | `/trainer/test-api/clock/advance` | `{"days": 0, "hours": 0, "minutes": 15, "seconds": 0}` | Moves the shop clock forward. Use it for lockout (BR-4, 15 min), confirmation window (BR-3, 24 h), returns (BR-25, 30 days), showcase stock refresh (BR-22, 5 min). |
| POST | `/trainer/test-api/orders/{order_id}/status` | `{"status": "handed_to_delivery"}` | Moves an order forward through `new -> paid -> handed_to_delivery -> delivering -> delivered`, one transition at a time, sending the usual notifications. From `awaiting_payment_confirmation` it first confirms the pending payment. Allowed targets: `paid`, `handed_to_delivery`, `delivering`, `delivered`. Returns the order. |
| GET | `/trainer/test-api/outbox?recipient=&order_id=` | - | Notifications the shop "sent" (e-mail and push), oldest first. Registration e-mails contain the confirmation token. |
| POST | `/trainer/test-api/gateway/timeout` | `{"count": 1}` (optional) | The next `count` calls to the SeverPay gateway time out (BR-10): `POST /payments` answers 504 and the order goes to `awaiting_payment_confirmation`. |

Example:

```bash
curl -X POST localhost:8080/trainer/test-api/reset
curl -X POST localhost:8080/trainer/test-api/clock/advance -H 'Content-Type: application/json' -d '{"minutes": 15}'
curl 'localhost:8080/trainer/test-api/outbox?recipient=anna@serenity.test'
```

## Seed data

Loaded on first start and by every `reset`.

Users (all confirmed, password `Garden2026`):

| E-mail | Loyalty points | Push | Notes |
|---|---|---|---|
| anna@serenity.test | 500 | on | |
| boris@serenity.test | 0 | off | |
| vera@serenity.test | 1000 | on | |
| gleb@serenity.test | 0 | off | saved cart: SR-1001 x2, SR-1019 x1 |

Promo codes: `SERENITY10` (10%), `SUMMER15` (15%), `GARDEN300` (300 RUB),
`WINTER2025` (inactive).

Catalog: 30 products `SR-1001`..`SR-1030`, see `trainer/app/seed.py`. Handy ones:

| Id | Price | Notes |
|---|---|---|
| SR-1001 | 100 | cheap filler |
| SR-1002 | 350 | |
| SR-1003 | 700 | |
| SR-1005 | 3000 | |
| SR-1006 | 650 | |
| SR-1007 | 50 | |
| SR-1008, SR-1009, SR-1011, SR-1015, SR-1022, SR-1024, SR-1030 | | have `discount_price` |
| SR-1012 | 450 | stock 1 |
| SR-1013 | 1100 | stock 0 |
| SR-1014..SR-1018, SR-1030 | | `bulky: true` |

Order ids start at `100001`, payment ids at `500001`.

## Guests

A guest sends any self-generated id (8-64 chars: latin letters, digits,
hyphen) in `X-Session-Id`. The anonymous cart and guest orders belong to that
session. Sending the same header to `POST /auth/login` merges the anonymous cart
into the user's saved cart (BR-5).

## Instances

One process can serve several isolated shops (own Postgres schema, clock,
gateway state, outbox):

```
SHOP_INSTANCES="main=on,ref=off"
```

The first instance is served at `/`, the others at `/instances/<name>/...`
(e.g. `/instances/ref/catalog/products`, `/instances/ref/trainer/test-api/reset`).
Without `SHOP_INSTANCES` there is one instance `main`, its profile is taken from
`SHOP_BUGS` (`on` by default). Two separate processes work too: give each its own
`SHOP_DB_SCHEMA` (or database).

## Environment

| Variable | Default | |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg://serenity:serenity@localhost:5432/serenity` | |
| `SHOP_BUGS` | `on` | profile of the primary instance |
| `SHOP_INSTANCES` | - | see above |
| `SHOP_DB_SCHEMA` | `shop_<name>` | schema of the primary instance |
| `TRAINER_TEST_API` | `1` | `0` hides `/trainer/test-api` |
| `WAREHOUSE_LATENCY_MS` | `200` | simulated warehouse round trip at checkout |
| `TRAINER` | `1` | `0` turns off the task server (`/trainer`, `/docs`) |
| `PRODUCT_DOCS_DIR` | repo `product-docs/` | where `openapi.yaml` for `/docs` is read from (`/srv/product-docs` in the image) |
