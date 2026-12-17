"""Roshi's LinkedIn MCP — 100% Local-First LinkedIn Integration powered by TWiN's Bridge MV3.

Covers LinkedIn Profile, Feed & Posts, Messaging, Network/Connections, Company Pages,
Jobs, Notifications, Analytics, DPAPI-encrypted Official LinkedIn REST API, and
Offline LinkedIn Data Export (ZIP/CSV) ingestion into a local SHA-256 SQLite FTS5 vault.
"""

from __future__ import annotations

__version__ = "0.1.1"
SERVICE_ID = "roshi-linkedin-mcp"
SERVICE_NAME = "Roshi's LinkedIn MCP"
CANONICAL_HOSTNAME = "roshi.linkedin.local"
CANONICAL_URL = f"https://{CANONICAL_HOSTNAME}"
DEFAULT_DASHBOARD_PORT = 8808
DEFAULT_MCP_HTTP_PORT = 8908

SUPPORTED_SURFACES: tuple[str, ...] = (
    "feed",
    "posts",
    "messaging",
    "network",
    "profile",
    "company_pages",
    "jobs",
    "notifications",
    "analytics",
)

SURFACE_META: dict[str, dict[str, str]] = {
    "feed": {
        "label": "Home Feed",
        "web_url": "https://www.linkedin.com/feed/",
        "domain": "linkedin.com",
        "accent": "#0a66c2",
    },
    "posts": {
        "label": "Posts & Activity",
        "web_url": "https://www.linkedin.com/in/me/recent-activity/all/",
        "domain": "linkedin.com",
        "accent": "#38bdf8",
    },
    "messaging": {
        "label": "Messaging",
        "web_url": "https://www.linkedin.com/messaging/",
        "domain": "linkedin.com",
        "accent": "#0a66c2",
    },
    "network": {
        "label": "My Network",
        "web_url": "https://www.linkedin.com/mynetwork/",
        "domain": "linkedin.com",
        "accent": "#d4a853",
    },
    "profile": {
        "label": "Profile",
        "web_url": "https://www.linkedin.com/in/me/",
        "domain": "linkedin.com",
        "accent": "#38bdf8",
    },
    "company_pages": {
        "label": "Company Pages",
        "web_url": "https://www.linkedin.com/company/",
        "domain": "linkedin.com",
        "accent": "#d4a853",
    },
    "jobs": {
        "label": "Jobs",
        "web_url": "https://www.linkedin.com/jobs/",
        "domain": "linkedin.com",
        "accent": "#34d399",
    },
    "notifications": {
        "label": "Notifications",
        "web_url": "https://www.linkedin.com/notifications/",
        "domain": "linkedin.com",
        "accent": "#f59e0b",
    },
    "analytics": {
        "label": "Creator Analytics",
        "web_url": "https://www.linkedin.com/dashboard/",
        "domain": "linkedin.com",
        "accent": "#38bdf8",
    },
}
