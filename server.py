#!/usr/bin/env python3
"""
instagram-mcp — MCP server for organic Instagram analytics via the Graph API.

Reads media, insights, audience/demographics, comments, stories, hashtags,
business discovery, growth and engagement, across all connected IG accounts.
Optional publishing/moderation when enabled.

Run `python server.py` for the stdio server, or `login` / `whoami` / `logout`.
Set META_ENABLE_PUBLISHING=1 to also expose the write/publish tools.
Credentials are shared with facebook-mcp (one login serves both).
"""

import sys

import core
import tools_ig_base    # noqa: F401
import tools_instagram  # noqa: F401
import tools_ig_extra   # noqa: F401
import tools_ig_more    # noqa: F401

if core.PUBLISHING_ENABLED:
    import tools_publish_ig
    tools_publish_ig.register()


def main() -> None:
    command = sys.argv[1] if len(sys.argv) > 1 else None
    rest = sys.argv[2:]
    if command == "login":
        import oauth_login
        oauth_login.main(rest)
        return
    if command == "whoami":
        import cli_tools
        cli_tools.run_whoami(rest)
        return
    if command == "logout":
        import cli_tools
        cli_tools.run_logout(rest)
        return
    if command in ("-h", "--help", "help"):
        print("instagram-mcp\n\n"
              "  python server.py            Run the MCP server over stdio (default).\n"
              "  python server.py login      Log in with Facebook; connect all IG accounts.\n"
              "  python server.py whoami     Show connected accounts + token status.\n"
              "  python server.py logout     Delete the saved credentials file.\n\n"
              "Set META_ENABLE_PUBLISHING=1 to expose the write/publish tools.\n")
        return
    core.mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
