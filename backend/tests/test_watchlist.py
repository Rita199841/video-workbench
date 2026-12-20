import json
from datetime import date
from types import SimpleNamespace

import pytest
from test_tts_analytics import sample

from app import hotspots
from app.daily_config import DailyAutomationConfig, PoolPolicy
from app.integrations.viral_pool.collection import collect
from app.watchlist import Watchlist


def test_watchlist_permissions_isolation_and_other_settings(workspace):
    c, owner, guest, username, pid, _ = workspace
    base = f"projects/{pid}"
    path = base + "/watchlist"
    empty = {"site": "US", "categories": [], "creators": []}
    assert c.get(path, headers=owner).json() == empty
    assert c.get(path, headers=guest).status_code == 404
    assert c.put(path, headers=guest, json={}).status_code == 404
    assert c.get(path).status_code == 401
    initial = c.get(base, headers=owner).json()["pack_config"]
    saved = dict(
        site="GB",
        categories=[" alpha ", "Beta"],
        creators=[dict(handle=" @Example ", note=" 测试 "), dict(handle="editor_1")],
    )
    expected = dict(
        site="GB",
        categories=["alpha", "Beta"],
        creators=[dict(handle="Example", note="测试"), dict(handle="editor_1", note=None)],
    )
    assert c.put(path, headers=owner, json=saved | {"previous": empty}).json() == expected
    assert c.put(path, headers=owner, json={"previous": empty}).status_code == 409
    assert c.get(base, headers=owner).json()["pack_config"] == initial | {"watchlist": expected}
    assert c.patch(base, headers=owner, json={"pack_config": {"tone": "简约"}}).status_code == 200
    assert c.get(path, headers=owner).json() == expected
    for role in ("member", "editor"):
        res = c.put(base + "/members", headers=owner, json=dict(username=username, role=role))
        assert res.status_code == 204
        assert c.get(path, headers=guest).json() == expected
        assert c.put(path, headers=guest, json=empty).status_code == (
            403 if role == "member" else 200
        )
    assert c.get(path, headers=owner).json() == empty
    assert c.put(path, headers=owner, json={"creators": [{"handle": "@"}]}).status_code == 422
    assert (
        c.patch(
            base, headers=owner, json={"pack_config": {"watchlist": {"site": "XX"}}}
        ).status_code
        == 422
    )
    assert c.get(path, headers=owner).json() == empty


@pytest.mark.parametrize(
    "bad",
    [
        {"site": "XX"},
        {"categories": ["   "]},
        {"categories": ["x", "X"]},
        {"categories": ["https://invalid.example"]},
        {"categories": ["x"] * 21},
        {"creators": [{"handle": "abc"}, {"handle": "@ABC"}]},
        {"creators": [{"handle": "x", "note": "a" * 101}]},
        {"creators": [{"handle": "a"}] * 31},
        {"creators": [{"handle": "@@"}]},
        {"not_a_setting": 1},
        {"creators": [{"handle": "x", "secret": 1}]},
        {"categories": ["a\x00"]},
    ],
)
def test_watchlist_invalid(bad):
    with pytest.raises(ValueError):
        Watchlist(**bad)


def test_full_pool_can_sync_to_daily():
    categories = [f"term{i}" for i in range(20)]
    creators = [dict(handle=f"author_{i}") for i in range(30)]
    for site in ("US", "GB", "MY", "PH", "VN", "TH", "ID", "JP"):
        saved = Watchlist(site=site, categories=categories, creators=creators)
        daily = DailyAutomationConfig(sorftime_site=saved.site, sorftime_queries=saved.categories)
        assert daily.sorftime_queries == categories and len(saved.creators) == 30


def test_full_snapshot_pages_include_non_ranked_observations(workspace):
    c, owner, guest, username, pid, _ = workspace
    base = f"projects/{pid}"
    root = base + "/analytics/tts"
    data = sample()
    data["first_page"]["videos"][0]["views"] = 0
    uploaded = c.post(
        root + "/import",
        headers=owner,
        json=dict(request_id="offline", snapshot_json=json.dumps(data), shop_label="合成一组"),
    ).json()
    suffix = "/snapshots/" + uploaded["id"] + "/videos"
    path = root + suffix
    assert c.get(path, headers=guest).status_code == 404
    assert (
        c.put(
            base + "/members", headers=owner, json=dict(username=username, role="member")
        ).status_code
        == 204
    )
    assert [r["video_id"] for r in c.get(path + "?limit=2", headers=guest).json()] == ["11", "12"]
    assert [r["video_id"] for r in c.get(path + "?offset=2", headers=guest).json()] == ["13"]
    assert c.get(path + "?limit=201", headers=owner).status_code == 422
    other = c.post("projects", headers=owner, json=dict(name="测试二", product="合成")).json()["id"]
    assert c.get(f"projects/{other}/analytics/tts" + suffix, headers=owner).status_code == 404


def test_search_terms_and_creator_identity():
    service = SimpleNamespace(search=lambda *args: [{"video_id": "100", "author_name": "@Exam"}])
    _, items = collect(service, "title", ["a", "b"], "GB", 1, date.today(), PoolPolicy())
    assert items[0]["search_terms"] == ["a", "b"]
    item = SimpleNamespace(metrics_json=items[0])

    def matches(category=None, creator=None, creator_id=None):
        return bool(
            hotspots.page(
                [item],
                "views",
                category,
                creator,
                "sorftime",
                0,
                5,
                exact_creator=True,
                creator_id=creator_id,
            )
        )

    assert matches("b") and matches(creator="Exam") and not matches(creator="@ex")
    item.metrics_json["tts"] = {"author_name": "@Exam", "author_id": "12"}
    assert matches(creator_id="12") and not matches(creator_id="1")
