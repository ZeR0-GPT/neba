"""One helper for calling a shop's MCP tools, shared by the agent, the wallet and the attack lab."""
import json

from mcp import Client

from . import common as c


class ToolError(ValueError):
    pass


async def call(store: str, tool: str, args: dict) -> dict:
    """Call one tool on a shop and return its structured result. Raises ToolError when the tool reports an error."""
    async with Client(c.url(store) + "/mcp") as session:
        return await call_in(session, tool, args)


async def call_in(session, tool: str, args: dict) -> dict:
    """Same as call(), on an already open session."""
    r = await session.call_tool(tool, args)
    text = r.content[0].text if r.content else ""
    if r.is_error:
        raise ToolError(text or f"{tool} failed")
    if r.structured_content is not None:
        return r.structured_content
    try:
        return json.loads(text)
    except ValueError:
        raise ToolError(f"{tool} returned no data") from None
