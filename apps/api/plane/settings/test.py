# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

"""Test Settings"""

import os

from .common import *  # noqa

DEBUG = True

# Send it in a dummy outbox
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"

INSTALLED_APPS.append(  # noqa
    "plane.tests"
)

# ---------------------------------------------------------------------------
# Self-contained test environment.
#
# The suite must run without a real deployment's env: several code paths build
# absolute links (``base_host``) or log exceptions through ``host.py``, which
# raise ``ImproperlyConfigured`` when ``APP_BASE_URL``/``WEB_URL`` are unset.
# Point them at a local placeholder so no test needs a live frontend.
# ---------------------------------------------------------------------------
APP_BASE_URL = os.environ.get("APP_BASE_URL", "http://localhost:3000")
WEB_URL = os.environ.get("WEB_URL", "http://localhost:3000")
ADMIN_BASE_URL = os.environ.get("ADMIN_BASE_URL", "http://localhost:3001")
SPACE_BASE_URL = os.environ.get("SPACE_BASE_URL", "http://localhost:3002")
LIVE_BASE_URL = os.environ.get("LIVE_BASE_URL", "http://localhost:3100")

# ---------------------------------------------------------------------------
# Object storage.
#
# Tests that write files (vault, attachments, exports) go through S3Storage.
# The base django-storages class reads the Django settings (AWS_ACCESS_KEY_ID,
# AWS_SECRET_ACCESS_KEY, AWS_S3_ENDPOINT_URL, AWS_STORAGE_BUCKET_NAME), while
# S3Storage's own __init__ reads the environment directly. Set both to the local
# MinIO the dev stack runs (``access-key``/``secret-key`` on :9000) so no test
# needs real AWS credentials; a CI or Docker run overrides these via the env.
# ---------------------------------------------------------------------------
AWS_ACCESS_KEY_ID = os.environ.get("AWS_ACCESS_KEY_ID", "access-key")
AWS_SECRET_ACCESS_KEY = os.environ.get("AWS_SECRET_ACCESS_KEY", "secret-key")
AWS_S3_ENDPOINT_URL = os.environ.get("AWS_S3_ENDPOINT_URL", "http://127.0.0.1:9000")
AWS_STORAGE_BUCKET_NAME = os.environ.get("AWS_S3_BUCKET_NAME", "uploads")
AWS_REGION = os.environ.get("AWS_REGION", "")

os.environ.setdefault("AWS_ACCESS_KEY_ID", "access-key")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "secret-key")
os.environ.setdefault("AWS_S3_ENDPOINT_URL", "http://127.0.0.1:9000")
os.environ.setdefault("AWS_S3_BUCKET_NAME", "uploads")
os.environ.setdefault("AWS_REGION", "")

# Magic-link tests mock the celery delay but the provider first checks EMAIL_HOST
# (read from the environment, not the Django setting).
os.environ.setdefault("EMAIL_HOST", "test-smtp.invalid")
