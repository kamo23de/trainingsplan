from datetime import date

from trainingsplan.version import Release, current_release, parse_log


def test_parse_merge_commit():
    lines = [
        "2026-12-31\tEin direkter Commit",
        "2026-12-30\tMerge pull request #29 from kamo23de/feature/alle-aktivitaeten",
        "2026-12-29\tMerge pull request #28 from kamo23de/fix/gpx-feldwerte",
    ]
    rel = parse_log(lines, "0.1", 0)
    assert rel == Release("0.1.29", date(2026, 12, 30))
    assert rel.label == "v0.1.29 (30.12.2026)"


def test_parse_squash_commit():
    rel = parse_log(["2027-01-05\tKalender: Wochenansicht (#31)"], "0.2", 30)
    assert rel.version == "0.2.1"


def test_no_pr_in_log():
    assert parse_log(["2026-01-01\tInitial commit"], "0.2", 30) is None
    assert Release("0.2.30", None).label == "v0.2.30"


def test_current_release_has_version():
    rel = current_release()
    assert rel.version.startswith("0.2.")


def test_patch_resets_with_series():
    line = "2026-12-30\tMerge pull request #{} from x/y"
    assert parse_log([line.format(30)], "0.2", 30).version == "0.2.0"
    assert parse_log([line.format(33)], "0.2", 30).version == "0.2.3"
    assert parse_log([line.format(60)], "0.3", 60).version == "0.3.0"
