# Deployment security

Stdio is the preferred local/headless mode when an MCP client launches this
server directly. It does not open an HTTP listener. For HTTP or SSE deployment,
the server binds to `127.0.0.1` by default so a process cannot accidentally
publish the MCP endpoint on every host interface.

## Readiness and health

`GET /health` is a liveness check. It only confirms that the HTTP process can
answer and does not claim that TradingView is usable.

`GET /ready` is a bounded readiness check. It performs no live network call:
provider dependency availability is the initial state, and successful or
failed provider requests update the last-known state. It returns `200` with
`status: ready` when the provider is available and `503` with
`status: not_ready` when the provider prerequisite is unavailable. This keeps
startup probes safe while allowing an observed provider failure to remove the
service from traffic.

## Network exposure requirements

Do not expose the HTTP/SSE listener directly to the public internet. This
service does not provide the deployment boundary for authentication, TLS, or
traffic policy. Put it behind an authenticated reverse proxy or keep it on a
private network with an equivalent identity and access boundary.

If public or cross-host access is required, `0.0.0.0` must be an explicit
operator choice through `--host 0.0.0.0` or `FASTMCP_HOST=0.0.0.0`; it is never
the default. That bind address listens on all interfaces, so it requires an
authenticated reverse proxy or private boundary that provides, at minimum:

- authentication and authorization for MCP, HTTP, and SSE requests;
- TLS from clients to the boundary, with secure proxy-to-service transport when
  the private network is not trusted;
- rate limiting and connection/concurrency limits for `/mcp`, SSE streams, and
  expensive provider-backed tool calls;
- request size, idle timeout, and maximum stream lifetime limits;
- restricted firewall/security-group access to the proxy or approved private
  callers only.

Health and readiness endpoints should be limited to load-balancer or
operations networks. Do not treat a `200 /health` response as authorization to
use the MCP endpoint.

Example of an explicitly private, reverse-proxy-bound launch:

```bash
FASTMCP_HOST=0.0.0.0 FASTMCP_PORT=8000 \
  uv run mcp-tradingview --transport http --host 0.0.0.0 --port 8000 --path /mcp
```

The reverse proxy must enforce the authentication, TLS, and rate-limiting
policy before forwarding to this listener. Prefer a loopback bind when the
proxy runs on the same host:

```bash
uv run mcp-tradingview --transport http --host 127.0.0.1 --port 8000 --path /mcp
```
