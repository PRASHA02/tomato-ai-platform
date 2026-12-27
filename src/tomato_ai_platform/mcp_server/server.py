"""MCP server over the platform. Env: PLATFORM_URL, ADMIN_TOKEN. Run: python -m mcp_server.server"""
import os

import httpx
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("tomato-platform")


def get(path: str, **params):
    res = httpx.get(os.getenv("PLATFORM_URL", "http://localhost:8001") + "/api/admin" + path, params=params,
                    headers={"X-Admin-Token": os.environ["ADMIN_TOKEN"]}, timeout=30)
    res.raise_for_status()
    return res.json()


@mcp.tool()
def spend_by_team(days_ago: int = 1) -> list:
    """Spend in rupees per team for one day (IST), highest first. 0 = today, 1 = yesterday."""
    return get("/spend", days_ago=days_ago)


@mcp.tool()
def platform_health(hours: int = 24) -> dict:
    """Latency percentiles, error rate, cache hit rate and spend for the last N hours."""
    return get("/stats", hours=hours)["overall"]


@mcp.tool()
def list_teams() -> list:
    """Teams with their budgets, policies and current spend."""
    return get("/teams")


if __name__ == "__main__":
    mcp.run()
