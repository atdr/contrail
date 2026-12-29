"""The offline generator for the airport name table."""

import runpy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import Mock, mock_open

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "refresh_airport_names.py"
SPEC = spec_from_file_location("refresh_airport_names", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
refresh = module_from_spec(SPEC)
SPEC.loader.exec_module(refresh)

KNOWN = {code: {"lat": 10.0, "lon": 20.0} for code in ("AAA", "BBB", "CCC", "DDD")}


def source(code, name="Field", city="Town", kind="small_airport", service="no", lat=10.0):
    """An OurAirports row, as far as the script reads it."""
    return {
        "iata_code": code,
        "name": name,
        "municipality": city,
        "type": kind,
        "scheduled_service": service,
        "latitude_deg": str(lat),
        "longitude_deg": "20.0",
    }


def test_rows_are_chosen_by_code_and_copied_apart_from_outer_whitespace():
    """Closed airports, malformed codes and codes airportsdata lacks are left
    out, and the rest are sorted by code."""
    rows, left_out = refresh.build_rows(
        [
            source("CCC", " Third  Field (BA 1) ", " Città (TO) "),
            source("AAA", "First", ""),
            source("BBB", kind="closed"),
            source("ZZZ"),
            source(""),
            source("AB"),
        ],
        KNOWN,
    )

    assert rows == [
        {"iata": "AAA", "name": "First", "city": ""},
        {"iata": "CCC", "name": "Third  Field (BA 1)", "city": "Città (TO)"},
    ]
    assert left_out == {"missing": ["BBB", "DDD"], "distant": [], "ambiguous": []}


def test_a_code_placed_over_30_km_from_airportsdata_is_dropped():
    """It means a different airport there. A degree of latitude is 111 km."""
    rows, left_out = refresh.build_rows([source("AAA", lat=10.26), source("BBB", lat=10.28)], KNOWN)

    assert [row["iata"] for row in rows] == ["AAA"]
    assert left_out["distant"] == ["BBB"]


def test_a_distant_row_does_not_contest_a_near_one():
    rows, left_out = refresh.build_rows(
        [
            source("AAA", "Near"),
            source("AAA", "Far", kind="large_airport", service="yes", lat=50.0),
        ],
        KNOWN,
    )

    assert [row["name"] for row in rows] == ["Near"]
    assert left_out["distant"] == []


def test_a_shared_code_goes_to_scheduled_service_then_the_larger_airport():
    """A tie that neither settles is dropped rather than guessed."""
    rows, left_out = refresh.build_rows(
        [
            source("AAA", "Large", kind="large_airport"),
            source("AAA", "Served", service="yes"),
            source("BBB", "Heliport", kind="heliport"),
            source("BBB", "Small"),
            source("BBB", "Medium", kind="medium_airport"),
            source("BBB", "Large", kind="large_airport"),
            source("CCC", "One"),
            source("CCC", "Other"),
        ],
        KNOWN,
    )

    assert [row["name"] for row in rows] == ["Served", "Large"]
    assert left_out["ambiguous"] == ["CCC"]


def test_fetch_identifies_itself_and_reads_utf_8(monkeypatch):
    response = Mock(content='iata_code,name\nAAA,"Zürich, Field"\n'.encode())
    get = Mock(return_value=response)
    monkeypatch.setattr(refresh.requests, "get", get)

    assert refresh.fetch() == [{"iata_code": "AAA", "name": "Zürich, Field"}]
    get.assert_called_once_with(
        refresh.SOURCE_URL,
        headers={"User-Agent": refresh.USER_AGENT},
        timeout=refresh.REQUEST_TIMEOUT,
    )
    response.raise_for_status.assert_called_once_with()


def offline(monkeypatch, output, sources):
    monkeypatch.setattr(refresh, "OUTPUT", output)
    monkeypatch.setattr(refresh, "fetch", lambda: sources)
    monkeypatch.setattr(refresh.airportsdata, "load", lambda _code_type: KNOWN)


def test_main_writes_lf_csv_and_reports_what_it_left_out(tmp_path, monkeypatch, capsys):
    output = tmp_path / "nested" / "airport_names.csv"
    offline(
        monkeypatch,
        output,
        [source("BBB", "Second, Field"), source("AAA"), source("CCC"), source("CCC")],
    )
    monkeypatch.setattr(refresh, "MINIMUM_ROWS", 2)

    assert refresh.main() == 0

    assert output.read_bytes() == b'iata,name,city\nAAA,Field,Town\nBBB,"Second, Field",Town\n'
    assert list(output.parent.iterdir()) == [output]
    report = capsys.readouterr().out
    assert "4 row(s) returned" in report
    assert "Wrote 2 airport(s)" in report
    assert "1 airportsdata code(s) are not in OurAirports" in report
    assert "0 dropped as over 30 km apart" in report
    assert "1 dropped as ambiguous.\n    CCC\n" in report


def test_main_keeps_the_old_table_when_the_result_is_tiny(tmp_path, monkeypatch, capsys):
    output = tmp_path / "airport_names.csv"
    output.write_text("old\n")
    offline(monkeypatch, output, [source("AAA")])

    assert refresh.main() == 1

    assert output.read_text() == "old\n"
    assert "not overwriting" in capsys.readouterr().out


def test_a_write_that_fails_leaves_the_old_table(tmp_path, monkeypatch):
    output = tmp_path / "airport_names.csv"
    output.write_text("old\n")
    monkeypatch.setattr(refresh, "OUTPUT", output)

    with pytest.raises(ValueError):
        refresh.write_table([{"unexpected": "column"}])

    assert output.read_text() == "old\n"
    assert list(tmp_path.iterdir()) == [output]


def test_script_entrypoint_exits_with_main_result(monkeypatch):
    """Run directly, an empty download is refused and nothing is written."""
    response = Mock(content=b"")
    monkeypatch.setattr(refresh.requests, "get", Mock(return_value=response))
    opened = mock_open()
    monkeypatch.setattr("builtins.open", opened)

    with pytest.raises(SystemExit) as caught:
        runpy.run_path(refresh.__file__, run_name="__main__")

    assert caught.value.code == 1
    assert not any("w" in str(call) for call in opened.call_args_list)
