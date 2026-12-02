# opencloud-mcp-gateway

An OAuth gateway that makes the official
[OpenCloud MCP server](https://github.com/opencloud-eu/opencloud-mcp) usable as a
[claude.ai custom connector](https://support.claude.com/en/articles/11175166).

The official server signs remote callers in with an app token over Basic auth, or
with OpenID Connect token exchange (RFC 8693). claude.ai connectors send neither a
Basic header nor work with an identity provider that lacks token exchange (Authelia,
OpenCloud's built-in IdP). This gateway closes that gap and adds nothing else:

- it runs the official binary as a stdio subprocess, as **one** OpenCloud user;
- it serves that server's tools, resources and prompts over streamable HTTP;
- callers sign in with GitHub, and only the GitHub logins you list get in.

No tool is reimplemented here. What the model can do is whatever the official
server offers for the version baked into the image (see `OPENCLOUD_MCP_VERSION`
in the `Dockerfile`).

## What the caller can reach

Everything the configured OpenCloud user can reach, with that user's
permissions. OpenCloud enforces them, not this gateway. Use a dedicated user
that is a member of only the spaces you want exposed, and start read-only
(the default).

Anyone on `ALLOWED_GITHUB_USERS` acts as that one OpenCloud user. There is no
per-caller mapping.

## Configuration

Any secret can be given as `<NAME>_FILE` pointing at a file (Docker secrets).

| Variable | Required | Meaning |
|---|---|---|
| `OPENCLOUD_URL` | yes | Base URL of OpenCloud, e.g. `https://cloud.example.com` |
| `OPENCLOUD_USER` | yes | The user the app token belongs to |
| `OPENCLOUD_APP_TOKEN[_FILE]` | yes | That user's app token |
| `OPENCLOUD_MCP_READ_ONLY` | no | `true` (default) offers only tools that change nothing; `false` adds write, move, delete, share |
| `OPENCLOUD_MCP_TOOLSETS` | no | Comma-separated toolsets to offer: `spaces, files, search, trash, versions, sharing, people, tags, activity, apps`. Default: all |
| `OPENCLOUD_MCP_BIN` | no | Path of the official binary. Default `opencloud-mcp` (in the image) |
| `MCP_BASE_URL` | with auth | Public `https://` URL of this gateway |
| `GITHUB_CLIENT_ID[_FILE]` | with auth | GitHub OAuth App client ID |
| `GITHUB_CLIENT_SECRET[_FILE]` | with auth | GitHub OAuth App client secret |
| `ALLOWED_GITHUB_USERS` | with auth | Comma-separated GitHub logins allowed in |
| `CONSENT_MODE` | no | `external` (default), `true`, `remember`, `false` |
| `ALLOWED_CLIENT_REDIRECT_URIS` | no | Redirect-URI patterns of OAuth clients that may register. Default: claude.ai callback and localhost |
| `HOST`, `PORT`, `MCP_PATH` | no | `0.0.0.0`, `8000`, `/mcp` |

Without the GitHub variables the gateway runs **unauthenticated**: anyone who
reaches it acts as the OpenCloud user. That is for local testing only.

## Setup

### 1. App token

On the OpenCloud host, for the dedicated user:

```console
docker exec opencloud opencloud auth-app create --user-name=<user> --expiration=2160h
```

The token is a multi-word passphrase. Store it in the secret file as one line.
App tokens expire, and the official server reads the token once at start: put the
new token in the secret file and restart the container before the old one ends.

### 2. GitHub OAuth App

GitHub → Settings → Developer settings → OAuth Apps → New OAuth App:

- Homepage URL: `https://opencloud-mcp.example.com`
- Authorization callback URL: `https://opencloud-mcp.example.com/auth/callback`

Generate a client secret. Put the client ID and secret into the two secret files.

### 3. Run

See [`compose.example.yml`](compose.example.yml). The gateway must be reachable
from the public internet at `MCP_BASE_URL`: Claude connects from Anthropic's
servers, also for Claude Desktop.

Mount a volume at `/data`. FastMCP keeps the OAuth client registrations there;
without it every redeploy forces you to re-add the connector. The secret files
must be readable by the container user (uid 10001, or the `user:` you set).

### 4. Add the connector

claude.ai → Settings → Connectors → Add custom connector, URL
`https://opencloud-mcp.example.com/mcp`. Sign in with GitHub when asked.

## Development

```console
uv sync
uv run pytest -q
```

Local run without auth, against a real OpenCloud, with the official binary on `PATH`:

```console
OPENCLOUD_URL=https://cloud.example.com OPENCLOUD_USER=agent OPENCLOUD_APP_TOKEN='<app token>' \
  HOST=127.0.0.1 uv run opencloud-mcp-gateway
```

## Notes

- Each MCP session starts its own short-lived process of the official server.
  The proxy opens a session per request and the official server accepts one
  `initialize` per stdio connection, so a shared process does not work.
- The official server is in "lab" status and names the OpenCloud version it is
  tested with in its README. Check that before raising `OPENCLOUD_MCP_VERSION`.

## License

MIT. The official OpenCloud MCP server in the image is Apache 2.0.
