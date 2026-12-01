"""What the Claude Desktop bundle starts: the MCP server of healthsql.py, whatever arguments the app passes."""
import sys

from healthsql import main

sys.exit(main(["mcp"]))
