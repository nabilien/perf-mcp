"""Verifie que chaque tool MCP expose bien une description.

Demarrer d'abord le serveur : py perf_mcp_server.py
Puis executer : py test_list_tools.py
"""
import asyncio

from fastmcp import Client


async def main():
    async with Client("http://127.0.0.1:8000/mcp") as client:
        tools = await client.list_tools()
        print(f"Nombre d'outils : {len(tools)}")
        print()
        for t in tools:
            print(f"=== {t.name} ===")
            desc = (t.description or "(AUCUNE DESCRIPTION)").strip()
            print(desc[:300])
            print()


if __name__ == "__main__":
    asyncio.run(main())
