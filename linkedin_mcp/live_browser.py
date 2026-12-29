"""Live Browser Controller for LinkedIn — TWiN's Bridge MV3 first, Live CDP safe fallback.

Follows Roshi's `roshi-google-web-signin.md` & `mcp-auth-attention.md` standards:
  1. Always tries **TWiN's Bridge MV3 extension** (`ensure_twin_bridge_session(..., raise_if_installed=True)`)
     first so there are ZERO "Allow remote debugging?" prompts and ZERO Chrome freezes.
  2. Never collects passwords or bypasses 2FA/CAPTCHAs/security checkpoints — reports honest
     `needs_user_login` status and alerts cleanly via `roshi-speech-mcp`.
  3. Injects the Roshi "Under Agent Control" visual tab indicator (`Roshi's LinkedIn MCP · <surface>`)
     while driving a tab and restores everything cleanly on release.
  4. Every outbound mutation (publishing a post, commenting, reacting, sending a DM) ALWAYS defaults
     to `dry_run=True` preview, stages a local draft, and requires explicit `dry_run=False, confirm=True`.
"""

from __future__ import annotations

import datetime as dt
import html
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from . import SERVICE_ID, SERVICE_NAME, SUPPORTED_SURFACES, SURFACE_META
from .browser_profiles import (
    discover_browser_profiles,
    find_browser_executable,
    resolve_profile_for_account,
)
from .config import ensure_private_dir, get_default_config_dir, get_shared_dir
from .policy import LinkedInPolicy, load_policy
from .roshi_ecosystem import notify_speech
from .twin_bridge_client import (
    TwinBridgeClient,
    TwinBridgeInstalledButUnavailableError,
    ensure_twin_bridge_session,
    get_twin_bridge_status,
)
from .vault import LinkedInVault

AUTH_PREFS_FILENAME = "auth_preferences.json"

_LINKEDIN_PREFIXES = ["https://www.linkedin.com/", "https://linkedin.com/"]
_VIDEO_EXTS = (".mp4", ".mov", ".webm", ".mkv", ".avi", ".m4v")
_PROFILE_BRIDGE_LOCKS_GUARD = threading.Lock()
_PROFILE_BRIDGE_LOCKS: dict[tuple[str, str], threading.Lock] = {}


def _get_profile_bridge_lock(browser_id: str, profile_directory: str) -> threading.Lock:
    key = (str(browser_id or "").strip().lower(), str(profile_directory or "").strip().lower())
    with _PROFILE_BRIDGE_LOCKS_GUARD:
        lock = _PROFILE_BRIDGE_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PROFILE_BRIDGE_LOCKS[key] = lock
        return lock
_IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp", ".gif")
_CAPTION_EXTS = (".srt",)


def parse_schedule_datetime(schedule_at: str, *, allow_past: bool = False) -> dict[str, Any]:
    """Parse and validate an ISO-8601 or `YYYY-MM-DD HH:MM` schedule timestamp for LinkedIn."""
    raw = str(schedule_at or "").strip()
    if not raw:
        raise ValueError("schedule_at cannot be empty.")
    norm = raw.replace(" ", "T") if "T" not in raw and " " in raw else raw
    if norm.endswith("Z"):
        norm = norm[:-1] + "+00:00"
    try:
        parsed = dt.datetime.fromisoformat(norm)
    except ValueError as exc:
        raise ValueError(
            f"Invalid schedule_at {schedule_at!r}. Use ISO-8601 format like '2026-12-20T09:30:00' or '2026-12-20 09:30'."
        ) from exc

    local_tz = dt.datetime.now().astimezone().tzinfo or dt.timezone.utc
    if parsed.tzinfo is None:
        local_dt = parsed.replace(tzinfo=local_tz)
    else:
        local_dt = parsed.astimezone(local_tz)
    utc_dt = local_dt.astimezone(dt.timezone.utc)
    now_utc = dt.datetime.now(dt.timezone.utc)
    lead_minutes = (utc_dt - now_utc).total_seconds() / 60.0
    if not allow_past and lead_minutes < 1.0:
        raise ValueError(f"schedule_at {schedule_at!r} must be in the future (got {lead_minutes:.1f} minutes from now).")

    advisory = ""
    if lead_minutes < 60.0:
        advisory = (
            "LinkedIn's native scheduler typically requires at least 1 hour of lead time. "
            "Use schedule_mode='local_queue' for shorter delays."
        )
    return {
        "iso_utc": utc_dt.isoformat(),
        "iso_local": local_dt.isoformat(),
        "date_us": local_dt.strftime("%m/%d/%Y"),
        "date_iso": local_dt.strftime("%Y-%m-%d"),
        "time_12h": local_dt.strftime("%I:%M %p").lstrip("0"),
        "time_24h": local_dt.strftime("%H:%M"),
        "lead_minutes": round(lead_minutes, 1),
        "advisory": advisory,
    }


def validate_media_file(
    path_str: str,
    *,
    allowed_exts: tuple[str, ...],
    max_mb: float,
    label: str = "media",
) -> dict[str, Any]:
    """Validate a local media/video/image/caption file exists and meets LinkedIn constraints."""
    p = Path(str(path_str or "").strip()).expanduser().resolve()
    if not p.is_file():
        raise FileNotFoundError(f"{label} file not found: {p}")
    ext = p.suffix.lower()
    if allowed_exts and ext not in allowed_exts:
        raise ValueError(f"Unsupported {label} extension {ext!r}. Supported: {', '.join(allowed_exts)}")
    size_bytes = p.stat().st_size
    size_mb = round(size_bytes / (1024.0 * 1024.0), 2)
    if size_bytes <= 0:
        raise ValueError(f"{label} file is empty: {p}")
    if size_mb > max_mb:
        raise ValueError(f"{label} file is {size_mb} MB, exceeding LinkedIn's {max_mb} MB limit.")
    return {
        "path": str(p),
        "name": p.name,
        "ext": ext,
        "size_bytes": size_bytes,
        "size_mb": size_mb,
    }


def _inline_md_to_html(text: str) -> str:
    escaped = html.escape(text, quote=False)

    def _link_repl(m: re.Match[str]) -> str:
        label = m.group(1)
        url = m.group(2).strip()
        if not re.match(r"^https?://", url, flags=re.IGNORECASE):
            return label
        safe_url = html.escape(url, quote=True)
        return f'<a href="{safe_url}" target="_blank" rel="noopener">{label}</a>'

    escaped = re.sub(r"\[([^\]]+)\]\(([^)]+)\)", _link_repl, escaped)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    escaped = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", escaped)
    return escaped


def markdown_to_linkedin_article_html(markdown_text: str) -> str:
    """Convert Markdown article content cleanly into safe rich HTML for LinkedIn's Article editor."""
    lines = str(markdown_text or "").replace("\r\n", "\n").split("\n")
    out: list[str] = []
    in_code = False
    code_buf: list[str] = []
    list_tag: str | None = None

    def _close_list() -> None:
        nonlocal list_tag
        if list_tag:
            out.append(f"</{list_tag}>")
            list_tag = None

    for line in lines:
        stripped = line.strip()
        if stripped.startswith("```"):
            _close_list()
            if in_code:
                out.append(f"<pre><code>{html.escape(chr(10).join(code_buf))}</code></pre>")
                code_buf.clear()
                in_code = False
            else:
                in_code = True
            continue
        if in_code:
            code_buf.append(line)
            continue
        if not stripped:
            _close_list()
            continue
        if stripped.startswith("### "):
            _close_list()
            out.append(f"<h3>{_inline_md_to_html(stripped[4:].strip())}</h3>")
        elif stripped.startswith("## "):
            _close_list()
            out.append(f"<h2>{_inline_md_to_html(stripped[3:].strip())}</h2>")
        elif stripped.startswith("# "):
            _close_list()
            out.append(f"<h1>{_inline_md_to_html(stripped[2:].strip())}</h1>")
        elif stripped.startswith("> "):
            _close_list()
            out.append(f"<blockquote><p>{_inline_md_to_html(stripped[2:].strip())}</p></blockquote>")
        elif re.match(r"^[-*+]\s+", stripped):
            if list_tag != "ul":
                _close_list()
                list_tag = "ul"
                out.append("<ul>")
            out.append(f"<li>{_inline_md_to_html(re.sub(r'^[-*+]\s+', '', stripped))}</li>")
        elif re.match(r"^\d+\.\s+", stripped):
            if list_tag != "ol":
                _close_list()
                list_tag = "ol"
                out.append("<ol>")
            out.append(f"<li>{_inline_md_to_html(re.sub(r'^\d+\.\s+', '', stripped))}</li>")
        else:
            _close_list()
            out.append(f"<p>{_inline_md_to_html(stripped)}</p>")

    if in_code and code_buf:
        out.append(f"<pre><code>{html.escape(chr(10).join(code_buf))}</code></pre>")
    _close_list()
    return "\n".join(out)
_LOGIN_URL_HINTS = (
    "/login",
    "/uas/login",
    "/checkpoint/",
    "/authwall",
    "/signup",
    "/challenge/",
)


def get_preferred_browser(config_dir: Path | None = None) -> dict[str, Any]:
    for base in (Path(config_dir or get_default_config_dir()), get_shared_dir()):
        p = base / AUTH_PREFS_FILENAME
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw
            except Exception:
                pass
    return {"preferred_browser": "chrome", "profile_directory": ""}


def set_preferred_browser(
    browser_id: str,
    *,
    profile_directory: str = "",
    config_dir: Path | None = None,
) -> dict[str, Any]:
    data = get_preferred_browser(config_dir)
    data["preferred_browser"] = str(browser_id or "chrome").strip().lower()
    if profile_directory:
        data["profile_directory"] = profile_directory
    path = ensure_private_dir(Path(config_dir or get_default_config_dir())) / AUTH_PREFS_FILENAME
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return data


def get_browser_diagnostics(
    *,
    browser_id: str | None = None,
    profile_directory: str | None = None,
    config_dir: Path | None = None,
) -> dict[str, Any]:
    prefs = get_preferred_browser(config_dir)
    eff_browser = (browser_id or prefs.get("preferred_browser") or "chrome").strip().lower()
    eff_profile = (profile_directory or prefs.get("profile_directory") or "").strip()
    browsers = [
        {"id": bid, "name": label, "installed": bool(find_browser_executable(bid))}
        for bid, label in (
            ("chrome", "Google Chrome"),
            ("edge", "Microsoft Edge"),
            ("brave", "Brave"),
            ("chromium", "Chromium"),
        )
        if find_browser_executable(bid)
    ] or [{"id": "chrome", "name": "Google Chrome", "installed": False}]
    profiles = discover_browser_profiles(eff_browser)
    bridge = get_twin_bridge_status(
        browser_id=eff_browser,
        profile_directory=eff_profile or None,
        mcp_id=SERVICE_ID,
    )
    return {
        "preferred_browser": eff_browser,
        "preferred_profile": eff_profile,
        "installed_browsers": browsers,
        "profiles": profiles,
        "twin_bridge": {
            "server_manager_online": bool(bridge.get("server_manager_online")),
            "extension_installed": bool(bridge.get("extension_installed")),
            "connected": bool(bridge.get("connected")),
            "active_session_count": int(bridge.get("active_session_count") or 0),
        },
        "cdp_idle_detach_sec": int(os.environ.get("ROSHI_CDP_IDLE_DETACH_SEC") or 20),
    }


def _is_login_or_checkpoint(url: str) -> bool:
    low = str(url or "").lower()
    return any(hint in low for hint in _LOGIN_URL_HINTS)


def _normalize_linkedin_url(url_or_slug: str, *, default_prefix: str = "https://www.linkedin.com/in/") -> str:
    raw = str(url_or_slug or "").strip()
    if not raw:
        return "https://www.linkedin.com/feed/"
    if raw.startswith("http://") or raw.startswith("https://"):
        return raw
    if raw.startswith("/"):
        return f"https://www.linkedin.com{raw}"
    return f"{default_prefix}{raw.strip('/')}/"


class LinkedInBrowserController:
    """TWiN's Bridge MV3 live browser controller for LinkedIn."""

    def __init__(
        self,
        *,
        vault: LinkedInVault | None = None,
        config_dir: Path | None = None,
        policy: LinkedInPolicy | None = None,
    ) -> None:
        self.config_dir = config_dir
        self.vault = vault or LinkedInVault(config_dir=config_dir)
        self._policy_override = policy

    def _policy(self) -> LinkedInPolicy:
        return self._policy_override if self._policy_override is not None else load_policy(self.config_dir)

    def _resolve_target(
        self,
        *,
        browser_id: str | None = None,
        profile_directory: str | None = None,
        account_hint: str | None = None,
    ) -> tuple[str, str]:
        prefs = get_preferred_browser(self.config_dir)
        bid = (browser_id or prefs.get("preferred_browser") or "chrome").strip().lower()
        pdir = (profile_directory or prefs.get("profile_directory") or "").strip()
        if not pdir and account_hint:
            resolved = resolve_profile_for_account(browser_id=bid, account_hint=account_hint, mcp_id=SERVICE_ID)
            if isinstance(resolved, dict) and resolved.get("profile_directory"):
                pdir = str(resolved["profile_directory"])
            elif isinstance(resolved, str) and resolved:
                pdir = resolved
        return bid, pdir

    def _open_bridge_page(
        self,
        target_url: str,
        *,
        surface_label: str = "LinkedIn",
        browser_id: str | None = None,
        profile_directory: str | None = None,
        account_hint: str | None = None,
        status_text: str = "Syncing…",
        activate: bool = False,
        navigate_if_different: bool = True,
    ) -> tuple[TwinBridgeClient, Any, dict[str, Any]]:
        bid, pdir = self._resolve_target(
            browser_id=browser_id,
            profile_directory=profile_directory,
            account_hint=account_hint,
        )
        session = ensure_twin_bridge_session(
            target_url,
            browser_id=bid,
            profile_directory=pdir or None,
            account_hint=account_hint,
            mcp_id=SERVICE_ID,
            wait_seconds=18.0,
            wake_if_closed=True,
            raise_if_installed=True,
        )
        if session is None:
            raise RuntimeError(
                f"TWiN's Bridge is not active for {bid} ({pdir or 'Default'}). "
                "Install/enable TWiN's Bridge in your browser signed into LinkedIn."
            )
        client = TwinBridgeClient(
            mcp_id=SERVICE_ID,
            session_id=str(session.get("session_id") or ""),
            browser_id=bid,
            profile_directory=pdir,
            account_hint=account_hint or "",
        )
        lock_profile = str(session.get("profile_directory") or pdir)
        with _get_profile_bridge_lock(bid, lock_profile):
            _ctx, page, opened_new = client.open_context_and_page(
                target_url,
                match_prefixes=_LINKEDIN_PREFIXES,
                activate=activate,
                service_name=f"{SERVICE_NAME} · {surface_label}",
                status_text=status_text,
            )
            try:
                setattr(page, "_opened_by_bridge", bool(opened_new))
            except Exception:
                pass
            if navigate_if_different and target_url and not page.url.startswith(target_url.rstrip("/")):
                try:
                    page.goto(target_url)
                    page.wait_for_timeout(1200)
                except Exception:
                    self._release_bridge_page(page, keep_open=False)
                    raise
        return client, page, session

    @staticmethod
    def _release_bridge_page(page: Any, *, keep_open: bool = False) -> None:
        """Always clear the agent indicator and close bridge-opened tabs unless preserved for user action."""
        if page is None:
            return
        clear_fn = getattr(page, "clear_indicator", None)
        if callable(clear_fn):
            try:
                clear_fn()
            except Exception:
                pass
        if not keep_open and bool(getattr(page, "_opened_by_bridge", False)):
            close_fn = getattr(page, "close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass

    # ── Session Connection ───────────────────────────────────────────────────

    def connect_session(
        self,
        *,
        surface: str = "feed",
        browser_id: str | None = None,
        profile_directory: str | None = None,
        account_hint: str | None = None,
        activate_tab: bool = False,
    ) -> dict[str, Any]:
        """Connect to LinkedIn via TWiN's Bridge and verify signed-in session state."""
        surf = surface.strip().lower() if surface else "feed"
        if surf not in SUPPORTED_SURFACES:
            surf = "feed"
        pol = self._policy()
        pol.assert_surface_allowed(surf)
        target_url = SURFACE_META[surf]["web_url"]
        bid, pdir = self._resolve_target(
            browser_id=browser_id,
            profile_directory=profile_directory,
            account_hint=account_hint,
        )
        page: Any = None
        keep_open = False
        try:
            try:
                _client, page, session = self._open_bridge_page(
                    target_url,
                    surface_label=SURFACE_META[surf]["label"],
                    browser_id=bid,
                    profile_directory=pdir,
                    account_hint=account_hint,
                    status_text="Checking Session…",
                    activate=activate_tab,
                    navigate_if_different=False,
                )
            except TwinBridgeInstalledButUnavailableError as exc:
                notify_speech(
                    f"Roshi, LinkedIn MCP needs {bid} open with TWiN's Bridge active to connect LinkedIn.",
                    priority="high",
                )
                return {
                    "status": "needs_bridge_attention",
                    "surface": surf,
                    "browser": bid,
                    "profile_directory": pdir,
                    "error": str(exc),
                }
            except Exception as exc:
                return {
                    "status": "browser_unavailable",
                    "surface": surf,
                    "browser": bid,
                    "profile_directory": pdir,
                    "error": str(exc),
                    "web_url": target_url,
                }

            cur_url = page.url
            if _is_login_or_checkpoint(cur_url):
                keep_open = True
                notify_speech(
                    f"Roshi, LinkedIn MCP needs you to sign in or complete verification inside {bid}.",
                    priority="high",
                )
                return {
                    "status": "needs_user_login",
                    "surface": surf,
                    "browser": bid,
                    "profile_directory": pdir,
                    "current_url": cur_url,
                    "message": f"Please sign into LinkedIn inside your open {bid} window, then retry.",
                }

            identity = page.evaluate(
                """
                () => {
                  const profileLink = document.querySelector('a[href*="/in/"]');
                  const nameEl =
                    document.querySelector('.feed-identity-module__actor-meta a, .profile-card-name, h1.text-heading-xlarge, .global-nav__me-photo');
                  const headlineEl =
                    document.querySelector('.feed-identity-module__headline, .profile-card-headline, .text-body-medium.break-words');
                  const name = (nameEl && (nameEl.getAttribute('alt') || nameEl.innerText || '')).trim();
                  const headline = (headlineEl && (headlineEl.innerText || '')).trim();
                  const href = profileLink ? profileLink.href : '';
                  return { name, headline, profile_url: href, page_title: document.title, url: location.href };
                }
                """
            ) or {}

            profile_name = str(
                identity.get("name")
                or session.get("profile_display_name")
                or session.get("profile_email")
                or pdir
                or "LinkedIn Member"
            ).strip()
            handle = ""
            prof_url = str(identity.get("profile_url") or "")
            if "/in/" in prof_url:
                handle = prof_url.split("/in/", 1)[1].split("?", 1)[0].strip("/")
            account = self.vault.upsert_account(
                handle=handle or str(session.get("profile_email") or pdir or "default"),
                display_name=profile_name,
                headline=str(identity.get("headline") or ""),
                profile_url=prof_url,
                connection_mode="twin_bridge",
                browser_id=bid,
                profile_directory=str(session.get("profile_directory") or pdir),
                status="connected",
                metadata={"last_url": cur_url, "page_title": identity.get("page_title", "")},
            )
            return {
                "status": "connected",
                "connection_mode": "twin_bridge",
                "surface": surf,
                "account": account,
                "current_url": cur_url,
            }
        finally:
            self._release_bridge_page(page, keep_open=keep_open)

    # ── Read-Only Live Sync Across LinkedIn Surfaces ─────────────────────────

    def sync_surface(
        self,
        surface: str = "feed",
        *,
        limit: int = 25,
        browser_id: str | None = None,
        profile_directory: str | None = None,
        account_hint: str | None = None,
        target_url: str = "",
    ) -> dict[str, Any]:
        """Extract live data from an authenticated LinkedIn surface via TWiN's Bridge into LinkedInVault."""
        surf = surface.strip().lower()
        if surf not in SUPPORTED_SURFACES:
            raise ValueError(f"Unsupported LinkedIn surface {surface!r}. Choose from {SUPPORTED_SURFACES}.")
        pol = self._policy()
        pol.assert_surface_allowed(surf)

        nav_url = target_url.strip() or SURFACE_META[surf]["web_url"]
        if surf == "network" and not target_url:
            nav_url = "https://www.linkedin.com/mynetwork/invite-connect/connections/"

        page: Any = None
        keep_open = False
        try:
            try:
                _client, page, session = self._open_bridge_page(
                    nav_url,
                    surface_label=SURFACE_META[surf]["label"],
                    browser_id=browser_id,
                    profile_directory=profile_directory,
                    account_hint=account_hint,
                    status_text=f"Syncing {SURFACE_META[surf]['label']}…",
                    activate=False,
                    navigate_if_different=True,
                )
            except Exception as exc:
                return {"status": "sync_unavailable", "surface": surf, "error": str(exc)}

            cur_url = page.url
            if _is_login_or_checkpoint(cur_url):
                keep_open = True
                return {
                    "status": "needs_user_login",
                    "surface": surf,
                    "current_url": cur_url,
                    "message": "Sign into LinkedIn in your browser first, then retry.",
                }

            account_id = f"linkedin:{str(session.get('profile_directory') or 'default').lower().replace(' ', '_')}"
            self.vault.upsert_account(
                account_id=account_id,
                display_name=f"LinkedIn ({session.get('profile_display_name') or session.get('profile_directory') or 'Live'})",
                connection_mode="twin_bridge",
                browser_id=str(session.get("browser") or "chrome"),
                profile_directory=str(session.get("profile_directory") or ""),
                status="connected",
            )

            js_extract = """
            (arg) => {
              const surf = arg.surface;
              const lim = arg.limit || 25;
              const items = [];
              const clean = (s) => String(s || '').replace(/\\s+/g, ' ').trim();
              const parseNum = (s) => {
                const m = String(s || '').replace(/,/g, '').match(/(\\d+(?:\\.\\d+)?)/);
                return m ? parseFloat(m[1]) : 0;
              };

              if (surf === 'messaging') {
                const rows = document.querySelectorAll(
                  'li.msg-conversation-listitem, .msg-conversations-container__convo-item, a[href*="/messaging/thread/"]'
                );
                for (const el of rows) {
                  const nameEl = el.querySelector('.msg-conversation-listitem__participant-names, h3, .truncate');
                  const snipEl = el.querySelector('.msg-conversation-card__message-snippet-body, p');
                  const timeEl = el.querySelector('time');
                  const linkEl = el.tagName === 'A' ? el : el.querySelector('a[href*="/messaging/thread/"]');
                  const title = clean(nameEl ? nameEl.innerText : (el.innerText || '').split('\\n')[0]);
                  const snippet = clean(snipEl ? snipEl.innerText : '');
                  if (!title) continue;
                  items.push({
                    kind: 'conversation',
                    title: title.slice(0, 140),
                    snippet: snippet.slice(0, 280),
                    timestamp: clean(timeEl ? (timeEl.getAttribute('datetime') || timeEl.innerText) : ''),
                    thread_url: linkEl ? linkEl.href : ''
                  });
                  if (items.length >= lim) break;
                }
                const msgBubbles = document.querySelectorAll('.msg-s-event-listitem, .msg-s-message-list__event');
                for (const b of msgBubbles) {
                  const sender = clean((b.querySelector('.msg-s-message-group__name, .msg-s-message-group__profile-link') || {}).innerText);
                  const body = clean((b.querySelector('.msg-s-event-listitem__body, p') || {}).innerText);
                  const t = clean((b.querySelector('time') || {}).innerText);
                  if (body) {
                    items.push({ kind: 'message', sender: sender || 'Participant', body: body.slice(0, 2000), sent_at: t, thread_url: location.href });
                  }
                }
              } else if (surf === 'network') {
                const cards = document.querySelectorAll('.mn-connection-card, li.invitation-card, .discover-entity-type-card');
                for (const c of cards) {
                  const nameEl = c.querySelector('.mn-connection-card__name, .invitation-card__title, a[href*="/in/"]');
                  const occEl = c.querySelector('.mn-connection-card__occupation, .invitation-card__subtitle');
                  const linkEl = c.querySelector('a[href*="/in/"]');
                  const timeEl = c.querySelector('time');
                  const name = clean(nameEl ? nameEl.innerText : '');
                  if (!name) continue;
                  items.push({
                    kind: 'connection',
                    full_name: name.slice(0, 140),
                    position: clean(occEl ? occEl.innerText : '').slice(0, 200),
                    profile_url: linkEl ? linkEl.href.split('?')[0] : '',
                    connected_on: clean(timeEl ? timeEl.innerText : ''),
                    status: c.classList.contains('invitation-card') ? 'pending_invitation' : 'connected'
                  });
                  if (items.length >= lim) break;
                }
              } else if (surf === 'jobs') {
                const cards = document.querySelectorAll('.job-card-container, li.jobs-search-results__list-item, .entity-result');
                for (const c of cards) {
                  const titleEl = c.querySelector('a.job-card-list__title, .job-card-container__link, a[href*="/jobs/view/"]');
                  const compEl = c.querySelector('.job-card-container__primary-description, .artdeco-entity-lockup__subtitle');
                  const locEl = c.querySelector('.job-card-container__metadata-item, .artdeco-entity-lockup__caption');
                  const title = clean(titleEl ? titleEl.innerText : '');
                  if (!title) continue;
                  items.push({
                    kind: 'job',
                    title: title.slice(0, 180),
                    company: clean(compEl ? compEl.innerText : '').slice(0, 140),
                    location: clean(locEl ? locEl.innerText : '').slice(0, 140),
                    job_url: titleEl && titleEl.href ? titleEl.href.split('?')[0] : ''
                  });
                  if (items.length >= lim) break;
                }
              } else if (surf === 'notifications') {
                const cards = document.querySelectorAll('article.nt-card, .nt-card-list__item');
                for (const c of cards) {
                  const txt = clean(c.innerText);
                  if (!txt || txt.length < 5) continue;
                  const linkEl = c.querySelector('a[href]');
                  items.push({
                    kind: 'notification',
                    body: txt.slice(0, 600),
                    target_url: linkEl ? linkEl.href : '',
                    is_read: !c.classList.contains('nt-card--unread')
                  });
                  if (items.length >= lim) break;
                }
              } else if (surf === 'analytics') {
                const cards = document.querySelectorAll('.pcd-analytics-view-item, .analytics-card, a[href*="/analytics/"]');
                for (const c of cards) {
                  const txt = clean(c.innerText);
                  if (!txt) continue;
                  const num = parseNum(txt);
                  items.push({ kind: 'insight', metric_name: txt.slice(0, 100), metric_value: num });
                  if (items.length >= lim) break;
                }
              } else if (surf === 'profile') {
                const name = clean((document.querySelector('h1.text-heading-xlarge, h1') || {}).innerText);
                const headline = clean((document.querySelector('.text-body-medium.break-words') || {}).innerText);
                const location = clean((document.querySelector('.text-body-small.inline.t-black--light.break-words') || {}).innerText);
                const aboutEl = document.querySelector('#about ~ .display-flex, section[data-section="summary"]');
                items.push({
                  kind: 'profile',
                  profile_type: location.href.includes('/company/') ? 'company' : 'member',
                  full_name: name || document.title.replace(/\\s*\\|\\s*LinkedIn.*$/i, ''),
                  headline,
                  location,
                  about: clean(aboutEl ? aboutEl.innerText : '').slice(0, 2000),
                  profile_url: location.href.split('?')[0]
                });
              } else {
                const posts = document.querySelectorAll(
                  'div.feed-shared-update-v2, article[data-urn], div[data-urn^="urn:li:activity:"], div[data-urn^="urn:li:ugcPost:"]'
                );
                for (const p of posts) {
                  const authorEl = p.querySelector('.update-components-actor__name span[aria-hidden="true"], .update-components-actor__title');
                  const headEl = p.querySelector('.update-components-actor__description span[aria-hidden="true"]');
                  const bodyEl = p.querySelector('.feed-shared-update-v2__description, .update-components-text');
                  const body = clean(bodyEl ? bodyEl.innerText : p.innerText);
                  if (!body || body.length < 6) continue;
                  const urn = p.getAttribute('data-urn') || '';
                  const linkEl = p.querySelector('a[href*="/feed/update/"], a[href*="/posts/"]');
                  const likesEl = p.querySelector('.social-details-social-counts__reactions-count');
                  items.push({
                    kind: 'post',
                    post_urn: urn,
                    author_name: clean(authorEl ? authorEl.innerText : 'LinkedIn Member').slice(0, 120),
                    author_headline: clean(headEl ? headEl.innerText : '').slice(0, 180),
                    body: body.slice(0, 2500),
                    permalink: linkEl ? linkEl.href.split('?')[0] : (urn ? 'https://www.linkedin.com/feed/update/' + urn + '/' : ''),
                    likes_count: parseNum(likesEl ? likesEl.innerText : '0')
                  });
                  if (items.length >= lim) break;
                }
              }
              return { url: location.href, title: document.title, count: items.length, items };
            }
            """

            extracted = page.evaluate(js_extract, {"surface": surf, "limit": int(limit)}) or {}
            counts = {
                "posts": 0,
                "conversations": 0,
                "messages": 0,
                "connections": 0,
                "jobs": 0,
                "notifications": 0,
                "insights": 0,
                "profiles": 0,
            }
            active_thread_id = ""
            for item in extracted.get("items") or []:
                kind = item.get("kind")
                if kind == "conversation":
                    conv = self.vault.upsert_conversation(
                        account_id=account_id,
                        external_thread_id=str(item.get("thread_url") or "")[:120],
                        title=str(item.get("title") or "LinkedIn Thread")[:160],
                        last_snippet=str(item.get("snippet") or "")[:280],
                        last_message_at=str(item.get("timestamp") or ""),
                        thread_url=str(item.get("thread_url") or ""),
                        source="twin_bridge",
                    )
                    active_thread_id = conv["conversation_id"]
                    counts["conversations"] += 1
                elif kind == "message":
                    conv_id = active_thread_id or self.vault.upsert_conversation(
                        account_id=account_id,
                        external_thread_id=str(item.get("thread_url") or cur_url)[:120],
                        title=str(item.get("sender") or "Active Thread"),
                        thread_url=str(item.get("thread_url") or cur_url),
                    )["conversation_id"]
                    self.vault.upsert_message(
                        conversation_id=conv_id,
                        account_id=account_id,
                        sender_name=str(item.get("sender") or "Participant"),
                        body=str(item.get("body") or ""),
                        sent_at=str(item.get("sent_at") or ""),
                        source="twin_bridge",
                    )
                    counts["messages"] += 1
                elif kind == "connection":
                    self.vault.upsert_connection(
                        account_id=account_id,
                        full_name=str(item.get("full_name") or ""),
                        position=str(item.get("position") or ""),
                        profile_url=str(item.get("profile_url") or ""),
                        connected_on=str(item.get("connected_on") or ""),
                        status=str(item.get("status") or "connected"),
                        source="twin_bridge",
                    )
                    counts["connections"] += 1
                elif kind == "job":
                    self.vault.upsert_job(
                        account_id=account_id,
                        title=str(item.get("title") or ""),
                        company=str(item.get("company") or ""),
                        location=str(item.get("location") or ""),
                        job_url=str(item.get("job_url") or ""),
                        status="discovered",
                        source="twin_bridge",
                    )
                    counts["jobs"] += 1
                elif kind == "notification":
                    self.vault.upsert_notification(
                        account_id=account_id,
                        body=str(item.get("body") or ""),
                        target_url=str(item.get("target_url") or ""),
                        is_read=bool(item.get("is_read", False)),
                        source="twin_bridge",
                    )
                    counts["notifications"] += 1
                elif kind == "insight":
                    self.vault.record_insight(
                        account_id=account_id,
                        surface="analytics",
                        metric_name=str(item.get("metric_name") or "metric"),
                        metric_value=float(item.get("metric_value") or 0),
                    )
                    counts["insights"] += 1
                elif kind == "profile":
                    self.vault.upsert_profile(
                        profile_url=str(item.get("profile_url") or cur_url),
                        profile_type=str(item.get("profile_type") or "member"),
                        full_name=str(item.get("full_name") or ""),
                        headline=str(item.get("headline") or ""),
                        location=str(item.get("location") or ""),
                        about=str(item.get("about") or ""),
                        source="twin_bridge",
                    )
                    counts["profiles"] += 1
                elif kind == "post":
                    self.vault.upsert_post(
                        account_id=account_id,
                        surface=surf if surf in ("feed", "posts", "company_pages") else "feed",
                        post_urn=str(item.get("post_urn") or ""),
                        author_name=str(item.get("author_name") or ""),
                        author_headline=str(item.get("author_headline") or ""),
                        body=str(item.get("body") or ""),
                        permalink=str(item.get("permalink") or ""),
                        likes_count=int(item.get("likes_count") or 0),
                        source="twin_bridge",
                    )
                    counts["posts"] += 1

            self.vault.mark_account_synced(account_id)
            self.vault.record_audit(
                action="sync_linkedin_surface",
                surface=surf,
                account_id=account_id,
                dry_run=False,
                status="ok",
                summary=f"Synced LinkedIn {surf} via TWiN's Bridge",
                details=counts,
            )
            return {
                "status": "synced",
                "connection_mode": "twin_bridge",
                "surface": surf,
                "account_id": account_id,
                "synced": {k: v for k, v in counts.items() if v > 0},
                "page_title": extracted.get("title", ""),
                "current_url": extracted.get("url", cur_url),
            }
        finally:
            self._release_bridge_page(page, keep_open=keep_open)

    def inspect_profile(
        self,
        profile_url_or_slug: str,
        *,
        browser_id: str | None = None,
        profile_directory: str | None = None,
    ) -> dict[str, Any]:
        """Inspect a LinkedIn member profile or Company Page via TWiN's Bridge and archive it locally."""
        url = _normalize_linkedin_url(profile_url_or_slug)
        surface = "company_pages" if "/company/" in url.lower() else "profile"
        return self.sync_surface(
            surface="profile",
            target_url=url,
            browser_id=browser_id,
            profile_directory=profile_directory,
        )

    # ── Dry-Run-Gated Outbound Actions (Posts, Scheduled, Videos, Articles, DMs, Comments) ──

    def _open_post_composer(self, page: Any) -> bool:
        start_selectors = (
            'button.share-box-feed-entry__trigger',
            'button[aria-label*="Start a post"]',
            'button:has-text("Start a post")',
        )
        for sel in start_selectors:
            loc = page.locator(sel).first
            if loc.count() > 0:
                loc.click()
                page.wait_for_timeout(900)
                return True
        return False

    def _fill_post_editor(self, page: Any, body: str) -> bool:
        editor_selectors = (
            'div.ql-editor[contenteditable="true"]',
            'div[role="textbox"][contenteditable="true"]',
        )
        for sel in editor_selectors:
            loc = page.locator(sel).first
            if loc.count() > 0:
                loc.click()
                loc.fill(body)
                return True
        return False

    def _drive_native_schedule_picker(self, page: Any, sched: dict[str, Any]) -> dict[str, Any]:
        """Drive LinkedIn's built-in Schedule for Later dialog (clock icon -> date/time -> Next -> Schedule)."""
        clock_selectors = (
            'button[aria-label*="Schedule"]',
            'button.share-actions__scheduled-post-btn',
            'button[data-test-schedule-post-button]',
        )
        opened = False
        for sel in clock_selectors:
            loc = page.locator(sel).first
            if loc.count() > 0:
                loc.click()
                page.wait_for_timeout(700)
                opened = True
                break
        if not opened:
            return {
                "scheduled": False,
                "reason": "schedule_button_not_found",
                "message": "Could not locate LinkedIn's Schedule clock button in the post composer.",
            }

        filled_info = page.evaluate(
            """
            (arg) => {
              const setVal = (el, val) => {
                if (!el) return false;
                el.focus();
                const proto = el.tagName === 'SELECT' ? HTMLSelectElement.prototype : HTMLInputElement.prototype;
                const desc = Object.getOwnPropertyDescriptor(proto, 'value');
                if (desc && desc.set) desc.set.call(el, val);
                else el.value = val;
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
                el.dispatchEvent(new Event('blur', { bubbles: true }));
                return true;
              };
              const dateEl =
                document.querySelector('input[id*="scheduled-date"], input[name*="date"], input[aria-label*="Date"], input[type="date"]');
              const timeEl =
                document.querySelector('input[id*="scheduled-time"], input[name*="time"], input[aria-label*="Time"], input[type="time"], select[aria-label*="Time"]');
              let dateOk = false;
              let timeOk = false;
              if (dateEl) {
                dateOk = setVal(dateEl, dateEl.type === 'date' ? arg.date_iso : arg.date_us);
              }
              if (timeEl) {
                timeOk = setVal(timeEl, timeEl.type === 'time' ? arg.time_24h : arg.time_12h);
              }
              return { dateOk, timeOk };
            }
            """,
            sched,
        ) or {}
        page.wait_for_timeout(500)

        # Click Next inside Schedule modal to return to main composer with Schedule button armed
        for sel in ('button[aria-label="Next"]', 'button.share-box-footer__primary-btn', 'button.artdeco-button--primary'):
            loc = page.locator(sel).last
            if loc.count() > 0 and loc.is_enabled():
                loc.click()
                page.wait_for_timeout(700)
                break

        # Final Schedule submit button
        for sel in ('button.share-actions__primary-action', 'button[aria-label="Schedule"]'):
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_enabled():
                loc.click()
                page.wait_for_timeout(800)
                return {"scheduled": True, "picker": filled_info}

        return {
            "scheduled": False,
            "reason": "schedule_submit_not_enabled",
            "picker": filled_info,
            "message": "Filled LinkedIn's schedule date/time picker, awaiting final Schedule click in Chrome.",
        }

    def publish_browser_post(
        self,
        *,
        body: str,
        visibility: str = "ANYONE",
        media_paths: list[str] | None = None,
        company_page_url: str = "",
        schedule_at: str = "",
        schedule_mode: str = "native",
        dry_run: bool = True,
        confirm: bool = False,
        browser_id: str | None = None,
        profile_directory: str | None = None,
    ) -> dict[str, Any]:
        """Dry-run-gated live LinkedIn post publisher via TWiN's Bridge (supports immediate or delayed/scheduled posts)."""
        surface = "company_pages" if company_page_url else "posts"
        pol = self._policy()
        pol.assert_mutation_allowed(
            "publish_linkedin_post",
            surface=surface,
            dry_run=dry_run,
            confirm=confirm,
        )
        eff_sched_mode = (schedule_mode or "native").strip().lower()
        if eff_sched_mode not in ("native", "local_queue"):
            raise ValueError("schedule_mode must be 'native' or 'local_queue'.")
        sched_info = parse_schedule_datetime(schedule_at) if str(schedule_at or "").strip() else None

        clean_media = [str(Path(p).expanduser().resolve()) for p in (media_paths or []) if str(p).strip()]
        validated_media = [
            validate_media_file(p, allowed_exts=_IMAGE_EXTS + _VIDEO_EXTS + (".pdf",), max_mb=5120.0, label="media")
            for p in clean_media
        ]
        if dry_run:
            draft = self.vault.save_draft(
                surface=surface,
                kind="scheduled_post" if sched_info else "post",
                target_id=company_page_url or "personal_feed",
                target_label=company_page_url or "Personal LinkedIn Feed",
                body=body,
                media_paths=clean_media,
                visibility=visibility,
                scheduled_for=(sched_info or {}).get("iso_utc", ""),
                status="previewed",
            )
            self.vault.record_audit(
                action="publish_linkedin_post",
                surface=surface,
                dry_run=True,
                status="preview",
                summary=f"Staged LinkedIn {'scheduled ' if sched_info else ''}post preview ({len(body)} chars, {len(clean_media)} media)",
            )
            return {
                "status": "dry_run_preview",
                "requires_confirmation": True,
                "draft_id": draft["draft_id"],
                "preview": {
                    "target": company_page_url or "Personal LinkedIn Feed",
                    "visibility": visibility,
                    "body": body,
                    "media": validated_media,
                    "char_count": len(body),
                    "schedule": sched_info,
                    "schedule_mode": eff_sched_mode if sched_info else None,
                },
                "instruction": "Review the exact LinkedIn post text, visibility, media, and schedule time, then re-call with dry_run=False, confirm=True.",
            }

        if sched_info and eff_sched_mode == "local_queue":
            entry = self.vault.add_scheduled_post(
                kind="post",
                schedule_mode="local_queue",
                scheduled_for=sched_info["iso_utc"],
                body=body,
                media_paths=clean_media,
                visibility=visibility,
                company_page_url=company_page_url,
                status="scheduled",
            )
            self.vault.record_audit(
                action="schedule_linkedin_post_local",
                surface=surface,
                dry_run=False,
                status="scheduled",
                summary=f"Queued local delayed LinkedIn post for {sched_info['iso_local']}",
            )
            return {
                "status": "scheduled_local_queue",
                "schedule_id": entry["schedule_id"],
                "scheduled_for": sched_info,
                "entry": entry,
                "instruction": "Call manage_scheduled_posts(action='run_due') or `roshi-linkedin-cli schedule run-due` when due.",
            }

        target_url = company_page_url or "https://www.linkedin.com/feed/"
        page: Any = None
        keep_open = False
        try:
            _client, page, _session = self._open_bridge_page(
                target_url,
                surface_label="Post Composer",
                browser_id=browser_id,
                profile_directory=profile_directory,
                status_text="Scheduling LinkedIn post…" if sched_info else "Publishing LinkedIn post…",
                activate=False,
                navigate_if_different=True,
            )
            if _is_login_or_checkpoint(page.url):
                keep_open = True
                return {"status": "needs_user_login", "current_url": page.url}

            opened_modal = self._open_post_composer(page)
            if not self._fill_post_editor(page, body):
                return {
                    "status": "composer_not_found",
                    "opened_modal": opened_modal,
                    "message": "Opened LinkedIn, but could not locate the active post editor. Open the post composer in Chrome and retry.",
                }

            if clean_media:
                file_loc = page.locator('input[type="file"]').first
                if file_loc.count() > 0:
                    file_loc.set_input_files(clean_media)
                    page.wait_for_timeout(2000)

            if sched_info:
                sched_res = self._drive_native_schedule_picker(page, sched_info)
                if not sched_res.get("scheduled"):
                    keep_open = True
                    return {
                        "status": "filled_awaiting_schedule",
                        "schedule": sched_info,
                        "details": sched_res,
                    }
                entry = self.vault.add_scheduled_post(
                    kind="post",
                    schedule_mode="native",
                    scheduled_for=sched_info["iso_utc"],
                    body=body,
                    media_paths=clean_media,
                    visibility=visibility,
                    company_page_url=company_page_url,
                    status="scheduled_on_linkedin",
                )
                self.vault.record_audit(
                    action="schedule_linkedin_post_native",
                    surface=surface,
                    dry_run=False,
                    status="scheduled",
                    summary=f"Scheduled LinkedIn post natively for {sched_info['iso_local']}",
                )
                return {
                    "status": "scheduled",
                    "schedule_mode": "native",
                    "connection_mode": "twin_bridge",
                    "schedule_id": entry["schedule_id"],
                    "scheduled_for": sched_info,
                }

            submit_selectors = (
                'button.share-actions__primary-action',
                'button[aria-label="Post"]',
            )
            submitted = False
            for sel in submit_selectors:
                loc = page.locator(sel).first
                if loc.count() > 0 and loc.is_enabled():
                    loc.click()
                    submitted = True
                    break

            if not submitted:
                keep_open = True
                return {
                    "status": "filled_awaiting_submit",
                    "message": "Filled the LinkedIn post editor cleanly, but the Post button was not enabled yet. Review and click Post in Chrome.",
                }

            post = self.vault.upsert_post(
                surface=surface,
                author_name="Me",
                body=body,
                source="twin_bridge_published",
            )
            self.vault.record_audit(
                action="publish_linkedin_post",
                surface=surface,
                dry_run=False,
                status="published",
                summary=f"Published LinkedIn post ({len(body)} chars) via TWiN's Bridge",
            )
            return {
                "status": "published",
                "connection_mode": "twin_bridge",
                "post_id": post["post_id"],
                "visibility": visibility,
                "media_count": len(clean_media),
            }
        finally:
            self._release_bridge_page(page, keep_open=keep_open)

    def upload_video_post(
        self,
        *,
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
        browser_id: str | None = None,
        profile_directory: str | None = None,
    ) -> dict[str, Any]:
        """Dry-run-gated native LinkedIn video uploader via TWiN's Bridge (supports large files, .srt captions, thumbnail & scheduling)."""
        surface = "company_pages" if company_page_url else "posts"
        pol = self._policy()
        pol.assert_mutation_allowed(
            "upload_linkedin_video_post",
            surface=surface,
            dry_run=dry_run,
            confirm=confirm,
        )
        vid_meta = validate_media_file(video_path, allowed_exts=_VIDEO_EXTS, max_mb=5120.0, label="video")
        thumb_meta = (
            validate_media_file(thumbnail_path, allowed_exts=_IMAGE_EXTS, max_mb=20.0, label="thumbnail")
            if str(thumbnail_path or "").strip()
            else None
        )
        srt_meta = (
            validate_media_file(captions_srt_path, allowed_exts=_CAPTION_EXTS, max_mb=10.0, label="captions (.srt)")
            if str(captions_srt_path or "").strip()
            else None
        )
        eff_sched_mode = (schedule_mode or "native").strip().lower()
        if eff_sched_mode not in ("native", "local_queue"):
            raise ValueError("schedule_mode must be 'native' or 'local_queue'.")
        sched_info = parse_schedule_datetime(schedule_at) if str(schedule_at or "").strip() else None

        if dry_run:
            draft = self.vault.save_draft(
                surface=surface,
                kind="video_post",
                title=video_title or vid_meta["name"],
                target_id=company_page_url or "personal_feed",
                target_label=company_page_url or "Personal LinkedIn Feed",
                body=body,
                media_paths=[vid_meta["path"]]
                + ([thumb_meta["path"]] if thumb_meta else [])
                + ([srt_meta["path"]] if srt_meta else []),
                visibility=visibility,
                scheduled_for=(sched_info or {}).get("iso_utc", ""),
                status="previewed",
            )
            self.vault.record_audit(
                action="upload_linkedin_video_post",
                surface=surface,
                dry_run=True,
                status="preview",
                summary=f"Staged LinkedIn video post preview ({vid_meta['name']}, {vid_meta['size_mb']} MB)",
            )
            return {
                "status": "dry_run_preview",
                "requires_confirmation": True,
                "draft_id": draft["draft_id"],
                "preview": {
                    "target": company_page_url or "Personal LinkedIn Feed",
                    "visibility": visibility,
                    "video": vid_meta,
                    "video_title": video_title,
                    "thumbnail": thumb_meta,
                    "captions_srt": srt_meta,
                    "body": body,
                    "schedule": sched_info,
                    "schedule_mode": eff_sched_mode if sched_info else None,
                },
                "instruction": "Confirm exact video file, captions/thumbnail, commentary, and schedule time, then re-call with dry_run=False, confirm=True.",
            }

        if sched_info and eff_sched_mode == "local_queue":
            entry = self.vault.add_scheduled_post(
                kind="video_post",
                schedule_mode="local_queue",
                scheduled_for=sched_info["iso_utc"],
                title=video_title,
                body=body,
                media_paths=[vid_meta["path"]],
                extra={
                    "video_path": vid_meta["path"],
                    "video_title": video_title,
                    "thumbnail_path": thumb_meta["path"] if thumb_meta else "",
                    "captions_srt_path": srt_meta["path"] if srt_meta else "",
                },
                visibility=visibility,
                company_page_url=company_page_url,
                status="scheduled",
            )
            return {
                "status": "scheduled_local_queue",
                "schedule_id": entry["schedule_id"],
                "scheduled_for": sched_info,
                "entry": entry,
            }

        target_url = company_page_url or "https://www.linkedin.com/feed/"
        page: Any = None
        keep_open = False
        try:
            _client, page, _session = self._open_bridge_page(
                target_url,
                surface_label="Video Uploader",
                browser_id=browser_id,
                profile_directory=profile_directory,
                status_text=f"Uploading video ({vid_meta['size_mb']} MB)…",
                activate=False,
                navigate_if_different=True,
            )
            if _is_login_or_checkpoint(page.url):
                keep_open = True
                return {"status": "needs_user_login", "current_url": page.url}

            self._open_post_composer(page)

            # Open LinkedIn's Video / Media attachment dialog
            for sel in (
                'button[aria-label*="Add a video"]',
                'button[aria-label*="Add media"]',
                'button[aria-label*="Video"]',
            ):
                loc = page.locator(sel).first
                if loc.count() > 0:
                    loc.click()
                    page.wait_for_timeout(800)
                    break

            file_input = page.locator('input[type="file"][accept*="video"], input[type="file"]').first
            if file_input.count() == 0:
                return {
                    "status": "video_input_not_found",
                    "message": "Could not locate LinkedIn's video file input. Open the Media/Video picker in Chrome and retry.",
                }
            # Uses TWiN's Bridge cdp.set_file_input_files (supports large video files >50 MB cleanly!)
            file_input.set_input_files([vid_meta["path"]])

            # Wait for LinkedIn's video upload & transcoding to enable Next/Done
            deadline = time.monotonic() + max(15, int(upload_timeout_sec))
            done_clicked = False
            while time.monotonic() < deadline:
                page.wait_for_timeout(1200)
                # Attach optional thumbnail / captions / title inside LinkedIn's video edit modal if visible
                if video_title:
                    title_loc = page.locator('input[placeholder*="title" i], input[aria-label*="Video title" i]').first
                    if title_loc.count() > 0:
                        try:
                            title_loc.fill(video_title)
                            video_title = ""
                        except Exception:
                            pass
                if srt_meta:
                    srt_loc = page.locator('input[type="file"][accept*=".srt" i], input[type="file"][accept*="subrip" i]').first
                    if srt_loc.count() > 0:
                        try:
                            srt_loc.set_input_files([srt_meta["path"]])
                            srt_meta = None
                        except Exception:
                            pass
                if thumb_meta:
                    th_loc = page.locator('input[type="file"][accept*="image" i]').last
                    if th_loc.count() > 0:
                        try:
                            th_loc.set_input_files([thumb_meta["path"]])
                            thumb_meta = None
                        except Exception:
                            pass

                for done_sel in (
                    'button[aria-label="Next"]',
                    'button[aria-label="Done"]',
                    'button.share-box-footer__primary-btn',
                ):
                    dloc = page.locator(done_sel).last
                    if dloc.count() > 0 and dloc.is_enabled():
                        dloc.click()
                        page.wait_for_timeout(900)
                        done_clicked = True
                        break
                if done_clicked:
                    break

            if not done_clicked:
                return {
                    "status": "upload_timeout",
                    "video": vid_meta,
                    "message": f"Video attached, but LinkedIn's upload/Next button did not become ready within {upload_timeout_sec}s. Check Chrome.",
                }

            if body:
                self._fill_post_editor(page, body)

            if sched_info:
                sched_res = self._drive_native_schedule_picker(page, sched_info)
                if not sched_res.get("scheduled"):
                    keep_open = True
                    return {"status": "video_ready_awaiting_schedule", "schedule": sched_info, "details": sched_res}
                entry = self.vault.add_scheduled_post(
                    kind="video_post",
                    schedule_mode="native",
                    scheduled_for=sched_info["iso_utc"],
                    title=vid_meta["name"],
                    body=body,
                    media_paths=[vid_meta["path"]],
                    visibility=visibility,
                    company_page_url=company_page_url,
                    status="scheduled_on_linkedin",
                )
                return {
                    "status": "scheduled",
                    "schedule_mode": "native",
                    "connection_mode": "twin_bridge",
                    "schedule_id": entry["schedule_id"],
                    "video": vid_meta,
                    "scheduled_for": sched_info,
                }

            submitted = False
            for sel in ('button.share-actions__primary-action', 'button[aria-label="Post"]'):
                loc = page.locator(sel).first
                if loc.count() > 0 and loc.is_enabled():
                    loc.click()
                    submitted = True
                    break
            if not submitted:
                keep_open = True
                return {
                    "status": "video_ready_awaiting_submit",
                    "video": vid_meta,
                    "message": "Video uploaded and commentary filled, awaiting final Post click in Chrome.",
                }

            post = self.vault.upsert_post(
                surface=surface,
                post_type="video",
                author_name="Me",
                body=body or vid_meta["name"],
                media_urls=[vid_meta["path"]],
                source="twin_bridge_video",
            )
            self.vault.record_audit(
                action="upload_linkedin_video_post",
                surface=surface,
                dry_run=False,
                status="published",
                summary=f"Published LinkedIn video post ({vid_meta['name']}, {vid_meta['size_mb']} MB)",
            )
            return {
                "status": "published",
                "connection_mode": "twin_bridge",
                "post_id": post["post_id"],
                "video": vid_meta,
            }
        finally:
            self._release_bridge_page(page, keep_open=keep_open)

    def publish_article(
        self,
        *,
        title: str,
        body_markdown: str,
        cover_image_path: str = "",
        newsletter_name: str = "",
        publish_commentary: str = "",
        save_as_linkedin_draft: bool = True,
        dry_run: bool = True,
        confirm: bool = False,
        browser_id: str | None = None,
        profile_directory: str | None = None,
    ) -> dict[str, Any]:
        """Dry-run-gated long-form LinkedIn Article & Newsletter publisher via TWiN's Bridge (`/article/new/`)."""
        if not str(title or "").strip():
            raise ValueError("Article title is required.")
        if not str(body_markdown or "").strip():
            raise ValueError("Article body_markdown is required.")
        pol = self._policy()
        pol.assert_mutation_allowed(
            "publish_linkedin_article",
            surface="posts",
            dry_run=dry_run,
            confirm=confirm,
        )
        cover_meta = (
            validate_media_file(cover_image_path, allowed_exts=_IMAGE_EXTS, max_mb=20.0, label="cover image")
            if str(cover_image_path or "").strip()
            else None
        )
        rendered_html = markdown_to_linkedin_article_html(body_markdown)
        word_count = len(re.findall(r"\b\w+\b", body_markdown))
        read_minutes = max(1, round(word_count / 220))

        if dry_run:
            draft = self.vault.save_draft(
                surface="posts",
                kind="article",
                title=title.strip(),
                target_id=newsletter_name or "linkedin_article",
                target_label=newsletter_name or "LinkedIn Article",
                body=body_markdown,
                media_paths=[cover_meta["path"]] if cover_meta else [],
                status="previewed",
            )
            self.vault.record_audit(
                action="publish_linkedin_article",
                surface="posts",
                dry_run=True,
                status="preview",
                summary=f"Staged LinkedIn article preview: {title.strip()[:80]} ({word_count} words)",
            )
            return {
                "status": "dry_run_preview",
                "requires_confirmation": True,
                "draft_id": draft["draft_id"],
                "preview": {
                    "title": title.strip(),
                    "newsletter_name": newsletter_name,
                    "save_as_linkedin_draft": bool(save_as_linkedin_draft),
                    "cover_image": cover_meta,
                    "word_count": word_count,
                    "estimated_read_minutes": read_minutes,
                    "rendered_html_preview": rendered_html[:1500],
                    "publish_commentary": publish_commentary,
                },
                "instruction": (
                    "Review the article title, cover image, and formatted content, then re-call with "
                    "dry_run=False, confirm=True (leave save_as_linkedin_draft=True to save a LinkedIn draft first, "
                    "or set save_as_linkedin_draft=False to publish immediately)."
                ),
            }

        page: Any = None
        keep_open = False
        try:
            _client, page, _session = self._open_bridge_page(
                "https://www.linkedin.com/article/new/",
                surface_label="Article Editor",
                browser_id=browser_id,
                profile_directory=profile_directory,
                status_text="Composing LinkedIn Article…",
                activate=False,
                navigate_if_different=True,
            )
            if _is_login_or_checkpoint(page.url):
                keep_open = True
                return {"status": "needs_user_login", "current_url": page.url}
            page.wait_for_timeout(1500)

            # Optional Newsletter selector
            if newsletter_name.strip():
                page.evaluate(
                    """
                    (nlName) => {
                      const target = String(nlName || '').toLowerCase();
                      const btns = Array.from(document.querySelectorAll('button, [role="menuitem"], [role="option"]'));
                      const match = btns.find(b => (b.innerText || '').toLowerCase().includes(target));
                      if (match) match.click();
                    }
                    """,
                    newsletter_name,
                )

            # Optional Cover Image upload
            if cover_meta:
                cover_input = page.locator('input[type="file"][accept*="image" i], input[type="file"]').first
                if cover_input.count() > 0:
                    cover_input.set_input_files([cover_meta["path"]])
                    page.wait_for_timeout(2000)

            # Fill Headline + Rich HTML Body inside LinkedIn's ProseMirror/Article editor
            injected = page.evaluate(
                """
                (arg) => {
                  const titleEl =
                    document.querySelector('textarea[placeholder*="Title" i], h1[contenteditable="true"], .article-editor-headline textarea, [data-test-article-headline]');
                  let titleOk = false;
                  if (titleEl) {
                    titleEl.focus();
                    if (titleEl.tagName === 'TEXTAREA' || titleEl.tagName === 'INPUT') {
                      const proto = titleEl.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
                      const desc = Object.getOwnPropertyDescriptor(proto, 'value');
                      if (desc && desc.set) desc.set.call(titleEl, arg.title);
                      else titleEl.value = arg.title;
                    } else {
                      titleEl.innerText = arg.title;
                    }
                    titleEl.dispatchEvent(new Event('input', { bubbles: true }));
                    titleEl.dispatchEvent(new Event('change', { bubbles: true }));
                    titleOk = true;
                  }
                  const bodyEl =
                    document.querySelector('.ProseMirror[contenteditable="true"], div.article-editor-content [contenteditable="true"], div[role="textbox"][contenteditable="true"]');
                  let bodyOk = false;
                  if (bodyEl) {
                    bodyEl.focus();
                    bodyEl.innerHTML = arg.html;
                    bodyEl.dispatchEvent(new InputEvent('input', { bubbles: true, inputType: 'insertFromPaste' }));
                    bodyOk = true;
                  }
                  return { titleOk, bodyOk, url: location.href };
                }
                """,
                {"title": title.strip(), "html": rendered_html},
            ) or {}

            if not injected.get("titleOk") and not injected.get("bodyOk"):
                return {
                    "status": "article_editor_not_found",
                    "current_url": page.url,
                    "message": "Opened LinkedIn Article Editor, but could not detect the headline/body inputs. Ensure the author dialog is dismissed in Chrome and retry.",
                }

            page.wait_for_timeout(1500)
            if save_as_linkedin_draft:
                post = self.vault.upsert_post(
                    surface="posts",
                    post_type="article_draft",
                    author_name="Me",
                    author_headline=title.strip(),
                    body=body_markdown,
                    permalink=page.url,
                    source="twin_bridge_article_draft",
                )
                self.vault.record_audit(
                    action="publish_linkedin_article",
                    surface="posts",
                    dry_run=False,
                    status="saved_as_linkedin_draft",
                    summary=f"Saved LinkedIn Article draft: {title.strip()[:80]}",
                )
                return {
                    "status": "saved_as_linkedin_draft",
                    "connection_mode": "twin_bridge",
                    "post_id": post["post_id"],
                    "article_url": page.url,
                    "title": title.strip(),
                    "word_count": word_count,
                    "injected": injected,
                }

            # Live publish: click Next -> optional commentary -> Publish
            for sel in ('button[aria-label="Next"]', 'button:has-text("Next")', 'button.article-editor-nav__publish-btn'):
                loc = page.locator(sel).first
                if loc.count() > 0 and loc.is_enabled():
                    loc.click()
                    page.wait_for_timeout(1000)
                    break

            if publish_commentary.strip():
                self._fill_post_editor(page, publish_commentary.strip())
                page.wait_for_timeout(400)

            published = False
            for sel in ('button[aria-label="Publish"]', 'button:has-text("Publish")', 'button.share-actions__primary-action'):
                loc = page.locator(sel).last
                if loc.count() > 0 and loc.is_enabled():
                    loc.click()
                    page.wait_for_timeout(1200)
                    published = True
                    break

            if not published:
                keep_open = True
                return {
                    "status": "article_ready_awaiting_publish",
                    "article_url": page.url,
                    "title": title.strip(),
                    "message": "Article content injected cleanly, awaiting final Publish click in Chrome.",
                }

            post = self.vault.upsert_post(
                surface="posts",
                post_type="article",
                author_name="Me",
                author_headline=title.strip(),
                body=body_markdown,
                permalink=page.url,
                source="twin_bridge_article",
            )
            self.vault.record_audit(
                action="publish_linkedin_article",
                surface="posts",
                dry_run=False,
                status="published",
                summary=f"Published LinkedIn Article: {title.strip()[:80]}",
            )
            return {
                "status": "published",
                "connection_mode": "twin_bridge",
                "post_id": post["post_id"],
                "article_url": page.url,
                "title": title.strip(),
                "word_count": word_count,
            }
        finally:
            self._release_bridge_page(page, keep_open=keep_open)

    def run_due_scheduled_posts(self, *, dry_run: bool = False) -> dict[str, Any]:
        """Publish any due entries from the local delayed-post queue via TWiN's Bridge."""
        due = self.vault.get_due_scheduled_posts()
        if dry_run or not due:
            return {"due_count": len(due), "due": due, "executed": []}

        executed: list[dict[str, Any]] = []
        for item in due:
            sid = item["schedule_id"]
            try:
                if item.get("kind") == "video_post":
                    extra = item.get("extra") or {}
                    res = self.upload_video_post(
                        video_path=str(extra.get("video_path") or (item.get("media_paths") or [""])[0]),
                        body=item.get("body", ""),
                        video_title=str(extra.get("video_title") or item.get("title") or ""),
                        thumbnail_path=str(extra.get("thumbnail_path") or ""),
                        captions_srt_path=str(extra.get("captions_srt_path") or ""),
                        visibility=item.get("visibility") or "ANYONE",
                        company_page_url=item.get("company_page_url") or "",
                        dry_run=False,
                        confirm=True,
                    )
                else:
                    res = self.publish_browser_post(
                        body=item.get("body", ""),
                        visibility=item.get("visibility") or "ANYONE",
                        media_paths=item.get("media_paths") or [],
                        company_page_url=item.get("company_page_url") or "",
                        dry_run=False,
                        confirm=True,
                    )
                new_status = "published" if res.get("status") == "published" else "needs_attention"
                self.vault.update_scheduled_post_status(sid, new_status, result=res)
                executed.append({"schedule_id": sid, "status": new_status, "result": res})
            except Exception as exc:
                self.vault.update_scheduled_post_status(sid, "failed", result={"error": str(exc)})
                executed.append({"schedule_id": sid, "status": "failed", "error": str(exc)})
        return {"due_count": len(due), "executed": executed}

    def send_browser_message(
        self,
        *,
        recipient_or_thread: str,
        body: str,
        dry_run: bool = True,
        confirm: bool = False,
        browser_id: str | None = None,
        profile_directory: str | None = None,
    ) -> dict[str, Any]:
        """Dry-run-gated LinkedIn Messaging sender via TWiN's Bridge."""
        pol = self._policy()
        pol.assert_mutation_allowed(
            "send_linkedin_message",
            surface="messaging",
            dry_run=dry_run,
            confirm=confirm,
            contact=recipient_or_thread,
            thread_id=recipient_or_thread,
        )
        if dry_run:
            draft = self.vault.save_draft(
                surface="messaging",
                kind="message",
                target_id=recipient_or_thread,
                target_label=recipient_or_thread,
                body=body,
                status="previewed",
            )
            self.vault.record_audit(
                action="send_linkedin_message",
                surface="messaging",
                dry_run=True,
                status="preview",
                summary=f"Staged LinkedIn DM preview to {recipient_or_thread}",
            )
            return {
                "status": "dry_run_preview",
                "requires_confirmation": True,
                "draft_id": draft["draft_id"],
                "preview": {"recipient_or_thread": recipient_or_thread, "body": body},
                "instruction": "Confirm exact LinkedIn recipient/thread and message text, then re-call with dry_run=False, confirm=True.",
            }

        target_url = (
            recipient_or_thread
            if recipient_or_thread.startswith("http")
            else "https://www.linkedin.com/messaging/"
        )
        page: Any = None
        keep_open = False
        try:
            _client, page, _session = self._open_bridge_page(
                target_url,
                surface_label="Messaging",
                browser_id=browser_id,
                profile_directory=profile_directory,
                status_text="Sending LinkedIn message…",
                activate=False,
                navigate_if_different=True,
            )
            if _is_login_or_checkpoint(page.url):
                keep_open = True
                return {"status": "needs_user_login", "current_url": page.url}

            composer_selectors = (
                'div.msg-form__contenteditable[contenteditable="true"]',
                'div[role="textbox"][aria-label*="Write a message"]',
                'div[role="textbox"][contenteditable="true"]',
            )
            sent = False
            for sel in composer_selectors:
                loc = page.locator(sel).last
                if loc.count() > 0:
                    loc.click()
                    loc.fill(body)
                    send_btn = page.locator('button.msg-form__send-button, button[type="submit"].msg-form__send-btn').last
                    if send_btn.count() > 0 and send_btn.is_enabled():
                        send_btn.click()
                    else:
                        page.keyboard.press("Enter")
                    sent = True
                    break

            if not sent:
                return {
                    "status": "composer_not_found",
                    "message": "Opened LinkedIn Messaging, but could not locate an active message box. Open the target thread in Chrome and retry.",
                }

            self.vault.record_audit(
                action="send_linkedin_message",
                surface="messaging",
                dry_run=False,
                status="sent",
                summary=f"Sent LinkedIn message to {recipient_or_thread}",
            )
            return {
                "status": "sent",
                "connection_mode": "twin_bridge",
                "recipient_or_thread": recipient_or_thread,
            }
        finally:
            self._release_bridge_page(page, keep_open=keep_open)

    def comment_on_post(
        self,
        *,
        post_url: str,
        comment_text: str,
        dry_run: bool = True,
        confirm: bool = False,
        browser_id: str | None = None,
        profile_directory: str | None = None,
    ) -> dict[str, Any]:
        """Dry-run-gated LinkedIn post commenter via TWiN's Bridge."""
        pol = self._policy()
        pol.assert_mutation_allowed(
            "comment_on_linkedin_post",
            surface="posts",
            dry_run=dry_run,
            confirm=confirm,
        )
        if dry_run:
            draft = self.vault.save_draft(
                surface="posts",
                kind="comment",
                target_id=post_url,
                target_label=post_url,
                body=comment_text,
                status="previewed",
            )
            self.vault.record_audit(
                action="comment_on_linkedin_post",
                surface="posts",
                dry_run=True,
                status="preview",
                summary=f"Staged LinkedIn comment preview on {post_url}",
            )
            return {
                "status": "dry_run_preview",
                "requires_confirmation": True,
                "draft_id": draft["draft_id"],
                "preview": {"post_url": post_url, "comment_text": comment_text},
                "instruction": "Confirm exact post URL and comment text, then re-call with dry_run=False, confirm=True.",
            }

        page: Any = None
        keep_open = False
        try:
            _client, page, _session = self._open_bridge_page(
                post_url,
                surface_label="Comments",
                browser_id=browser_id,
                profile_directory=profile_directory,
                status_text="Posting comment…",
                activate=False,
                navigate_if_different=True,
            )
            if _is_login_or_checkpoint(page.url):
                keep_open = True
                return {"status": "needs_user_login", "current_url": page.url}

            comment_box = page.locator('div.comments-comment-box__form div[role="textbox"][contenteditable="true"], div.ql-editor[contenteditable="true"]').first
            if comment_box.count() == 0:
                return {
                    "status": "comment_box_not_found",
                    "post_url": post_url,
                    "message": "Could not find an open LinkedIn comment input on the target post.",
                }
            comment_box.click()
            comment_box.fill(comment_text)
            submit_btn = page.locator('button.comments-comment-box__submit-button, button.comments-comment-box__submit-button--cr').first
            if submit_btn.count() > 0 and submit_btn.is_enabled():
                submit_btn.click()
            else:
                keep_open = True
                return {
                    "status": "filled_awaiting_submit",
                    "post_url": post_url,
                    "message": "Filled comment box, awaiting manual Post click.",
                }

            self.vault.upsert_comment(post_url=post_url, author_name="Me", body=comment_text, source="twin_bridge")
            self.vault.record_audit(
                action="comment_on_linkedin_post",
                surface="posts",
                dry_run=False,
                status="commented",
                summary=f"Commented on LinkedIn post {post_url}",
            )
            return {"status": "commented", "post_url": post_url, "connection_mode": "twin_bridge"}
        finally:
            self._release_bridge_page(page, keep_open=keep_open)
