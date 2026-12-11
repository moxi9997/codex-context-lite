#!/usr/bin/env python3
"""Local stdio MCP entrypoint. Never writes bytecode into the installed plugin."""
import sys
sys.dont_write_bytecode = True
from cclite.mcp import main

if __name__ == "__main__":
    raise SystemExit(main())
