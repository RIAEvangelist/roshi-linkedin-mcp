"""Roshi's LinkedIn Studio — Multi-column local web dashboard & REST API (`https://roshi.linkedin.local/`).

Features:
  - Resizable & independently collapsible Left Surface Rail and Right Inspector/Composer Rail
    (`localStorage` persisted, double-click to reset) + Theater Mode (`T`) + Immersive Fullscreen (`F`).
  - Zen Mokugyo & Mallet animated loader (`/assets/mokugyo.png` + `/assets/mokugyo-mallet.png`).
  - TWiN's Bridge MV3 connection status, browser card selector, live surface sync, and Offline Data Export importer.
  - Local-Only default + opt-in Intranet (LAN) Bearer-auth & offline QR pairing via `lan_share.py`.
  - PWA manifest (`/manifest.webmanifest`), passthrough `/sw.js`, and canonical HTTPS origin-guarded
    Local Desktop App install modal.
"""

from __future__ import annotations

import json
import mimetypes
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from . import (
    CANONICAL_HOSTNAME,
    CANONICAL_URL,
    DEFAULT_DASHBOARD_PORT,
    SERVICE_ID,
    SERVICE_NAME,
    SURFACE_META,
    __version__,
)
from .config import get_default_config_dir
from .desktop_app import (
    SERVICE_WORKER_JS,
    build_web_manifest,
    get_app_install_status,
    mark_app_install_state,
    open_dashboard_window,
)
from .hosting import (
    DEFAULT_PORT,
    authorize_request,
    disable_intranet,
    enable_intranet,
    get_hosting_status,
    is_loopback_request,
    load_hosting_config,
    rotate_token,
)
from .importers import import_linkedin_export
from .lan_share import bind_http_server_with_fallback, wrap_handler_with_lan_share
from .linkedin_api import LinkedInRestClient, store_api_credentials
from .live_browser import LinkedInBrowserController, get_browser_diagnostics, set_preferred_browser
from .policy import PolicyLockedError, PolicyViolationError, load_policy, save_policy
from .roshi_ecosystem import get_ecosystem_status, register_with_server_manager
from .vault import LinkedInVault

ASSETS_DIR = Path(__file__).resolve().parent.parent / "assets"


def _render_dashboard_html() -> str:
    surfaces_json = json.dumps(SURFACE_META)
    return f"""<!DOCTYPE html>
<html lang="en" dir="ltr">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<meta name="theme-color" content="#08101c" />
<link rel="manifest" href="/manifest.webmanifest" />
<link rel="icon" type="image/png" href="/assets/logo.png" />
<title>Roshi's LinkedIn Studio</title>
<style>
:root {{
  --bg: #08101c;
  --panel: #0e192c;
  --panel-2: #122138;
  --border: rgba(212, 168, 83, 0.24);
  --border-soft: rgba(148, 163, 184, 0.16);
  --gold: #d4a853;
  --gold-bright: #f5d27b;
  --cyan: #38bdf8;
  --linkedin: #0a66c2;
  --green: #34d399;
  --rose: #fb7185;
  --text: #e2e8f0;
  --muted: #94a3b8;
  --left-w: 256px;
  --right-w: 356px;
}}
* {{ box-sizing: border-box; }}
html, body {{
  margin: 0; padding: 0; height: 100%; overflow: hidden;
  background: var(--bg); color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif;
  font-size: 13.5px;
}}
.sr-only {{
  position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
  overflow: hidden; clip: rect(0, 0, 0, 0); white-space: nowrap; border: 0;
}}
.skip-link {{
  position: fixed; inset-inline-start: 12px; top: -120px; z-index: 9999;
  background: var(--gold-bright); color: #08101c; font-weight: 700;
  padding: 8px 14px; border-radius: 8px; text-decoration: none;
}}
.skip-link:focus {{ top: 8px; }}
:focus-visible {{
  outline: 2px solid var(--gold-bright);
  outline-offset: 2px;
}}
.brand h1 {{ margin: 0; font-size: 14px; font-weight: 700; color: var(--text); }}
.lang-select {{
  width: auto; min-width: 62px; padding: 5px 8px; font-size: 12px; font-weight: 600;
  background: var(--panel-2); color: var(--text); border: 1px solid var(--border); border-radius: 8px;
}}
a {{ color: var(--cyan); text-decoration: none; }}
button, input, textarea, select {{
  font: inherit; color: var(--text); background: var(--panel-2);
  border: 1px solid var(--border-soft); border-radius: 8px;
}}
button {{
  cursor: pointer; padding: 6px 11px; transition: border-color .15s, background .15s;
}}
button:hover {{ border-color: var(--gold); background: #182b47; }}
button.primary {{
  background: linear-gradient(135deg, #c6953b, #e3bc6b); color: #08101c; font-weight: 600; border: none;
}}
button.primary:hover {{ filter: brightness(1.06); }}
button.cyan-btn {{
  background: rgba(56, 189, 248, 0.14); border-color: rgba(56, 189, 248, 0.45); color: #bae6fd;
}}
button.danger {{
  background: rgba(251, 113, 133, 0.14); border-color: rgba(251, 113, 133, 0.45); color: #fecdd3;
}}
input, textarea, select {{ padding: 7px 10px; width: 100%; }}
textarea {{ resize: vertical; min-height: 78px; }}

/* Top Bar */
.topbar {{
  height: 54px; display: flex; align-items: center; justify-content: space-between;
  padding: 0 14px; gap: 10px;
  background: linear-gradient(180deg, #0d182b, #091220);
  border-bottom: 1px solid var(--border);
}}
.brand {{ display: flex; align-items: center; gap: 10px; font-weight: 700; }}
.brand img {{ width: 32px; height: 32px; object-fit: contain; }}
.brand .sub {{ font-size: 11px; color: var(--muted); font-weight: 500; }}
.top-controls {{ display: flex; align-items: center; gap: 7px; flex-wrap: nowrap; }}
.pill {{
  display: inline-flex; align-items: center; gap: 6px; padding: 4px 10px;
  border-radius: 999px; font-size: 11.5px; font-weight: 600;
  border: 1px solid var(--border-soft); background: rgba(18, 33, 56, 0.9);
}}
.pill.local {{ border-color: rgba(52, 211, 153, 0.45); color: #6ee7b7; }}
.pill.lan {{ border-color: rgba(56, 189, 248, 0.55); color: #7dd3fc; }}
.pill.bridge {{ border-color: rgba(212, 168, 83, 0.5); color: var(--gold-bright); }}
.search-wrap {{ flex: 1; max-width: 390px; display: flex; gap: 6px; }}
.search-wrap input {{ height: 34px; }}

/* Studio 3-Column Layout */
.studio {{
  display: flex; height: calc(100vh - 54px); width: 100vw; overflow: hidden;
}}
body.theater .left-rail, body.theater .right-rail,
body.theater .splitter {{ display: none !important; }}
.left-rail {{
  width: var(--left-w); min-width: 190px; max-width: 420px;
  background: var(--panel); border-right: 1px solid var(--border-soft);
  display: flex; flex-direction: column; overflow-y: auto; padding: 12px; gap: 10px;
}}
.left-rail.collapsed, .right-rail.collapsed {{ display: none !important; }}
.right-rail {{
  width: var(--right-w); min-width: 240px; max-width: 560px;
  background: var(--panel); border-left: 1px solid var(--border-soft);
  display: flex; flex-direction: column; overflow-y: auto; padding: 12px; gap: 12px;
}}
.splitter {{
  width: 5px; cursor: col-resize; background: transparent; flex-shrink: 0; transition: background .15s;
}}
.splitter:hover, .splitter.active {{ background: rgba(212, 168, 83, 0.45); }}
.main-pane {{
  flex: 1; min-width: 0; display: flex; flex-direction: column; overflow: hidden;
}}
.tabs {{
  display: flex; gap: 4px; padding: 8px 14px 0; border-bottom: 1px solid var(--border-soft);
  background: #0a1424; overflow-x: auto; flex-shrink: 0;
}}
.tab {{
  border: none; border-bottom: 2px solid transparent; border-radius: 8px 8px 0 0;
  background: transparent; color: var(--muted); padding: 8px 12px; font-weight: 600; white-space: nowrap;
}}
.tab.active {{ color: var(--gold-bright); border-bottom-color: var(--gold); background: rgba(212,168,83,.08); }}
.content {{ flex: 1; overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 14px; }}

/* Cards & Lists */
.card {{
  background: var(--panel); border: 1px solid var(--border-soft);
  border-radius: 12px; padding: 14px;
}}
.card h3 {{ margin: 0 0 10px; font-size: 14px; color: var(--gold-bright); }}
.grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; }}
.stat {{
  background: var(--panel-2); border: 1px solid var(--border-soft); border-radius: 10px; padding: 12px;
}}
.stat .k {{ font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: .5px; }}
.stat .v {{ font-size: 22px; font-weight: 700; color: var(--gold-bright); margin-top: 4px; }}
.surf-btn {{
  display: flex; align-items: center; justify-content: space-between; width: 100%;
  text-align: left; padding: 8px 10px; margin-bottom: 4px; background: transparent;
  border: 1px solid transparent; border-radius: 8px;
}}
.surf-btn:hover {{ background: rgba(56,189,248,.08); border-color: var(--border-soft); }}
.surf-btn.active {{ background: rgba(10,102,194,.22); border-color: rgba(56,189,248,.5); color: #fff; }}
.item-row {{
  padding: 10px 12px; border-radius: 10px; background: var(--panel-2);
  border: 1px solid var(--border-soft); margin-bottom: 8px;
}}
.item-row .meta {{ font-size: 11.5px; color: var(--muted); margin-bottom: 4px; display: flex; gap: 10px; flex-wrap: wrap; }}
.browser-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 8px; margin-bottom: 10px; }}
.browser-card {{
  border: 1px solid var(--border-soft); border-radius: 10px; padding: 10px; cursor: pointer; background: var(--panel-2);
}}
.browser-card.active {{ border-color: var(--gold); box-shadow: 0 0 0 1px rgba(212,168,83,.35); }}

/* Zen Mokugyo Loader */
.mokugyo-overlay {{
  position: fixed; inset: 0; background: rgba(6, 12, 22, 0.72); backdrop-filter: blur(4px);
  display: none; align-items: center; justify-content: center; z-index: 9200;
}}
.mokugyo-overlay.show {{ display: flex; }}
.mokugyo-card {{
  background: var(--panel); border: 1px solid var(--gold); border-radius: 16px;
  padding: 22px 30px; text-align: center; box-shadow: 0 18px 50px rgba(0,0,0,.55);
}}
.mokugyo-stage {{ position: relative; width: 112px; height: 112px; margin: 0 auto 10px; }}
.mokugyo-body {{
  position: absolute; bottom: 8px; left: 16px; width: 80px; height: 80px; object-fit: contain;
  animation: mokugyoPulse 1.15s ease-in-out infinite;
}}
.mokugyo-mallet {{
  position: absolute; top: 4px; right: 6px; width: 58px; height: 58px; object-fit: contain;
  transform-origin: 85% 85%; animation: malletTap 1.15s ease-in-out infinite;
}}
.mokugyo-ripple {{
  position: absolute; top: 34px; left: 32px; width: 48px; height: 48px; border-radius: 50%;
  border: 2px solid var(--gold); opacity: 0; animation: rippleOut 1.15s ease-out infinite;
}}
@keyframes malletTap {{
  0%, 100% {{ transform: rotate(18deg); }}
  45% {{ transform: rotate(-16deg); }}
  58% {{ transform: rotate(8deg); }}
}}
@keyframes mokugyoPulse {{
  0%, 42%, 100% {{ transform: scale(1); }}
  50% {{ transform: scale(1.05, 0.96); }}
}}
@keyframes rippleOut {{
  0%, 44% {{ transform: scale(0.4); opacity: 0; }}
  50% {{ transform: scale(0.7); opacity: 0.85; border-color: var(--gold); }}
  95% {{ transform: scale(2.1); opacity: 0; border-color: var(--cyan); }}
}}

.modal-bg {{
  position: fixed; inset: 0; background: rgba(4, 10, 20, 0.78);
  display: none; align-items: center; justify-content: center; z-index: 9000;
}}
.modal-bg.show {{ display: flex; }}
.modal {{
  width: min(520px, 92vw); background: var(--panel); border: 1px solid var(--gold);
  border-radius: 14px; padding: 18px 20px;
}}
.fullscreen-exit {{ display: none; position: fixed; top: 10px; right: 14px; z-index: 9500; }}
:fullscreen .fullscreen-exit {{ display: inline-flex; }}
.form-row {{ margin-bottom: 10px; }}
.form-row label {{ display: block; font-size: 12px; color: var(--muted); margin-bottom: 4px; }}
.toast {{
  position: fixed; bottom: 16px; right: 16px; background: #10243d;
  border: 1px solid var(--gold); color: var(--text); padding: 10px 14px;
  border-radius: 10px; z-index: 9900; display: none; max-width: 440px;
}}
@media (max-width: 960px) {{
  html, body {{ height: auto; min-height: 100%; overflow-y: auto; overflow-x: hidden; }}
  .topbar {{ height: auto; flex-wrap: wrap; padding: 8px 10px; }}
  .search-wrap {{ order: 3; max-width: 100%; width: 100%; flex-basis: 100%; }}
  .top-controls {{ flex-wrap: wrap; gap: 5px; }}
  .studio {{ flex-direction: column; height: auto; width: 100%; overflow: visible; }}
  .left-rail, .right-rail {{ width: 100% !important; max-width: 100%; min-width: 0; border-right: none; border-left: none; border-bottom: 1px solid var(--border-soft); }}
  .splitter {{ display: none !important; }}
  .main-pane {{ overflow: visible; }}
  .tabs {{ padding: 6px 8px 0; }}
  .content {{ overflow: visible; padding: 12px; }}
}}
@media (prefers-reduced-motion: reduce) {{
  *, *::before, *::after {{
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
    transition-duration: 0.01ms !important;
  }}
}}
</style>
</head>
<body>
<a class="skip-link" href="#mainPane">Skip to main content</a>
<div id="studioLiveStatus" class="sr-only" role="status" aria-live="polite" aria-atomic="true"></div>
<button class="fullscreen-exit primary" onclick="toggleFullscreen()">Exit Fullscreen (Esc)</button>

<header class="topbar" role="banner">
  <div class="brand">
    <img src="/assets/logo.png" alt="Roshi LinkedIn" />
    <div>
      <h1>Roshi's LinkedIn Studio</h1>
      <div class="sub">TWiN's Bridge MV3 · Feed · Posts · Messaging · Network · Jobs · Analytics</div>
    </div>
  </div>
  <div class="search-wrap" role="search">
    <label class="sr-only" for="globalSearch">Search LinkedIn vault</label>
    <input id="globalSearch" placeholder="FTS5 search posts, messages, connections, jobs..." onkeydown="if(event.key==='Enter') runSearch()" />
    <button type="button" class="cyan-btn" onclick="runSearch()">Search</button>
  </div>
  <div class="top-controls">
    <label class="sr-only" for="studioLangSelect">Language</label>
    <select id="studioLangSelect" class="lang-select" aria-label="Language selector">
      <option value="en">EN</option><option value="es">ES</option><option value="fr">FR</option>
      <option value="de">DE</option><option value="ja">JA</option><option value="ko">KO</option>
      <option value="zh">ZH</option><option value="ar">AR</option><option value="pt">PT</option><option value="hi">HI</option>
    </select>
    <span id="bridgeBadge" class="pill bridge">TWiN Bridge: …</span>
    <span id="hostingBadge" class="pill local">LOCAL ONLY</span>
    <button id="installAppBtn" type="button" class="cyan-btn" style="display:none" onclick="openInstallModal()">Install App</button>
    <button id="toggleLeftBtn" type="button" title="Toggle Left Rail" aria-label="Toggle Left Rail" aria-expanded="true" aria-controls="leftRail" onclick="toggleRail('left')">◧</button>
    <button id="toggleRightBtn" type="button" title="Toggle Right Inspector" aria-label="Toggle Right Inspector" aria-expanded="true" aria-controls="rightRail" onclick="toggleRail('right')">◨</button>
    <button type="button" title="Theater Mode (T)" onclick="toggleTheater()">Theater</button>
    <button type="button" title="Fullscreen (F)" aria-label="Toggle Fullscreen" onclick="toggleFullscreen()">⛶</button>
  </div>
</header>

<div class="studio">
  <aside id="leftRail" class="left-rail" aria-label="LinkedIn surfaces and accounts">
    <div style="font-size:11.5px;color:var(--muted);font-weight:700;text-transform:uppercase;letter-spacing:.6px">LinkedIn Surfaces</div>
    <div id="surfaceList"></div>
    <div class="card" style="padding:10px">
      <div style="font-size:12px;font-weight:700;color:var(--gold-bright);margin-bottom:6px">Connected Accounts</div>
      <div id="accountMiniList" style="font-size:12px;color:var(--muted)">Loading…</div>
    </div>
    <div class="card" style="padding:10px">
      <div style="font-size:12px;font-weight:700;color:var(--cyan);margin-bottom:6px">Quick Actions</div>
      <button type="button" class="primary" style="width:100%;margin-bottom:6px" onclick="syncActiveSurface()">Sync Active Surface</button>
      <button type="button" style="width:100%" onclick="exportBundle()">Export SHA-256 Archive</button>
    </div>
  </aside>

  <div id="leftSplitter" class="splitter" role="separator" aria-orientation="vertical" aria-label="Resize left rail" tabindex="0" title="Drag to resize · Double-click to reset"></div>

  <main id="mainPane" class="main-pane" tabindex="-1">
    <nav id="studioTabs" class="tabs" role="tablist" aria-label="LinkedIn Studio sections">
      <button id="tab-btn-overview" type="button" role="tab" aria-selected="true" aria-controls="tabContent" tabindex="0" class="tab active" data-tab="overview" onclick="switchTab('overview')">Overview</button>
      <button id="tab-btn-messaging" type="button" role="tab" aria-selected="false" aria-controls="tabContent" tabindex="-1" class="tab" data-tab="messaging" onclick="switchTab('messaging')">Messaging</button>
      <button id="tab-btn-posts" type="button" role="tab" aria-selected="false" aria-controls="tabContent" tabindex="-1" class="tab" data-tab="posts" onclick="switchTab('posts')">Feed &amp; Posts</button>
      <button id="tab-btn-network" type="button" role="tab" aria-selected="false" aria-controls="tabContent" tabindex="-1" class="tab" data-tab="network" onclick="switchTab('network')">Network</button>
      <button id="tab-btn-jobs" type="button" role="tab" aria-selected="false" aria-controls="tabContent" tabindex="-1" class="tab" data-tab="jobs" onclick="switchTab('jobs')">Jobs &amp; Alerts</button>
      <button id="tab-btn-analytics" type="button" role="tab" aria-selected="false" aria-controls="tabContent" tabindex="-1" class="tab" data-tab="analytics" onclick="switchTab('analytics')">Analytics</button>
      <button id="tab-btn-drafts" type="button" role="tab" aria-selected="false" aria-controls="tabContent" tabindex="-1" class="tab" data-tab="drafts" onclick="switchTab('drafts')">Drafts</button>
      <button id="tab-btn-connect" type="button" role="tab" aria-selected="false" aria-controls="tabContent" tabindex="-1" class="tab" data-tab="connect" onclick="switchTab('connect')">TWiN Bridge &amp; Import</button>
      <button id="tab-btn-privacy" type="button" role="tab" aria-selected="false" aria-controls="tabContent" tabindex="-1" class="tab" data-tab="privacy" onclick="switchTab('privacy')">Privacy &amp; Policy</button>
      <button id="tab-btn-hosting" type="button" role="tab" aria-selected="false" aria-controls="tabContent" tabindex="-1" class="tab" data-tab="hosting" onclick="switchTab('hosting')">Hosting &amp; LAN QR</button>
    </nav>
    <section id="tabContent" class="content" role="tabpanel" aria-labelledby="tab-btn-overview" tabindex="0"></section>
  </main>

  <div id="rightSplitter" class="splitter" role="separator" aria-orientation="vertical" aria-label="Resize right rail" tabindex="0" title="Drag to resize · Double-click to reset"></div>

  <aside id="rightRail" class="right-rail" aria-label="Composer and ecosystem">
    <div class="card">
      <h3>Dry-Run Safe Composer</h3>
      <div class="form-row">
        <label for="compKind">Action Type</label>
        <select id="compKind">
          <option value="post">LinkedIn Post (Immediate / Scheduled)</option>
          <option value="video_post">Native Video Post (.mp4/.mov + Captions)</option>
          <option value="article">Long-Form LinkedIn Article (Markdown)</option>
          <option value="message">LinkedIn Direct Message</option>
          <option value="comment">Comment on Post URL</option>
        </select>
      </div>
      <div class="form-row">
        <label for="compTarget">Title / Target (Article Headline, Page URL, or Recipient)</label>
        <input id="compTarget" placeholder="Article title, Personal Feed, thread URL, or recipient" />
      </div>
      <div class="form-row">
        <label for="compMedia">Media / Video / Cover Image Path (optional)</label>
        <input id="compMedia" placeholder="e.g. C:/Videos/demo.mp4 or cover.png" />
      </div>
      <div class="form-row">
        <label for="compSchedule">Schedule At (optional ISO / local time for delayed post)</label>
        <input id="compSchedule" type="datetime-local" />
      </div>
      <div class="form-row">
        <label for="compBody">Text / Markdown Body</label>
        <textarea id="compBody" placeholder="Draft your LinkedIn post, video commentary, Markdown article, or message..."></textarea>
      </div>
      <button type="button" class="primary" style="width:100%" onclick="stageDraftPreview()">Stage Dry-Run Preview</button>
      <div style="font-size:11px;color:var(--muted);margin-top:6px">
        All outbound LinkedIn actions stage as a <strong>dry-run preview</strong> first and never publish silently.
      </div>
    </div>

    <div class="card">
      <h3>Roshi Ecosystem</h3>
      <div id="ecoBox" style="font-size:12px;color:var(--muted);line-height:1.6">Checking Roshi ecosystem…</div>
    </div>

    <div class="card">
      <h3>Recent Audit Trail</h3>
      <div id="auditMini" style="font-size:11.5px;color:var(--muted)">No events yet.</div>
    </div>
  </aside>
</div>

<div id="mokugyoLoader" class="mokugyo-overlay" role="status" aria-live="polite" aria-hidden="true">
  <div class="mokugyo-card">
    <div class="mokugyo-stage">
      <div class="mokugyo-ripple"></div>
      <img class="mokugyo-body" src="/assets/mokugyo.png" alt="" aria-hidden="true" />
      <img class="mokugyo-mallet" src="/assets/mokugyo-mallet.png" alt="" aria-hidden="true" />
    </div>
    <div id="mokugyoText" style="color:var(--gold-bright);font-weight:600">Working…</div>
  </div>
</div>

<div id="installModal" class="modal-bg" role="dialog" aria-modal="true" aria-labelledby="installModalTitle" hidden>
  <div class="modal">
    <h3 id="installModalTitle" style="margin-top:0;color:var(--gold-bright)">Install Roshi's LinkedIn Studio as a Local Desktop App</h3>
    <p style="color:var(--muted);line-height:1.5">
      Run Roshi's LinkedIn Studio in its own dedicated chromeless window on <strong>https://{CANONICAL_HOSTNAME}/</strong>.
    </p>
    <div style="display:flex;gap:8px;justify-content:flex-end;margin-top:14px">
      <button type="button" onclick="dismissInstallModal()">Not now</button>
      <button type="button" class="primary" onclick="triggerPwaInstall()">Install Local App</button>
    </div>
  </div>
</div>

<div id="toast" class="toast" role="status" aria-live="polite"></div>

<script>
const SURFACES = {surfaces_json};
let state = {{
  activeSurface: 'feed',
  activeTab: 'overview',
  selectedBrowser: 'chrome',
  status: null,
  deferredInstallPrompt: null,
}};

function showLoader(msg) {{
  document.getElementById('mokugyoText').textContent = msg || 'Working…';
  const l = document.getElementById('mokugyoLoader');
  l.classList.add('show');
  l.setAttribute('aria-hidden', 'false');
}}
function hideLoader() {{
  const l = document.getElementById('mokugyoLoader');
  l.classList.remove('show');
  l.setAttribute('aria-hidden', 'true');
}}
function toast(msg) {{
  const el = document.getElementById('toast');
  el.textContent = msg;
  el.style.display = 'block';
  clearTimeout(window._t);
  window._t = setTimeout(() => el.style.display = 'none', 3800);
}}
function esc(s) {{
  return String(s || '').replace(/[&<>"]/g, c => ({{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}})[c]);
}}
async function api(path, opts) {{
  const res = await fetch(path, opts);
  const data = await res.json().catch(() => ({{}}));
  if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
  return data;
}}

/* Resizable & Collapsible Side Panels + Theater & Fullscreen */
function initLayoutControls() {{
  const lw = localStorage.getItem('roshi_li_left_w');
  const rw = localStorage.getItem('roshi_li_right_w');
  if (lw) document.documentElement.style.setProperty('--left-w', lw);
  if (rw) document.documentElement.style.setProperty('--right-w', rw);
  if (localStorage.getItem('roshi_li_left_collapsed') === '1') document.getElementById('leftRail').classList.add('collapsed');
  if (localStorage.getItem('roshi_li_right_collapsed') === '1') document.getElementById('rightRail').classList.add('collapsed');

  function wireSplitter(id, side, cssVar, minW, maxW, defW) {{
    const sp = document.getElementById(id);
    let dragging = false;
    sp.addEventListener('mousedown', () => {{ dragging = true; sp.classList.add('active'); }});
    sp.addEventListener('dblclick', () => {{
      document.documentElement.style.setProperty(cssVar, defW + 'px');
      localStorage.setItem('roshi_li_' + side + '_w', defW + 'px');
    }});
    window.addEventListener('mousemove', (e) => {{
      if (!dragging) return;
      const w = side === 'left' ? e.clientX : (window.innerWidth - e.clientX);
      const clamped = Math.max(minW, Math.min(maxW, w));
      document.documentElement.style.setProperty(cssVar, clamped + 'px');
      localStorage.setItem('roshi_li_' + side + '_w', clamped + 'px');
    }});
    window.addEventListener('mouseup', () => {{ dragging = false; sp.classList.remove('active'); }});
  }}
  wireSplitter('leftSplitter', 'left', '--left-w', 190, 420, 256);
  wireSplitter('rightSplitter', 'right', '--right-w', 240, 560, 356);

  window.addEventListener('keydown', (e) => {{
    if (e.key === 'Escape') {{
      const modal = document.getElementById('installModal');
      if (modal && modal.classList.contains('show')) {{
        dismissInstallModal();
        return;
      }}
    }}
    const tag = (e.target && e.target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'textarea' || tag === 'select' || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === 't' || e.key === 'T') toggleTheater();
    if (e.key === 'f' || e.key === 'F') toggleFullscreen();
  }});
}}
function toggleRail(side) {{
  const el = document.getElementById(side === 'left' ? 'leftRail' : 'rightRail');
  el.classList.toggle('collapsed');
  const collapsed = el.classList.contains('collapsed');
  localStorage.setItem('roshi_li_' + side + '_collapsed', collapsed ? '1' : '0');
  const btn = document.getElementById(side === 'left' ? 'toggleLeftBtn' : 'toggleRightBtn');
  if (btn) btn.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
}}
function toggleTheater() {{ document.body.classList.toggle('theater'); }}
function toggleFullscreen() {{
  if (!document.fullscreenElement) {{
    document.body.classList.add('theater');
    document.documentElement.requestFullscreen?.().catch(() => {{}});
  }} else {{
    document.exitFullscreen?.().catch(() => {{}});
  }}
}}
document.addEventListener('fullscreenchange', () => {{
  if (!document.fullscreenElement) document.body.classList.remove('theater');
}});

/* Canonical Origin Guard for PWA Install */
function isCanonicalOrigin() {{
  return window.location.protocol === 'https:' && window.location.hostname.toLowerCase() === '{CANONICAL_HOSTNAME}';
}}
window.addEventListener('beforeinstallprompt', (e) => {{
  if (!isCanonicalOrigin()) return;
  e.preventDefault();
  state.deferredInstallPrompt = e;
  document.getElementById('installAppBtn').style.display = 'inline-flex';
}});
function openInstallModal() {{
  if (!isCanonicalOrigin()) return;
  const m = document.getElementById('installModal');
  m.hidden = false;
  m.classList.add('show');
}}
async function dismissInstallModal() {{
  const m = document.getElementById('installModal');
  m.classList.remove('show');
  m.hidden = true;
  await api('/api/v1/app/dismiss-install', {{ method: 'POST', headers: {{'Content-Type':'application/json'}}, body: '{{}}' }}).catch(() => {{}});
}}
async function triggerPwaInstall() {{
  if (state.deferredInstallPrompt) {{
    state.deferredInstallPrompt.prompt();
    await state.deferredInstallPrompt.userChoice;
  }}
  await api('/api/v1/app/install', {{ method: 'POST', headers: {{'Content-Type':'application/json'}}, body: '{{}}' }}).catch(() => {{}});
  const m = document.getElementById('installModal');
  m.classList.remove('show');
  m.hidden = true;
  document.getElementById('installAppBtn').style.display = 'none';
  toast("Roshi's LinkedIn Studio marked as installed.");
}}

function renderSurfaceNav() {{
  const box = document.getElementById('surfaceList');
  box.innerHTML = Object.entries(SURFACES).map(([k, m]) => `
    <button class="surf-btn ${{state.activeSurface === k ? 'active' : ''}}" onclick="selectSurface('${{k}}')">
      <span>${{esc(m.label)}}</span>
      <span style="width:8px;height:8px;border-radius:50%;background:${{m.accent}}"></span>
    </button>
  `).join('');
}}
function selectSurface(k) {{
  state.activeSurface = k;
  renderSurfaceNav();
  if (k === 'messaging') switchTab('messaging');
  else if (k === 'network') switchTab('network');
  else if (k === 'jobs' || k === 'notifications') switchTab('jobs');
  else if (k === 'analytics') switchTab('analytics');
  else if (k === 'feed' || k === 'posts' || k === 'company_pages') switchTab('posts');
  else switchTab('overview');
}}
function switchTab(tab, moveFocus) {{
  state.activeTab = tab;
  document.querySelectorAll('#studioTabs [role="tab"]').forEach(b => {{
    const on = b.dataset.tab === tab;
    b.classList.toggle('active', on);
    b.setAttribute('aria-selected', on ? 'true' : 'false');
    b.setAttribute('tabindex', on ? '0' : '-1');
    if (on) {{
      const panel = document.getElementById('tabContent');
      if (panel && b.id) panel.setAttribute('aria-labelledby', b.id);
      if (moveFocus) b.focus();
    }}
  }});
  loadTab();
}}
function initStudioTabsKeyboard() {{
  const bar = document.getElementById('studioTabs');
  if (!bar) return;
  bar.addEventListener('keydown', (e) => {{
    const tabs = Array.from(bar.querySelectorAll('[role="tab"]'));
    const cur = tabs.indexOf(document.activeElement);
    if (cur === -1) return;
    const isRtl = document.documentElement.dir === 'rtl';
    let next = -1;
    if (e.key === 'ArrowRight') next = isRtl ? (cur - 1 + tabs.length) % tabs.length : (cur + 1) % tabs.length;
    else if (e.key === 'ArrowLeft') next = isRtl ? (cur + 1) % tabs.length : (cur - 1 + tabs.length) % tabs.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = tabs.length - 1;
    if (next !== -1) {{
      e.preventDefault();
      switchTab(tabs[next].dataset.tab, true);
    }}
  }});
}}

async function refreshStatus() {{
  const st = await api('/api/v1/status');
  state.status = st;
  const tb = st.browser?.twin_bridge || {{}};
  const bb = document.getElementById('bridgeBadge');
  bb.textContent = tb.connected ? `TWiN Bridge: Live (${{tb.active_session_count}})` : (tb.extension_installed ? 'TWiN Bridge: Standby' : 'TWiN Bridge: Offline');
  const hb = document.getElementById('hostingBadge');
  const isLan = st.hosting?.mode === 'intranet';
  hb.textContent = isLan ? 'INTRANET (LAN)' : 'LOCAL ONLY';
  hb.className = 'pill ' + (isLan ? 'lan' : 'local');

  const eco = st.ecosystem || {{}};
  document.getElementById('ecoBox').innerHTML = [
    `Server Manager: <strong>${{eco.server_manager_online ? 'Online' : 'Offline'}}</strong>`,
    `Environment: <strong>${{eco.environment_online ? 'Online' : 'Offline'}}</strong>`,
    `Model Manager: <strong>${{eco.model_manager_online ? 'Online' : 'Offline'}}</strong>`,
    `Agent Board: <strong>${{eco.agent_board_online ? 'Online' : 'Offline'}}</strong>`,
    `Speech Alerts: <strong>${{eco.speech_daemon_online ? 'Online' : 'Offline'}}</strong>`,
  ].join('<br/>');

  const accs = await api('/api/v1/accounts');
  document.getElementById('accountMiniList').innerHTML = (accs.accounts || []).length
    ? accs.accounts.map(a => `<div style="margin-bottom:4px"><strong>${{esc(a.display_name)}}</strong> <span style="color:var(--cyan)">(${{esc(a.connection_mode)}})</span></div>`).join('')
    : 'No LinkedIn accounts connected yet. Open TWiN Bridge &amp; Import.';

  const aud = await api('/api/v1/audit?limit=6');
  document.getElementById('auditMini').innerHTML = (aud.entries || []).length
    ? aud.entries.map(e => `<div style="margin-bottom:5px;border-bottom:1px solid var(--border-soft);padding-bottom:4px"><strong>${{esc(e.action)}}</strong> · ${{esc(e.status)}}<br/><span>${{esc(e.summary)}}</span></div>`).join('')
    : 'No audit entries yet.';

  if (isCanonicalOrigin() && !st.app_install?.installed && !st.app_install?.dismissed) {{
    document.getElementById('installAppBtn').style.display = 'inline-flex';
  }}
}}

async function loadTab() {{
  const el = document.getElementById('tabContent');
  const tab = state.activeTab;
  try {{
    if (tab === 'overview') {{
      const c = state.status?.vault?.counts || {{}};
      el.innerHTML = `
        <div class="card">
          <h3>Vault Overview</h3>
          <div class="grid">
            <div class="stat"><div class="k">Posts</div><div class="v">${{c.posts || 0}}</div></div>
            <div class="stat"><div class="k">Threads</div><div class="v">${{c.conversations || 0}}</div></div>
            <div class="stat"><div class="k">Messages</div><div class="v">${{c.messages || 0}}</div></div>
            <div class="stat"><div class="k">Connections</div><div class="v">${{c.connections || 0}}</div></div>
            <div class="stat"><div class="k">Jobs</div><div class="v">${{c.jobs || 0}}</div></div>
            <div class="stat"><div class="k">Drafts</div><div class="v">${{c.drafts || 0}}</div></div>
          </div>
        </div>
        <div class="card">
          <h3>Quick Connect via TWiN's Bridge</h3>
          <p style="color:var(--muted);margin-top:0">Attach cleanly to your signed-in LinkedIn browser profile via TWiN's Bridge MV3 with zero remote-debugging prompts.</p>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <button class="primary" onclick="connectLinkedIn('feed')">Connect LinkedIn via TWiN's Bridge</button>
            <button class="cyan-btn" onclick="syncSurface('messaging')">Sync Messaging</button>
            <button class="cyan-btn" onclick="syncSurface('posts')">Sync My Posts</button>
            <button class="cyan-btn" onclick="syncSurface('network')">Sync Connections</button>
            <button class="cyan-btn" onclick="syncSurface('analytics')">Sync Analytics</button>
          </div>
        </div>
      `;
    }} else if (tab === 'messaging') {{
      const data = await api('/api/v1/conversations');
      el.innerHTML = `<div class="card"><h3>LinkedIn Messaging Threads (${{(data.conversations || []).length}})</h3>` +
        ((data.conversations || []).length
          ? data.conversations.map(t => `<div class="item-row"><div class="meta"><strong>${{esc(t.title)}}</strong><span>${{esc(t.last_message_at)}}</span></div><div>${{esc(t.last_snippet)}}</div></div>`).join('')
          : '<div style="color:var(--muted)">No threads vaulted yet. Click Sync Messaging or import a LinkedIn archive.</div>') +
        '</div>';
    }} else if (tab === 'posts') {{
      const data = await api('/api/v1/posts');
      el.innerHTML = `<div class="card"><h3>LinkedIn Feed &amp; Posts (${{(data.posts || []).length}})</h3>` +
        ((data.posts || []).length
          ? data.posts.map(p => `<div class="item-row"><div class="meta"><strong>${{esc(p.author_name)}}</strong><span>${{esc(p.surface)}}</span><span>👍 ${{p.likes_count || 0}}</span></div><div style="white-space:pre-wrap">${{esc(p.body)}}</div></div>`).join('')
          : '<div style="color:var(--muted)">No posts vaulted yet.</div>') +
        '</div>';
    }} else if (tab === 'network') {{
      const data = await api('/api/v1/connections');
      el.innerHTML = `<div class="card"><h3>Connections &amp; Invitations (${{(data.connections || []).length}})</h3>` +
        ((data.connections || []).length
          ? data.connections.map(c => `<div class="item-row"><div class="meta"><strong>${{esc(c.full_name)}}</strong><span>${{esc(c.company)}}</span><span>${{esc(c.connected_on)}}</span></div><div>${{esc(c.position)}}</div></div>`).join('')
          : '<div style="color:var(--muted)">No connections vaulted yet. Sync Network or import Connections.csv.</div>') +
        '</div>';
    }} else if (tab === 'jobs') {{
      const [jobs, ntfs] = await Promise.all([api('/api/v1/jobs'), api('/api/v1/notifications')]);
      el.innerHTML = `
        <div class="card"><h3>Jobs (${{(jobs.jobs || []).length}})</h3>
          ${{(jobs.jobs || []).map(j => `<div class="item-row"><div class="meta"><strong>${{esc(j.title)}}</strong><span>${{esc(j.company)}}</span><span>${{esc(j.status)}}</span></div><div>${{esc(j.location)}}</div></div>`).join('') || '<div style="color:var(--muted)">No jobs vaulted yet.</div>'}}
        </div>
        <div class="card"><h3>Notifications (${{(ntfs.notifications || []).length}})</h3>
          ${{(ntfs.notifications || []).map(n => `<div class="item-row"><div>${{esc(n.body)}}</div></div>`).join('') || '<div style="color:var(--muted)">No notifications vaulted yet.</div>'}}
        </div>`;
    }} else if (tab === 'analytics') {{
      const data = await api('/api/v1/insights');
      el.innerHTML = `<div class="card"><h3>Creator &amp; Page Analytics (${{(data.insights || []).length}})</h3>` +
        ((data.insights || []).length
          ? data.insights.map(i => `<div class="item-row"><div class="meta"><strong>${{esc(i.metric_name)}}</strong><span>${{esc(i.captured_at)}}</span></div><div style="font-size:18px;color:var(--gold-bright);font-weight:700">${{i.metric_value}}</div></div>`).join('')
          : '<div style="color:var(--muted)">No analytics snapshots captured yet.</div>') +
        '</div>';
    }} else if (tab === 'drafts') {{
      const [data, sched] = await Promise.all([api('/api/v1/drafts'), api('/api/v1/scheduled')]);
      el.innerHTML = `
        <div class="card"><h3>Scheduled / Delayed Posts (${{(sched.scheduled_posts || []).length}})</h3>
          ${{(sched.scheduled_posts || []).map(s => `<div class="item-row"><div class="meta"><strong>${{esc(s.kind)}}</strong><span>${{esc(s.schedule_mode)}}</span><span>${{esc(s.scheduled_for)}}</span><span>${{esc(s.status)}}</span></div><div>${{esc(s.title ? s.title + ' — ' : '')}}${{esc(s.body)}}</div></div>`).join('') || '<div style="color:var(--muted)">No scheduled posts yet.</div>'}}
        </div>
        <div class="card"><h3>Staged Dry-Run Drafts (${{(data.drafts || []).length}})</h3>
          ${{(data.drafts || []).map(d => `<div class="item-row"><div class="meta"><strong>${{esc(d.kind)}}</strong><span>${{esc(d.title || d.target_label)}}</span><span>${{esc(d.scheduled_for || d.status)}}</span></div><div style="white-space:pre-wrap">${{esc(d.body)}}</div></div>`).join('') || '<div style="color:var(--muted)">No staged drafts yet. Use the Dry-Run Safe Composer on the right rail.</div>'}}
        </div>`;
    }} else if (tab === 'connect') {{
      const browsers = state.status?.browser?.installed_browsers || [{{id:'chrome', name:'Google Chrome'}}];
      state.selectedBrowser = state.status?.browser?.preferred_browser || 'chrome';
      el.innerHTML = `
        <div class="card">
          <h3>TWiN's Bridge Live Browser Connection</h3>
          <div class="browser-grid" id="browserCards">
            ${{browsers.map(b => `<button type="button" class="browser-card ${{b.id === state.selectedBrowser ? 'active' : ''}}" aria-pressed="${{b.id === state.selectedBrowser ? 'true' : 'false'}}" onclick="pickBrowser('${{b.id}}', '${{esc(b.name)}}', this)"><strong>${{esc(b.name)}}</strong><div style="font-size:11px;color:var(--muted)">TWiN's Bridge Preferred</div></button>`).join('')}}
          </div>
          <button id="connectBtn" type="button" class="primary" onclick="connectLinkedIn('feed')">Connect LinkedIn via Live ${{esc((browsers.find(b => b.id === state.selectedBrowser) || browsers[0]).name)}}</button>
        </div>
        <div class="card">
          <h3>Import Offline LinkedIn Data Export (ZIP / Folder / CSV)</h3>
          <div class="form-row"><label for="importPath">Path to LinkedIn Export ZIP, Folder, or CSV</label><input id="importPath" placeholder="e.g. ~/Downloads/Basic_LinkedInDataExport.zip" /></div>
          <button type="button" class="cyan-btn" onclick="runImport()">Import into Local SHA-256 FTS5 Vault</button>
        </div>
      `;
    }} else if (tab === 'privacy') {{
      const pol = await api('/api/v1/policy');
      el.innerHTML = `
        <div class="card">
          <h3>Privacy &amp; Safety Policy ${{pol.locked ? '(CLI LOCKED)' : '(Editable)'}}</h3>
          <p style="color:var(--muted)">Read-only mode: <strong>${{pol.read_only_mode ? 'ENABLED' : 'Disabled'}}</strong> · Dry-run confirmation: <strong>Required</strong> · Lock via <code>roshi-linkedin-cli policy lock</code>.</p>
          <div style="display:flex;gap:8px">
            <button onclick="toggleReadOnly(true)">Enable Read-Only Mode</button>
            <button onclick="toggleReadOnly(false)">Disable Read-Only Mode</button>
          </div>
        </div>
      `;
    }} else if (tab === 'hosting') {{
      const h = await api('/api/v1/hosting');
      const share = await api('/api/v1/hosting/share').catch(() => null);
      el.innerHTML = `
        <div class="card">
          <h3>Local-Only vs Intranet (LAN) Hosting</h3>
          <p>Canonical URL: <a href="${{esc(h.canonical_url)}}" target="_blank">${{esc(h.canonical_url)}}</a> · Mode: <strong>${{esc(h.mode)}}</strong> · Token: <code>${{esc(h.token_preview || 'not set')}}</code></p>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            <button class="primary" onclick="setHosting('enable_intranet')">Enable Intranet (LAN) + QR</button>
            <button onclick="setHosting('disable_intranet')">Switch to Local Only</button>
            <button class="cyan-btn" onclick="setHosting('rotate_token')">Rotate Bearer Token</button>
          </div>
          ${{share && share.qr_svg ? `<div style="margin-top:14px;background:#fff;display:inline-block;padding:10px;border-radius:10px">${{share.qr_svg}}</div>` : ''}}
        </div>
      `;
    }}
  }} catch (err) {{
    el.innerHTML = `<div class="card"><h3>Error</h3><div style="color:var(--rose)">${{esc(err.message)}}</div></div>`;
  }}
}}

function pickBrowser(bid, label, el) {{
  state.selectedBrowser = bid;
  document.querySelectorAll('.browser-card').forEach(c => {{
    c.classList.remove('active');
    c.setAttribute('aria-pressed', 'false');
  }});
  if (el) {{
    el.classList.add('active');
    el.setAttribute('aria-pressed', 'true');
  }}
  const btn = document.getElementById('connectBtn');
  if (btn) btn.textContent = 'Connect LinkedIn via Live ' + label;
  api('/api/v1/browser/prefer', {{ method: 'POST', headers: {{'Content-Type':'application/json'}}, body: JSON.stringify({{ browser_id: bid }}) }}).catch(() => {{}});
}}

async function connectLinkedIn(surface) {{
  showLoader("Connecting LinkedIn via TWiN's Bridge…");
  try {{
    const res = await api('/api/v1/accounts/connect-browser', {{
      method: 'POST', headers: {{'Content-Type':'application/json'}},
      body: JSON.stringify({{ surface, browser_id: state.selectedBrowser }})
    }});
    toast('Connect result: ' + res.status);
    await refreshStatus();
    await loadTab();
  }} catch (e) {{ toast(e.message); }}
  finally {{ hideLoader(); }}
}}

async function syncSurface(surface) {{
  showLoader('Syncing LinkedIn ' + surface + '…');
  try {{
    const res = await api('/api/v1/sync', {{
      method: 'POST', headers: {{'Content-Type':'application/json'}},
      body: JSON.stringify({{ surface }})
    }});
    toast('Sync ' + surface + ': ' + res.status);
    await refreshStatus();
    await loadTab();
  }} catch (e) {{ toast(e.message); }}
  finally {{ hideLoader(); }}
}}
function syncActiveSurface() {{ syncSurface(state.activeSurface); }}

async function stageDraftPreview() {{
  const kind = document.getElementById('compKind').value;
  const target = document.getElementById('compTarget').value;
  const media = document.getElementById('compMedia').value.trim();
  const sched = document.getElementById('compSchedule').value.trim();
  const body = document.getElementById('compBody').value.trim();
  if (!body && !media) return toast('Enter content or a media path first.');
  try {{
    await api('/api/v1/drafts', {{
      method: 'POST', headers: {{'Content-Type':'application/json'}},
      body: JSON.stringify({{
        kind,
        title: kind === 'article' ? target : '',
        target_label: target || 'LinkedIn',
        media_paths: media ? [media] : [],
        scheduled_for: sched,
        body
      }})
    }});
    document.getElementById('compBody').value = '';
    document.getElementById('compMedia').value = '';
    document.getElementById('compSchedule').value = '';
    toast('Dry-run draft staged cleanly.');
    await refreshStatus();
    if (state.activeTab === 'drafts') loadTab();
  }} catch (e) {{ toast(e.message); }}
}}

async function runSearch() {{
  const q = document.getElementById('globalSearch').value.trim();
  if (!q) return;
  showLoader('Searching LinkedIn FTS5 vault…');
  try {{
    const res = await api('/api/v1/search?q=' + encodeURIComponent(q));
    document.getElementById('tabContent').innerHTML = `<div class="card"><h3>FTS5 Search: "${{esc(q)}}" (${{(res.results || []).length}} matches)</h3>` +
      ((res.results || []).map(r => `<div class="item-row"><div class="meta"><strong>${{esc(r.item_type)}}</strong><span>${{esc(r.author)}}</span><span>${{esc(r.surface)}}</span></div><div>${{esc(r.body)}}</div></div>`).join('') || '<div style="color:var(--muted)">No matches found.</div>') +
      '</div>';
  }} catch (e) {{ toast(e.message); }}
  finally {{ hideLoader(); }}
}}

async function runImport() {{
  const p = document.getElementById('importPath').value.trim();
  if (!p) return toast('Enter path to your LinkedIn export ZIP, folder, or CSV.');
  showLoader('Importing LinkedIn Archive…');
  try {{
    const res = await api('/api/v1/import', {{
      method: 'POST', headers: {{'Content-Type':'application/json'}},
      body: JSON.stringify({{ source_path: p }})
    }});
    toast('Imported ' + (res.imported?.files_processed || 0) + ' files.');
    await refreshStatus();
    switchTab('overview');
  }} catch (e) {{ toast(e.message); }}
  finally {{ hideLoader(); }}
}}

async function exportBundle() {{
  showLoader('Exporting SHA-256 Archive Bundle…');
  try {{
    const res = await api('/api/v1/export', {{ method: 'POST', headers: {{'Content-Type':'application/json'}}, body: '{{}}' }});
    toast('Exported bundle: ' + res.bundle_dir);
  }} catch (e) {{ toast(e.message); }}
  finally {{ hideLoader(); }}
}}

async function toggleReadOnly(val) {{
  try {{
    await api('/api/v1/policy', {{ method: 'POST', headers: {{'Content-Type':'application/json'}}, body: JSON.stringify({{ read_only_mode: val }}) }});
    toast('Policy updated.');
    loadTab();
  }} catch (e) {{ toast(e.message); }}
}}

async function setHosting(action) {{
  try {{
    await api('/api/v1/hosting', {{ method: 'POST', headers: {{'Content-Type':'application/json'}}, body: JSON.stringify({{ action }}) }});
    toast('Hosting updated: ' + action);
    await refreshStatus();
    loadTab();
  }} catch (e) {{ toast(e.message); }}
}}

function initStudioLocale() {{
  const SUPPORTED = ['en','es','fr','de','ja','ko','zh','ar','pt','hi'];
  function normLoc(t) {{
    if (!t) return '';
    const r = String(t).trim().replace(/_/g, '-');
    try {{
      if (typeof Intl !== 'undefined' && typeof Intl.Locale === 'function') {{
        const l = new Intl.Locale(r).language.toLowerCase();
        if (SUPPORTED.indexOf(l) !== -1) return l;
      }}
    }} catch (_) {{}}
    const b = r.split('-')[0].toLowerCase();
    return SUPPORTED.indexOf(b) !== -1 ? b : '';
  }}
  function detectLoc() {{
    try {{ const q = normLoc(new URLSearchParams(window.location.search || '').get('lang')); if (q) return q; }} catch (_) {{}}
    try {{ const s = normLoc(localStorage.getItem('roshi_locale')); if (s) return s; }} catch (_) {{}}
    const ls = [].concat(Array.isArray(navigator.languages) ? navigator.languages : [], navigator.language ? [navigator.language] : []);
    for (let i = 0; i < ls.length; i++) {{ const h = normLoc(ls[i]); if (h) return h; }}
    return 'en';
  }}
  function applyLoc(code, announce) {{
    const loc = normLoc(code) || 'en';
    document.documentElement.lang = loc;
    document.documentElement.dir = loc === 'ar' ? 'rtl' : 'ltr';
    const sel = document.getElementById('studioLangSelect');
    if (sel) sel.value = loc;
    if (announce) {{
      const live = document.getElementById('studioLiveStatus');
      if (live) live.textContent = 'Language: ' + loc;
    }}
  }}
  applyLoc(detectLoc(), false);
  const sel = document.getElementById('studioLangSelect');
  if (sel) {{
    sel.addEventListener('change', () => {{
      applyLoc(sel.value, true);
      try {{ localStorage.setItem('roshi_locale', sel.value); }} catch (_) {{}}
    }});
  }}
}}

if ('serviceWorker' in navigator && isCanonicalOrigin()) {{
  navigator.serviceWorker.register('/sw.js').catch(() => {{}});
}}
initStudioLocale();
initStudioTabsKeyboard();
initLayoutControls();
renderSurfaceNav();
refreshStatus().then(loadTab);
</script>
</body>
</html>
"""


def create_dashboard_handler(
    *,
    vault: LinkedInVault | None = None,
    state_dir: Path | None = None,
    port: int = DEFAULT_PORT,
) -> type[BaseHTTPRequestHandler]:
    cfg_dir = state_dir or get_default_config_dir()
    v = vault or LinkedInVault(config_dir=cfg_dir)
    browser = LinkedInBrowserController(vault=v, config_dir=cfg_dir)
    rest = LinkedInRestClient(vault=v, config_dir=cfg_dir)

    class LinkedInDashboardHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def _client_ip(self) -> str:
            try:
                return str(self.client_address[0])
            except Exception:
                return ""

        def _is_loopback(self) -> bool:
            return is_loopback_request(self._client_ip(), self.headers)

        def _check_auth(self) -> bool:
            ok, reason = authorize_request(self._client_ip(), self.headers, state_dir=cfg_dir)
            if not ok:
                self._send_json(403, {"error": reason})
            return ok

        def _send_bytes(self, status: int, body: bytes, content_type: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, status: int, obj: Any) -> None:
            raw = json.dumps(obj, indent=2, default=str).encode("utf-8")
            self._send_bytes(status, raw, "application/json; charset=utf-8")

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0:
                return {}
            raw = self.rfile.read(min(length, 2_000_000))
            data = json.loads(raw.decode("utf-8"))
            return data if isinstance(data, dict) else {}

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            qs = urllib.parse.parse_qs(parsed.query)

            if path == "/api/v1/health":
                self._send_json(
                    200,
                    {
                        "status": "ok",
                        "service_id": SERVICE_ID,
                        "service_name": SERVICE_NAME,
                        "version": __version__,
                        "canonical_url": f"{CANONICAL_URL}/",
                    },
                )
                return

            if path == "/manifest.webmanifest":
                self._send_bytes(
                    200,
                    json.dumps(build_web_manifest(), indent=2).encode("utf-8"),
                    "application/manifest+json; charset=utf-8",
                )
                return

            if path == "/sw.js":
                self._send_bytes(200, SERVICE_WORKER_JS.encode("utf-8"), "application/javascript; charset=utf-8")
                return

            if path.startswith("/assets/"):
                rel = path[len("/assets/") :].lstrip("/")
                if "/" in rel or "\\" in rel or ".." in rel:
                    self._send_json(400, {"error": "Invalid asset name"})
                    return
                asset_path = ASSETS_DIR / rel
                if not asset_path.is_file():
                    self._send_json(404, {"error": "Asset not found"})
                    return
                ctype = mimetypes.guess_type(asset_path.name)[0] or "application/octet-stream"
                self._send_bytes(200, asset_path.read_bytes(), ctype)
                return

            if not self._check_auth():
                return

            if path in ("/", "/index.html", "/setup"):
                self._send_bytes(200, _render_dashboard_html().encode("utf-8"), "text/html; charset=utf-8")
                return

            if path == "/api/v1/status":
                self._send_json(
                    200,
                    {
                        "service_id": SERVICE_ID,
                        "service_name": SERVICE_NAME,
                        "version": __version__,
                        "canonical_url": f"{CANONICAL_URL}/",
                        "vault": v.get_stats(),
                        "hosting": get_hosting_status(cfg_dir, port=port),
                        "ecosystem": get_ecosystem_status(),
                        "browser": get_browser_diagnostics(config_dir=cfg_dir),
                        "app_install": get_app_install_status(cfg_dir),
                    },
                )
                return

            if path == "/api/v1/accounts":
                self._send_json(200, {"accounts": v.list_accounts()})
                return
            if path == "/api/v1/conversations":
                self._send_json(200, {"conversations": v.list_conversations(limit=100)})
                return
            if path == "/api/v1/messages":
                cid = (qs.get("conversation_id") or [""])[0]
                if not cid:
                    self._send_json(400, {"error": "conversation_id is required"})
                    return
                self._send_json(200, {"messages": v.get_messages(cid, limit=200)})
                return
            if path == "/api/v1/posts":
                surf = (qs.get("surface") or [""])[0] or None
                self._send_json(200, {"posts": v.list_posts(surface=surf, limit=100)})
                return
            if path == "/api/v1/connections":
                self._send_json(200, {"connections": v.list_connections(limit=200)})
                return
            if path == "/api/v1/jobs":
                self._send_json(200, {"jobs": v.list_jobs(limit=100)})
                return
            if path == "/api/v1/notifications":
                self._send_json(200, {"notifications": v.list_notifications(limit=100)})
                return
            if path == "/api/v1/insights":
                self._send_json(200, {"insights": v.list_insights(limit=100)})
                return
            if path == "/api/v1/drafts":
                self._send_json(200, {"drafts": v.list_drafts()})
                return
            if path == "/api/v1/scheduled":
                self._send_json(200, {"scheduled_posts": v.list_scheduled_posts()})
                return
            if path == "/api/v1/search":
                q = (qs.get("q") or [""])[0]
                surf = (qs.get("surface") or [""])[0] or None
                self._send_json(200, {"query": q, "results": v.search(q, surface=surf, limit=50)})
                return
            if path == "/api/v1/policy":
                self._send_json(200, load_policy(cfg_dir).to_dict())
                return
            if path == "/api/v1/watch-rules":
                self._send_json(200, {"rules": v.list_watch_rules()})
                return
            if path == "/api/v1/audit":
                lim = int((qs.get("limit") or ["50"])[0])
                self._send_json(200, {"entries": v.list_audit_log(limit=lim)})
                return
            if path == "/api/v1/hosting":
                self._send_json(200, get_hosting_status(cfg_dir, port=port))
                return
            if path == "/api/v1/app/status":
                self._send_json(200, get_app_install_status(cfg_dir))
                return

            self._send_json(404, {"error": f"Unknown endpoint: {path}"})

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if not self._check_auth():
                return
            if not self._is_loopback():
                self._send_json(403, {"error": "Mutating actions are host-only and blocked from LAN clients."})
                return

            try:
                body = self._read_json()

                if path == "/api/v1/browser/prefer":
                    self._send_json(
                        200,
                        set_preferred_browser(
                            str(body.get("browser_id") or "chrome"),
                            profile_directory=str(body.get("profile_directory") or ""),
                            config_dir=cfg_dir,
                        ),
                    )
                    return

                if path == "/api/v1/accounts/connect-browser":
                    self._send_json(
                        200,
                        browser.connect_session(
                            surface=str(body.get("surface") or "feed"),
                            browser_id=body.get("browser_id"),
                            profile_directory=body.get("profile_directory"),
                            account_hint=body.get("account_hint"),
                        ),
                    )
                    return

                if path == "/api/v1/accounts/api-token":
                    self._send_json(
                        200,
                        store_api_credentials(
                            account_id=str(body.get("account_id") or ""),
                            access_token=str(body.get("access_token") or ""),
                            member_urn=str(body.get("member_urn") or ""),
                            organization_urn=str(body.get("organization_urn") or ""),
                            display_name=str(body.get("display_name") or ""),
                            handle=str(body.get("handle") or ""),
                            vault=v,
                            config_dir=cfg_dir,
                        ),
                    )
                    return

                if path == "/api/v1/sync":
                    self._send_json(
                        200,
                        browser.sync_surface(
                            surface=str(body.get("surface") or "feed"),
                            limit=int(body.get("limit") or 25),
                            target_url=str(body.get("target_url") or ""),
                        ),
                    )
                    return

                if path == "/api/v1/drafts":
                    draft = v.save_draft(
                        surface=str(body.get("surface") or "posts"),
                        kind=str(body.get("kind") or "post"),
                        title=str(body.get("title") or ""),
                        body=str(body.get("body") or ""),
                        target_label=str(body.get("target_label") or ""),
                        media_paths=body.get("media_paths") or [],
                        scheduled_for=str(body.get("scheduled_for") or ""),
                    )
                    self._send_json(200, {"status": "saved", "draft": draft})
                    return

                if path == "/api/v1/publish":
                    mode = str(body.get("mode") or "browser").lower()
                    if mode == "linkedin_api":
                        res = rest.publish_post(
                            account_id=str(body.get("account_id") or ""),
                            body=str(body.get("body") or ""),
                            visibility=str(body.get("visibility") or "PUBLIC"),
                            dry_run=bool(body.get("dry_run", True)),
                            confirm=bool(body.get("confirm", False)),
                        )
                    else:
                        res = browser.publish_browser_post(
                            body=str(body.get("body") or ""),
                            visibility=str(body.get("visibility") or "ANYONE"),
                            media_paths=body.get("media_paths"),
                            company_page_url=str(body.get("company_page_url") or ""),
                            schedule_at=str(body.get("schedule_at") or ""),
                            schedule_mode=str(body.get("schedule_mode") or "native"),
                            dry_run=bool(body.get("dry_run", True)),
                            confirm=bool(body.get("confirm", False)),
                        )
                    self._send_json(200, res)
                    return

                if path == "/api/v1/video/upload":
                    res = browser.upload_video_post(
                        video_path=str(body.get("video_path") or ""),
                        body=str(body.get("body") or ""),
                        video_title=str(body.get("video_title") or ""),
                        thumbnail_path=str(body.get("thumbnail_path") or ""),
                        captions_srt_path=str(body.get("captions_srt_path") or ""),
                        visibility=str(body.get("visibility") or "ANYONE"),
                        company_page_url=str(body.get("company_page_url") or ""),
                        schedule_at=str(body.get("schedule_at") or ""),
                        schedule_mode=str(body.get("schedule_mode") or "native"),
                        dry_run=bool(body.get("dry_run", True)),
                        confirm=bool(body.get("confirm", False)),
                    )
                    self._send_json(200, res)
                    return

                if path == "/api/v1/articles/publish":
                    res = browser.publish_article(
                        title=str(body.get("title") or ""),
                        body_markdown=str(body.get("body_markdown") or ""),
                        cover_image_path=str(body.get("cover_image_path") or ""),
                        newsletter_name=str(body.get("newsletter_name") or ""),
                        publish_commentary=str(body.get("publish_commentary") or ""),
                        save_as_linkedin_draft=bool(body.get("save_as_linkedin_draft", True)),
                        dry_run=bool(body.get("dry_run", True)),
                        confirm=bool(body.get("confirm", False)),
                    )
                    self._send_json(200, res)
                    return

                if path == "/api/v1/scheduled":
                    act = str(body.get("action") or "list").lower()
                    if act == "run_due":
                        self._send_json(200, browser.run_due_scheduled_posts(dry_run=bool(body.get("dry_run", True))))
                    elif act == "cancel":
                        sid = str(body.get("schedule_id") or "")
                        self._send_json(200, {"cancelled": v.cancel_scheduled_post(sid), "schedule_id": sid})
                    else:
                        self._send_json(200, {"scheduled_posts": v.list_scheduled_posts()})
                    return

                if path == "/api/v1/messages/send":
                    self._send_json(
                        200,
                        browser.send_browser_message(
                            recipient_or_thread=str(body.get("recipient_or_thread") or ""),
                            body=str(body.get("body") or ""),
                            dry_run=bool(body.get("dry_run", True)),
                            confirm=bool(body.get("confirm", False)),
                        ),
                    )
                    return

                if path == "/api/v1/import":
                    self._send_json(
                        200,
                        import_linkedin_export(
                            v,
                            str(body.get("source_path") or ""),
                            account_id=str(body.get("account_id") or ""),
                        ),
                    )
                    return

                if path == "/api/v1/export":
                    self._send_json(200, v.export_archive_bundle(surface=body.get("surface")))
                    return

                if path == "/api/v1/policy":
                    cur = load_policy(cfg_dir)
                    if "read_only_mode" in body:
                        cur.read_only_mode = bool(body["read_only_mode"])
                    if "require_dry_run_confirmation" in body:
                        cur.require_dry_run_confirmation = bool(body["require_dry_run_confirmation"])
                    saved = save_policy(cur, cfg_dir, from_cli=False)
                    self._send_json(200, saved.to_dict())
                    return

                if path == "/api/v1/hosting":
                    act = str(body.get("action") or "status").lower()
                    if act == "enable_intranet":
                        self._send_json(200, enable_intranet(cfg_dir, port=port))
                    elif act == "disable_intranet":
                        self._send_json(200, disable_intranet(cfg_dir, port=port))
                    elif act == "rotate_token":
                        self._send_json(200, rotate_token(cfg_dir, port=port))
                    else:
                        self._send_json(200, get_hosting_status(cfg_dir, port=port))
                    return

                if path == "/api/v1/app/install":
                    self._send_json(200, mark_app_install_state(installed=True, dismissed=False, state_dir=cfg_dir))
                    return
                if path == "/api/v1/app/dismiss-install":
                    self._send_json(200, mark_app_install_state(dismissed=True, state_dir=cfg_dir))
                    return
                if path == "/api/v1/app/open":
                    self._send_json(200, open_dashboard_window(port=port))
                    return

                self._send_json(404, {"error": f"Unknown endpoint: {path}"})
            except (PolicyLockedError, PolicyViolationError) as exc:
                self._send_json(403, {"error": str(exc)})
            except Exception as exc:
                self._send_json(400, {"error": str(exc)})

    def _get_lan_state(handler: Any) -> dict[str, Any]:
        hcfg = load_hosting_config(cfg_dir)
        actual_p = port
        try:
            actual_p = int(handler.server.server_address[1])
        except Exception:
            pass
        return {
            "intranet_enabled": hcfg.get("mode") == "intranet",
            "require_auth": bool(hcfg.get("require_auth", True)),
            "bearer_token": str(hcfg.get("bearer_token") or ""),
            "port": actual_p,
        }

    return wrap_handler_with_lan_share(
        LinkedInDashboardHandler,
        service_name=SERVICE_NAME,
        local_hostname=CANONICAL_HOSTNAME,
        get_state_fn=_get_lan_state,
    )


def serve_dashboard(
    *,
    port: int = DEFAULT_PORT,
    state_dir: Path | None = None,
    vault_dir: Path | None = None,
    blocking: bool = True,
) -> tuple[Any, int]:
    cfg_dir = state_dir or get_default_config_dir()
    vault = LinkedInVault(vault_dir=vault_dir, config_dir=cfg_dir)
    hcfg = load_hosting_config(cfg_dir)
    bind_host = "0.0.0.0" if hcfg.get("mode") == "intranet" else "127.0.0.1"
    handler_cls = create_dashboard_handler(vault=vault, state_dir=cfg_dir, port=port)
    httpd, actual_port, _fell_back = bind_http_server_with_fallback(
        ThreadingHTTPServer, bind_host, int(port), handler_cls
    )
    if port != 0:
        register_with_server_manager(
            port=actual_port,
            expected_exposure="intranet" if hcfg.get("mode") == "intranet" else "local_only",
        )
    if blocking:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            httpd.server_close()
    else:
        t = threading.Thread(target=httpd.serve_forever, daemon=True)
        t.start()
    return httpd, actual_port
