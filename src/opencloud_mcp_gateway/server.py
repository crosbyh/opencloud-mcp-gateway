"""OAuth gateway in front of the official OpenCloud MCP server.

The official server (github.com/opencloud-eu/opencloud-mcp) signs remote
callers in with an app token over Basic auth, or with OpenID Connect token
exchange (RFC 8693). claude.ai custom connectors can do neither against an
identity provider without token exchange, so this gateway:

  * runs the official binary as a stdio subprocess, as ONE OpenCloud user
    (an app token), and
  * serves its tools over streamable HTTP behind a GitHub OAuth login limited
    to an allowlist of GitHub users.

Every tool, resource and prompt is the official server's; nothing is
reimplemented here.

Configuration is environment-driven; any secret can alternatively be supplied
via a companion <NAME>_FILE variable pointing at a file (Docker secrets).

OpenCloud:
  OPENCLOUD_URL                base URL, e.g. https://cloud.example.com  (required)
  OPENCLOUD_USER               user the app token belongs to             (required)
  OPENCLOUD_APP_TOKEN[_FILE]   that user's app token                     (required)
  OPENCLOUD_MCP_READ_ONLY      true (default) | false — offer only tools that
                               change nothing
  OPENCLOUD_MCP_TOOLSETS       comma-separated toolsets to offer (default: all)
  OPENCLOUD_MCP_BIN            path of the official binary (default: opencloud-mcp)

Connector auth (omit all to run unauthenticated — local testing only):
  GITHUB_CLIENT_ID[_FILE]      GitHub OAuth App client ID
  GITHUB_CLIENT_SECRET[_FILE]  GitHub OAuth App client secret
  MCP_BASE_URL                 public URL of this server
  ALLOWED_GITHUB_USERS         comma-separated GitHub logins allowed in
  CONSENT_MODE                 external (default) | true | remember | false
  ALLOWED_CLIENT_REDIRECT_URIS comma-separated redirect-URI patterns
                               (default: claude.ai callback + localhost)

HTTP:
  HOST (0.0.0.0)  PORT (8000)  MCP_PATH (/mcp)
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
from pathlib import Path

from fastmcp import FastMCP

logger = logging.getLogger("opencloud-mcp-gateway")

INSTRUCTIONS = """\
Read, search and manage files in the user's OpenCloud.

All access happens as one dedicated OpenCloud account: you see the spaces that
account can see, with that account's permissions. Start with list_spaces to
find where files live. The server may be running read-only, in which case the
tools that write, move, delete or share are not offered at all.
"""


def env_or_file(name: str) -> str | None:
    value = os.environ.get(name)
    if value:
        return value
    path = os.environ.get(f"{name}_FILE")
    if path:
        return Path(path).read_text().strip()
    return None


def _fail(msg: str):
    print(f"error: {msg}", file=sys.stderr)
    raise SystemExit(1)


def _truthy(value: str) -> bool:
    return value.strip().lower() in ("1", "true", "yes", "on")


def build_upstream():
    """Return a factory of stdio transports that run the official server as one user.

    A factory, not one transport: the proxy opens a fresh MCP session per
    request, sessions overlap when a client calls tools concurrently, and the
    official server takes exactly one `initialize` per stdio connection. So each
    session gets its own short-lived process (a Go binary, starts in ms).
    """
    url = os.environ.get("OPENCLOUD_URL") or _fail(
        "OPENCLOUD_URL is required (e.g. https://cloud.example.com)")
    user = os.environ.get("OPENCLOUD_USER") or _fail(
        "OPENCLOUD_USER is required — the user the app token belongs to")
    token = env_or_file("OPENCLOUD_APP_TOKEN") or _fail(
        "OPENCLOUD_APP_TOKEN (or OPENCLOUD_APP_TOKEN_FILE) is required — create one "
        "with `opencloud auth-app create --user-name=<user> --expiration=<duration>`"
    )
    binary = os.environ.get("OPENCLOUD_MCP_BIN", "opencloud-mcp")
    resolved = shutil.which(binary) or _fail(
        f"official server binary {binary!r} not found — set OPENCLOUD_MCP_BIN")

    read_only = _truthy(os.environ.get("OPENCLOUD_MCP_READ_ONLY", "true"))
    args = ["--read-only"] if read_only else []
    toolsets = os.environ.get("OPENCLOUD_MCP_TOOLSETS", "").strip()
    if toolsets:
        args += ["--toolsets", toolsets]
    logger.info("upstream: %s as %s (%s%s)", url, user,
                "read-only" if read_only else "READ-WRITE",
                f", toolsets={toolsets}" if toolsets else "")

    from fastmcp.client.transports import StdioTransport

    # The subprocess gets ONLY what it needs: no GitHub secrets, no gateway env.
    env = {
        "OPENCLOUD_URL": url,
        "OPENCLOUD_USER": user,
        "OPENCLOUD_APP_TOKEN": token,
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", "/tmp"),
    }
    for passthrough in ("TZ", "SSL_CERT_FILE", "SSL_CERT_DIR"):
        if os.environ.get(passthrough):
            env[passthrough] = os.environ[passthrough]
    def make_transport() -> StdioTransport:
        return StdioTransport(command=resolved, args=list(args), env=dict(env),
                              keep_alive=False)

    return make_transport


def _github_user_allowlist(allowed: set[str]):
    """AuthCheck: only the listed GitHub logins may call anything."""
    def check(ctx) -> bool:
        token = ctx.token
        if token is None:
            return False
        login = ((getattr(token, "claims", None) or {}).get("login") or "").lower()
        if login in allowed:
            return True
        logger.warning("denied authenticated GitHub user %r (not in allowlist)", login)
        return False
    return check


def build_auth():
    """Return (auth_provider, middleware) from env; (None, []) means unauthenticated."""
    client_id = env_or_file("GITHUB_CLIENT_ID")
    client_secret = env_or_file("GITHUB_CLIENT_SECRET")
    if not client_id and not client_secret:
        logger.warning(
            "running UNAUTHENTICATED — anyone who can reach this server acts as the "
            "configured OpenCloud user. Only use this for local testing; set "
            "GITHUB_CLIENT_ID / GITHUB_CLIENT_SECRET / MCP_BASE_URL / "
            "ALLOWED_GITHUB_USERS for real deployments."
        )
        return None, []
    if not (client_id and client_secret):
        _fail("GITHUB_CLIENT_ID and GITHUB_CLIENT_SECRET must both be set (or neither)")
    base_url = os.environ.get("MCP_BASE_URL") or _fail(
        "MCP_BASE_URL is required when auth is enabled (the public https:// URL of this server)"
    )
    allowed = {u.strip().lower() for u in os.environ.get("ALLOWED_GITHUB_USERS", "").split(",")
               if u.strip()}
    if not allowed:
        _fail("ALLOWED_GITHUB_USERS is required when auth is enabled — otherwise ANY "
              "GitHub account could access your files")

    consent_raw = os.environ.get("CONSENT_MODE", "external").lower()
    if consent_raw not in ("true", "false", "remember", "external"):
        _fail("CONSENT_MODE must be one of: external, true, remember, false")
    consent = {"true": True, "false": False}.get(consent_raw, consent_raw)

    redirect_uris = [u.strip() for u in os.environ.get(
        "ALLOWED_CLIENT_REDIRECT_URIS",
        "https://claude.ai/api/mcp/auth_callback,http://localhost:*,http://127.0.0.1:*",
    ).split(",") if u.strip()]

    from fastmcp.server.auth.providers.github import GitHubProvider
    from fastmcp.server.middleware import AuthMiddleware

    provider = GitHubProvider(client_id=client_id, client_secret=client_secret,
                              base_url=base_url,
                              require_authorization_consent=consent,
                              allowed_client_redirect_uris=redirect_uris)
    return provider, [AuthMiddleware(auth=_github_user_allowlist(allowed))]


def create_server(upstream=None) -> FastMCP:
    """Build the gateway. `upstream` is anything create_proxy accepts (tests pass a FastMCP)."""
    auth, middleware = build_auth()
    settings = dict(name="OpenCloud", instructions=INSTRUCTIONS,
                    auth=auth, middleware=middleware)
    if upstream is not None:
        from fastmcp.server import create_proxy

        return create_proxy(upstream, **settings)

    from fastmcp.server.providers.proxy import FastMCPProxy, ProxyClient

    make_transport = build_upstream()
    return FastMCPProxy(client_factory=lambda: ProxyClient(make_transport()), **settings)


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    server = create_server()
    server.run(
        transport="http",
        host=os.environ.get("HOST", "0.0.0.0"),
        port=int(os.environ.get("PORT", "8000")),
        path=os.environ.get("MCP_PATH", "/mcp"),
    )


if __name__ == "__main__":
    main()
