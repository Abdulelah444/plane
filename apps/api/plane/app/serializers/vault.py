# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

from rest_framework import serializers

from plane.db.models import FileAsset, ProjectVaultActivity, ProjectVaultFile, ProjectVaultFolder

from .base import BaseSerializer


class ProjectVaultFolderSerializer(BaseSerializer):
    """A vault folder, with the parent exposed as a plain id."""

    parent_id = serializers.UUIDField(required=False, allow_null=True)

    class Meta:
        model = ProjectVaultFolder
        fields = [
            "id",
            "name",
            "parent_id",
            "sort_order",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_parent_id(self, value):
        if value is None:
            return value
        project_id = self.context.get("project_id")
        # A folder may only nest under a folder in the same project: the tree
        # must never bridge two projects.
        if not ProjectVaultFolder.objects.filter(
            id=value, project_id=project_id, deleted_at__isnull=True
        ).exists():
            raise serializers.ValidationError("Parent folder not found in this project")
        return value

    def validate(self, attrs):
        name = (attrs.get("name") or getattr(self.instance, "name", "") or "").strip()
        if not name:
            raise serializers.ValidationError({"name": "A folder name is required"})
        attrs["name"] = name

        parent_id = attrs.get("parent_id", getattr(self.instance, "parent_id", None))
        # Moving a folder into its own subtree would detach the tree from the
        # root, so refuse it rather than silently corrupting the hierarchy.
        if self.instance is not None and parent_id is not None:
            if str(parent_id) == str(self.instance.id) or parent_id in self.instance.descendant_ids():
                raise serializers.ValidationError({"parent_id": "A folder cannot be moved inside itself"})

        project_id = self.context.get("project_id")
        duplicates = ProjectVaultFolder.objects.filter(
            project_id=project_id,
            parent_id=parent_id,
            name=name,
            deleted_at__isnull=True,
        )
        if self.instance is not None:
            duplicates = duplicates.exclude(pk=self.instance.pk)
        if duplicates.exists():
            raise serializers.ValidationError({"name": "A folder with this name already exists here"})

        return attrs


class ProjectVaultFileSerializer(BaseSerializer):
    """A vault file.

    Uploads go through the presigned-URL flow: the client creates the FileAsset
    first (POST .../vault/upload/), uploads the bytes to storage, then registers
    the file here with the returned ``asset_id``.
    """

    # write-only: the asset to register after upload
    asset_id = serializers.UUIDField(write_only=True)
    # read-only: the FileAsset id, for building a download URL client-side
    asset_uuid = serializers.UUIDField(source="asset.id", read_only=True)
    folder_id = serializers.UUIDField(required=False, allow_null=True)
    size = serializers.SerializerMethodField()
    file_type = serializers.SerializerMethodField()

    class Meta:
        model = ProjectVaultFile
        fields = [
            "id",
            "name",
            "description",
            "folder_id",
            "sort_order",
            "asset_id",
            "asset_uuid",
            "size",
            "file_type",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["id", "asset_uuid", "size", "file_type", "created_at", "updated_at"]

    def get_size(self, obj: ProjectVaultFile) -> float:
        return obj.asset.size if obj.asset_id else 0

    def get_file_type(self, obj: ProjectVaultFile) -> str | None:
        attributes = obj.asset.attributes or {} if obj.asset_id else {}
        return attributes.get("type")

    def validate_asset_id(self, value):
        project_id = self.context.get("project_id")
        # Only assets this user uploaded for this project's vault can be
        # registered, so a client cannot attach an unrelated asset id.
        if not FileAsset.objects.filter(
            id=value,
            project_id=project_id,
            entity_type=FileAsset.EntityTypeContext.PROJECT_VAULT,
        ).exists():
            raise serializers.ValidationError("Asset not found in this project's vault")
        return value

    def validate_folder_id(self, value):
        if value is None:
            return value
        project_id = self.context.get("project_id")
        if not ProjectVaultFolder.objects.filter(
            id=value, project_id=project_id, deleted_at__isnull=True
        ).exists():
            raise serializers.ValidationError("Folder not found in this project")
        return value

    def create(self, validated_data):
        asset_id = validated_data.pop("asset_id")
        folder_id = validated_data.pop("folder_id", None)
        project_id = self.context["project_id"]

        asset = FileAsset.objects.get(id=asset_id)
        # ``entity_identifier`` is the existing free-form pointer on a
        # FileAsset; for a vault file it records the folder so storage-side
        # lookups can find where the file sits.
        asset.entity_identifier = str(folder_id) if folder_id else ""
        asset.save(update_fields=["entity_identifier"])

        # Pop the name rather than reading it: it is also passed explicitly
        # below, and leaving it in validated_data raised "multiple values for
        # keyword argument 'name'".
        name = (validated_data.pop("name", "") or "").strip() or (asset.attributes or {}).get("name") or "Untitled"
        return ProjectVaultFile.objects.create(
            project_id=project_id,
            folder_id=folder_id,
            asset_id=asset_id,
            name=name,
            **validated_data,
        )


class ProjectVaultUploadSerializer(serializers.Serializer):
    """Payload for requesting a presigned upload for a vault file."""

    name = serializers.CharField(max_length=255)
    type = serializers.CharField(max_length=255)
    size = serializers.IntegerField(min_value=1)
    folder_id = serializers.UUIDField(required=False, allow_null=True)

    def validate_folder_id(self, value):
        if value is None:
            return value
        project_id = self.context.get("project_id")
        if not ProjectVaultFolder.objects.filter(
            id=value, project_id=project_id, deleted_at__isnull=True
        ).exists():
            raise serializers.ValidationError("Folder not found in this project")
        return value


class ProjectVaultActivitySerializer(BaseSerializer):
    """One entry in a project's vault activity list."""

    actor = serializers.SerializerMethodField()

    class Meta:
        model = ProjectVaultActivity
        fields = [
            "id",
            "verb",
            "item_type",
            "item_name",
            "from_name",
            "to_name",
            "count",
            "created_at",
            "actor",
        ]

    def get_actor(self, obj: ProjectVaultActivity):
        user = obj.created_by
        if user is None:
            return None
        return {
            "id": user.id,
            "display_name": user.display_name or user.full_name or user.email,
            "avatar_url": user.avatar_url,
        }
