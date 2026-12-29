# Sign-in

DevDeploy uses **FastAPI-owned httpOnly session cookies** (not NextAuth/Auth.js).

| Flow | How it works |
|------|----------------|
| Email + password | `POST /api/v1/auth/register` and `/login` |
| Email magic link | Request token → verify (email delivery stubbed; token returned in mock mode) |
| Phone SMS OTP | Start → verify (`AUTH_MOCK_MODE` uses code `000000` by default) |
| Google / GitHub | `/api/v1/auth/oauth/{provider}/start` → API callback |

- Sessions are stored in Postgres (`sessions` table); cookie name defaults to `devdeploy_session`.
- Users can link multiple providers (`auth_identities`); email/phone are unique when present.
- **`AUTH_MOCK_MODE=true` (default)** makes OAuth and SMS demonstrable without real credentials.
- **`AUTH_MOCK_MODE=false`** uses real OAuth. GitHub login reuses `GITHUB_APP_CLIENT_ID` / `GITHUB_APP_CLIENT_SECRET` when `GITHUB_CLIENT_*` are empty. Unconfigured providers show as disabled in the UI (no silent mock).
- Register this **Callback URL** in each provider console (local):  
  `http://127.0.0.1:8741/api/v1/auth/oauth/<provider>/callback`  
  (`github` or `google`).
- **GitHub App repository install** is intentionally separate from user sign-in — connecting Google/email/etc. does not list repos until the App is installed.

Web pages: `/login`, `/signup`. `/dashboard` requires a session (client checks `GET /api/v1/auth/me`).

## Turn on real Google and GitHub sign-in

1. **Google:** in [Google Cloud Console](https://console.cloud.google.com/apis/credentials), set up the OAuth consent screen, then create an OAuth client ID of type **Web application**. Add this authorized redirect URI:
   `http://127.0.0.1:8741/api/v1/auth/oauth/google/callback`
   While the consent screen is in testing, add each person who will sign in as a test user.
2. **GitHub:** in [Developer settings → OAuth Apps](https://github.com/settings/developers), create an OAuth app. Homepage URL: `http://127.0.0.1:43127`. Authorization callback URL:
   `http://127.0.0.1:8741/api/v1/auth/oauth/github/callback`
3. Put the values in `apps/api/.env`, then restart the API:

   ```
   AUTH_MOCK_MODE=false
   GOOGLE_CLIENT_ID=
   GOOGLE_CLIENT_SECRET=
   GITHUB_CLIENT_ID=
   GITHUB_CLIENT_SECRET=
   ```

`AUTH_MOCK_MODE=false` also ends the demo versions of magic links and phone codes, which have no real delivery yet. Email and password still work. For a public site, register the same callback paths on your `API_PUBLIC_URL`.
