"""The offline generator for the airline lookup table."""

import csv
import runpy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest.mock import Mock, mock_open

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "refresh_airline_codes.py"
SPEC = spec_from_file_location("refresh_airline_codes", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
refresh = module_from_spec(SPEC)
SPEC.loader.exec_module(refresh)


def binding(item, iata, icao, name="", aliases="", dissolved=""):
    """A compact Wikidata binding using the nested value shape its API returns."""
    values = {
        "item": item,
        "iata": iata,
        "icao": icao,
        "name": name,
        "aliases": aliases,
        "dissolved": dissolved,
    }
    return {key: {"value": value} for key, value in values.items() if value}


def test_normalize_and_value_match_runtime_lookup_keys():
    """Generated names must use the same whitespace and case rules as the
    resolver that will later read them, including absent optional bindings."""
    assert refresh.normalize("  British   AIRWAYS ") == "british airways"
    assert refresh.value({"name": {"value": "  Example Air  "}}, "name") == "Example Air"
    assert refresh.value({}, "name") == ""


def test_fetch_uses_the_wikidata_query_contract(monkeypatch):
    """The manual refresh identifies itself, asks for JSON, and cannot wait
    forever on the public SPARQL endpoint."""
    response = Mock()
    response.json.return_value = {"results": {"bindings": [{"item": {"value": "one"}}]}}
    get = Mock(return_value=response)
    monkeypatch.setattr(refresh.requests, "get", get)

    assert refresh.fetch() == [{"item": {"value": "one"}}]
    get.assert_called_once_with(
        refresh.SPARQL_URL,
        params={"query": refresh.QUERY, "format": "json"},
        headers={
            "User-Agent": refresh.USER_AGENT,
            "Accept": "application/sparql-results+json",
        },
        timeout=refresh.REQUEST_TIMEOUT,
    )
    response.raise_for_status.assert_called_once_with()


def test_build_rows_rejects_bad_and_ambiguous_designators():
    """Invalid shapes, conflicted entities, and live carriers sharing one ICAO
    code are safer omitted than resolved confidently to the wrong airline."""
    bindings = [
        binding("bad-iata", "ABC", "BAD"),
        binding("bad-icao", "AB", "LONG"),
        binding("many-iata", "AA", "MUL"),
        binding("many-iata", "BB", "MUL"),
        binding("many-icao", "CC", "ONE"),
        binding("many-icao", "CC", "TWO"),
        binding("ambiguous-a", "DD", "DUP", "First Air"),
        binding("ambiguous-b", "EE", "DUP", "Second Air"),
    ]

    rows, dropped = refresh.build_rows(bindings)

    assert rows == []
    assert dropped == ["ICAO DUP: DD, EE"]


def test_build_rows_prefers_live_carriers_and_filters_aliases():
    """A current carrier wins over dissolved records, while designators,
    duplicates, and aliases beyond the cap stay out of the shipped table."""
    aliases = "Active Air|AA|ACT|Shared|Shared|" + "|".join(f"Alias {n}" for n in range(1, 13))
    bindings = [
        binding("active", "AA", "ACT", "Active Air", aliases),
        binding("former", "AA", "ACT", "Former Air", "Former Alias", "2020-01-01"),
        binding("unnamed", "AA", "ACT", dissolved="2020-01-01"),
        binding("old-code", "BB", "NOW", "Old Name", dissolved="2020-01-01"),
        binding("live-code", "CC", "NOW", "Current Name"),
    ]

    rows, dropped = refresh.build_rows(bindings)

    assert dropped == []
    assert rows == [
        {
            "iata": "AA",
            "icao": "ACT",
            "display_name": "Active Air",
            "name": "Active Air",
            "aliases": "Shared|" + "|".join(f"Alias {n}" for n in range(1, 12)),
        },
        {
            "iata": "CC",
            "icao": "NOW",
            "display_name": "Current Name",
            "name": "Current Name",
            "aliases": "",
        },
    ]


def test_ambiguous_names_are_removed_without_touching_unique_ones():
    """A prose name owned by several IATA codes must fall back to live lookup,
    without discarding names and aliases that still resolve uniquely, or the
    name shown for the code."""
    rows = [
        {
            "iata": "AA",
            "display_name": "Shared Name",
            "name": " Shared Name ",
            "aliases": "Unique A|Clash||",
        },
        {"iata": "BB", "name": "Other", "aliases": "shared name|Clash|Unique B"},
    ]

    assert refresh.drop_ambiguous_names(rows) == ["clash", "shared name"]
    assert rows == [
        {"iata": "AA", "display_name": "Shared Name", "name": "", "aliases": "Unique A"},
        {"iata": "BB", "name": "Other", "aliases": "Unique B"},
    ]

    unique = [{"iata": "CC", "name": "Solo", "aliases": "Only"}]
    assert refresh.drop_ambiguous_names(unique) == []
    assert unique[0]["name"] == "Solo"


def test_main_writes_lf_csv_and_reports_every_kind_of_ambiguity(tmp_path, monkeypatch, capsys):
    """The command writes the complete deterministic CSV and makes discarded
    data visible, while capping a potentially long diagnostic list."""
    output = tmp_path / "nested" / "airline_codes.csv"
    rows = [
        {"iata": "AA", "icao": "AAA", "display_name": "Alpha", "name": "Alpha", "aliases": "A"},
        {"iata": "BB", "icao": "BBB", "display_name": "Beta", "name": "", "aliases": ""},
    ]
    dropped_names = [f"ambiguous {number}" for number in range(21)]
    monkeypatch.setattr(refresh, "OUTPUT", output)
    monkeypatch.setattr(refresh, "fetch", lambda: [{"binding": True}])
    monkeypatch.setattr(refresh, "build_rows", lambda _bindings: (rows, ["ICAO DUP: AA, BB"]))
    monkeypatch.setattr(refresh, "drop_ambiguous_names", lambda _rows: dropped_names)

    assert refresh.main() == 0

    with output.open(newline="") as handle:
        assert list(csv.DictReader(handle)) == rows
    assert b"\r\n" not in output.read_bytes()
    report = capsys.readouterr().out
    assert "1 binding(s) returned" in report
    assert "1 carry a usable name, 1 are ICAO-only" in report
    assert "Dropped 1 ambiguous ICAO code(s)" in report
    assert "Blanked 21 name(s)" in report
    assert "... and 1 more" in report

    monkeypatch.setattr(refresh, "drop_ambiguous_names", lambda _rows: dropped_names[:1])
    assert refresh.main() == 0
    assert "... and" not in capsys.readouterr().out


def test_the_query_reads_names_wikidata_lists_for_all_languages():
    """atdr/contrail#193: "Delta Airlines" and "KLM Royal Dutch Airlines" are
    stored under "mul", so asking for English alone loses them."""
    assert '?altLabel FILTER(LANG(?altLabel) IN ("en", "mul"))' in refresh.QUERY


def test_main_reports_names_the_new_table_can_no_longer_look_up(tmp_path, monkeypatch, capsys):
    """A lost spelling is otherwise invisible: the refresh succeeds and
    codeshares under that name quietly stop resolving offline."""
    output = tmp_path / "airline_codes.csv"
    output.write_text(
        "iata,icao,display_name,name,aliases\n"
        "AA,AAA,Alpha,Alpha,Alpha Air|Moved|Kept\n"
        "BB,BBB,Beta,,\n"
    )
    rows = [
        # A change of case or column is not a lost name.
        {"iata": "AA", "icao": "AAA", "display_name": "Kept", "name": "KEPT", "aliases": "Alpha"},
        {"iata": "BB", "icao": "BBB", "display_name": "Beta", "name": "Beta", "aliases": "Moved"},
    ]
    monkeypatch.setattr(refresh, "OUTPUT", output)
    monkeypatch.setattr(refresh, "fetch", lambda: [])
    monkeypatch.setattr(refresh, "build_rows", lambda _bindings: (rows, []))

    assert refresh.main() == 0
    report = capsys.readouterr().out
    assert "2 name(s) the previous table could look up have changed" in report
    assert "    AA Alpha Air: gone\n    AA Moved: now BB\n" in report

    assert refresh.main() == 0
    assert "have changed" not in capsys.readouterr().out


def test_main_has_no_ambiguity_report_when_nothing_was_dropped(tmp_path, monkeypatch, capsys):
    """A clean refresh should report its output counts without printing empty
    warning sections that imply data was discarded."""
    monkeypatch.setattr(refresh, "OUTPUT", tmp_path / "airline_codes.csv")
    monkeypatch.setattr(refresh, "fetch", lambda: [])
    monkeypatch.setattr(refresh, "build_rows", lambda _bindings: ([], []))
    monkeypatch.setattr(refresh, "drop_ambiguous_names", lambda _rows: [])

    assert refresh.main() == 0

    report = capsys.readouterr().out
    assert "Dropped" not in report
    assert "Blanked" not in report


def test_script_entrypoint_exits_with_main_result(monkeypatch):
    """Executing the file directly follows the same successful path as calling
    main, with network and the generated output intercepted by the test."""
    response = Mock()
    response.json.return_value = {"results": {"bindings": []}}
    monkeypatch.setattr(refresh.requests, "get", Mock(return_value=response))
    monkeypatch.setattr("builtins.open", mock_open())

    with pytest.raises(SystemExit) as caught:
        runpy.run_path(refresh.__file__, run_name="__main__")

    assert caught.value.code == 0
