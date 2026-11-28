"""ElevenLabs voice agent that answers Pokémon speed questions with SpeedTier's stats as client tools.

    speedtier create-agent   # create the agent on ElevenLabs, save its id to .env
    speedtier talk           # voice conversation (mic + speakers, needs the `voice` extra)
    speedtier talk --text    # same agent over text, no audio needed
"""

import argparse
import json
import queue
import os
import signal
import sys
import threading
import time
from pathlib import Path

from dotenv import load_dotenv, set_key
from elevenlabs.client import ElevenLabs
from elevenlabs.core.api_error import ApiError
from elevenlabs.conversational_ai.conversation import ClientTools, Conversation, ConversationInitiationData

from speedtier import stats

ENV_PATH = Path(__file__).resolve().parents[2] / ".env"

PROMPT = """You are SpeedTier, a voice assistant for competitive Pokémon Champions players.
You answer questions about base stats and speed tiers: who outspeeds whom, where a Pokémon ranks by Speed, and its stat spread.
Always call a tool for any number; never state a stat from memory. The tools use the Pokémon Champions dataset, which may differ from other games.
Base Speed is what the tools return. If asked about actual in-battle speed (natures, investment, Tailwind, Trick Room, abilities), say the tools only cover base Speed and reason from that.
If a tool says a Pokémon or form is not found, tell the user and ask them to repeat or spell the name.
Keep spoken answers short: one or two sentences, lead with the answer, then the numbers."""

FIRST_MESSAGE = "Hi, I'm SpeedTier. Ask me which Pokémon is faster, or where one sits in the speed tiers."


def _param(description: str) -> dict:
    return {"type": "string", "description": description}


NAME = "Pokémon species name only, e.g. 'Charizard'. Do not include the form here."
FORM = "Form name, e.g. 'Mega X', 'Alolan'. Empty string for the base form."

TOOLS = [
    {
        "name": "get_stats",
        "description": "Get a Pokémon's types and base stats (HP, Attack, Defense, Sp. Atk, Sp. Def, Speed, total).",
        "parameters": {
            "type": "object",
            "required": ["name"],
            "properties": {"name": _param(NAME), "form": _param(FORM)},
        },
        "handler": lambda p: stats.get_stats(p["name"], p.get("form", "")),
    },
    {
        "name": "speed_compare",
        "description": "Compare the base Speed of two Pokémon and say which one is faster.",
        "parameters": {
            "type": "object",
            "required": ["name1", "name2"],
            "properties": {
                "name1": _param(NAME),
                "name2": _param(NAME),
                "form1": _param(FORM),
                "form2": _param(FORM),
            },
        },
        "handler": lambda p: stats.speed_compare(p["name1"], p["name2"], p.get("form1", ""), p.get("form2", "")),
    },
    {
        "name": "speed_tier",
        "description": "Rank a Pokémon by base Speed against the whole dataset and list the closest faster and slower Pokémon.",
        "parameters": {
            "type": "object",
            "required": ["name"],
            "properties": {"name": _param(NAME), "form": _param(FORM)},
        },
        "handler": lambda p: stats.speed_tier(p["name"], p.get("form", "")),
    },
]


def _client() -> ElevenLabs:
    load_dotenv(ENV_PATH)
    key = os.getenv("ELEVENLABS_API_KEY")
    if not key:
        sys.exit(f"ELEVENLABS_API_KEY is not set. Copy .env.example to {ENV_PATH} and add your key.")
    return ElevenLabs(api_key=key)


def create_agent(args: argparse.Namespace) -> None:
    client = _client()
    tool_configs = [
        {
            "type": "client",
            "name": t["name"],
            "description": t["description"],
            "parameters": t["parameters"],
            "expects_response": True,
            "response_timeout_secs": 10,
        }
        for t in TOOLS
    ]
    agent = client.conversational_ai.agents.create(
        name=args.name,
        conversation_config={
            "agent": {
                "first_message": FIRST_MESSAGE,
                "language": "en",
                "prompt": {"prompt": PROMPT, "tools": tool_configs},
            },
        },
        # Lets `talk --text` switch a session to text only.
        platform_settings={
            "overrides": {"conversation_config_override": {"conversation": {"text_only": True}}},
        },
    )
    set_key(str(ENV_PATH), "ELEVENLABS_AGENT_ID", agent.agent_id)
    print(f"Created agent {agent.agent_id} and saved it to {ENV_PATH}")


class Turn:
    """Tracks when the agent has finished a turn: it has spoken, no tool call is running,
    and nothing new has arrived for `quiet` seconds. Agents often say "let me check"
    before a tool call, so the first message alone doesn't end a turn."""

    def __init__(self, quiet: float = 2.0) -> None:
        self.quiet = quiet
        self.cond = threading.Condition()
        self.spoke = False
        self.tools_running = 0
        self.last = time.monotonic()

    def _touch(self) -> None:
        self.last = time.monotonic()
        self.cond.notify_all()

    def agent_spoke(self) -> None:
        with self.cond:
            self.spoke = True
            self._touch()

    def tool(self, delta: int) -> None:
        with self.cond:
            self.tools_running += delta
            self._touch()

    def wait(self, timeout: float = 45.0) -> None:
        deadline = time.monotonic() + timeout
        with self.cond:
            while time.monotonic() < deadline:
                idle = time.monotonic() - self.last
                if self.spoke and self.tools_running == 0 and idle >= self.quiet:
                    break
                self.cond.wait(timeout=max(0.1, self.quiet - idle))
            self.spoke = False


def _client_tools(verbose: bool, turn: Turn) -> ClientTools:
    tools = ClientTools()
    for t in TOOLS:
        def run(params: dict, _t=t) -> str:
            args = {k: v for k, v in params.items() if k != "tool_call_id"}
            turn.tool(+1)
            try:
                result = _t["handler"](args)  # a ValueError goes back to the agent as is_error
            except Exception as e:
                if verbose:
                    print(f"  [tool] {_t['name']}({args}) -> error: {e}")
                raise
            finally:
                turn.tool(-1)
            out = result if isinstance(result, str) else json.dumps(result)
            if verbose:
                print(f"  [tool] {_t['name']}({args}) -> {out}")
            return out

        tools.register(t["name"], run)
    return tools


def _half_duplex_audio():
    """Mic muted while the agent's audio plays, so speakers don't feed its voice back in.

    The SDK's DefaultAudioInterface has no echo cancellation: on laptop speakers the mic
    hears the agent, sends that back as user speech, and the agent answers itself in a
    loop. This sends silence instead of mic audio while output is playing and for a short
    tail after. The cost is no barge-in (talking over the agent); use --barge-in with headphones.
    """
    from elevenlabs.conversational_ai.default_audio_interface import DefaultAudioInterface

    class HalfDuplexAudioInterface(DefaultAudioInterface):
        TAIL_SECONDS = 0.6  # room echo + device buffering after the last chunk

        def start(self, input_callback):
            self._last_played = 0.0
            super().start(input_callback)

        def _output_thread(self):
            while not self.should_stop.is_set():
                try:
                    audio = self.output_queue.get(timeout=0.25)
                except queue.Empty:
                    continue
                self._last_played = time.monotonic()
                self.out_stream.write(audio)  # blocks roughly for the chunk's duration
                self._last_played = time.monotonic()

        def _in_callback(self, in_data, frame_count, time_info, status):
            speaking = not self.output_queue.empty() or time.monotonic() - self._last_played < self.TAIL_SECONDS
            if self.input_callback:
                # Keep the stream flowing with silence so turn detection still runs.
                self.input_callback(bytes(len(in_data)) if speaking else in_data)
            return (None, self.pyaudio.paContinue)

    return HalfDuplexAudioInterface()


def talk(args: argparse.Namespace) -> None:
    client = _client()
    agent_id = os.getenv("ELEVENLABS_AGENT_ID")
    if not agent_id:
        sys.exit("ELEVENLABS_AGENT_ID is not set. Run `speedtier create-agent` first.")

    audio = None
    config = None
    if args.text:
        config = ConversationInitiationData(conversation_config_override={"conversation": {"text_only": True}})
    else:
        try:
            from elevenlabs.conversational_ai.default_audio_interface import DefaultAudioInterface

            audio = DefaultAudioInterface() if args.barge_in else _half_duplex_audio()
        except ImportError:
            sys.exit("Voice mode needs PyAudio: `brew install portaudio && uv sync --extra voice`, or use --text.")

    turn = Turn()

    def on_agent(text: str) -> None:
        print(f"SpeedTier: {text}")
        turn.agent_spoke()

    conversation = Conversation(
        client,
        agent_id,
        requires_auth=True,
        audio_interface=audio,
        config=config,
        client_tools=_client_tools(verbose=not args.quiet, turn=turn),
        callback_agent_response=on_agent,
        callback_user_transcript=None if args.text else (lambda t: print(f"You: {t}")),
    )
    signal.signal(signal.SIGINT, lambda *_: conversation.end_session())
    conversation.start_session()

    if args.text:
        turn.wait()  # first message
        try:
            while True:
                line = input("You: ").strip()
                if line.lower() in {"", "quit", "exit"}:
                    break
                if not sys.stdin.isatty():
                    print(line)  # echo piped input so transcripts read naturally
                conversation.send_user_message(line)
                turn.wait()
        except EOFError:
            pass
        conversation.end_session()
    else:
        print("Listening. Press Ctrl+C to stop.")

    conversation_id = conversation.wait_for_session_end()
    print(f"Conversation id: {conversation_id}")


def main() -> None:
    parser = argparse.ArgumentParser(prog="speedtier", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    p_create = sub.add_parser("create-agent", help="create the ElevenLabs agent and save its id to .env")
    p_create.add_argument("--name", default="SpeedTier")
    p_create.set_defaults(func=create_agent)
    p_talk = sub.add_parser("talk", help="talk to the agent")
    p_talk.add_argument("--text", action="store_true", help="text chat instead of voice")
    p_talk.add_argument("--quiet", action="store_true", help="don't print tool calls")
    p_talk.add_argument("--barge-in", action="store_true", help="keep the mic open while the agent speaks (headphones only)")
    p_talk.set_defaults(func=talk)
    args = parser.parse_args()
    try:
        args.func(args)
    except ApiError as e:
        detail = e.body.get("detail", e.body) if isinstance(e.body, dict) else e.body
        message = detail.get("message", detail) if isinstance(detail, dict) else detail
        sys.exit(f"ElevenLabs API error {e.status_code}: {message}")
