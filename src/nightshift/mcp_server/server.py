from mcp.server import MCPServer

from nightshift.context import AppContext


def create_mcp_server(context: AppContext) -> MCPServer:
    return MCPServer("nightshift")
