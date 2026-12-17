"""Universal UGC image-text preflight review gate and DraftPilot 4-column CSV/ZIP bundler."""

from __future__ import annotations

import csv
import hashlib
import json
import zipfile
from pathlib import Path

from app.integrations.plugin_contracts import PackConfig
from app.integrations.titles import _safe_cell

from .schemas import DraftPilotBundleResult, ImageTextPackage, ImageTextReviewReport

_COMMERCIAL_RELATIONS = {"owned", "paid_partnership", "gifted", "affiliate", "branded"}
_VALID_IMAGE_HEADERS = (
    b"\x89PNG\r\n\x1a\n",  # PNG
    b"\xff\xd8\xff",  # JPEG
    b"RIFF",  # WebP container
)


def safe_csv_cell(value: str) -> str:
    """Prevent spreadsheet formula injection, matching video-workbench integrations/titles.py."""
    cleaned = value.replace("\r\n", "\n").replace("\r", "\n")
    return _safe_cell(cleaned)


def _hash_image_set(paths: list[Path]) -> str:
    digest = hashlib.sha256()
    for path in paths:
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\x00")
        with path.open("rb") as handle:
            while chunk := handle.read(65536):
                digest.update(chunk)
    return digest.hexdigest()


def _has_valid_image_magic(path: Path) -> bool:
    with path.open("rb") as source:
        head = source.read(12)
    if head.startswith(b"RIFF"):
        return head[8:12] == b"WEBP"
    return any(head.startswith(sig) for sig in _VALID_IMAGE_HEADERS[:2])


def review_image_text_package(
    package: ImageTextPackage,
    *,
    pack_config: PackConfig | None = None,
) -> ImageTextReviewReport:
    """Run universal disclosure, media integrity, and optional pack banned-word checks.

    Intentionally excludes hardcoded brand/SKU fact whitelists so any business domain works.
    """
    issues: list[str] = []
    warnings: list[str] = []
    paths = [Path(p).expanduser().resolve() for p in package.image_files]

    valid_paths: list[Path] = []
    for path in paths:
        if not path.is_file() or path.stat().st_size == 0:
            issues.append(f"图片文件缺失或为空:{path}")
        elif not _has_valid_image_magic(path):
            issues.append(f"图片格式无效(仅支持 PNG/JPEG/WebP):{path.name}")
        else:
            valid_paths.append(path)

    media_sha256 = (
        _hash_image_set(valid_paths) if len(valid_paths) == len(paths) and paths else None
    )

    if not package.hashtags:
        warnings.append("未配置 hashtags,建议补充 3-8 个与内容强相关的标签。")
    else:
        if not (3 <= len(package.hashtags) <= 8):
            warnings.append(f"当前共 {len(package.hashtags)} 个标签,推荐保持在 3-8 个。")
        lowered_tags = [t.lower().lstrip("#") for t in package.hashtags]
        if len(set(lowered_tags)) != len(lowered_tags):
            warnings.append("检测到重复标签。")

    if not package.rights_pass:
        issues.append("图片、肖像或参考素材授权未通过(rights_pass=false)。")
    if package.fake_social_proof:
        issues.append("严禁伪造买家评价、达人背书或虚构购买经历。")

    comm_required = package.commercial_relationship in _COMMERCIAL_RELATIONS
    if comm_required and not package.commercial_disclosure:
        issues.append("存在商业合作/自有商品推广关系,必须开启平台商业内容披露开关。")

    if package.ai_generated and not package.ai_disclosure:
        issues.append("包含 AI 生成写实画面或人物,必须开启平台 AIGC 披露标识。")

    if package.minor_visible and not package.minor_safety_confirmed:
        issues.append("画面出现未成年人但尚未完成安全场景人工确认。")

    searchable = " ".join([package.caption, package.alt_caption or "", *package.hashtags]).lower()
    banned_hits: list[str] = []
    if pack_config and pack_config.get("banned_words", []):
        for word in pack_config.get("banned_words", []):
            if word.lower() in searchable:
                banned_hits.append(word)
        if banned_hits:
            issues.append(f"文案命中项目自定义禁词:{', '.join(banned_hits)}")

    if package.fake_social_proof or not package.rights_pass:
        status = "REJECT"
    elif issues:
        status = "HOLD"
    else:
        status = "PASS"

    return ImageTextReviewReport(
        package_id=package.package_id,
        target_platform=package.target_platform,
        status=status,  # type: ignore[arg-type]
        image_count=len(valid_paths),
        media_sha256=media_sha256,
        commercial_disclosure_required=comm_required,
        ai_disclosure_required=package.ai_generated,
        banned_words_hit=banned_hits,
        issues=issues,
        warnings=warnings,
    )


def export_draftpilot_bundle(
    packages: list[ImageTextPackage],
    out_dir: Path,
    *,
    pack_config: PackConfig | None = None,
    require_pass: bool = True,
) -> DraftPilotBundleResult:
    """Package passed image-text posts into per-post ZIPs + DraftPilot 4-column CSV."""
    if not packages:
        raise ValueError("packages 不能为空。")

    if len({pkg.package_id.casefold() for pkg in packages}) != len(packages):
        raise ValueError("Duplicate package ID")
    out_dir = out_dir.expanduser().resolve()
    bundles_dir = out_dir / "bundles"
    bundles_dir.mkdir(parents=True, exist_ok=True)

    rows: list[list[str]] = []
    records: list[dict[str, object]] = []

    for pkg in packages:
        review = review_image_text_package(pkg, pack_config=pack_config)
        if require_pass and review.status != "PASS":
            raise ValueError(
                f"图文包 `{pkg.package_id}` 审核状态为 {review.status},禁止导出:"
                f"{'; '.join(review.issues)}"
            )

        zip_path = bundles_dir / f"{pkg.package_id}.zip"
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_STORED) as zf:
            for idx, raw_img in enumerate(pkg.image_files, start=1):
                src = Path(raw_img).expanduser().resolve()
                arcname = f"{idx:02d}_{src.name}"
                zf.write(src, arcname=arcname)

        tag_str = " ".join(t if t.startswith("#") else f"#{t}" for t in pkg.hashtags if t.strip())
        rows.append(
            [
                safe_csv_cell(str(zip_path)),
                safe_csv_cell(pkg.caption),
                safe_csv_cell(tag_str),
                safe_csv_cell(pkg.notes),
            ]
        )
        records.append(
            {
                "package_id": pkg.package_id,
                "zip_path": str(zip_path),
                "image_count": len(pkg.image_files),
                "media_sha256": review.media_sha256,
                "review_status": review.status,
            }
        )

    csv_path = out_dir / "DraftPilot.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["视频路径", "标题", "标签", "备注"])
        writer.writerows(rows)

    manifest_path = out_dir / "bundle_manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "csv_path": str(csv_path),
                "bundle_count": len(records),
                "bundles": records,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return DraftPilotBundleResult(
        csv_path=str(csv_path),
        manifest_path=str(manifest_path),
        bundle_count=len(records),
        bundles=records,
    )
