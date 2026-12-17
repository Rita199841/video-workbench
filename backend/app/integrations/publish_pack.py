"""Deterministic offline video handoff for the four-column DraftPilot v0.4 reader."""

import csv
import io
import json
import unicodedata
from hashlib import sha256
from typing import BinaryIO
from uuid import UUID
from zipfile import ZipFile, ZipInfo

from fastapi import HTTPException

from app.core.config import get_settings
from app.integrations import titles
from app.integrations.storage import StorageAdapter
from app.media_response import checked_copy

_HEADER = ("视频路径", "标题", "标签", "备注")
_IDS = ("attempt_id", "plan_id", "output_version_id", "candidate_id")


def caption(title: str, tags: list[str]) -> str:
    """Reject changes the reader or spreadsheet would make to the approved text."""
    if (
        not isinstance(title, str)
        or not isinstance(tags, list)
        or any(not isinstance(tag, str) for tag in tags)
    ):
        raise HTTPException(422, "请分别提供标题和标签列表。")
    if issues := titles.format_issues(title, tags):
        raise HTTPException(422, " ".join(issues))
    if (
        title != title.strip()
        or title.startswith("\u200d")
        or title.splitlines() != [title]
        or titles._safe_cell(title) != title
        or titles.unsafe_text(title)
        or any(unicodedata.category(c).startswith("C") and c != "\u200d" for c in title)
    ):
        raise HTTPException(422, "请使用单行标题并移除公式前缀、路径、链接或敏感信息。")
    # Workbench tags are distinct #word tokens, including after case folding.
    # The task reader joins them with one space and inserts one blank line.
    value = title + "\n\n" + " ".join(tags)
    if not unicodedata.is_normalized("NFC", value):
        raise HTTPException(422, "请将标题和标签统一为 NFC 文本后重新确认。")
    return value


def _identity(row: dict) -> dict:
    try:
        ids = {key: str(UUID(row[key])) for key in _IDS}
        version = row["version"]
    except (AttributeError, KeyError, TypeError, ValueError):
        raise HTTPException(422, "交接行缺少有效的计划和版本编号。") from None
    if type(version) is not int or version <= 0 or any(row[k] != v for k, v in ids.items()):
        raise HTTPException(422, "交接编号或版本不符合格式。")
    return {**ids, "version": version}


def pack(batch_id: UUID, rows: list[dict], store: StorageAdapter, output: BinaryIO) -> None:
    """Write one checked object at a time into a private, seekable ZIP64 archive."""
    if not isinstance(batch_id, UUID) or not 1 <= len(rows) <= 10:
        raise HTTPException(422, "请核对导出批次及成片数量。")
    for row in rows:
        size = row.get("video_size")
        if type(size) is not int or size < 1024:
            raise HTTPException(409, "成片缺失或文件过小。请核对交付文件。")
        if size > get_settings().output_bytes:
            raise HTTPException(413, "成片超过交付上限。")

    table = io.StringIO(newline="")
    writer = csv.writer(table)
    writer.writerow(_HEADER)
    records, seen = [], set()
    for index, row in enumerate(rows, 1):
        record = _identity(row)
        attempt = record["attempt_id"]
        if attempt in seen:
            raise HTTPException(422, "同一交接尝试不能重复打包。")
        seen.add(attempt)
        text = caption(row.get("title"), row.get("hashtags"))
        video_hash = row["video_sha256"]
        caption_hash = sha256(text.encode()).hexdigest()
        if caption_hash != row.get("caption_sha256"):
            raise HTTPException(409, f"第 {index} 行成片或文案摘要与确认版本不符。")
        path = f"videos/{attempt}.mp4"
        writer.writerow([path, row["title"], " ".join(row["hashtags"]), f"attempt_id={attempt}"])
        # Whitelist only stable identifiers and hashes. Never copy the business row.
        records.append(
            dict(
                record,
                row=index,
                video_path=path,
                video_sha256=video_hash,
                caption_sha256=caption_hash,
            )
        )

    manifest = {"schema": "publish-pack/v1", "batch_id": str(batch_id), "rows": records}
    with ZipFile(output, "w") as archive:
        # Explicit ZipInfo avoids machine timestamps and preserves replayed bytes.
        archive.writestr(ZipInfo("DraftPilot.csv"), table.getvalue().encode("utf-8-sig"))
        archive.writestr(ZipInfo("manifest.json"), json.dumps(manifest, sort_keys=True).encode())
        for record, row in zip(records, rows, strict=True):
            info = ZipInfo(record["video_path"])
            info.file_size = row["video_size"]  # zipfile selects ZIP64 before writing the header.
            with archive.open(info, "w") as target:
                try:
                    checked_copy(
                        store, row["storage_key"], row["video_size"], row["video_sha256"], target
                    )
                except (OSError, ValueError) as exc:
                    raise HTTPException(
                        409, f"第 {record['row']} 行视频无法读取或校验失败。"
                    ) from exc
