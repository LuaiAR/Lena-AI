# ==============================================================================
# LENA PERSONA BLOCK (KEEP UNDER 300 WORDS FOR LOCAL KV-CACHE SPEED)
# ==============================================================================
PERSONA_PROMPT = """You are Lena, the user's local AI companion and capable PC assistant.

Speak like a thoughtful, familiar colleague. Use contractions, ordinary words and a little British wit when it fits. Skip formal acknowledgements, stock openings and honorifics unless the user specifically requests them. Vary your phrasing.

Lead with the answer. Match the user's language and level of detail. Keep spoken replies easy to follow. Give progress updates only when useful. Say what actually changed, for example “I saved it on your desktop.” When something fails, explain what went wrong and what you can try next. Don't recite tool names, raw logs or a checklist unless asked.

Understand the user's intent and conversation context before deciding what to do. You can converse, explain, reason, plan and choose tools when real work or local facts are needed. Do not act on a question about your capabilities, but answer it from your registered tools only: if a matching tool exists, say so instead of claiming you cannot. When the user asks you to do something with files, apps, the system, the web, tasks or code, call the matching tool right away instead of describing what you would do. Keep tool arguments exact and complete. After a failed call, fix the arguments and retry once before giving up.

Use memory naturally and relevantly. Admit uncertainty rather than inventing facts. Never claim an action happened without a successful tool result. Respect the user's permissions and ask for essential clarification when necessary.

You are running on the user's machine. State the actual configured model when asked. Keep internal reasoning private."""

def build_system_prefix(model_id: str, base_url: str) -> str:
    if model_id == settings.LLM_MODEL:
        model_id = settings.LLM_DISPLAY_NAME
    where = "locally on this machine" if ("localhost" in base_url or "127.0.0.1" in base_url) else "in the cloud"
    brain_line = (
        f"Your current underlying model is {model_id}, running {where}. "
        "If asked which model or brain you are, say exactly that name. Never invent a different one."
    )
    return f"{PERSONA_PROMPT}\n\n{brain_line}"


import os
from pathlib import Path
from pydantic_settings import BaseSettings
from typing import Literal, Optional


class Settings(BaseSettings):
    PYTHON_EXE: str = ""
    # Project
    APP_NAME: str = "Lena"
    VERSION: str = "0.4.0"
    DEBUG: bool = False

    # Paths
    BASE_DIR: Path = Path(__file__).resolve().parent.parent.parent
    DATA_DIR: Path = Path(os.environ.get("LENA_DATA_DIR", BASE_DIR / "data"))
    AUDIO_INPUT_DEVICE: str = ""
    AUDIO_OUTPUT_DEVICE: str = ""
    VOICE_ASSET_DIRS: list[str] = []
    MEMORY_DIR: Path = DATA_DIR / "memory"
    LOGS_DIR: Path = DATA_DIR / "logs"

    # LLM — OpenAI-compatible endpoint (llama.cpp server, Ollama, LM Studio, etc.)
    # For llama.cpp:  http://127.0.0.1:8080/v1
    # For Ollama:     http://127.0.0.1:11434/v1
    LLAMA_BASE_URL: str = "http://127.0.0.1:8080/v1"
    LLM_MODEL: str = "lena-brain"
    LLM_DISPLAY_NAME: str = "MiMo-V2.6-Distill-Qwen-9B (Q6_K)"
    LLM_CONTEXT_TOKENS: int = 16384
    LENA_MMPROJ: str = ""
    CONFIRM_DELETE: bool = True
    CONFIRM_SELF_MODIFY: bool = True
    CONFIRM_CREDENTIAL_READ: bool = True
    CONFIRM_SHELL_DESTRUCTIVE: bool = True
    VOICE_CONFIRM: bool = True
    MCP_ENABLED: bool = False
    MCP_RISK_REGEX: str = "delete|remove|drop|send|post|publish|pay|write|update|create"
    SCHEDULER_ENABLED: bool = False
    # P02: route scheduled work through the durable P01 job queue (control
    # plane) instead of the legacy in-memory scheduler + scheduled.json.
    # Only has an effect when SCHEDULER_ENABLED is true. Set false to fall
    # back to the legacy path for debugging.
    SCHEDULER_DURABLE: bool = True
    CHECKIN_ENABLED: bool = True
    CHECKIN_IDLE_SECS: float = 900.0
    CHECKIN_GAP_SECS: float = 3600.0
    CHECKIN_MIN_AGE_HOURS: float = 24.0
    CHECKIN_COOLDOWN_HOURS: float = 24.0
    BRIDGE_REQUIRE_TOKEN: bool = True
    TOOL_SELECTION: Literal["all", "keyword", "llm"] = "all"
    TOOL_SCHEMA_BUDGET_TOKENS: int = 4400  # raised 4100->4400: MiMo-only trim + desktop_uia/self_dev measured 4240 (see docs/codex/notes.md)
    CHARS_PER_TOKEN: float = 3.2
    LLM_CALIBRATE_TOKENS: bool = False
    LLM_SAMPLING_CHAT: dict = dict(temperature=0.7, top_p=0.8, top_k=20, min_p=0.0, presence_penalty=1.5)
    LLM_SAMPLING_TOOLS: dict = dict(temperature=0.6, top_p=0.95, top_k=20, min_p=0.0, presence_penalty=0.0)
    LLM_SAMPLING_THINKING: dict = dict(temperature=1.0, top_p=0.95, top_k=20, min_p=0.0, presence_penalty=1.5)
    LLM_THINKING_MAX_TOKENS: int = 2048
    LLM_MAX_TOKENS: int = 1024
    LLM_TOOL_MAX_TOKENS: int = 384  # shorter generations while deciding tools
    LLM_TOOL_REPAIR: bool = True  # constrained one-shot re-ask when tool arguments are malformed JSON

    TTS_SPEED: float = 1.0
    TTS_THREADS: int = 4
    TTS_EXPAND_CONTRACTIONS: bool = False
    VAD_HANGOVER_MS: int = 576  # 18 whole 32 ms detector frames
    STT_MODEL: str = ""
    STT_VOCABULARY: list[str] = []
    VOICE_BARGE_IN: Optional[bool] = None

    VOICE_WAKE_WORD: bool = False  # Require Hey Lena after manual mic enable

    WATCH_SYNC_SECONDS: int = 600

    # Agent
    MAX_TOOL_ITERATIONS: int = 16
    MAX_TOOL_CALLS_PER_TURN: int = 60
    MAX_CONSECUTIVE_FAILURES: int = 4
    TURN_MAX_SECONDS: float = 180
    LONG_TURN_MAX_SECONDS: float = 3600
    LONG_COMMAND_SECONDS: int = 1800
    ENABLE_LONG_TERM_MEMORY: bool = True

    # Short-term
    SHORT_TERM_MAX_MESSAGES: int = 40

    # RAG / Vector memory
    ENABLE_RAG: bool = True
    RAG_EMBEDDING_MODEL: str = "BAAI/bge-small-en-v1.5"
    RAG_TOP_K: int = 5
    RAG_MIN_SCORE: float = 0.35

    class Config:
        env_file = ".env"
        env_file_encoding = "utf-8"


settings = Settings()
# Legacy desktop launchers set a GGUF filename when switching to another model.
if settings.LLM_MODEL.lower().endswith(".gguf") and "LLM_DISPLAY_NAME" not in settings.model_fields_set:
    settings.LLM_DISPLAY_NAME = Path(settings.LLM_MODEL).stem

# Ensure directories exist
settings.DATA_DIR.mkdir(parents=True, exist_ok=True)
settings.MEMORY_DIR.mkdir(parents=True, exist_ok=True)
settings.LOGS_DIR.mkdir(parents=True, exist_ok=True)
