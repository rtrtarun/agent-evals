"""Start the read-only MCP server for the Claude Code plugin (PL27).

Claude Code runs this file from the installed plugin. Python puts this folder first on
sys.path, not the project folder, so a package named evalsuite in the project cannot
replace the plugin's own. Standard library only; the server reads no files.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from evalsuite import mcp  # noqa: E402

if __name__ == "__main__":
    mcp.main()
