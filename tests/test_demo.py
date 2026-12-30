"""The demo page data and the local server. The real solver runs once, on a small demo-only scenario."""

import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "demo"))
import build_data  # noqa: E402
import server  # noqa: E402

from frs.heldout import partition_of  # noqa: E402


def page_data():
    text = build_data.OUT.read_text(encoding="utf-8")
    return json.loads(text.removeprefix("window.FRS_DATA = ").removesuffix(";\n"))


def test_page_data_is_what_the_evidence_gives():
    assert build_data.main(["--check"]) == 0


def test_page_shows_every_scenario_and_opens_with_a_typical_one():
    data = page_data()
    gains = sorted(s["gain"] for s in data["scenarios"])
    opening = next(s for s in data["scenarios"] if s["id"] == data["opening"])
    assert len(gains) == 96 and opening["gain"] == data["summary"]["median"] and opening["solver"]["status"] == "OPTIMAL"
    assert data["summary"]["mean"] == pytest.approx(sum(gains) / 96)


def test_page_lateness_equals_the_reported_total():
    """The page derives the lateness of each job itself; it must add up to the validated total."""
    for s in page_data()["scenarios"]:
        for m in s["methods"].values():
            end = {r[0]: r[3] for r in m["rows"]}
            assert sum(max(0, end[j["last"]] - j["due"]) for j in s["jobs"]) == m["T"], s["id"]


def test_settings_are_checked():
    assert server.parse("size=medium&number=12") == {"size": "medium", "flexibility": "low", "outage": "short", "due": "standard", "number": 12}


@pytest.mark.parametrize("query", ["size=huge", "number=0", "number=10000", "number=-1", "number=1.5", "number=", "number=%D9%A3", "path=x", "outage="])
def test_bad_settings_are_refused(query):
    with pytest.raises(server.BadRequest):
        server.parse(query)


def test_demo_seeds_belong_to_no_benchmark():
    assert {partition_of(server.DEMO_SEED_BASE + n) for n in (1, 9999)} == {None}


def test_live_scenario_is_solved_and_valid():
    out = server.solve(server.parse("size=small&number=3"))
    final = out["methods"]["final"]
    assert final["valid"] and final["D"] <= out["budget"] and final["T"] <= out["methods"][out["best"]]["T"] and out["failure"] is None


@pytest.fixture
def url():
    s = server.make_server(0)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{s.server_address[1]}"
    s.shutdown()
    s.server_close()


def get(address, **headers):
    try:
        with urllib.request.urlopen(urllib.request.Request(address, headers=headers), timeout=10) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_server_answers(url, monkeypatch):
    monkeypatch.setattr(server, "solve", lambda settings: settings)
    assert b"<h1>" in get(url + "/")[1]
    assert get(url + "/../server.py")[0] == 404 and get(url + "/%2e%2e/server.py")[0] == 404
    assert get(url + "/api/solve?size=huge")[0] == 400
    assert json.loads(get(url + "/api/solve?number=4")[1])["number"] == 4
    with server._one_at_a_time:
        assert get(url + "/api/solve?number=4")[0] == 429
    assert get(url + "/api/solve?number=4")[0] == 200


def test_other_websites_cannot_start_a_solve(url, monkeypatch):
    monkeypatch.setattr(server, "solve", lambda settings: settings)
    assert get(url + "/api/solve", **{"Sec-Fetch-Site": "cross-site"})[0] == 403
    assert get(url + "/api/solve", Host="attacker.example")[0] == 403 and get(url + "/", Host="attacker.example")[0] == 403
    assert get(url + "/api/solve", **{"Sec-Fetch-Site": "same-origin"})[0] == 200
    assert get(url + "/", **{"Sec-Fetch-Site": "cross-site"})[0] == 200  # a normal link to the page


def test_failed_solve_hides_the_details(url, monkeypatch):
    def broken(settings):
        raise RuntimeError("secret path")

    monkeypatch.setattr(server, "solve", broken)
    status, body = get(url + "/api/solve")
    assert status == 500 and b"secret" not in body
    assert not server._one_at_a_time.locked()
