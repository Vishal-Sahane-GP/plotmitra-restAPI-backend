# Adding a feature

Every app has the same layout (see the README). Put each kind of code in its place:

| What | Where |
|---|---|
| A new route | the app's `urls.py`. Existing paths never change: the apps call them. |
| The endpoint (read the request, call services, return the reply) | `views.py` |
| Logic: database queries, outside services (MSG91, Razorpay, Apple…), calculations | `services/<topic>.py` |
| Request and reply shapes | `schemas.py` (pydantic, read with `common.validation.parse_body` / `parse_query`) |
| A table | `models.py`, with `managed = False`. Create the table in PostgreSQL yourself. Never run `migrate`. |
| Tests | `tests/test_<topic>.py` |
| Used by several apps | `common/` |

## Rules

- **A whole new area** (not part of an existing app) gets its own app folder with the same layout. Add it to
  `INSTALLED_APPS` in `config/settings.py` and `include()` its `urls.py` in `config/urls.py`.
- **Apps use each other's `models` and `services`, never each other's `views`.**
- **Logged-in user:** `accounts.services.tokens.get_current_user(request)`. Their row: `accounts.services.users.get_user(...)`.
  Admin only: `require_admin(request)`.
- **Plan limits:** `payments.services.limits.use_feature(user_id, "<feature>")`. Plan tier: `payments.services.tiers`.
- **Errors:** `raise ApiError(status, "message")` (from `common.exceptions`). The apps read `{"detail": ...}`.
- **Settings and secrets** come from `.env` through `config/settings.py`. Add new keys to `.env.example` too.
- Run `python manage.py test` before deploying. Tests never touch the real databases.

## Example: a new payment provider (Apple)

1. `payments/services/apple.py`: verify the purchase with Apple.
2. `payments/schemas.py`: the request body.
3. `payments/views.py`: the endpoint. Verify, record the payment (`payment_transactions` is built around
   Razorpay's order id today, so it needs a column or table for Apple's transaction id), then call
   `payments.services.subscriptions.activate_subscription(txn)`, the same function Razorpay uses.
4. `payments/urls.py`: a new path such as `apple/verify`.
5. `payments/tests/test_apple.py`: tests with Apple's answer replaced.
