import io
import os
import posixpath
from typing import Optional

from django.core.files.base import File
from django.core.files.storage import Storage
from django.utils.deconstruct import deconstructible


@deconstructible
class DatabaseFileStorage(Storage):
    """
    Django Storage backend backed by documents.models.StoredFile (PostgreSQL).
    Ensures uploaded invoice files persist across stateless serverless invocations.
    """

    def _normalize_name(self, name: str) -> str:
        return posixpath.normpath(str(name).replace("\\", "/")).lstrip("/")

    def _open(self, name: str, mode: str = "rb") -> File:
        from documents.models import StoredFile

        norm_name = self._normalize_name(name)
        try:
            obj = StoredFile.objects.get(name=norm_name)
        except StoredFile.DoesNotExist as exc:
            raise FileNotFoundError(f"Stored file not found: {norm_name}") from exc

        buf = io.BytesIO(bytes(obj.content))
        buf.name = norm_name
        return File(buf, name=norm_name)

    def _save(self, name: str, content) -> str:
        from documents.models import StoredFile

        norm_name = self._normalize_name(name)
        if hasattr(content, "seek"):
            try:
                content.seek(0)
            except Exception:
                pass
        raw_bytes = content.read()
        if isinstance(raw_bytes, str):
            raw_bytes = raw_bytes.encode("utf-8")

        StoredFile.objects.update_or_create(
            name=norm_name,
            defaults={
                "content": raw_bytes,
                "size": len(raw_bytes),
            },
        )
        return norm_name

    def exists(self, name: str) -> bool:
        from documents.models import StoredFile

        return StoredFile.objects.filter(name=self._normalize_name(name)).exists()

    def delete(self, name: str) -> None:
        from documents.models import StoredFile

        StoredFile.objects.filter(name=self._normalize_name(name)).delete()

    def size(self, name: str) -> int:
        from documents.models import StoredFile

        norm_name = self._normalize_name(name)
        obj = StoredFile.objects.filter(name=norm_name).values_list("size", flat=True).first()
        if obj is None:
            raise FileNotFoundError(f"Stored file not found: {norm_name}")
        return int(obj)

    def url(self, name: Optional[str]) -> str:
        if not name:
            return ""
        return f"/media/{self._normalize_name(name)}"

    def path(self, name: str) -> str:
        raise NotImplementedError("DatabaseFileStorage does not use local filesystem paths.")

    def get_available_name(self, name: str, max_length: Optional[int] = None) -> str:
        norm_name = self._normalize_name(name)
        if not self.exists(norm_name):
            return norm_name
        dir_name, file_name = posixpath.split(norm_name)
        file_root, file_ext = posixpath.splitext(file_name)
        counter = 1
        while True:
            candidate = posixpath.join(dir_name, f"{file_root}_{counter}{file_ext}").lstrip("/")
            if max_length and len(candidate) > max_length:
                trunc = len(candidate) - max_length
                candidate = posixpath.join(dir_name, f"{file_root[:-trunc]}_{counter}{file_ext}").lstrip("/")
            if not self.exists(candidate):
                return candidate
            counter += 1
