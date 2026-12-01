# tripmate-backend -- EPIC-01 Tasks: Authentication and User Profiles

**Document type:** Task file\
**Epic:** EPIC-01, Phase 1\
**Repository:** `tripmate-backend`\
**Machine:** Mac 1\
**Spec:** [EPIC-01 spec](https://github.com/huynguyennang-agilityio/tripmate-docs/blob/main/docs/specs/epic-01/spec.md)\
**Status:** Proposed\
**Version:** 1.1

The tasks of EPIC-01 in this repository, in the order they start. Each task holds everything its Trello card will say ([development-flow.md](https://github.com/huynguyennang-agilityio/tripmate-docs/blob/main/docs/development-flow.md), section 1). The behaviour, the design, the order of the cards across repositories, and the checkpoints are in the spec, sections 2, 4, and 6. All the work is in the module `identity`.

Test case levels are the letters of [test-strategy.md](https://github.com/huynguyennang-agilityio/tripmate-docs/blob/main/docs/test-strategy.md), section 2. A case of level M has no automated test; it is shown once by hand and listed under Manual checks.

| Task | Title | Size | Risk | Depends on | Wave |
|------|-------|------|------|------------|------|
| [B0](#b0) | AUTH-01 Accounts contract stub | S | High | EPIC-11 foundation | 1 |
| [B1](#b1) | AUTH-01 Account tables and input rules | S | High | B0 | 2 |
| [B9](#b9) | AUTH-06 Email sender | S | High | B0 | 2 |
| [B2](#b2) | AUTH-01 Register | M | High | B1 | 3 |
| [B3](#b3) | AUTH-01 Sign in | S | High | B2 | 4 |
| [B7](#b7) | AUTH-03 Read and edit the profile | S | Low | B2 | 4 |
| [B10](#b10) | AUTH-06 Request a password reset | M | High | B2, B9 | 4 |
| [B12](#b12) | AUTH-07 Email verification | M | High | B2, B9 | 4 |
| [B4](#b4) | AUTH-02 Refresh with token rotation | M | High | B3 | 5 |
| [B5](#b5) | AUTH-02 Sign out | XS | High | B3 | 5 |
| [B6](#b6) | AUTH-02 Devices list and ending devices | M | High | B4 | 6 |
| [B11](#b11) | AUTH-06 Set a new password | S | High | B4, B10 | 6 |
| [B8](#b8) | FR-01 Protected endpoints test | S | Low | B5, B6, B7, B11, B12 | 7 |

## B0

**B0 AUTH-01 Accounts contract stub**

**Facts**

| Fact | Value |
|------|-------|
| Epic | EPIC-01 |
| Repository | `tripmate-backend` |
| Machine | Mac 1 |
| Size | S |
| Risk | High: it changes the contract, with every endpoint and error code of the epic |
| Depends on | EPIC-11 foundation |
| Requirements | AUTH-01, AUTH-02, AUTH-03, AUTH-06, AUTH-07, FR-01 |
| Spec sections | 2.5, 4.2, 5.1 |
| Wave | 1 |

**Scope**

- Every endpoint of 4.2, except `GET /v1/me/readiness-summary` (EPIC-13), declared as a stub that returns `501`, with its request and response schemas, its access declaration, and its `Idempotency-Key` rule of 4.2.
- Every response schema has an example.
- The error codes of 2.5 in the contract, `403 auth.origin_refused` among them, with the field codes `auth.email_invalid`, `auth.password_too_short`, `auth.password_too_long`, `auth.password_too_common`, and `profile.display_name_invalid`: each code is a named example, keyed by the code, of the error response of every operation that returns it, and the field codes are in the `fields` of the `400` examples, as the product owner decided on 2026-12-01.
- The register and sign-in bodies name the client kind: `web`, `mobile`, or `desktop` (5.1).
- `POST /v1/auth/sessions/end-others`, new in this epic; it and `DELETE /v1/auth/sessions/{id}` answer `204`.
- `PATCH /v1/me` takes the display name only, so a body with `email` is refused (5.1).
- No operation takes a user ID to read or edit a profile (2.4).
- CI publishes the draft contract.
- The IDs AUTH-01, AUTH-02, AUTH-03, AUTH-06, AUTH-07, and FR-01 in `tests/requirement-ids.txt`.
- Binding decisions of 5.1: register and sign-in name the client kind; sign-in, refresh, the reset confirm, and email verification take no `Idempotency-Key`.

**Leaves out**

- The behaviour of every endpoint: B1 to B12.
- Registering the new codes in the backend's code list: the card that first returns each code does it, once C0 has added its text.
- Tagging the draft contract and the text of each code in both languages: C0 in `tripmate-contracts`.

**Done when**

Every endpoint of 4.2 exists with its request and response schemas and the error codes of 2.5, and returns `501`; CI publishes the draft contract; the IDs of this epic are in `tests/requirement-ids.txt`

**Test cases**

| Case | Kind | Given | Expected | Level |
|------|------|-------|----------|-------|
| B0-1 | Main | Each endpoint of 4.2, called as its access declaration allows | `501`, and the contract marks the operation `x-stub: true` | A, C |
| B0-2 | Main | The generated contract | Every response schema has an example; every code of 2.5 is listed, the field codes too | C |
| B0-3 | Edge | A `signed_in` stub called with no token | `401 auth.not_signed_in`, not `501` | A |
| B0-4 | Main | `tests/requirement-ids.txt` | It holds AUTH-01, AUTH-02, AUTH-03, AUTH-06, AUTH-07, and FR-01 | U |

**Manual checks**

None.

## B1

**B1 AUTH-01 Account tables and input rules**

**Facts**

| Fact | Value |
|------|-------|
| Epic | EPIC-01 |
| Repository | `tripmate-backend` |
| Machine | Mac 1 |
| Size | S |
| Risk | High: it adds the tables `users`, `credentials`, and `sessions`; it changes rule files, so mutation testing runs on them |
| Depends on | B0 |
| Requirements | AUTH-01 |
| Spec sections | 2.1, 4.3, 5.1 |
| Wave | 2 |

**Scope**

- A migration for `users`, `credentials`, and `sessions` with the fields of 4.3: `sessions.last_used_at`, `sessions.replaced_token_hash`, `sessions.replaced_at`, `sessions.device_id`, `sessions.client_kind`, `sessions.created_at`, and `users.email_verified_at`; it migrates down again.
- The email compared without case (`citext`): one account per email, enforced by the database.
- Argon2id hashing and verifying of a password.
- The email rule of 2.1: trimmed, compared without case; a malformed email is refused with `400 request.invalid` and the field code `auth.email_invalid`.
- The password rule of 2.1: 10 to 128 characters, not on the list of common passwords; the length checked before the password is hashed.
- The display name rule of 2.1: 1 to 40 characters after trimming, any script, no line breaks.
- Binding decisions of 5.1: a password has at most 128 characters; a malformed email is the field code `auth.email_invalid`.

**Leaves out**

- The endpoints that use the rules: B2, B3, B7, B11.
- The table `email_tokens`: B9.

**Done when**

Migration for `users`, `credentials`, `sessions` with the fields of 4.3; Argon2id hashing; the email, password (10 to 128 characters), and display name rules of 2.1 as unit tests

**Test cases**

| Case | Kind | Given | Expected | Level |
|------|------|-------|----------|-------|
| B1-1 | Main | A password is hashed | The stored value is an Argon2id hash; the right password verifies and a wrong one does not | U |
| B1-2 | Edge | The same password hashed twice | Two different hashes | U |
| B1-3 | Edge | A password of 10 characters, and one of 9 | Accepted; refused with `auth.password_too_short` | U |
| B1-4 | Error | A password of 12 characters on the common list | Refused with `auth.password_too_common` | U |
| B1-5 | Edge | An email with spaces around it, and one in capital letters | Both are stored trimmed, and compare equal to the lower-case form | U |
| B1-6 | Error | An email with no `@`, and an empty one | `400 request.invalid` with the field code `auth.email_invalid` | U |
| B1-7 | Edge | Display names of 1 and of 40 characters, and a Vietnamese name with marks | Accepted, stored as typed after trimming | U |
| B1-8 | Error | Display names of 41 characters, of spaces only, and with a line break | Refused with `profile.display_name_invalid` | U |
| B1-9 | Main | An empty database | The migration creates `users`, `credentials`, and `sessions` with the fields of 4.3, and migrates down again | I |
| B1-10 | Error | A second user row with the same email in other case | The database refuses it | I |
| B1-11 | Edge | A password of 128 characters, and one of 129 | Accepted; refused with `auth.password_too_long`, without hashing it | U |

**Manual checks**

None.

## B9

**B9 AUTH-06 Email sender**

**Facts**

| Fact | Value |
|------|-------|
| Epic | EPIC-01 |
| Repository | `tripmate-backend` |
| Machine | Mac 1 |
| Size | S |
| Risk | High: it changes a table: it adds `email_tokens` |
| Depends on | B0 |
| Requirements | AUTH-06, AUTH-07 |
| Spec sections | 4.3, 5.1 |
| Wave | 2 |

**Scope**

- The migration for `email_tokens` (4.3): one row per link sent, with the user, the purpose (`password_reset` or `email_verification`), the token's hash, the language of the email, `expires_at`, `used_at`, `sent_at`, and `failed_at`; at most one unused row per user and purpose.
- The `EmailSender` interface, chosen by the setting `EMAIL_SENDER`, with three senders: Resend, SMTP, and a fake in memory for unit and integration tests.
- Mailpit as a service in `compose.yaml`: its page at `localhost:8025` for a person, its HTTP API for the end-to-end tests; on the local stack and in CI nothing leaves the machine.
- The settings `EMAIL_SENDER`, `RESEND_API_KEY`, `EMAIL_FROM`, and `WEB_BASE_URL` in `.env.example`, with no value; the worker refuses to start in production with no Resend key and names the setting.
- The send job: it sends one email for an `email_tokens` row and sets `sent_at`; a second run for the same row sends nothing.
- A refusal of Resend with a `4xx` other than `429` is final: the row gets `failed_at`, the job and the scheduler leave it, and Sentry gets a warning without the email address.
- A `429`, an error, or no answer in time leaves the row unsent, to be tried again; the error is logged without the email address.
- The scheduler query: every minute it enqueues the rows whose `sent_at` is empty, so losing Redis loses no email.
- The two emails, password reset and email verification, in Vietnamese and in English, following the row's language; each link starts with `WEB_BASE_URL` and points to the Web page of its purpose.
- Resend receives the email address, the display name, and the link only.
- Binding decisions of 5.1: B9 adds the `email_tokens` table; Resend sends the emails; emails are sent by the worker from the `email_tokens` row; on the local stack and in CI emails go to Mailpit through SMTP; until the beta dev and production send from Resend's test address; a refusal of Resend is final; the links in emails open the Web.
- The product owner creates the Resend account and puts the key in the Render environment group. No key or other secret is written in this repository, a card, or chat.

**Leaves out**

- The endpoints that write `email_tokens` rows: B10 and B12.
- Verifying the subdomain `mail.` in Resend and the new `EMAIL_FROM`: before the beta (mvp-roadmap.md, section 8).
- The Web pages Set a new password and Email verified: W7a and W8a.

**Done when**

The `email_tokens` migration; `EmailSender` with Resend, SMTP, and a fake in memory; Mailpit in `compose.yaml`; the settings `EMAIL_SENDER`, `RESEND_API_KEY`, `EMAIL_FROM`, and `WEB_BASE_URL` in `.env.example`; the send job, `failed_at`, and the scheduler query of 4.3; the two emails in both languages. The product owner creates the Resend account and puts the key in the Render environment group.

**Test cases**

| Case | Kind | Given | Expected | Level |
|------|------|-------|----------|-------|
| B9-1 | Main | An `email_tokens` row with `sent_at` empty | The job sends one email through the sender and sets `sent_at` | I |
| B9-2 | Edge | The job runs twice for the same row | One email | I |
| B9-3 | Error | Resend answers an error, or does not answer in time | The row stays unsent and the job is tried again; the error is logged without the email address | I |
| B9-4 | Main | An unsent row older than a minute, with the queue emptied | The scheduler enqueues it again, and it is sent | I |
| B9-5 | Main | `EMAIL_SENDER` set to SMTP on the local stack | The email is in Mailpit, with the link starting with `WEB_BASE_URL`; nothing leaves the machine | I |
| B9-8 | Error | Resend refuses the email with a `4xx` other than `429` | The row gets `failed_at`; neither the job nor the scheduler sends it again; Sentry gets a warning without the email address | I |
| B9-9 | Edge | Resend answers `429` | The row stays unsent and is tried again later | I |
| B9-6 | Main | Each purpose, in Vietnamese and in English | The subject and text in the row's language; the link points to the Web page of the purpose | U |
| B9-7 | Error | Production with no Resend key | The worker does not start, and says which setting is missing | U |

**Manual checks**

None.

## B2

**B2 AUTH-01 Register**

**Facts**

| Fact | Value |
|------|-------|
| Epic | EPIC-01 |
| Repository | `tripmate-backend` |
| Machine | Mac 1 |
| Size | M |
| Risk | High: it issues tokens, makes a session, and sets the refresh cookie |
| Depends on | B1 |
| Requirements | AUTH-01 |
| Spec sections | 2.1, 2.5, 4.2, 5.1 |
| Wave | 3 |

**Scope**

- `POST /v1/auth/register`, public, with `Idempotency-Key` required: email, password, display name, and the client kind.
- The rules of 2.1 checked together: `400 request.invalid` with every field code that applies.
- `201` with the same body as sign-in: the user is signed in at once, with a new session, an access token, and a refresh token.
- For the client kind `web` the refresh token is set as the cookie of security.md, section 2.1, and left out of the body; for `mobile` and `desktop` it is in the body and no cookie is set.
- `409 auth.email_taken` for an email that has an account, also in other case or with spaces around it.
- The sign-up rate limit: 5 per hour per IP address, then `429 rate.limited` with `Retry-After`.
- Neither the response nor the log line holds the password or its hash.
- Binding decisions of 5.1: the display name is asked at registration; register says when an email is taken; register names the client kind in the body.

**Leaves out**

- The verification email sent at registration: B12.
- Sign in and one session per user and device: B3.
- The screens Register and Profile setup: W1a, W4a, M1a, M4a.

**Done when**

`POST /v1/auth/register` with `Idempotency-Key` returns `201` and tokens; `409 auth.email_taken`, also for an email in other case; sign-up rate limit

**Test cases**

| Case | Kind | Given | Expected | Level |
|------|------|-------|----------|-------|
| B2-1 | Main | A new email, a valid password, and a display name | `201` with the body of sign-in; one user, one session | A, I |
| B2-2 | Error | An email that has an account | `409 auth.email_taken`; no new user | A |
| B2-3 | Edge | That email in other case, or with spaces around it | `409 auth.email_taken` | A |
| B2-4 | Error | A short password and an invalid display name together | `400 request.invalid` with both field codes | A |
| B2-5 | Edge | The same `Idempotency-Key` and body sent twice | The same response; one user | A |
| B2-6 | Error | No `Idempotency-Key` | `400 request.idempotency_key_required` | A |
| B2-7 | Edge | Six sign-ups from one IP address within an hour | The first five pass; the sixth returns `429 rate.limited` with `Retry-After` | A |
| B2-8 | Main | Any register response and its log line | Neither holds the password or its hash | A |
| B2-9 | Edge | The client kind is Web; then Mobile | The refresh token is set as the cookie of security.md, section 2.1, and is not in the body; then it is in the body and no cookie is set | A |

**Manual checks**

None.

## B3

**B3 AUTH-01 Sign in**

**Facts**

| Fact | Value |
|------|-------|
| Epic | EPIC-01 |
| Repository | `tripmate-backend` |
| Machine | Mac 1 |
| Size | S |
| Risk | High: it issues tokens and makes and ends sessions |
| Depends on | B2 |
| Requirements | AUTH-01, AUTH-02 (one session per user and device) |
| Spec sections | 2.2, 2.3, 4.2, 4.3, 5.1 |
| Wave | 4 |

**Scope**

- `POST /v1/auth/login`, public, with no `Idempotency-Key`: email, password, and the client kind in the body, and the device ID in the header `X-Device-Id` (api-design.md).
- `200` with an access token and a refresh token, and a new session named from the device type and the client, for example "iPhone · TripMate app" or "Chrome on macOS · Web"; the refresh token handled by client kind as in B2.
- The email trimmed and compared without case.
- Wrong email and wrong password give the same status, code, and body: `401 auth.invalid_credentials`.
- Rate limits of 10 attempts per 15 minutes, keyed by email and by IP address (security.md, section 2.2): the eleventh attempt within 15 minutes returns `429 rate.limited` with `Retry-After`; after the 15 minutes sign-in works again.
- A second sign-in by the same user from the same device ID ends that user's earlier session on the device; another user's session on the device is not touched.
- Sign-in is written to the structured log without the email.
- Binding decisions of 5.1: sign-in takes no `Idempotency-Key`; sign-in names the client kind in the body; a second sign-in by the same user from a device ID ends that user's earlier session there.

**Leaves out**

- Refresh: B4.
- Sign out: B5.
- The devices list: B6. Case B3-8 reads it through the `sessions` table until B6 exists.
- Forgot password: B10.

**Done when**

`POST /v1/auth/login` makes a session; wrong email and wrong password both give `401 auth.invalid_credentials`; rate limits by email and by IP address; a second sign-in by the same user from the same device ID ends that user's earlier session there

**Test cases**

| Case | Kind | Given | Expected | Level |
|------|------|-------|----------|-------|
| B3-1 | Main | The right email and password | `200` with an access token and a refresh token; a session named from the device type and the client | A, I |
| B3-2 | Error | The right email and a wrong password | `401 auth.invalid_credentials` | A |
| B3-3 | Error | An email with no account | The same status, code, and body as B3-2 | A |
| B3-4 | Edge | The email in other case, or with spaces around it | Signs in | A |
| B3-5 | Edge | Eleven attempts for one email within 15 minutes, the last with the right password | The eleventh returns `429 rate.limited` with `Retry-After` | A |
| B3-6 | Edge | Eleven attempts from one IP address, each for a different email | The eleventh returns `429 rate.limited` | A |
| B3-7 | Edge | The 15 minutes have passed | Sign-in works again | A |
| B3-8 | Edge | A second sign-in by the same user from the same device ID | That user's earlier session on the device is ended; the devices list shows one row for the device | A, I |
| B3-9 | Edge | Another user signs in with the same device ID | The first user's session on that device still works | A |

**Manual checks**

- [ ] Checkpoint: Register and sign in through the API on the local stack (backend half of the checkpoint after B3 and W2a).

## B7

**B7 AUTH-03 Read and edit the profile**

**Facts**

| Fact | Value |
|------|-------|
| Epic | EPIC-01 |
| Repository | `tripmate-backend` |
| Machine | Mac 1 |
| Size | S |
| Risk | Low: it reads and edits the display name only; it changes no contract, table, token, or session |
| Depends on | B2 |
| Requirements | AUTH-03 |
| Spec sections | 2.4, 4.2, 5.1 |
| Wave | 4 |

**Scope**

- `GET /v1/me`: the display name and the email.
- `PATCH /v1/me`, with no `If-Match`: the display name, with the rules of 2.1; `200`, and the name stored trimmed.
- A display name that breaks the rules: `400 request.invalid` with `profile.display_name_invalid`; the name is unchanged.
- A body with an `email` field: `400 request.invalid`; the email is unchanged.
- Only the user, through `/v1/me`: no operation takes a user ID to read or edit a profile.
- Binding decisions of 5.1: `PATCH /v1/me` with an email returns `400 request.invalid`; a changed display name showing in every trip, and the number of trips on Profile, are built in the EPIC-02 spec.

**Leaves out**

- `email_verified` in `GET /v1/me`: B12.
- The devices list on Profile: B6.
- A changed display name showing in every trip: the EPIC-02 spec.
- The number of trips by group on Profile: the EPIC-02 spec, when trips exist (5.1).
- Changing the email, the avatar (AUTH-04), and deleting the account: out of this epic.
- `GET /v1/me/readiness-summary`: EPIC-13.

**Done when**

`GET` and `PATCH /v1/me` with the display name rules; no way to read another user

**Test cases**

| Case | Kind | Given | Expected | Level |
|------|------|-------|----------|-------|
| B7-1 | Main | `GET /v1/me` for a new user | The display name and the email | A |
| B7-2 | Main | `PATCH /v1/me` with a valid display name | `200`; `GET /v1/me` returns the new name, trimmed | A |
| B7-3 | Error | A display name of 41 characters, of spaces only, or with a line break | `400 request.invalid` with `profile.display_name_invalid`; the name is unchanged | A |
| B7-4 | Error | `PATCH /v1/me` with an `email` field | `400 request.invalid`; the email is unchanged | A |
| B7-5 | Edge | The contract | No operation takes a user ID to read or edit a profile | C |

**Manual checks**

None.

## B10

**B10 AUTH-06 Request a password reset**

**Facts**

| Fact | Value |
|------|-------|
| Epic | EPIC-01 |
| Repository | `tripmate-backend` |
| Machine | Mac 1 |
| Size | M |
| Risk | High: it makes the reset link's token |
| Depends on | B2, B9 |
| Requirements | AUTH-06 |
| Spec sections | 2.6, 4.2, 4.3, 5.1 |
| Wave | 4 |

**Scope**

- `POST /v1/auth/password-reset`, public, with `Idempotency-Key` required: always `202` with the same body, whether or not an account exists, and in the same time.
- For an email that has an account, trimmed and compared without case: one `password_reset` row with a single-use token of 256 random bits, valid 30 minutes, stored as a hash, in the request's language; the API writes it in its transaction and enqueues the send job after the commit.
- Asking again makes the earlier link stop working.
- Limits of 2.6 and security.md, section 2.2: 3 emails per hour for one email address, then the same answer and nothing sent; 10 requests per hour from one IP address, then `429 rate.limited` with `Retry-After`.
- The log holds neither the token nor the email.
- A password reset works for an email that is not verified (2.7).
- Binding decisions of 5.1: password reset by email is in the MVP; emails are sent by the worker from the `email_tokens` row.

**Leaves out**

- Setting the new password: B11.
- The `email_tokens` table and sending the email: B9.
- Accounts with Google or Apple: AUTH-05 (P1).
- The screens Forgot password and Set a new password: W7a and M7a.

**Done when**

`POST /v1/auth/password-reset` always answers `202` with the same body; the limits of 2.6

**Test cases**

| Case | Kind | Given | Expected | Level |
|------|------|-------|----------|-------|
| B10-1 | Main | An email that has an account | `202`; one `email_tokens` row valid 30 minutes, in the request's language; one email | A, I |
| B10-2 | Error | An email with no account | The same status and body as B10-1; no row and no email | A |
| B10-3 | Edge | That email in other case, or with spaces around it | As B10-1 | A |
| B10-4 | Edge | A fourth request for one email within an hour | The same `202` and body; no new row and no email | A |
| B10-5 | Edge | An eleventh request from one IP address within an hour | `429 rate.limited` with `Retry-After` | A |
| B10-6 | Main | Two requests, then the first link is used | The first gives `410 auth.link_expired`; the second works | A |
| B10-7 | Main | The table and the log line | The table holds the token's hash only; the log holds neither the token nor the email | I |
| B10-8 | Error | No `Idempotency-Key` | `400 request.idempotency_key_required` | A |

**Manual checks**

None.

## B12

**B12 AUTH-07 Email verification**

**Facts**

| Fact | Value |
|------|-------|
| Epic | EPIC-01 |
| Repository | `tripmate-backend` |
| Machine | Mac 1 |
| Size | M |
| Risk | High: it changes the register endpoint and makes the verification link's token |
| Depends on | B2, B9 |
| Requirements | AUTH-07 |
| Spec sections | 2.7, 4.2, 4.3, 5.1 |
| Wave | 4 |

**Scope**

- Registering writes one `email_verification` row and sends one email; the user is signed in at once and is never blocked.
- The token is made and stored as in 2.6: a single-use token of 256 random bits, stored as a hash, valid 7 days.
- `POST /v1/auth/email-verification`, public, with the link's token in the body and no `Idempotency-Key`: `204`, and `users.email_verified_at` is set; a link already used for an email that is verified answers `204` again.
- A link that is unknown or expired: `410 auth.link_expired`.
- `POST /v1/me/email-verification/resend`, with `Idempotency-Key` required: `204`; while the email is not verified, a new email, and the earlier link stops working; when the email is verified, nothing is sent.
- Send again is limited to 3 per hour per user, then `429 rate.limited` with `Retry-After`.
- `GET /v1/me` returns `email_verified`.
- Verification changes only what Profile shows.
- Binding decisions of 5.1: email verification is in the MVP and never blocks the user; the reset confirm and email verification take no `Idempotency-Key`; the links in emails open the Web.

**Leaves out**

- The `email_tokens` table and sending the email: B9.
- Linking a Google or Apple account to a verified email: AUTH-05 (P1).
- The page Email verified and "Not verified" with Send again on Profile: W8a and M8a.

**Done when**

Register sends the email; `POST /v1/auth/email-verification` and `POST /v1/me/email-verification/resend`; `GET /v1/me` returns `email_verified`

**Test cases**

| Case | Kind | Given | Expected | Level |
|------|------|-------|----------|-------|
| B12-1 | Main | A user registers | One verification row valid 7 days and one email; the user is signed in; `GET /v1/me` returns `email_verified: false` | A, I |
| B12-2 | Main | The link is used, with no access token | `204`; `GET /v1/me` returns `email_verified: true` | A |
| B12-3 | Edge | The same link used a second time | `204` again | A |
| B12-4 | Error | A link 8 days old, and a token that was never issued | `410 auth.link_expired` for both | A |
| B12-5 | Main | Send again while the email is not verified | `204`; a new email; the earlier link gives `410 auth.link_expired` | A |
| B12-6 | Edge | Send again when the email is verified | `204`; no email | A |
| B12-7 | Edge | A fourth Send again within an hour | `429 rate.limited` with `Retry-After` | A |

**Manual checks**

None.

## B4

**B4 AUTH-02 Refresh with token rotation**

**Facts**

| Fact | Value |
|------|-------|
| Epic | EPIC-01 |
| Repository | `tripmate-backend` |
| Machine | Mac 1 |
| Size | M |
| Risk | High: it replaces tokens and ends sessions |
| Depends on | B3 |
| Requirements | AUTH-02 |
| Spec sections | 2.3, 4.2, 4.3, 5.1 |
| Wave | 5 |

**Scope**

- `POST /v1/auth/refresh`, public, with no `Idempotency-Key`: Web sends the cookie, Mobile and Desktop send the token in the body; Web gets the new cookie; a Web refresh whose `Origin` is not the Web's address gets `403 auth.origin_refused` (security.md, section 4).
- Each refresh replaces the refresh token, keeps the previous token's hash in `sessions.replaced_token_hash` with `sessions.replaced_at`, and sets `sessions.last_used_at`; the table holds hashes only.
- The replaced refresh token presented again within 30 seconds of its replacement, from the same device ID: a new pair, and the pair issued before it stops working; the session stays.
- The replaced refresh token presented later than 30 seconds, or from another device ID: the whole session is ended.
- Lifetime: a session ends after 30 days with no refresh, and 180 days after sign-in (`sessions.created_at`) however often it is refreshed.
- A refresh for a session that was ended, and for a token that was never issued: `401 auth.session_ended`.
- Session ends are written to the structured log without the email.
- Binding decisions of 5.1: refresh takes no `Idempotency-Key`; refresh answers `401 auth.session_ended` for a token that was never issued; a replaced refresh token within 30 seconds from the same device ID gets a new pair; a session ends 180 days after sign-in; a Web refresh from another `Origin` returns `403 auth.origin_refused`.

**Leaves out**

- The client side of refresh (one refresh on `401 auth.token_expired`, one refresh in flight): W3a, M3a, D1.
- Sign out: B5.
- Ending devices: B6.

**Done when**

`POST /v1/auth/refresh` replaces the refresh token and sets `last_used_at`; a replaced token ends the session, except within 30 seconds from the same device ID; a session ends 180 days after sign-in; an ended session gives `401 auth.session_ended`

**Test cases**

| Case | Kind | Given | Expected | Level |
|------|------|-------|----------|-------|
| B4-1 | Main | A valid refresh token | A new access token and a new refresh token; `last_used_at` is set | A, I |
| B4-2 | Error | The replaced refresh token, presented again 31 seconds after its replacement | `401 auth.session_ended`; the newer refresh token of that session fails as well | A, I |
| B4-3 | Error | The refresh token of a session that was signed out | `401 auth.session_ended` | A |
| B4-4 | Edge | A session last refreshed 29 days ago, and one 30 days ago | The first refreshes; the second returns `401 auth.session_ended` | A |
| B4-5 | Error | A refresh token that was never issued | `401 auth.session_ended` | A |
| B4-6 | Edge | The same refresh token sent twice at the same moment from one device | Both get a new pair; only the pair given last works; the session stays | I |
| B4-7 | Main | Web sends the cookie; Mobile sends the token in the body | Both refresh; Web gets the new cookie | A |
| B4-8 | Edge | A Web refresh from another `Origin` | `403 auth.origin_refused` | A |
| B4-9 | Main | The `sessions` table after a refresh | It holds hashes only, never a refresh token | I |
| B4-10 | Edge | The replaced refresh token presented again 29 seconds after its replacement, from the same device ID | A new pair; the pair issued before it stops working; the session stays | A, I |
| B4-11 | Error | The replaced refresh token presented again within 30 seconds, from another device ID | `401 auth.session_ended`; the session is ended | A |
| B4-12 | Edge | Two sessions refreshed yesterday, one signed in 179 days ago and one 180 days ago | The first refreshes; the second returns `401 auth.session_ended` | A |

**Manual checks**

None.

## B5

**B5 AUTH-02 Sign out**

**Facts**

| Fact | Value |
|------|-------|
| Epic | EPIC-01 |
| Repository | `tripmate-backend` |
| Machine | Mac 1 |
| Size | XS |
| Risk | High: it ends sessions |
| Depends on | B3 |
| Requirements | AUTH-02 |
| Spec sections | 2.3, 4.2 |
| Wave | 5 |

**Scope**

- `POST /v1/auth/logout`, with the access token: ends this device's session at once.
- After sign-out, the session's refresh returns `401 auth.session_ended`, and its access token returns `401 auth.token_expired` at the next request, also for a second sign-out.
- A Web sign-out clears the refresh cookie.
- The user's other devices stay signed in.
- Sign-out is written to the structured log without the email.

**Leaves out**

- Landing on Welcome and clearing the tokens on the client: W3a, M3a, D2.
- Ending other devices: B6.

**Done when**

`POST /v1/auth/logout` ends the session at once and clears the Web cookie

**Test cases**

| Case | Kind | Given | Expected | Level |
|------|------|-------|----------|-------|
| B5-1 | Main | A signed-in device signs out | Its refresh returns `401 auth.session_ended`, and its access token returns `401 auth.token_expired` at the next request | A |
| B5-2 | Main | A Web sign-out | The response clears the refresh cookie | A |
| B5-3 | Edge | The user's other devices | They stay signed in | A |
| B5-4 | Edge | Sign out sent a second time with the same access token | `401 auth.token_expired` | A |

**Manual checks**

None.

## B6

**B6 AUTH-02 Devices list and ending devices**

**Facts**

| Fact | Value |
|------|-------|
| Epic | EPIC-01 |
| Repository | `tripmate-backend` |
| Machine | Mac 1 |
| Size | M |
| Risk | High: it ends sessions |
| Depends on | B4 |
| Requirements | AUTH-02 |
| Spec sections | 2.3, 2.5, 4.2, 5.1 |
| Wave | 6 |

**Scope**

- `GET /v1/auth/sessions`: every active session of the caller, with its name and last use (`sessions.last_used_at`); the current one is marked; another user's sessions are never listed.
- `DELETE /v1/auth/sessions/{id}`: `204`, and that session ends at once; its next request fails with `401 auth.token_expired`, and its refresh with `401 auth.session_ended`.
- The current session: `422 auth.session_is_current`; the session stays.
- A session of another user, or an unknown ID: `404 auth.session_not_found` for both.
- `POST /v1/auth/sessions/end-others`: `204`, and every session except the current one ends; with only the current session, nothing changes.
- Session ends are written to the structured log without the email.
- Binding decision of 5.1: ending a device returns `422 auth.session_is_current` for the current session, and `404 auth.session_not_found` for another user's session and for an unknown ID alike; `end-others` returns `204`.

**Leaves out**

- The devices list on Profile: W6a and M6a.

**Done when**

`GET /v1/auth/sessions` marks the current one; `DELETE /v1/auth/sessions/{id}` refuses the current one; `POST /v1/auth/sessions/end-others`; an ended device's next refresh fails

**Test cases**

| Case | Kind | Given | Expected | Level |
|------|------|-------|----------|-------|
| B6-1 | Main | A user with three active sessions and one ended | The list has the three active ones, each with its name and last use, and marks the current one | A |
| B6-2 | Edge | Another user's sessions | They are never in the list | A |
| B6-3 | Main | `DELETE` on another session of the user | `204`; that device's refresh returns `401 auth.session_ended`, and its next request `401 auth.token_expired` | A |
| B6-4 | Error | `DELETE` on the current session | `422 auth.session_is_current`; the session stays | A |
| B6-5 | Error | `DELETE` on a session of another user, or on an unknown ID | `404 auth.session_not_found` for both | A |
| B6-6 | Main | `end-others` with three active sessions | The two others are ended; the current one still works | A |
| B6-7 | Edge | `end-others` with only the current session | `204`; nothing changes | A |

**Manual checks**

None.

## B11

**B11 AUTH-06 Set a new password**

**Facts**

| Fact | Value |
|------|-------|
| Epic | EPIC-01 |
| Repository | `tripmate-backend` |
| Machine | Mac 1 |
| Size | S |
| Risk | High: it changes the password and ends every session of the user |
| Depends on | B4, B10 |
| Requirements | AUTH-06 |
| Spec sections | 2.6, 4.2, 5.1 |
| Wave | 6 |

**Scope**

- `POST /v1/auth/password-reset/confirm`, public, with the link's token and the new password in the body and no `Idempotency-Key`: `204`.
- The new password follows the rules of 2.1; a password that breaks them gives `400 request.invalid` with the field code, and the link still works.
- The link works once, for 30 minutes; a link that is unknown, used, or expired gives `410 auth.link_expired`, with the same body for each, and the password is unchanged.
- Setting the new password ends every session of the user and signs nobody in: the response carries no token and sets no cookie.
- Binding decisions of 5.1: setting a new password signs nobody in and ends every session; the reset confirm takes no `Idempotency-Key`.

**Leaves out**

- The page Set a new password, which sends the user to Sign in: W7a.
- Accounts with Google or Apple: AUTH-05 (P1).

**Done when**

`POST /v1/auth/password-reset/confirm`: the password rules, a link that works once for 30 minutes, every session ended, no session made

**Test cases**

| Case | Kind | Given | Expected | Level |
|------|------|-------|----------|-------|
| B11-1 | Main | A valid link and a valid password | `204`; the new password signs in and the old one does not | A |
| B11-2 | Main | The user has three active sessions | Every one is ended: each refresh returns `401 auth.session_ended` | A |
| B11-3 | Error | A link used once already | `410 auth.link_expired`; the password is unchanged | A |
| B11-4 | Edge | A link 29 minutes old, and one 31 minutes old | The first works; the second gives `410 auth.link_expired` | A |
| B11-5 | Error | A token that was never issued | `410 auth.link_expired`, with the same body as B11-3 | A |
| B11-6 | Error | A short, a common, and a too long password | `400 request.invalid` with the field code; the link still works | A |
| B11-7 | Edge | The response | Carries no token and sets no cookie | A |

**Manual checks**

- [ ] Checkpoint: A password reset through the API on the local stack with Mailpit (backend half of the checkpoint after B11 and W7a).

## B8

**B8 FR-01 Protected endpoints test**

**Facts**

| Fact | Value |
|------|-------|
| Epic | EPIC-01 |
| Repository | `tripmate-backend` |
| Machine | Mac 1 |
| Size | S |
| Risk | Low: it adds a test only |
| Depends on | B5, B6, B7, B11, B12 |
| Requirements | FR-01 |
| Spec sections | 3, 4.2 |
| Wave | 7 |

**Scope**

- A test generated from the contract: every operation except the public ones of 4.2 (register, sign-in, refresh, the two password reset endpoints, and email verification) and the health check refuses a missing, expired, or forged token.
- No token or a forged token: `401 auth.not_signed_in`; an expired token, or the token of an ended session: `401 auth.token_expired`.
- The public operations and the health check never answer `401 auth.not_signed_in`.
- An operation added to the contract is covered with no change to the test.

**Leaves out**

- Releasing the contract: C1 in `tripmate-contracts`.

**Done when**

A test generated from the contract: every endpoint except the public ones of 4.2 and the health check refuses a missing, expired, or forged token

**Test cases**

| Case | Kind | Given | Expected | Level |
|------|------|-------|----------|-------|
| B8-1 | Main | Every operation of the contract except the public ones of 4.2 and the health check, with no token | `401 auth.not_signed_in` | A |
| B8-2 | Main | The same operations with an expired token, and with a forged one | `401 auth.token_expired`; `401 auth.not_signed_in` | A |
| B8-3 | Edge | The same operations with the token of an ended session | `401 auth.token_expired` | A |
| B8-4 | Edge | The public operations and the health check, with no token | None answers `401 auth.not_signed_in` | A |
| B8-5 | Edge | A contract with one more operation | The test covers it with no change to the test | A |

**Manual checks**

- [ ] Checkpoint: Every backend row of section 3 has a passing test, before the contract is released.

## Version History

| Version | Date | Changes |
|---------|------|---------|
| 1.0 | 2026-12-01 | First version: the 13 tasks of EPIC-01 in this repository, from the EPIC-01 spec, sections 6 and 7, with scope, what each leaves out, the reason for its risk level, and its manual checks. |
| 1.1 | 2026-12-01 | B0 scope, as the product owner decided before the tests: each error code is a named example of the error responses that return it, with the field codes in the `400` examples; B0 does not register the codes, the card that first returns each one does. |
