"""Run a local, synthetic end-to-end MCP check against the running web app."""
import argparse
import asyncio
import json
import sys
from datetime import timedelta

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def run(job_name: str) -> None:
    params = StdioServerParameters(command=sys.executable, args=["-m", "workbuddy.mcp_server"])
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=35)) as session:
            await session.initialize()
            assert {"start_file_analysis", "get_file_analysis", "start_demo_analysis",
                    "get_demo_analysis"} <= {tool.name for tool in (await session.list_tools()).tools}

            async def call(name, args=None):
                result = await session.call_tool(name, args or {})
                assert not result.isError, result.content
                return result.structuredContent or json.loads(result.content[0].text)

            assert (await call("browser_upload"))["url"].startswith("http://")
            configs = await call("list_configurations")
            assert any(job["name"] == job_name for job in configs["jobs"])
            rows = (await call("search_demo_candidates", {"keywords": ["Python"]}))["candidates"]
            assert len(rows) == 2
            assert (await session.call_tool("get_demo_analysis", {"session_id": "unowned"})).isError
            result = await call("start_demo_analysis", {
                "job_name": job_name, "theme_id": "general",
                "candidate_ids": [row["id"] for row in rows],
            })
            print(f"已提交 {result['total']} 份合成简历", flush=True)
            async with asyncio.timeout(250):
                while True:
                    output = await call("get_demo_analysis", {"session_id": result["session_id"]})
                    if output["status"] == "done":
                        scores = [row["score"] for row in output["ranked"]]
                        assert output["completed"] == 2 and output["failed"] == 0, output
                        assert scores == sorted(scores, reverse=True)
                        print(json.dumps(output["ranked"], ensure_ascii=False), flush=True)
                        return
                    await asyncio.sleep(4)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("job_name")
    asyncio.run(run(parser.parse_args().job_name))
