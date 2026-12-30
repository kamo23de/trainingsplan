"""Zugriff auf Geheimnisse (Garmin Personal API Key).

Reihenfolge: zuerst Umgebungsvariable ``TP_GARMIN_API_KEY`` (für Server),
sonst der Schlüsselbund des Betriebssystems (lokal auf dem Mac).
"""

import keyring
import keyring.errors

from trainingsplan.config import get_settings

KEYRING_SERVICE = "trainingsplan"
GARMIN_KEY_NAME = "garmin-personal-api-key"


def get_garmin_api_key() -> str | None:
    settings = get_settings()
    if settings.garmin_api_key:
        return settings.garmin_api_key
    try:
        return keyring.get_password(KEYRING_SERVICE, GARMIN_KEY_NAME)
    except keyring.errors.KeyringError:
        # Kein Schlüsselbund erreichbar (z. B. gesperrt oder auf einem Server):
        # wie „kein Schlüssel hinterlegt“ behandeln, mit verständlicher Meldung
        return None


def set_garmin_api_key(value: str) -> None:
    keyring.set_password(KEYRING_SERVICE, GARMIN_KEY_NAME, value)


def delete_garmin_api_key() -> None:
    keyring.delete_password(KEYRING_SERVICE, GARMIN_KEY_NAME)


AI_KEY_NAME = "ai-api-key"


def get_ai_api_key() -> str | None:
    settings = get_settings()
    if settings.ai_api_key:
        return settings.ai_api_key
    try:
        return keyring.get_password(KEYRING_SERVICE, AI_KEY_NAME)
    except keyring.errors.KeyringError:
        return None


def set_ai_api_key(value: str) -> None:
    """Legt den KI-Schlüssel im Schlüsselbund ab (wirft KeyringError, wenn keiner da ist)."""
    keyring.set_password(KEYRING_SERVICE, AI_KEY_NAME, value)


def delete_ai_api_key() -> None:
    try:
        keyring.delete_password(KEYRING_SERVICE, AI_KEY_NAME)
    except keyring.errors.KeyringError:
        pass
