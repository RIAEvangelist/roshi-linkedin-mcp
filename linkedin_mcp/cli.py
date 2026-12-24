"""Standalone CLI for Roshi's LinkedIn MCP (`roshi-linkedin-cli`).

Supports Hermes, OpenClaw, scripts, headless automations, hosting control, and CLI-locked
privacy policy management (`policy lock` / `policy unlock`).
"""

from __future__ import annotations

import argparse
import json
from typing import Any

from . import CANONICAL_URL, DEFAULT_DASHBOARD_PORT, SERVICE_ID, SERVICE_NAME, SUPPORTED_SURFACES, __version__
from .dashboard import serve_dashboard
from .desktop_app import open_dashboard_window
from .hosting import disable_intranet, enable_intranet, get_hosting_status, rotate_token
from .importers import import_linkedin_export
from .live_browser import LinkedInBrowserController, get_browser_diagnostics
from .policy import load_policy, save_policy
from .process_identity import apply_current_process_identity
from .roshi_ecosystem import get_ecosystem_status, register_with_server_manager
from .vault import LinkedInVault


def _out(data: Any) -> int:
    print(json.dumps(data, indent=2, default=str))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="roshi-linkedin-cli", description=f"{SERVICE_NAME} v{__version__} CLI")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("doctor", help="Show system, TWiN's Bridge, vault, and Roshi ecosystem diagnostics")
    sub.add_parser("accounts", help="List connected LinkedIn accounts")

    p_conn = sub.add_parser("connect", help="Connect to signed-in LinkedIn session via TWiN's Bridge")
    p_conn.add_argument("--surface", choices=list(SUPPORTED_SURFACES), default="feed")
    p_conn.add_argument("--browser", default=None)
    p_conn.add_argument("--profile", default=None)

    p_search = sub.add_parser("search", help="Full-text FTS5 search across the local LinkedIn vault")
    p_search.add_argument("query", help="Search query")
    p_search.add_argument("--surface", choices=list(SUPPORTED_SURFACES), default=None)
    p_search.add_argument("--type", dest="item_type", default=None)
    p_search.add_argument("--limit", type=int, default=30)

    p_sync = sub.add_parser("sync", help="Sync a LinkedIn surface via TWiN's Bridge into the local vault")
    p_sync.add_argument("surface", choices=list(SUPPORTED_SURFACES), default="feed", nargs="?")
    p_sync.add_argument("--limit", type=int, default=25)
    p_sync.add_argument("--url", default="")

    p_imp = sub.add_parser("import", help="Import an offline LinkedIn Data Export ZIP, folder, or CSV")
    p_imp.add_argument("source_path")
    p_imp.add_argument("--account-id", default="")

    p_exp = sub.add_parser("export", help="Export a SHA-256 verified archive bundle")
    p_exp.add_argument("--surface", choices=list(SUPPORTED_SURFACES), default=None)
    p_exp.add_argument("--label", default="linkedin-archive")

    p_watch = sub.add_parser("watch", help="List watch rules or run a cheap read-only SHA-256 delta probe")
    p_watch.add_argument("action", choices=["list", "probe"], default="list", nargs="?")
    p_watch.add_argument("--account-id", default="")
    p_watch.add_argument("--surface", default="")
    p_watch.add_argument("--limit", type=int, default=50)
    p_watch.add_argument("--force", action="store_true")

    p_pol = sub.add_parser("policy", help="Inspect or lock/unlock the local LinkedIn privacy policy")
    p_pol.add_argument("action", choices=["show", "lock", "unlock", "read-only-on", "read-only-off"])

    p_sched = sub.add_parser("schedule", help="Manage delayed/scheduled LinkedIn posts")
    p_sched.add_argument("action", choices=["list", "due", "run-due", "cancel"])
    p_sched.add_argument("--id", dest="schedule_id", default="")

    p_vid = sub.add_parser("video", help="Stage or publish a native LinkedIn video post (dry-run by default)")
    p_vid.add_argument("video_path", help="Path to local video (.mp4/.mov/.webm)")
    p_vid.add_argument("--body", default="")
    p_vid.add_argument("--title", default="")
    p_vid.add_argument("--thumbnail", default="")
    p_vid.add_argument("--captions", default="")
    p_vid.add_argument("--schedule-at", default="")
    p_vid.add_argument("--schedule-mode", choices=["native", "local_queue"], default="native")
    p_vid.add_argument("--confirm", action="store_true", help="Actually upload & publish/schedule (otherwise dry-run)")

    p_art = sub.add_parser("article", help="Stage or create a long-form LinkedIn Article from Markdown (dry-run by default)")
    p_art.add_argument("title", help="Article headline")
    p_art.add_argument("--markdown-file", required=True, help="Path to Markdown body file")
    p_art.add_argument("--cover", default="", help="Optional cover image path")
    p_art.add_argument("--newsletter", default="")
    p_art.add_argument("--publish-now", action="store_true", help="Publish immediately instead of saving as LinkedIn draft")
    p_art.add_argument("--confirm", action="store_true", help="Execute live via TWiN's Bridge (otherwise dry-run)")

    p_host = sub.add_parser("hosting", help="Manage Local-Only / Intranet hosting and Studio dashboard")
    p_host.add_argument(
        "action",
        choices=["status", "start", "enable-intranet", "disable-intranet", "rotate-token", "open-dashboard", "register"],
    )
    p_host.add_argument("--port", type=int, default=DEFAULT_DASHBOARD_PORT)

    return p


def main(argv: list[str] | None = None) -> int:
    apply_current_process_identity(SERVICE_ID, SERVICE_NAME)
    args = build_parser().parse_args(argv)
    vault = LinkedInVault()

    if args.cmd == "doctor":
        return _out(
            {
                "service_id": SERVICE_ID,
                "version": __version__,
                "canonical_url": f"{CANONICAL_URL}/",
                "vault": vault.get_stats(),
                "hosting": get_hosting_status(),
                "browser": get_browser_diagnostics(),
                "ecosystem": get_ecosystem_status(),
                "policy": load_policy().to_dict(),
            }
        )

    if args.cmd == "accounts":
        return _out({"accounts": vault.list_accounts()})

    if args.cmd == "connect":
        return _out(
            LinkedInBrowserController(vault=vault).connect_session(
                surface=args.surface,
                browser_id=args.browser,
                profile_directory=args.profile,
            )
        )

    if args.cmd == "search":
        return _out({"results": vault.search(args.query, surface=args.surface, item_type=args.item_type, limit=args.limit)})

    if args.cmd == "sync":
        return _out(LinkedInBrowserController(vault=vault).sync_surface(args.surface, limit=args.limit, target_url=args.url))

    if args.cmd == "import":
        return _out(import_linkedin_export(vault, args.source_path, account_id=args.account_id))

    if args.cmd == "export":
        return _out(vault.export_archive_bundle(surface=args.surface, label=args.label))

    if args.cmd == "watch":
        if args.action == "probe":
            return _out(
                vault.delta_probe_vault(
                    account_id=args.account_id or None,
                    surface=args.surface or None,
                    limit=args.limit,
                    force=bool(args.force),
                )
            )
        return _out({"rules": vault.list_watch_rules()})

    if args.cmd == "policy":
        pol = load_policy()
        if args.action == "lock":
            pol.locked = True
            pol = save_policy(pol, from_cli=True)
        elif args.action == "unlock":
            pol.locked = False
            pol = save_policy(pol, from_cli=True)
        elif args.action == "read-only-on":
            pol.read_only_mode = True
            pol = save_policy(pol, from_cli=True)
        elif args.action == "read-only-off":
            pol.read_only_mode = False
            pol = save_policy(pol, from_cli=True)
        return _out(pol.to_dict())

    if args.cmd == "schedule":
        ctrl = LinkedInBrowserController(vault=vault)
        if args.action == "due":
            return _out(ctrl.run_due_scheduled_posts(dry_run=True))
        if args.action == "run-due":
            return _out(ctrl.run_due_scheduled_posts(dry_run=False))
        if args.action == "cancel":
            return _out({"cancelled": vault.cancel_scheduled_post(args.schedule_id), "schedule_id": args.schedule_id})
        return _out({"scheduled_posts": vault.list_scheduled_posts()})

    if args.cmd == "video":
        ctrl = LinkedInBrowserController(vault=vault)
        return _out(
            ctrl.upload_video_post(
                video_path=args.video_path,
                body=args.body,
                video_title=args.title,
                thumbnail_path=args.thumbnail,
                captions_srt_path=args.captions,
                schedule_at=args.schedule_at,
                schedule_mode=args.schedule_mode,
                dry_run=not args.confirm,
                confirm=bool(args.confirm),
            )
        )

    if args.cmd == "article":
        from pathlib import Path

        md = Path(args.markdown_file).expanduser().read_text(encoding="utf-8")
        ctrl = LinkedInBrowserController(vault=vault)
        return _out(
            ctrl.publish_article(
                title=args.title,
                body_markdown=md,
                cover_image_path=args.cover,
                newsletter_name=args.newsletter,
                save_as_linkedin_draft=not args.publish_now,
                dry_run=not args.confirm,
                confirm=bool(args.confirm),
            )
        )

    if args.cmd == "hosting":
        if args.action == "status":
            return _out(get_hosting_status(port=args.port))
        if args.action == "enable-intranet":
            return _out(enable_intranet(port=args.port))
        if args.action == "disable-intranet":
            return _out(disable_intranet(port=args.port))
        if args.action == "rotate-token":
            return _out(rotate_token(port=args.port))
        if args.action == "register":
            return _out(register_with_server_manager(port=args.port))
        if args.action == "open-dashboard":
            return _out(open_dashboard_window(port=args.port))
        if args.action == "start":
            serve_dashboard(port=args.port, blocking=True)
            return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
