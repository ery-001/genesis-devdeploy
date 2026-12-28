# GitHub App setup

Repo access uses a **GitHub App installation**, not a user PAT.

## Local mock (default)

With `GITHUB_MOCK_MODE=true` (or missing App credentials):

1. Open a project → **Connect mock GitHub App**
2. Pick a mock repo → **Attach**
3. Set deploy branch → **Deploy** (creates a `queued` deployment job)
4. Optional webhook test:

```bash
BODY='{"ref":"refs/heads/main","repository":{"full_name":"mock-org/sample-fastapi-app"},"after":"abc123","head_commit":{"id":"abc123"}}'
SIG="sha256=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "devdeploy-local-webhook-secret" | awk '{print $2}')"
curl -sS -X POST http://127.0.0.1:8741/api/v1/webhooks/github \
  -H "Content-Type: application/json" \
  -H "X-Hub-Signature-256: $SIG" \
  -H "X-GitHub-Delivery: $(uuidgen)" \
  -H "X-GitHub-Event: push" \
  -d "$BODY"
```

## Real GitHub App setup

1. Create a GitHub App (Settings → Developer settings → GitHub Apps).
2. Permissions: **Contents** read, **Metadata** read, **Webhooks** receive; subscribe to **push** (and `installation` if desired).
3. Webhook URL: `https://<your-api-host>/api/v1/webhooks/github`
4. Webhook secret → `GITHUB_APP_WEBHOOK_SECRET`
5. Generate a private key; set `GITHUB_APP_ID`, `GITHUB_APP_CLIENT_ID`, `GITHUB_APP_CLIENT_SECRET`, and either `GITHUB_APP_PRIVATE_KEY` (PEM) or `GITHUB_APP_PRIVATE_KEY_PATH`
6. Set `GITHUB_APP_SLUG` to the app slug; set `GITHUB_MOCK_MODE=false`
7. Install the App on orgs/repos you trust, then attach repos from the project UI

With App credentials and `GITHUB_MOCK_MODE=false`, call `POST /api/v1/github/installations/sync` then list repos via installation tokens (App JWT). Mock mode still covers the full attach → queue path locally without an App.
