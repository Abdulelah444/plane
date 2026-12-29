# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

import re

from rest_framework import serializers

from plane.db.models import ProjectTemplate, ProjectTemplateSection

from .base import BaseSerializer


def _slugify_heading(heading):
    return re.sub(r"[^\w]+", "-", str(heading).strip().lower()).strip("-_")[:60] or "section"


class ProjectTemplateSectionSerializer(BaseSerializer):
    class Meta:
        model = ProjectTemplateSection
        fields = [
            "id",
            "key",
            "heading",
            "placeholder",
            "prompt",
            "blocks",
            "source",
            "collector",
            "coverage",
            "rules",
            "order",
        ]
        read_only_fields = ["id", "order"]

    def validate_heading(self, value):
        value = (value or "").strip()
        if not value:
            raise serializers.ValidationError("A section heading is required")
        return value

    def validate_blocks(self, value):
        if not isinstance(value, list):
            raise serializers.ValidationError("Blocks must be a list")
        for block in value:
            if not isinstance(block, dict) or "type" not in block:
                raise serializers.ValidationError("Each block needs a type")
            self._validate_keys(block)
        return value

    @staticmethod
    def _validate_keys(block):
        """Reject a blank or repeated key among a block's columns or fields.

        The renderer reads a table row by column key, so two columns sharing a
        key show the same value and a blank key never shows at all. The editor
        also keys its rows by these values, so duplicates make deletes act on
        the wrong row. Rejecting here turns that into a message the screen can
        show, instead of silently storing a broken table.
        """
        for name in ("columns", "fields"):
            entries = block.get(name)
            if not isinstance(entries, list):
                continue
            seen = set()
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                key = str(entry.get("key") or "").strip()
                if not key:
                    raise serializers.ValidationError(f"Each {name[:-1]} needs a key")
                if key in seen:
                    raise serializers.ValidationError(f'Key "{key}" is used twice in one block')
                seen.add(key)

    def validate_rules(self, value):
        """Structured rules only; each needs a kind and a readable label."""
        if value is None:
            return []
        if not isinstance(value, list):
            raise serializers.ValidationError("Rules must be a list")
        for rule in value:
            if not isinstance(rule, dict) or not rule.get("kind"):
                raise serializers.ValidationError("Each rule needs a kind")
        return value

    def validate_coverage(self, value):
        if value is None:
            return []
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise serializers.ValidationError("Coverage rules must be a list of strings")
        return value


class ProjectTemplateSerializer(BaseSerializer):
    sections = ProjectTemplateSectionSerializer(many=True, required=False)

    class Meta:
        model = ProjectTemplate
        fields = [
            "id",
            "name",
            "icon",
            "kind",
            "is_default",
            "sort_order",
            "rules",
            "description",
            "created_at",
            "updated_at",
            "sections",
        ]
        read_only_fields = ["id", "created_at", "updated_at"]

    def validate_name(self, value):
        value = (value or "").strip()
        if not value:
            raise serializers.ValidationError("A template name is required")
        return value

    def validate(self, attrs):
        """Reject a duplicate live name per kind with a readable message.

        The database has a unique constraint for this; checking here turns an
        IntegrityError (which surfaces as the opaque "payload is not valid")
        into an error the screen can show.
        """
        project = self.context.get("project")
        name = attrs.get("name", getattr(self.instance, "name", "") if self.instance else "")
        kind = attrs.get("kind", getattr(self.instance, "kind", "task") if self.instance else "task")
        if project and name:
            clash = ProjectTemplate.objects.filter(
                project=project, kind=kind, name=name, deleted_at__isnull=True
            )
            if self.instance is not None:
                clash = clash.exclude(pk=self.instance.pk)
            if clash.exists():
                raise serializers.ValidationError(
                    {"name": f'A {kind} template named "{name}" already exists in this project.'}
                )
        return attrs

    def validate_sections(self, value):
        headings = [section.get("heading") for section in value]
        if len(headings) != len(set(headings)):
            raise serializers.ValidationError("Section headings must be unique within a template")
        keys = [section["key"] for section in value if section.get("key")]
        if len(keys) != len(set(keys)):
            raise serializers.ValidationError("Section keys must be unique within a template")
        return value

    def create(self, validated_data):
        from django.db import transaction

        sections = validated_data.pop("sections", [])
        project = self.context.get("project")
        template = ProjectTemplate(project=project, workspace=project.workspace, **validated_data)
        if template.is_default:
            ProjectTemplate.objects.filter(
                project=project, kind=template.kind, is_default=True
            ).update(is_default=False)
        # One write: a failure while recreating sections must not leave a
        # template with no sections (or a half-built one).
        with transaction.atomic():
            template.save()
            self._recreate_sections(template, sections)
        return template

    def update(self, instance, validated_data):
        from django.db import transaction

        sections = validated_data.pop("sections", None)
        if validated_data.get("is_default"):
            ProjectTemplate.objects.filter(
                project=instance.project, kind=instance.kind, is_default=True
            ).exclude(pk=instance.pk).update(is_default=False)
        for field, value in validated_data.items():
            setattr(instance, field, value)
        with transaction.atomic():
            instance.save()
            if sections is not None:
                self._recreate_sections(instance, sections)
        return instance

    def _recreate_sections(self, template, sections):
        template.sections.all().delete()
        for order, section in enumerate(sections):
            ProjectTemplateSection.objects.create(
                template=template,
                key=section.get("key") or _slugify_heading(section["heading"]),
                heading=section["heading"],
                placeholder=section.get("placeholder", ""),
                prompt=section.get("prompt", ""),
                blocks=section.get("blocks", []),
                source=section.get("source", "generated"),
                collector=section.get("collector", ""),
                coverage=section.get("coverage", []),
                rules=section.get("rules", []),
                order=section.get("order", order),
            )
