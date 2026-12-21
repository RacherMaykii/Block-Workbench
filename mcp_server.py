"""Standalone MCP stdio process. No Qt, LevelDB or application initialization."""
import argparse
import asyncio
import json
import re
import sys

import anyio
from mcp import types
from mcp.server.lowlevel import NotificationOptions, Server
from mcp.server.stdio import stdio_server

from core.mcp_contract import REQUEST_LIMIT, RESPONSE_LIMIT, TOOLS, MUTATIONS


class Link:
    def __init__(self, endpoint):
        self.endpoint = endpoint
        self.lock = asyncio.Lock()
        self.writer = None
        self.session = None
        self.catalog = None
        self.images = set()

    def close(self):
        if self.writer is not None:
            self.writer.close()
            self.writer = None

    async def connect(self):
        if sys.platform == "win32":
            reader = asyncio.StreamReader(limit=RESPONSE_LIMIT + 1)
            protocol = asyncio.StreamReaderProtocol(reader)
            loop = asyncio.get_running_loop()
            transport, _ = await loop.create_pipe_connection(lambda: protocol, self.endpoint)
            self.reader = reader
            self.writer = asyncio.StreamWriter(transport, protocol, reader, loop)
        else:
            self.reader, self.writer = await asyncio.open_unix_connection(self.endpoint, limit=RESPONSE_LIMIT + 1)

    async def request(self, message):
        data = json.dumps(message, separators=(",", ":"), allow_nan=False).encode() + b"\n"
        if len(data) > REQUEST_LIMIT:
            raise ValueError("请求超过大小限制。")
        async with self.lock:
            try:
                if not self.writer or self.reader.at_eof():
                    self.close()
                    await asyncio.wait_for(self.connect(), 3)
                self.writer.write(data)
                await self.writer.drain()
                line = await asyncio.wait_for(self.reader.readline(), 90)
                if not line:
                    raise ConnectionError()
                return json.loads(line)
            except asyncio.CancelledError:
                self.close()
                raise
            except (OSError, ValueError, RuntimeError, TimeoutError):
                self.close()
                raise ConnectionError("请在工坊中启用外部控制，并确认没有其他客户端占用连接。") from None

    async def tools(self):
        try:
            result = await self.request({"op": "list"})
            values = result["result"]["tools"]
        except ConnectionError:
            values = [definition for _, definition in TOOLS.values()]
        result = []
        self.images = set()
        for definition in values:
            kind = definition.pop("plugin_kind", None)
            if kind == "image":
                self.images.add(definition["name"])
            write = (definition["name"] in MUTATIONS or definition["name"] in ("cancel_plugin_task","cancel_plugin_request")
                     or kind in ("task","template","request"))
            result.append(types.Tool(**definition, annotations=types.ToolAnnotations(
                readOnlyHint=not write, destructiveHint=write, openWorldHint=False)))
        return result

    async def monitor(self):
        while True:
            await asyncio.sleep(3)
            if not self.session or not self.writer or self.reader.at_eof() or self.lock.locked():
                continue
            tools = await self.tools()
            if tools != self.catalog:
                self.catalog = tools
                await self.session.send_tool_list_changed()


async def serve(endpoint):
    link = Link(endpoint)
    server = Server("block-workbench", version="0.2.0")

    @server.list_tools()
    async def list_tools():
        link.session = server.request_context.session
        link.catalog = await link.tools()
        return link.catalog

    @server.call_tool()
    async def call_tool(name, arguments):
        response = await link.request({"op": "call", "name": name, "args": arguments})
        if "error" in response:
            raise ValueError(response["error"])
        value = response["result"]
        image = value.pop("png_base64", None) if name in ("get_map_preview", "get_map_art", "compare_patch") or name in link.images else None
        content = [types.TextContent(type="text", text=json.dumps(value, ensure_ascii=False))]
        if image:
            content.append(types.ImageContent(type="image", data=image, mimeType="image/png"))
        return types.CallToolResult(content=content, structuredContent=value)

    # Reuse the original streams; wrapping the same handle twice closes it on frozen shutdown.
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    async with stdio_server(anyio.wrap_file(sys.stdin), anyio.wrap_file(sys.stdout)) as (reader, writer):
        monitor = asyncio.create_task(link.monitor())
        try:
            options = server.create_initialization_options(NotificationOptions(tools_changed=True))
            await server.run(reader, writer, options)
        finally:
            monitor.cancel()
            await asyncio.gather(monitor, return_exceptions=True)
            link.close()


if __name__ == "__main__":
    from multiprocessing import freeze_support
    freeze_support()
    parser = argparse.ArgumentParser()
    parser.add_argument("--endpoint", required=True)
    endpoint = parser.parse_args().endpoint
    if not re.fullmatch(r"bw-mcp-[a-f0-9]{32}", endpoint):
        parser.error("Invalid Block Workbench endpoint")
    if sys.platform == "win32":
        endpoint = "\\\\.\\pipe\\" + endpoint
    else:
        import tempfile
        from pathlib import Path
        endpoint = str(Path(tempfile.gettempdir()) / endpoint)
    asyncio.run(serve(endpoint))
