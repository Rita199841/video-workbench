"""Fictional title rows only. The partner's production tables stay outside the workspace."""

import csv
import io
import json

import pytest

from app.integrations.titles import (
    blockers,
    export_csv,
    format_issues,
    match_titles,
    normalize,
    parse_csv,
)

HEADER = "edit_id,title_id,title,hook_family,hashtags,ref_title_id,note"
TAGS = ["#work", "#home", "#ideas"]


def test_preserve_sources_unscaled_numbers_empty_titles_and_known_zero():
    rows = parse_csv(
        "history",
        "\ufefftitle_id,title,source_video_id,product_id,hashtags,gmv,orders,ctr,views\r\n"
        'T1,"A lamp, a book",0007,L-1,#lamp #book,0,0,1.42,900\r\n'
        "T2,,0008,L-1,#desk,,,,\r\n",
    )
    json.dumps(rows, allow_nan=False)
    a, b = rows
    assert a["source_video_id"] == "0007" and a["title"] == "A lamp, a book"
    assert a["gmv"] == a["orders"] == 0 and a["ctr"] == 1.42 and a["views"] == 900
    assert b["hashtags"] == ["#desk"] and b["title"] == b["creator"] == ""
    assert b["gmv"] is b["orders"] is b["views"] is b["shares"] is None

    (pattern,) = parse_csv(
        "patterns", "pattern_id,hook_family,template,avg_gmv,count\nP,直述描述,My {product},0,8"
    )
    assert pattern["avg_gmv"] == 0 and pattern["count"] == 8
    (tag,) = parse_csv("tags", "tag,category_code\n#reading,SCN")
    assert tag == {"tag": "#reading", "category_code": "SCN", "note": ""}


@pytest.mark.parametrize(
    "content,detail",
    [
        ("title_id,title,title\nT,A,B", "表头"),
        ("title_id,title\nT,one\nT,two", "第 3 行"),
        ("title_id,title\n,missing", "第 2 行"),
        ("title_id,title\nT", "第 2 行"),
        ("title_id,title\nT,extra,column", "第 2 行"),
        ('title_id,title\nT,"truncated', "第 2 行"),
        ("title_id,title,gmv\nT,broken,NaN", "gmv"),
        ("title_id,title,views\nT,broken,1.5", "views"),
        ("title_id,title\nT,\0", "NUL"),
        ("title_id,title\nT," + "a" * 2001, "2000"),
        ("title_id,title\n" + "i" * 129 + ",Text", "128"),
        ("title_id,title,hashtags\nT,Text,#" + "h" * 128, "128"),
        ("灯" * 1_400_000, "4 MiB"),
    ],
)
def test_bad_rows_fail_with_actionable_errors(content, detail):
    with pytest.raises(ValueError, match=detail):
        parse_csv("history", content)


def test_enforce_batch_limits_and_candidate_identity():
    with pytest.raises(ValueError, match="500"):
        parse_csv("tags", "tag,category_code\n" + "".join(f"#a{i},X\n" for i in range(501)))
    with pytest.raises(ValueError, match="5000"):
        parse_csv("history", "title_id,title\n" + "".join(f"T{i},X\n" for i in range(5001)))
    with pytest.raises(ValueError, match="表头"):
        parse_csv("candidates", "edit_id,title_id,title\nE,C,Lamp")
    item = ',C,"Line one,\nline two",直述描述,#work #home #ideas,T,test\n'
    content = HEADER + "\nE1" + item + "E2" + item
    rows = parse_csv("candidates", content)
    assert len(rows) == 2 and rows[0]["hashtags"] == TAGS
    assert parse_csv("candidates", export_csv(rows)) == rows
    with pytest.raises(ValueError, match="重复"):
        parse_csv("candidates", content + "E1" + item)


def test_export_neutralizes_spreadsheet_formulas_in_every_column():
    candidate = {
        "edit_id": "=1",
        "title_id": "+3",
        "title": "\t-2",
        "hook_family": " @test",
        "hashtags": ["=7"],
        "ref_title_id": "\uff1d5",
        "note": "  +SUM(1,2)",
        "internal_id": "hidden",
    }
    rendered = export_csv([candidate])
    header, row = csv.reader(io.StringIO(rendered.removeprefix("\ufeff")))
    assert header == HEADER.split(",") and len(row) == 7
    assert all(cell.startswith("'") for cell in row)


def test_match_uses_best_single_segment_family_rotation_and_normalized_text():
    rows = parse_csv(
        "history",
        "title_id,title,hook_family,gmv,views,hashtags\n"
        "A,Garden tour,Story,5000,100000,\n"
        "B,Desk lamp,Desk,0,5,#work #home #ideas\n"
        "C,DESK  LAMP,Story,,10000,\n"
        "D,Lamp color,Desk,1,900,\n"
        "E,我的阅读角,Story,,1,\n"
        "F,Lamp placement,Desk,1,950,\n"
        "G,,Story,5000,10000,\n"
        "H,Garden party,Story,100,100,\n",
    )
    for row in rows:
        row["id"] = "ref-" + row["title_id"]
    sources = ["01 A lamp lights up", "02 Desk lamp", "03 享受阅读时光"]
    matches = match_titles(rows, sources)
    assert [r["reference_id"] for r in matches] == ["ref-B", "ref-E", "ref-F", "ref-D", "ref-A"]
    assert matches[0]["evidence"] == sources[1] and matches[0]["hashtags"] == TAGS
    assert "阅读" in matches[1]["reason"] and matches[1]["evidence"] == sources[2]
    assert matches[-1]["evidence"] == "" and "未命中" in matches[-1]["reason"]
    assert normalize("DESK\tlamP") == normalize("desk lamp")
    assert match_titles(rows, sources, 2) == matches[:2]
    assert match_titles(rows, [], 1)[0]["reference_id"] == "ref-A"
    assert not match_titles(rows, sources, 0)


@pytest.mark.parametrize(
    "text,claim",
    [
        ("Just re-stocked", "补货"),
        ("BACK IN STOCK", "库存"),
        ("今日到货", "库存"),
        ("刚补货", "补货"),
        ("Now $9.99", "价格"),
        ("SAVE 20% today", "优惠"),
        ("20% off", "优惠"),
        ("促销价 30 元", "价格"),
        ("绝-对 有效", "禁词"),
    ],
)
def test_unverified_claims_are_editable_but_block_selection(text, claim):
    assert not format_issues(text, TAGS)
    assert claim in " ".join(blockers(text, TAGS, ["绝对有效"]))


def test_tag_content_and_limits():
    assert blockers("Read at home", [*TAGS, "#backInStock", "#coupon"], []) == [
        "补货或库存缺少依据。请改写",
        "价格或优惠缺少依据。请改写",
    ]
    assert blockers("Desk lamp", TAGS, ["HOME"])
    assert not blockers("My ideal desk", TAGS, [])
    assert not blockers("x" * 160, [f"#t{n}" for n in range(8)], [])
    for title in (" ", "\u200b", "Already #tagged", "x" * 161):
        assert blockers(title, TAGS, [])
    for tags in (TAGS[:2], [*TAGS, "#HOME"], TAGS * 3, [*TAGS, "not-a-tag"]):
        assert blockers("Desk lamp", tags, [])


def test_spelled_discount_in_ai_or_manual_titles():
    assert "价格或优惠缺少依据。请改写" in blockers("全场五折", TAGS, [])
    assert "价格或优惠缺少依据。请改写" in blockers("限量八五折", TAGS, [])
    assert not blockers("三折叠台灯收纳展示", TAGS, [])


@pytest.mark.parametrize(
    "text",
    [
        "12 inch · 20 cm · 10\u00d720",
        "100% cotton",
        "BPA-free silicone",
        "Fits every desk",
        "适配所有型号 两档可调 24 hours",
        "Nonslip silicone and leakproof lid",
        "防滑底座与防漏杯盖",
        "不锈钢材质 12 inches",
    ],
)
def test_objective_features_only_block_when_forbidden(text):
    assert not blockers(text, TAGS, [])
    assert blockers(text, TAGS, [text]) == ["含项目禁词。请改写"]
