"""Check the local MCP handshake and the website's read-only configuration API."""
import argparse
import asyncio
import os
import sys
from datetime import timedelta

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def check(url: str) -> None:
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "workbuddy.mcp_server"],
        cwd=os.getcwd(),
        env={"HOPEWISE_LOCAL_URL": url},
    )
    async with asyncio.timeout(20):
        async with stdio_client(parameters) as (reader, writer):
            async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=15)) as session:
                await session.initialize()
                tools = {tool.name for tool in (await session.list_tools()).tools}
                if not {"browser_upload", "list_configurations", "start_file_analysis"} <= tools:
                    raise RuntimeError("连接器缺少所需工具。")
                if (await session.call_tool("list_configurations", {})).isError:
                    raise RuntimeError("连接器无法从网页服务读取岗位。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="检查 WorkBuddy 本机 MCP 连接器")
    parser.add_argument("--url", default="http://127.0.0.1:8090")
    try:
        asyncio.run(check(parser.parse_args().url))
    except Exception:
        sys.exit("连接失败。请确认连接器依赖已安装，并且网页服务能读取岗位。")
    print("连接成功。MCP 已完成握手，且能够从网页读取岗位。")
