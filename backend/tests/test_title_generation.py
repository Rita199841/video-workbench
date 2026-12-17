"""The template contracts are synthetic. No operational CSVs are needed for the tests."""

import json

import pytest

from app.integrations import title_generation as gen
from app.integrations import titles as rules


def segment(slot, text="", **extra):
    return {
        "slot": slot,
        "asset_version_id": f"clip-{slot}",
        "source": f"分镜 {slot}",
        "text": text,
        **extra,
    }


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Grab a deal for moms", "促销行动"),
        ("Not just my favorite cup", "反差否定"),
        ("I\u2019ve been looking for this", "自述故事"),
        ("If you work at a desk", "人群场景"),
        ("Amazing detail", "体验赞叹"),
        ("The reading corner", "直述描述"),
        ("如果你在通勤", "人群场景"),
        ("好喜欢这个细节", "体验赞叹"),
        ("我在书桌旁", "自述故事"),
        ("别只看外形", "反差否定"),
        ("点开试试", "促销行动"),
        ("书桌一角", "直述描述"),
    ],
)
def test_priority_and_fallback(title, expected):
    assert gen.classify(title) == expected
    assert len(set(gen.FAMILIES)) == 6


def test_slot_evidence_is_verbatim_and_never_project_only():
    claims = ["便携", "旋拧杯盖"]
    points = gen.extract_points(
        "cup",
        claims,
        [
            segment(1, "通勤族在地铁上", visual="手拿不锈钢水杯", claims=["便携", "未知"]),
            segment(2, "空间不够", subtitle="拧开盖子", category="SCN"),
        ],
    )
    assert {"卖点", "使用动作", "产品特点", "人群", "场景", "痛点"} <= {p["kind"] for p in points}
    assert all(
        p["text"] in p["quote"]
        and p["asset_version_id"] == f"clip-{p['slot']}"
        and p["source"].startswith(f"分镜 {p['slot']}")
        for p in points
    )
    assert not {"未知", "旋拧杯盖"} & {p["text"] for p in points}
    assert next(p for p in points if p["text"] == "拧开盖子")["category"] == "SCN"


def test_no_default_story_or_cross_product():
    assert not gen.extract_points(
        "lamp",
        ["轻巧"],
        [
            segment(1, "", visual="近景"),
            segment(2, "not portable"),
            segment(3, "Restocked today"),
            segment(4, "Desk cup"),
        ],
        conflicting_terms=["cup"],
    )
    assert not gen.generate_pool("lamp", [], [], [], [])
    assert gen.product_issues("lamp", "Cup lid", [], ["cup"])
    assert gen.product_issues("lamp", "书桌", ["#travelmug"], ["travelmug"])
    assert gen.product_issues("cup", "折叠台灯", ["#coffee"], ["台灯"])
    assert not gen.product_issues("cup", "拧紧杯盖", ["#cup"], ["台灯"])
    points = gen.extract_points("journal", [], [segment(1, "Students at the desk")])
    pool = gen.generate_pool("journal", points, [], [], [])
    assert any("journal" in item["title"] for item in pool)
    assert all("lamp" not in item["title"] for item in pool)


def test_all_seventeen_template_shapes_and_guarded_adaptations():
    # Same placeholder shapes as the partner, invented text and IDs. These include
    # unsafe literal claims to ensure that adaptation happens before any draft is saved.
    templates = {
        "人群场景": [
            "A must for {pain} and {product}",
            "Moms doing {situation} love {product}",
            "You've got {audience} near {scene}",
        ],
        "反差否定": [
            "Typical {product} with {benefit}",
            "A second thought for {benefit}",
            "{product} or {alternative} as part of the room",
        ],
        "体验赞叹": ["Best {product} with {benefit}", "Hurry for {adjective}", "Forever {product}"],
        "自述故事": [
            "My {n} orders from this company for {product}",
            "I can't forget {product} and {benefit}",
            "I finally got {product} for {benefit}",
        ],
        "促销行动": ["Super deals for {product}", "Restocked because of {benefit}", "Hurry today"],
        "直述描述": [
            "Model {product} with {material} in {thickness} for {benefit}",
            "Our {product} made for {audience} at {scene}",
        ],
    }
    patterns = [
        {
            "template": template,
            "pattern_id": f"{kind}-{index}",
            "batch_id": "v0",
            "hook_family": kind,
        }
        for kind, rows in templates.items()
        for index, template in enumerate(rows)
    ]
    fields = {
        "pain": "limited space",
        "product": "lamp",
        "situation": "reading",
        "scene": "desk",
        "audience": "students",
        "alternative": "ceiling light",
        "benefit": "foldable",
        "adjective": "light",
        "n": "2",
        "material": "wood",
        "thickness": "sample",
    }
    assert len(patterns) == 17
    assert all(gen.render_template(p["template"], fields) for p in patterns)
    pts = gen.extract_points(
        "lamp",
        ["portable"],
        [
            segment(1, "Students at the desk"),
            segment(2, "limited space"),
            segment(3, "portable"),
            segment(4, "Press the switch"),
            segment(5, "matte lamp"),
        ],
    )
    pool = gen.generate_pool("lamp", pts, patterns, [], [])
    produced = {item["template_id"] for item in pool if item["template_version"] == "v0"}
    assert {p["pattern_id"] for p in patterns} == produced
    for item in pool:
        assert not rules.blockers(item["title"], item["hashtags"], [])
        assert not any(term in item["title"].lower() for term in ["restocked", "hurry", "deals"])
        assert item["point"] in pts and "{" not in item["title"]
        assert item["hook_family"] in gen.FAMILIES
    json.dumps(pool, allow_nan=False)


@pytest.mark.parametrize(
    "template",
    [
        "{product.__class__}",
        "{product[0]}",
        "{product!r}",
        "{product:1000}",
        "{0}",
        "{unknown}",
        "{{product}}",
        "{benefit}",
        "{scene",
        "a" * 161,
    ],
)
def test_unknown_fields_and_format_syntax_are_inert(template):
    assert gen.render_template(template, {"product": "lamp"}) is None


def test_custom_template_needs_slot_evidence_and_tracks_version():
    template = "{scene}里的{product}"
    pattern = {
        "template": template,
        "pattern_id": "demo",
        "batch_id": "upload-A",
        "hook_family": "直述描述型",
    }
    points = gen.extract_points("lamp", [], [segment(1, "在图书馆看书")])
    pool = gen.generate_pool("台灯", points, [pattern], [], [])
    assert pool[0]["title"] == "图书馆里的台灯"
    assert pool[0]["template_id"] == "demo" and pool[0]["template_version"] == "upload-A"
    assert pool[0]["point"]["quote"] == "在图书馆看书"
    assert not gen.generate_pool("lamp", points, [pattern], [], ["图书馆"])


def test_tag_rotation_never_invents_unrelated_audiences_brands_or_platforms():
    tags = [
        {"tag": word, "category_code": cat}
        for word, cat in [
            ("#lamp", "COMMON"),
            ("#LAMP", "COMMON"),
            ("#desk", "SCN"),
            ("#reading", "SCN"),
            ("#students", "AUDIENCE"),
            ("#otherBrand", "BRAND"),
            ("#cup", "COMMON"),
            ("#ad", "DISCLOSURE"),
            ("#fyp", "PLATFORM"),
            ("#夜读", "SCN"),
        ]
    ]
    tags.extend({"tag": f"#unused{n}", "category_code": "COMMON"} for n in range(50))
    pts = gen.extract_points("lamp", [], [segment(1, "学生在书桌前看书", category="SCN")])
    first = gen.generate_pool("lamp", pts, [], tags, [])
    second = gen.generate_pool("lamp", pts, [], tags, [], rotation=1)
    assert len(tags) == 60
    assert first[0]["title"] != second[0]["title"]
    assert len({tuple(i["hashtags"]) for i in first}) > 1
    for item in first + second:
        lowered = {t.lower() for t in item["hashtags"]}
        assert len(item["hashtags"]) == len(lowered) and 3 <= len(lowered) <= 8
        assert {"#desk", "#lamp", "#reading"} <= lowered
        assert not lowered & {"#cup", "#otherbrand", "#ad", "#fyp", "#夜读"}
        assert not any("unused" in tag for tag in lowered)
    assert gen.tag_category("#sponsored", "SCN") == "DISCLOSURE"
    assert gen.tag_category("#fyp") == "PLATFORM"
    assert gen.tag_category("#desk") == "SCN"
    assert gen.tag_category("#parents") == "BBY"
    assert gen.tag_category("#HouseLabel", "BRAND") == "BRAND"


@pytest.mark.parametrize(
    "title",
    [
        "Only 2 left",
        "back in stock",
        "限量新品",
        "仅需9元",
        "Buy now $9",
        "Fits all",
        "20 cm",
        "两档可调",
        "24 hours",
        "临床证明保护视力",
        "Prevents eye strain",
        "永久防漏",
        "Guaranteed",
        "#look",
        "改善睡眠",
        "缓解疲劳",
        "无毒",
        "绝对安全",
    ],
)
def test_facts_gate_both_manual_and_automatic_paths(title):
    assert rules.blockers(title, ["#one", "#two", "#three"], [])
    assert not gen.generate_pool(
        "lamp", gen.extract_points("lamp", [], [segment(1, title)]), [], [], []
    )


@pytest.mark.parametrize(
    "text",
    [
        "不支持调光",
        "不具备调光功能",
        "不便携",
        "不折叠",
        "不提供调光",
        "doesn\u2019t fold",
        "isn't portable",
    ],
)
def test_negated_features_are_not_positive_evidence(text):
    assert not gen.extract_points("lamp", ["调光", "便携", "portable"], [segment(1, text)])
