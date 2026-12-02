# The official OpenCloud MCP server; this image only adds the OAuth gateway.
ARG OPENCLOUD_MCP_VERSION=0.2
FROM opencloudeu/opencloud-mcp:${OPENCLOUD_MCP_VERSION} AS upstream

FROM python:3.12-slim

COPY --from=upstream /usr/bin/opencloud-mcp /usr/local/bin/opencloud-mcp

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir .

# /data persists FastMCP's OAuth client registrations across restarts —
# mount a volume there or connected clients must re-authorize after redeploys.
RUN useradd -r -u 10001 mcp && mkdir -p /data && chown mcp:mcp /data
USER mcp
ENV FASTMCP_HOME=/data \
    HOME=/data \
    HOST=0.0.0.0 \
    PORT=8000

EXPOSE 8000
CMD ["opencloud-mcp-gateway"]
