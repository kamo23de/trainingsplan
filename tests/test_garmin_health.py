from datetime import date

from garmin_personal_api import HttpError
from typer.testing import CliRunner

from trainingsplan.sources.garmin_health import find_records, probes, run_probe

START, END = date(2026, 11, 11), date(2026, 12, 10)


class FakeClient:
    def __init__(self, bp_status=200):
        self.bp_status = bp_status

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, path, params=None):
        if "bloodpressure/range" in path:
            if self.bp_status != 200:
                raise HttpError(
                    status_code=self.bp_status, method="GET", url=path, response_text="Forbidden"
                )
            return {
                "measurementSummaries": [
                    {
                        "summaryDate": "2026-12-08",
                        "measurements": [
                            {
                                "systolic": 124,
                                "diastolic": 79,
                                "pulse": 52,
                                "measurementTimestampLocal": "2026-12-08T07:10:00.0",
                            }
                        ],
                    },
                    {
                        "summaryDate": "2026-12-01",
                        "measurements": [
                            {
                                "systolic": 128,
                                "diastolic": 81,
                                "measurementTimestampLocal": "2026-12-01T07:05:00.0",
                            }
                        ],
                    },
                ]
            }
        if "bloodpressure" in path:
            raise HttpError(status_code=404, method="GET", url=path, response_text="")
        return {}

    def get_weight_measurements(self, start, end):
        return {
            "dailyWeightSummaries": [
                {
                    "summaryDate": "2026-12-09",
                    "latestWeight": {"weight": 78400.0, "calendarDate": "2026-12-09"},
                }
            ]
        }

    def get_daily_summaries(self, start, end):
        return {"data": [{"calendarDate": "2026-12-09", "restingHeartRate": 48}]}


def _results(client):
    return {p.name: run_probe(client, p) for p in probes(START, END)}


def test_find_records_in_nested_payload():
    payload = {"a": [{"x": {"systolic": 120, "diastolic": 80}}, {"systolic": "kein Wert"}]}
    assert find_records(payload, "systolic", "diastolic") == [{"systolic": 120, "diastolic": 80}]


def test_probe_reports_blood_pressure_with_latest_value():
    res = _results(FakeClient())
    bp = res["Blutdruck (Zeitraum)"]
    assert bp.status == "ok" and bp.records == 2
    assert bp.latest == "2026-12-08"
    assert bp.example == {"datum": "2026-12-08", "systolic": 124, "diastolic": 79, "pulse": 52}
    assert res["Blutdruck (Tagesansicht)"].status == "nicht gefunden"
    assert res["Gewicht"].status == "ok"
    assert res["Ruhepuls (Tageszusammenfassung)"].example["restingHeartRate"] == 48


def test_probe_handles_forbidden_and_empty():
    res = _results(FakeClient(bp_status=403))
    assert res["Blutdruck (Zeitraum)"].status == "nicht freigegeben"
    assert res["Blutdruck (Zeitraum)"].http_status == 403
    assert res["Blutdruck (Statistik)"].status == "nicht gefunden"


def test_cli_health_check(monkeypatch, tmp_path):
    from trainingsplan import cli
    from trainingsplan.sources import garmin_api

    monkeypatch.setattr(garmin_api, "open_client", lambda: FakeClient())
    result = CliRunner().invoke(cli.app, ["garmin-health-check", "--save"])
    assert result.exit_code == 0, result.output
    assert "✓ Blutdruck (Zeitraum): ok" in result.output
    assert "Blutdruck ist über die API abrufbar" in result.output
    assert "Rohantworten gespeichert" in result.output
