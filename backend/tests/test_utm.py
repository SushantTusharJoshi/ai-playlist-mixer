"""UTM capture: tags on the join, aggregated counts only, host-only endpoint, bounded safe values."""
from __future__ import annotations

import json

from fastapi.testclient import TestClient

from app.data import PARTIES
from tests.conftest import host_headers


def _join(client: TestClient, code: str, name: str, utm: dict | None = None):
    body = {"display_name": name, "genre": "pop"}
    if utm is not None:
        body["utm"] = utm
    return client.post(f"/party/{code}/join", json=body)


def test_joins_are_counted_per_tag_and_shown_to_the_host(client: TestClient, party_code: str):
    code = party_code
    assert _join(client, code, "Ann", {"source": "Flyer", "medium": "qr", "campaign": "dec"}).status_code == 200
    assert _join(client, code, "Bo", {"source": "flyer", "medium": "qr", "campaign": "dec"}).status_code == 200
    assert _join(client, code, "Cy", {"source": "newsletter", "medium": "email"}).status_code == 200
    assert _join(client, code, "Di").status_code == 200  # no tags: joins, not counted

    r = client.get(f"/party/{code}/utm", headers=host_headers(code))
    assert r.status_code == 200
    assert r.json() == {
        "joins": 4, "tagged_joins": 3,
        "by_source": {"flyer": 2, "newsletter": 1},
        "by_medium": {"qr": 2, "email": 1},
        "by_campaign": {"dec": 2},
        "combos": [{"source": "flyer", "medium": "qr", "campaign": "dec", "joins": 2},
                   {"source": "newsletter", "medium": "email", "campaign": "", "joins": 1}],
    }


def test_only_the_host_can_read_the_counts(client: TestClient, party_code: str):
    code = party_code
    guest = _join(client, code, "Ann", {"source": "flyer"}).json()
    assert client.get(f"/party/{code}/utm").status_code == 403
    assert client.get(f"/party/{code}/utm", headers={"X-User-Key": guest["user_key"]}).status_code == 403
    assert client.get(f"/party/{code}/utm", headers={"X-Host-Key": "wrong"}).status_code == 403
    # and the counts are not in the public party view or the poll every device reads
    assert "utm_counts" not in client.get(f"/party/{code}").json()
    assert "utm" not in json.dumps(client.get(f"/party/{code}/poll").json())


def test_long_or_unsafe_values_are_dropped_and_the_join_still_works(client: TestClient, party_code: str):
    code = party_code
    bad = {"source": "a" * 65, "medium": "ann@example.com", "campaign": "<script>alert(1)</script>"}
    assert _join(client, code, "Ann", bad).status_code == 200
    assert _join(client, code, "Bo", {"source": "x|y|z", "medium": 7, "campaign": "a" * 5000}).status_code == 200
    assert _join(client, code, "Cy", {"source": "ok-" + "a" * 61, "medium": "bad value"}).status_code == 200
    assert PARTIES[code].utm_counts == {"ok-" + "a" * 61 + "||": 1}


def test_counts_hold_no_names_or_guest_ids_and_are_saved(client: TestClient, party_code: str, room_file):
    code = party_code
    joined = _join(client, code, "Annabel", {"source": "flyer"}).json()
    saved = json.loads((room_file.with_suffix(".d") / f"{code}.json").read_text())["party"]
    assert saved["utm_counts"] == {"flyer||": 1}
    text = json.dumps(saved["utm_counts"])
    assert "Annabel" not in text and joined["user_id"] not in text


def test_a_malformed_utm_value_is_treated_as_absent_and_the_join_goes_through(client: TestClient, party_code: str):
    code = party_code
    for i, bad in enumerate(["x", 7, ["flyer"], True, None]):
        r = _join(client, code, f"G{i}", bad)
        assert r.status_code == 200, bad
    assert PARTIES[code].utm_counts == {}
    assert len(PARTIES[code].members) == 5
