# EVENT Coffee Store — Architecture

A production-grade Telegram coffee store built from scratch (v2). Single
Python process long-polling aiogram 3.30, PostgreSQL 16, SQLAlchemy 2 async.

## High-level shape

```
Telegram ──getUpdates──► aiogram Dispatcher ──► Routers (customer / admin)
                              │
                              ▼
                     FSM (checkout, payment, product-add, reject-reason)
                              │
                              ▼
                     Services (cart, orders, purchase, catalog)
                              │
                              ▼
                     Repositories (SQLAlchemy async) ──► PostgreSQL
```

Layering rule: **handlers never touch SQL**. They read/write through
service functions that own all business rules and transactions. This is kept
testable without a Telegram harness: the whole domain layer is plain
`async` Python over an async SQLAlchemy session, runnable against SQLite
in tests.

## Modules (`app/`)

| Module | Responsibility |
|---|---|
| `config.py` | pydantic-settings from `.env` (token, admin ids, card, DB URLs). Never printed. |
| `db/` | engine/session factory, `models.py` (tables), `init_models`. |
| `validation.py` | Pure functions: normalize Persian digits, validate name / phone / postal / address. Unit-testable. |
| `services/` | Repository + domain functions (see below). |
| `states.py` | All `StatesGroup`s (checkout, payment, product add/edit, reject reason). |
| `keyboards.py` | Pure keyboard builders (inline callback-data wrappers, pagination, admin detail/edit). |
| `handlers/` | aiogram routers: `customer.py`, `manager.py`, `errors.py`. |
| `texts.py` | Centralized Persian string constants (i18n-in-one-file style). |
| `bot.py` | `main()` entry: build Bot+Dispatcher, wire log handler, start polling. |

## Service layer (`app/services/`)

- `catalog.py` — product paging (active only) + product detail.
- `cart.py` — add/inc/dec/remove items; **currency = integer Rial**; per-line + total.
- `checkout.py` — holds no business writes; runs **after** `confirm` only;
  `commit_order()` persists orders/order_items/order_events atomically.
- `purchase.py` — receipt submission + admin approve/reject with reason;
  each state change appends a row to `order_events` (audit).
- `accounts.py` — upsert user on `/start`, list customers with order counts.
- `products.py` — admin CRUD: create, list (incl. inactive), edit fields,
  set_active, soft-delete (flips `active=False`, keeps the row).

Confirmation-before-write: all checkout fields accumulate in FSM state.
`commit_order` is called only from the "confirm order" callback — nothing is
visible to the DB before that button.

## Data model (SQLAlchemy 2 `Mapped`)

- `users` — tg_id PK, username, display_name, phone, postal_code, address.
- `products` — id, name, description, price (int Rial), weight_variants (JSON),
  grind_option, image_url, active (soft-delete), sort_order.
- `cart_items` — (user_id, product_id, weight, grind) unique → qty.
- `orders` — id, user_id, status, total.
- `order_items` — snapshot (product_id, name, price, weight, grind, qty).
- `order_events` — audit (order_id, event, note, created_at).
- `payment_receipts` — order_id, file_id, unique_id, submitted_at.

Money = **integer Rial**. Statuses: `new → confirmed → shipped → done` /
`cancelled`, `payment_rejected`.

## Bot-API rules applied

- **Edit-in-place**: all button-driven screens use `edit_message_text` /
  `edit_message_caption` on the same message; fall back to `message.answer`
  only on `TelegramBadRequest` ("message is not modified").
- `callback_data` ≤ 64 bytes, ASCII namespaced `prefix:action:id`.
- Captions ≤ 1024 chars; message text handled ≤ 4096.
- ≤ 8 keyboard rows (onscreen pages capped at 5 items).
- Every `callback_query` answered via `answer_callback_query` (never skipped).
- Global errors router: logs full traceback, replies one friendly Persian
  message, never leaks `err.message`/stack.

## Checksums

- Tests use **SQLite in-memory** (aiosqlite) for speed; prod uses asyncpg/Postgres.
- Config points `DATABASE_URL` at localhost:15439 (project DB container).