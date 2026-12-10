"""MCP server exposing the knowledge base as three tools (mcp 1.x FastMCP API).

  HTTP (streamable-HTTP):  python3 mcp_server.py            -> http://127.0.0.1:8000/mcp
                           header  X-API-Key: <key>
  stdio:                   KB_API_KEY=<key> python3 mcp_server.py --stdio

Authentication happens before any tool runs: in ASGI middleware for HTTP, at startup for
stdio. The tools take no team or key argument. They read the Principal from a contextvar
that only the authentication code sets, so a caller cannot choose whose access they get.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from contextvars import ContextVar

import anyio
from mcp.server.fastmcp import FastMCP
from starlette.responses import JSONResponse

import audit
from auth import Principal, verify
from service import KnowledgeService

log = logging.getLogger("mcp_server")

# Set only by APIKeyMiddleware (HTTP) or at startup (stdio). Default None = not authenticated,
# which the service rejects, so a tool reached without authentication fails closed.
current_principal: ContextVar[Principal | None] = ContextVar("current_principal", default=None)

# stateless_http: each HTTP request is authenticated on its own and handled inside that
# request's task, so the contextvar set by the middleware is the one the tool sees. In
# stateful mode a session's handler task outlives the first request and would keep that
# request's Principal. json_response: plain JSON replies instead of an SSE stream.
mcp = FastMCP("secure-knowledge", stateless_http=True, json_response=True)
service = KnowledgeService()


# The tools are async and push the blocking work (embedding, reranking, Chroma) to a worker
# thread, so one slow search does not stall every other request on the event loop.
# The Principal is read here, on the event loop, and passed in explicitly.

@mcp.tool()
async def search_knowledge(query: str) -> dict:
    """Search the company knowledge base (policies, handbook, runbooks) for passages relevant
    to the query. Returns up to 5 passages with citations, or a not_found response.
    Results only ever come from documents your API key is allowed to see."""
    return await anyio.to_thread.run_sync(service.search_knowledge, current_principal.get(), query)


@mcp.tool()
async def get_document_section(doc_id: str, section_id: str) -> dict:
    """Return the full text of one section, by doc_id and section_id (as given by
    search_knowledge or list_sources). Returns not_found if it is not available to you."""
    return await anyio.to_thread.run_sync(service.get_document_section, current_principal.get(),
                                          doc_id, section_id)


@mcp.tool()
async def list_sources() -> dict:
    """List the documents available to you (latest version only): title, doc_id, version,
    date and section headings with their section_ids."""
    return await anyio.to_thread.run_sync(service.list_sources, current_principal.get())


class APIKeyMiddleware:
    """Pure ASGI middleware: reject requests without a valid X-API-Key with 401.

    It wraps the whole MCP app, so every path and method (POST, GET, DELETE) is covered and
    no MCP code runs for an unauthenticated request. Missing, wrong and revoked keys get the
    identical 401. The audit line records the endpoint as the tool: the request body is not
    parsed for unauthenticated callers (it is untrusted, and they get nothing either way).
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":  # lifespan events start the MCP session manager
            return await self.app(scope, receive, send)
        start = time.perf_counter()
        raw_key = dict(scope["headers"]).get(b"x-api-key", b"").decode("latin-1")
        principal = verify(raw_key)
        if principal is None:
            audit.record(f"http {scope['method']} {scope['path']}", None, None, "unauthorized", 0,
                         (time.perf_counter() - start) * 1000)
            return await JSONResponse({"error": "unauthorized"}, status_code=401)(scope, receive, send)
        token = current_principal.set(principal)
        try:
            await self.app(scope, receive, send)
        finally:
            current_principal.reset(token)


def main():
    p = argparse.ArgumentParser(description="Secure knowledge MCP server")
    p.add_argument("--stdio", action="store_true", help="stdio transport; key from KB_API_KEY")
    p.add_argument("--host", default=os.environ.get("MCP_HOST", "127.0.0.1"))
    p.add_argument("--port", type=int, default=int(os.environ.get("MCP_PORT", "8000")))
    args = p.parse_args()
    # Logs go to stderr: on stdio, stdout carries the MCP protocol itself.
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)

    if args.stdio:
        # One process = one caller, so the key is checked once at startup.
        principal = verify(os.environ.get("KB_API_KEY"))
        if principal is None:
            audit.record("stdio startup", None, None, "unauthorized", 0, 0)
            sys.exit("unauthorized: KB_API_KEY is missing, invalid or revoked")
        service.warm_up()
        current_principal.set(principal)  # inherited by every task the server starts
        mcp.run(transport="stdio")
    else:
        import uvicorn
        service.warm_up()
        uvicorn.run(APIKeyMiddleware(mcp.streamable_http_app()), host=args.host, port=args.port,
                    log_level="warning")


if __name__ == "__main__":
    main()
