from typing import Annotated

from pydantic import BaseModel, Field, TypeAdapter

Product = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")]
Category = Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{0,15}$")]


class Classification(BaseModel):
    product_code: Product = "common"
    category_code: Category | None = None


def validate_catalog(pack):
    category = TypeAdapter(Category)
    for code in pack.get("product_catalog", {}):
        TypeAdapter(Product).validate_python(code)
    for code, info in pack.get("category_catalog", {}).items():
        category.validate_python(code)
        if (
            not info.get("category_cn", "").strip()
            or info.get("scope") not in ("common", "sku")
            or set(info) - {"category_cn", "scope", "notes"}
        ):
            raise ValueError("分类名称或适用范围无效。")
    for code, chain in pack.get("category_fallback_map", {}).items():
        category.validate_python(code)
        if len(chain) > 50 or len(set(chain)) != len(chain) or code in chain:
            raise ValueError("替代分类不得重复或指向自身。")
        for key in chain:
            category.validate_python(key)
