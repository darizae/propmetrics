"""Read-only stdio MCP server; all analysis goes through the local v1 HTTP API."""

import anyio
from mcp import types
from mcp.server import Server
from mcp.server.stdio import stdio_server
from pydantic import TypeAdapter

from .client import APIClient, ClientError, TOOLS, JSON_LIMIT, fail
from .identity import canonical

server = Server("propmetrics")


@server.list_tools()
async def list_tools():
    return [
        types.Tool(
            name=name,
            description=description,
            inputSchema=TypeAdapter(input_type).json_schema(),
            outputSchema=TypeAdapter(output_type).json_schema()
            if output_type
            else {
                "type": "object",
                "required": ["csv", "headers", "artifact"],
                "additionalProperties": False,
                "properties": {
                    "csv": {"type": "string"},
                    "headers": {"type": "object"},
                    "artifact": {"type": "object"},
                },
            },
            annotations=types.ToolAnnotations(
                readOnlyHint=True,
                destructiveHint=False,
                idempotentHint=True,
                openWorldHint=False,
            ),
        )
        for name, (input_type, output_type, description) in TOOLS.items()
    ]


def reply(data, error=False):
    return types.CallToolResult(
        content=[types.TextContent(type="text", text=canonical(data).decode())],
        structuredContent=data,
        isError=error,
    )


@server.call_tool(validate_input=False)
async def call_tool(name, arguments):
    try:
        # Own strict validation produces the same domain error envelope as CLI.
        data = await anyio.to_thread.run_sync(lambda: APIClient().call(name, arguments))
        response = reply(data)
        # Both structured JSON and text fallback count toward the cap.
        if len(response.model_dump_json(by_alias=True).encode()) > JSON_LIMIT - 1024:
            fail(
                "limit_exceeded",
                "Tool response exceeds protocol limit; refine the query or use the CLI.",
                413,
            )
        return response
    except ClientError as exc:
        return reply(exc.envelope, True)
    except Exception:
        try:
            fail("internal_error", "Unexpected local adapter failure.", 500)
        except ClientError as exc:
            return reply(exc.envelope, True)


async def main():
    async with stdio_server() as (read, write):
        await server.run(read, write, server.create_initialization_options())


if __name__ == "__main__":
    anyio.run(main)
