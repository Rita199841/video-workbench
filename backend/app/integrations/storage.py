import os
import stat
from pathlib import Path
from shutil import copyfileobj
from tempfile import NamedTemporaryFile
from typing import BinaryIO, Protocol


class StorageAdapter(Protocol):
    def put(self, key: str, source: BinaryIO) -> None: ...

    def open(self, key: str) -> BinaryIO: ...

    def delete(self, key: str) -> None: ...


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def _path(self, key: str) -> Path:
        if "\\" in key or "\x00" in key or any(
            part in {"", ".", ".."} for part in key.split("/")
        ):
            raise ValueError("Invalid storage key")

        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("Storage key resolves outside the storage directory")
        if path != self.root / key:
            raise ValueError("Storage keys cannot traverse symbolic links")
        return path

    def put(self, key: str, source: BinaryIO) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = None
        try:
            with NamedTemporaryFile(dir=path.parent, delete=False) as target:
                temp_path = Path(target.name)
                copyfileobj(source, target)
            temp_path.replace(path)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)

    def open(self, key: str) -> BinaryIO:
        # A replaced FIFO must not block an API worker. Never follow a swapped final link.
        fd = os.open(self._path(key), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise ValueError("Storage object must be a regular file")
            return os.fdopen(fd, "rb")
        except BaseException:
            os.close(fd)
            raise

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)
