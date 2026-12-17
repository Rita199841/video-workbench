"""Synthetic works and candidate pools. All IDs and performance numbers are fictional."""

from copy import deepcopy

import pytest

from app.integrations import title_ranking as rank
from app.integrations import titles


def _work(number, title, family="直述描述", **metrics):
    return {
        "id": f"ref-{number}",
        "title_id": f"T{number}",
        "title": title,
        "hook_family": family,
        "hashtags": ["#desk", "#light", "#demo"],
        "gmv": None,
        "views": None,
        "ctr": None,
        **metrics,
    }


def _draft(title, topic, slot, family="直述描述", kind="场景", template="builtin-test"):
    return {
        "title": title,
        "hashtags": ["#desk", "#light", "#demo"],
        "hook_family": family,
        "point": {
            "text": topic,
            "kind": kind,
            "slot": slot,
            "source": f"分镜 {slot}",
            "quote": topic,
            "asset_version_id": f"asset-{slot}",
        },
        "template_id": template,
        "template_version": "v1",
        "template": "{point}",
        "reason": "引用片中要点。",
    }


def test_rank_best_segment_and_point_before_product_and_metrics():
    history = [
        _work(1, "Garden tour", gmv=9000),
        _work(2, "Lamp", gmv=8200),
        _work(3, "Travel case", views=700000),
        _work(4, "Reading light"),
        _work(5, "Travel case for a lamp"),
        _work(6, ""),
    ]
    shots = ["lamp in a travel case", "reading light in a study"]
    point = _draft("Reading in the study", "reading light", 2)["point"]
    ranked = rank.rank_history(history, shots, [point], "lamp", {})
    assert [r["reference_id"] for r in ranked] == ["ref-5", "ref-4", "ref-3", "ref-2", "ref-1"]
    assert ranked[0]["evidence"] == shots[0]
    assert ranked[1]["evidence"] == shots[1]
    assert "命中关键词" in ranked[1]["reason"]
    assert not ranked[-1]["evidence"] and "未命中" in ranked[-1]["reason"]
    assert rank.rank_history(history[::-1], shots, [point], "lamp", {}, limit=2) == ranked[:2]
    assert not rank.rank_history(history, shots, [], "lamp", {}, 0)


def test_family_rotation_never_displaces_a_stronger_video_match():
    works = [
        _work(1, "A reading desk on the balcony"),
        _work(2, "Balcony reading"),
        _work(3, "My desk", "自述故事", gmv=9000, views=70000),
    ]
    ranked = rank.rank_history(works, ["Reading at a desk on the balcony"], [], "lamp", {})
    assert [r["reference_id"] for r in ranked] == ["ref-1", "ref-2", "ref-3"]


@pytest.mark.parametrize("field", ["gmv", "views", "ctr"])
def test_metrics_are_tiebreakers_and_distinguish_known_zero(field):
    history = [
        _work(1, "Desk organization"),
        _work(2, "Desk display", **{field: 0}),
        _work(3, "Desk overview", **{field: 2}),
    ]
    matches = rank.rank_history(history, ["Desk"], [], "chair", {})
    assert [row["reference_id"] for row in matches] == ["ref-3", "ref-2", "ref-1"]


def test_product_rotation_usage_and_repeated_source_text():
    history = [
        _work(1, "书桌与窗台", gmv=7000),
        _work(2, "书桌上的台灯"),
        _work(3, "我的书桌", "自述故事"),
        _work(4, "书桌整理", gmv=100),
        _work(5, "书桌整理"),
        _work(6, "书桌布置", gmv=250),
    ]
    matches = rank.rank_history(history, ["书桌"], [], "lamp", {"书桌与窗台": 4}, limit=6)
    assert [r["reference_id"] for r in matches] == ["ref-2", "ref-3", "ref-6", "ref-4", "ref-1"]


def test_generated_titles_never_reuse_history_or_fill_slots_with_the_same_point():
    pool = [
        _draft("A desk lamp for late reading", "reading", 1),
        _draft("台灯收纳方式!", "收纳", 2),
        _draft("Opening the package", "unboxing", 3),
        _draft("My packing story", "unboxing", 3, "自述故事"),
        _draft("Folding arm demonstration", "foldable", 4),
    ]
    history = {"a desk lamp for late reading", "台灯收纳方式"}
    earlier = {"folding arm demonstration!"}
    original = deepcopy(pool)
    selected = rank.choose(pool, [], history, earlier, {})
    assert len(selected) == 1
    assert selected[0]["point"]["text"] == "unboxing"
    assert selected[0]["reference_id"] is None
    assert pool == original and earlier == {"folding arm demonstration!"}
    assert not rank.choose([], [], history, earlier, {})
    assert not rank.choose(pool, [], history, earlier, {}, limit=0)


def test_reference_needs_a_point_match_and_prefers_same_family():
    rows = [
        _work(1, "A pencil on my desk", "自述故事"),
        _work(2, "Reading position"),
        _work(3, "My reading corner", "自述故事"),
        _work(4, "Light for a classroom"),
    ]
    refs = rank.rank_history(rows, ["pencil", "reading"], [], "lamp", {})
    pool = [
        _draft("Reading after sunset", "reading", 1, "自述故事"),
        _draft("My classroom", "classroom", 2),
        _draft("A closer look at my journal", "journal", 3),
    ]
    choices = rank.choose(pool, refs, {titles.normalize(r["title"]) for r in rows}, set(), {})
    assert {r["point"]["text"]: r["reference_id"] for r in choices} == {
        "reading": "ref-3",
        "classroom": None,
        "journal": None,
    }


def test_batch_skips_used_copies_and_rotates_families_points_and_templates():
    subjects = [
        ["painting", "palette", "canvas", "brush", "easel"],
        ["pottery", "bowl", "clay", "kiln", "glaze"],
        ["cooking", "onions", "juice", "cheese", "soup"],
        ["climbing", "boots", "rope", "rock", "hiking"],
        ["drawing", "contour", "pencil", "sheet", "crayon"],
    ]
    families = ["直述描述", "人群场景", "体验赞叹", "促销行动", "自述故事"]
    seen = set()
    for index, group in enumerate(subjects):
        pool = [_draft("A closer look at the desk", "desk", 1)]
        for i, topic in enumerate(group):
            pool.append(_draft(f"Notes on {topic}", topic, i + 1))
            pool.append(_draft(f"{topic} study", topic, i + 1, families[i], template=f"P{i}"))
        result = rank.choose(pool, [], set(), seen, {}, rotation=index)
        assert len(result) == 5
        assert len({r["hook_family"] for r in result}) == 5
        assert len({r["point"]["slot"] for r in result}) == 5
        assert all(row["template_id"].startswith("P") for row in result)
        batch = {titles.normalize(row["title"]) for row in result}
        assert not batch & seen
        seen.update(batch)
    assert len(seen) == 25


def test_rotation_and_generation_repeat_controls():
    pool = [_draft("Desk essentials", "desk", 1), _draft("Switch on the light", "switch", 2)]
    assert rank.choose(pool, [], set(), set(), {}, 1)[0]["title"] == "Desk essentials"
    assert (
        rank.choose(pool, [], set(), set(), {}, 1, rotation=1)[0]["title"] == "Switch on the light"
    )
    assert (
        rank.choose(pool, [], set(), set(), {"desk essentials": 2}, 1)[0]["title"]
        == "Switch on the light"
    )


def test_indexed_similarity_notices_do_not_duplicate_exact_copy_notices():
    texts = ["夜读模式下的书桌布置", "夜读模式下的书桌布置图", "standing lamp", "desk", "desk"]
    history = {"standing lamp!", "desk", "table organizer", "a different room"}
    assert rank.similarity("\uff24ESK LAMP!", "desk lamp") == 1
    assert rank.similarity("夜读时光", "旅行") == 0
    assert 0.8 <= rank.similarity(texts[0], texts[1]) < 1
    warnings = rank.similar_warnings(texts, history)
    assert set(warnings) == set(texts[:3])
    assert "历史" in warnings["standing lamp"]
    assert "候选" in warnings[texts[0]]
    assert not rank.similar_warnings([], history)
