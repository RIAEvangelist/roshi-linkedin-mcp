<!-- mcp-name: io.github.RIAEvangelist/roshi-linkedin-mcp -->

<p align="center">
  <a href="https://riaevangelist.github.io/roshi-linkedin-mcp/">
    <img src="assets/roshi-linkedin-mcp-header.png" alt="Roshi's LinkedIn MCP — Powered by TWiN's Bridge MV3" width="100%" />
  </a>
</p>

<h1 align="center">Roshi's LinkedIn MCP</h1>

<p align="center">
  <strong>100% Local-First LinkedIn MCP Powered by TWiN's Bridge MV3</strong><br/>
  Profile · Feed &amp; Posts · Messaging · Connections · Company Pages · Jobs · Creator Analytics · Official REST API · Offline ZIP/CSV Importer · SHA-256 SQLite FTS5 Vault
</p>

<p align="center">
  <a href="https://riaevangelist.github.io/roshi-linkedin-mcp/"><strong>Documentation Site</strong></a> ·
  <a href="https://riaevangelist.github.io/roshi-linkedin-mcp/surfaces.html">Surfaces &amp; TWiN's Bridge</a> ·
  <a href="https://riaevangelist.github.io/roshi-linkedin-mcp/tools.html">MCP Tools &amp; CLI</a> ·
  <a href="https://riaevangelist.github.io/roshi-linkedin-mcp/security.html">Privacy &amp; Safety</a> ·
  <a href="https://github.com/RIAEvangelist/roshi-linkedin-mcp"><strong>GitHub Repository</strong></a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-0.1.2-d4a853?style=flat-square" alt="Version 0.1.2" />
  <img src="https://img.shields.io/badge/python-%3E%3D3.10-38bdf8?style=flat-square" alt="Python >=3.10" />
  <img src="https://img.shields.io/badge/MCP-2.x-d4a853?style=flat-square" alt="MCP 2.x" />
  <img src="https://img.shields.io/badge/AI%20Hosts-Hermes%20%7C%20Antigravity%20%7C%20Claude%20%7C%20Codex%20%7C%20OpenClaw%20%7C%20VS%20Code-0e192c?style=flat-square" alt="Multi-AI Hosts" />
  <img src="https://img.shields.io/badge/platforms-Windows%20%7C%20macOS%20%7C%20Linux-34d399?style=flat-square" alt="Windows | macOS | Linux" />
  <img src="https://img.shields.io/badge/license-MIT-94a3b8?style=flat-square" alt="MIT License" />
</p>

<p align="center">
  <strong>Available On:</strong>
  <a href="https://github.com/RIAEvangelist/roshi-linkedin-mcp">GitHub</a> ·
  <a href="https://pypi.org/project/roshi-linkedin-mcp/">PyPI</a> ·
  <a href="https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.RIAEvangelist/roshi-linkedin-mcp">Official MCP Registry</a> ·
  <a href="https://glama.ai/mcp/servers/@RIAEvangelist/roshi-linkedin-mcp">Glama Directory</a>
</p>


<p align="center">
  <a href="https://glama.ai/mcp/servers/@RIAEvangelist/roshi-linkedin-mcp">
    <img width="380" height="200" src="https://glama.ai/mcp/servers/@RIAEvangelist/roshi-linkedin-mcp/badge" alt="Roshi's LinkedIn MCP on Glama" />
  </a>
</p>

> **100% Local-First Notice:** `roshi-linkedin-mcp` is designed to be **installed and run locally on your own machine, device, or private server** — never a cloud SaaS. All encrypted API tokens, SQLite FTS5 vaults, watch rules, and SHA-256 archive bundles stay strictly on hardware you control (`%LOCALAPPDATA%\TWiN\Roshi-MCP\linkedin\` on Windows, `~/Library/Application Support/TWiN/Roshi-MCP/linkedin/` on macOS, `~/.local/share/TWiN/Roshi-MCP/linkedin/` on Linux). Optional Intranet (LAN) Studio access is strictly opt-in with Bearer authentication and offline QR pairing.

---

## LinkedIn Surface Coverage

| Surface | Live Browser via TWiN's Bridge MV3 | Official LinkedIn REST API | Offline Export Importer | Dry-Run-Safe Outbound |
|---|---|---|---|---|
| **Home Feed & Posts** | Live feed & recent activity sync, native **Delayed / Scheduled Posts**, **Video Uploads** (`.mp4`/`.mov` + `.srt` captions + thumbnails), & **Long-Form Articles** (`/article/new/`) | `/rest/posts` publishing | `Shares.csv` / `Comments.csv` | Dry-run staged posts, schedules, videos, articles & comments |
| **Messaging** | Live Messaging threads & message bubbles | — | `messages.csv` (chain-of-custody) | Dry-run-gated live browser DMs |
| **Profile & Company Pages** | Member & Company Page inspector | `/v2/userinfo` identity verification | `Profile.csv` | Company Page dry-run posts |
| **My Network** | Live connections & pending invitations | — | `Connections.csv` (preamble-safe) & `Invitations.csv` | Read-only / anti-spam safeguarded |
| **Jobs & Notifications** | Saved, recommended & applied jobs + alerts | — | `Job Applications.csv` & `Saved Jobs.csv` | Local watch rules & search |
| **Creator Analytics** | Impressions, followers & profile view snapshots | — | Archive rollups | Local insights history |

---

## Key Capabilities

- **TWiN's Bridge MV3 First (Zero CDP Prompts, Zero Browser Freeze)**: Uses **TWiN's Bridge** browser extension natively to connect to your signed-in Chrome/Edge LinkedIn profile without triggering Chrome's remote-debugging prompts, without freezing tabs, and with Roshi's luminous gold/cyan **"Under Agent Control"** tab indicator.
- **First-Class Hermes & Open-Source AI Support**: Works seamlessly with **Hermes, OpenClaw, goose, Cline, Continue, Ollama/local agents, VS Code / GitHub Copilot, Antigravity, Claude Code, and Codex** via standard MCP (`stdio` + Streamable HTTP), standalone `roshi-linkedin-cli`, and a local REST API (`https://roshi.linkedin.local/`).
- **Offline LinkedIn Data Export Importer**: Drop any LinkedIn "Get a copy of your data" ZIP archive, extracted folder, or CSV (`Connections.csv`, `messages.csv`, `Shares.csv`, `Comments.csv`, `Profile.csv`, `Job Applications.csv`, `Saved Jobs.csv`) to index years of LinkedIn history into SQLite FTS5 — automatically skipping LinkedIn's multi-line `Notes:` preamble header.
- **DPAPI / Authenticated Encrypted API Token Vault**: Optional LinkedIn OAuth2 / REST API tokens are encrypted at rest via Windows DPAPI (or `0600` PBKDF2-HMAC-SHA256 on macOS/Linux) and automatically scrubbed from all logs and responses.
- **Dry-Run-Gated Mutations & CLI-Locked Privacy Policy**: Every outbound post, comment, or message defaults to `dry_run=True` preview and requires explicit `dry_run=False, confirm=True`. Lock ignore lists, redaction rules, or strict `read_only_mode` from the CLI (`roshi-linkedin-cli policy lock`).
- **Roshi's LinkedIn Studio (`https://roshi.linkedin.local/`)**: Resizable & collapsible side rails, Theater (`T`) and Fullscreen (`F`) modes, Zen Mokugyo loader, offline QR Intranet sharing, and native chromeless desktop app launch (`open_dashboard`).

---

## Quick Start

### 1. Install via `pip` or Zero-Touch `bootstrap_mcp.py`

```bash
git clone https://github.com/RIAEvangelist/roshi-linkedin-mcp.git
cd roshi-linkedin-mcp
pip install -e .
```

### 2. Connect to Any AI Host (Hermes, Antigravity, Claude Code, Codex, VS Code, OpenClaw)

```json
{
  "mcpServers": {
    "roshi-linkedin-mcp": {
      "command": "python",
      "args": ["/path/to/roshi-linkedin-mcp/bootstrap_mcp.py"]
    }
  }
}
```

### 3. Standalone CLI & Studio Dashboard

```bash
roshi-linkedin-cli doctor
roshi-linkedin-cli connect
roshi-linkedin-cli sync messaging
roshi-linkedin-cli import ~/Downloads/Basic_LinkedInDataExport.zip
roshi-linkedin-cli search "partnership"
roshi-linkedin-cli hosting open-dashboard
roshi-linkedin-cli policy lock
```

---

## License

MIT © [RIAEvangelist (Roshi)](https://github.com/RIAEvangelist)

---

## Accessibility & Internationalization (WAI-ARIA 1.2 + 10 Locales)

The documentation site and local status/intranet UI ([`site/i18n.js`](site/i18n.js), [`linkedin_mcp/dashboard.py`](linkedin_mcp/dashboard.py), [`linkedin_mcp/hosting.py`](linkedin_mcp/hosting.py), [`linkedin_mcp/lan_share.py`](linkedin_mcp/lan_share.py)) provide accessible, localized interfaces:

- **WAI-ARIA 1.2 & Keyboard Ergonomics:** Semantic landmarks, skip-to-content navigation, accessible labels/status announcements, responsive mobile layouts, and keyboard focus management.
- **10 Languages with RTL Support (`Intl.Locale`):** Browser auto-detection and switcher support for `en`, `es`, `fr`, `de`, `ja`, `ko`, `zh`, `ar` (RTL `dir="rtl"`), `pt`, `hi`.

---

## The Wizard Nexus & Roshi Ecosystem

**Roshi's LinkedIn MCP** (`v0.1.2`) is built by **RIAEvangelist (Roshi)** as part of **The Wizard Nexus (TWiN)** local-first LinkedIn archive, messaging, and human-gated publishing workflow ecosystem:

- **The Wizard Nexus:** [https://thewizardnexus.com/](https://thewizardnexus.com/) | **Technology & Architecture:** [https://thewizardnexus.com/technology.html](https://thewizardnexus.com/technology.html)
- **Roshi MCP Environment & Storefront:** [https://roshi.thewizardnexus.com/](https://roshi.thewizardnexus.com/)
- **Companion TWiN Platforms:** **Redress** ([https://redress.thewizardnexus.com/](https://redress.thewizardnexus.com/)) | **Sentinel** ([https://sentinel.thewizardnexus.com/](https://sentinel.thewizardnexus.com/)) | **PreCrisis** ([https://precrisis.ai/](https://precrisis.ai/))
- **Documentation Site:** [https://riaevangelist.github.io/roshi-linkedin-mcp/](https://riaevangelist.github.io/roshi-linkedin-mcp/)

**Licensing:** MIT License; see [LICENSE](LICENSE). Commercial storefront and ecosystem information: [https://roshi.thewizardnexus.com/](https://roshi.thewizardnexus.com/).
