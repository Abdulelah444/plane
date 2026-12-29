# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Back up the rows a content migration is about to touch.

A data migration that rewrites stored page/issue content cannot be undone by a
schema rollback. Before a migration changes a row, it writes the row's old
values to a JSON-lines backup file so the change can be reversed by hand.

The backup directory is ``settings.MIGRATION_BACKUP_DIR`` when set, else
``BASE_DIR / "migration_backups"`` (created on demand). Each migration + model
gets one timestamped file; every line is ``{"pk": ..., "fields": {...}}``.
"""

import json
import logging
import os
import time

from django.conf import settings

logger = logging.getLogger(__name__)


def backup_directory():
    configured = getattr(settings, "MIGRATION_BACKUP_DIR", None)
    base = configured or os.path.join(str(settings.BASE_DIR), "migration_backups")
    os.makedirs(base, exist_ok=True)
    return base


class RowBackup:
    """Append-only JSONL backup of the rows a migration changes.

    Call :meth:`write` with the row's primary key and old field values *before*
    updating the row; call :meth:`close` when done (or use it as a context
    manager).
    """

    def __init__(self, migration_name, model_name, directory=None):
        self.migration_name = migration_name
        self.model_name = model_name
        self.directory = directory or backup_directory()
        os.makedirs(self.directory, exist_ok=True)
        stamp = time.strftime("%Y%m%dT%H%M%S", time.gmtime())
        self.path = os.path.join(self.directory, f"{migration_name}-{stamp}-{model_name}.jsonl")
        self._handle = open(self.path, "a", encoding="utf-8")
        self._count = 0

    def write(self, pk, fields):
        """Write one row's old values; flushed so a crash leaves the backup intact."""
        if self._count == 0:
            logger.info("migration backup for %s %s -> %s", self.migration_name, self.model_name, self.path)
        self._handle.write(json.dumps({"pk": str(pk), "fields": fields}, ensure_ascii=False, default=str) + "\n")
        self._handle.flush()
        self._count += 1

    @property
    def count(self):
        return self._count

    def close(self):
        if not self._handle.closed:
            self._handle.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        self.close()
        return False
