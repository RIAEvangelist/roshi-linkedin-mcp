---
name: roshi-linkedin-mcp
description: >-
  100% local LinkedIn MCP powered by TWiN's Bridge MV3 covering Profile, Feed & Posts,
  Messaging, Connections/Network, Company Pages, Jobs, Notifications, and Creator Analytics —
  with DPAPI-encrypted Official LinkedIn REST API support, Offline LinkedIn Data Export (ZIP/CSV)
  importer, SHA-256 SQLite FTS5 vault, watch rules, and dry-run-safe Studio dashboard
  (`https://roshi.linkedin.local/`). Use when connecting LinkedIn via TWiN's Bridge, syncing or
  searching LinkedIn messages/posts/connections/jobs/analytics, importing LinkedIn data exports,
  or staging dry-run-safe LinkedIn posts, comments, or DMs.
---

# Roshi's LinkedIn MCP

Roshi's LinkedIn MCP connects **Antigravity, Hermes, OpenClaw, goose, Cline, Claude Code, Codex, VS Code / Copilot, and local CLI scripts** to LinkedIn via **TWiN's Bridge MV3** while keeping 100% of your data, tokens, and SHA-256 archives strictly on hardware you control.

## Supported LinkedIn Surfaces
- **Home Feed & Posts** (`feed`, `posts`) — Live feed & recent activity sync, FTS5 search, dry-run-gated posting & commenting
- **Messaging** (`messaging`) — Live LinkedIn Messaging thread & bubble sync, non-destructive chain-of-custody, dry-run-gated DMs
- **Profile & Company Pages** (`profile`, `company_pages`) — Member & Company Page inspection (`inspect_linkedin_profile`) and Company Page posting
- **My Network** (`network`) — Connections & invitations sync, searchable by company/role
- **Jobs & Notifications** (`jobs`, `notifications`) — Saved, applied, and discovered jobs + notification stream
- **Creator Analytics** (`analytics`) — Impressions, profile views, followers, and search appearance snapshots

## Core Workflows
1. **Diagnostics**: Call `linkedin_doctor()` to inspect TWiN's Bridge readiness, vault counts, privacy policy, and Roshi ecosystem status.
2. **Connect via TWiN's Bridge First**: Call `connect_linkedin_browser()` — attaches cleanly to your signed-in Chrome/Edge profile via **TWiN's Bridge MV3** with zero remote-debugging prompts and zero browser freezes.
3. **Sync or Inspect Live**: Call `sync_linkedin_surface(surface="feed"|"posts"|"messaging"|"network"|"profile"|"jobs"|"notifications"|"analytics")` or `inspect_linkedin_profile(profile_url_or_slug="...")`.
4. **Offline Export Import**: Call `import_linkedin_data_export(source_path="...")` to ingest LinkedIn "Get a copy of your data" ZIP archives, folders, or CSVs (`Connections.csv`, `messages.csv`, `Shares.csv`, `Comments.csv`, `Profile.csv`, `Job Applications.csv`, `Saved Jobs.csv`).
5. **Search & Export**: Call `search_linkedin_vault(query="...")` for FTS5 search across every surface, or `export_linkedin_archive()` for a SHA-256 verified JSON/CSV/Markdown bundle.
6. **Dry-Run-Gated Publishing, Delayed Scheduling, Videos & Articles**:
   - `publish_linkedin_post(..., schedule_at="2026-12-20T09:30:00", schedule_mode="native"|"local_queue")` — immediate or delayed/scheduled posts (native LinkedIn Schedule picker or local queue managed via `manage_scheduled_posts`).
   - `upload_linkedin_video_post(video_path="...", body="...", video_title="...", thumbnail_path="...", captions_srt_path="...", schedule_at="...")` — large-file native LinkedIn video uploader via TWiN's Bridge (`cdp.set_file_input_files`) with upload completion polling, optional `.srt` captions, custom thumbnail, and scheduling.
   - `publish_linkedin_article(title="...", body_markdown="...", cover_image_path="...", newsletter_name="...", save_as_linkedin_draft=True)` — long-form LinkedIn Articles & Newsletters via `/article/new/` with clean Markdown-to-HTML conversion.
   - Always call `publish_linkedin_post`, `upload_linkedin_video_post`, `publish_linkedin_article`, `comment_on_linkedin_post`, or `send_linkedin_message` with `dry_run=True` first to stage a preview draft, confirm exact target/visibility/text/files with the user, and only then pass `dry_run=False, confirm=True`.
7. **Studio Dashboard**: Call `open_dashboard()` to open `https://roshi.linkedin.local/` in a chromeless desktop app window (with resizable/collapsible rails, Theater & Fullscreen modes, Zen Mokugyo loader, and opt-in Intranet QR sharing via `manage_hosting`).
