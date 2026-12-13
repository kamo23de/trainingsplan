import io
import zipfile
from datetime import date

from fitfactory import make_fit

from trainingsplan.sources import garmin_api


class FakeClient:
    def __init__(self, total: int):
        self.total = total
        self.calls = []

    def search_activities(self, *, start, limit, start_date, end_date):
        self.calls.append(start)
        ids = range(start, min(start + limit, self.total))
        return [{"activityId": i + 1} for i in ids]

    def download_activity(self, activity_id):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as z:
            z.writestr(f"{activity_id}_ACTIVITY.fit", make_fit())
        return buffer.getvalue()


def test_pagination_fetches_all_pages(monkeypatch):
    monkeypatch.setattr(garmin_api, "PAUSE_S", 0)
    client = FakeClient(total=250)
    found = list(garmin_api.iter_activities(client, date(2022, 1, 1), date(2026, 1, 1)))
    assert len(found) == 250
    assert client.calls == [0, 100, 200]


def test_download_extracts_fit_from_zip(monkeypatch):
    monkeypatch.setattr(garmin_api, "PAUSE_S", 0)
    files = garmin_api.download_fit_files(FakeClient(total=1), 42)
    assert [name for name, _ in files] == ["42_ACTIVITY.fit"]


def test_records_accepts_wrapped_payload():
    assert garmin_api._records({"activityList": [{"activityId": 1}]}) == [{"activityId": 1}]
    assert garmin_api._records(None) == []


def _http_error(status):
    return garmin_api.HttpError(status_code=status, method="GET", url="u", response_text="")


def test_retry_on_gateway_timeout(monkeypatch):
    monkeypatch.setattr(garmin_api, "PAUSE_S", 0)
    monkeypatch.setattr(garmin_api, "RETRY_DELAYS_S", (0, 0))
    client = FakeClient(total=1)
    original = client.download_activity
    failures = iter([_http_error(504)])

    def flaky(activity_id):
        for exc in failures:
            raise exc
        return original(activity_id)

    client.download_activity = flaky
    assert len(garmin_api.download_fit_files(client, 7)) == 1


def test_no_retry_on_not_found(monkeypatch):
    import pytest

    monkeypatch.setattr(garmin_api, "RETRY_DELAYS_S", (0, 0))
    calls = []

    class Missing(FakeClient):
        def download_activity(self, activity_id):
            calls.append(activity_id)
            raise _http_error(404)

    with pytest.raises(garmin_api.HttpError):
        garmin_api.download_fit_files(Missing(total=1), 7)
    assert calls == [7]


def test_gives_up_after_retries(monkeypatch):
    import pytest

    monkeypatch.setattr(garmin_api, "RETRY_DELAYS_S", (0, 0))
    calls = []

    class Down(FakeClient):
        def download_activity(self, activity_id):
            calls.append(activity_id)
            raise _http_error(504)

    with pytest.raises(garmin_api.HttpError):
        garmin_api.download_fit_files(Down(total=1), 7)
    assert len(calls) == 3


# --- Distanz aus Garmin Connect ----------------------------------------------------

from trainingsplan.sources.garmin_api import fill_distance, summary_distance_m  # noqa: E402
from trainingsplan.storage.models import Activity  # noqa: E402


def test_summary_distance_ignores_missing_and_zero():
    assert summary_distance_m({"distance": 4250.0}) == 4250.0
    assert summary_distance_m({"distance": 0.0}) is None
    assert summary_distance_m({}) is None


def test_fill_distance_for_rowing_without_file_distance():
    rowing = Activity(sport="rowing", distance_m=0.0)
    assert fill_distance(rowing, {"distance": 5000.0})
    assert rowing.distance_m == 5000.0 and rowing.distance_from_summary
    # erneut geändert in Garmin Connect → aktualisieren
    assert fill_distance(rowing, {"distance": 5200.0}) and rowing.distance_m == 5200.0
    # unverändert → nichts zu tun
    assert not fill_distance(rowing, {"distance": 5200.0})


def test_fill_distance_keeps_file_distance():
    ride = Activity(sport="cycling", distance_m=42000.0, distance_from_summary=False)
    assert not fill_distance(ride, {"distance": 41950.0})
    assert ride.distance_m == 42000.0
    legacy = Activity(sport="cycling", distance_m=None, distance_from_summary=None)
    assert fill_distance(legacy, {"distance": 1000.0})


def test_cli_garmin_distances(monkeypatch):
    from datetime import UTC, datetime

    from typer.testing import CliRunner

    from trainingsplan import cli
    from trainingsplan.sources import garmin_api
    from trainingsplan.storage.db import get_sessionmaker, init_db

    init_db()
    with get_sessionmaker()() as db:
        db.add_all(
            [
                Activity(
                    source="garmin_api",
                    source_id="111",
                    sport="rowing",
                    distance_m=0.0,
                    start_time=datetime(2026, 12, 13, 18, 26, 9, tzinfo=UTC),
                    content_hash="a",
                ),
                Activity(
                    source="garmin_export",
                    source_id="x.fit",
                    sport="rowing",
                    distance_m=0.0,
                    start_time=datetime(2026, 11, 29, 14, 16, 48, tzinfo=UTC),
                    content_hash="b",
                ),
            ]
        )
        db.commit()

    class Fake:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    summaries = [
        {"activityId": 111, "distance": 2000.0, "startTimeGMT": "2026-12-13 18:26:09"},
        {"activityId": 222, "distance": 6500.0, "startTimeGMT": "2026-11-29 14:16:48"},
    ]
    monkeypatch.setattr(garmin_api, "open_client", lambda: Fake())
    monkeypatch.setattr(garmin_api, "iter_activities", lambda c, a, b: iter(summaries))
    result = CliRunner().invoke(cli.app, ["garmin-distances"])
    assert result.exit_code == 0, result.output
    assert "2 Distanzen übernommen" in result.output
    with get_sessionmaker()() as db:
        assert sorted(a.distance_m for a in db.query(Activity)) == [2000.0, 6500.0]
