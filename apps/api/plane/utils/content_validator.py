# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import base64
import nh3
from plane.utils.exception_logger import log_exception
from bs4 import BeautifulSoup
from collections import defaultdict
import logging
import re

logger = logging.getLogger("plane.api")

# Maximum allowed size for binary data (10MB)
MAX_SIZE = 10 * 1024 * 1024

# Suspicious patterns for binary data content
SUSPICIOUS_BINARY_PATTERNS = [
    "<html",
    "<!doctype",
    "<script",
    "javascript:",
    "data:",
    "<iframe",
]


def validate_binary_data(data):
    """
    Validate that binary data appears to be a valid document format
    and doesn't contain malicious content.

    Args:
        data (bytes or str): The binary data to validate, or base64-encoded string

    Returns:
        tuple: (is_valid: bool, error_message: str or None)
    """
    if not data:
        return True, None  # Empty is OK

    # Handle base64-encoded strings by decoding them first
    if isinstance(data, str):
        try:
            binary_data = base64.b64decode(data)
        except Exception:
            return False, "Invalid base64 encoding"
    else:
        binary_data = data

    # Size check - 10MB limit
    if len(binary_data) > MAX_SIZE:
        return False, "Binary data exceeds maximum size limit (10MB)"

    # Basic format validation
    if len(binary_data) < 4:
        return False, "Binary data too short to be valid document format"

    # Check for suspicious text patterns (HTML/JS)
    try:
        decoded_text = binary_data.decode("utf-8", errors="ignore")[:200]
        if any(pattern in decoded_text.lower() for pattern in SUSPICIOUS_BINARY_PATTERNS):
            return False, "Binary data contains suspicious content patterns"
    except Exception:
        pass  # Binary data might not be decodable as text, which is fine

    return True, None


# Combine custom components and editor-specific nodes into a single set of tags
CUSTOM_TAGS = {
    # editor node/tag names
    "mention-component",
    "label",
    "input",
    "image-component",
    # copilot section block: carries the template key so a generated section
    # can be regenerated in place. Without these entries nh3 strips the tag and
    # every issue save silently turns sections into plain text.
    "ai-section",
    # template section node: wraps one templated section (heading + body). Carries
    # only ids/status — never prompt text — so an unknown reader still sees a
    # heading plus content.
    "section",
    # anchored comment mark: wraps quoted description text with its thread id.
    "mark",
    # comment spot: a zero-width inline marker at the caret position (no quote).
    "comment-spot",
}
ALLOWED_TAGS = nh3.ALLOWED_TAGS | CUSTOM_TAGS

# Merge nh3 defaults with all attributes used across our custom components
ATTRIBUTES = {
    "*": {
        "class",
        "id",
        "title",
        "role",
        "aria-label",
        "aria-hidden",
        "style",
        "start",
        "type",
        "xmlns",
        # common editor data-* attributes seen in stored HTML
        # (wildcards like data-* are NOT supported by nh3; we add known keys
        # here and dynamically include all data-* seen in the input below)
        "data-tight",
        "data-node-type",
        "data-type",
        "data-checked",
        "data-background-color",
        "data-text-color",
        "data-name",
        "data-id",
        # callout attributes
        "data-icon-name",
        "data-icon-color",
        "data-background",
        "data-emoji-unicode",
        "data-emoji-url",
        "data-logo-in-use",
        "data-block-type",
        # template section body: carries the placeholder hint (never rendered
        # as content, only shown while the paragraph is empty).
        "data-hint",
        # OPEN marker: the template renderer wraps an unanswered question in
        # ``<span data-open="true">``, and the editor finds it by this attribute.
        # Adding it to ``*`` covers the span and any inline node that carries it.
        "data-open",
    },
    "a": {"href", "target"},
    # editor node/tag attributes
    "image-component": {
        "id",
        "width",
        "height",
        "aspectRatio",
        "aspectratio",
        "src",
        "alignment",
        "status",
    },
    "img": {
        "width",
        "height",
        "aspectRatio",
        "aspectratio",
        "alignment",
        "src",
        "alt",
        "title",
    },
    "mention-component": {"id", "entity_identifier", "entity_name"},
    # Copilot section attributes. nh3 does not support data-* wildcards, so
    # every attribute the editor serializes must be listed here.
    "ai-section": {
        "data-section-key",
        "data-template-version",
        "data-status",
        "data-section-name",
        "data-layout",
        "contenteditable",
    },
    # Data blocks store their JSON in an attribute and their readable fallback as
    # children (headings, tables, lists). Keeping the data attribute is what lets
    # the editor rebuild the block on reload; the fallback is ordinary HTML.
    "div": {
        "data-block",
        "data-block-kind",
        "data-block-id",
        "data-block-data",
        "data-block-label",
        "data-block-title",
        # A template's visual block asks for a frame height; the editor reads it
        # from here (see THE VISUAL BLOCK CONTRACT in template_blocks).
        "data-block-min-height",
    },
    "section": {
        "data-template-section",
        "data-template-id",
        "data-section-id",
        "data-status",
        "data-collapsed",
        "contenteditable",
    },
    # Comment marks are only ever anchored by a thread id. Plain <mark> tags are
    # allowed by the tag list, but no other attributes are needed.
    "mark": {"data-comment-thread-id", "role", "tabindex", "aria-label"},
    "comment-spot": {"data-comment-thread-id", "role", "tabindex", "aria-label"},
    "th": {
        "colspan",
        "rowspan",
        "colwidth",
        "background",
        "style",
    },
    "td": {
        "colspan",
        "rowspan",
        "colwidth",
        "background",
        "textColor",
        "textcolor",
        "style",
    },
    # Card/row/field ids are the stable anchor targets a comment can point at.
    # The template renderer emits them on the heading / row / field row; the
    # editor re-locates an anchor by id, so stripping these would orphan every
    # anchored comment on the next save.
    "h3": {"data-card-id"},
    "tr": {"background", "textColor", "textcolor", "style", "data-row-id", "data-field-key"},
    "pre": {"language"},
    "code": {"language", "spellcheck"},
    "input": {"type", "checked"},
}

SAFE_PROTOCOLS = {"http", "https", "mailto", "tel"}

# CSS properties kept in inline `style` attributes: what the editor writes for text and
# highlight colours, text alignment and table column widths. Anything else (position,
# url(), etc.) could overlay the page or load remote content, so it is dropped.
ALLOWED_STYLE_PROPERTIES = {"color", "background-color", "text-align", "width", "min-width"}


def _compute_html_sanitization_diff(before_html: str, after_html: str):
    """
    Compute a coarse diff between original and sanitized HTML.

    Returns a dict with:
    - removed_tags: mapping[tag] -> removed_count
    - removed_attributes: mapping[tag] -> sorted list of attribute names removed
    """
    try:

        def collect(soup):
            tag_counts = defaultdict(int)
            attrs_by_tag = defaultdict(set)
            for el in soup.find_all(True):
                tag_name = (el.name or "").lower()
                if not tag_name:
                    continue
                tag_counts[tag_name] += 1
                for attr_name in list(el.attrs.keys()):
                    if isinstance(attr_name, str) and attr_name:
                        attrs_by_tag[tag_name].add(attr_name.lower())
            return tag_counts, attrs_by_tag

        soup_before = BeautifulSoup(before_html or "", "html.parser")
        soup_after = BeautifulSoup(after_html or "", "html.parser")

        counts_before, attrs_before = collect(soup_before)
        counts_after, attrs_after = collect(soup_after)

        removed_tags = {}
        for tag, cnt_before in counts_before.items():
            cnt_after = counts_after.get(tag, 0)
            if cnt_after < cnt_before:
                removed = cnt_before - cnt_after
                removed_tags[tag] = removed

        removed_attributes = {}
        for tag, before_set in attrs_before.items():
            after_set = attrs_after.get(tag, set())
            removed = before_set - after_set
            if removed:
                removed_attributes[tag] = sorted(list(removed))

        return {"removed_tags": removed_tags, "removed_attributes": removed_attributes}
    except Exception:
        # Best-effort only; if diffing fails we don't block the request
        return {"removed_tags": {}, "removed_attributes": {}}


def validate_html_content(html_content: str):
    """
    Sanitize HTML content using nh3.
    Returns a tuple: (is_valid, error_message, clean_html)
    """
    if not html_content:
        return True, None, None

    # Size check - 10MB limit (consistent with binary validation)
    if len(html_content.encode("utf-8")) > MAX_SIZE:
        return False, "HTML content exceeds maximum size limit (10MB)", None

    try:
        clean_html = nh3.clean(
            html_content,
            tags=ALLOWED_TAGS,
            attributes=ATTRIBUTES,
            url_schemes=SAFE_PROTOCOLS,
            # ``ai-section`` is a Copilot block the editor renders around its
            # children; keeping them inside it is what lets a converted
            # document carry the previous description (image, mention, visual
            # block) exactly as it was.
            clean_content_tags={"script", "style"},
            filter_style_properties=ALLOWED_STYLE_PROPERTIES,
        )
        # Report removals to logger (Sentry) if anything was stripped
        diff = _compute_html_sanitization_diff(html_content, clean_html)
        if diff.get("removed_tags") or diff.get("removed_attributes"):
            try:
                import json

                summary = json.dumps(diff)
            except Exception:
                summary = str(diff)
            logger.warning(f"HTML sanitization removals: {summary}")
        return True, None, clean_html
    except Exception as e:
        log_exception(e)
        return False, "Failed to sanitize HTML", None


def has_alphanumeric(value):
    """
    Check whether a string contains at least one alphanumeric character.

    `str.isalnum()` is Unicode-aware, so letters and digits from any script
    (Latin, CJK, Arabic, Cyrillic, etc.) all count. This mirrors the frontend
    HAS_ALPHANUMERIC_REGEX (/[\\p{L}\\p{N}]/u) check and is used to reject
    symbol-only names such as "-_________-".

    Args:
        value (str): The string to check.

    Returns:
        bool: True if the value contains at least one letter or digit.
    """
    return any(char.isalnum() for char in (value or ""))


# Reactions are dash-separated decimal emoji code points, e.g. "128077" or "128104-8205-128187"
REACTION_PATTERN = re.compile(r"^\d{1,7}(-\d{1,7})*$")


def validate_reaction_value(value):
    """Reject reaction values that are not dash-separated decimal code points."""
    from rest_framework import serializers

    if not REACTION_PATTERN.fullmatch(value):
        raise serializers.ValidationError("Invalid reaction")
    return value
