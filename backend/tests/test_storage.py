from io import BytesIO
from pathlib import Path

import pytest

from app.integrations.storage import LocalStorage


def test_round_trip(tmp_path: Path) -> None:
    store = LocalStorage(tmp_path / "storage")
    store.put("examples/demo.txt", BytesIO(b"sample"))

    with store.open("examples/demo.txt") as document:
        assert document.read() == b"sample"


@pytest.mark.parametrize(
    "key", ["../outside", "/outside", "folder//file", "folder/../file", r"a\b"]
)
def test_rejects_invalid_keys(tmp_path: Path, key: str) -> None:
    with pytest.raises(ValueError, match="Invalid storage key"):
        LocalStorage(tmp_path).put(key, BytesIO(b"sample"))


def test_rejects_symlink_outside_root(tmp_path: Path) -> None:
    root = tmp_path / "data"
    root.mkdir()
    (root / "outside").symlink_to(tmp_path, target_is_directory=True)

    with pytest.raises(ValueError, match="outside the storage directory"):
        LocalStorage(root).put("outside/secret", BytesIO(b"sample"))
