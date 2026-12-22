"""Refuse tool arguments we don't know.

The MCP SDK drops them without a word, which would turn `qty: 3` into a quantity
of 1, or lose an allergen filter. This checks them before the SDK sees them.
"""

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

# Other names models tend to use. They only apply to tools that have the real argument.
ALIASES = {"qty": "quantity", "item_id": "dish_id"}


def check_arguments(tool_name: str, valid: list[str], arguments: dict) -> dict:
    """Return the arguments under their real names, or raise ToolError."""
    checked = {}
    unknown = []
    for name, value in arguments.items():
        real = name if name in valid else ALIASES.get(name)
        if real not in valid:
            unknown.append(name)
        elif real in checked:
            raise ToolError(f"INVALID_ARGUMENT: '{real}' was given twice, as itself and as an alias.")
        else:
            checked[real] = value
    if unknown:
        raise ToolError(
            f"UNKNOWN_ARGUMENT: {tool_name} does not take {', '.join(map(repr, unknown))}. "
            f"Valid arguments: {', '.join(valid) or 'none'}."
        )
    return checked


class StrictMCPServer(MCPServer):
    async def call_tool(self, name, arguments, context=None):
        for tool in await self.list_tools():
            if tool.name == name:
                arguments = check_arguments(name, list(tool.input_schema.get("properties", {})), arguments)
        return await super().call_tool(name, arguments, context)
