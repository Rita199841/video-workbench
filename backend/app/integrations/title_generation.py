"""Offline, extractive copywriting for reviewed A/B edits. No media or network access."""

# ruff: noqa: RUF001 - localized punctuation in Chinese copy and bilingual tokenization

import re
from itertools import zip_longest

from .titles import blockers, fact_issues, normalize

FAMILIES = ("人群场景", "反差否定", "体验赞叹", "自述故事", "促销行动", "直述描述")

# The order of the five v0.4 tests matters. Description is the fallback.
_CLASSIFICATION = (
    (
        "促销行动",
        r"\b(?:sale|deals?|hurry|grab|restock\w*|link (?:is )?(?:in|below)|on sale|% off|\$\d+)\b|"
        r"下单|入手|补货|抢购|链接|优惠|折扣|快看|点开",
    ),
    (
        "反差否定",
        r"\b(?:not your typical|not (?:just|your)|don'?t|never|instead of|better than|isn'?t|"
        r"no more)\b|别只|不止|不只|没想到|并非|竟然|原来|以为|别急|不用|别再",
    ),
    (
        "自述故事",
        r"\b(?:i'?ve|i can'?t|i have|i was|i wanted|my |we |our |when i|finally|this was|"
        r"gotten this)\b|我[的们把在曾用]|终于|第一次|从前|故事|这一次|那天",
    ),
    (
        "人群场景",
        r"\b(?:if you|if u|moms?|anyone|you need|must[ -]?have|hardwood floors|tummytime|"
        r"kiddos|kids|baby|toddler|playroom|nursery)\b|"
        r"如果你|上班族|打工人|通勤|宝妈|妈妈|租房|学生|带娃|有娃|适合谁|你也|读书人",
    ),
    (
        "体验赞叹",
        r"\b(?:best|fav|favorite|love|obsessed|amazing|amazimg|crazy|beautiful|pretty|cute|"
        r"perfect|squishy|soft|yes|wow|so [a-z]+)\b|"
        r"真香|太.{1,6}了|好用|喜欢|绝了|惊喜|爱了|哇|好妙",
    ),
)


def classify(title: str) -> str:
    text = normalize(title).replace("’", "'").replace("‘", "'")
    return next((kind for kind, regex in _CLASSIFICATION if re.search(regex, text)), "直述描述")


def product_issues(
    product: str, title: str, hashtags: list[str], conflicting_terms: list[str] | None = None
) -> list[str]:
    """Apply literal terms supplied by this project, never executable expressions."""
    text = normalize(" ".join([title, *hashtags]))
    for term in conflicting_terms or ():
        key = normalize(term)
        if not key or key == normalize(product):
            continue
        if key.isascii() and key.isalnum():
            match = re.search(r"(?<![a-z0-9])" + re.escape(key) + r"(?![a-z0-9])", text)
        else:
            match = key in text
        if match:
            return [f"文案或标签提到其他商品（{term}）。请核对项目并改写。"]
    return []


_ZH = re.compile(r"[\u3400-\u9fff]")
# Extraction keeps verbatim phrases. "Clean" never becomes "easy to clean" and a
# glimpse of a desk provides setting, not evidence that a product fits every desk.
_PHRASES = {
    "人群": r"上班族|学生党?|通勤族|打工人|读书人|家长|新手妈妈|妈妈|爸爸|儿童|孩子|"
    r"\b(?:students?|commuters?|parents?|readers?|moms?|dads?|babies|toddlers?|kids)\b",
    "场景": r"书桌|桌面|办公桌|床头|图书馆|办公室|教室|宿舍|客厅|厨房|书房|卧室|露营|旅行|"
    r"帐篷门口|帐篷|阅读|看书|学习|夜读|通勤(?!族)|地铁|咖啡馆|背包|健身房|户外|"
    r"\b(?:desk|reading|study|camping|commuting|office|dorm|library|travel|"
    r"nightstand|bedside|bedroom|kitchen|gym|backpack|classroom|living room)\b",
    "痛点": r"桌面太挤|空间不够|光线不足|太暗|麻烦|携带不便|没地方放|不好收纳|"
    r"\b(?:cluttered desk|limited space|mess(?:es)?|dim light|too dark|hard to carry|"
    r"hard to clean|little space|spills?)\b",
    "产品特点": r"圆形旋钮|可折叠|折叠|双层|"
    r"便携|调光|磨砂|圆形|木质|不锈钢|陶瓷|"
    r"\b(?:folding arm|foldable|portable|adjustable|stainless steel|ceramic|matte|"
    r"wooden|lightweight|double wall|screw lid)\b",
}
_NEGATED = re.compile(
    r"\b(?:not|no|never|cannot|without|\w+n['’]t)\b|不含|不可|不是|不能|没有|未配|"
    r"非便携|无法|并非|不适合|不支持|不具备|不便携|不折叠|无此功能|不提供",
    re.I,
)
_EMPTY = re.compile(
    r"^(?:无|空白|无内容|空镜|未知|待定|占位|示例|暂无|测试|开场|片尾|商品|产品|画面|展示|"
    r"近景|全景|特写|镜头|素材|背景|纯色|标题|无字幕|无口播|你好|"
    r"intro|outro|placeholder|test|none|null|n/a|unknown|look here|hello|right here|cta|tbd)$",
    re.I,
)
_ACTION = re.compile(
    r"按下|打开|开关|调节|装进|放进|放入|摆放|带走|放下|拧|倒入|合上|收起|"
    r"轻触按键|取出|调整|摆在|调亮|调暗|切换|拧开|装水|冲洗|收纳|翻书|整理|"
    r"\b(?:switch|turn|press|carry|pick|place|tap|pour|pack|fold|open|close|clean)\b",
    re.I,
)


def _phrases(text: str, claims: list[str], field: str):
    if field == "audience":
        if not _EMPTY.fullmatch(text) and normalize(text) not in {
            "一般人群",
            "目标人群",
            "大众",
            "所有人",
            "general",
        }:
            yield "人群", text
        return
    if field == "claims":
        yield "卖点", text
        return
    found = False
    for claim in claims:
        if claim and normalize(claim) in normalize(text):
            found = True
            yield "卖点", claim
    for kind, pattern in _PHRASES.items():
        for match in re.finditer(pattern, text, re.I):
            found = True
            yield kind, match.group()
    if _ACTION.search(text) and not re.search(r"水笔|拉链|整理文件", text):
        yield "使用动作", text
    elif (
        not found
        and not _ACTION.search(text)
        and field != "visual"
        and (len(text) >= 4 or _ZH.search(text))
    ):
        yield "片段原话", text


def matched_claims(claims: list[str], *evidence: str) -> list[str]:
    """Do not turn a negation or an unrelated project claim into evidence for a clip."""
    phrases = [
        normalize(part)
        for line in evidence
        for part in re.split(r"[。！？!?，,；;\n]|(?<!\d)\.", line)
        if not _NEGATED.search(part) and not fact_issues(part, [])
    ]
    return [claim for claim in claims if claim and any(normalize(claim) in p for p in phrases)]


def extract_points(
    product: str,
    claims: list[str],
    segments: list[dict],
    conflicting_terms: list[str] | None = None,
) -> list[dict]:
    """Tie a point to its actual slot. Unmentioned project claims are never filler."""
    fields = {
        "claims": "锁定稿引用的项目卖点",
        "text": "口播",
        "subtitle": "字幕",
        "visual": "画面描述",
        "audience": "目标人群",
    }
    groups = []
    for segment in segments:
        points = []
        for field, label in fields.items():
            if field == "claims" and segment.get("claim_source"):
                label = segment["claim_source"]
            value = segment.get(field)
            if not value:
                continue
            lines = value if isinstance(value, list) else [value]
            for line in lines:
                if field == "claims" and line not in claims:
                    continue
                for clause in re.split(r"[。！？!?，,；;\n]|(?<!\d)\.", line):
                    quote = clause.strip()
                    if (
                        not quote
                        or _NEGATED.search(quote)
                        or _EMPTY.fullmatch(quote)
                        or product_issues(product, quote, [], conflicting_terms)
                        or fact_issues(quote, [])
                    ):
                        continue
                    for kind, text in _phrases(quote, claims, field):
                        text = " ".join(text.split())
                        key = normalize(text)
                        if (
                            len(text) < 2
                            or len(text) > 52
                            or key == normalize(product)
                            or _EMPTY.fullmatch(key)
                            or not re.search(r"[a-z\u3400-\u9fff]", key)
                            or re.search(r"[@#{}]|https?://", key)
                        ):
                            continue
                        points.append(
                            {
                                "kind": kind,
                                "text": text,
                                "source": f"{segment['source']} · {label}",
                                "slot": segment["slot"],
                                "quote": quote,
                                "asset_version_id": segment["asset_version_id"],
                                "category": segment.get("category", ""),
                            }
                        )
        groups.append(points)
    # Round-robin so a verbose opening cannot eclipse the rest of the edit.
    unique = {}
    for group in zip_longest(*groups):
        for point in group:
            if point:
                unique.setdefault(normalize(point["text"]), point)
        if len(unique) >= 36:
            break
    return list(unique.values())[:36]


# Respect category codes supplied by the project. Brand associations must be imported.
def tag_category(tag: str, code: str = "") -> str:
    word = normalize(tag).removeprefix("#")
    if word in {"ad", "sponsored", "tiktokshopad", "广告"}:
        return "DISCLOSURE"
    if code.strip():
        return code.strip().upper()
    if re.fullmatch(
        r"tiktokshop(?:blackfriday|creatorpicks|finds|cybermonday)?|fyp|dealsforyoudays|"
        r"tiktokmademebuyit|foryou|blackfriday",
        word,
    ):
        return "PLATFORM"
    if re.search(r"floor|playroom|nursery|playarea|softplay|tummytime|rug|mat|memoryfoam", word):
        return "SCN"
    if re.search(r"baby|toddler|mom|kids|parent|newborn|infant", word):
        return "BBY"
    if re.search(_PHRASES["场景"], word):
        return "SCN"
    if re.search(_PHRASES["人群"], word):
        return "AUDIENCE"
    return "COMMON"


_TAG_LINKS = (
    ("reading", "读书", "看书", "阅读"),
    ("desk", "书桌", "桌面", "办公桌"),
    ("office", "办公室", "办公"),
    ("camping", "露营"),
    ("portable", "便携", "随身带走"),
    ("student", "students", "学生"),
    ("backpack", "背包"),
    ("foldable", "折叠"),
    ("switch", "开关"),
)


def _tokens(text: str) -> set[str]:
    words = set(re.findall("[a-z]{3,}|[\u3400-\u9fff]+", normalize(text)))
    aliases = set()
    for group in _TAG_LINKS:
        for term in group:
            if term in words or (_ZH.search(term) and term in text):
                aliases.update([term, group[0]])
                if term == group[0]:
                    aliases.add(group[1])
    words |= aliases
    return words


def _rotate(items: list, start: int) -> list:
    n = start % len(items) if items else 0
    return items[n:] + items[:n]


def _tags(
    product: str,
    point: dict,
    tags: list[dict],
    context: set[str],
    rotation: int,
    forbidden: list[str],
    conflicting_terms: list[str] | None = None,
) -> list[str]:
    zh = _ZH.search(point["text"])
    active = _tokens(point["text"])
    own = _tokens(product)
    ordered = []
    relevant = own | active | context
    for row in tags:
        tag = row["tag"]
        key = normalize(tag).removeprefix("#")
        cat = tag_category(tag, row.get("category_code", ""))
        if cat in {"PLATFORM", "DISCLOSURE"}:
            continue
        if key not in relevant:
            continue
        priority = 0 if key in active else 1 if key in own else 2
        ordered.append((priority, cat != point.get("category"), tag))

    # Rotate within relevance tiers; never attach high-frequency but unrelated tags.
    ordered = _rotate(ordered, rotation)
    ordered.sort(key=lambda item: item[:2])
    name = product
    related = sorted(
        t
        for t in active
        if bool(_ZH.search(t)) == bool(zh)
        and 2 <= len(t) <= 12
        and (t in _TOKENS_FOR_TAGS or point["kind"] in {"场景", "人群", "产品特点", "卖点"})
    )
    extras = (
        ["细节展示", "产品观察", "看细节", "产品展示"]
        if zh
        else ["productdetails", "closerlook", "productvideo", "productspotlight"]
    )
    surrounding = sorted(
        w
        for w in context - active - own
        if w in _TOKENS_FOR_TAGS and bool(_ZH.search(w)) == bool(zh)
    )
    words = [
        re.sub(r"\W", "", name),
        *related,
        *_rotate(surrounding, rotation)[:2],
        *_rotate(extras, rotation),
    ]
    options = [*(item[2] for item in ordered), *("#" + w for w in words)]
    chosen = {}
    for tag in options:
        if (
            re.fullmatch(r"#\w{1,127}", tag)
            and not fact_issues(tag, forbidden)
            and not product_issues(product, "", [tag], conflicting_terms)
        ):
            chosen.setdefault(normalize(tag), tag)
        if len(chosen) == 5:
            break
    return list(chosen.values())


_TOKENS_FOR_TAGS = {term for group in _TAG_LINKS for term in group}
_SLOTS = {
    "product",
    "benefit",
    "scene",
    "pain",
    "audience",
    "situation",
    "alternative",
    "adjective",
    "n",
    "material",
    "thickness",
    "feature",
    "action",
    "point",
    "setting",
    "selling_point",
    "scenario",
}
_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


def _slots(template: str) -> set[str] | None:
    # No str.format, expressions, attribute traversal, conversions, or format specs.
    fields = set(_PLACEHOLDER.findall(template))
    if fields - _SLOTS or re.search(r"[{}]", _PLACEHOLDER.sub("", template)):
        return None
    return fields


def render_template(template: str, values: dict[str, str]) -> str | None:
    slots = _slots(template)
    if slots is None or any(not values.get(name, "").strip() for name in slots):
        return None
    rendered = _PLACEHOLDER.sub(lambda match: values[match[1]], template)
    text = " ".join(rendered.split())
    if not text or len(text) > 160 or re.search(r"[{}]", text):
        return None
    return text


# A v0.4 pattern can encode a testimonial, a stock announcement or a particular
# audience in its literals. Keep its rhetorical purpose, never those assumptions.
# The key describes the source pattern, not its row number or any particular SKU.
_ADAPTATIONS = {
    ("人群场景", "pain product"): (
        "{pain}？看看这款{product}的使用片段",
        "Dealing with {pain}? Take a look at the {product}",
    ),
    ("人群场景", "product situation"): (
        "{point}，你也会这样用{product}吗？",
        "If this sounds familiar, watch the {product} in action — “{point}”",
    ),
    ("人群场景", "audience scene"): (
        "{audience}的{scene}，{product}怎么选？",
        "For {audience} — a closer look at the {product} and {scene}",
    ),
    ("反差否定", "benefit product"): (
        "挑{product}别只看外形，{point}也值得留意",
        "Look beyond the shape of the {product} — {point}",
    ),
    ("反差否定", "benefit"): (
        "别急着划走，{product}这段讲的是「{point}」",
        "Don’t skip this part of the {product} video — {point}",
    ),
    ("反差否定", "alternative product"): (
        "别只看{product}的外观，注意「{point}」",
        "Not just a product shot — notice “{point}” in this {product} clip",
    ),
    ("体验赞叹", "benefit product"): (
        "{point}会让这款{product}更吸引你吗？",
        "What caught your eye about the {product}? Look at {point}",
    ),
    ("体验赞叹", "adjective"): (
        "这款{product}的{point}设计会带来惊喜吗？",
        "A favorite detail? Take a look at the {product} — {point}",
    ),
    ("体验赞叹", "product"): (
        "{point}会是你喜欢这款{product}的理由吗？",
        "Your favorite part of the {product} video — “{point}”?",
    ),
    ("自述故事", "n product"): (
        "这段{product}小故事，从「{point}」说起",
        "A short {product} story that starts with “{point}”",
    ),
    ("自述故事", "benefit product"): (
        "这一次，跟着镜头看{product}怎么呈现「{point}」",
        "This {product} story in one line — “{point}”",
    ),
    ("促销行动", "product"): (
        "选{product}前，先看看{point}这个细节",
        "Before choosing a {product}, take a look at “{point}”",
    ),
    ("促销行动", "benefit"): (
        "点开看看，这款{product}如何体现{point}？",
        "Check out this part of the {product} clip — {point}",
    ),
    ("促销行动", ""): (
        "快看！挑{product}还得留意{point}",
        "Take a look at the {product} in this clip — {point}",
    ),
    ("直述描述", "benefit material product thickness"): (
        "{product}细节实录：{point}",
        "{product} details in focus — {point}",
    ),
    ("直述描述", "audience product scene"): (
        "{audience}与{product}，镜头里的{scene}",
        "{product} in context — {audience} and {scene}",
    ),
}


# One family can have several templates with the same slots, but different hooks.
def _adapt(pattern: dict, slots: set[str], zh: bool) -> str | None:
    template = pattern["template"]
    if not re.search(
        r"\b(?:must|moms|you need|you've got|typical|second thought|part of the room|best|"
        r"hurry|forever|from this company|i can't|i finally|deals|restocked|made for)\b|"
        r"\{thickness\}",
        normalize(template),
    ):
        return None
    if "i finally" in normalize(template):
        return (
            "镜头里的{product}故事，关键词是「{point}」"
            if zh
            else "One {product}, one moment — “{point}”"
        )
    key = (pattern["hook_family"].removesuffix("型"), " ".join(sorted(slots)))
    pair = _ADAPTATIONS.get(key)
    return pair[0 if zh else 1] if pair else None


# The five fixed v0.4 angles and a description, with type-safe wording.
# A location must not be rendered as a feature or a shopper's personal story.
_FEATURE = (
    (
        "体验赞叹",
        "选{product}时，你也在意{point}吗？",
        "What makes a {product} stand out? Is it “{point}”?",
    ),
    ("直述描述", "{product}细节放大看 · {point}", "{product} details up close — {point}"),
    (
        "反差否定",
        "{point}值得考虑吗？挑{product}别只看外形",
        "Beyond looks — a closer look at {point} in a {product}",
    ),
    (
        "促销行动",
        "想选{product}？先看{point}这点",
        "Considering a {product}? Look into {point}",
    ),
    (
        "人群场景",
        "如果你也看重{point}，会怎么挑{product}？",
        "Is {point} on your {product} checklist?",
    ),
    (
        "自述故事",
        "聊聊{product}，这次从{point}说起",
        "The {product} story behind the word “{point}”",
    ),
)
_PHRASE = (
    ("自述故事", "「{point}」一段关于{product}的小故事", "“{point}” — the story of a {product}"),
    ("直述描述", "{point} · {product}篇", "{point} — a closer look at the {product}"),
    (
        "促销行动",
        "「{point}」说到{product}，你会怎么选？",
        "“{point}” — what would you do with this {product}?",
    ),
)
_SPECIFIC = {
    "人群": (
        (
            "人群场景",
            "{point}挑{product}，首先看什么？",
            "What do {point} look for in a {product}?",
        ),
        (
            "促销行动",
            "给{point}选{product}？从这里看起",
            "Choosing a {product} for {point}? Start here",
        ),
        ("直述描述", "从{point}的视角看{product}", "A {product} through the eyes of {point}"),
        (
            "反差否定",
            "{point}选{product}，别只看外形",
            "More than looks — picking a {product} for {point}",
        ),
        ("体验赞叹", "{point}会喜欢这款{product}吗？", "Would {point} love this {product}?"),
    ),
    "场景": (
        ("人群场景", "{setting}，你会怎么用{product}？", "Choosing a {product} for {setting}?"),
        (
            "自述故事",
            "{setting}，一段关于{product}的小故事",
            "A {product} story inspired by {setting}",
        ),
        (
            "直述描述",
            "{setting}的{product}，细节近看",
            "A closer look at the {product} for {setting}",
        ),
        (
            "促销行动",
            "{setting}要用{product}？先看这里",
            "Need a {product} for {setting}? Take a look",
        ),
        (
            "体验赞叹",
            "{setting}有了这款{product}，你会喜欢吗？",
            "Would you love this {product} for {setting}?",
        ),
        (
            "反差否定",
            "别只看外形，想想{setting}怎么用{product}",
            "Beyond looks — would you choose this {product} for {setting}?",
        ),
    ),
    "痛点": (
        (
            "反差否定",
            "{point}？别急，先看看这款{product}",
            "{point}? Take a closer look at this {product}",
        ),
        (
            "人群场景",
            "{point}，你会怎么选{product}？",
            "Dealing with {point}? What matters in a {product}?",
        ),
        (
            "促销行动",
            "{point}？挑{product}前先问问自己",
            "{point}? A question before you choose a {product}",
        ),
    ),
    "使用动作": (
        ("促销行动", "{point}，看看接下来会怎样", "{point} — watch what happens next"),
        (
            "自述故事",
            "{point}，关于{product}的故事从这里开始",
            "{point} — how this {product} story begins",
        ),
        ("直述描述", "{point} · {product}使用实录", "{product} in action — {point}"),
        ("反差否定", "{point}，别错过{product}的这个细节", "Don’t blink — {point}"),
        ("人群场景", "{point}，你也会这么做吗？", "{point} — is that how you’d do it?"),
    ),
    "产品特点": _FEATURE,
    "卖点": _FEATURE,
}


def _values(product: str, point: dict) -> dict[str, str]:
    text = point["text"]
    zh = bool(_ZH.search(text))
    result = {"product": product, "point": text}
    if point["kind"] == "场景":
        if zh:
            settings = {
                "书桌": "书桌前",
                "桌面": "桌面上",
                "办公桌": "办公桌前",
                "床头": "床头",
                "背包": "背包里",
                "地铁": "地铁上",
                "户外": "户外",
                "帐篷门口": "帐篷门口",
            }
            result["setting"] = settings.get(
                text,
                text + "时"
                if text in {"露营", "旅行", "阅读", "看书", "学习", "夜读", "通勤"}
                else text + "里",
            )
        else:
            result["setting"] = (
                text if text in {"reading", "camping", "commuting", "travel"} else "the " + text
            )
    # Only join slots from the same evidence fragment. A different clip or voice
    # cannot supply a missing audience, specification or scene.
    terms = [(point["kind"], text), *_phrases(point["quote"], [], "text")]
    for kind, phrase in terms:
        aliases = {
            "人群": ("audience",),
            "场景": ("scene", "scenario"),
            "痛点": ("pain",),
            "使用动作": ("action", "situation"),
            "产品特点": ("feature", "benefit", "selling_point"),
            "卖点": ("selling_point", "feature", "benefit"),
        }
        if bool(_ZH.search(phrase)) == zh:
            for key in aliases.get(kind, ()):
                result.setdefault(key, phrase)
    if (
        not zh
        and point["kind"] == "人群"
        and text in {"student", "parent", "mom", "dad", "reader", "commuter"}
    ):
        result["point"] = text + "s"
    return result


def _imported(pattern: dict, values: dict, zh: bool):
    template = pattern["template"]
    slots = _slots(template)
    if slots is None:
        return None
    adapted = _adapt(pattern, slots, zh)
    if adapted:
        # Content type matters: a shopper's pain is not a property of the product.
        if "audience" in slots and "scene" in slots:
            if values["point"] not in (values.get("audience"), values.get("scene")):
                return None
        elif "pain" in slots:
            if values["point"] != values.get("pain"):
                return None
        elif "situation" in slots:
            if values["point"] != values.get("situation"):
                return None
        elif values["point"] != values.get("feature"):
            return None
        template = adapted
    else:
        literal = _PLACEHOLDER.sub("", template)
        if not slots or (zh and re.search("[a-zA-Z]", literal)) or (not zh and _ZH.search(literal)):
            return None
    title = render_template(template, values)
    # Templates with no usable evidence field never get an invented number or
    # benefit. Keep the originating ID only when it actually contributed.
    if not title or values["point"] not in title:
        return None
    return {
        "title": title,
        "hook_family": pattern["hook_family"].removesuffix("型"),
        "template": template,
        "template_id": pattern["pattern_id"],
        "template_version": str(pattern["batch_id"]),
        "reason": "导入句式安全改写" if adapted else "导入句式填充",
    }


def _options(product: str, point: dict, patterns: list[dict], rotation: int):
    zh = bool(_ZH.search(point["text"]))
    values = _values(product, point)
    for pattern in _rotate(patterns, rotation):
        item = _imported(pattern, values, zh)
        if item:
            if item["hook_family"] not in FAMILIES:
                item["hook_family"] = classify(item["title"])
            yield item
    choices = _SPECIFIC.get(point["kind"], _PHRASE)
    variants = [(f"builtin-{point['kind']}-{i + 1}", row) for i, row in enumerate(choices)]
    if point["text"] in {"背包", "backpack"}:
        variants = [
            (
                "builtin-pack",
                (
                    "人群场景",
                    "出门时，背包里会给{product}留个位置吗？",
                    "Room in your backpack for a {product}?",
                ),
            ),
            (
                "builtin-bag",
                (
                    "自述故事",
                    "一只背包和一款{product}的故事",
                    "A backpack, a {product} and a story",
                ),
            ),
            (
                "builtin-unpack",
                (
                    "直述描述",
                    "背包里装{product}是什么样子？",
                    "A {product} in a backpack — how does that look?",
                ),
            ),
        ]
    for template_id, row in _rotate(variants, rotation):
        template = row[1 if zh else 2]
        if title := render_template(template, values):
            if title.count(values["product"]) > 1:
                continue
            yield {
                "title": title,
                "hook_family": row[0],
                "template": template,
                "template_id": template_id + ("-zh" if zh else "-en"),
                "template_version": "rules-v1",
                "reason": "按片段组织句式",
            }


def generate_pool(
    product: str,
    points: list[dict],
    patterns: list[dict],
    tags: list[dict],
    forbidden: list[str],
    rotation: int = 0,
    conflicting_terms: list[str] | None = None,
) -> list[dict]:
    """Interleave grounded angles before ranking; never manufacture a five-item quota."""
    points = [p for p in points if not fact_issues(p["quote"], forbidden)]
    # Keep one language per draft pool; do not turn English speech into a
    # Chinese paraphrase based solely on shot annotations, or vice versa.
    spoken = [p for p in points if p["source"].endswith(("口播", "字幕"))]
    if spoken:
        zh = bool(_ZH.search(spoken[0]["text"]))
        points = [p for p in points if bool(_ZH.search(p["text"])) == zh]
    context = set().union(*(_tokens(p["text"]) for p in points))
    groups = [_options(product, p, patterns, rotation) for p in points]
    pool = []
    seen = set()
    for layer, group in enumerate(zip_longest(*groups)):
        for i, item in enumerate(group):
            if not item:
                continue
            point = points[i]
            title = item["title"]
            key = normalize(title)
            if key in seen:
                continue
            hashtags = _tags(
                product, point, tags, context, rotation + layer + i, forbidden, conflicting_terms
            )
            if blockers(title, hashtags, forbidden) or product_issues(
                product, title, hashtags, conflicting_terms
            ):
                continue
            seen.add(key)
            item.update(
                point=point,
                hashtags=hashtags,
                reason=f"{item['reason']} · {point['kind']}「{point['text']}」",
            )
            pool.append(item)
            if len(pool) >= 120:
                return pool
    return pool
