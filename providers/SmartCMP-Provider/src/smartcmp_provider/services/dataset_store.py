"""Persist opaque, short-lived datasets within an authenticated user's workspace."""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from smartcmp_provider.models.datasets import Dataset

MAX_ROWS = 10000
MAX_BYTES = 8 * 1024 * 1024
TTL = timedelta(minutes=30)
_REF = re.compile(r"ds_[0-9a-f]{32}")
_EXPIRY_PREFIX = re.compile(rb'^\{\s*"expires_at"\s*:\s*"([^"]+)"')


@dataclass(frozen=True)
class DatasetScope:
    """Bind a snapshot to one authenticated user, tenant, instance, and conversation."""

    user_id: str
    tenant_id: str
    instance_name: str
    session_key: str

    def __post_init__(self) -> None:
        """Reject missing scope values so unbound snapshots cannot be created or read."""
        if any(not isinstance(value, str) or not value.strip() for value in asdict(self).values()):
            raise ValueError("Dataset scope requires user_id, tenant_id, instance_name, and session_key.")


def reject_links(path: Path, *, stop_at: Path | None = None) -> None:
    """Check path through inclusive stop_at (path only if omitted); unsafe links raise ValueError."""
    boundary = stop_at if stop_at is not None else path
    for candidate in (path, *path.parents):
        if candidate.is_symlink() or (candidate.exists() and getattr(candidate.lstat(), "st_file_attributes", 0) & 0x400):
            raise ValueError("Dataset paths must not contain symbolic links or reparse points.")
        if candidate == boundary:
            break


class DatasetStore:
    """Read and write capped JSON snapshots using validated opaque references only."""

    def __init__(self, user_work_dir: Path, scope: DatasetScope) -> None:
        """Bind a trusted workspace and scope; unsafe directories raise ValueError."""
        self.scope = scope
        self._work_dir = Path(user_work_dir).absolute()
        self._directory = self._work_dir / ".smartcmp_datasets"
        reject_links(self._work_dir)
        reject_links(self._directory, stop_at=self._work_dir)

    def save(self, dataset: Dataset, *, now: datetime | None = None) -> str:
        """Persist dataset and return its opaque ID; reject row/byte caps or unsafe storage."""
        current = now or datetime.now(timezone.utc)
        if len(dataset.rows) > MAX_ROWS:
            raise ValueError("Dataset exceeds the row safety limit.")
        reference = "ds_" + uuid4().hex
        snapshot = {"expires_at": (current + TTL).isoformat(), "created_at": current.isoformat(),
                    "scope": asdict(self.scope), "dataset": dataset.model_dump(mode="json")}
        encoded = json.dumps(snapshot, ensure_ascii=False, allow_nan=False).encode("utf-8")
        if len(encoded) > MAX_BYTES:
            raise ValueError("Dataset exceeds the byte safety limit. Narrow the query.")
        target_path = self._directory / f"{reference}.json"
        tmp_path = self._directory / f".tmp_{uuid4().hex}.part"
        try:
            reject_links(self._work_dir)
            reject_links(self._directory, stop_at=self._work_dir)
            reject_links(target_path, stop_at=self._work_dir)
            self._directory.mkdir(parents=True, exist_ok=True)
            self._cleanup(current)
            with tmp_path.open("xb") as stream:
                stream.write(encoded)
            os.replace(tmp_path, target_path)
        except OSError:
            raise ValueError("Dataset storage is unavailable.") from None
        finally:
            tmp_path.unlink(missing_ok=True)
        return reference

    def read(self, dataset_ref: str, *, now: datetime | None = None) -> Dataset:
        """Read one scoped ref; missing, expired, corrupt, or mismatched refs raise ValueError."""
        if not isinstance(dataset_ref, str) or not _REF.fullmatch(dataset_ref):
            raise ValueError("Invalid dataset_ref. Only opaque dataset IDs are accepted.")
        current = now or datetime.now(timezone.utc)
        path = self._directory / f"{dataset_ref}.json"
        try:
            reject_links(self._work_dir)
            reject_links(self._directory, stop_at=self._work_dir)
            reject_links(path, stop_at=self._work_dir)
            with path.open("rb") as stream:
                encoded = stream.read(MAX_BYTES + 1)
            if len(encoded) > MAX_BYTES:
                raise ValueError("Dataset exceeds the byte safety limit.")
            snapshot = json.loads(encoded)
            if snapshot["scope"] != asdict(self.scope):
                raise ValueError("Dataset scope mismatch.")
            created = datetime.fromisoformat(snapshot["created_at"])
            expires = datetime.fromisoformat(snapshot["expires_at"])
            if created.tzinfo is None or expires.tzinfo is None or not created < expires <= created + TTL or created > current:
                raise ValueError("Invalid dataset lifetime.")
            if expires <= current:
                path.unlink(missing_ok=True)
                raise ValueError("Dataset reference has expired. Run a new query explicitly.")
            dataset = Dataset.model_validate(snapshot["dataset"])
            self._cleanup(current)
            return dataset
        except FileNotFoundError:
            raise ValueError("Dataset reference was not found. Run a new query explicitly.") from None
        except (KeyError, TypeError, json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("Dataset snapshot is invalid.") from None
        except OSError:
            raise ValueError("Dataset storage is unavailable.") from None

    def _cleanup(self, now: datetime) -> None:
        reject_links(self._work_dir)
        reject_links(self._directory, stop_at=self._work_dir)
        for path in self._directory.glob("ds_*.json"):
            if not _REF.fullmatch(path.stem):
                continue
            try:
                reject_links(path, stop_at=self._work_dir)
                if path.stat().st_size > MAX_BYTES:
                    path.unlink(missing_ok=True)
                    continue
                with path.open("rb") as stream:
                    prefix = _EXPIRY_PREFIX.match(stream.read(256))
                    try:
                        if prefix is not None:
                            expires = datetime.fromisoformat(prefix.group(1).decode("ascii"))
                        else:
                            stream.seek(0)
                            expires = datetime.fromisoformat(json.loads(stream.read(MAX_BYTES))["expires_at"])
                        expired = expires <= now
                    except (UnicodeDecodeError, ValueError, KeyError, TypeError):
                        expired = True
                if expired:
                    path.unlink(missing_ok=True)
            except (OSError, ValueError, KeyError, TypeError):
                continue
