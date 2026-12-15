# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python imports
import os
import uuid

# Django imports
from django.conf import settings

# Third party imports
import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from urllib.parse import quote

# Module imports
from plane.utils.exception_logger import log_exception
from storages.backends.s3boto3 import S3Boto3Storage


class StorageUnavailable(Exception):
    """The object store could not be reached for a server-side read or write.

    Raised instead of hanging (and instead of swallowing the failure as a
    missing object), so callers can return a clear 502 with a message.
    """


class S3Storage(S3Boto3Storage):
    # FileField uploads send no canned ACL: an object keeps the bucket's default access
    # and is read through presigned URLs. Takes precedence over AWS_DEFAULT_ACL.
    default_acl = None

    def url(self, name, parameters=None, expire=None, http_method=None):
        return name

    """S3 storage class to generate presigned URLs for S3 objects"""

    def __init__(self, request=None):
        # Let django-storages set up its own state (location, bucket_name, ...) so
        # this class also works as the default FileField storage.
        super().__init__()
        # Get the AWS credentials and bucket name from the environment
        self.aws_access_key_id = os.environ.get("AWS_ACCESS_KEY_ID")
        # Use the AWS_SECRET_ACCESS_KEY environment variable for the secret key
        self.aws_secret_access_key = os.environ.get("AWS_SECRET_ACCESS_KEY")
        # Use the AWS_S3_BUCKET_NAME environment variable for the bucket name
        self.aws_storage_bucket_name = os.environ.get("AWS_S3_BUCKET_NAME")
        # Use the AWS_REGION environment variable for the region
        self.aws_region = os.environ.get("AWS_REGION")
        # Use the AWS_S3_ENDPOINT_URL environment variable for the endpoint URL
        self.aws_s3_endpoint_url = os.environ.get("AWS_S3_ENDPOINT_URL") or os.environ.get("MINIO_ENDPOINT_URL")
        # Use the SIGNED_URL_EXPIRATION environment variable for the expiration time (default: 3600 seconds)
        self.signed_url_expiration = int(os.environ.get("SIGNED_URL_EXPIRATION", "3600"))

        credentials = {
            "aws_access_key_id": self.aws_access_key_id,
            "aws_secret_access_key": self.aws_secret_access_key,
            "region_name": self.aws_region,
        }

        # Presign endpoint. Browser-facing presigned URLs must point at the
        # public host when MinIO sits behind the reverse proxy, so this client's
        # endpoint is request.get_host(). Presigning is a local signing operation
        # (no network), so this client never makes a request and needs no timeouts.
        if os.environ.get("USE_MINIO") == "1":
            use_ssl = os.environ.get("MINIO_ENDPOINT_SSL") == "1"
            endpoint_protocol = "https" if use_ssl else (request.scheme if request else "http")
            presign_endpoint = (
                f"{endpoint_protocol}://{request.get_host()}" if request else self.aws_s3_endpoint_url
            )
        else:
            presign_endpoint = self.aws_s3_endpoint_url

        self.s3_client = boto3.client(
            "s3",
            **credentials,
            endpoint_url=presign_endpoint,
            config=Config(signature_version="s3v4"),
        )

        # Server-side reads/writes must use the internal endpoint (e.g. the minio
        # service) — never request.get_host(), which the api container cannot
        # reach — and fail fast instead of hanging on an unreachable store.
        self._internal_client = boto3.client(
            "s3",
            **credentials,
            endpoint_url=self.aws_s3_endpoint_url,
            config=Config(
                signature_version="s3v4",
                connect_timeout=3,
                read_timeout=15,
                retries={"max_attempts": 0, "mode": "standard"},
            ),
        )

    def generate_presigned_post(self, object_name, file_type, file_size, expiration=None):
        """Generate a presigned URL to upload an S3 object"""
        if expiration is None:
            expiration = self.signed_url_expiration
        fields = {"Content-Type": file_type}

        conditions = [
            {"bucket": self.aws_storage_bucket_name},
            ["content-length-range", 1, file_size],
            {"Content-Type": file_type},
        ]

        # Add condition for the object name (key)
        if object_name.startswith("${filename}"):
            conditions.append(["starts-with", "$key", object_name[: -len("${filename}")]])
        else:
            fields["key"] = object_name
            conditions.append({"key": object_name})

        # Generate the presigned POST URL
        try:
            # Generate a presigned URL for the S3 object
            response = self.s3_client.generate_presigned_post(
                Bucket=self.aws_storage_bucket_name,
                Key=object_name,
                Fields=fields,
                Conditions=conditions,
                ExpiresIn=expiration,
            )
        # Handle errors
        except ClientError as e:
            print(f"Error generating presigned POST URL: {e}")
            return None

        return response

    def _get_content_disposition(self, disposition, filename=None):
        """Helper method to generate Content-Disposition header value"""
        # Asset names are client-editable; use only a non-empty string, else a random name.
        if not isinstance(filename, str) or not filename:
            filename = uuid.uuid4().hex

        # Encode the filename to handle special characters
        encoded_filename = quote(filename)
        return f"{disposition}; filename*=UTF-8''{encoded_filename}"

    def generate_presigned_url(
        self,
        object_name,
        expiration=None,
        http_method="GET",
        disposition="inline",
        filename=None,
        content_type=None,
    ):
        """Generate a presigned URL to share an S3 object.

        Inline is honoured only when ``content_type`` is in ``INLINE_SAFE_MIME_TYPES``,
        and that type is then pinned as the response Content-Type, whatever the stored
        object's own type is. Anything else, including SVG and HTML, or a missing type,
        is served as an attachment.
        """
        if expiration is None:
            expiration = self.signed_url_expiration
        params = {"Bucket": self.aws_storage_bucket_name, "Key": str(object_name)}
        content_type = content_type.split(";")[0].strip().lower() if isinstance(content_type, str) else ""
        if disposition == "inline" and content_type in settings.INLINE_SAFE_MIME_TYPES:
            params["ResponseContentType"] = content_type
        else:
            disposition = "attachment"
        params["ResponseContentDisposition"] = self._get_content_disposition(disposition, filename)
        try:
            response = self.s3_client.generate_presigned_url(
                "get_object",
                Params=params,
                ExpiresIn=expiration,
                HttpMethod=http_method,
            )
        except ClientError as e:
            log_exception(e)
            return None

        # The response contains the presigned URL
        return response

    def get_object_content(self, object_name, max_bytes=5 * 1024 * 1024):
        """Read an object's bytes for text preview.

        Returns ``bytes`` (capped to ``max_bytes``). A missing object returns
        ``None``; an unreachable store raises ``StorageUnavailable`` so the
        caller can return a clear 502 instead of hanging.
        """
        try:
            response = self._internal_client.get_object(Bucket=self.aws_storage_bucket_name, Key=object_name)
            body = response.get("Body")
            if body is None:
                return None
            return body.read(max_bytes + 1)[:max_bytes]
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in ("404", "NoSuchKey"):
                return None
            log_exception(e)
            raise StorageUnavailable(str(e)) from e
        except Exception as e:
            log_exception(e)
            raise StorageUnavailable(e.__class__.__name__) from e

    def get_object_metadata(self, object_name):
        """Get the metadata for an S3 object"""
        try:
            response = self._internal_client.head_object(Bucket=self.aws_storage_bucket_name, Key=object_name)
        except ClientError as e:
            # A missing object (upload never completed) is expected, not an error
            if e.response.get("Error", {}).get("Code") not in ("404", "NoSuchKey"):
                log_exception(e)
            return None

        return {
            "ContentType": response.get("ContentType"),
            "ContentLength": response.get("ContentLength"),
            "LastModified": (response.get("LastModified").isoformat() if response.get("LastModified") else None),
            "ETag": response.get("ETag"),
            "Metadata": response.get("Metadata", {}),
        }

    def copy_object(self, object_name, new_object_name):
        """Copy an S3 object to a new location"""
        try:
            response = self._internal_client.copy_object(
                Bucket=self.aws_storage_bucket_name,
                CopySource={"Bucket": self.aws_storage_bucket_name, "Key": object_name},
                Key=new_object_name,
            )
        except ClientError as e:
            log_exception(e)
            return None

        return response

    def upload_file(
        self,
        file_obj,
        object_name: str,
        content_type: str = None,
        extra_args: dict = {},
    ) -> bool:
        """Upload a file directly to S3"""
        try:
            if content_type:
                extra_args["ContentType"] = content_type

            self._internal_client.upload_fileobj(
                file_obj,
                self.aws_storage_bucket_name,
                object_name,
                ExtraArgs=extra_args,
            )
            return True
        except ClientError as e:
            log_exception(e)
            return False

    def delete_files(self, object_names):
        """Delete an S3 object"""
        try:
            self._internal_client.delete_objects(
                Bucket=self.aws_storage_bucket_name,
                Delete={"Objects": [{"Key": object_name} for object_name in object_names]},
            )
            return True
        except ClientError as e:
            log_exception(e)
            return False
