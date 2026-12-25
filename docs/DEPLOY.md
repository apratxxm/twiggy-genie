# Put Twiggy online

Two free accounts: Neon (the database) and Vercel (the app). About 15 minutes.
These steps have not been tried on a real deploy yet.

## Before you start

- Write `twiggy/rules.py`, `twiggy/confirm.py` and `twiggy/ask_or_act.py`. Until then, test tokens fail, nothing can be ordered and the chat can't answer.
- Get a free model key for the chat: [Gemini](https://aistudio.google.com/apikey), and [Groq](https://console.groq.com/keys) as the backup.
- Push the repo to your GitHub.

## 1. Neon

1. Sign up at https://neon.com. The free plan asks for no card ([pricing](https://neon.com/pricing)).
2. Create a project. Pick the region **AWS Asia Pacific (Singapore)**. Neon has none in India ([regions](https://neon.com/docs/introduction/regions)).
3. Press **Connect**. Turn **Connection pooling** on. Copy the string. Its host has `-pooler` in it ([pooling](https://neon.com/docs/connect/connection-pooling)).

That string is a password. Don't commit it or paste it in a chat.

## 2. Fill the database, once, from your laptop

In PowerShell, inside the repo:

```powershell
py -3.12 -m venv .venv
.venv\Scripts\pip install -r requirements.txt
$env:DATABASE_URL = Read-Host "Neon string"
.venv\Scripts\python -m twiggy.seed
Remove-Item Env:DATABASE_URL
```

`Read-Host` asks for the string, so it stays out of your PowerShell history.
It should print `120 restaurants, 3000 dishes`. Running it again is safe.
It creates missing tables but does not change existing ones.
Run it before deploying a version that adds tables, such as the two for group orders.

## 3. Vercel

1. Sign up at https://vercel.com with GitHub. Pick the free **Hobby** plan ([Hobby](https://vercel.com/docs/plans/hobby)).
2. Go to https://vercel.com/new and import the repo. Leave the root directory and the build settings as they are. `vercel.json` sets them.
3. Add these environment variables. Tick **Production** only, so test deployments can't write to the database or use up the keys.

   | Name | Value |
   |---|---|
   | `DATABASE_URL` | the Neon string |
   | `LLM_1_BASE_URL` | `https://generativelanguage.googleapis.com/v1beta/openai` |
   | `LLM_1_API_KEY` | the Gemini key |
   | `LLM_1_MODEL` | the Gemini model's name |
   | `LLM_2_BASE_URL` | `https://api.groq.com/openai/v1` |
   | `LLM_2_API_KEY` | the Groq key |
   | `LLM_2_MODEL` | the Groq model's name |

4. Press **Deploy**.
5. Open **Settings**, then **Environment Variables**. Check that **Enable access to System Environment Variables** is on ([system variables](https://vercel.com/docs/environment-variables/system-environment-variables)). If you had to turn it on, redeploy.

Leave `PUBLIC_URL`, `ALLOWED_HOSTS` and `TRUST_PROXY` unset. The app gets its host name from Vercel.
If you add your own domain, set `PUBLIC_URL` to it, such as `https://twiggy.example.com`, and `ALLOWED_HOSTS` to the old name, such as `your-app.vercel.app`. Then redeploy. Without the second one, `/mcp` on the old address answers 421.

## 4. Check it

Use the production address from the project page, like `https://your-app.vercel.app`.
The longer per-deployment addresses may ask for a Vercel login ([generated addresses](https://vercel.com/docs/deployments/generated-urls)).

```powershell
.venv\Scripts\python scripts\smoke.py https://your-app.vercel.app
```

Every line should say `PASS`. Each run makes a test user and places one test order.
The first request after a quiet spell is slower, because the free database sleeps.

The MCP address to give a client is `https://your-app.vercel.app/mcp`.

## If something fails

| What you see | Likely cause |
|---|---|
| `health` fails with 503 | `DATABASE_URL` is missing or wrong, or step 2 was skipped. |
| `eval token` fails with 500 | `twiggy/rules.py` is still empty. |
| `preview` fails | `twiggy/confirm.py` is still empty. |
| `/mcp` answers 421 | The host name is not allowed. Check step 3.5. With your own domain, check `ALLOWED_HOSTS`. |
| The chat says the model is unavailable | A key, model name or address in `LLM_1_*` is wrong, or the free quota is used up. |
| The build fails at `npm` | Read the build log. See "Not checked yet". |

Logs: Vercel project page, then **Logs**.

## What `vercel.json` does

- Runs the FastAPI app named in `pyproject.toml` ([FastAPI on Vercel](https://vercel.com/docs/frameworks/backend/fastapi)).
- Builds `web/` with npm when `web/package.json` exists ([build command](https://vercel.com/docs/project-configuration/vercel-json)).
- Runs in Singapore (`sin1`), next to the database ([regions](https://vercel.com/docs/regions), [setting one](https://vercel.com/docs/functions/configuring-functions/region)).
- Allows 300 seconds per request, the Hobby maximum ([duration](https://vercel.com/docs/functions/configuring-functions/duration)).
- Leaves tests, docs and web sources out of the upload ([Python runtime](https://vercel.com/docs/functions/runtimes/python)).

Python packages come from `pyproject.toml`, at the exact versions in `uv.lock`. Keep its list the same as `requirements.txt`; a test checks this. After changing it, run `uv lock`.
The app uses Python 3.12 ([versions](https://vercel.com/docs/functions/runtimes/python/python-version)).

## Google Cloud Run instead

**Not tried on a real deploy, and the image has not been built yet.**

The `Dockerfile` builds the web app and runs the server on `$PORT`. This route needs a Google Cloud billing account, which asks for a card. The card-free [Starter Tier](https://docs.cloud.google.com/docs/starter-tier) only takes [prebuilt uploads](https://antigravity.google/docs/apps/), not containers.

Do steps 1 and 2 above (Neon and the seed), then, with the [gcloud CLI](https://docs.cloud.google.com/sdk/docs/install):

```bash
gcloud run deploy twiggy --source . --region asia-southeast1 --allow-unauthenticated --max-instances 1
```

Then, in the Cloud Run console, edit the service and set these variables:

| Name | Value |
|---|---|
| `DATABASE_URL`, `LLM_1_*`, `LLM_2_*` | as in step 3 |
| `PUBLIC_URL` | the service's address, such as `https://twiggy-123456789.asia-southeast1.run.app` |
| `ALLOWED_HOSTS` | the host of its other `run.app` address, if the console shows one ([two address forms](https://docs.cloud.google.com/run/docs/triggering/https-request)). No `https://`. |
| `TRUST_PROXY` | **leave it unset** |

Without `PUBLIC_URL`, outside MCP clients get 421 from `/mcp`.

`TRUST_PROXY` makes the app read the first address in `X-Forwarded-For`. Google's [load balancer](https://docs.cloud.google.com/load-balancing/docs/https#x-forwarded-for_header) keeps whatever the caller put there and adds to the end, and the Cloud Run pages don't say what Cloud Run does. So a caller could probably fake an address and skip the rate limits. Unset, the app should see only the address of Google's front end, so visitors would share the per-address limits: 60 sign-ups and 100 failed logins in 15 minutes, 60 test tokens a minute, and 30 dishes a minute added through group links.

Cloud Run [streams responses](https://docs.cloud.google.com/run/docs/triggering/https-request) and allows 300 seconds per request [by default](https://docs.cloud.google.com/run/docs/configuring/request-timeout).

## Not checked yet

- That Vercel's first build makes the web app. Its docs say a FastAPI project's `buildCommand` is run and that the [build image](https://vercel.com/docs/builds/build-image) has Node, but they don't mention `npm`, or whether files made during the build are packed with the function. `includeFiles` in `vercel.json` asks for them. If `/` shows no page after the first deploy, look here.
- That Vercel signup asks for no card on the Hobby plan.
