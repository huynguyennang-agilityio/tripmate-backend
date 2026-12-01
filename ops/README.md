# Operations until the beta

What the product owner does by hand for dev, and later for production (EPIC-11 spec, sections 2.6
and 2.8, ADR-0008). Dev is the environment `render.yaml` describes: one free Render web service
that runs the API, the worker, and the scheduler from the backend image, Render's free Key Value,
and a Supabase free project for PostgreSQL. It follows `develop` (below). Production, created when
the first release is asked for, has the same setup with its own Supabase project. This file holds
no secret; every value below is set on Render, Supabase, or GitHub, never committed.

## How dev and production deploy (F18)

- A merge to `develop` that passes CI runs the job `deploy-dev` of `ci.yml`: it publishes
  `ghcr.io/huynguyennang-agilityio/tripmate-backend:<commit SHA>`, calls dev's Render deploy hook
  with that image, and waits up to ten minutes for `GET /v1/health` to answer `200` with the SHA
  as its `version`. When it does not, the job fails and GitHub tells you.
- A release is a pull request named `Release v<major>.<minor>.<patch>` from `develop` to `main`,
  merged with a **merge commit** (not squash or rebase, which make `develop` and `main` drift
  apart). When you merge it, `release.yml` (it runs on the push to `main`) finds that pull request,
  tags the merge commit, publishes the image with the version and the SHA as tags, and runs
  `deploy-production`. While `RENDER_DEPLOY_HOOK_PROD` is empty, that job says in its summary that
  production does not exist yet, and passes. The release pull request's flow checks
  (`flow / failing-first`, `test-lock`, `mutation`) pass at once without re-judging its cards,
  which were judged when they merged into `develop`; the risk gate still judges it.
- After a release, `main` holds the merge commit that `develop` lacks, and "up to date" is required
  on `main`, so the next release pull request would be behind. Right after each release, open a
  pull request from `main` into `develop` ("Merge main into develop"), and merge it with a merge
  commit. It changes nothing in the code (only the merge commit), and it goes through the usual
  checks.
- The deploy hooks are secrets of GitHub **environments**, not of the repository, so a branch that
  adds a workflow in its own pull request cannot read them. `deploy-dev` has `environment: dev`
  (deployment branches: `develop` only; secret `RENDER_DEPLOY_HOOK_DEV`) and `deploy-production`
  has `environment: production` (deployment branch: `main` only; secret `RENDER_DEPLOY_HOOK_PROD`,
  set when production exists). Each secret is the hook's address from the Render service's
  Settings, Deploy Hook; never write it in a file or in chat, and delete any repository secret of
  the same name. The variables `DEV_HEALTH_URL` (optional: the default is dev's address) and
  `PROD_HEALTH_URL` (the production health check; unset skips the wait) are not secret and live in
  the repository's Settings, Secrets and variables, Actions.
- Two merges to `develop` close together: deploys never overlap, and a run whose commit is no
  longer the tip of `develop` deploys nothing (it says so in a notice); the run of the tip deploys.
- **Never redeploy dev from Render with "Manual Deploy > Deploy latest reference", "Save and
  deploy" or "Save, rebuild, and deploy".** The deploy hook deploys the image it is given, but the
  service's own image setting (Settings, Image) stays at the tag `render.yaml` started it with
  (`v0.1.1`). Any deploy started on Render deploys that tag, so dev silently goes back to an old
  release, and `/v1/health` answers `v0.1.1` instead of the SHA of `develop`. To change a setting
  on dev, use **Save only**, then re-run the job `deploy-dev` of the last CI run on `develop`
  (Actions, CI, that run, `deploy-dev`, Re-run job): it deploys the tip of `develop` again with the
  new setting. "Deploy an existing image tag" with the tag you mean is still safe (sections below).
- `CORS_ORIGINS` on Render lists the origins a browser may call the API from, separated by commas,
  with no path and no `*`: for dev `http://localhost:3000`, the Desktop window's origin
  (`tauri://localhost` on macOS), and the dev Web address; for production its Web address only.
  A bad entry stops the service at start-up and the log names `CORS_ORIGINS`.
- GitHub settings only you can change, in this order, **before** creating `develop`:
  1. In `tripmate-backend`, create the environments `dev` (deployment branches: `develop` only;
     secret `RENDER_DEPLOY_HOOK_DEV`) and `production` (deployment branches: `main` only; no
     secret until production exists).
  2. In `tripmate-contracts`, create `develop` from `main`.
  3. In `tripmate-backend`, switch the environment `contracts` to allow `develop` only (contract
     publishing runs on pushes to `develop`).
  4. Create `develop` from `main` in the code repositories, set it as the default branch, and
     require the checks of the spec's section 2.9 on `develop` and `main`, with branches kept up
     to date.

## Import the alerts into Grafana Cloud (F11-3)

The four alerts of spec 2.6 are in `ops/grafana/alerts.yaml`: P95 latency over 500 ms, error rate
over 5 percent, the oldest waiting job older than 5 minutes, and the outbox not draining for 10
minutes. Each fires at the end of its window (error rate, job age, and outbox have no extra wait).

1. Make sure the backend pushes metrics: `OTEL_EXPORTER_OTLP_ENDPOINT` and
   `OTEL_EXPORTER_OTLP_HEADERS` are set on Render (`APP_ENV=production` requires both).
2. In Grafana Cloud, open Explore on the Prometheus data source and check that
   `http_server_request_duration_seconds_count`, `tripmate_job_age_seconds`, and
   `tripmate_outbox_waiting` exist. If a name differs, edit `expr` in the file.
3. Import the rules, either way:
   - the alerting API: `POST /api/v1/provisioning/alert-rules` once per rule (a service account
     token with the alerting provisioning role), or
   - Alerting > Alert rules > New alert rule > Import (the file's format is Grafana's file
     provisioning format).
4. The data source UID in the file is `grafanacloud-prom`; change it if your stack's differs.
5. Add a contact point and a notification policy that tells you; the file sets none.
6. Check: Alerting > Alert rules shows the four rules in the folder `TripMate`.

## Set DATABASE_URL on Render to the Supabase session pooler (F11-2 to F11-6 need it)

1. In Supabase (project in Singapore), Connect > Session pooler: copy the connection string (host
   `...pooler.supabase.com`, port **5432**, user `postgres.<project ref>`). Do not use the
   direct connection (IPv6 only) or the transaction pooler (port 6543).
2. Change its scheme to `postgresql+asyncpg://`, keep the password in it, and add `?ssl=require`
   at the end. `ssl=require` is asyncpg's spelling through SQLAlchemy. libpq's `sslmode=require`
   is not: SQLAlchemy hands it to asyncpg as it is and asyncpg rejects it. The app's settings
   check (`app/platform/config.py`) rewrites `sslmode` to `ssl` for you, but write `ssl` so the
   address means the same everywhere. Without it asyncpg's default is `prefer`, which falls back
   to plaintext when TLS fails, and the address carries the password and the data.
   (`pg_dump`, below, is libpq: there the address takes `?sslmode=require`.)
3. On Render, service `tripmate-backend`, Environment: set `DATABASE_URL` to it. The blueprint
   declares it with `sync: false`, so Render asks for it when the blueprint is created and never
   stores it in the repository.
4. `render.yaml` sets `APP_ENV=production`, so the app refuses to start unless these four are also
   set (each is declared with `sync: false`): `ACCESS_TOKEN_PUBLIC_KEYS`, `SENTRY_DSN`,
   `OTEL_EXPORTER_OTLP_ENDPOINT`, and `OTEL_EXPORTER_OTLP_HEADERS`. A missing one stops
   start-up, and the deploy's log names it (never its value). The Render service stays on the
   previous instance until the new one is healthy.
5. Connections: the API, the worker, and the scheduler each have their own pool, and the free
   session pooler allows about 15 clients. `render.yaml` sets `DATABASE_POOL_SIZE=3` and
   `DATABASE_MAX_OVERFLOW=2` (at most 5 per process, 15 in all). During a deploy the old and the
   new instance are connected at once: if `max clients reached` or `MaxClientsInSessionMode`
   shows in the logs, lower the two settings on Render (for example 2 and 1). In the Supabase
   dashboard (Database > Connection pooling) check the pool size of the project.

## Deploy by hand an image (F11-2, F11-3, F11-6)

Normally nobody does this: dev deploys itself and a release pull request deploys production (above).
This is the way to publish and run a tag yourself.

1. Tag the commit on `main` with a tag `v<major>.<minor>.<patch>` (for example `v0.1.0`) and push
   the tag (any other tag does not trigger the workflow). The workflow `Release image` publishes `ghcr.io/huynguyennang-agilityio/tripmate-backend`
   with the tags `v0.1.0` and the commit's SHA. Check the package page lists both (F11-2).
   The first time, make the package public (Package settings > Change visibility), as EPIC-11
   spec section 2.8 decides; Render then pulls it with no registry credentials.
2. Deploy it on Render: Manual Deploy > Deploy an existing image tag (changing the tag in
   `render.yaml` only matters to a Blueprint that is created fresh).
3. The start command (`python -m app.all_in_one --migrate`) runs `alembic upgrade head` and then the three processes. Check
   `GET https://<service>.onrender.com/v1/health` returns `200` and the release tag in `version`
   (F11-3).
4. F11-6: call an endpoint that enqueues a job and check the job ran in the logs, and check the
   scheduler's tick in the logs (one line a minute at most).

## A deploy whose migration fails (F11-4)

The migration runs before the processes. When it fails the container exits, the new instance never
passes `/v1/health`, and Render keeps serving the previous instance. To check: deploy a tag whose
migration fails against a copy of the database, and see in Render that the deploy is marked failed
while the previous version still answers `/v1/health`. Take a `pg_dump` before a migration that
changes data (below).

## Roll back (F11-5)

Dev: merge a revert to `develop`, and the pipeline deploys it. Production: ship the revert in a
release. To go back at once, redeploy the previous image on Render (Manual Deploy > Deploy an
existing image tag). The image carries its own release version, so `/v1/health` then
returns the previous tag. A migration is not undone; roll back only to an image that works with
the current schema, or restore a dump.

## Weekly pg_dump

The Supabase free plan keeps no backup. At least once a week, and before a migration that changes
data, run from your machine (the session pooler string, with `postgresql://`, not `+asyncpg`):

```text
pg_dump "$SUPABASE_SESSION_POOLER_URL" --format=custom --file tripmate-$(date +%F).dump
```

Keep the file outside Supabase (for example your own disk or a private cloud drive), never in the
repository. Restore into an empty database with `pg_restore --dbname "$TARGET_URL" --no-owner
tripmate-<date>.dump`.

## A paused Supabase project

Supabase pauses a free project after about a week with no activity, and the health check
answers `503` until it is back. In the Supabase dashboard open the project and press Restore
project; the data is kept. When it is back, the service recovers by itself (the connections
reconnect); if it does not, restart the service on Render.

## Things to know

- The free web service sleeps when idle, and the worker and scheduler sleep with it; the first
  request after a pause is slow and a job waits until the instance wakes.
- Free Key Value loses its data when Render restarts it; nothing is lost for good, since the
  outbox and due work live in PostgreSQL.
