"""Roshi's LinkedIn MCP — FastMCP Server (stdio & Streamable HTTP).

100% local-first LinkedIn MCP powered by TWiN's Bridge MV3, covering Profile, Feed & Posts,
Messaging, Connections/Network, Company Pages, Jobs, Notifications, Creator Analytics,
DPAPI-encrypted Official REST API, Offline LinkedIn Data Export importer, and Studio Dashboard.
"""

from __future__ import annotations

import json
import sys
from typing import Any

try:
    from mcp.server.mcpserver import MCPServer as FastMCP
except ImportError:  # pragma: no cover - mcp 1.x fallback
    from mcp.server.fastmcp import FastMCP

from . import CANONICAL_URL, DEFAULT_DASHBOARD_PORT, SERVICE_ID, SERVICE_NAME, SUPPORTED_SURFACES, __version__
from .config import get_service_root
from .desktop_app import open_dashboard_window
from .hosting import disable_intranet, enable_intranet, get_hosting_status, rotate_token
from .importers import import_linkedin_export
from .linkedin_api import LinkedInRestClient, store_api_credentials
from .live_browser import LinkedInBrowserController, get_browser_diagnostics
from .policy import load_policy, save_policy
from .process_identity import apply_current_process_identity
from .roshi_ecosystem import (
    ensure_service_started_via_server_manager,
    get_ecosystem_status,
    register_with_server_manager,
)
from .vault import LinkedInVault

mcp = FastMCP(
    name=SERVICE_ID,
    instructions=(
        "Roshi's LinkedIn MCP — 100% local LinkedIn integration powered by TWiN's Bridge MV3. "
        "Covers Profile, Feed & Posts, Messaging, Network/Connections, Company Pages, Jobs, "
        "Notifications, Creator Analytics, optional Official LinkedIn REST API, and Offline Export import. "
        "ALWAYS preview outbound posts, comments, or messages with dry_run=True first and confirm exact "
        "target, visibility, and text with the user before passing dry_run=False, confirm=True. "
        "Never leak OAuth tokens, passwords, or `li_at` / `JSESSIONID` session cookies, and never automate spam."
    ),
)

_VAULT = LinkedInVault()
_BROWSER = LinkedInBrowserController(vault=_VAULT)
_REST = LinkedInRestClient(vault=_VAULT)


def _json(data: Any) -> str:
    return json.dumps(data, indent=2, default=str)


@mcp.tool()
def linkedin_doctor() -> str:
    """Inspect Roshi's LinkedIn MCP health, TWiN's Bridge readiness, vault counts, privacy policy, and Roshi ecosystem status."""
    return _json(
        {
            "service_id": SERVICE_ID,
            "service_name": SERVICE_NAME,
            "version": __version__,
            "canonical_url": f"{CANONICAL_URL}/",
            "supported_surfaces": list(SUPPORTED_SURFACES),
            "storage_root": str(get_service_root()),
            "vault": _VAULT.get_stats(),
            "hosting": get_hosting_status(),
            "browser": get_browser_diagnostics(),
            "ecosystem": get_ecosystem_status(),
            "policy": load_policy().to_dict(),
        }
    )


@mcp.tool()
def list_accounts() -> str:
    """List connected LinkedIn accounts (TWiN's Bridge browser sessions, Official REST API, and offline archive accounts)."""
    return _json({"accounts": _VAULT.list_accounts()})


@mcp.tool()
def connect_linkedin_browser(
    surface: str = "feed",
    browser_id: str | None = None,
    profile_directory: str | None = None,
    account_hint: str | None = None,
) -> str:
    """Connect to your signed-in LinkedIn session via TWiN's Bridge MV3 (zero CDP prompts, zero browser freeze)."""
    return _json(
        _BROWSER.connect_session(
            surface=surface,
            browser_id=browser_id,
            profile_directory=profile_directory,
            account_hint=account_hint,
        )
    )


@mcp.tool()
def sync_linkedin_surface(
    surface: str = "feed",
    limit: int = 25,
    target_url: str = "",
    browser_id: str | None = None,
    profile_directory: str | None = None,
) -> str:
    """Sync live LinkedIn data via TWiN's Bridge into the local SHA-256 FTS5 vault (surface: feed|posts|messaging|network|profile|company_pages|jobs|notifications|analytics)."""
    return _json(
        _BROWSER.sync_surface(
            surface=surface,
            limit=limit,
            target_url=target_url,
            browser_id=browser_id,
            profile_directory=profile_directory,
        )
    )


@mcp.tool()
def inspect_linkedin_profile(
    profile_url_or_slug: str,
    browser_id: str | None = None,
    profile_directory: str | None = None,
) -> str:
    """Inspect a LinkedIn member profile (/in/...) or Company Page (/company/...) via TWiN's Bridge and archive it locally."""
    return _json(
        _BROWSER.inspect_profile(
            profile_url_or_slug,
            browser_id=browser_id,
            profile_directory=profile_directory,
        )
    )


@mcp.tool()
def store_linkedin_api_credentials(
    account_id: str,
    access_token: str,
    member_urn: str = "",
    organization_urn: str = "",
    display_name: str = "",
    handle: str = "",
) -> str:
    """Encrypt (DPAPI/PBKDF2) and store official LinkedIn OAuth2 / REST API credentials locally."""
    return _json(
        store_api_credentials(
            account_id=account_id,
            access_token=access_token,
            member_urn=member_urn,
            organization_urn=organization_urn,
            display_name=display_name,
            handle=handle,
            vault=_VAULT,
        )
    )


@mcp.tool()
def verify_linkedin_api_account(account_id: str) -> str:
    """Verify stored official LinkedIn REST API credentials against `/v2/userinfo`."""
    return _json(_REST.verify_account(account_id))


@mcp.tool()
def search_linkedin_vault(
    query: str,
    surface: str | None = None,
    item_type: str | None = None,
    limit: int = 30,
) -> str:
    """Full-text FTS5 search across locally vaulted LinkedIn posts, messages, comments, connections, jobs, profiles, and notifications."""
    return _json(
        {
            "query": query,
            "results": _VAULT.search(query, surface=surface, item_type=item_type, limit=limit),
        }
    )


@mcp.tool()
def list_conversations(account_id: str | None = None, limit: int = 50) -> str:
    """List vaulted LinkedIn Messaging threads."""
    return _json({"conversations": _VAULT.list_conversations(account_id=account_id, limit=limit)})


@mcp.tool()
def get_conversation_messages(conversation_id: str, limit: int = 100) -> str:
    """Read messages inside a vaulted LinkedIn Messaging thread."""
    return _json({"conversation_id": conversation_id, "messages": _VAULT.get_messages(conversation_id, limit=limit)})


@mcp.tool()
def list_posts(surface: str | None = None, account_id: str | None = None, limit: int = 50) -> str:
    """List vaulted LinkedIn feed, personal, or Company Page posts."""
    return _json({"posts": _VAULT.list_posts(surface=surface, account_id=account_id, limit=limit)})


@mcp.tool()
def list_connections(company: str | None = None, status: str | None = None, limit: int = 100) -> str:
    """List vaulted LinkedIn connections and invitations (filterable by company or status)."""
    return _json({"connections": _VAULT.list_connections(company=company, status=status, limit=limit)})


@mcp.tool()
def list_jobs(status: str | None = None, company: str | None = None, limit: int = 50) -> str:
    """List vaulted LinkedIn jobs (discovered, saved, applied)."""
    return _json({"jobs": _VAULT.list_jobs(status=status, company=company, limit=limit)})


@mcp.tool()
def list_notifications(unread_only: bool = False, limit: int = 50) -> str:
    """List vaulted LinkedIn notifications."""
    return _json({"notifications": _VAULT.list_notifications(unread_only=unread_only, limit=limit)})


@mcp.tool()
def get_analytics_summary(limit: int = 50) -> str:
    """Read captured LinkedIn Creator & Company Page analytics snapshots."""
    return _json({"insights": _VAULT.list_insights(limit=limit)})


@mcp.tool()
def publish_linkedin_post(
    body: str,
    mode: str = "browser",
    account_id: str = "",
    visibility: str = "ANYONE",
    media_paths: list[str] | None = None,
    company_page_url: str = "",
    author_urn: str = "",
    schedule_at: str = "",
    schedule_mode: str = "native",
    dry_run: bool = True,
    confirm: bool = False,
) -> str:
    """Publish or schedule (delayed post) a LinkedIn post via TWiN's Bridge ('browser') or Official REST API ('linkedin_api').
    Set `schedule_at` (ISO-8601, e.g. '2026-12-20T09:30:00') with `schedule_mode='native'|'local_queue'` for delayed posts.
    ALWAYS defaults to dry_run=True preview; requires dry_run=False and confirm=True."""
    if mode.strip().lower() == "linkedin_api":
        if not account_id:
            raise ValueError("account_id is required for mode='linkedin_api'.")
        return _json(
            _REST.publish_post(
                account_id=account_id,
                body=body,
                visibility=visibility,
                author_urn=author_urn,
                dry_run=dry_run,
                confirm=confirm,
            )
        )
    return _json(
        _BROWSER.publish_browser_post(
            body=body,
            visibility=visibility,
            media_paths=media_paths,
            company_page_url=company_page_url,
            schedule_at=schedule_at,
            schedule_mode=schedule_mode,
            dry_run=dry_run,
            confirm=confirm,
        )
    )


@mcp.tool()
def upload_linkedin_video_post(
    video_path: str,
    body: str = "",
    video_title: str = "",
    thumbnail_path: str = "",
    captions_srt_path: str = "",
    visibility: str = "ANYONE",
    company_page_url: str = "",
    schedule_at: str = "",
    schedule_mode: str = "native",
    upload_timeout_sec: int = 180,
    dry_run: bool = True,
    confirm: bool = False,
) -> str:
    """Upload a native LinkedIn video post via TWiN's Bridge (supports large files >50 MB, optional .srt captions, custom thumbnail, and delayed scheduling via schedule_at).
    ALWAYS defaults to dry_run=True preview; requires dry_run=False and confirm=True."""
    return _json(
        _BROWSER.upload_video_post(
            video_path=video_path,
            body=body,
            video_title=video_title,
            thumbnail_path=thumbnail_path,
            captions_srt_path=captions_srt_path,
            visibility=visibility,
            company_page_url=company_page_url,
            schedule_at=schedule_at,
            schedule_mode=schedule_mode,
            upload_timeout_sec=upload_timeout_sec,
            dry_run=dry_run,
            confirm=confirm,
        )
    )


@mcp.tool()
def publish_linkedin_article(
    title: str,
    body_markdown: str,
    cover_image_path: str = "",
    newsletter_name: str = "",
    publish_commentary: str = "",
    save_as_linkedin_draft: bool = True,
    dry_run: bool = True,
    confirm: bool = False,
) -> str:
    """Create or publish a long-form LinkedIn Article (or Newsletter edition) via TWiN's Bridge (`/article/new/`).
    Converts Markdown to rich HTML cleanly, uploads optional cover image, and defaults to `save_as_linkedin_draft=True` + `dry_run=True`."""
    return _json(
        _BROWSER.publish_article(
            title=title,
            body_markdown=body_markdown,
            cover_image_path=cover_image_path,
            newsletter_name=newsletter_name,
            publish_commentary=publish_commentary,
            save_as_linkedin_draft=save_as_linkedin_draft,
            dry_run=dry_run,
            confirm=confirm,
        )
    )


@mcp.tool()
def manage_scheduled_posts(
    action: str = "list",
    schedule_id: str = "",
    status: str | None = None,
    schedule_mode: str | None = None,
    dry_run: bool = True,
) -> str:
    """Manage scheduled/delayed LinkedIn posts (action='list' | 'due' | 'run_due' | 'cancel')."""
    act = action.strip().lower()
    if act == "due":
        return _json(_BROWSER.run_due_scheduled_posts(dry_run=True))
    if act == "run_due":
        return _json(_BROWSER.run_due_scheduled_posts(dry_run=dry_run))
    if act == "cancel":
        if not schedule_id:
            raise ValueError("schedule_id is required for action='cancel'.")
        return _json({"cancelled": _VAULT.cancel_scheduled_post(schedule_id), "schedule_id": schedule_id})
    return _json({"scheduled_posts": _VAULT.list_scheduled_posts(status=status, schedule_mode=schedule_mode)})


@mcp.tool()
def comment_on_linkedin_post(
    post_url: str,
    comment_text: str,
    dry_run: bool = True,
    confirm: bool = False,
) -> str:
    """Comment on a LinkedIn post via TWiN's Bridge. ALWAYS defaults to dry_run=True preview; requires dry_run=False and confirm=True."""
    return _json(
        _BROWSER.comment_on_post(
            post_url=post_url,
            comment_text=comment_text,
            dry_run=dry_run,
            confirm=confirm,
        )
    )


@mcp.tool()
def send_linkedin_message(
    recipient_or_thread: str,
    body: str,
    dry_run: bool = True,
    confirm: bool = False,
) -> str:
    """Send a LinkedIn direct message via TWiN's Bridge. ALWAYS defaults to dry_run=True preview; requires dry_run=False and confirm=True."""
    return _json(
        _BROWSER.send_browser_message(
            recipient_or_thread=recipient_or_thread,
            body=body,
            dry_run=dry_run,
            confirm=confirm,
        )
    )


@mcp.tool()
def manage_drafts(
    action: str = "list",
    draft_id: str | None = None,
    surface: str = "posts",
    kind: str = "post",
    body: str = "",
    target_label: str = "",
    scheduled_for: str = "",
) -> str:
    """Manage local staged LinkedIn drafts (action='list' | 'save' | 'delete')."""
    act = action.strip().lower()
    if act == "save":
        return _json(
            {
                "draft": _VAULT.save_draft(
                    surface=surface,
                    kind=kind,
                    body=body,
                    target_label=target_label,
                    scheduled_for=scheduled_for,
                    draft_id=draft_id,
                )
            }
        )
    if act == "delete":
        if not draft_id:
            raise ValueError("draft_id is required for action='delete'.")
        return _json({"deleted": _VAULT.delete_draft(draft_id), "draft_id": draft_id})
    return _json({"drafts": _VAULT.list_drafts()})


@mcp.tool()
def import_linkedin_data_export(source_path: str, account_id: str = "") -> str:
    """Import an offline LinkedIn 'Get a copy of your data' ZIP, folder, or CSV (Connections, messages, Shares, Comments, Profile, Jobs) into the local SHA-256 FTS5 vault."""
    return _json(import_linkedin_export(_VAULT, source_path, account_id=account_id))


@mcp.tool()
def export_linkedin_archive(surface: str | None = None, label: str = "linkedin-archive") -> str:
    """Export a SHA-256 verified archive bundle (SUMMARY.md, JSON, CSV + MANIFEST_SHA256.json) to `<TWiN/Roshi-MCP>/linkedin/exports/`."""
    return _json(_VAULT.export_archive_bundle(surface=surface, label=label))


@mcp.tool()
def manage_watch_rules(
    action: str = "list",
    rule_id: str | None = None,
    name: str = "",
    surface: str = "all",
    keyword: str = "",
    sender_filter: str = "",
    company_filter: str = "",
    enabled: bool = True,
    account_id: str = "",
    cadence: bool | dict[str, Any] = False,
    auto_star: bool = False,
    conversation_id: str = "",
    limit: int = 50,
    force: bool = False,
) -> str:
    """Manage local watch rules for LinkedIn posts, messages, or notifications (action='list' | 'add' | 'toggle' | 'delete' | 'delta_probe')."""
    act = action.strip().lower()
    if act == "add":
        return _json(
            {
                "rule": _VAULT.add_watch_rule(
                    name=name or f"Watch {keyword or sender_filter or company_filter}",
                    surface=surface,
                    keyword=keyword,
                    sender_filter=sender_filter,
                    company_filter=company_filter,
                    account_id=account_id,
                    cadence=cadence,
                    auto_star=auto_star,
                    conversation_id=conversation_id or None,
                )
            }
        )
    if act == "toggle" and rule_id:
        return _json({"updated": _VAULT.toggle_watch_rule(rule_id, enabled), "rule_id": rule_id})
    if act == "delete" and rule_id:
        return _json({"deleted": _VAULT.delete_watch_rule(rule_id), "rule_id": rule_id})
    if act == "delta_probe":
        return _json(
            _VAULT.delta_probe_vault(
                account_id=account_id or None,
                surface=surface if surface and surface != "all" else None,
                limit=limit,
                force=force,
            )
        )
    return _json({"rules": _VAULT.list_watch_rules()})


@mcp.tool()
def manage_privacy_policy(
    action: str = "get",
    read_only_mode: bool | None = None,
    allowed_surfaces: list[str] | None = None,
    add_ignored_contact: str = "",
    add_ignored_company: str = "",
    add_ignored_keyword: str = "",
) -> str:
    """Inspect or tighten the local LinkedIn privacy & safety policy (cannot weaken a CLI-locked policy)."""
    pol = load_policy()
    if action.strip().lower() == "update":
        if read_only_mode is not None:
            pol.read_only_mode = bool(read_only_mode)
        if allowed_surfaces is not None:
            pol.allowed_surfaces = [str(s) for s in allowed_surfaces]
        if add_ignored_contact and add_ignored_contact not in pol.ignored_contacts:
            pol.ignored_contacts.append(add_ignored_contact)
        if add_ignored_company and add_ignored_company not in pol.ignored_companies:
            pol.ignored_companies.append(add_ignored_company)
        if add_ignored_keyword and add_ignored_keyword not in pol.ignored_keywords:
            pol.ignored_keywords.append(add_ignored_keyword)
        pol = save_policy(pol, from_cli=False)
    return _json(pol.to_dict())


@mcp.tool()
def manage_hosting(action: str = "status", require_auth: bool = True, port: int = DEFAULT_DASHBOARD_PORT) -> str:
    """Manage Local-Only vs opt-in Intranet (LAN) hosting for Roshi's LinkedIn Studio (action='status'|'enable_intranet'|'disable_intranet'|'rotate_token'|'start')."""
    act = action.strip().lower()
    if act == "enable_intranet":
        return _json(enable_intranet(require_auth=require_auth, port=port))
    if act == "disable_intranet":
        return _json(disable_intranet(port=port))
    if act == "rotate_token":
        return _json(rotate_token(port=port))
    if act == "start":
        return _json(ensure_service_started_via_server_manager(port=port))
    return _json(get_hosting_status(port=port))


@mcp.tool()
def open_dashboard(url_path: str = "/", port: int = DEFAULT_DASHBOARD_PORT) -> str:
    """Start Roshi's LinkedIn Studio daemon (via Server Manager when online) and open `https://roshi.linkedin.local/` in a chromeless desktop app window."""
    return _json(open_dashboard_window(port=port, url_path=url_path))


def main() -> None:
    apply_current_process_identity(SERVICE_ID, SERVICE_NAME)
    register_with_server_manager(port=DEFAULT_DASHBOARD_PORT, expected_exposure="local_only")
    if "--http" in sys.argv:
        mcp.run(transport="streamable-http")
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
