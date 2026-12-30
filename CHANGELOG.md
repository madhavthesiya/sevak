# Changelog

Notable changes to SEVAK, newest first. Each release links to its pull request, where the full details are. Dates are when the GitHub release was published.

## [4.0.0] - 2026-12-30: the support agent

Logged-in customers can ask a chat assistant to move, cancel or make a booking, or to file a complaint. The assistant prepares the change and shows it on a card; only the customer's button makes it. Why it's built this way: ADR [0010](docs/adr/0010-the-agent-proposes-code-executes.md), [0011](docs/adr/0011-a-separate-agent-service.md), [0012](docs/adr/0012-a-hand-written-agent-loop.md) and [0013](docs/adr/0013-a-timeout-is-not-a-failure.md). Details in [#35](https://github.com/madhavthesiya/sevak/pull/35), [#36](https://github.com/madhavthesiya/sevak/pull/36), [#37](https://github.com/madhavthesiya/sevak/pull/37) and [#38](https://github.com/madhavthesiya/sevak/pull/38).

### Added
- `agent/`, a separate Python service. It reads and changes bookings only through the public API, with the customer's own login, and has no rights on SEVAK's tables.
- A **Help** chat in the web app. It is shown only when `VITE_AGENT_URL` is set, so the site works the same without the agent.
- A confirmed card runs once. Two clicks, a lost reply or a restart can't run it twice, and if the result is unknown the agent finds out before it says anything.
- Chats and cards live in the `agent` schema under row-level security (V16), and the nightly demo reset clears them.
- `POST /api/v1/bookings` accepts `expectedTotal` and refuses with 409 `price-changed` if the price is no longer the one the customer saw. The booking page sends it too.
- `POST /api/v1/bookings/{id}/complaints` supports `Idempotency-Key` (V17), so a retried complaint is filed once.
- 100 test cases that grade the agent with a real model by comparing the database before and after each chat: 59 of 60 development cases and 38 of 40 unseen ones ([results and failures](agent/evals/README.md)). They found that Gemini had been dropping the agent's rules, and that the same agent without a button sometimes changes things without asking.
- The production smoke test takes the agent's address as an optional third argument and checks it end to end.

## [3.3.0] - 2026-12-30: move a booking

A customer can move a booking to another free time, keeping its price, coupon and payment. Before, the only way was to cancel it and hope the new time was still free. Why it's built this way: [ADR 0009](docs/adr/0009-move-a-booking-in-place.md).

### Added
- `POST /api/v1/bookings/{id}/reschedule` moves a pending or confirmed booking, at least 2 hours before both the old and the new start. It supports `Idempotency-Key`, and refuses with 409 if the booking was already moved since the customer loaded it.
- `GET /api/v1/me/bookings/{id}/reschedule-slots` lists the times a booking can move to. Its own current time doesn't count as busy.
- `booking_reschedules` (V15) records every move, under row-level security. Only `fn_reschedule_booking` can write it or change a booking's time.
- The booking page has a **Move** button and shows each move under "What's happened"; the provider's jobs show where a job was moved from. `GET /me/bookings/{id}` returns `moves`, and `GET /provider/jobs` returns `movedFrom`.
- 23 backend tests, four of them races (two moves at once, a move against a new booking, a move against a cancel, and a retry sent twice), and a browser test from both sides.

### Fixed
- Search showed a provider's own price even for services with options, where the option's price is the one charged: Ravi Kumar's Fan Installation was listed at ₹220 but booked at ₹200. Search now shows the cheapest option as "from ₹200.00". `GET /api/v1/providers` returns it as `fromPrice`, which is null for a service without options.
- A new page kept the scroll position of the page before it, so a confirmed booking could open part-way down. New pages now open at the top, and Back still returns to where you were.

## [3.2.1] - 2026-12-23: concurrency fixes

Three problems found by auditing the 3.2.0 code, all about requests that meet at the same moment. Details in [#26](https://github.com/madhavthesiya/sevak/pull/26), [#27](https://github.com/madhavthesiya/sevak/pull/27) and [#30](https://github.com/madhavthesiya/sevak/pull/30).

### Fixed
- Many bookings for one provider at once could slow down the whole API: each one waiting for the provider's lock kept a database connection for up to 5 seconds, then failed with a 500. Requests now wait at most 2 seconds for a lock and get `503 busy` with a `Retry-After` header. Nothing is saved, so the same request can be sent again with the same `Idempotency-Key`.
- Paying for a booking while it was being cancelled could leave it cancelled and paid with no refund. Paying now locks the booking first, as cancelling already did, so the payment is either refunded or refused with 409. A new race test repeats it 15 times, and `data_integrity.sql` checks that every paid, cancelled booking has a refund.
- Creating a booking while an overlapping one with the same coupon was being cancelled could deadlock, and whichever request PostgreSQL aborted got a 500. Creating, cancelling and declining now run once more after a deadlock, which is safe because the aborted attempt was rolled back.
- The load test counted every 409 as a slot clash, including reused idempotency keys, so the published figure of 216 can't be relied on and is gone. The script now counts each kind of 409 and uses new keys for each run. Re-run on 1M bookings: 1,226 bookings, 16 slot clashes, 0 overlaps ([details](docs/BENCHMARKS.md#load-test)).

### Changed
- The README and docs are redesigned. The README has a stats banner, a before-and-after results chart and an architecture diagram, in light and dark versions generated by `docs/assets/make-figures.mjs`. An "Inside" grid links each feature to its proof, and a guarantees table names the tests that prove each rule. Every docs page shares one frame: the logo, a navigation bar and links to its sections.

## [3.2.0] - 2026-11-15: live deployment

SEVAK is live (Phase 9): the web app on Vercel, the API on Render and the database on Supabase. Details in [#21](https://github.com/madhavthesiya/sevak/pull/21) and [#22](https://github.com/madhavthesiya/sevak/pull/22).

### Added
- The live demo: <https://sevak-tau.vercel.app>, with the API on Render and the database on Supabase, both in Singapore ([docs/DEPLOYMENT.md](docs/DEPLOYMENT.md), [#21](https://github.com/madhavthesiya/sevak/pull/21)).
- `scripts/smoke-test.mjs`, the production smoke test: 23 of 23 checks passed against the live site on 15 Nov 2026.

## [3.1.0] - 2026-11-15: row-level security

Requests run under PostgreSQL row-level security, so a bug in Java can't show one user another user's data ([ADR 0008](docs/adr/0008-row-level-security.md)). Details in [#19](https://github.com/madhavthesiya/sevak/pull/19); the "no items" fix is [#18](https://github.com/madhavthesiya/sevak/pull/18).

### Added
- Row-level security ([ADR 0008](docs/adr/0008-row-level-security.md)). The API's requests run as `sevak_app`, a role that doesn't own the tables and can't bypass the policies, with the caller set at the start of every transaction. Policies on 16 tables let customers, providers and admins see and change only their own rows; with no caller, no private row is visible.
- `sevak_app` also gets only the rights it needs: no `TRUNCATE` or DDL, a read-only catalog, `UPDATE` on just a booking's status, no writes to the status log or payments, and no access to password hashes (login reads one hash through `fn_login_credentials`).
- Narrow `SECURITY DEFINER` functions where the database must see every row: the rating, status-log, refund and subtotal triggers, the expiry job, free-slot busy times and login. Each has a fixed `search_path` and can't be run by `PUBLIC`.
- `v_public_reviews`, which shows a provider's reviews without exposing bookings. `v_provider_leaderboard` runs as the caller (`security_invoker`), and admins read it through `fn_live_leaderboard`, which refuses anyone else.
- The API refuses to start if its requests, or its login, would skip row-level security, or if the tables' owner can't bypass it (the jobs and definer functions need that).
- Column privileges: refunds, complaints and provider profiles can only be inserted with the values the app sets; a new booking must be pending; a customer may only cancel; nobody can read another user's email or phone, or a provider's revenue from the stored leaderboard (admins use `fn_stored_leaderboard`, `/me` uses `fn_my_contact`).
- `RowLevelSecurityTest` and `AppRoleCheckTest`; the generated schema documents list every policy.
- Benchmark experiments 9 and 10: each private screen with and without the policies, and the spending summary before and after its rewrite. The benchmark now runs each query as its real user; the Phase 6 results moved to `docs/benchmarks/phase-6/`.

### Changed
- Configuration now has two database logins: `sevak_app` for requests (`SEVAK_APP_DB_PASSWORD`, which Flyway applies on every start) and the owner for Flyway and the maintenance jobs. See `.env.example`.

### Fixed
- Found by measuring row-level security on 1M bookings: the policy helpers turned off parallel query (now `PARALLEL SAFE`); the admin live leaderboard took 2,821 ms under the policies (now 328 ms); the free-slots function was JIT-compiled because of its default row estimate (now `ROWS 20`); and the customer spending summary totalled every payment in the database (1,286 ms, now 0.74 ms).
- The 1M-row load script runs `ANALYZE` before refreshing the stored summaries; otherwise a refresh could be planned on missing statistics and run for minutes.
- A booking with no items is now rejected by the database, not only by the API. The deferred check that compares a booking's subtotal with its items also refuses a booking whose last item is removed.

## [3.0.0] - 2026-11-15: diagrams, docs and launch

### Added
- Schema documents generated from the database that the migrations build: a one-page diagram of all 29 tables (`docs/schema/sevak-schema.svg`), a text relational schema with every key, CHECK, index and trigger, a DBML file, and the README's Mermaid diagram. `SchemaDocsTest` fails the build if any of them drifts from the database.
- The conceptual ER model (`docs/schema/CONCEPTUAL_MODEL.md`): entities, relationships, cardinalities and participation, checked against the schema.
- The conceptual ER diagram in Chen/EER notation (`docs/schema/conceptual-er.svg`, with a PNG and an editable draw.io file).
- The physical diagram is restyled: rounded table cards, colour-coded key badges, nullable types marked with `?`, a built-in legend and lines tinted by domain.
- Seven Architecture Decision Records in `docs/adr/`.
- `docker compose up` also starts the web app, on port 5173.
- This changelog, and a `LICENSE` file: all rights reserved.

### Changed
- The README is rewritten: what it does, architecture, data model, engineering highlights with proof, benchmarks, API, setup, testing and known limits.

### Removed
- The hand-written `docs/sevak_dbml.dbml`, which declared PostgreSQL enum types the schema doesn't use. The old `FINAL_SCHEMA.pdf` moved to `docs/archive/`.

## [2.4.0] - 2026-11-14: benchmarks on 1M bookings

Benchmarks on about 1 million bookings ([docs/BENCHMARKS.md](docs/BENCHMARKS.md)), measured as the median of three `EXPLAIN ANALYZE` runs, with every rewrite checked to return identical rows.

- Home page "highest rated": 2,334 ms → 8 ms. Admin bookings page 5,000: 514 ms → 2.4 ms (new index, migration V13). Live leaderboard: 3,041 ms → 452 ms. Search: 39 ms → 2.4 ms. Admin revenue chart: 4,682 ms → 0.019 ms (new materialized view `mv_category_revenue`).
- Background view refreshes have their own 5-minute limit; the 5-second request limit cancelled them at this size and stopped the app at startup.
- A k6 load test (182 requests/s, p95 548 ms). The connection pool stays at 10 after measuring 20.
- The SQL drawer shows each query's measured time. ([#15](https://github.com/madhavthesiya/sevak/pull/15))

## [2.3.0] - 2026-11-14: React frontend

- A React web app in `web/` for customers, providers and admins, with types generated from the API and a "Show the SQL" drawer on every screen (allow-listed `EXPLAIN ANALYZE` for admins).
- New endpoints: free time slots, price quotes, areas, provider hours and services, monthly earnings, admin queues and the query catalogue.
- Fixed: `GET /me` works for providers and admins, and the API docs publish the Problem error schema.
- **Breaking:** the admin leaderboard returns `providerName` instead of `email`, and `POST /provider/services` returns 204. ([#14](https://github.com/madhavthesiya/sevak/pull/14))

## [2.2.0] - 2026-11-09: login, roles and the booking lifecycle

- JWT login with roles; a transactional create-booking flow with idempotency and coupon limits; the full job lifecycle, payments, reviews, complaints and admin actions.
- Rate limiting, expiry of unanswered requests, and a nightly demo reset.
- **Breaking:** `/customers/{id}/...` becomes `/me/...`, provider jobs and earnings move to `/provider/...`, and most routes need a bearer token. Production needs `SEVAK_JWT_SECRET` and `SEVAK_CORS_ORIGINS`. ([#12](https://github.com/madhavthesiya/sevak/pull/12))

## [2.1.0] - 2026-11-09: typed, versioned API

- A `/api/v1` API organised by feature, with typed responses, pagination metadata, keyset pagination for all bookings, stable error types, Actuator health checks, request IDs and scheduled view refreshes.
- **Breaking:** URLs move to `/api/v1`, JSON fields are camelCase, and `/health` moves to `/actuator/health`. ([#11](https://github.com/madhavthesiya/sevak/pull/11))

## [2.0.0-db] - 2026-11-09: database hardening

- The database enforces the marketplace's rules: no double booking, booking status rules, totals that can't drift, payment attempts and refunds, coupon limits and review rules. 107 tests, including concurrency races.
- **Breaking:** `scheduled_date` and `scheduled_time` are replaced by `scheduled_start` and `scheduled_end`. ([#10](https://github.com/madhavthesiya/sevak/pull/10))

## [1.2.0] - 2026-11-09: engineering foundation

- Flyway migrations, 65 integration tests on a real PostgreSQL (Testcontainers), and GitHub Actions CI. ([#2](https://github.com/madhavthesiya/sevak/pull/2))

## [1.1.0] - 2026-11-07: emergency fixes

- **Fixed:** revenue by category no longer counts a payment once per booking item; consistent seed data; materialized views filled after seeding; a customer can no longer read another customer's booking items; `/health` returns 503 when the database is down; `docker compose up` works on a fresh clone.
- **Added:** RFC 9457 Problem Details errors, input validation for paging parameters, and `sql/checks/data_integrity.sql`.
- **Removed:** duplicate indexes and the outdated `V2_improvements.sql`. ([#1](https://github.com/madhavthesiya/sevak/pull/1))

[3.3.0]: https://github.com/madhavthesiya/sevak/releases/tag/v3.3.0
[3.2.1]: https://github.com/madhavthesiya/sevak/releases/tag/v3.2.1
[3.2.0]: https://github.com/madhavthesiya/sevak/releases/tag/v3.2.0
[3.1.0]: https://github.com/madhavthesiya/sevak/releases/tag/v3.1.0
[3.0.0]: https://github.com/madhavthesiya/sevak/releases/tag/v3.0.0
[2.4.0]: https://github.com/madhavthesiya/sevak/releases/tag/v2.4.0
[2.3.0]: https://github.com/madhavthesiya/sevak/releases/tag/v2.3.0
[2.2.0]: https://github.com/madhavthesiya/sevak/releases/tag/v2.2.0
[2.1.0]: https://github.com/madhavthesiya/sevak/releases/tag/v2.1.0
[2.0.0-db]: https://github.com/madhavthesiya/sevak/releases/tag/v2.0.0-db
[1.2.0]: https://github.com/madhavthesiya/sevak/releases/tag/v1.2.0
[1.1.0]: https://github.com/madhavthesiya/sevak/releases/tag/v1.1.0
