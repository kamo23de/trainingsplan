"""Sync aus dem Browser anstoßen.

Startet `trainingsplan sync` als eigenen Prozess – derselbe Ablauf wie im Terminal
und im Hintergrunddienst: neue Aktivitäten, Gewicht und Ruhepuls sowie in Garmin
Connect nachgetragene Distanzen. Es läuft immer höchstens ein Sync gleichzeitig.
"""

import json
import os
import subprocess
import sys
import threading
from collections import deque
from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request

from trainingsplan.config import get_settings

router = APIRouter(prefix="/api")


class SyncJob:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.running = False
        self.started_at: datetime | None = None
        self.finished_at: datetime | None = None
        self.returncode: int | None = None
        self.lines: deque[str] = deque(maxlen=200)

    def command(self) -> list[str]:
        return [sys.executable, "-m", "trainingsplan.cli", "sync"]

    def start(self) -> bool:
        with self.lock:
            if self.running:
                return False
            self.running = True
            self.started_at = datetime.now(UTC)
            self.finished_at = None
            self.returncode = None
            self.lines.clear()
        threading.Thread(target=self._run, daemon=True).start()
        return True

    def _run(self) -> None:
        try:
            proc = subprocess.Popen(
                self.command(),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                env={**os.environ, "PYTHONUNBUFFERED": "1"},
            )
            for line in proc.stdout:
                self.lines.append(line.rstrip())
            self.returncode = proc.wait()
        except Exception as exc:  # noqa: BLE001 – Fehler gehören in die Anzeige
            self.lines.append(f"Fehler: {exc}")
            self.returncode = -1
        finally:
            with self.lock:
                self.running = False
                self.finished_at = datetime.now(UTC)

    def status(self) -> dict:
        lines = list(self.lines)
        done = next((ln for ln in reversed(lines) if ln.startswith("Fertig:")), None)
        progress = next((ln for ln in reversed(lines) if ln.strip()), None)
        return {
            "running": self.running,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
            "ok": None if self.running or self.returncode is None else self.returncode == 0,
            "progress": progress,
            "summary": done.removeprefix("Fertig: ") if done else None,
            "log": lines[-20:],
        }


job = SyncJob()


def last_sync() -> dict | None:
    path = get_settings().data_dir / "last-sync.json"
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


@router.get("/sync")
def sync_status() -> dict:
    return {**job.status(), "last": last_sync()}


@router.post("/sync", status_code=202)
def start_sync(request: Request) -> dict:
    # Nur per fetch mit JSON – ein fremdes Formular kann den Sync so nicht auslösen
    if not request.headers.get("content-type", "").startswith("application/json"):
        raise HTTPException(status_code=415, detail="Bitte als JSON anfragen")
    if not job.start():
        raise HTTPException(status_code=409, detail="Ein Sync läuft bereits")
    return job.status()
