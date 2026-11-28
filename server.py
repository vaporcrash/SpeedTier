from mcp.server import MCPServer

from speedtier import stats

mcp = MCPServer("SpeedTier")


@mcp.tool()
def base_stat_total(name: str, form: str = "") -> int:
    """Look up a Pokémon's base stat total (BST) by name, e.g. "Charizard". Optional form, e.g. "Mega X"."""
    return stats.find(name, form)["bst"]


@mcp.tool()
def get_stats(name: str, form: str = "") -> dict:
    """All base stats and types for a Pokémon. Optional form, e.g. "Mega X"."""
    return stats.get_stats(name, form)


@mcp.tool()
def speed_compare(name1: str, name2: str, form1: str = "", form2: str = "") -> str:
    """Compare the base Speed of two Pokémon by name."""
    return stats.speed_compare(name1, name2, form1, form2)


@mcp.tool()
def speed_tier(name: str, form: str = "") -> dict:
    """Where a Pokémon ranks by base Speed, with the nearest faster and slower Pokémon."""
    return stats.speed_tier(name, form)


@mcp.resource("greeting://{name}")
def greeting(name: str) -> str:
    """Greet someone by name."""
    return f"Hello, {name}!"
