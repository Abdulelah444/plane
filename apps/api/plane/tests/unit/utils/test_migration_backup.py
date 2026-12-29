# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Content-migration row backups.

A content migration must write the rows it is about to touch to a backup file
before it changes them, so a bad transform can be reversed by hand.
"""

import json
import os

import pytest

from plane.utils.migration_backup import RowBackup, backup_directory


@pytest.mark.unit
class TestRowBackup:
    def test_writes_one_jsonl_line_per_row_with_old_values(self, tmp_path):
        backup = RowBackup("0135_strip_data_hint", "Page", directory=str(tmp_path))
        backup.write("page-1", {"description_html": '<p data-hint="x">old</p>'})
        backup.write("page-2", {"description_html": '<p data-hint="y">older</p>'})
        backup.close()

        assert backup.count == 2
        assert os.path.exists(backup.path)
        lines = [json.loads(line) for line in open(backup.path, encoding="utf-8")]
        assert lines == [
            {"pk": "page-1", "fields": {"description_html": '<p data-hint="x">old</p>'}},
            {"pk": "page-2", "fields": {"description_html": '<p data-hint="y">older</p>'}},
        ]
        assert "0135_strip_data_hint" in os.path.basename(backup.path)
        assert "Page" in os.path.basename(backup.path)

    def test_context_manager_closes_the_file(self, tmp_path):
        with RowBackup("m", "Issue", directory=str(tmp_path)) as backup:
            backup.write("i-1", {"description_html": "<p>a</p>"})
        assert backup._handle.closed
        assert backup.count == 1

    def test_backup_directory_honours_the_setting(self, tmp_path, settings):
        settings.MIGRATION_BACKUP_DIR = str(tmp_path / "backups")
        resolved = backup_directory()
        assert resolved == str(tmp_path / "backups")
        assert os.path.isdir(resolved)
