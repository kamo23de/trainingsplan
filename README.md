# Trainingsplan

Individuelle Trainingsplanung auf Basis der eigenen Trainingshistorie aus Garmin Connect.
Schwerpunkt Radfahren (Leistungsmesser), eBike-Fahrten werden über die Herzfrequenz bewertet.

**Stufe 1 (aktuell):** Dashboard für die Rückschau auf die letzten 4 Jahre.
**Später:** Ziele erfassen und eine Planungsvorausschau erzeugen.

## Architektur

```
Garmin-Export (ZIP, einmalig)  ─┐
                                ├─▶ sources ─▶ ingest (FIT parsen) ─▶ storage (DB)
Garmin Personal API (laufend) ──┘                                         │
                                                                          ▼
                                     web (Dashboard)  ◀──  analytics (TSS, CTL/ATL/TSB, Zonen)
                                                                          ▲
                                                           goals (Ziele, FTP-Historie)
```

| Ordner | Aufgabe |
|---|---|
| `sources/` | Datenquellen: Garmin-Export (Historie) und Personal API (laufende Synchronisierung) |
| `ingest/` | FIT-Dateien parsen und als Aktivitäten speichern |
| `storage/` | Datenmodell (SQLAlchemy), lokal SQLite, später PostgreSQL |
| `analytics/` | Belastung (Power-TSS bzw. hrTSS), Fitness/Ermüdung/Form, Zonen |
| `goals/` | Ziele und Leistungsschwellen mit Gültigkeitszeitraum |
| `web/` | FastAPI-App mit Dashboard (Jinja2-Templates, kein Node.js nötig) |

Grundsätze:
- **Rohdaten bleiben unverändert** in `data/raw/`, die Datenbank lässt sich jederzeit neu daraus aufbauen.
- **FTP, Schwellenpuls und Ziele haben einen Zeitverlauf**, damit historische Werte korrekt berechnet werden.
- **Serverfähig:** alle Einstellungen über Umgebungsvariablen (`TP_…`), siehe `.env.example`.
- **Geheimnisse nie im Repo:** Der Garmin-Key liegt lokal im macOS-Schlüsselbund.

## Einrichtung auf dem Mac

Einmalig installieren:

```sh
xcode-select --install          # git und Compiler
# Homebrew: Installationsbefehl von https://brew.sh
brew install uv gh              # Python-Werkzeug und GitHub CLI
gh auth login                   # bei GitHub anmelden
```

Projekt holen und starten:

```sh
gh repo clone kamo23de/trainingsplan
cd trainingsplan
uv sync                         # lädt Python 3.13 und alle Abhängigkeiten
uv run trainingsplan init-db    # legt data/ und die Datenbank an
uv run trainingsplan serve      # Dashboard unter http://127.0.0.1:8000
```

Tests und Code-Prüfung:

```sh
uv run pytest
uv run ruff check .
```

## Seiten

- **Start** (`/`): Auswahl zwischen Rückblick und Planung mit den wichtigsten Eckdaten
- **Rückblick** (`/rueckblick`): Dashboard der Trainingshistorie
- **Planung** (`/planung`): Events, verfügbare Zeit, Prognose und Kalender
- **Fitnessalter** (`/fitness`): geschätzte VO2max, Fitnessalter, Messwerte (Gewicht, Taille,
  Ruhepuls, Blutdruck)

## Trainingsplanung

Bis zu drei **Hauptevents** bestimmen die Periodisierung, rückwärts gerechnet:
Grundlage → Aufbau → Spezifisch → Tapering → Event → Regeneration, mit einer
Entlastungswoche nach je drei Belastungswochen. **Nebenevents** (z. B. Brevets) werden als
Aufbauevents eingebaut – mit Vorbelastung bzw. Ruhe davor und Erholung danach.

Die Wochenbelastung ergibt sich aus der aktuellen Fitness (CTL) und der gewünschten
Steigerung je Phase, begrenzt durch die verfügbare Zeit je Wochentag. Jede Einheit hat
konkrete Vorgaben mit Wattbereichen auf Basis der aktuellen FTP.

**Abwechslung:** Die Radeinheiten wechseln wochenweise ihre Form (z. B. Sweet Spot
3 × 12, 2 × 20 oder Over-Under; lange Fahrten ruhig, mit Tempo-Abschnitt oder als
Event-Test). Dazu kommt **Ergänzungstraining**, auf der Planungsseite einzeln schaltbar:
Indoor-Rudern und Laufen (langsam aufgebaut, ab Lauf-Geh-Wechsel) ersetzen im Winter
und in Entlastungswochen eine Grundlage unter der Woche; Rumpf-Stabi (Programme A/B/C,
in leichten Wochen Mobilität) kommt 1–2× pro Woche dazu. Ein Klick auf eine Rumpf-Einheit im
Kalender zeigt jede Übung mit Grafik, Dosierung, Ausführung und typischem Fehler. In der spezifischen Phase und im
Tapering bleibt es beim Rad.

Fällt eine Entlastungswoche auf ein Nebenevent ab 150 km, wird sie um eine Woche nach
hinten verschoben – das Event ist dann die Schlüsseleinheit der Woche.

Die **Saisonübersicht** zeigt Phasen, Entlastungswochen, Events und die prognostizierte
Fitness als Zeitstrahl. Events lassen sich dort mit der Maus (oder per Pfeiltasten)
verschieben; der Plan wird sofort neu berechnet.

Der Plan wird bei jedem Aufruf neu berechnet. Die geplanten Einheiten eines Tages werden
dabei **eingefroren**, sobald der Tag beginnt (Tabelle `planned_workout`).

### Event-Ziel, GPX-Track und Empfehlung

Jedes Event (Haupt- oder Nebenevent) bekommt ein **Ziel** – Trainingsfahrt, Ankommen/locker,
Solide durchfahren, Ambitioniert, Wettkampf – und optional eine **Zielzeit**. Ein
**GPX-Track** lässt sich hochladen (gespeichert unter `data/events/`); Distanz und Höhenmeter
werden übernommen, Höhen geglättet, Anstiege erkannt.

Im Event-Dialog erscheint daraus eine **Empfehlung**: Zielleistung (Ebene, Obergrenze am Berg),
Fahr- und Gesamtzeit über das Höhenprofil (einfaches Fahrphysik-Modell, Pausen, Schlaf bei
mehrtägigen Events), Abgleich mit Zielzeit und Brevet-Zeitlimit, Belastung (TSS, kJ),
Verpflegung, Fitness-Prognose am Start gegenüber einem Richtwert, wichtigste Anstiege,
Übersetzungshinweis und Vorbereitung. „Frag KI zu diesem Event“ gibt Ziel, Strecke, Profil und
Empfehlung als Kontext mit.

Im Plan wirkt das Ziel bei Nebenevents: Trainingsfahrt ohne Entlasten davor, ambitioniert bzw.
Wettkampf mit zwei lockeren Tagen davor; die geschätzte Belastung richtet sich nach Ziel und
Höhenmetern.

### Verletzungen und Pausen

Auf der Planungsseite unter „Verletzungen und Pausen“ eine Verletzung mit Beginn und
voraussichtlicher Dauer eintragen. Der Plan rechnet sofort neu:

- **Pause:** keine Einheiten; je nach Auswahl jeden zweiten Tag 15 min Mobilität oder 45 min
  lockeres Rollen. Events in der Pause werden oben als Warnung gemeldet.
- **Wiedereinstieg** (standardmäßig so lang wie die Pause, 1–6 Wochen, in Kalenderwochen):
  Wochenbelastung steigt linear von 40 % auf 90 % der Belastung vor der Pause, Einheiten
  anfangs höchstens 1 h (jede Woche 45 min mehr), kein Laufen, Rudern ab der zweiten Hälfte,
  Tempo und lange Ausfahrt erst im letzten Drittel.
- Danach geht der normale Aufbau zu den Hauptevents weiter.

Dauert die Heilung länger oder geht es früher los, die Dauer anpassen bzw. „Pause endet heute“.

### Passung zum Plan

Beim Import (`sync`, `import-export`) wird jede neue Aktivität mit der eingefrorenen Planung
ihres Tages verglichen und erhält einen **Score von 0 bis 10**: Sportart (2), Dauer (3),
Belastung (3) und Intensität (2). Er erscheint im Kalender, in den Tabellen des Rückblicks und
in der Detailansicht. Verpasste Einheiten sind im Kalender durchgestrichen. Neu bewerten:
`uv run trainingsplan score`.

### Workouts auf das Garmin-Gerät

Jede geplante Einheit lässt sich als **FIT-Workout** mit allen Schritten (Leistungsziele in
% FTP) herunterladen oder – wenn das Gerät per USB als Laufwerk verbunden ist – direkt nach
`Garmin/NewFiles` übertragen (Button in der Detailansicht der Einheit). Geräte mit MTP
(z. B. Edge 840/1040) erscheinen am Mac nicht als Laufwerk: Datei herunterladen und mit
einem MTP-Programm kopieren. Fester Zielordner: `TP_GARMIN_DEVICE_DIR`. Eine Übertragung in
den Garmin-Connect-Kalender ist mit dem persönlichen API-Schlüssel nicht möglich. Neue Aktivitäten,
geänderte Events oder Verfügbarkeiten wirken sich daher sofort aus.

## Dashboard

`uv run trainingsplan serve` und http://127.0.0.1:8000 öffnen. Zeitraum wählbar
(3 Monate bis alles); enthält:

- Kennzahlen: Aktivitäten, Trainingszeit, Raddistanz, Höhenmeter, Ø Radstunden pro Woche,
  Fahrten ab 4 h, längste Fahrt, Stunden Ergänzungstraining sowie Fitness/Ermüdung/Form von heute
- Sportarten: Rad, eBike, Laufen, Rudern, Kraft, Sonstige – jeweils mit fester Farbe, im
  Wochenumfang und in der Übersicht „Nach Sportart“
- Fitness (CTL, 42 Tage) und Ermüdung (ATL, 7 Tage), darunter die Form (TSB)
- Wochenumfang in Stunden, getrennt nach Rad, eBike und Sonstigem
- Raddistanz im Jahresvergleich (kumuliert)
- FTP-Verlauf laut Gerät und manuell erfasst
- Alle Aktivitäten des Zeitraums in einer scrollbaren Tabelle: Klick auf den Spaltennamen sortiert (abwechselnd auf-/absteigend), Filter im Spaltenkopf für Name (enthält Text), Art (Rad inkl. eBike, Kraft, Rudern, Laufen, Sonstiges) sowie Mindestwerte für Dauer, Strecke, Höhenmeter und NP; Sortierung und Filter bleiben gespeichert

Zum Ausprobieren ohne echte Daten gibt es Demo-Daten in einem eigenen Ordner:

```sh
TP_DATA_DIR=./demo-data uv run python scripts/seed_demo.py
TP_DATA_DIR=./demo-data uv run trainingsplan serve
```

## Fitnessalter

Die Seite `/fitness` schätzt die VO2max auf zwei Wegen und rechnet sie in ein Fitnessalter um:
das Alter, in dem der Durchschnitt der HUNT-Referenzgruppe (Loe et al., PLoS One 2013) diese
VO2max hat.

- **Aus der Leistung:** beste mittlere 5-Minuten-Leistung der letzten 90 Tage (ohne eBike),
  VO2max ≈ 10,8 × W/kg + 7 (ACSM). Gewicht aus den eigenen Messungen, sonst aus dem
  Garmin-Profil in der FIT-Datei.
- **HUNT-Modell ohne Belastungstest** (Nes et al., Med Sci Sports Exerc 2011): Alter,
  Taillenumfang, Ruhepuls und ein Aktivitätsindex (0–15), der aus den Aktivitäten der letzten
  12 Wochen abgeleitet wird.

Einmalig Geburtsdatum und Geschlecht im Profil eintragen; Gewicht, Taille, Ruhepuls und
Blutdruck regelmäßig als Messung. Der Blutdruck wird über 30 Tage gemittelt und nach den
Kategorien der ESC-Leitlinie 2024 eingeordnet (Orientierung, keine Diagnose).

**Sync aus dem Browser:** Auf der Startseite stößt „Mit Garmin synchronisieren“ denselben
Abgleich an wie `trainingsplan sync` (Aktivitäten, Gewicht, Ruhepuls, nachgetragene Distanzen)
und zeigt Fortschritt und Ergebnis. Das Ergebnis des letzten Syncs – auch aus dem
Hintergrunddienst – steht in `data/last-sync.json`.

**Distanzen aus Garmin Connect:** Beim Indoor-Rudern ohne gekoppeltes Gerät enthält die
FIT-Datei der Uhr keine Distanz. Wird sie in Garmin Connect von Hand nachgetragen, übernimmt
`sync` sie (letzte 14 Tage). Für ältere Einheiten einmalig:

```sh
uv run trainingsplan garmin-distances
```

Distanzen aus der Datei (z. B. GPS) bleiben unverändert.

**Gewicht (mit Körperfett) und Ruhepuls** holt `sync` automatisch aus Garmin (Waage bzw.
Uhr, mindestens die letzten 14 Tage). Selbst eingetragene Werte haben Vorrang und werden nicht
überschrieben. Für den Rückblick einmalig:

```sh
uv run trainingsplan garmin-health-sync              # ab Beginn des Historienzeitraums
```

**Blutdruck** gibt die Personal API nicht heraus (geprüft: alle bekannten Adressen HTTP 404) –
er wird auf der Seite von Hand eingetragen.

Was Garmin für Gesundheitsdaten liefert, prüft
(nur lesend, ohne etwas zu speichern):

```sh
uv run trainingsplan garmin-health-check          # letzte 30 Tage
uv run trainingsplan garmin-health-check --save   # zusätzlich Rohantworten in data/
```

Für bereits importierte Aktivitäten die 5-Minuten-Leistung und das Gewicht einmalig aus den
abgelegten FIT-Dateien nachlesen (neue Importe bekommen beides automatisch):

```sh
uv run trainingsplan fitness-backfill
```

## Karten

Die Strecke einer Aktivität erscheint in der Detailansicht auf einer Karte von
OpenStreetMap (Leaflet, mitgeliefert unter `static/vendor/leaflet`). Die Kartenkacheln lädt der
Browser direkt von `tile.openstreetmap.org` – dafür ist eine Internetverbindung nötig, und der
OSM-Server sieht, welcher Kartenausschnitt abgerufen wird. Ohne Verbindung bleibt die Strecke
auf grauem Grund sichtbar. Mausrad-Zoom nach einem Klick in die Karte.

Das Symbol ⤢ neben „Strecke“ öffnet die Karte groß in einem zweiten Overlay über der
Aktivität (fast bildschirmfüllend, Mausrad-Zoom sofort aktiv). Esc oder × schließt nur die große
Karte, die Aktivität bleibt offen.

## KI-Assistent

Unter **Einstellungen** (`/einstellungen`) einmalig Anbieter, Adresse, Modell und API-Schlüssel
hinterlegen:

| Anbieter | Adresse | Modell (Beispiel) |
|---|---|---|
| Anthropic | `https://api.anthropic.com` | `claude-sonnet-5-5` |
| OpenAI-kompatibel | `https://api.openai.com/v1`, Ollama `http://localhost:11434/v1`, LM Studio `http://localhost:1234/v1` | wie beim Anbieter |

Der Schlüssel liegt im macOS-Schlüsselbund (Server: `TP_AI_API_KEY`); Anbieter, Adresse und
Modell in der Datenbank.

„Frag KI“ gibt es in der Planung (Plan prüfen, nächste 14 Tage anpassen, freie Frage), in jeder
geplanten Einheit, in der Aktivitätsansicht, im Rückblick und auf der Fitnessalter-Seite. Die App
schickt dabei den passenden Kontext mit (im Dialog unter „Was wird gesendet?“ einsehbar);
Messreihen und GPS-Spuren nie. Mit **„Kontext kopieren“** landen Anweisung, Kontext, bisheriges Gespräch
und die eingetippte Frage als fertiger Text in der Zwischenablage – zum Einfügen in einen
anderen KI-Client (funktioniert auch ohne eingerichteten Anbieter). Dessen Antwort lässt sich über **„Antwort
einfügen“** zurückgeben: Die App zeigt den Text und liest einen `plan-changes`-Block (auch als
`json`-Block oder ohne Kennung) als prüfbare Vorschläge mit „Übernehmen“-Knöpfen aus.

**KI-gestützte Planung:** Die KI kann konkrete Änderungen einzelner Tage vorschlagen. Jeder
Vorschlag wird geprüft (Datum, Art, Dauer, Events, Verletzungspausen) und erst nach Klick auf
„Übernehmen“ in den Plan geschrieben (`plan_override`). Der Planer setzt den Tag fest und
verteilt die übrige Wochenbelastung neu. Angepasste Einheiten sind im Kalender mit ✦ markiert
und lassen sich in der Einheit zurücknehmen.

## Hintergrunddienste (macOS)

Damit die App immer läuft und neue Aktivitäten von selbst kommen:

```sh
uv run trainingsplan service install          # Server + Abruf jede Stunde
uv run trainingsplan service install --interval 30 --no-server   # nur Abruf, alle 30 min
uv run trainingsplan service status           # läuft alles? letzte Abrufe
uv run trainingsplan service logs             # Protokoll des Abrufs (server: Protokoll des Servers)
uv run trainingsplan service uninstall        # beides entfernen
```

- Der **Server** startet beim Anmelden und nach einem Absturz neu, erreichbar unter
  http://127.0.0.1:8000 (nur auf diesem Mac).
- Der **Abruf** läuft beim Anmelden und danach im eingestellten Abstand; ein noch laufender
  Abruf wird nie doppelt gestartet. Er friert dabei auch die Tagesplanung für den
  Passungs-Score ein.
- Beides läuft nur, solange du angemeldet bist und der Mac wach ist. Beim ersten Abruf fragt
  macOS evtl. nach dem Zugriff auf den Schlüsselbund: „Immer erlauben“.
- Protokolle: `~/Library/Logs/trainingsplan/`
- Nach einem Update (`git pull`) die Dienste mit `service install` neu laden. Solange der
  Server-Dienst läuft, `serve` nicht zusätzlich von Hand starten (Port belegt).

## Garmin anbinden

Beide Wege liefern die Original-FIT-Dateien und landen im selben Import. Dieselbe Fahrt
wird dabei nur einmal gespeichert (Erkennung über Dateiinhalt und Startzeit).

**Zugang einrichten:** In Garmin Connect Web einen *Personal API Key* erstellen
(Laufzeit am besten 1 Jahr; der Key wird nur einmal angezeigt). Dann:

```sh
uv run trainingsplan garmin-key     # Key im Schlüsselbund speichern
uv run trainingsplan garmin-check   # Verbindung testen
```

**Historie und laufende Aktualisierung über die API:**

```sh
uv run trainingsplan sync                     # ab letzter Aktivität (beim ersten Mal: 4 Jahre)
uv run trainingsplan sync --since 2023-01-01  # gezielt ab einem Datum
```

**Alternative für die Historie – Garmin-Datenexport:** Falls die API nicht weit genug
zurückreicht, im Garmin-Konto den Datenexport anfordern und das ZIP importieren:

```sh
uv run trainingsplan import-export ~/Downloads/<export>.zip
```

## Leistungsschwellen

FTP und Schwellenpuls werden zunächst aus den FIT-Dateien übernommen (Werte, die zum
Zeitpunkt der Fahrt auf dem Gerät eingestellt waren). Eigene Werte haben Vorrang und
gelten ab dem angegebenen Datum bis zum nächsten Eintrag:

```sh
uv run trainingsplan threshold-add 2024-03-01 --ftp 265 --lthr 166 --note "FTP-Test"
uv run trainingsplan recompute                 # Belastung aller Fahrten neu berechnen
```

Die Datenbank lässt sich jederzeit neu aufbauen, die Rohdateien in `data/raw/` bleiben
erhalten: `uv run trainingsplan init-db --reset` und anschließend
`uv run trainingsplan import-export data/raw`.

## Versionsnummer

Oben rechts steht z. B. `v0.2.3 (30.12.2026)`. Die mittlere Ziffer wird alle 30 Pull Requests
erhöht (nach Rückfrage, als Nächstes bei PR #60); die letzte Ziffer zählt die PRs seit dieser
Erhöhung und beginnt dann wieder bei 0 – also PR-Nummer modulo 30 (PR #30 = 0.2.0,
PR #33 = 0.2.3). Das Datum ist das Datum des zuletzt gemergten PR. Nummer und Datum liest die App
beim Start aus `git log`; ohne Git gilt `__version__`. Beim Erhöhen werden in
`src/trainingsplan/__init__.py` `RELEASE_SERIES` und `SERIES_START_PR` angepasst.

## Nächste Schritte

1. ~~FIT-Import aus Garmin-Export und Personal API, TSS pro Aktivität~~
2. ~~Dashboard: Wochenumfänge, lange Fahrten, Fitness/Ermüdung/Form (CTL/ATL/TSB)~~
3. Gesundheitsdaten (HRV, Schlaf) über die Personal API
4. ~~Ziele erfassen und Planungsvorausschau~~
5. Geplante und absolvierte Einheiten abgleichen, Plan an Abweichungen anpassen
