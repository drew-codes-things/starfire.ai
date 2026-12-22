import os
import sys

try:
    from mcp.server.mcpserver import MCPServer
except ImportError:
    from mcp.server.fastmcp import FastMCP as MCPServer

server = MCPServer("stdio-child")


@server.tool()
def ping() -> str:
    return "pong"


if __name__ == "__main__":
    with open(sys.argv[1], "w", encoding="utf-8") as pid_file:
        pid_file.write(str(os.getpid()))
    server.run()
