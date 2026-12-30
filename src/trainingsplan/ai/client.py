"""Anbindung an Sprachmodelle über die üblichen HTTP-Schnittstellen.

Zwei Varianten:

- ``anthropic``: Messages-API (``POST {url}/v1/messages``)
- ``openai``: Chat-Completions (``POST {url}/chat/completions``) – auch für
  kompatible Dienste und lokale Modelle (Ollama, LM Studio …)

Die Einstellungen ohne Geheimnis liegen in der Datenbank (``app_setting``), der
API-Schlüssel im Schlüsselbund bzw. in ``TP_AI_API_KEY``.
"""

from dataclasses import dataclass

import httpx
from sqlalchemy.orm import Session

from trainingsplan.credentials import get_ai_api_key
from trainingsplan.storage.models import AppSetting

PROVIDERS = {
    "anthropic": {
        "label": "Anthropic (Claude)",
        "url": "https://api.anthropic.com",
        "model": "claude-sonnet-5-5",
    },
    "openai": {
        "label": "OpenAI-kompatibel (OpenAI, Ollama, LM Studio …)",
        "url": "https://api.openai.com/v1",
        "model": "",
    },
}
TIMEOUT_S = 120
MAX_TOKENS = 4096


class AIError(Exception):
    """Fehler mit einer Meldung, die man so anzeigen kann."""


@dataclass
class AIConfig:
    provider: str = "anthropic"
    url: str = PROVIDERS["anthropic"]["url"]
    model: str = PROVIDERS["anthropic"]["model"]
    api_key: str | None = None

    @property
    def ready(self) -> bool:
        # Lokale Modelle brauchen oft keinen Schlüssel – dann reichen URL und Modell
        needs_key = self.provider == "anthropic" or "api.openai.com" in self.url
        return bool(self.url and self.model and (self.api_key or not needs_key))


def _get(db: Session, key: str) -> str | None:
    row = db.get(AppSetting, key)
    return row.value if row else None


def _set(db: Session, key: str, value: str | None) -> None:
    row = db.get(AppSetting, key)
    if row is None:
        db.add(AppSetting(key=key, value=value))
    else:
        row.value = value


def load_config(db: Session) -> AIConfig:
    provider = _get(db, "ai.provider") or "anthropic"
    if provider not in PROVIDERS:
        provider = "anthropic"
    return AIConfig(
        provider=provider,
        url=_get(db, "ai.url") or PROVIDERS[provider]["url"],
        model=_get(db, "ai.model") or PROVIDERS[provider]["model"],
        api_key=get_ai_api_key(),
    )


def save_config(db: Session, provider: str, url: str, model: str) -> None:
    _set(db, "ai.provider", provider)
    _set(db, "ai.url", url.rstrip("/"))
    _set(db, "ai.model", model)
    db.commit()


def _error_text(resp: httpx.Response) -> str:
    try:
        data = resp.json()
    except ValueError:
        return resp.text[:300]
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict):
        return str(err.get("message") or err)[:300]
    return str(err or data)[:300]


def chat(
    cfg: AIConfig,
    system: str,
    messages: list[dict],
    max_tokens: int = MAX_TOKENS,
    transport: httpx.BaseTransport | None = None,
) -> str:
    """Schickt den Verlauf (``[{"role": "user"|"assistant", "content": str}]``) und
    liefert die Antwort als Text."""
    if not cfg.ready:
        raise AIError("Die KI ist noch nicht eingerichtet – bitte unter Einstellungen hinterlegen.")
    base = cfg.url.rstrip("/")
    if cfg.provider == "anthropic":
        url = base if base.endswith("/v1/messages") else f"{base}/v1/messages"
        headers = {
            "x-api-key": cfg.api_key or "",
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }
        body = {
            "model": cfg.model,
            "max_tokens": max_tokens,
            "system": system,
            "messages": messages,
        }
    else:
        url = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
        headers = {"content-type": "application/json"}
        if cfg.api_key:
            headers["authorization"] = f"Bearer {cfg.api_key}"
        body = {"model": cfg.model, "messages": [{"role": "system", "content": system}, *messages]}

    try:
        with httpx.Client(timeout=TIMEOUT_S, transport=transport) as client:
            resp = client.post(url, headers=headers, json=body)
    except httpx.TimeoutException as exc:
        raise AIError(
            "Die KI hat nicht rechtzeitig geantwortet. Bitte noch einmal versuchen."
        ) from exc
    except httpx.HTTPError as exc:
        raise AIError(f"Keine Verbindung zu {url}: {exc}") from exc

    if resp.status_code in (401, 403):
        raise AIError("Der API-Schlüssel wurde abgelehnt. Bitte in den Einstellungen prüfen.")
    if resp.status_code == 404:
        raise AIError(f"Adresse oder Modell nicht gefunden ({_error_text(resp)}).")
    if resp.status_code == 429:
        raise AIError(
            "Zu viele Anfragen oder Kontingent erschöpft – bitte später erneut versuchen."
        )
    if resp.status_code >= 400:
        raise AIError(f"Fehler {resp.status_code} vom KI-Dienst: {_error_text(resp)}")

    data = resp.json()
    if cfg.provider == "anthropic":
        text = "".join(
            part.get("text", "") for part in data.get("content", []) if part.get("type") == "text"
        )
    else:
        choices = data.get("choices") or [{}]
        text = (choices[0].get("message") or {}).get("content") or ""
    if not text.strip():
        raise AIError("Die KI hat eine leere Antwort geliefert.")
    return text
