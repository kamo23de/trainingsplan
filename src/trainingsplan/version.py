"""Versionsnummer und Veröffentlichungsdatum für die Kopfzeile.

Die letzte Ziffer zählt die gemergten Pull Requests seit der letzten Erhöhung der
mittleren Ziffer (PR-Nummer − ``SERIES_START_PR``), das Datum ist das Datum des
zuletzt gemergten PR. Beides kommt aus ``git log`` des Repos, aus dem die
App läuft; ohne Git greift ``__version__`` aus dem Paket.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

from trainingsplan import RELEASE_SERIES, SERIES_START_PR, __version__

REPO_ROOT = Path(__file__).resolve().parents[2]
_PR = re.compile(r"(?:Merge pull request #|\(#)(\d+)")


@dataclass(frozen=True)
class Release:
    version: str
    released: date | None

    @property
    def label(self) -> str:
        """z. B. ``v0.2.30 (30.12.2026)``."""
        when = f" ({self.released:%d.%m.%Y})" if self.released else ""
        return f"v{self.version}{when}"


def parse_log(
    lines: list[str], series: str = RELEASE_SERIES, start_pr: int = SERIES_START_PR
) -> Release | None:
    """Erste Zeile ``JJJJ-MM-TT<TAB>Betreff`` mit PR-Nummer → Release."""
    for line in lines:
        day, _, subject = line.partition("\t")
        m = _PR.search(subject)
        if m:
            try:
                released = date.fromisoformat(day.strip())
            except ValueError:
                released = None
            patch = max(int(m.group(1)) - start_pr, 0)
            return Release(f"{series}.{patch}", released)
    return None


@lru_cache(maxsize=1)
def current_release() -> Release:
    try:
        out = subprocess.run(
            ["git", "-C", str(REPO_ROOT), "log", "--first-parent", "-200", "--format=%cs%x09%s"],
            capture_output=True,
            text=True,
            timeout=3,
            check=True,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        out = ""
    return parse_log(out.splitlines()) or Release(__version__, None)
