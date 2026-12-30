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


def list_models(
    provider: str,
    url: str,
    api_key: str | None,
    transport: httpx.BaseTransport | None = None,
) -> list[dict]:
    """Verfügbare Modelle des Anbieters: ``[{"id": ..., "label": ...}]``.

    Anthropic: ``GET {url}/v1/models`` (seitenweise), OpenAI-kompatibel:
    ``GET {url}/models`` – das liefern auch Ollama und LM Studio.
    """
    base = url.rstrip("/").removesuffix("/v1/messages").removesuffix("/chat/completions")
    if provider == "anthropic":
        endpoint = base if base.endswith("/v1/models") else f"{base}/v1/models"
        headers = {"x-api-key": api_key or "", "anthropic-version": "2023-06-01"}
    else:
        endpoint = base if base.endswith("/models") else f"{base}/models"
        headers = {"authorization": f"Bearer {api_key}"} if api_key else {}

    models: list[dict] = []
    params: dict = {"limit": 100} if provider == "anthropic" else {}
    try:
        with httpx.Client(timeout=20, transport=transport) as client:
            for _ in range(20):  # Sicherheitsgrenze für Seiten
                resp = client.get(endpoint, headers=headers, params=params)
                if resp.status_code in (401, 403):
                    raise AIError("Der API-Schlüssel wurde abgelehnt.")
                if resp.status_code == 404:
                    raise AIError(f"Unter {endpoint} gibt es keine Modellliste.")
                if resp.status_code >= 400:
                    raise AIError(f"Fehler {resp.status_code}: {_error_text(resp)}")
                data = resp.json()
                for m in data.get("data") or data.get("models") or []:
                    mid = m.get("id") or m.get("name") or m.get("model")
                    if mid:
                        models.append({"id": mid, "label": m.get("display_name") or mid})
                if provider == "anthropic" and data.get("has_more") and data.get("last_id"):
                    params = {"limit": 100, "after_id": data["last_id"]}
                    continue
                break
    except httpx.TimeoutException as exc:
        raise AIError("Der Dienst hat nicht rechtzeitig geantwortet.") from exc
    except httpx.HTTPError as exc:
        raise AIError(f"Keine Verbindung zu {endpoint}: {exc}") from exc
    except ValueError as exc:
        raise AIError("Die Antwort war keine gültige Modellliste.") from exc

    seen, unique = set(), []
    for m in models:
        if m["id"] not in seen:
            seen.add(m["id"])
            unique.append(m)
    if provider != "anthropic":
        unique.sort(key=lambda m: m["id"].lower())  # Anthropic liefert schon neueste zuerst
    return unique
