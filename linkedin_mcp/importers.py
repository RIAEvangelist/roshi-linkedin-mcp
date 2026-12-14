"""Offline LinkedIn 'Get a copy of your data' ZIP & CSV Archive Importer.

Supports standard LinkedIn Data Export archives (ZIP or extracted directory or individual CSV files):
  - `Connections.csv` (automatically skips LinkedIn's multi-line 'Notes:' preamble before header row)
  - `messages.csv` (conversations & messages with full chain-of-custody SHA-256)
  - `Shares.csv` (posts & shared links)
  - `Comments.csv` (comments authored)
  - `Profile.csv` (member profile info)
  - `Job Applications.csv` & `Saved Jobs.csv` (job history)
  - `Invitations.csv` (sent/received connection invitations)
"""

from __future__ import annotations

import csv
import io
import zipfile
from pathlib import Path
from typing import Any

from .vault import LinkedInVault


def _read_csv_rows(raw_bytes: bytes) -> list[dict[str, str]]:
    text = raw_bytes.decode("utf-8-sig", errors="replace")
    lines = text.splitlines()
    # LinkedIn Connections.csv often begins with "Notes:\nWhen exporting your connection data..."
    header_idx = 0
    for idx, line in enumerate(lines[:10]):
        low = line.lower()
        if any(
            col in low
            for col in (
                "first name,last name",
                "conversation id,",
                "date,sharelink",
                "date,link,message",
                "application date,",
                "saved date,",
                "from,to,sent at",
                "first name,",
            )
        ):
            header_idx = idx
            break
    sliced = "\n".join(lines[header_idx:])
    reader = csv.DictReader(io.StringIO(sliced))
    out: list[dict[str, str]] = []
    for row in reader:
        if not isinstance(row, dict):
            continue
        cleaned = {str(k or "").strip(): str(v or "").strip() for k, v in row.items() if k is not None}
        if any(cleaned.values()):
            out.append(cleaned)
    return out


def _ci_get(row: dict[str, str], *keys: str) -> str:
    lower_map = {k.lower(): v for k, v in row.items()}
    for k in keys:
        val = lower_map.get(k.lower(), "")
        if val:
            return val
    return ""


def _ingest_csv_bytes(vault: LinkedInVault, filename: str, raw_bytes: bytes, account_id: str, counts: dict[str, int]) -> None:
    low = Path(filename).name.lower()
    rows = _read_csv_rows(raw_bytes)
    if not rows:
        return

    if low == "connections.csv":
        for r in rows:
            fn = _ci_get(r, "First Name")
            ln = _ci_get(r, "Last Name")
            if not (fn or ln):
                continue
            vault.upsert_connection(
                account_id=account_id,
                first_name=fn,
                last_name=ln,
                email=_ci_get(r, "Email Address", "Email"),
                company=_ci_get(r, "Company"),
                position=_ci_get(r, "Position"),
                profile_url=_ci_get(r, "URL", "Profile URL"),
                connected_on=_ci_get(r, "Connected On"),
                status="connected",
                source="linkedin_export",
            )
            counts["connections"] += 1
    elif low == "invitations.csv":
        for r in rows:
            name = _ci_get(r, "To") or _ci_get(r, "From")
            if not name:
                continue
            vault.upsert_connection(
                account_id=account_id,
                full_name=name,
                profile_url=_ci_get(r, "inviteeProfileUrl", "inviterProfileUrl"),
                connected_on=_ci_get(r, "Sent At"),
                status="invitation",
                source="linkedin_export",
            )
            counts["connections"] += 1
    elif low == "messages.csv":
        for r in rows:
            conv_ext = _ci_get(r, "CONVERSATION ID") or _ci_get(r, "CONVERSATION TITLE") or "default"
            title = _ci_get(r, "CONVERSATION TITLE") or _ci_get(r, "TO") or _ci_get(r, "FROM") or "LinkedIn Thread"
            sender = _ci_get(r, "FROM")
            recipient = _ci_get(r, "TO")
            body = _ci_get(r, "CONTENT", "MESSAGE")
            sent_at = _ci_get(r, "DATE")
            subject = _ci_get(r, "SUBJECT")
            conv = vault.upsert_conversation(
                account_id=account_id,
                external_thread_id=conv_ext,
                title=title,
                participants=[p for p in (sender, recipient) if p],
                last_snippet=body[:240],
                last_message_at=sent_at,
                source="linkedin_export",
            )
            vault.upsert_message(
                conversation_id=conv["conversation_id"],
                account_id=account_id,
                sender_name=sender,
                sender_url=_ci_get(r, "SENDER PROFILE URL"),
                recipient_name=recipient,
                subject=subject,
                body=body,
                sent_at=sent_at,
                source="linkedin_export",
            )
            counts["messages"] += 1
    elif low in ("shares.csv", "posts.csv"):
        for r in rows:
            body = _ci_get(r, "ShareCommentary", "Commentary", "Content")
            link = _ci_get(r, "ShareLink", "Link")
            if not (body or link):
                continue
            vault.upsert_post(
                account_id=account_id,
                surface="posts",
                author_name="Me",
                body=body or link,
                permalink=link,
                shared_url=_ci_get(r, "SharedUrl", "MediaUrl"),
                published_at=_ci_get(r, "Date"),
                source="linkedin_export",
            )
            counts["posts"] += 1
    elif low == "comments.csv":
        for r in rows:
            body = _ci_get(r, "Message", "Comment")
            if not body:
                continue
            vault.upsert_comment(
                account_id=account_id,
                post_url=_ci_get(r, "Link"),
                author_name="Me",
                body=body,
                created_at=_ci_get(r, "Date"),
                source="linkedin_export",
            )
            counts["comments"] += 1
    elif low == "profile.csv":
        for r in rows:
            fn = _ci_get(r, "First Name")
            ln = _ci_get(r, "Last Name")
            full_name = f"{fn} {ln}".strip()
            if not full_name:
                continue
            vault.upsert_profile(
                profile_type="member",
                full_name=full_name,
                headline=_ci_get(r, "Headline"),
                location=_ci_get(r, "Geo Location", "Address"),
                about=_ci_get(r, "Summary"),
                source="linkedin_export",
            )
            counts["profiles"] += 1
    elif low in ("job applications.csv", "saved jobs.csv"):
        status = "applied" if "application" in low else "saved"
        for r in rows:
            title = _ci_get(r, "Job Title", "Title")
            company = _ci_get(r, "Company Name", "Company")
            if not (title or company):
                continue
            vault.upsert_job(
                account_id=account_id,
                title=title,
                company=company,
                job_url=_ci_get(r, "Job Url", "Job URL"),
                status=status,
                applied_at=_ci_get(r, "Application Date", "Saved Date"),
                source="linkedin_export",
            )
            counts["jobs"] += 1


def import_linkedin_export(
    vault: LinkedInVault,
    source_path: str | Path,
    *,
    account_id: str = "",
) -> dict[str, Any]:
    """Import an offline LinkedIn Data Export ZIP, extracted folder, or single CSV into LinkedInVault."""
    src = Path(source_path).expanduser().resolve()
    if not src.exists():
        raise FileNotFoundError(f"LinkedIn export path does not exist: {src}")

    eff_account = account_id.strip() or "linkedin:offline_export"
    vault.upsert_account(
        account_id=eff_account,
        display_name="LinkedIn (Offline Archive)",
        connection_mode="offline_export",
        status="imported",
    )

    counts = {
        "files_processed": 0,
        "connections": 0,
        "messages": 0,
        "posts": 0,
        "comments": 0,
        "profiles": 0,
        "jobs": 0,
    }

    if src.is_file() and src.suffix.lower() == ".zip":
        with zipfile.ZipFile(src, "r") as zf:
            for info in zf.infolist():
                if info.is_dir() or not info.filename.lower().endswith(".csv"):
                    continue
                _ingest_csv_bytes(vault, info.filename, zf.read(info.filename), eff_account, counts)
                counts["files_processed"] += 1
    elif src.is_file() and src.suffix.lower() == ".csv":
        _ingest_csv_bytes(vault, src.name, src.read_bytes(), eff_account, counts)
        counts["files_processed"] += 1
    elif src.is_dir():
        for csv_file in sorted(src.rglob("*.csv")):
            _ingest_csv_bytes(vault, csv_file.name, csv_file.read_bytes(), eff_account, counts)
            counts["files_processed"] += 1
    else:
        raise ValueError(f"Unsupported LinkedIn export format: {src.name} (expected .zip, .csv, or directory).")

    vault.mark_account_synced(eff_account)
    vault.record_audit(
        action="import_linkedin_data_export",
        surface="all",
        account_id=eff_account,
        dry_run=False,
        status="ok",
        summary=f"Imported {counts['files_processed']} LinkedIn CSV files from {src.name}",
        details=counts,
    )
    return {
        "status": "imported",
        "source_path": str(src),
        "account_id": eff_account,
        "imported": counts,
    }
