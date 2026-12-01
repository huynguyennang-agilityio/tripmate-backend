# tripmate-backend

The TripMate backend: the FastAPI app, the worker, the scheduler, and
migrations. This file holds only what is about this repository's code:
setup, commands, and coding conventions.

## Read first

The product documents live in `../tripmate-docs/` (cloned side by side)
and are never copied here:

- `../tripmate-docs/GLOSSARY.md`: the terms; use them in code and names.
- `../tripmate-docs/prd.md`: requirements and their IDs.
- `../tripmate-docs/docs/architecture.md`: modules and their rules,
  background work, hosting.
- `../tripmate-docs/docs/api-design.md`, `data-model.md`,
  `security.md`, `test-strategy.md`, `development-flow.md`.
- `../tripmate-docs/docs/specs/<epic>/spec.md`: the spec of the epic
  being built, with each card's test cases.

The shared rules every session follows (language, decisions, status,
secrets) are in `../tripmate-docs/CLAUDE.md`, section "Working on
several machines".

## Setup

- Python 3.13 and [uv](https://docs.astral.sh/uv/).
- `uv sync` installs every dependency from `uv.lock`.
- The tests need a real PostgreSQL and Redis: `docker compose up -d postgres redis`
  (`compose.yaml` also runs the whole stack, see "Commands"), or your own.
- When a PostgreSQL already runs on port 5432 (as on Mac 1), start it
  with another host port, for example
  `POSTGRES_HOST_PORT=5433 docker compose up -d`, and use that port in
  `TEST_DATABASE_URL`.
- The tests empty every table of the database `TEST_DATABASE_URL` names, so
  its name must end in `_test` or they fail at once. Compose creates
  `tripmate_test` when its volume is first made; on an older volume or your
  own PostgreSQL, run `createdb -h 127.0.0.1 -U tripmate tripmate_test`.

## Commands

| What | Command |
|------|---------|
| Tests | `TEST_DATABASE_URL=postgresql+asyncpg://tripmate@127.0.0.1:5432/tripmate_test TEST_REDIS_URL=redis://127.0.0.1:6379/0 uv run pytest tests -q` |
| Lint and format | `uv run ruff check .` and `uv run ruff format --check .` |
| Types | `uv run mypy app flowchecks` |
| Module boundaries | `uv run lint-imports` |
| Local PostgreSQL and Redis only | `docker compose up -d postgres redis` |
| The whole stack (PostgreSQL, Redis, `migrate`, `seed`, then the API on `127.0.0.1:8000`, the worker, and the scheduler, from the image built from the `Dockerfile`) | `docker compose up --build --wait` (`RELEASE_VERSION` sets the version `/v1/health` returns, `local` by default) |
| Seed data | `python -m app.seed` (compose runs it after the migrations; each module registers its seed with `registry.add_seed(seed)`, an idempotent `async def seed(session)` that never commits; with the stack up it is `docker compose run --rm seed`) |
| Smoke tests against the running stack | `uv run pytest tests/e2e -q` (left out of `pytest tests`; needs the stack up, CI job `e2e-smoke`) |
| The three processes in one container (production until the beta) | `python -m app.all_in_one` |
| One process, from the repository root | `python -m app.main`, `python -m app.worker`, `python -m app.scheduler` (the image's default command is the API) |

The tests are not safe to run in parallel. A test that needs PostgreSQL
or Redis fails, never skips, when `TEST_DATABASE_URL` or
`TEST_REDIS_URL` is missing.

## CI

Every card's pull request goes into `develop`; `main` takes only release pull requests
(`Release v<major>.<minor>.<patch>`, from `develop`). `.github/workflows/ci.yml` runs on every pull
request to `develop` or `main` and on every push to either. Each job except `deploy-dev` is a check
that is required on `develop` and `main` (EPIC-11 spec, section 2.9); the check's name is the job's
name:

| Job | Runs |
|-----|------|
| `lint` | `ruff check .` and `ruff format --check .` |
| `types` | `mypy app flowchecks` |
| `unit` | `pytest tests/unit` (unit and property tests) |
| `integration` | `pytest tests --ignore=tests/unit` (everything but the unit tests, and `tests/e2e`, which `norecursedirs` leaves out) against PostgreSQL 16 and Redis 7 service containers |
| `requirements` | after `unit` and `integration` (it runs even when one failed, but not when the run was cancelled, and fails when a JUnit artifact is missing): `flowchecks.requirements` reads the JUnit XML both jobs write, keeps `requirements-report.md` and `.json` as an artifact, and writes the job summary |
| `imports` | `lint-imports` |
| `error-codes` | `python -m app.platform.error_codes` lists the codes; `flowchecks.error_codes --translations <dir> --codes <file>` checks that every error code a module registers (`registry.add_error_codes`) or the platform returns (`PLATFORM_ERROR_CODES`) has text in `en` and `vi` in the `translations` folder of `tripmate-contracts`, checked out at the commit in `contracts-ref` (the job fails unless the file holds a full 40-character SHA) |
| `contract` | generates `openapi.json` and runs the example check (no service needed), then migrates a PostgreSQL 16 service and runs Schemathesis on the app in process (ASGI, with its lifespan, PostgreSQL 16 and Redis 7 services); keeps `openapi.json` as an artifact |
| `migrations` | exactly one Alembic head, `alembic upgrade head`, `alembic check` |
| `audit` | `pip-audit` on the locked dependencies |
| `secrets` | gitleaks over the commits of the change and the checked-out files |
| `image` | `docker build` of the `Dockerfile`, no push, then imports `app.main`, `app.worker`, `app.scheduler`, `app.seed`, and `app.all_in_one` inside the built image |
| `e2e-smoke` | `docker compose up --build --wait`, then `pytest tests/e2e`; `docker compose logs` when it fails |
| `deploy-dev` | not a required check; only on a push to `develop`, and `needs` every job above. Builds the image with `RELEASE_VERSION` the full commit SHA and pushes `ghcr.io/<owner>/tripmate-backend:<sha>` (`GITHUB_TOKEN`, `packages: write`), then calls the deploy hook of the secret `RENDER_DEPLOY_HOOK_DEV` with the image (the job has `environment: dev`, which holds that secret and allows `develop` only, so a branch cannot read it; it is not a repository secret) (`&imgURL=`; the address goes to curl on standard input, never on a command line; a missing secret fails the job), then `python3 scripts/wait_for_release.py "$DEV_HEALTH_URL" <sha> --timeout 600 --interval 10` (the repository variable `DEV_HEALTH_URL` overrides dev's default address). Concurrency group `deploy-dev`, never cancelled, so deploys never overlap. They are not guaranteed to run in order (GitHub keeps one waiting job per group, and an older merge's checks can end later), so the job first reads the tip of `develop` with `git ls-remote` and deploys nothing, with a notice, when its commit is no longer the tip: the later commit's own run deploys it |

`.github/workflows/release.yml` (F18) runs on every push to `main` and acts only on the merge of a
release pull request: job `check` reads the pull requests of the pushed commit
(`gh api commits/<sha>/pulls`) and goes on only when exactly one merged pull request into `main`
has head `develop` of this repository and a title exactly `Release v<major>.<minor>.<patch>` (the
title is only ever data in a shell variable). Job `tag` tags the pushed commit with the version
through the API (it fails when the tag exists on another commit; a re-run passes); job `image` calls
`release-image.yml` as a reusable workflow (a tag pushed with `GITHUB_TOKEN` does not start
workflows) with the version and the commit; job `deploy-production` (`environment: production`,
which holds the secret `RENDER_DEPLOY_HOOK_PROD` and allows `main` only) calls the hook with the
image and waits on the repository variable `PROD_HEALTH_URL` (the wait is skipped, with a note,
when it is unset). With no secret it writes in its summary that production does not exist yet, and
passes. The product owner creates both environments and sets the secrets; nothing prints them.
Release pull requests are merged with a merge commit, and `main` is merged back into `develop`
afterwards (ops/README.md).

`.github/workflows/release-image.yml` runs on every pushed tag of the form `v<major>.<minor>.<patch>` (from `v0.1.0`; EPIC-11 spec,
sections 2.8 and 3.10; its first step checks the tag with a regular expression) and publishes the image to `ghcr.io/<owner>/tripmate-backend`
with the git tag and the commit SHA as tags, using the run's `GITHUB_TOKEN`
(`packages: write`) and no other secret. The image's `RELEASE_VERSION` is the tag.

Dev (and, once created, production) until the beta is `render.yaml` (one free web service running
`python -m app.all_in_one` after `alembic upgrade head`, free Key Value, no database; PostgreSQL
is Supabase). The alert rules for Grafana Cloud and the manual steps are in `ops/`.

`contracts-ref` (repository root) holds the full commit SHA of
`tripmate-contracts` that the backend pins: one line, no comment. It is
pinned by commit SHA until CT2 adds tags. Moving the pin is a normal pull
request that edits this file; the `error-codes` job checks that commit out
into `contracts/` and runs the check there.

`tests/requirement-ids.txt` lists the P0 requirement IDs in scope, one per line in the form of
prd.md (`AUTH-01`: capital letters, a hyphen, two digits; `#` starts a comment). `requirements`
fails when a listed ID has no test that ran (a skipped test does not count) and when a test is
named with an ID that is not listed (`test_AUTH_01_...` is the ID `AUTH-01`; card case IDs such
as `test_F1_4_...` are not read). The first card of each epic adds that epic's IDs. Run it by
hand: `uv run python -m flowchecks.requirements --ids tests/requirement-ids.txt --junit <file> --out <dir>`.

The four flow checks are in `.github/workflows/flow.yml` (a call of the
reusable `flow-checks.yml`) and `risk-gate.yml` (section "Flow checks"). Checks of later cards
join these files in their own cards. Third-party
actions are pinned to a full commit SHA with the version in a comment.

## Contract

- Generate the contract: `uv run python -m app.contract generate openapi.json`
  (needs no setting and no service; the same app gives the same bytes;
  `python -m app.platform.contract ...` runs the same entry). Check the
  examples: `... app.contract check openapi.json`. `info.version` is a constant
  (`CONTRACT_VERSION`): the real contract version comes from the tags of `tripmate-contracts`.
- Declare a stub in a module's `api.py` with `stub(router, "GET", "/path", response_model=M)`
  from `app/platform/contract.py`: the contract marks it `x-stub: true`, it answers
  `501 server.not_implemented`, and the check fails (naming `<METHOD> <path>`) when a response
  schema has no example (`json_schema_extra={"examples": [...]}` on the model).
- `.github/workflows/publish-contract.yml` runs only on pushes to `develop`. Job `generate`
  (no secret) uploads the file; job `publish` (environment `contracts`, secret
  `CONTRACTS_TOKEN`, no project code) force-updates the branch `backend/openapi` of
  `tripmate-contracts` only when the file differs from both `develop` there and the branch, opens
  or updates one pull request into `develop` of `tripmate-contracts`, closes it when the file
  equals `develop` again, and does nothing when its commit is no longer the tip of `develop`. The
  environment `contracts` must allow `develop` only: a GitHub setting the product owner changes.
- `server.not_implemented` is one of `PLATFORM_ERROR_CODES` in `app/platform/errors.py`, so
  the `error-codes` job checks its text; a stub's `501` and the `400` that FastAPI documents
  use `ErrorResponse`, which carries an example.
- `app/contract.py` is the contract's process entry point (like `app/main.py`);
  `app/platform/contract.py` keeps `stub()` and `check_examples()`.

## Flow checks

`.github/workflows/flow.yml` runs the four checks of development-flow.md,
section 2.3, on every pull request to `develop` or `main` (EPIC-11 spec, section 2.12).
The code is the `flowchecks/` package (`failing_first`, `test_lock`,
`mutation`, `risk_gate`), offered to the other code repositories as the
reusable workflow `.github/workflows/flow-checks.yml`.

The checks that judge a pull request are never the pull request's own:
`flow.yml` (on `pull_request`, so it can run the head's tests) runs the
`flowchecks` code of the base commit (the tip of the pull request's base branch, `develop` or `main`), and the risk gate is its own workflow,
`.github/workflows/risk-gate.yml` on `pull_request_target`, a file the pull
request cannot edit. It checks out only the base, fetches the head's objects,
and diffs them; it never runs anything from the head (the header of
`risk-gate-check.yml` explains why that is safe). The four required checks on
`develop` and `main` are exactly `flow / failing-first`, `flow / test-lock`,
`flow / mutation`, and `gate / risk-gate`. `flow / risk-gate` exists but is
always skipped here; never require it. A release pull request (base `main`, head `develop` of this
repository) is not re-judged by `failing-first`, `test-lock`, or `mutation`: each card was judged when it
merged into `develop`, so `flow-checks.yml` detects the event in an early step (`github.base_ref`,
`github.head_ref`) and the job reports success at once, so the required names still report. The risk
gate still judges it.

| Check | Fails when |
|-------|------------|
| `failing-first` | A test that a test commit (trailer `Agent: test`) adds passes at that commit. Each test commit is checked out and run in turn; a commit that only changes tests is not asked to fail. Pytest exit 1 or 2 counts as failing first, and so does exit 4 when its output has `ERROR collecting <the test's own file>` (a test ID whose module fails to import); any other exit, such as a crashing `conftest.py`, is an error of the run and fails the check. A test file of another language (the caller's `test-file-pattern`, default `test_*.py`) that a commit adds is run whole as `test-command <path>` and fails first on any non-zero exit; an error of the run is a command that cannot start, exit 126 or 127, a signal, or output that matches the caller's `no-test-pattern`. The caller's `setup-command` also runs (as `bash -c`, once) in each test commit's own fresh worktree before that commit's tests; a setup that exits non-zero, cannot start, or times out is an error of the run that names the commit (full SHA). This needs a `flowchecks-ref` that holds F16; with an older one the setup runs only once, in the checkout, as before. Runs against PostgreSQL 16 and Redis 7. |
| `test-lock` | A commit without the trailer changes, skips, or deletes a locked test (its function or method, with the module and class context it uses: imports, constants, helpers, `pytestmark`) or a locked support file; the head is compared with the last locked state too, so a merge cannot hide a change. A test commit that touches a path outside `tests/` fails too, and so does any commit without the trailer that adds, changes, or deletes a `conftest.py` at any depth (also one that came from `main`), and so does a merge commit that leaves any `conftest.py` different from its text at the last test commit that touched it (or at the merge base); a needed change goes through the test agent. A new test a code commit adds is not locked. |
| `mutation` | A changed rule file has a surviving, untested, or unchecked mutant (mutmut), or gains a `# pragma: no mutate` or `no cover`, that the pull request description does not list |
| `risk-gate` | A High path changed and the pull request has no `human-approved` label |

- The path list is `.github/risk-paths.toml`: `[[rule]]` tables with a
  `glob`, a `level` (High, Medium, or Low), and a `reason`. The highest level
  of the matching rules applies; a path no rule names is High. The path list,
  `.github/workflows/**`, every `CLAUDE.md`, and `.claude/agents/**` are High
  whatever the file says. Its Medium rules name the rule files of
  architecture.md, section 4, the files mutation testing runs on.
- `human-approved`: only the product owner adds this label to a pull
  request, to approve a High change. Claude Code never adds it. A push to the
  pull request removes it (the gate's job `revoke-approval`, on
  `synchronize` only; `labeled`, `unlabeled`, and `edited` never do), and the
  gate then judges that push as unapproved; the product owner adds the label
  again after reading the new commits. On every event the gate also counts the
  label only when its last `labeled` timeline event is later than the head
  commit's arrival on the pull request
  (`flowchecks.risk_gate.approval_is_fresh`). The arrival is a time GitHub sets,
  never a commit date: the earliest GitHub Actions check suite of the head
  commit for this pull request (created when the push arrives; a suite on
  another branch does not count), or a later `head_ref_force_pushed` time. When
  that cannot be read the label does not count. The gate reads the timeline and
  the check suites with `pull-requests: read` and `checks: read`, and runs
  nothing from the head. The removal at the push stays as the exact signal, and
  a push run is never cancelled by a later `edited`, `labeled`, or `unlabeled`
  run (its own concurrency group).
- Which paths are High: the list of development-flow.md, section 2.1, as
  `.github/risk-paths.toml` maps it, including each module's `schemas.py`,
  `api.py`, and `events.py`, all of `app/platform/`, `app/main.py`,
  `app/worker.py`, `app/scheduler.py`, and `tests/requirement-ids.txt`.
- A surviving mutant is listed in the pull request description under
  `## Surviving mutants`, one line each: `- <mutant name>: <reason>` (the
  name as mutmut prints it, for example `app.money.splits.x_allocate__mutmut_3`).
  A pragma added to a rule file is listed as `- <path>#pragma: <reason>`.
  Editing the description runs the check again.
- The lock covers test functions and the `test*` methods of `Test*` classes
  (`path::TestX::test_y`), and every other file under `tests/` that a test
  commit added or changed (`conftest.py`, helpers, data). Known limits: helper
  methods inside a class, and fixtures or helpers outside `tests/`, are not
  locked; a file only a code commit added under `tests/` is not locked.
- A fix to `flowchecks/` (or to the workflows) is judged by the code of the
  base commit, so a change that repairs a broken check is judged by the broken
  check. When that check blocks the fix, the product owner merges with an admin
  merge after reading the diff.
- Other languages: the workflow inputs `test-file-pattern` (a pattern without `/` matches the file
  name, one with `/` the path from the repository root, `**` spans folders, `[abc]` and `[!abc]`
  are character classes), `no-test-pattern` (a regular expression matched per line against the
  run's output; empty means none), and `node-version` (empty sets up no Node; otherwise
  `actions/setup-node` runs before `setup-command`). The command rejects, with a message and a
  non-zero exit, a file pattern that starts with `/` or `./` or holds braces, and a no-test pattern
  that is not a regular expression; it prints how many files the pattern matched for each test
  commit, so a zero is visible in the log. The step adds `--test-file-pattern` and
  `--no-test-pattern` only when their inputs differ from the defaults, so a caller on the defaults
  runs with any `flowchecks-ref`; a caller that sets either must pin a `flowchecks-ref` that holds
  F15 (move the workflow ref and `flowchecks-ref` together).
- Setup in each test commit (F16): each test commit that adds tests gets its own detached worktree, and
  `flow-checks.yml` itself passes `--setup-command` (only when the input is set and the checked-out
  `flowchecks` code supports it; otherwise a `::notice::` says the setup runs only once, in the
  checkout). A caller that needs the dependencies of each commit (for example `npm ci`, so
  `node_modules` matches that commit's lock) must pin a `flowchecks-ref` that holds F16 and move the
  workflow ref (`uses: ...flow-checks.yml@<sha>`) and `flowchecks-ref` together. With an older workflow
  ref the flag is never passed and no notice is printed. The step that runs the setup once in the
  checkout stays, for two reasons: the backend's `uv run` in the worktrees uses the venv of the
  checkout (`UV_PROJECT_ENVIRONMENT`; `uv sync --locked` in a worktree syncs that venv to the commit's
  lock), and anything a setup writes to `GITHUB_ENV` or `GITHUB_PATH` (for example `install-oasdiff.sh`
  setting `OASDIFF` in `tripmate-contracts`) reaches the Failing first step only from that earlier step;
  the per-worktree runs set nothing for later steps.
- Each test commit's setup runs under the same per-run `--timeout` (default 900 s), and all of them
  count against the job's `timeout-minutes: 30`, so a caller with several slow setups should pass a
  smaller timeout or raise the job limit.
- A run of a non-Python file is in error when it is killed by a signal (a negative return code), or
  exits 126 or 127, or cannot start, or prints the no-test pattern, or times out (the runner's whole
  process group is killed). An exit of 128 or more from a wrapper counts as failing. A file that a test commit moves with
  no change (git: 100% similar) from a path that also matches the pattern counts as changed, not
  added; a move with edits is asked to fail (fails closed).
- Known limits for other languages: a non-Python file is judged as a whole, so a test added to a file
  that already exists is not checked; a file deleted by an earlier commit of the pull request and
  re-added unchanged by a test commit is asked to fail; the caller's `no-test-pattern` must fit its
  runner (it is not guessed); a non-zero exit from a broken test file counts as failing, like a
  failing test; `test-lock` still reads only Python test files, so in another language a test file
  under `tests/` is locked as a whole support file (a code commit cannot add or change one).
- Run one check by hand from the repository root, for example
  `uv run python -m flowchecks.risk_gate --rules .github/risk-paths.toml --repo . --base origin/main --head HEAD`.
- Other repositories call `flow-checks.yml` with their own path list and test
  command, and pin `flowchecks-ref` to a tag or commit of this repository
  (the header of the workflow explains why). They run the risk gate as the
  backend does: `run-risk-gate` is false by default, and a
  `pull_request_target` workflow calls `risk-gate-check.yml` (its caller job
  needs `pull-requests: write` for the label removal).

## Claude Code hooks

`.claude/settings.json` (committed, so every machine has it) runs three hooks from
`.claude/hooks/` (Python 3, standard library only). They keep the rules above from being
broken by accident; they are not a security boundary.

| Hook | When | Blocks (exit 2) | Why |
|------|------|-----------------|-----|
| `bash_guard.py` | Before `Bash` | Adding the label `human-approved` (`gh pr/issue edit --add-label`, `gh pr create --label`, `gh api ... labels`, `gh label`); `git push` to `main` (named, `HEAD:main`, `:main`, `--all`/`--mirror`, or no refspec while on `main`); any force push (`--force`, `-f`, `--force-with-lease`, `+refspec`); bare `git stash`, `git stash pop`, `git stash save`; `--no-verify` and `git commit -n` | Only the product owner approves a High change; `main` changes through pull requests; the stash stack is shared by every session; the hooks and checks are never skipped |
| `file_guard.py` | Before `Edit`, `Write`, `MultiEdit`, `NotebookEdit` | Writing `.env` or `.env.*` (not `.env.example`), `*.pem`, `*.key`, `id_rsa*`; new text that holds a GitHub token, an AWS access key ID, a private key block, a Slack token, or a URL with an inline password | The repository is public. A URL password is allowed when it is empty, starts with `<`, `$`, `{`, `%`, or `*`, or is `password`, `postgres`, `pass`, `changeme`, `example`, or `test` |
| `python_format.py` | After `Edit`, `Write`, `MultiEdit` | Never blocks the edit. Runs `uv run ruff format` and `uv run ruff check --fix` on a `.py` file outside `tests/`, and reports what ruff cannot fix on stderr (exit 2) | Code stays formatted without a manual step. Files under `tests/` are left alone because the test lock compares the test agent's files as text |

- A block message names its rule. Fix the cause; do not look for another spelling of the same
  command.
- To do one of these things on purpose (for example a force push after a rebase the product
  owner asked for), the product owner runs the command themselves. Claude Code never edits
  `.claude/settings.json` or the hooks to get around a block.
- `bash_guard.py` reads the command text, so a command built from a variable or a script
  file is not seen.
- The hooks have unit tests in `tests/unit/hooks/`. `.claude/**` is a High path (no rule in
  `.github/risk-paths.toml` names it), so a change to a hook needs the product owner's
  `human-approved` label.

## Settings

Environment variables only, read once at start-up and checked; the app
never reads a `.env` file. `.env.example` lists every setting with no
value. An error names the setting and never prints its value. Add a new
setting to `app/platform/config.py` and `.env.example` together.

`APP_ENV` is `local` (default) or `production`; any other value stops start-up and names the
setting (EPIC-11 spec, section 2.7). With `production`, `SENTRY_DSN`, `OTEL_EXPORTER_OTLP_ENDPOINT`,
`OTEL_EXPORTER_OTLP_HEADERS`, and `ACCESS_TOKEN_PUBLIC_KEYS` are required: a missing one stops
start-up and names the setting, never its value. Locally and in tests they stay optional (see
"Observability"); a value that is given is checked either way, and a malformed one stops start-up
and names the setting. `render.yaml` sets `APP_ENV=production` and declares the four with
`sync: false`.

`DATABASE_POOL_SIZE` (default 5, at least 1) and `DATABASE_MAX_OVERFLOW` (default 10, at least 0)
size the connection pool of each process; the API, the worker, and the scheduler each have their
own. `render.yaml` sets 3 and 2 (at most 5 each, 15 for the three processes) to stay inside
Supabase's free session pooler (about 15 clients).

`CORS_ORIGINS` (optional) lists the origins a browser may call the API from, separated by `,`
(spaces around entries ignored). An origin is `scheme://host` with an optional `:port`: no path (not
even a trailing `/`), no query, no `*`, lower case only, and no default port (`:80` on `http`, `:443` on `https`: a browser never sends them, so such an entry would match nothing); any scheme, such as the Desktop window's `tauri://localhost`.
A bad entry stops start-up and names the setting. Empty or not set allows no cross-origin call and
adds no CORS header. `create_app` installs Starlette's `CORSMiddleware` (credentials allowed, for the
Web refresh cookie; headers `X-Device-Id`, `Idempotency-Key`, `Authorization`, `Content-Type`,
`If-Match`; `ETag`, `Retry-After`, `Sunset`, and `X-Request-Id` exposed) outside the request ID middleware, so a preflight is answered before the device
ID, access, idempotency, and rate limit layers. Dev sets `http://localhost:3000`, the Desktop window's
origin, and the dev Web address; production sets its Web address only.

## Observability

`app/platform/logging.py` (EPIC-11 spec, section 2.6):

- Every request writes one JSON line on standard output (`event` is `request`): request
  ID, user ID, trip ID, method, path (no query string), status, duration. It never holds an
  email, a name, a token, or a body; add a field only from the platform's own values, never
  from the request's headers or body. Uvicorn's access log is off.
- Traces (FastAPI, SQLAlchemy, Redis; `Observability.instrument_http_client` for an `httpx`
  client) and metrics (`http.server.request.duration`, `tripmate.queue.depth`,
  `tripmate.job.age`, `tripmate.outbox.waiting`) are pushed with the OpenTelemetry OTLP
  exporter when `OTEL_EXPORTER_OTLP_ENDPOINT` is set; there is no metrics route. The worker feeds
  the queue gauges through `Observability.set_queue_state`, and the worker and the scheduler add
  spans (`Observability.span`).
- An unexpected exception goes to Sentry with the `RELEASE_VERSION` release and a `request_id`
  tag, when `SENTRY_DSN` is set. No request data and no local variable is sent. A database error
  goes with its type, SQLSTATE, constraint, table and column names and its stack, never the
  database's message or DETAIL (they quote the rejected value); `scrub_database_errors` does it.
- Each `create_app` call makes its own providers and Sentry client and never sets
  OpenTelemetry's global providers. Sending happens in background threads, so a request does
  not wait for Sentry or the collector; the end of the app's lifespan flushes with a short
  timeout. `create_app` takes `sentry_transport`, `span_exporter`, and `metric_reader` for
  tests.

## Layout and conventions

- `app/platform/` is shared by every module, one file per part
  (access, errors, rate limits, idempotency, outbox, jobs, config, db,
  logging, health, module scanning). It imports no module.
- `app/<module>/` follows the shape of EPIC-11 spec, section 2.1:
  `api.py` (with a `router`), `schemas.py`, `service.py`, rule files,
  `repository.py`, `models.py`, `jobs.py`, `events.py`.
- Modules are found by scanning `app/`: a new module changes no shared
  file. Its `router` is served under `/v1`. Its jobs, event handlers,
  due-work queries, and error codes go through a `register(registry)`
  function in its `__init__.py` (`app/platform/modules.py`); the API,
  the worker, and the scheduler run the same scan.
- A module imports another module's `service.py` only; `lint-imports`
  enforces this and forbids cycles between modules.
- Errors are raised as `AppError` (`app/platform/errors.py`) and
  returned in the format of api-design.md, section 4.1.
- mypy runs in strict mode; Ruff formats and lints (line length 100).
- Tests are named with their requirement or case ID, for example
  `test_F1_4_...`, and live under `tests/<level>/<module>/`.

## How a card is built

Each card runs with four agents in `.claude/agents/`: `test-agent`,
`code-agent`, `test-check-agent`, and `diff-review-agent`
(development-flow.md, section 2.3). The tasks and their test cases are
in `tasks/<epic>.md`; the notes of review round 2 go in
`tasks/<epic>-notes/<card>.md`.

Each agent's model is set in its role file: `code-agent` runs on Sonnet;
`test-agent`, `test-check-agent`, and `diff-review-agent` run on Opus
(development-flow.md, section 2.3). Do not override it when starting an
agent.

- Branch `<type>/<ID>-<short-name>`; every commit message and pull
  request title starts with the ID (development-flow.md, section 2.5).
- The test commit carries the trailer `Agent: test`. No other commit
  changes, skips, or deletes its tests.
- Commit no secret and no `.env`: the repository is public.
