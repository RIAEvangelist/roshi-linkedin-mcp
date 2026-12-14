"""Optional Official LinkedIn REST / OAuth2 API Client with DPAPI/PBKDF2 local secret encryption.

Secrets live strictly outside source repositories at `<TWiN/Roshi-MCP>/linkedin/state/tokens/<account_id>.enc.json`.
Never displays, logs, or returns raw OAuth access tokens or client secrets.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any

import httpx

from .config import (
    LINKEDIN_API_BASE_URL,
    LINKEDIN_API_VERSION,
    ensure_private_dir,
    get_default_config_dir,
    mask_secret,
)
from .crypto import read_encrypted_json, write_encrypted_json
from .policy import LinkedInPolicy, load_policy
from .vault import LinkedInVault


def _safe_id(account_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]", "_", str(account_id or "default").strip())[:80] or "default"


def _token_file(account_id: str, config_dir: Path | None = None) -> Path:
    base = ensure_private_dir(Path(config_dir or get_default_config_dir()) / "tokens")
    return base / f"{_safe_id(account_id)}.enc.json"


def store_api_credentials(
    *,
    account_id: str,
    access_token: str,
    member_urn: str = "",
    organization_urn: str = "",
    display_name: str = "",
    handle: str = "",
    config_dir: Path | None = None,
    vault: LinkedInVault | None = None,
) -> dict[str, Any]:
    """Encrypt and save official LinkedIn OAuth2 access token locally."""
    if not str(access_token or "").strip():
        raise ValueError("access_token is required.")
    aid = str(account_id or "").strip() or "linkedin:api_default"
    payload = {
        "account_id": aid,
        "access_token": str(access_token).strip(),
        "member_urn": str(member_urn or "").strip(),
        "organization_urn": str(organization_urn or "").strip(),
        "saved_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }
    path = _token_file(aid, config_dir=config_dir)
    write_encrypted_json(path, payload, config_dir=config_dir)
    v = vault or LinkedInVault(config_dir=config_dir)
    account = v.upsert_account(
        account_id=aid,
        handle=handle or aid,
        display_name=display_name or f"LinkedIn API ({aid})",
        connection_mode="linkedin_api",
        member_urn=member_urn,
        organization_urn=organization_urn,
        status="configured",
        metadata={"token_preview": mask_secret(access_token)},
    )
    return {
        "status": "stored",
        "account": account,
        "token_preview": mask_secret(access_token),
        "encrypted_file": str(path),
    }


def load_api_credentials(account_id: str, *, config_dir: Path | None = None) -> dict[str, Any]:
    path = _token_file(account_id, config_dir=config_dir)
    if not path.is_file():
        raise FileNotFoundError(f"No encrypted LinkedIn API credentials stored for account_id={account_id!r}.")
    return read_encrypted_json(path, config_dir=config_dir)


class LinkedInRestClient:
    """Official LinkedIn REST & OIDC API client (`api.linkedin.com`)."""

    def __init__(
        self,
        *,
        vault: LinkedInVault | None = None,
        config_dir: Path | None = None,
        policy: LinkedInPolicy | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.config_dir = config_dir
        self.vault = vault or LinkedInVault(config_dir=config_dir)
        self._policy_override = policy
        self._transport = transport

    def _policy(self) -> LinkedInPolicy:
        return self._policy_override if self._policy_override is not None else load_policy(self.config_dir)

    def _headers(self, token: str) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Linkedin-Version": LINKEDIN_API_VERSION,
            "X-Restli-Protocol-Version": "2.0.0",
            "Content-Type": "application/json",
        }

    def _client(self) -> httpx.Client:
        kwargs: dict[str, Any] = {"timeout": 20.0}
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.Client(**kwargs)

    def verify_account(self, account_id: str) -> dict[str, Any]:
        """Verify a stored LinkedIn OAuth2 access token via `/v2/userinfo`."""
        creds = load_api_credentials(account_id, config_dir=self.config_dir)
        token = creds["access_token"]
        with self._client() as cli:
            resp = cli.get(f"{LINKEDIN_API_BASE_URL}/v2/userinfo", headers=self._headers(token))
            resp.raise_for_status()
            info = resp.json()

        sub = str(info.get("sub") or "")
        member_urn = creds.get("member_urn") or (f"urn:li:person:{sub}" if sub else "")
        full_name = str(info.get("name") or f"{info.get('given_name', '')} {info.get('family_name', '')}").strip()
        account = self.vault.upsert_account(
            account_id=account_id,
            display_name=full_name or account_id,
            connection_mode="linkedin_api",
            member_urn=member_urn,
            organization_urn=str(creds.get("organization_urn") or ""),
            status="verified",
            metadata={"locale": info.get("locale"), "token_preview": mask_secret(token)},
        )
        return {
            "status": "verified",
            "account": account,
            "member_urn": member_urn,
            "name": full_name,
        }

    def publish_post(
        self,
        *,
        account_id: str,
        body: str,
        visibility: str = "PUBLIC",
        author_urn: str = "",
        dry_run: bool = True,
        confirm: bool = False,
    ) -> dict[str, Any]:
        """Publish a post via LinkedIn `/rest/posts`. ALWAYS defaults to dry_run=True preview."""
        pol = self._policy()
        pol.assert_mutation_allowed(
            "publish_linkedin_post_api",
            surface="posts",
            dry_run=dry_run,
            confirm=confirm,
            account_id=account_id,
        )
        creds = load_api_credentials(account_id, config_dir=self.config_dir)
        eff_author = author_urn.strip() or creds.get("organization_urn") or creds.get("member_urn") or ""
        payload = {
            "author": eff_author,
            "commentary": body,
            "visibility": visibility.upper() if visibility else "PUBLIC",
            "distribution": {
                "feedDistribution": "MAIN_FEED",
                "targetEntities": [],
                "thirdPartyDistributionChannels": [],
            },
            "lifecycleState": "PUBLISHED",
            "isReshareDisabledByAuthor": False,
        }
        if dry_run:
            draft = self.vault.save_draft(
                surface="posts",
                kind="post_api",
                target_id=eff_author or account_id,
                target_label=eff_author or account_id,
                body=body,
                visibility=payload["visibility"],
                status="previewed",
            )
            self.vault.record_audit(
                action="publish_linkedin_post_api",
                surface="posts",
                account_id=account_id,
                dry_run=True,
                status="preview",
                summary=f"Staged LinkedIn REST API post preview for {eff_author or account_id}",
            )
            return {
                "status": "dry_run_preview",
                "requires_confirmation": True,
                "draft_id": draft["draft_id"],
                "preview": payload,
                "instruction": "Confirm exact author URN, visibility, and commentary, then re-call with dry_run=False, confirm=True.",
            }

        if not eff_author:
            raise ValueError("author_urn (urn:li:person:... or urn:li:organization:...) is required to publish via API.")

        with self._client() as cli:
            resp = cli.post(
                f"{LINKEDIN_API_BASE_URL}/rest/posts",
                headers=self._headers(creds["access_token"]),
                json=payload,
            )
            resp.raise_for_status()
            restli_id = resp.headers.get("x-restli-id") or ""

        post = self.vault.upsert_post(
            account_id=account_id,
            surface="posts",
            post_urn=restli_id,
            author_name=eff_author,
            body=body,
            permalink=f"https://www.linkedin.com/feed/update/{restli_id}/" if restli_id else "",
            source="linkedin_api",
        )
        self.vault.record_audit(
            action="publish_linkedin_post_api",
            surface="posts",
            account_id=account_id,
            dry_run=False,
            status="published",
            summary=f"Published LinkedIn API post {restli_id}",
        )
        return {
            "status": "published",
            "connection_mode": "linkedin_api",
            "post_urn": restli_id,
            "post_id": post["post_id"],
        }
