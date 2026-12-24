"""100% Local SHA-256 SQLite FTS5 Vault for Roshi's LinkedIn MCP.

Stored strictly outside source repositories at `<TWiN/Roshi-MCP>/linkedin/vault/linkedin_vault.db`.

Features:
  - Unified tables for `accounts`, `profiles`, `connections`, `conversations`, `messages`,
    `posts`, `comments`, `jobs`, `notifications`, `insights`, `drafts`, `watch_rules`,
    and `audit_log`.
  - Full-text SQLite FTS5 search (`fts_items`) across all LinkedIn entities.
  - Non-destructive chain-of-custody: preserves `original_text`, `edit_history_json`,
    `deleted_remotely_at`, and `content_sha256` digests.
  - Enforces `LinkedInPolicy` ignore lists and redaction rules on every read/search/export.
  - Produces SHA-256 verified archive bundles (`SUMMARY.md`, JSON, CSV, `MANIFEST_SHA256.json`).
"""

from __future__ import annotations

import csv
import datetime as dt
import hashlib
import json
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any

from .config import (
    ensure_private_dir,
    get_default_config_dir,
    get_default_exports_dir,
    get_default_vault_dir,
    tighten_file_permissions,
)
from .policy import LinkedInPolicy, load_policy
from .watch_delta import (
    compute_item_signature,
    compute_surface_signature,
    default_delta_snapshot_path,
    default_rule_meta_path,
    diff_delta_snapshots,
    load_delta_snapshots,
    load_rule_meta,
    make_auto_star_meta,
    maybe_register_emissary_cadence,
    maybe_star_conversation,
    save_delta_snapshots,
    save_rule_meta,
    should_unstar_for_rule,
)


def _now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _sha256_text(text: str) -> str:
    return hashlib.sha256(str(text or "").encode("utf-8", errors="replace")).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


class LinkedInVault:
    """Thread-safe local SQLite FTS5 archive for LinkedIn profiles, posts, messaging, network, jobs, and analytics."""

    def __init__(
        self,
        *,
        vault_dir: Path | None = None,
        config_dir: Path | None = None,
        exports_dir: Path | None = None,
        policy: LinkedInPolicy | None = None,
    ) -> None:
        self.vault_dir = ensure_private_dir(Path(vault_dir or get_default_vault_dir()))
        self.config_dir = ensure_private_dir(Path(config_dir or get_default_config_dir()))
        self.exports_dir = ensure_private_dir(Path(exports_dir or get_default_exports_dir()))
        self.db_path = self.vault_dir / "linkedin_vault.db"
        self._policy_override = policy
        self._lock = threading.RLock()
        self._init_db()

    def _policy(self) -> LinkedInPolicy:
        return self._policy_override if self._policy_override is not None else load_policy(self.config_dir)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    account_id TEXT PRIMARY KEY,
                    handle TEXT NOT NULL DEFAULT '',
                    display_name TEXT NOT NULL DEFAULT '',
                    headline TEXT NOT NULL DEFAULT '',
                    profile_url TEXT NOT NULL DEFAULT '',
                    account_type TEXT NOT NULL DEFAULT 'personal',
                    connection_mode TEXT NOT NULL DEFAULT 'twin_bridge',
                    browser_id TEXT NOT NULL DEFAULT 'chrome',
                    profile_directory TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'connected',
                    member_urn TEXT NOT NULL DEFAULT '',
                    organization_urn TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    last_synced_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS profiles (
                    profile_id TEXT PRIMARY KEY,
                    profile_url TEXT NOT NULL DEFAULT '',
                    profile_type TEXT NOT NULL DEFAULT 'member',
                    full_name TEXT NOT NULL DEFAULT '',
                    headline TEXT NOT NULL DEFAULT '',
                    company TEXT NOT NULL DEFAULT '',
                    location TEXT NOT NULL DEFAULT '',
                    about TEXT NOT NULL DEFAULT '',
                    followers_count INTEGER NOT NULL DEFAULT 0,
                    connections_count INTEGER NOT NULL DEFAULT 0,
                    degree TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'twin_bridge',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    content_sha256 TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS connections (
                    connection_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL DEFAULT '',
                    full_name TEXT NOT NULL DEFAULT '',
                    first_name TEXT NOT NULL DEFAULT '',
                    last_name TEXT NOT NULL DEFAULT '',
                    email TEXT NOT NULL DEFAULT '',
                    company TEXT NOT NULL DEFAULT '',
                    position TEXT NOT NULL DEFAULT '',
                    profile_url TEXT NOT NULL DEFAULT '',
                    connected_on TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'connected',
                    source TEXT NOT NULL DEFAULT 'twin_bridge',
                    content_sha256 TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS conversations (
                    conversation_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL DEFAULT '',
                    external_thread_id TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    participants_json TEXT NOT NULL DEFAULT '[]',
                    last_snippet TEXT NOT NULL DEFAULT '',
                    last_message_at TEXT NOT NULL DEFAULT '',
                    unread_count INTEGER NOT NULL DEFAULT 0,
                    thread_url TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'twin_bridge',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS messages (
                    message_id TEXT PRIMARY KEY,
                    conversation_id TEXT NOT NULL,
                    account_id TEXT NOT NULL DEFAULT '',
                    external_message_id TEXT NOT NULL DEFAULT '',
                    sender_name TEXT NOT NULL DEFAULT '',
                    sender_url TEXT NOT NULL DEFAULT '',
                    recipient_name TEXT NOT NULL DEFAULT '',
                    subject TEXT NOT NULL DEFAULT '',
                    body TEXT NOT NULL DEFAULT '',
                    original_text TEXT NOT NULL DEFAULT '',
                    edit_history_json TEXT NOT NULL DEFAULT '[]',
                    deleted_remotely_at TEXT NOT NULL DEFAULT '',
                    sent_at TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'twin_bridge',
                    content_sha256 TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS posts (
                    post_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL DEFAULT '',
                    surface TEXT NOT NULL DEFAULT 'feed',
                    post_type TEXT NOT NULL DEFAULT 'post',
                    post_urn TEXT NOT NULL DEFAULT '',
                    author_name TEXT NOT NULL DEFAULT '',
                    author_headline TEXT NOT NULL DEFAULT '',
                    author_url TEXT NOT NULL DEFAULT '',
                    body TEXT NOT NULL DEFAULT '',
                    original_text TEXT NOT NULL DEFAULT '',
                    edit_history_json TEXT NOT NULL DEFAULT '[]',
                    deleted_remotely_at TEXT NOT NULL DEFAULT '',
                    permalink TEXT NOT NULL DEFAULT '',
                    shared_url TEXT NOT NULL DEFAULT '',
                    media_urls_json TEXT NOT NULL DEFAULT '[]',
                    likes_count INTEGER NOT NULL DEFAULT 0,
                    comments_count INTEGER NOT NULL DEFAULT 0,
                    reposts_count INTEGER NOT NULL DEFAULT 0,
                    impressions_count INTEGER NOT NULL DEFAULT 0,
                    published_at TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'twin_bridge',
                    content_sha256 TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS comments (
                    comment_id TEXT PRIMARY KEY,
                    post_id TEXT NOT NULL DEFAULT '',
                    post_url TEXT NOT NULL DEFAULT '',
                    account_id TEXT NOT NULL DEFAULT '',
                    author_name TEXT NOT NULL DEFAULT '',
                    body TEXT NOT NULL DEFAULT '',
                    original_text TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'twin_bridge',
                    content_sha256 TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL DEFAULT '',
                    external_job_id TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    company TEXT NOT NULL DEFAULT '',
                    location TEXT NOT NULL DEFAULT '',
                    workplace_type TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'discovered',
                    job_url TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL DEFAULT '',
                    posted_at TEXT NOT NULL DEFAULT '',
                    applied_at TEXT NOT NULL DEFAULT '',
                    source TEXT NOT NULL DEFAULT 'twin_bridge',
                    content_sha256 TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS notifications (
                    notification_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT 'general',
                    actor_name TEXT NOT NULL DEFAULT '',
                    body TEXT NOT NULL DEFAULT '',
                    target_url TEXT NOT NULL DEFAULT '',
                    is_read INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'twin_bridge',
                    content_sha256 TEXT NOT NULL DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS insights (
                    insight_id TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL DEFAULT '',
                    surface TEXT NOT NULL DEFAULT 'analytics',
                    metric_name TEXT NOT NULL,
                    metric_value REAL NOT NULL DEFAULT 0,
                    period_label TEXT NOT NULL DEFAULT '',
                    details_json TEXT NOT NULL DEFAULT '{}',
                    captured_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS drafts (
                    draft_id TEXT PRIMARY KEY,
                    surface TEXT NOT NULL DEFAULT 'posts',
                    kind TEXT NOT NULL DEFAULT 'post',
                    target_id TEXT NOT NULL DEFAULT '',
                    target_label TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    body TEXT NOT NULL DEFAULT '',
                    media_paths_json TEXT NOT NULL DEFAULT '[]',
                    visibility TEXT NOT NULL DEFAULT 'ANYONE',
                    scheduled_for TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'draft',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS scheduled_posts (
                    schedule_id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL DEFAULT 'post',
                    schedule_mode TEXT NOT NULL DEFAULT 'native',
                    scheduled_for TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '',
                    body TEXT NOT NULL DEFAULT '',
                    media_paths_json TEXT NOT NULL DEFAULT '[]',
                    extra_json TEXT NOT NULL DEFAULT '{}',
                    visibility TEXT NOT NULL DEFAULT 'ANYONE',
                    company_page_url TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'scheduled',
                    result_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS watch_rules (
                    rule_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    surface TEXT NOT NULL DEFAULT 'all',
                    keyword TEXT NOT NULL DEFAULT '',
                    sender_filter TEXT NOT NULL DEFAULT '',
                    company_filter TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS audit_log (
                    audit_id TEXT PRIMARY KEY,
                    action TEXT NOT NULL,
                    surface TEXT NOT NULL DEFAULT '',
                    account_id TEXT NOT NULL DEFAULT '',
                    dry_run INTEGER NOT NULL DEFAULT 1,
                    status TEXT NOT NULL DEFAULT 'ok',
                    summary TEXT NOT NULL DEFAULT '',
                    details_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS fts_items USING fts5(
                    item_id UNINDEXED,
                    item_type UNINDEXED,
                    surface UNINDEXED,
                    account_id UNINDEXED,
                    author,
                    title,
                    body,
                    extra,
                    created_at UNINDEXED
                );
                """
            )
            tighten_file_permissions(self.db_path)

    def _upsert_fts(
        self,
        conn: sqlite3.Connection,
        *,
        item_id: str,
        item_type: str,
        surface: str,
        account_id: str,
        author: str,
        title: str,
        body: str,
        extra: str = "",
        created_at: str = "",
    ) -> None:
        conn.execute("DELETE FROM fts_items WHERE item_id = ? AND item_type = ?", (item_id, item_type))
        conn.execute(
            """
            INSERT INTO fts_items(item_id, item_type, surface, account_id, author, title, body, extra, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (item_id, item_type, surface, account_id, author, title, body, extra, created_at or _now_iso()),
        )

    # ── Accounts ─────────────────────────────────────────────────────────────

    def upsert_account(
        self,
        *,
        account_id: str | None = None,
        handle: str = "",
        display_name: str = "",
        headline: str = "",
        profile_url: str = "",
        account_type: str = "personal",
        connection_mode: str = "twin_bridge",
        browser_id: str = "chrome",
        profile_directory: str = "",
        status: str = "connected",
        member_urn: str = "",
        organization_urn: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = _now_iso()
        slug = (handle or profile_directory or display_name or "default").strip().lower().replace(" ", "_")
        aid = account_id or f"linkedin:{slug[:64]}"
        meta_json = json.dumps(metadata or {}, default=str)
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT created_at FROM accounts WHERE account_id = ?", (aid,)).fetchone()
            created = existing["created_at"] if existing else now
            conn.execute(
                """
                INSERT INTO accounts(
                    account_id, handle, display_name, headline, profile_url, account_type,
                    connection_mode, browser_id, profile_directory, status, member_urn,
                    organization_urn, metadata_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(account_id) DO UPDATE SET
                    handle = CASE WHEN excluded.handle != '' THEN excluded.handle ELSE accounts.handle END,
                    display_name = CASE WHEN excluded.display_name != '' THEN excluded.display_name ELSE accounts.display_name END,
                    headline = CASE WHEN excluded.headline != '' THEN excluded.headline ELSE accounts.headline END,
                    profile_url = CASE WHEN excluded.profile_url != '' THEN excluded.profile_url ELSE accounts.profile_url END,
                    account_type = excluded.account_type,
                    connection_mode = excluded.connection_mode,
                    browser_id = excluded.browser_id,
                    profile_directory = CASE WHEN excluded.profile_directory != '' THEN excluded.profile_directory ELSE accounts.profile_directory END,
                    status = excluded.status,
                    member_urn = CASE WHEN excluded.member_urn != '' THEN excluded.member_urn ELSE accounts.member_urn END,
                    organization_urn = CASE WHEN excluded.organization_urn != '' THEN excluded.organization_urn ELSE accounts.organization_urn END,
                    metadata_json = excluded.metadata_json,
                    updated_at = excluded.updated_at
                """,
                (
                    aid,
                    handle,
                    display_name or handle or aid,
                    headline,
                    profile_url,
                    account_type,
                    connection_mode,
                    browser_id,
                    profile_directory,
                    status,
                    member_urn,
                    organization_urn,
                    meta_json,
                    created,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM accounts WHERE account_id = ?", (aid,)).fetchone()
        return self._row_to_account(row)

    def _row_to_account(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
        except Exception:
            d["metadata"] = {}
        return d

    def list_accounts(self) -> list[dict[str, Any]]:
        pol = self._policy()
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM accounts ORDER BY updated_at DESC").fetchall()
        out = []
        for r in rows:
            acc = self._row_to_account(r)
            if not pol.is_ignored(account_id=acc["account_id"], contact=acc["display_name"]):
                out.append(acc)
        return out

    def mark_account_synced(self, account_id: str) -> None:
        now = _now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                "UPDATE accounts SET last_synced_at = ?, updated_at = ? WHERE account_id = ?",
                (now, now, account_id),
            )

    # ── Profiles ─────────────────────────────────────────────────────────────

    def upsert_profile(
        self,
        *,
        profile_url: str = "",
        profile_type: str = "member",
        full_name: str = "",
        headline: str = "",
        company: str = "",
        location: str = "",
        about: str = "",
        followers_count: int = 0,
        connections_count: int = 0,
        degree: str = "",
        source: str = "twin_bridge",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = _now_iso()
        key = profile_url.strip().rstrip("/").lower() or f"{profile_type}:{full_name.strip().lower()}"
        pid = f"prof_{_sha256_text(key)[:16]}"
        digest = _sha256_text(f"{profile_url}|{full_name}|{headline}|{company}|{about}")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO profiles(
                    profile_id, profile_url, profile_type, full_name, headline, company,
                    location, about, followers_count, connections_count, degree, source,
                    metadata_json, content_sha256, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(profile_id) DO UPDATE SET
                    profile_url = CASE WHEN excluded.profile_url != '' THEN excluded.profile_url ELSE profiles.profile_url END,
                    full_name = CASE WHEN excluded.full_name != '' THEN excluded.full_name ELSE profiles.full_name END,
                    headline = CASE WHEN excluded.headline != '' THEN excluded.headline ELSE profiles.headline END,
                    company = CASE WHEN excluded.company != '' THEN excluded.company ELSE profiles.company END,
                    location = CASE WHEN excluded.location != '' THEN excluded.location ELSE profiles.location END,
                    about = CASE WHEN excluded.about != '' THEN excluded.about ELSE profiles.about END,
                    followers_count = MAX(profiles.followers_count, excluded.followers_count),
                    connections_count = MAX(profiles.connections_count, excluded.connections_count),
                    degree = CASE WHEN excluded.degree != '' THEN excluded.degree ELSE profiles.degree END,
                    metadata_json = excluded.metadata_json,
                    content_sha256 = excluded.content_sha256,
                    updated_at = excluded.updated_at
                """,
                (
                    pid,
                    profile_url,
                    profile_type,
                    full_name,
                    headline,
                    company,
                    location,
                    about,
                    int(followers_count or 0),
                    int(connections_count or 0),
                    degree,
                    source,
                    json.dumps(metadata or {}, default=str),
                    digest,
                    now,
                    now,
                ),
            )
            self._upsert_fts(
                conn,
                item_id=pid,
                item_type="profile",
                surface="company_pages" if profile_type == "company" else "profile",
                account_id="",
                author=full_name,
                title=headline or company,
                body=about,
                extra=f"{company} {location} {profile_url}",
                created_at=now,
            )
            row = conn.execute("SELECT * FROM profiles WHERE profile_id = ?", (pid,)).fetchone()
        return self._redact_profile(dict(row))

    def _redact_profile(self, row: dict[str, Any]) -> dict[str, Any]:
        pol = self._policy()
        row["about"] = pol.redact_text(row.get("about", ""))
        row["headline"] = pol.redact_text(row.get("headline", ""))
        try:
            row["metadata"] = json.loads(row.pop("metadata_json", "{}") or "{}")
        except Exception:
            row["metadata"] = {}
        return row

    def list_profiles(self, *, profile_type: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        pol = self._policy()
        sql = "SELECT * FROM profiles"
        params: list[Any] = []
        if profile_type:
            sql += " WHERE profile_type = ?"
            params.append(profile_type)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, min(500, int(limit))))
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if pol.is_ignored(contact=d["full_name"], company=d["company"], text=d["about"]):
                continue
            out.append(self._redact_profile(d))
        return out

    # ── Connections ──────────────────────────────────────────────────────────

    def upsert_connection(
        self,
        *,
        account_id: str = "",
        full_name: str = "",
        first_name: str = "",
        last_name: str = "",
        email: str = "",
        company: str = "",
        position: str = "",
        profile_url: str = "",
        connected_on: str = "",
        status: str = "connected",
        source: str = "twin_bridge",
    ) -> dict[str, Any]:
        now = _now_iso()
        name = full_name.strip() or f"{first_name.strip()} {last_name.strip()}".strip()
        key = profile_url.strip().lower() or f"{name.lower()}|{company.strip().lower()}|{email.strip().lower()}"
        cid = f"conn_{_sha256_text(key)[:16]}"
        digest = _sha256_text(f"{name}|{email}|{company}|{position}|{profile_url}|{connected_on}")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO connections(
                    connection_id, account_id, full_name, first_name, last_name, email,
                    company, position, profile_url, connected_on, status, source,
                    content_sha256, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(connection_id) DO UPDATE SET
                    full_name = CASE WHEN excluded.full_name != '' THEN excluded.full_name ELSE connections.full_name END,
                    email = CASE WHEN excluded.email != '' THEN excluded.email ELSE connections.email END,
                    company = CASE WHEN excluded.company != '' THEN excluded.company ELSE connections.company END,
                    position = CASE WHEN excluded.position != '' THEN excluded.position ELSE connections.position END,
                    profile_url = CASE WHEN excluded.profile_url != '' THEN excluded.profile_url ELSE connections.profile_url END,
                    connected_on = CASE WHEN excluded.connected_on != '' THEN excluded.connected_on ELSE connections.connected_on END,
                    status = excluded.status,
                    content_sha256 = excluded.content_sha256,
                    updated_at = excluded.updated_at
                """,
                (
                    cid,
                    account_id,
                    name,
                    first_name.strip(),
                    last_name.strip(),
                    email.strip(),
                    company.strip(),
                    position.strip(),
                    profile_url.strip(),
                    connected_on.strip(),
                    status,
                    source,
                    digest,
                    now,
                    now,
                ),
            )
            self._upsert_fts(
                conn,
                item_id=cid,
                item_type="connection",
                surface="network",
                account_id=account_id,
                author=name,
                title=position,
                body=f"{name} — {position} at {company}".strip(),
                extra=f"{email} {profile_url} {connected_on}",
                created_at=connected_on or now,
            )
            row = conn.execute("SELECT * FROM connections WHERE connection_id = ?", (cid,)).fetchone()
        return dict(row)

    def list_connections(
        self,
        *,
        company: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        pol = self._policy()
        clauses: list[str] = []
        params: list[Any] = []
        if company:
            clauses.append("LOWER(company) LIKE ?")
            params.append(f"%{company.strip().lower()}%")
        if status:
            clauses.append("status = ?")
            params.append(status.strip().lower())
        sql = "SELECT * FROM connections"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, min(1000, int(limit))))
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if pol.is_ignored(account_id=d["account_id"], contact=d["full_name"], company=d["company"]):
                continue
            d["email"] = pol.redact_text(d["email"])
            out.append(d)
        return out

    # ── Conversations & Messages ─────────────────────────────────────────────

    def upsert_conversation(
        self,
        *,
        account_id: str = "",
        external_thread_id: str = "",
        title: str = "",
        participants: list[str] | None = None,
        last_snippet: str = "",
        last_message_at: str = "",
        unread_count: int = 0,
        thread_url: str = "",
        source: str = "twin_bridge",
    ) -> dict[str, Any]:
        now = _now_iso()
        key = external_thread_id.strip() or thread_url.strip() or f"{account_id}:{title.strip().lower()}"
        cid = f"thr_{_sha256_text(key)[:16]}"
        part_json = json.dumps(participants or [], default=str)
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO conversations(
                    conversation_id, account_id, external_thread_id, title, participants_json,
                    last_snippet, last_message_at, unread_count, thread_url, source, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(conversation_id) DO UPDATE SET
                    title = CASE WHEN excluded.title != '' THEN excluded.title ELSE conversations.title END,
                    participants_json = CASE WHEN excluded.participants_json != '[]' THEN excluded.participants_json ELSE conversations.participants_json END,
                    last_snippet = CASE WHEN excluded.last_snippet != '' THEN excluded.last_snippet ELSE conversations.last_snippet END,
                    last_message_at = CASE WHEN excluded.last_message_at != '' THEN excluded.last_message_at ELSE conversations.last_message_at END,
                    unread_count = excluded.unread_count,
                    thread_url = CASE WHEN excluded.thread_url != '' THEN excluded.thread_url ELSE conversations.thread_url END,
                    updated_at = excluded.updated_at
                """,
                (
                    cid,
                    account_id,
                    external_thread_id,
                    title or "LinkedIn Thread",
                    part_json,
                    last_snippet,
                    last_message_at or now,
                    int(unread_count or 0),
                    thread_url,
                    source,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM conversations WHERE conversation_id = ?", (cid,)).fetchone()
        return self._row_to_conversation(row)

    def _row_to_conversation(self, row: sqlite3.Row) -> dict[str, Any]:
        pol = self._policy()
        d = dict(row)
        try:
            d["participants"] = json.loads(d.pop("participants_json") or "[]")
        except Exception:
            d["participants"] = []
        d["last_snippet"] = pol.redact_text(d.get("last_snippet", ""))
        return d

    def list_conversations(self, *, account_id: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        pol = self._policy()
        pol.assert_surface_allowed("messaging")
        sql = "SELECT * FROM conversations"
        params: list[Any] = []
        if account_id:
            sql += " WHERE account_id = ?"
            params.append(account_id)
        sql += " ORDER BY last_message_at DESC, updated_at DESC LIMIT ?"
        params.append(max(1, min(500, int(limit))))
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            c = self._row_to_conversation(r)
            if pol.is_ignored(
                account_id=c["account_id"],
                contact=c["title"],
                thread_id=c["conversation_id"],
                text=c["last_snippet"],
            ):
                continue
            out.append(c)
        return out

    def upsert_message(
        self,
        *,
        conversation_id: str,
        account_id: str = "",
        external_message_id: str = "",
        sender_name: str = "",
        sender_url: str = "",
        recipient_name: str = "",
        subject: str = "",
        body: str = "",
        sent_at: str = "",
        source: str = "twin_bridge",
    ) -> dict[str, Any]:
        now = _now_iso()
        key = external_message_id.strip() or f"{conversation_id}|{sender_name}|{sent_at}|{body[:120]}"
        mid = f"msg_{_sha256_text(key)[:18]}"
        digest = _sha256_text(f"{conversation_id}|{sender_name}|{sent_at}|{body}")
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT body, original_text, edit_history_json FROM messages WHERE message_id = ?",
                (mid,),
            ).fetchone()
            if existing:
                orig = existing["original_text"] or existing["body"]
                try:
                    history = json.loads(existing["edit_history_json"] or "[]")
                except Exception:
                    history = []
                if existing["body"] != body and body:
                    history.append({"previous_body": existing["body"], "edited_at": now})
                conn.execute(
                    """
                    UPDATE messages SET body = ?, edit_history_json = ?, content_sha256 = ?, updated_at = ?
                    WHERE message_id = ?
                    """,
                    (body, json.dumps(history), digest, now, mid),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO messages(
                        message_id, conversation_id, account_id, external_message_id, sender_name,
                        sender_url, recipient_name, subject, body, original_text, edit_history_json,
                        sent_at, source, content_sha256, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?, ?)
                    """,
                    (
                        mid,
                        conversation_id,
                        account_id,
                        external_message_id,
                        sender_name,
                        sender_url,
                        recipient_name,
                        subject,
                        body,
                        body,
                        sent_at or now,
                        source,
                        digest,
                        now,
                        now,
                    ),
                )
            self._upsert_fts(
                conn,
                item_id=mid,
                item_type="message",
                surface="messaging",
                account_id=account_id,
                author=sender_name,
                title=subject or recipient_name,
                body=body,
                extra=conversation_id,
                created_at=sent_at or now,
            )
            row = conn.execute("SELECT * FROM messages WHERE message_id = ?", (mid,)).fetchone()
        return self._row_to_message(row)

    def _row_to_message(self, row: sqlite3.Row) -> dict[str, Any]:
        pol = self._policy()
        d = dict(row)
        d["body"] = pol.redact_text(d.get("body", ""))
        d["original_text"] = pol.redact_text(d.get("original_text", ""))
        try:
            d["edit_history"] = json.loads(d.pop("edit_history_json") or "[]")
        except Exception:
            d["edit_history"] = []
        return d

    def get_messages(self, conversation_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        pol = self._policy()
        pol.assert_allowed(surface="messaging", thread_id=conversation_id)
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE conversation_id = ? ORDER BY sent_at ASC, created_at ASC LIMIT ?",
                (conversation_id, max(1, min(1000, int(limit)))),
            ).fetchall()
        out = []
        for r in rows:
            m = self._row_to_message(r)
            if pol.is_ignored(
                account_id=m["account_id"],
                contact=m["sender_name"],
                thread_id=conversation_id,
                text=m["body"],
            ):
                continue
            out.append(m)
        return out

    # ── Posts & Comments ─────────────────────────────────────────────────────

    def upsert_post(
        self,
        *,
        account_id: str = "",
        surface: str = "feed",
        post_type: str = "post",
        post_urn: str = "",
        author_name: str = "",
        author_headline: str = "",
        author_url: str = "",
        body: str = "",
        permalink: str = "",
        shared_url: str = "",
        media_urls: list[str] | None = None,
        likes_count: int = 0,
        comments_count: int = 0,
        reposts_count: int = 0,
        impressions_count: int = 0,
        published_at: str = "",
        source: str = "twin_bridge",
    ) -> dict[str, Any]:
        now = _now_iso()
        key = post_urn.strip() or permalink.strip() or f"{surface}|{author_name}|{published_at}|{body[:140]}"
        pid = f"post_{_sha256_text(key)[:18]}"
        digest = _sha256_text(f"{post_urn}|{author_name}|{body}|{permalink}")
        media_json = json.dumps(media_urls or [], default=str)
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT body, edit_history_json FROM posts WHERE post_id = ?", (pid,)).fetchone()
            if existing:
                try:
                    history = json.loads(existing["edit_history_json"] or "[]")
                except Exception:
                    history = []
                if existing["body"] != body and body:
                    history.append({"previous_body": existing["body"], "edited_at": now})
                conn.execute(
                    """
                    UPDATE posts SET
                        body = ?, edit_history_json = ?,
                        likes_count = MAX(likes_count, ?),
                        comments_count = MAX(comments_count, ?),
                        reposts_count = MAX(reposts_count, ?),
                        impressions_count = MAX(impressions_count, ?),
                        permalink = CASE WHEN ? != '' THEN ? ELSE permalink END,
                        content_sha256 = ?, updated_at = ?
                    WHERE post_id = ?
                    """,
                    (
                        body,
                        json.dumps(history),
                        int(likes_count or 0),
                        int(comments_count or 0),
                        int(reposts_count or 0),
                        int(impressions_count or 0),
                        permalink,
                        permalink,
                        digest,
                        now,
                        pid,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO posts(
                        post_id, account_id, surface, post_type, post_urn, author_name,
                        author_headline, author_url, body, original_text, edit_history_json,
                        permalink, shared_url, media_urls_json, likes_count, comments_count,
                        reposts_count, impressions_count, published_at, source, content_sha256,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid,
                        account_id,
                        surface,
                        post_type,
                        post_urn,
                        author_name,
                        author_headline,
                        author_url,
                        body,
                        body,
                        permalink,
                        shared_url,
                        media_json,
                        int(likes_count or 0),
                        int(comments_count or 0),
                        int(reposts_count or 0),
                        int(impressions_count or 0),
                        published_at or now,
                        source,
                        digest,
                        now,
                        now,
                    ),
                )
            self._upsert_fts(
                conn,
                item_id=pid,
                item_type="post",
                surface=surface,
                account_id=account_id,
                author=author_name,
                title=author_headline,
                body=body,
                extra=f"{permalink} {shared_url}",
                created_at=published_at or now,
            )
            row = conn.execute("SELECT * FROM posts WHERE post_id = ?", (pid,)).fetchone()
        return self._row_to_post(row)

    def _row_to_post(self, row: sqlite3.Row) -> dict[str, Any]:
        pol = self._policy()
        d = dict(row)
        d["body"] = pol.redact_text(d.get("body", ""))
        d["original_text"] = pol.redact_text(d.get("original_text", ""))
        try:
            d["media_urls"] = json.loads(d.pop("media_urls_json") or "[]")
        except Exception:
            d["media_urls"] = []
        try:
            d["edit_history"] = json.loads(d.pop("edit_history_json") or "[]")
        except Exception:
            d["edit_history"] = []
        return d

    def list_posts(
        self,
        *,
        surface: str | None = None,
        account_id: str | None = None,
        post_type: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        pol = self._policy()
        if surface:
            pol.assert_surface_allowed(surface)
        clauses: list[str] = []
        params: list[Any] = []
        if surface:
            clauses.append("surface = ?")
            params.append(surface)
        if account_id:
            clauses.append("account_id = ?")
            params.append(account_id)
        if post_type:
            clauses.append("post_type = ?")
            params.append(post_type)
        sql = "SELECT * FROM posts"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY published_at DESC, updated_at DESC LIMIT ?"
        params.append(max(1, min(500, int(limit))))
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            p = self._row_to_post(r)
            if pol.is_ignored(account_id=p["account_id"], contact=p["author_name"], text=p["body"]):
                continue
            out.append(p)
        return out

    def upsert_comment(
        self,
        *,
        post_id: str = "",
        post_url: str = "",
        account_id: str = "",
        author_name: str = "",
        body: str = "",
        created_at: str = "",
        source: str = "twin_bridge",
    ) -> dict[str, Any]:
        ts = created_at or _now_iso()
        cid = f"cmt_{_sha256_text(f'{post_id}|{post_url}|{author_name}|{ts}|{body[:120]}')[:16]}"
        digest = _sha256_text(f"{post_id}|{author_name}|{body}")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO comments(
                    comment_id, post_id, post_url, account_id, author_name, body,
                    original_text, created_at, source, content_sha256
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (cid, post_id, post_url, account_id, author_name, body, body, ts, source, digest),
            )
            self._upsert_fts(
                conn,
                item_id=cid,
                item_type="comment",
                surface="posts",
                account_id=account_id,
                author=author_name,
                title=post_url,
                body=body,
                extra=post_id,
                created_at=ts,
            )
            row = conn.execute("SELECT * FROM comments WHERE comment_id = ?", (cid,)).fetchone()
        d = dict(row)
        d["body"] = self._policy().redact_text(d["body"])
        return d

    def list_comments(self, *, post_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        pol = self._policy()
        sql = "SELECT * FROM comments"
        params: list[Any] = []
        if post_id:
            sql += " WHERE post_id = ?"
            params.append(post_id)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(500, int(limit))))
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if pol.is_ignored(account_id=d["account_id"], contact=d["author_name"], text=d["body"]):
                continue
            d["body"] = pol.redact_text(d["body"])
            out.append(d)
        return out

    # ── Jobs & Notifications ─────────────────────────────────────────────────

    def upsert_job(
        self,
        *,
        account_id: str = "",
        external_job_id: str = "",
        title: str = "",
        company: str = "",
        location: str = "",
        workplace_type: str = "",
        status: str = "discovered",
        job_url: str = "",
        description: str = "",
        posted_at: str = "",
        applied_at: str = "",
        source: str = "twin_bridge",
    ) -> dict[str, Any]:
        now = _now_iso()
        key = external_job_id.strip() or job_url.strip() or f"{title.lower()}|{company.lower()}|{location.lower()}"
        jid = f"job_{_sha256_text(key)[:16]}"
        digest = _sha256_text(f"{title}|{company}|{location}|{job_url}|{status}")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs(
                    job_id, account_id, external_job_id, title, company, location,
                    workplace_type, status, job_url, description, posted_at, applied_at,
                    source, content_sha256, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(job_id) DO UPDATE SET
                    title = CASE WHEN excluded.title != '' THEN excluded.title ELSE jobs.title END,
                    company = CASE WHEN excluded.company != '' THEN excluded.company ELSE jobs.company END,
                    location = CASE WHEN excluded.location != '' THEN excluded.location ELSE jobs.location END,
                    status = excluded.status,
                    description = CASE WHEN excluded.description != '' THEN excluded.description ELSE jobs.description END,
                    applied_at = CASE WHEN excluded.applied_at != '' THEN excluded.applied_at ELSE jobs.applied_at END,
                    content_sha256 = excluded.content_sha256,
                    updated_at = excluded.updated_at
                """,
                (
                    jid,
                    account_id,
                    external_job_id,
                    title,
                    company,
                    location,
                    workplace_type,
                    status,
                    job_url,
                    description,
                    posted_at,
                    applied_at,
                    source,
                    digest,
                    now,
                    now,
                ),
            )
            self._upsert_fts(
                conn,
                item_id=jid,
                item_type="job",
                surface="jobs",
                account_id=account_id,
                author=company,
                title=title,
                body=description or f"{title} at {company} ({location})",
                extra=f"{location} {workplace_type} {status} {job_url}",
                created_at=applied_at or posted_at or now,
            )
            row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (jid,)).fetchone()
        return dict(row)

    def list_jobs(self, *, status: str | None = None, company: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        pol = self._policy()
        pol.assert_surface_allowed("jobs")
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status.strip().lower())
        if company:
            clauses.append("LOWER(company) LIKE ?")
            params.append(f"%{company.strip().lower()}%")
        sql = "SELECT * FROM jobs"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, min(500, int(limit))))
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if pol.is_ignored(account_id=d["account_id"], company=d["company"], text=d["description"]):
                continue
            out.append(d)
        return out

    def upsert_notification(
        self,
        *,
        account_id: str = "",
        category: str = "general",
        actor_name: str = "",
        body: str = "",
        target_url: str = "",
        is_read: bool = False,
        created_at: str = "",
        source: str = "twin_bridge",
    ) -> dict[str, Any]:
        ts = created_at or _now_iso()
        nid = f"ntf_{_sha256_text(f'{actor_name}|{body[:140]}|{target_url}')[:16]}"
        digest = _sha256_text(f"{actor_name}|{body}|{target_url}")
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO notifications(
                    notification_id, account_id, category, actor_name, body,
                    target_url, is_read, created_at, source, content_sha256
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (nid, account_id, category, actor_name, body, target_url, int(bool(is_read)), ts, source, digest),
            )
            self._upsert_fts(
                conn,
                item_id=nid,
                item_type="notification",
                surface="notifications",
                account_id=account_id,
                author=actor_name,
                title=category,
                body=body,
                extra=target_url,
                created_at=ts,
            )
            row = conn.execute("SELECT * FROM notifications WHERE notification_id = ?", (nid,)).fetchone()
        return dict(row)

    def list_notifications(self, *, unread_only: bool = False, limit: int = 50) -> list[dict[str, Any]]:
        pol = self._policy()
        pol.assert_surface_allowed("notifications")
        sql = "SELECT * FROM notifications"
        params: list[Any] = []
        if unread_only:
            sql += " WHERE is_read = 0"
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, min(500, int(limit))))
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            if pol.is_ignored(account_id=d["account_id"], contact=d["actor_name"], text=d["body"]):
                continue
            d["body"] = pol.redact_text(d["body"])
            out.append(d)
        return out

    # ── Insights / Analytics ─────────────────────────────────────────────────

    def record_insight(
        self,
        *,
        account_id: str = "",
        surface: str = "analytics",
        metric_name: str,
        metric_value: float,
        period_label: str = "",
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        iid = f"ins_{uuid.uuid4().hex[:12]}"
        now = _now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO insights(insight_id, account_id, surface, metric_name, metric_value, period_label, details_json, captured_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (iid, account_id, surface, metric_name, float(metric_value), period_label, json.dumps(details or {}), now),
            )
            row = conn.execute("SELECT * FROM insights WHERE insight_id = ?", (iid,)).fetchone()
        d = dict(row)
        d["details"] = json.loads(d.pop("details_json") or "{}")
        return d

    def list_insights(self, *, surface: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        sql = "SELECT * FROM insights"
        params: list[Any] = []
        if surface:
            sql += " WHERE surface = ?"
            params.append(surface)
        sql += " ORDER BY captured_at DESC LIMIT ?"
        params.append(max(1, min(500, int(limit))))
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["details"] = json.loads(d.pop("details_json") or "{}")
            except Exception:
                d["details"] = {}
            out.append(d)
        return out

    # ── Drafts, Watch Rules & Audit Log ──────────────────────────────────────

    def save_draft(
        self,
        *,
        surface: str = "posts",
        kind: str = "post",
        body: str = "",
        title: str = "",
        target_id: str = "",
        target_label: str = "",
        media_paths: list[str] | None = None,
        visibility: str = "ANYONE",
        scheduled_for: str = "",
        status: str = "draft",
        draft_id: str | None = None,
    ) -> dict[str, Any]:
        now = _now_iso()
        did = draft_id or f"dft_{uuid.uuid4().hex[:12]}"
        media_json = json.dumps(media_paths or [], default=str)
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT created_at FROM drafts WHERE draft_id = ?", (did,)).fetchone()
            created = existing["created_at"] if existing else now
            conn.execute(
                """
                INSERT OR REPLACE INTO drafts(
                    draft_id, surface, kind, target_id, target_label, title, body,
                    media_paths_json, visibility, scheduled_for, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    did,
                    surface,
                    kind,
                    target_id,
                    target_label,
                    title,
                    body,
                    media_json,
                    visibility,
                    scheduled_for,
                    status,
                    created,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM drafts WHERE draft_id = ?", (did,)).fetchone()
        return self._row_to_draft(row)

    def _row_to_draft(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["media_paths"] = json.loads(d.pop("media_paths_json") or "[]")
        except Exception:
            d["media_paths"] = []
        return d

    def list_drafts(self, *, surface: str | None = None, kind: str | None = None) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if surface:
            clauses.append("surface = ?")
            params.append(surface)
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        sql = "SELECT * FROM drafts"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY updated_at DESC"
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_draft(r) for r in rows]

    def delete_draft(self, draft_id: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM drafts WHERE draft_id = ?", (draft_id,))
            return cur.rowcount > 0

    def _rule_meta_path(self) -> Path:
        return default_rule_meta_path(self.config_dir)

    def add_watch_rule(
        self,
        *,
        name: str,
        surface: str = "all",
        keyword: str = "",
        sender_filter: str = "",
        company_filter: str = "",
        account_id: str = "",
        cadence: bool | dict[str, Any] = False,
        auto_star: bool = False,
        conversation_id: str | None = None,
    ) -> dict[str, Any]:
        rid = f"wr_{uuid.uuid4().hex[:10]}"
        now = _now_iso()
        surf = surface.strip().lower() or "all"
        cadence_reg = maybe_register_emissary_cadence(
            cadence,
            channel="linkedin",
            label="LinkedIn",
            account=account_id or None,
            target=surf,
            target_flag="--surface",
            rule_name=name,
        )
        star_meta = make_auto_star_meta(conversation_id) if auto_star else None
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO watch_rules(rule_id, name, surface, keyword, sender_filter, company_filter, enabled, created_at)
                VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (rid, name, surf, keyword, sender_filter, company_filter, now),
            )
            row = conn.execute("SELECT * FROM watch_rules WHERE rule_id = ?", (rid,)).fetchone()
        extra_meta: dict[str, Any] = {}
        if cadence:
            extra_meta["cadence"] = cadence_reg
        if star_meta is not None:
            extra_meta["autoStar"] = star_meta
        if extra_meta:
            mpath = self._rule_meta_path()
            meta_map = load_rule_meta(mpath)
            meta_map[rid] = extra_meta
            save_rule_meta(mpath, meta_map)
        out = dict(row)
        out.update(extra_meta)
        return out

    def list_watch_rules(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM watch_rules ORDER BY created_at DESC").fetchall()
        meta_map = load_rule_meta(self._rule_meta_path())
        out: list[dict[str, Any]] = []
        for r in rows:
            item = dict(r)
            rm = meta_map.get(r["rule_id"])
            if rm:
                if "cadence" in rm:
                    item["cadence"] = rm["cadence"]
                if "autoStar" in rm:
                    item["autoStar"] = rm["autoStar"]
            out.append(item)
        return out

    def toggle_watch_rule(self, rule_id: str, enabled: bool) -> bool:
        rules_before = self.list_watch_rules()
        target = next((r for r in rules_before if r["rule_id"] == rule_id), None)
        with self._lock, self._connect() as conn:
            cur = conn.execute("UPDATE watch_rules SET enabled = ? WHERE rule_id = ?", (int(bool(enabled)), rule_id))
            updated = cur.rowcount > 0
        if not updated or target is None:
            return updated
        mpath = self._rule_meta_path()
        meta_map = load_rule_meta(mpath)
        rm = dict(meta_map.get(rule_id) or {})
        ameta = dict(rm.get("autoStar") or {}) if isinstance(rm.get("autoStar"), dict) else {}
        if not enabled:
            unstar_cid = should_unstar_for_rule(rules_before, {**target, "enabled": False})
            if unstar_cid:
                maybe_star_conversation(unstar_cid, starred=False)
                ameta["status"] = "unstarred"
                ameta["autoStarred"] = False
                rm["autoStar"] = ameta
                meta_map[rule_id] = rm
                save_rule_meta(mpath, meta_map)
        elif (
            not bool(target.get("enabled", True))
            and ameta.get("enabled")
            and ameta.get("conversationId")
            and ameta.get("status") != "starred"
        ):
            s_res = maybe_star_conversation(str(ameta["conversationId"]), starred=True)
            if s_res.get("status") == "starred":
                ameta["status"] = "starred"
                ameta["wasAlreadyStarred"] = bool(s_res.get("was_already_starred", False))
                ameta["autoStarred"] = bool(s_res.get("changed", False))
                rm["autoStar"] = ameta
                meta_map[rule_id] = rm
                save_rule_meta(mpath, meta_map)
        return updated

    def delete_watch_rule(self, rule_id: str) -> bool:
        rules_before = self.list_watch_rules()
        removed = next((r for r in rules_before if r["rule_id"] == rule_id), None)
        with self._lock, self._connect() as conn:
            cur = conn.execute("DELETE FROM watch_rules WHERE rule_id = ?", (rule_id,))
            deleted = cur.rowcount > 0
        if deleted:
            mpath = self._rule_meta_path()
            if mpath.is_file():
                meta_map = load_rule_meta(mpath)
                if rule_id in meta_map:
                    meta_map.pop(rule_id, None)
                    save_rule_meta(mpath, meta_map)
            if removed is not None:
                remaining = [r for r in rules_before if r["rule_id"] != rule_id]
                unstar_cid = should_unstar_for_rule(remaining, removed)
                if unstar_cid:
                    maybe_star_conversation(unstar_cid, starred=False)
        return deleted

    def delta_probe_vault(
        self,
        *,
        account_id: str | None = None,
        surface: str | None = None,
        limit: int = 50,
        save_snapshot: bool = True,
        force: bool = False,
    ) -> dict[str, Any]:
        """Cheap read-only SHA-256 delta probe across vaulted LinkedIn notifications, DMs, posts, and comments."""
        import time

        t0 = time.monotonic()
        pol = self._policy()
        surf = surface.strip().lower() if surface and surface.strip().lower() != "all" else None
        acct = account_id.strip() if account_id and account_id.strip() else None
        cap = max(1, min(int(limit), 200))
        scope = "_".join(x for x in (acct or "all", surf or "all") if x)
        snap_path = default_delta_snapshot_path(self.config_dir, scope)
        previous = {} if force else load_delta_snapshots(snap_path)

        current: dict[str, dict[str, Any]] = {}
        surface_groups: dict[str, list[dict[str, Any]]] = {
            "notifications": [],
            "messaging": [],
            "posts": [],
            "comments": [],
        }
        errors: list[dict[str, Any]] = []

        if surf in (None, "notifications"):
            try:
                for n in self.list_notifications(limit=cap):
                    if acct and str(n.get("account_id") or "") != acct:
                        continue
                    key = f"notif:{n['notification_id']}"
                    sig = compute_item_signature(
                        n,
                        ("notification_id", "category", "actor_name", "body", "is_read", "created_at"),
                    )
                    entry = {
                        "id": key,
                        "surface": "notifications",
                        "hash": sig,
                        "label": str(n.get("category") or "notification"),
                        "sender": str(n.get("actor_name") or ""),
                        "preview": pol.redact_text(str(n.get("body") or ""))[:220],
                        "timestamp": str(n.get("created_at") or ""),
                    }
                    current[key] = entry
                    surface_groups["notifications"].append(entry)
            except PermissionError as exc:
                errors.append({"surface": "notifications", "error": str(exc)})
            except Exception as exc:
                errors.append({"surface": "notifications", "error": str(exc)})

        if surf in (None, "messaging", "messages"):
            try:
                for c in self.list_conversations(account_id=acct, limit=cap):
                    key = f"conv:{c['conversation_id']}"
                    sig = compute_item_signature(
                        c,
                        ("conversation_id", "title", "unread_count", "last_message_at", "last_snippet"),
                    )
                    entry = {
                        "id": key,
                        "surface": "messaging",
                        "hash": sig,
                        "label": pol.redact_text(str(c.get("title") or c.get("conversation_id") or "")),
                        "sender": str(c.get("title") or ""),
                        "preview": pol.redact_text(str(c.get("last_snippet") or ""))[:220],
                        "timestamp": str(c.get("last_message_at") or c.get("updated_at") or ""),
                    }
                    current[key] = entry
                    surface_groups["messaging"].append(entry)
            except Exception as exc:
                errors.append({"surface": "messaging", "error": str(exc)})

        if surf in (None, "feed", "posts", "articles", "company"):
            try:
                p_surf = surf if surf in ("feed", "articles", "company") else None
                for p in self.list_posts(surface=p_surf, account_id=acct, limit=cap):
                    key = f"post:{p['post_id']}"
                    sig = compute_item_signature(
                        p,
                        ("post_id", "surface", "author_name", "body", "created_at"),
                    )
                    entry = {
                        "id": key,
                        "surface": "posts",
                        "hash": sig,
                        "label": str(p.get("author_name") or p.get("post_id") or ""),
                        "sender": str(p.get("author_name") or ""),
                        "preview": pol.redact_text(str(p.get("body") or ""))[:220],
                        "timestamp": str(p.get("created_at") or ""),
                    }
                    current[key] = entry
                    surface_groups["posts"].append(entry)
            except Exception as exc:
                errors.append({"surface": "posts", "error": str(exc)})

        if surf in (None, "comments"):
            try:
                for cm in self.list_comments(limit=cap):
                    if acct and str(cm.get("account_id") or "") != acct:
                        continue
                    key = f"comment:{cm['comment_id']}"
                    sig = compute_item_signature(
                        cm,
                        ("comment_id", "post_id", "author_name", "body", "created_at"),
                    )
                    entry = {
                        "id": key,
                        "surface": "comments",
                        "hash": sig,
                        "label": str(cm.get("author_name") or cm.get("comment_id") or ""),
                        "sender": str(cm.get("author_name") or ""),
                        "preview": pol.redact_text(str(cm.get("body") or ""))[:220],
                        "timestamp": str(cm.get("created_at") or ""),
                    }
                    current[key] = entry
                    surface_groups["comments"].append(entry)
            except Exception as exc:
                errors.append({"surface": "comments", "error": str(exc)})

        diff = diff_delta_snapshots(previous, current)
        surface_sigs = {
            name: compute_surface_signature(items, id_key="id")
            for name, items in surface_groups.items()
        }
        unseen_ids = list(diff["changed_items"][:50])
        unseen_incoming = [
            {
                "id": k,
                "surface": current[k]["surface"],
                "label": current[k]["label"],
                "sender": current[k]["sender"],
                "preview": current[k]["preview"],
                "timestamp": current[k]["timestamp"],
            }
            for k in unseen_ids
            if k in current
        ]
        if save_snapshot:
            save_delta_snapshots(snap_path, current)
        return {
            "status": "partial" if errors and current else ("error" if errors and not current else "ok"),
            "checked_at": _now_iso(),
            "elapsed_seconds": round(time.monotonic() - t0, 3),
            "checked_items": diff["checked_items"],
            "skipped_items": diff["skipped_items"],
            "changed_items": diff["changed_items"],
            "removed_items": diff["removed_items"],
            "surface_signatures": surface_sigs,
            "unseen_incoming": unseen_incoming,
            "unseen_ids": unseen_ids,
            "any_changed": diff["any_changed"],
            "new_activity": diff["new_activity"],
            "errors": errors,
        }

    def record_audit(
        self,
        *,
        action: str,
        surface: str = "",
        account_id: str = "",
        dry_run: bool = True,
        status: str = "ok",
        summary: str = "",
        details: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        aid = f"aud_{uuid.uuid4().hex[:12]}"
        now = _now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_log(audit_id, action, surface, account_id, dry_run, status, summary, details_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (aid, action, surface, account_id, int(bool(dry_run)), status, summary, json.dumps(details or {}, default=str), now),
            )
        return {"audit_id": aid, "action": action, "status": status, "created_at": now}

    def list_audit_log(self, *, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT * FROM audit_log ORDER BY created_at DESC LIMIT ?", (max(1, min(500, int(limit))),)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["details"] = json.loads(d.pop("details_json") or "{}")
            except Exception:
                d["details"] = {}
            out.append(d)
        return out

    # ── Full-Text FTS5 Search ────────────────────────────────────────────────

    def search(
        self,
        query: str,
        *,
        surface: str | None = None,
        item_type: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        pol = self._policy()
        if surface:
            pol.assert_surface_allowed(surface)
        clean_q = str(query or "").strip()
        if not clean_q:
            return []
        safe_q = '"' + clean_q.replace('"', '""') + '"'
        clauses = ["fts_items MATCH ?"]
        params: list[Any] = [safe_q]
        if surface:
            clauses.append("surface = ?")
            params.append(surface)
        if item_type:
            clauses.append("item_type = ?")
            params.append(item_type)
        sql = (
            "SELECT item_id, item_type, surface, account_id, author, title, body, extra, created_at, bm25(fts_items) AS rank "
            "FROM fts_items WHERE " + " AND ".join(clauses) + " ORDER BY rank LIMIT ?"
        )
        params.append(max(1, min(200, int(limit) * 2)))
        with self._lock, self._connect() as conn:
            try:
                rows = conn.execute(sql, params).fetchall()
            except sqlite3.OperationalError:
                rows = conn.execute(
                    "SELECT item_id, item_type, surface, account_id, author, title, body, extra, created_at, 0.0 AS rank "
                    "FROM fts_items WHERE body LIKE ? OR title LIKE ? OR author LIKE ? LIMIT ?",
                    (f"%{clean_q}%", f"%{clean_q}%", f"%{clean_q}%", max(1, min(200, int(limit) * 2))),
                ).fetchall()

        results: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            if not pol.is_surface_allowed(d["surface"]):
                continue
            if pol.is_ignored(
                account_id=d["account_id"],
                contact=d["author"],
                company=d["author"],
                text=f"{d['title']} {d['body']}",
            ):
                continue
            d["body"] = pol.redact_text(d["body"])
            d["title"] = pol.redact_text(d["title"])
            results.append(d)
            if len(results) >= int(limit):
                break
        return results

    # ── Scheduled Posts Queue ────────────────────────────────────────────────

    def add_scheduled_post(
        self,
        *,
        kind: str = "post",
        schedule_mode: str = "native",
        scheduled_for: str,
        body: str = "",
        title: str = "",
        media_paths: list[str] | None = None,
        extra: dict[str, Any] | None = None,
        visibility: str = "ANYONE",
        company_page_url: str = "",
        status: str = "scheduled",
        schedule_id: str | None = None,
    ) -> dict[str, Any]:
        now = _now_iso()
        sid = schedule_id or f"sch_{uuid.uuid4().hex[:12]}"
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO scheduled_posts(
                    schedule_id, kind, schedule_mode, scheduled_for, title, body,
                    media_paths_json, extra_json, visibility, company_page_url,
                    status, result_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?)
                """,
                (
                    sid,
                    kind,
                    schedule_mode,
                    scheduled_for,
                    title,
                    body,
                    json.dumps(media_paths or [], default=str),
                    json.dumps(extra or {}, default=str),
                    visibility,
                    company_page_url,
                    status,
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM scheduled_posts WHERE schedule_id = ?", (sid,)).fetchone()
        return self._row_to_scheduled(row)

    def _row_to_scheduled(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        for key, out_key, default in (
            ("media_paths_json", "media_paths", []),
            ("extra_json", "extra", {}),
            ("result_json", "result", {}),
        ):
            try:
                d[out_key] = json.loads(d.pop(key) or json.dumps(default))
            except Exception:
                d[out_key] = default
        return d

    def list_scheduled_posts(
        self,
        *,
        status: str | None = None,
        schedule_mode: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status.strip().lower())
        if schedule_mode:
            clauses.append("schedule_mode = ?")
            params.append(schedule_mode.strip().lower())
        sql = "SELECT * FROM scheduled_posts"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY scheduled_for ASC LIMIT ?"
        params.append(max(1, min(500, int(limit))))
        with self._lock, self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_scheduled(r) for r in rows]

    def get_due_scheduled_posts(self, *, now_iso: str | None = None) -> list[dict[str, Any]]:
        cutoff = now_iso or _now_iso()
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM scheduled_posts
                WHERE schedule_mode = 'local_queue' AND status = 'scheduled' AND scheduled_for <= ?
                ORDER BY scheduled_for ASC
                """,
                (cutoff,),
            ).fetchall()
        return [self._row_to_scheduled(r) for r in rows]

    def update_scheduled_post_status(
        self,
        schedule_id: str,
        status: str,
        *,
        result: dict[str, Any] | None = None,
    ) -> bool:
        now = _now_iso()
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "UPDATE scheduled_posts SET status = ?, result_json = ?, updated_at = ? WHERE schedule_id = ?",
                (status, json.dumps(result or {}, default=str), now, schedule_id),
            )
            return cur.rowcount > 0

    def cancel_scheduled_post(self, schedule_id: str) -> bool:
        return self.update_scheduled_post_status(schedule_id, "cancelled", result={"cancelled_at": _now_iso()})

    # ── Stats & SHA-256 Archive Export ───────────────────────────────────────

    def get_stats(self) -> dict[str, Any]:
        tables = (
            "accounts",
            "profiles",
            "connections",
            "conversations",
            "messages",
            "posts",
            "comments",
            "jobs",
            "notifications",
            "insights",
            "drafts",
            "scheduled_posts",
            "watch_rules",
            "audit_log",
        )
        counts: dict[str, int] = {}
        with self._lock, self._connect() as conn:
            for t in tables:
                counts[t] = int(conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])
        return {
            "db_path": str(self.db_path),
            "counts": counts,
        }

    def export_archive_bundle(
        self,
        *,
        surface: str | None = None,
        label: str = "linkedin-archive",
    ) -> dict[str, Any]:
        """Export a SHA-256 verified JSON/CSV/Markdown archive bundle to `<TWiN/Roshi-MCP>/linkedin/exports/`."""
        safe_label = "".join(ch if ch.isalnum() or ch in ("-", "_") else "-" for ch in (label or "linkedin-archive")).strip("-") or "linkedin-archive"
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        out_dir = ensure_private_dir(self.exports_dir / f"{safe_label}-{stamp}")

        posts = self.list_posts(surface=surface if surface in ("feed", "posts", "company_pages") else None, limit=500)
        conversations = self.list_conversations(limit=500) if surface in (None, "messaging") else []
        connections = self.list_connections(limit=1000) if surface in (None, "network") else []
        jobs = self.list_jobs(limit=500) if surface in (None, "jobs") else []
        insights = self.list_insights(limit=200) if surface in (None, "analytics") else []

        files_written: list[Path] = []

        def _write_json(name: str, obj: Any) -> None:
            p = out_dir / name
            p.write_text(json.dumps(obj, indent=2, default=str) + "\n", encoding="utf-8")
            files_written.append(p)

        _write_json("posts.json", posts)
        _write_json("conversations.json", conversations)
        _write_json("connections.json", connections)
        _write_json("jobs.json", jobs)
        _write_json("insights.json", insights)

        if connections:
            csv_path = out_dir / "connections.csv"
            with csv_path.open("w", encoding="utf-8", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=["full_name", "company", "position", "connected_on", "profile_url", "status"])
                w.writeheader()
                for c in connections:
                    w.writerow({k: c.get(k, "") for k in w.fieldnames})
            files_written.append(csv_path)

        summary_md = out_dir / "SUMMARY.md"
        summary_md.write_text(
            "\n".join(
                [
                    f"# Roshi's LinkedIn MCP — Archive Bundle ({safe_label})",
                    "",
                    f"- **Exported At (UTC):** `{_now_iso()}`",
                    f"- **Surface Filter:** `{surface or 'all'}`",
                    f"- **Posts:** {len(posts)}",
                    f"- **Conversations:** {len(conversations)}",
                    f"- **Connections:** {len(connections)}",
                    f"- **Jobs:** {len(jobs)}",
                    f"- **Analytics Snapshots:** {len(insights)}",
                    "",
                ]
            ),
            encoding="utf-8",
        )
        files_written.append(summary_md)

        manifest_files = [
            {"file": p.name, "size_bytes": p.stat().st_size, "sha256": _sha256_file(p)}
            for p in files_written
        ]
        manifest = {
            "service": "roshi-linkedin-mcp",
            "label": safe_label,
            "surface": surface or "all",
            "exported_at": _now_iso(),
            "files": manifest_files,
        }
        manifest_path = out_dir / "MANIFEST_SHA256.json"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

        self.record_audit(
            action="export_linkedin_archive",
            surface=surface or "all",
            dry_run=False,
            status="ok",
            summary=f"Exported LinkedIn archive bundle to {out_dir.name}",
            details={"file_count": len(manifest_files)},
        )
        return {
            "status": "exported",
            "bundle_dir": str(out_dir),
            "manifest_path": str(manifest_path),
            "manifest_sha256": _sha256_file(manifest_path),
            "counts": {
                "posts": len(posts),
                "conversations": len(conversations),
                "connections": len(connections),
                "jobs": len(jobs),
                "insights": len(insights),
            },
            "files": manifest_files,
        }
