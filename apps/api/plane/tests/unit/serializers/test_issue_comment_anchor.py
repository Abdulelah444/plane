# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""The anchor serializer accepts an optional structural target, and rejects a malformed one."""

import pytest

from plane.app.serializers.issue import IssueCommentAnchorSerializer


@pytest.mark.unit
class TestIssueCommentAnchorTarget:
    THREAD = "00000000-0000-0000-0000-000000000000"

    def _payload(self, **overrides):
        data = {"thread_id": self.THREAD, "quoted_text": "x"}
        data.update(overrides)
        return data

    def test_target_is_optional(self):
        serializer = IssueCommentAnchorSerializer(data=self._payload())
        assert serializer.is_valid(), serializer.errors
        assert "target" not in serializer.validated_data or serializer.validated_data["target"] is None

    def test_card_target(self):
        serializer = IssueCommentAnchorSerializer(data=self._payload(target={"kind": "card", "id": "R3"}))
        assert serializer.is_valid(), serializer.errors
        assert serializer.validated_data["target"] == {"kind": "card", "id": "R3"}

    def test_row_target(self):
        serializer = IssueCommentAnchorSerializer(data=self._payload(target={"kind": "row", "id": "T2"}))
        assert serializer.is_valid(), serializer.errors
        assert serializer.validated_data["target"] == {"kind": "row", "id": "T2"}

    def test_field_target_requires_field_key(self):
        good = IssueCommentAnchorSerializer(
            data=self._payload(target={"kind": "field", "id": "R3", "fieldKey": "refused_when"})
        )
        assert good.is_valid(), good.errors
        assert good.validated_data["target"] == {"kind": "field", "id": "R3", "fieldKey": "refused_when"}

        missing = IssueCommentAnchorSerializer(data=self._payload(target={"kind": "field", "id": "R3"}))
        assert not missing.is_valid()
        assert "target" in missing.errors

    def test_unknown_kind_is_rejected(self):
        serializer = IssueCommentAnchorSerializer(data=self._payload(target={"kind": "blob", "id": "R3"}))
        assert not serializer.is_valid()
        assert "target" in serializer.errors

    def test_missing_id_is_rejected(self):
        serializer = IssueCommentAnchorSerializer(data=self._payload(target={"kind": "card"}))
        assert not serializer.is_valid()
        assert "target" in serializer.errors

    def test_extra_keys_are_not_kept(self):
        serializer = IssueCommentAnchorSerializer(
            data=self._payload(target={"kind": "card", "id": "R3", "hint": "drop me"})
        )
        assert serializer.is_valid(), serializer.errors
        assert serializer.validated_data["target"] == {"kind": "card", "id": "R3"}