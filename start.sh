#!/bin/bash
# Démarre Locust (headless, port 8089) + le serveur MCP (port $PORT imposé par l'hébergeur)
locust -f locustfile.py --headless &
python perf_mcp_server.py
