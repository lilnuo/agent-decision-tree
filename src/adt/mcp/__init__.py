"""Zero-dependency Model Context Protocol (MCP) stdio server for agent-decision-tree."""

from adt.mcp.server import AdtMcpServer, run_stdio_server

__all__ = ["AdtMcpServer", "run_stdio_server"]
