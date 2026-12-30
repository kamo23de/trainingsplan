"""Trainingsplan – individuelle Trainingsplanung auf Basis der Garmin-Historie."""

# Versionsschema: MAJOR.MINOR.PATCH. MINOR wird alle 30 PRs (nach Rückfrage) erhöht;
# PATCH zählt die PRs seit dieser Erhöhung: PATCH = PR-Nummer − SERIES_START_PR
# (bei regelmäßiger Erhöhung also PR-Nummer modulo 30). Zahl und Datum liest
# trainingsplan.version zur Laufzeit aus der Git-Historie; __version__ ist nur der
# Fallback ohne Git (wird bei jedem PR mitgezogen).
RELEASE_SERIES = "0.2"
SERIES_START_PR = 30  # PR, mit dem 0.2 begann → 0.2.0
__version__ = "0.2.4"
