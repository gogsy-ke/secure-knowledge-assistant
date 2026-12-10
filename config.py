"""Settings shared by the agent and the /ask API."""
import os
from pathlib import Path

from dotenv import load_dotenv

from service import NOT_FOUND

load_dotenv(Path(__file__).parent / ".env")

# One reply for "not in the documents" and "in a document you may not see", reused from the
# service so /ask and the MCP tools say exactly the same thing.
NOT_FOUND_MESSAGE = NOT_FOUND["message"]
DEFAULT_LLM_MODEL = "claude-sonnet-5-5"


def llm_model() -> str:
    return os.environ.get("LLM_MODEL", DEFAULT_LLM_MODEL)
