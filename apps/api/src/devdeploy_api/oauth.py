"""Real OAuth authorize + token exchange for user sign-in providers.

User login OAuth is separate from the GitHub App installation used for repo access.
GitHub login reuses the GitHub App's OAuth client credentials when
GITHUB_CLIENT_ID / GITHUB_CLIENT_SECRET are unset.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import HTTPException

from devdeploy_api.auth_service import OAUTH_PROVIDERS
from devdeploy_api.config import Settings

ProviderStatus = dict[str, Any]


def oauth_callback_url(
    settings: Settings,
    provider: str,
    *,
    api_base: str | None = None,
) -> str:
    base = (api_base or settings.api_public_url).rstrip("/")
    return f"{base}{settings.api_prefix}/auth/oauth/{provider}/callback"


def github_oauth_client_id(settings: Settings) -> str:
    return (settings.github_client_id or settings.github_app_client_id or "").strip()


def github_oauth_client_secret(settings: Settings) -> str:
    return (
        settings.github_client_secret or settings.github_app_client_secret or ""
    ).strip()


def provider_credentials(settings: Settings, provider: str) -> tuple[str, str]:
    if provider == "github":
        return github_oauth_client_id(settings), github_oauth_client_secret(settings)
    if provider == "google":
        return settings.google_client_id.strip(), settings.google_client_secret.strip()
    return "", ""


def provider_configured(settings: Settings, provider: str) -> bool:
    client_id, client_secret = provider_credentials(settings, provider)
    return bool(client_id and client_secret)


def providers_status(settings: Settings) -> list[ProviderStatus]:
    from devdeploy_api.public_url import oauth_callback_urls

    rows: list[ProviderStatus] = []
    for provider in OAUTH_PROVIDERS:
        configured = provider_configured(settings, provider)
        primary = oauth_callback_url(settings, provider)
        extras = (
            oauth_callback_urls(settings)
            if provider == "github"
            else [primary]
        )
        rows.append(
            {
                "id": provider,
                "configured": configured,
                "enabled": settings.auth_mock_mode or configured,
                "callback_url": primary,
                "callback_urls": extras,
            }
        )
    return rows


def build_authorize_url(
    settings: Settings,
    provider: str,
    state: str,
    *,
    api_base: str | None = None,
) -> str:
    client_id, _ = provider_credentials(settings, provider)
    if not client_id:
        raise HTTPException(status_code=400, detail=f"{provider} OAuth is not configured")

    redirect_uri = oauth_callback_url(settings, provider, api_base=api_base)

    if provider == "github":
        qs = urlencode(
            {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "state": state,
                "scope": "read:user user:email",
                "allow_signup": "true",
            }
        )
        return f"https://github.com/login/oauth/authorize?{qs}"

    if provider == "google":
        qs = urlencode(
            {
                "client_id": client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": "openid email profile",
                "state": state,
                "access_type": "online",
                "prompt": "select_account",
            }
        )
        return f"https://accounts.google.com/o/oauth2/v2/auth?{qs}"

    raise HTTPException(status_code=400, detail="Unsupported OAuth provider")


def _raise_oauth_http(provider: str, response: httpx.Response) -> None:
    detail = f"{provider} OAuth token exchange failed ({response.status_code})"
    try:
        payload = response.json()
        if isinstance(payload, dict):
            err = payload.get("error_description") or payload.get("error") or payload.get("message")
            if err:
                detail = f"{detail}: {err}"
    except Exception:
        pass
    raise HTTPException(status_code=400, detail=detail)


def exchange_code_for_profile(
    settings: Settings,
    provider: str,
    code: str,
    *,
    api_base: str | None = None,
) -> dict[str, str | None]:
    """Exchange authorization code for a normalized profile dict."""
    client_id, client_secret = provider_credentials(settings, provider)
    if not client_id or not client_secret:
        raise HTTPException(status_code=400, detail=f"{provider} OAuth is not configured")

    redirect_uri = oauth_callback_url(settings, provider, api_base=api_base)

    with httpx.Client(timeout=20.0) as client:
        if provider == "github":
            token_res = client.post(
                "https://github.com/login/oauth/access_token",
                headers={"Accept": "application/json"},
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": code,
                    "redirect_uri": redirect_uri,
                },
            )
            if token_res.status_code >= 400:
                _raise_oauth_http(provider, token_res)
            token_payload = token_res.json()
            access_token = token_payload.get("access_token")
            if not access_token:
                raise HTTPException(
                    status_code=400,
                    detail=token_payload.get("error_description")
                    or token_payload.get("error")
                    or "GitHub did not return an access token",
                )
            user_res = client.get(
                "https://api.github.com/user",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Accept": "application/vnd.github+json",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
            if user_res.status_code >= 400:
                _raise_oauth_http(provider, user_res)
            user = user_res.json()
            email = user.get("email")
            if not email:
                emails_res = client.get(
                    "https://api.github.com/user/emails",
                    headers={
                        "Authorization": f"Bearer {access_token}",
                        "Accept": "application/vnd.github+json",
                        "X-GitHub-Api-Version": "2022-11-28",
                    },
                )
                if emails_res.status_code < 400:
                    emails = emails_res.json()
                    if isinstance(emails, list):
                        # Accounts are linked by email, so only trust verified ones.
                        verified = [
                            e
                            for e in emails
                            if isinstance(e, dict) and e.get("verified") and e.get("email")
                        ]
                        verified.sort(key=lambda e: not e.get("primary"))
                        email = verified[0]["email"] if verified else None
            subject = str(user.get("id") or "")
            if not subject:
                raise HTTPException(status_code=400, detail="GitHub profile missing id")
            return {
                "subject": subject,
                "email": email,
                "display_name": user.get("name") or user.get("login"),
                "avatar_url": user.get("avatar_url"),
            }

        if provider == "google":
            token_res = client.post(
                "https://oauth2.googleapis.com/token",
                data={
                    "code": code,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "redirect_uri": redirect_uri,
                    "grant_type": "authorization_code",
                },
            )
            if token_res.status_code >= 400:
                _raise_oauth_http(provider, token_res)
            access_token = token_res.json().get("access_token")
            if not access_token:
                raise HTTPException(status_code=400, detail="Google did not return an access token")
            info_res = client.get(
                "https://www.googleapis.com/oauth2/v3/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if info_res.status_code >= 400:
                _raise_oauth_http(provider, info_res)
            info = info_res.json()
            subject = str(info.get("sub") or "")
            if not subject:
                raise HTTPException(status_code=400, detail="Google profile missing sub")
            return {
                "subject": subject,
                # Accounts are linked by email, so only trust verified ones.
                "email": info.get("email") if info.get("email_verified") is True else None,
                "display_name": info.get("name"),
                "avatar_url": info.get("picture"),
            }

    raise HTTPException(status_code=400, detail="Unsupported OAuth provider")
