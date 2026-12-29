"""Comprehensive tests for Roshi's LinkedIn MCP (`roshi-linkedin-mcp`).

Uses strictly synthetic fixtures (`Jane Doe`, `John Smith`, `Acme Corp`, `example.com`)
and isolated temp directories so user vaults and system state are never touched.
"""

from __future__ import annotations

import json
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest

from linkedin_mcp import CANONICAL_HOSTNAME, CANONICAL_URL, DEFAULT_DASHBOARD_PORT, SERVICE_ID
from linkedin_mcp.crypto import decrypt_json_payload, encrypt_json_payload, read_encrypted_json, write_encrypted_json
from linkedin_mcp.dashboard import serve_dashboard
from linkedin_mcp.hosting import (
    authorize_request,
    disable_intranet,
    enable_intranet,
    get_hosting_status,
    rotate_token,
)
from linkedin_mcp.importers import import_linkedin_export
from linkedin_mcp.linkedin_api import LinkedInRestClient, store_api_credentials
from linkedin_mcp.live_browser import (
    LinkedInBrowserController,
    markdown_to_linkedin_article_html,
    parse_schedule_datetime,
)
from linkedin_mcp.policy import LinkedInPolicy, PolicyLockedError, PolicyViolationError, load_policy, save_policy
from linkedin_mcp.vault import LinkedInVault


@pytest.fixture()
def tmp_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    monkeypatch.setenv("TWIN_ROSHI_HOME", str(tmp_path / "twin-roshi"))
    cfg = tmp_path / "state"
    vault_dir = tmp_path / "vault"
    exp_dir = tmp_path / "exports"
    return {"root": tmp_path, "state": cfg, "vault": vault_dir, "exports": exp_dir}


def test_crypto_roundtrip_and_tamper_protection(tmp_env: dict[str, Path]) -> None:
    payload = {"account_id": "linkedin:api_test", "access_token": "AQ_example_test_token_1234567890"}
    env = encrypt_json_payload(payload, config_dir=tmp_env["state"])
    assert env["scheme"] in ("win32-dpapi-v1", "hmac-ctr-sha256-v1")
    out = decrypt_json_payload(env, config_dir=tmp_env["state"])
    assert out == payload

    p = tmp_env["state"] / "tokens" / "test.enc.json"
    write_encrypted_json(p, payload, config_dir=tmp_env["state"])
    assert "AQ_example_test_token_1234567890" not in p.read_text(encoding="utf-8")
    assert read_encrypted_json(p, config_dir=tmp_env["state"]) == payload


def test_policy_lock_ignore_redaction_and_dry_run_gate(tmp_env: dict[str, Path]) -> None:
    pol = LinkedInPolicy(
        read_only_mode=False,
        ignored_contacts=["Blocked Person"],
        ignored_companies=["Secret Corp"],
        ignored_keywords=["confidential-project"],
    )
    save_policy(pol, tmp_env["state"], from_cli=True)
    loaded = load_policy(tmp_env["state"])
    assert loaded.is_ignored(contact="Blocked Person")
    assert loaded.is_ignored(company="Secret Corp")
    assert loaded.is_ignored(text="Discussing confidential-project details")

    synth_token = "AQ" + "1234567890" * 3 + "abcdef"
    synth_cookie = "li_at=" + "SYNTHETIC_COOKIE_" + "1234567890abcdef"
    redacted = loaded.redact_text(
        f"Token {synth_token} and {synth_cookie} and verification code 842910"
    )
    assert "[REDACTED-LINKEDIN-TOKEN]" in redacted
    assert "li_at=[REDACTED-COOKIE]" in redacted
    assert "[REDACTED-2FA-CODE]" in redacted

    # Dry-run confirmation invariant
    with pytest.raises(PolicyViolationError):
        loaded.assert_mutation_allowed("publish_linkedin_post", surface="posts", dry_run=False, confirm=False)

    # Read-only invariant
    loaded.read_only_mode = True
    with pytest.raises(PolicyViolationError):
        loaded.assert_mutation_allowed("publish_linkedin_post", surface="posts", dry_run=False, confirm=True)

    # CLI lock prevents non-CLI updates
    loaded.locked = True
    save_policy(loaded, tmp_env["state"], from_cli=True)
    with pytest.raises(PolicyLockedError):
        save_policy(LinkedInPolicy(locked=False), tmp_env["state"], from_cli=False)


def test_vault_crud_chain_of_custody_fts5_and_export(tmp_env: dict[str, Path]) -> None:
    vault = LinkedInVault(vault_dir=tmp_env["vault"], config_dir=tmp_env["state"], exports_dir=tmp_env["exports"])

    acc = vault.upsert_account(handle="jane-doe", display_name="Jane Doe", headline="Principal Engineer at Acme Corp")
    assert acc["account_id"] == "linkedin:jane-doe"

    conv = vault.upsert_conversation(
        account_id=acc["account_id"],
        external_thread_id="thread-001",
        title="John Smith",
        participants=["Jane Doe", "John Smith"],
        last_snippet="Let's sync on the open-source architecture!",
    )
    m1 = vault.upsert_message(
        conversation_id=conv["conversation_id"],
        account_id=acc["account_id"],
        external_message_id="msg-001",
        sender_name="John Smith",
        body="Let's sync on the open-source architecture!",
    )
    # Non-destructive edit history preservation
    m2 = vault.upsert_message(
        conversation_id=conv["conversation_id"],
        account_id=acc["account_id"],
        external_message_id="msg-001",
        sender_name="John Smith",
        body="Let's sync on the local-first MCP architecture!",
    )
    assert m2["message_id"] == m1["message_id"]
    assert m2["original_text"] == "Let's sync on the open-source architecture!"
    assert len(m2["edit_history"]) == 1

    vault.upsert_post(
        account_id=acc["account_id"],
        surface="posts",
        author_name="Jane Doe",
        body="Excited to launch a 100% local MCP server powered by TWiN's Bridge!",
        likes_count=42,
    )
    vault.upsert_connection(
        account_id=acc["account_id"],
        full_name="John Smith",
        company="Acme Corp",
        position="Staff Engineer",
        connected_on="12 Jan 2026",
    )
    vault.upsert_job(
        account_id=acc["account_id"],
        title="Senior Distributed Systems Engineer",
        company="Acme Corp",
        location="Remote",
        status="saved",
    )
    vault.record_insight(account_id=acc["account_id"], metric_name="Post Impressions", metric_value=1840)

    # FTS5 search across multiple entity types
    hits = vault.search("architecture")
    assert any(h["item_type"] == "message" for h in hits)
    hits_post = vault.search("TWiN")
    assert any(h["item_type"] == "post" for h in hits_post)
    hits_job = vault.search("Distributed")
    assert any(h["item_type"] == "job" for h in hits_job)

    # SHA-256 export bundle
    bundle = vault.export_archive_bundle(label="unit-test")
    assert bundle["status"] == "exported"
    assert Path(bundle["manifest_path"]).is_file()
    assert bundle["counts"]["posts"] == 1
    assert bundle["counts"]["connections"] == 1
    assert bundle["counts"]["jobs"] == 1


def test_offline_linkedin_zip_export_importer(tmp_env: dict[str, Path]) -> None:
    vault = LinkedInVault(vault_dir=tmp_env["vault"], config_dir=tmp_env["state"], exports_dir=tmp_env["exports"])
    zip_path = tmp_env["root"] / "Basic_LinkedInDataExport.zip"
    with zipfile.ZipFile(zip_path, "w") as zf:
        # LinkedIn Connections.csv includes a 3-line Notes preamble before real header
        zf.writestr(
            "Connections.csv",
            "Notes:\n"
            "\"When exporting your connection data, some emails may be missing.\"\n"
            "\n"
            "First Name,Last Name,URL,Email Address,Company,Position,Connected On\n"
            "Jane,Doe,https://www.linkedin.com/in/jane-doe,jane@example.com,Acme Corp,Director,01 Mar 2026\n"
            "John,Smith,https://www.linkedin.com/in/john-smith,,Beta Labs,Engineer,15 Mar 2026\n",
        )
        zf.writestr(
            "messages.csv",
            "CONVERSATION ID,CONVERSATION TITLE,FROM,SENDER PROFILE URL,TO,DATE,SUBJECT,CONTENT\n"
            "conv-99,Project Chat,Jane Doe,https://www.linkedin.com/in/jane-doe,John Smith,2026-03-20 10:00:00 UTC,Hello,Thanks for connecting on LinkedIn!\n",
        )
        zf.writestr(
            "Shares.csv",
            "Date,ShareLink,ShareCommentary,SharedUrl\n"
            "2026-03-21 09:00:00,https://www.linkedin.com/feed/update/urn:li:share:123/,Building local-first AI tools with Hermes.,https://example.com\n",
        )
        zf.writestr(
            "Comments.csv",
            "Date,Link,Message\n"
            "2026-03-22 11:00:00,https://www.linkedin.com/feed/update/urn:li:share:123/,Great insight!\n",
        )
        zf.writestr(
            "Job Applications.csv",
            "Application Date,Contact Email,Company Name,Job Title,Job Url\n"
            "2026-03-25,careers@example.com,Acme Corp,Principal AI Architect,https://www.linkedin.com/jobs/view/999\n",
        )

    res = import_linkedin_export(vault, zip_path)
    assert res["status"] == "imported"
    assert res["imported"]["connections"] == 2
    assert res["imported"]["messages"] == 1
    assert res["imported"]["posts"] == 1
    assert res["imported"]["comments"] == 1
    assert res["imported"]["jobs"] == 1

    assert len(vault.list_connections(company="Acme")) == 1
    assert len(vault.list_jobs(status="applied")) == 1
    assert len(vault.search("Hermes")) >= 1


def test_browser_dry_run_previews_stage_drafts_without_browser(tmp_env: dict[str, Path]) -> None:
    vault = LinkedInVault(vault_dir=tmp_env["vault"], config_dir=tmp_env["state"], exports_dir=tmp_env["exports"])
    ctrl = LinkedInBrowserController(vault=vault, config_dir=tmp_env["state"])

    post_prev = ctrl.publish_browser_post(body="Dry-run test post for LinkedIn", dry_run=True)
    assert post_prev["status"] == "dry_run_preview"
    assert post_prev["requires_confirmation"] is True

    dm_prev = ctrl.send_browser_message(recipient_or_thread="Jane Doe", body="Hi Jane!", dry_run=True)
    assert dm_prev["status"] == "dry_run_preview"

    cmt_prev = ctrl.comment_on_post(
        post_url="https://www.linkedin.com/feed/update/urn:li:activity:1/",
        comment_text="Thoughtful breakdown!",
        dry_run=True,
    )
    assert cmt_prev["status"] == "dry_run_preview"
    assert len(vault.list_drafts()) == 3


def test_linkedin_rest_api_mocked_verify_and_publish(tmp_env: dict[str, Path]) -> None:
    vault = LinkedInVault(vault_dir=tmp_env["vault"], config_dir=tmp_env["state"], exports_dir=tmp_env["exports"])
    stored = store_api_credentials(
        account_id="linkedin:api_demo",
        access_token="AQ_demo_mock_token_999999999999999999",
        member_urn="urn:li:person:demo123",
        display_name="Jane Doe API",
        config_dir=tmp_env["state"],
        vault=vault,
    )
    assert stored["status"] == "stored"
    assert "AQ_demo_mock_token_999999999999999999" not in stored["token_preview"]

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/userinfo":
            return httpx.Response(200, json={"sub": "demo123", "name": "Jane Doe", "locale": {"country": "US"}})
        if request.url.path == "/rest/posts":
            return httpx.Response(201, headers={"x-restli-id": "urn:li:share:777888999"}, json={})
        return httpx.Response(404)

    rest = LinkedInRestClient(vault=vault, config_dir=tmp_env["state"], transport=httpx.MockTransport(_handler))
    ver = rest.verify_account("linkedin:api_demo")
    assert ver["status"] == "verified"
    assert ver["member_urn"] == "urn:li:person:demo123"

    prev = rest.publish_post(account_id="linkedin:api_demo", body="Hello LinkedIn API", dry_run=True)
    assert prev["status"] == "dry_run_preview"

    pub = rest.publish_post(account_id="linkedin:api_demo", body="Hello LinkedIn API", dry_run=False, confirm=True)
    assert pub["status"] == "published"
    assert pub["post_urn"] == "urn:li:share:777888999"


def test_hosting_security_and_dashboard_http_endpoints(tmp_env: dict[str, Path]) -> None:
    st0 = get_hosting_status(tmp_env["state"])
    assert st0["mode"] == "local_only"
    assert st0["canonical_url"] == f"{CANONICAL_URL}/"

    ok_lan_denied, _ = authorize_request("192.168.1.55", {}, state_dir=tmp_env["state"])
    assert not ok_lan_denied

    st1 = enable_intranet(tmp_env["state"], require_auth=True)
    assert st1["mode"] == "intranet"
    assert st1["token_configured"] is True

    old_preview = st1["token_preview"]
    st2 = rotate_token(tmp_env["state"])
    assert st2["token_preview"] != old_preview

    st3 = disable_intranet(tmp_env["state"])
    assert st3["mode"] == "local_only"

    # Spin up live dashboard HTTP server on ephemeral port 0
    httpd, port = serve_dashboard(port=0, state_dir=tmp_env["state"], vault_dir=tmp_env["vault"], blocking=False)
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f"http://127.0.0.1:{port}/api/v1/health", timeout=3.0) as resp:
            health = json.loads(resp.read().decode("utf-8"))
        assert health["status"] == "ok"
        assert health["service_id"] == SERVICE_ID
        assert health["canonical_url"] == f"{CANONICAL_URL}/"

        with opener.open(f"http://127.0.0.1:{port}/manifest.webmanifest", timeout=3.0) as resp:
            manifest = json.loads(resp.read().decode("utf-8"))
        assert manifest["display"] == "standalone"

        with opener.open(f"http://127.0.0.1:{port}/", timeout=3.0) as resp:
            html = resp.read().decode("utf-8")
        assert "Roshi's LinkedIn Studio" in html
        assert "mokugyo.png" in html
        assert "leftSplitter" in html
        assert CANONICAL_HOSTNAME in html

        with opener.open(f"http://127.0.0.1:{port}/api/v1/scheduled", timeout=3.0) as resp:
            sched_resp = json.loads(resp.read().decode("utf-8"))
        assert "scheduled_posts" in sched_resp
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_delayed_scheduled_posts_native_and_local_queue(tmp_env: dict[str, Path]) -> None:
    import datetime as dt

    vault = LinkedInVault(vault_dir=tmp_env["vault"], config_dir=tmp_env["state"], exports_dir=tmp_env["exports"])
    ctrl = LinkedInBrowserController(vault=vault, config_dir=tmp_env["state"])

    # Past schedule must be rejected
    with pytest.raises(ValueError):
        parse_schedule_datetime("2020-01-01T09:00:00")

    future_dt = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=3)).replace(microsecond=0)
    future_iso = future_dt.isoformat()
    parsed = parse_schedule_datetime(future_iso)
    assert parsed["lead_minutes"] > 120

    # Dry-run preview of a native scheduled post
    prev = ctrl.publish_browser_post(
        body="Scheduled thought leadership update",
        schedule_at=future_iso,
        schedule_mode="native",
        dry_run=True,
    )
    assert prev["status"] == "dry_run_preview"
    assert prev["preview"]["schedule"]["iso_utc"] == parsed["iso_utc"]
    assert prev["preview"]["schedule_mode"] == "native"

    # Confirmed local_queue delayed post stores cleanly without needing a live browser
    queued = ctrl.publish_browser_post(
        body="Delayed local queue post",
        schedule_at=future_iso,
        schedule_mode="local_queue",
        dry_run=False,
        confirm=True,
    )
    assert queued["status"] == "scheduled_local_queue"
    sid = queued["schedule_id"]
    assert len(vault.list_scheduled_posts(status="scheduled")) == 1

    # Cancel scheduled post
    assert vault.cancel_scheduled_post(sid) is True
    assert len(vault.list_scheduled_posts(status="cancelled")) == 1


def test_linkedin_article_markdown_html_and_dry_run(tmp_env: dict[str, Path]) -> None:
    md = (
        "# Local-First AI Architecture\n\n"
        "Building **private** tools with *TWiN's Bridge* and [docs](https://example.com) "
        "plus blocked [xss](javascript:alert(1)).\n\n"
        "## Key Pillars\n\n"
        "- Zero cloud lock-in\n"
        "- `SHA-256` chain of custody\n\n"
        "> Local hardware you control.\n"
    )
    rendered = markdown_to_linkedin_article_html(md)
    assert "<h1>Local-First AI Architecture</h1>" in rendered
    assert "<h2>Key Pillars</h2>" in rendered
    assert "<strong>private</strong>" in rendered
    assert "<em>TWiN's Bridge</em>" in rendered
    assert 'href="https://example.com"' in rendered
    assert "javascript:" not in rendered
    assert "<ul>" in rendered and "<blockquote>" in rendered

    cover = tmp_env["root"] / "cover.png"
    cover.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)

    vault = LinkedInVault(vault_dir=tmp_env["vault"], config_dir=tmp_env["state"], exports_dir=tmp_env["exports"])
    ctrl = LinkedInBrowserController(vault=vault, config_dir=tmp_env["state"])
    prev = ctrl.publish_article(
        title="Local-First AI Architecture",
        body_markdown=md,
        cover_image_path=str(cover),
        newsletter_name="Engineering Notes",
        save_as_linkedin_draft=True,
        dry_run=True,
    )
    assert prev["status"] == "dry_run_preview"
    assert prev["preview"]["title"] == "Local-First AI Architecture"
    assert prev["preview"]["cover_image"]["name"] == "cover.png"
    assert prev["preview"]["word_count"] >= 15
    assert "<h1>Local-First AI Architecture</h1>" in prev["preview"]["rendered_html_preview"]


def test_linkedin_video_upload_validation_dry_run_and_local_schedule(tmp_env: dict[str, Path]) -> None:
    import datetime as dt

    vault = LinkedInVault(vault_dir=tmp_env["vault"], config_dir=tmp_env["state"], exports_dir=tmp_env["exports"])
    ctrl = LinkedInBrowserController(vault=vault, config_dir=tmp_env["state"])

    bad_file = tmp_env["root"] / "notes.txt"
    bad_file.write_text("not a video", encoding="utf-8")
    with pytest.raises(ValueError):
        ctrl.upload_video_post(video_path=str(bad_file), body="Bad video", dry_run=True)

    vid = tmp_env["root"] / "demo_clip.mp4"
    vid.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"A" * 2048)
    thumb = tmp_env["root"] / "thumb.jpg"
    thumb.write_bytes(b"\xff\xd8\xff\xe0" + b"B" * 256)
    srt = tmp_env["root"] / "captions.srt"
    srt.write_text("1\n00:00:00,000 --> 00:00:02,000\nHello LinkedIn!\n", encoding="utf-8")

    future_iso = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=4)).replace(microsecond=0).isoformat()
    prev = ctrl.upload_video_post(
        video_path=str(vid),
        body="Demo walkthrough of our local MCP stack!",
        video_title="Local MCP Demo",
        thumbnail_path=str(thumb),
        captions_srt_path=str(srt),
        schedule_at=future_iso,
        schedule_mode="native",
        dry_run=True,
    )
    assert prev["status"] == "dry_run_preview"
    assert prev["preview"]["video"]["name"] == "demo_clip.mp4"
    assert prev["preview"]["thumbnail"]["name"] == "thumb.jpg"
    assert prev["preview"]["captions_srt"]["name"] == "captions.srt"
    assert prev["preview"]["schedule"]["lead_minutes"] > 180

    queued = ctrl.upload_video_post(
        video_path=str(vid),
        body="Queued delayed video post",
        video_title="Local MCP Demo",
        captions_srt_path=str(srt),
        schedule_at=future_iso,
        schedule_mode="local_queue",
        dry_run=False,
        confirm=True,
    )
    assert queued["status"] == "scheduled_local_queue"
    assert queued["entry"]["kind"] == "video_post"
    assert queued["entry"]["extra"]["captions_srt_path"].endswith("captions.srt")


def test_bridge_page_cleanup_closes_opened_tabs_and_preserves_reused_or_prompt_tabs(
    tmp_env: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import linkedin_mcp.live_browser as lb

    class _FakePage:
        def __init__(self, url: str = "https://www.linkedin.com/feed/", *, fail_goto: bool = False) -> None:
            self.url = url
            self._fail_goto = fail_goto
            self.clear_calls = 0
            self.close_calls = 0

        def goto(self, url: str) -> None:
            if self._fail_goto:
                raise RuntimeError("navigation failed")
            self.url = url

        def wait_for_timeout(self, ms: int) -> None:
            return None

        def evaluate(self, script: str, arg: Any = None) -> dict[str, Any]:
            return {
                "url": self.url,
                "title": "LinkedIn",
                "name": "Jane Doe",
                "headline": "Engineer",
                "profile_url": "https://www.linkedin.com/in/jane-doe/",
                "items": [],
            }

        def locator(self, sel: str) -> Any:
            class _Loc:
                first = property(lambda s: s)
                last = property(lambda s: s)

                def count(s) -> int:
                    return 0

            return _Loc()

        def clear_indicator(self) -> None:
            self.clear_calls += 1

        def close(self) -> None:
            self.close_calls += 1

    class _FakeClient:
        def __init__(self, page: _FakePage, *, opened_new: bool) -> None:
            self.page = page
            self.opened_new = opened_new

        def __init_args__(self) -> None:
            pass

        def open_context_and_page(self, target_url: str, **kwargs: Any) -> tuple[Any, _FakePage, bool]:
            return object(), self.page, self.opened_new

    vault = LinkedInVault(vault_dir=tmp_env["vault"], config_dir=tmp_env["state"], exports_dir=tmp_env["exports"])
    ctrl = LinkedInBrowserController(vault=vault, config_dir=tmp_env["state"])

    # 1. Newly opened tab is cleared + closed after sync_surface succeeds
    opened_page = _FakePage()
    monkeypatch.setattr(ctrl, "_resolve_target", lambda **kw: ("chrome", "Default"))
    monkeypatch.setattr(
        lb,
        "ensure_twin_bridge_session",
        lambda *a, **kw: {"session_id": "s1", "browser": "chrome", "profile_directory": "Default"},
    )
    monkeypatch.setattr(
        lb,
        "TwinBridgeClient",
        lambda **kw: _FakeClient(opened_page, opened_new=True),
    )

    res = ctrl.sync_surface("feed")
    assert res["status"] == "synced"
    assert getattr(opened_page, "_opened_by_bridge") is True
    assert opened_page.clear_calls == 1
    assert opened_page.close_calls == 1

    # 2. Reused existing tab clears indicator on connect_session without closing the user's tab
    reused_page = _FakePage("https://www.linkedin.com/feed/")
    monkeypatch.setattr(lb, "TwinBridgeClient", lambda **kw: _FakeClient(reused_page, opened_new=False))
    conn = ctrl.connect_session(surface="feed")
    assert conn["status"] == "connected"
    assert getattr(reused_page, "_opened_by_bridge") is False
    assert reused_page.clear_calls == 1
    assert reused_page.close_calls == 0

    # 3. Newly opened tab reaching login checkpoint clears indicator but stays open for human login
    login_page = _FakePage("https://www.linkedin.com/login")
    monkeypatch.setattr(lb, "TwinBridgeClient", lambda **kw: _FakeClient(login_page, opened_new=True))
    monkeypatch.setattr(lb, "notify_speech", lambda *a, **kw: None)
    login_res = ctrl.connect_session(surface="feed")
    assert login_res["status"] == "needs_user_login"
    assert login_page.clear_calls == 1
    assert login_page.close_calls == 0

    # 4. Newly opened tab awaiting manual Post click stays open (indicator cleared)
    draft_page = _FakePage("https://www.linkedin.com/feed/")
    monkeypatch.setattr(lb, "TwinBridgeClient", lambda **kw: _FakeClient(draft_page, opened_new=True))
    monkeypatch.setattr(ctrl, "_open_post_composer", lambda p: True)
    monkeypatch.setattr(ctrl, "_fill_post_editor", lambda p, body: True)
    await_res = ctrl.publish_browser_post(body="Check manually before posting", dry_run=False, confirm=True)
    assert await_res["status"] == "filled_awaiting_submit"
    assert draft_page.clear_calls == 1
    assert draft_page.close_calls == 0

    # 5. Exception inside _open_bridge_page navigation still clears & closes newly opened tab
    broken_page = _FakePage("https://www.linkedin.com/feed/", fail_goto=True)
    monkeypatch.setattr(lb, "TwinBridgeClient", lambda **kw: _FakeClient(broken_page, opened_new=True))
    sync_err = ctrl.sync_surface("notifications")
    assert sync_err["status"] == "sync_unavailable"
    assert broken_page.clear_calls == 1
    assert broken_page.close_calls == 1

