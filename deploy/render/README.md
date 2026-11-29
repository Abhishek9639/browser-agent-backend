# Deploying the backend to Render

One-time setup, done from the Render dashboard (Blueprints are created by
connecting a repo, not by CLI):

1. Push `render.yaml` to `main` (via PR, per the repo's git workflow). It
   builds the root `Dockerfile` directly.
2. In Render: **New > Blueprint**, connect the `browser-agent-backend` GitHub
   repo, branch `main`. Render reads `render.yaml` and proposes the
   `browser-agent-db` Postgres instance and the `browser-agent-backend` web
   service.
3. Before the first deploy, open the web service's **Environment** tab and
   set the variables marked `sync: false` in `render.yaml`:
   - `LLM_PROVIDER` — `anthropic`, `openai`, `gemini`, or `groq`.
   - The matching `*_API_KEY` for that provider. Leave the others blank.

   `APP_ENV=prod` makes `LLM_PROVIDER=mock` a fatal startup error on purpose
   (`app/agent/llm/factory.py`), so the service will not boot without this.
4. Deploy. The entrypoint runs Alembic migrations and generates a JWT
   signing keypair automatically on first boot.
5. Once the Vercel frontend has a URL, come back and update `CORS_ORIGINS`
   on the web service to that URL, then redeploy.

## This is the free tier — know the tradeoffs

Both the web service and the database are on Render's free plan, so none of
this costs anything, but with real limits:

- **The web service spins down after 15 minutes idle** and takes about a
  minute to wake back up on the next request. Fine for a demo, not for
  something that needs to answer instantly at all times.
- **Free Postgres expires 30 days after creation**, then you have about two
  weeks to upgrade before it's deleted. Recreating it (and re-running
  migrations) is the no-cost path if you don't want to pay.
- **512 MB RAM** is tight for headless Chromium under Playwright. The
  default `AGENT_MAX_CONCURRENT_TASKS=3` may OOM on this plan; lower it (try
  1) if you see crashes in the logs. Moving to a paid instance type is the
  fix if that's not enough, but that's a cost tradeoff to make deliberately,
  not a default.
- **No persistent disk.** `/app/keys` and `/app/storage` live in the
  container filesystem. Every redeploy (and every free-tier spin down/up
  cycle does not count, only an actual redeploy) generates a fresh JWT
  signing key, invalidating all sessions, and drops stored screenshots.
  A Render Disk fixes this but requires a paid instance type.
