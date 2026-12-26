"""Standalone MCP stdio process. No Qt, LevelDB or application initialization."""
import argparse
import asyncio
import hmac
import json
import os
import re
import sys

import anyio
from mcp import types
from mcp.server.lowlevel import NotificationOptions, Server
from mcp.server.stdio import stdio_server

from core.mcp_contract import (REQUEST_LIMIT, RESPONSE_LIMIT, TOOLS, MUTATIONS, SESSION_ACTIONS,
                               EXTRA_READ, SIGNAGE_TOOLS, pairing_proof)
from core.mcp_access import ACCESS, REQUESTS
from core.mcp_build import BUILD, BUILD_ACTIONS


class Link:
    def __init__(self, endpoint, pairing_key=""):
        self.endpoint = endpoint
        self.pairing_key = pairing_key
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
        if self.pairing_key:
            challenge = (await self.exchange(b'{"op":"challenge"}\n')).get("result",{})
            nonce = challenge.get("nonce","")
            if (not re.fullmatch("[a-f0-9]{64}",nonce)
                    or not hmac.compare_digest(challenge.get("proof",""),pairing_proof(self.pairing_key,nonce,"host"))):
                raise ConnectionError("配对无效，请重新复制配置。")
            proof = pairing_proof(self.pairing_key,nonce,"client")
            reply = await self.exchange(json.dumps({"op":"pair","proof":proof}).encode()+b"\n")
            if not reply.get("result",{}).get("paired"):
                raise ConnectionError("配对失败。")

    async def exchange(self, data):
        self.writer.write(data)
        await self.writer.drain()
        line = await asyncio.wait_for(self.reader.readline(), 90)
        if not line:
            raise ConnectionError()
        return json.loads(line)

    async def request(self, message):
        data = json.dumps(message, separators=(",", ":"), allow_nan=False).encode() + b"\n"
        if len(data) > REQUEST_LIMIT:
            raise ValueError("请求超过大小限制。")
        async with self.lock:
            try:
                if not self.writer or self.reader.at_eof():
                    self.close()
                    await asyncio.wait_for(self.connect(), 3)
                return await self.exchange(data)
            except asyncio.CancelledError:
                self.close()
                raise
            except (OSError, ValueError, RuntimeError, TimeoutError):
                self.close()
                raise ConnectionError("请检查外部控制服务、客户端占用和配对配置，必要时重新复制配置。") from None

    async def tools(self):
        try:
            result = await self.request({"op": "list"})
            values = result["result"]["tools"]
        except ConnectionError:
            values = [definition for _, definition in TOOLS.values()]
        # Codex can cache this first list before the GUI has an active session.
        # Advertise the stable entry points even when disconnected. The GUI
        # resolves the real target and authorizes each individual request.
        present = {item["name"] for item in values}
        stable = {**ACCESS, **REQUESTS, **BUILD}
        for key in sorted(SIGNAGE_TOOLS | {"get_map_art_batch"}):
            stable[key] = EXTRA_READ[key][1]
        values = [*values, *(v for k, v in stable.items() if k not in present)]
        result = []
        self.images = {"get_plugin_image"}
        for item in values:
            definition = dict(item)
            kind = definition.pop("plugin_kind", None)
            if kind == "image":
                self.images.add(definition["name"])
            write = (definition["name"] in BUILD_ACTIONS or definition["name"] in MUTATIONS or definition["name"] in (
                         "cancel_plugin_task", "cancel_plugin_request", "submit_plugin_request")
                     or definition["name"] in SESSION_ACTIONS.keys()-{"get_edit_session","preview_edit_session"}
                     or kind in ("task","template","request"))
            result.append(types.Tool(**definition, annotations=types.ToolAnnotations(
                readOnlyHint=not write, destructiveHint=write, openWorldHint=False)))
        return result

    async def monitor(self):
        while True:
            await asyncio.sleep(3)
            if not self.session or self.lock.locked():
                continue
            tools = await self.tools()
            if tools != self.catalog:
                self.catalog = tools
                await self.session.send_tool_list_changed()


async def serve(endpoint):
    key = os.environ.pop("BW_MCP_PAIRING_KEY","")
    if key and not re.fullmatch("[a-f0-9]{64}",key):
        raise ValueError("配对配置无效，请重新复制。")
    link = Link(endpoint,key)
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
        images = value.pop("images_base64", []) if name == "get_map_art_batch" else []
        image = value.pop("png_base64", None) if name in ("get_map_preview", "get_map_art", "compare_patch",
            "preview_edit_session", "get_plugin_image") or name in link.images else None
        content = [types.TextContent(type="text", text=json.dumps(value, ensure_ascii=False))]
        if image:
            content.append(types.ImageContent(type="image", data=image, mimeType="image/png"))
        content.extend(types.ImageContent(type="image", data=png, mimeType="image/png") for png in images)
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
