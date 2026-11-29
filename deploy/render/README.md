# Deploying the backend to Render

One-time setup, done from the Render dashboard (Blueprints are created by
connecting a repo, not by CLI):

1. Push `render.yaml` and `deploy/render/Dockerfile` to `main` (via PR, per
   the repo's git workflow).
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

## Known limitations of this first pass

- **No persistent disk.** `/app/keys` and `/app/storage` live in the
  container filesystem. Every redeploy generates a fresh JWT signing key
  (invalidating all sessions) and drops stored screenshots. Add a Render
  Disk mounted at those paths if that matters before real users show up —
  Disks require a paid instance type.
- **Free Postgres expires after 30 days** of its trial unless upgraded to a
  paid plan.
- **Memory.** Headless Chromium under Playwright is not light. The
  `starter` instance type (512 MB) may be tight with the default
  `AGENT_MAX_CONCURRENT_TASKS=3`; lower that env var or move to a bigger
  instance type if you see OOM kills in the logs.
