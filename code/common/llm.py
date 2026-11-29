"""Small Ollama client shared by comparison and the user interface."""
import json
import urllib.error
import urllib.request
from urllib.parse import urlparse
from common.config import OLLAMA_BASE_URL, OLLAMA_MODEL, OLLAMA_TIMEOUT_SECONDS, OLLAMA_ALLOWED_HOSTS


class LLMUnavailableError(RuntimeError):
    """Raised when the local Ollama runtime or configured model is unavailable."""


def ollama_status() -> tuple[bool, str]:
    host = urlparse(OLLAMA_BASE_URL).hostname
    if host not in {"localhost", "127.0.0.1", "::1", *OLLAMA_ALLOWED_HOSTS}:
        return False, "Ollama is configured with an untrusted host; contract data is restricted to the local runtime."
    try:
        with urllib.request.urlopen(f"{OLLAMA_BASE_URL}/api/tags", timeout=3) as response:
            models = json.loads(response.read().decode("utf-8")).get("models", [])
        names = [m.get("name", "") for m in models]
        available = any(name == OLLAMA_MODEL or name.startswith(OLLAMA_MODEL + ":") for name in names)
        return available, "Ollama is ready." if available else f"Ollama is running, but model '{OLLAMA_MODEL}' is not installed. Run: ollama pull {OLLAMA_MODEL}"
    except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
        return False, f"Ollama is unavailable at {OLLAMA_BASE_URL}. Start Ollama and pull '{OLLAMA_MODEL}'. ({exc})"


def generate_json(prompt: str, *, system: str | None = None, temperature: float = 0.0) -> dict:
    host = urlparse(OLLAMA_BASE_URL).hostname
    if host not in {"localhost", "127.0.0.1", "::1", *OLLAMA_ALLOWED_HOSTS}:
        raise LLMUnavailableError(
            "Contract text is only sent to a loopback Ollama service or an explicitly trusted local deployment host."
        )
    payload = {"model": OLLAMA_MODEL, "prompt": prompt, "stream": False,
               "format": "json", "options": {"temperature": temperature}}
    if system:
        payload["system"] = system
    request = urllib.request.Request(f"{OLLAMA_BASE_URL}/api/generate", data=json.dumps(payload).encode("utf-8"),
                                     headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=OLLAMA_TIMEOUT_SECONDS) as response:
            body = json.loads(response.read().decode("utf-8"))
        return json.loads(body["response"])
    except (OSError, urllib.error.URLError, KeyError, json.JSONDecodeError) as exc:
        raise LLMUnavailableError(f"Local Ollama inference failed: {exc}") from exc
