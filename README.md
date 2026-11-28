# SpeedTier

Speed tiers and base stats for Pokémon Champions, served two ways:

- **MCP server** (`server.py`): tools any MCP client can call.
- **ElevenLabs voice agent** (`speedtier talk`): ask out loud "is Dragapult faster than Mega Greninja?" The agent calls SpeedTier's Python functions as client tools and speaks the answer.

Both read the same logic in `src/speedtier/stats.py` and the dataset in `pokemon_champions_base_stats.csv` (337 entries, forms included).

## Tools

| Tool | What it answers |
|------|-----------------|
| `get_stats(name, form?)` | Types and all base stats |
| `speed_compare(name1, name2, form1?, form2?)` | Which one is faster, with both base Speeds |
| `speed_tier(name, form?)` | Rank by base Speed, ties, and the nearest faster and slower Pokémon |
| `base_stat_total(name, form?)` | BST (MCP server only) |

Forms are passed separately (`name="Charizard", form="Mega X"`). With no form, the base form is used.

## Voice agent

```bash
cp .env.example .env              # add ELEVENLABS_API_KEY
uv run speedtier create-agent     # creates the agent with its prompt and tools, saves ELEVENLABS_AGENT_ID
uv run speedtier talk --text      # text chat, no audio setup
brew install portaudio && uv sync --extra voice
uv run speedtier talk             # voice, Ctrl+C to stop
```

How it works: `create-agent` registers three **client tools** on the agent, declaring only their names and JSON schemas. During a conversation the ElevenLabs agent decides when to call one. The SDK forwards the call over the session's websocket to this process, where `ClientTools` runs the matching Python function and sends the result back. The agent never sees the dataset itself; tool errors (an unknown name or form) go back flagged as errors so the agent can ask the user to repeat.

## MCP server

```bash
uv run mcp dev server.py
```
