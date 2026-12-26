"""Exports: asking for one, preparing it in a worker, downloading it, and its end (ADR-031)."""

import hashlib
import logging
import shutil
import tempfile
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import timedelta
from pathlib import Path
from typing import BinaryIO
from uuid import UUID

from app.application.access import Clock, open_workspace, utc_now
from app.application.lifecycle.archive import ArchiveWriter
from app.application.lifecycle.deletion import open_records, open_target, permission_for
from app.application.lifecycle.ports import ExportSource, ObjectStore
from app.application.lifecycle.runner import LeaseLostError, describe
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.domain.common.errors import ConflictError, InvalidInputError, NotFoundError
from app.domain.common.ids import new_id
from app.domain.identity.models import Principal
from app.domain.identity.policy import Permission, is_allowed
from app.domain.lifecycle.models import DataExport
from app.domain.vocabulary import ExportState

logger = logging.getLogger(__name__)

_FOLDER_PREFIX = "research-export-"
_ARCHIVE = "export.zip"
# Longer than the upload of the largest export takes, during which nothing is written to it.
_ABANDONED_SECONDS = 6 * 60 * 60


def remove_unfinished(scratch: str | Path | None, now: float | None = None) -> int:
    """Remove what workers left that were killed while they wrote an export: it holds papers."""
    limit = (time.time() if now is None else now) - _ABANDONED_SECONDS
    removed = 0
    for folder in Path(scratch or tempfile.gettempdir()).glob(f"{_FOLDER_PREFIX}*"):
        written = [path.stat().st_mtime for path in (folder, folder / _ARCHIVE) if path.exists()]
        if folder.is_dir() and not folder.is_symlink() and max(written, default=limit) < limit:
            shutil.rmtree(folder, ignore_errors=True)
            removed += 1
    return removed


ARCHIVE_MEDIA_TYPE = "application/zip"


@dataclass(frozen=True, slots=True)
class ExportSettings:
    # How long a finished export can be downloaded before its file is deleted.
    keep: timedelta = timedelta(hours=72)
    # The original files of one export; a larger one is refused instead of filling the disk.
    max_bytes: int = 20 * 1024**3
    # Where archives are written before they are stored; the system's folder when None.
    scratch: Path | None = None
    lease: timedelta = timedelta(minutes=15)
    max_attempts: int = 3
    retry_delay: timedelta = timedelta(seconds=30)


class ExportService:
    def __init__(
        self, uow: UnitOfWorkFactory, objects: ObjectStore, *, clock: Clock = utc_now
    ) -> None:
        self._uow = uow
        self._objects = objects
        self._clock = clock

    def request(
        self, principal: Principal, workspace_id: UUID, project_id: UUID | None = None
    ) -> DataExport:
        """Ask for an export of a workspace or a project. A target that waits to be deleted can
        still be exported; that is what the grace period is for."""
        with self._uow.begin(principal.tenant_id) as uow:
            workspace, target, _ = open_target(uow, principal, workspace_id, project_id)
            now = self._clock()
            export = DataExport(
                id=new_id(),
                tenant_id=principal.tenant_id,
                workspace_id=workspace.id,
                project_id=target.project_id,
                state=ExportState.REQUESTED,
                available_at=now,
                created_at=now,
                created_by=principal.user_id,
            )
            uow.lifecycle.add_export(export)
            _record(uow, principal, export, "export.requested")
            return export

    def list_exports(
        self, principal: Principal, workspace_id: UUID, project_id: UUID | None = None
    ) -> list[DataExport]:
        """The exports the caller could download: of the workspace, of its projects, or of one
        project. A caller who may not export sees none."""
        with self._uow.begin(principal.tenant_id) as uow:
            workspace = open_workspace(uow, principal, workspace_id, Permission.READ)
            return [
                export
                for export in uow.lifecycle.list_exports(workspace.id)
                if (project_id is None or export.project_id == project_id)
                and is_allowed(principal, workspace.organization_id, permission_for(export.target))
            ]

    def _load(
        self, uow: UnitOfWork, principal: Principal, workspace_id: UUID, export_id: UUID
    ) -> DataExport:
        export = uow.lifecycle.get_export(export_id)
        if export is None or export.workspace_id != workspace_id:
            raise NotFoundError("export", export_id)
        open_target(uow, principal, workspace_id, export.project_id)
        return export

    def get(self, principal: Principal, workspace_id: UUID, export_id: UUID) -> DataExport:
        with self._uow.begin(principal.tenant_id) as uow:
            open_records(uow, principal, workspace_id)
            return self._load(uow, principal, workspace_id, export_id)

    def download(
        self, principal: Principal, workspace_id: UUID, export_id: UUID
    ) -> tuple[DataExport, AbstractContextManager[BinaryIO]]:
        """The archive as a stream. Every download is recorded, before its first byte."""
        with self._uow.begin(principal.tenant_id) as uow:
            open_records(uow, principal, workspace_id)
            export = self._load(uow, principal, workspace_id, export_id)
            if export.state in (ExportState.REQUESTED, ExportState.RUNNING):
                raise ConflictError("this export is still being prepared")
            if not export.is_downloadable(self._clock()):
                raise NotFoundError("the file of export", export_id)
            _record(uow, principal, export, "export.downloaded")
        return export, self._objects.open(export.storage_key)


class ExportRunner:
    """Prepares exports and deletes the files of expired ones, in a worker."""

    def __init__(
        self,
        uow: UnitOfWorkFactory,
        source: ExportSource,
        objects: ObjectStore,
        *,
        settings: ExportSettings | None = None,
        clock: Clock = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._uow = uow
        self._source = source
        self._objects = objects
        self._settings = settings or ExportSettings()
        self._clock = clock
        self._monotonic = monotonic

    def _held(self, tenant_id: UUID, export_id: UUID, worker: str) -> DataExport | None:
        with self._uow.begin(tenant_id) as uow:
            export = uow.lifecycle.get_export(export_id)
        return export if export is not None and export.lease_owner == worker else None

    # ------------------------------------------------------------------- prepare
    def prepare(self, tenant_id: UUID, export_id: UUID, worker: str) -> DataExport | None:
        """Build and store the archive of a leased export. None when the lease was lost."""
        export = self._held(tenant_id, export_id, worker)
        if export is None:
            return None
        try:
            finished = self._build(export, worker)
        except LeaseLostError:
            logger.info("export.lease_lost export_id=%s", export_id)
            return None
        except Exception as error:
            logger.exception("export.failed export_id=%s", export_id)
            return self._fail(export, worker, error)
        with self._uow.begin(tenant_id) as uow:
            saved = uow.lifecycle.save_export(finished, held_by=worker)
            if saved:
                _record(uow, None, finished, "export.completed")
        if not saved:
            # Another worker builds it again, or the export was deleted with its workspace. In
            # the second case nobody else would ever delete this file.
            if not self._exists(finished):
                self._objects.delete(finished.storage_key)
            return None
        return finished

    def _exists(self, export: DataExport) -> bool:
        with self._uow.begin(export.tenant_id) as uow:
            return uow.lifecycle.get_export(export.id) is not None

    def _build(self, export: DataExport, worker: str) -> DataExport:
        running = replace(export, state=ExportState.RUNNING)
        with self._uow.begin(export.tenant_id) as uow:
            if not uow.lifecycle.save_export(running, held_by=worker):
                raise LeaseLostError
        remove_unfinished(self._settings.scratch)
        with tempfile.TemporaryDirectory(
            prefix=_FOLDER_PREFIX, dir=self._settings.scratch
        ) as folder:
            path = Path(folder) / _ARCHIVE
            progress = self._renewer(running, worker)
            with ArchiveWriter(path, running, now=self._clock(), progress=progress) as archive:
                with self._source.open(running) as reader:
                    files = reader.files()
                    if sum(file.byte_size for file in files) > self._settings.max_bytes:
                        raise InvalidInputError(
                            "the original files are larger than this server exports at once"
                        )
                    archive.add_records(reader)
                archive.add_files(files, self._objects.open)
                report = archive.finish()
            digest = _sha256(path)
            size = path.stat().st_size
            self._objects.put_file(running.storage_key, path, ARCHIVE_MEDIA_TYPE, progress)
        finished_at = self._clock()
        return replace(
            running,
            state=ExportState.READY,
            counts=report.counts,
            missing_files=len(report.missing),
            sha256=digest,
            size_bytes=size,
            finished_at=finished_at,
            expires_at=finished_at + self._settings.keep,
        )

    def _renewer(self, export: DataExport, worker: str) -> Callable[[], None]:
        """Keeps the lease while the archive is written and stored, however long that takes."""
        interval = self._settings.lease.total_seconds() / 3
        renewed = self._monotonic()

        def progress() -> None:
            nonlocal renewed
            if self._monotonic() - renewed < interval:
                return
            with self._uow.begin(export.tenant_id) as uow:
                if not uow.lifecycle.renew_export(export.id, worker, self._settings.lease):
                    raise LeaseLostError
            renewed = self._monotonic()

        return progress

    def _fail(self, export: DataExport, worker: str, error: Exception) -> DataExport | None:
        attempts = export.attempts + 1
        now = self._clock()
        if isinstance(error, InvalidInputError) or attempts >= self._settings.max_attempts:
            changed = replace(
                export, state=ExportState.FAILED, attempts=attempts, error=describe(error),
                finished_at=now,
            )  # fmt: skip
        else:
            changed = replace(
                export, state=ExportState.REQUESTED, attempts=attempts,
                available_at=now + self._settings.retry_delay * 2**export.attempts,
            )  # fmt: skip
        with self._uow.begin(export.tenant_id) as uow:
            if not uow.lifecycle.save_export(changed, held_by=worker):
                return None
            if changed.state is ExportState.FAILED:
                _record(uow, None, changed, "export.failed")
        if changed.state is ExportState.FAILED:
            # An earlier attempt may have stored its file without getting to say so.
            try:
                self._objects.delete(changed.storage_key)
            except Exception:
                logger.exception("export.failed_file_may_be_left export_id=%s", export.id)
        return changed

    # -------------------------------------------------------------------- expiry
    def expire(self, tenant_id: UUID, export_id: UUID, worker: str) -> DataExport | None:
        """Delete the file of an export whose time is over. The record of the export stays."""
        export = self._held(tenant_id, export_id, worker)
        if export is None or export.state is not ExportState.READY:
            return None
        try:
            self._objects.delete(export.storage_key)
            changed = replace(export, state=ExportState.EXPIRED)
        except Exception:
            logger.exception("export.file_not_deleted export_id=%s", export_id)
            changed = replace(export, available_at=self._clock() + self._settings.retry_delay)
        with self._uow.begin(tenant_id) as uow:
            if not uow.lifecycle.save_export(changed, held_by=worker):
                return None
            if changed.state is ExportState.EXPIRED:
                _record(uow, None, changed, "export.expired")
        return changed


def _sha256(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _record(uow: UnitOfWork, actor: Principal | None, export: DataExport, action: str) -> None:
    """The audit event of an export: who, which scope, how much; never what was in it."""
    uow.activity.record(
        actor=actor,
        action=action,
        object_type="data_export",
        object_id=export.id,
        workspace_id=export.workspace_id,
        project_id=export.project_id,
        after={
            "state": export.state.value,
            "counts": dict(export.counts),
            "missing_files": export.missing_files,
            "size_bytes": export.size_bytes,
            "sha256": export.sha256,
        },
    )
