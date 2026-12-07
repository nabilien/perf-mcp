import asyncio, os
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

async def main():
    transport = StdioTransport(command="py", args=["perf_mcp_server.py"],
                               cwd=r"D:\Innovation\Locust_Perf",
                               env={**os.environ, "MCP_TRANSPORT": "stdio"})
    async with Client(transport) as c:
        res = await c.call_tool("run_s1_load_test", {
            "url": "https://horizon.prefect.io",
            "transaction": "/",
            "users": 50, "spawn_rate": 10, "duration_minutes": 1})
        print("=== S1 ===")
        print((res.content[0].text if res.content else str(res))[:1200])
        res2 = await c.call_tool("run_S2_validate_sla", {"sla_objective_ms": 2000})
        print("=== SLA ===")
        print((res2.content[0].text if res2.content else str(res2))[:600])
        res3 = await c.call_tool("analyze_test_results", {"test_type": "S1"})
        print("=== ANALYSE ===")
        print((res3.content[0].text if res3.content else str(res3))[:1200])

asyncio.run(main())