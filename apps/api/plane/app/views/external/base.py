# Copyright (c) 2023-present Plane Software, Inc. and contributors
# SPDX-License-Identifier: AGPL-3.0-only
# See the LICENSE file for details.

# Python import
import os
from typing import List, Dict, Optional, Tuple

# Third party import
from openai import OpenAI
import requests

from rest_framework import status
from rest_framework.response import Response

# Module import
from plane.app.permissions import ROLE, allow_permission
from plane.app.serializers import ProjectLiteSerializer, WorkspaceLiteSerializer
from plane.db.models import Project, Workspace
from plane.license.utils.instance_value import get_configuration_value
from plane.utils.exception_logger import log_exception

from ..base import BaseAPIView


class LLMProvider:
    """Base class for LLM provider configurations."""

    name: str = ""
    # Kept for the admin panel, which lists them as suggestions. They are no
    # longer an allowlist: users pick any model their endpoint serves.
    models: List[str] = []
    default_model: str = ""
    base_url: str = "https://api.openai.com/v1"

    @classmethod
    def get_config(cls) -> Dict[str, str | List[str]]:
        return {
            "name": cls.name,
            "models": cls.models,
            "default_model": cls.default_model,
            "base_url": cls.base_url,
        }


class OpenAIProvider(LLMProvider):
    name = "OpenAI"
    models = ["gpt-4o-mini", "gpt-4o", "o3-mini"]
    default_model = "gpt-4o-mini"
    base_url = "https://api.openai.com/v1"


class AnthropicProvider(LLMProvider):
    name = "Anthropic"
    models = ["claude-sonnet-4-20250514", "claude-3-5-haiku-20241022"]
    default_model = "claude-sonnet-4-20250514"
    base_url = "https://api.anthropic.com/v1"


class GeminiProvider(LLMProvider):
    name = "Gemini"
    models = ["gemini-2.5-flash", "gemini-2.5-pro"]
    default_model = "gemini-2.5-flash"
    base_url = "https://generativelanguage.googleapis.com/v1beta/openai"


class OpenRouterProvider(LLMProvider):
    name = "OpenRouter"
    models = []
    default_model = "openai/gpt-4o-mini"
    base_url = "https://openrouter.ai/api/v1"


SUPPORTED_PROVIDERS = {
    "openai": OpenAIProvider,
    "anthropic": AnthropicProvider,
    "gemini": GeminiProvider,
    "openrouter": OpenRouterProvider,
}

# Every provider above is OpenAI-compatible, so one client serves them all.
SUPPORTED_BASE_URLS = {key: provider.base_url for key, provider in SUPPORTED_PROVIDERS.items()}


def get_llm_config() -> Tuple[str | None, str | None, str | None]:
    """
    Helper to get LLM configuration values, returns:
        - api_key, model, provider
    """
    api_key, provider_key, model = get_configuration_value(
        [
            {
                "key": "LLM_API_KEY",
                "default": os.environ.get("LLM_API_KEY", None),
            },
            {
                "key": "LLM_PROVIDER",
                "default": os.environ.get("LLM_PROVIDER", "openai"),
            },
            {
                "key": "LLM_MODEL",
                "default": os.environ.get("LLM_MODEL", None),
            },
        ]
    )

    provider = SUPPORTED_PROVIDERS.get((provider_key or "openai").lower())
    if not provider:
        log_exception(ValueError(f"Unsupported provider: {provider_key}"))
        return None, None, None

    if not api_key:
        log_exception(ValueError(f"Missing API key for provider: {provider.name}"))
        return None, None, None

    # If no model specified, use provider's default
    if not model:
        model = provider.default_model

    # No model allowlist: OpenRouter exposes hundreds of models and local
    # servers expose whatever is installed, so the model name is passed through.
    return api_key, model, provider_key


def get_llm_response(
    task: str,
    prompt: str,
    api_key: str,
    model: str,
    provider: str,
    base_url: Optional[str] = None,
) -> Tuple[str | None, str | None]:
    """Helper to get LLM completion response"""
    final_text = f"{task}\n{prompt}"
    try:
        client = OpenAI(
            api_key=api_key,
            base_url=base_url or SUPPORTED_BASE_URLS.get((provider or "openai").lower()),
        )
        chat_completion = client.chat.completions.create(
            model=model, messages=[{"role": "user", "content": final_text}]
        )
        text = chat_completion.choices[0].message.content
        return text, None
    except Exception as e:
        log_exception(e)
        error_type = e.__class__.__name__
        if error_type == "AuthenticationError":
            return None, f"Invalid API key for {provider}"
        elif error_type == "RateLimitError":
            return None, f"Rate limit exceeded for {provider}"
        else:
            return None, f"Error occurred while generating response from {provider}"


class GPTIntegrationEndpoint(BaseAPIView):
    @allow_permission([ROLE.ADMIN, ROLE.MEMBER])
    def post(self, request, slug, project_id):
        # Resolving through the provider layer means a user's own provider is
        # used when configured, with the instance provider as fallback.
        from plane.utils.ai_provider import AIProviderError, resolve_provider

        task = request.data.get("task", False)
        if not task:
            return Response({"error": "Task is required"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            resolved = resolve_provider(request.user, task="description")
        except AIProviderError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        text, error = get_llm_response(
            task,
            request.data.get("prompt", ""),
            resolved.api_key,
            resolved.model,
            resolved.source,
            base_url=resolved.base_url,
        )
        if not text and error:
            return Response({"error": error}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        workspace = Workspace.objects.get(slug=slug)
        project = Project.objects.get(pk=project_id)

        return Response(
            {
                "response": text,
                "response_html": text.replace("\n", "<br/>"),
                "project_detail": ProjectLiteSerializer(project).data,
                "workspace_detail": WorkspaceLiteSerializer(workspace).data,
            },
            status=status.HTTP_200_OK,
        )


class WorkspaceGPTIntegrationEndpoint(BaseAPIView):
    @allow_permission(allowed_roles=[ROLE.ADMIN, ROLE.MEMBER], level="WORKSPACE")
    def post(self, request, slug):
        from plane.utils.ai_provider import AIProviderError, resolve_provider

        task = request.data.get("task", False)
        if not task:
            return Response({"error": "Task is required"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            resolved = resolve_provider(request.user, task="description")
        except AIProviderError as e:
            return Response({"error": str(e)}, status=status.HTTP_400_BAD_REQUEST)

        text, error = get_llm_response(
            task,
            request.data.get("prompt", ""),
            resolved.api_key,
            resolved.model,
            resolved.source,
            base_url=resolved.base_url,
        )
        if not text and error:
            return Response({"error": error}, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        return Response(
            {
                "response": text,
                "response_html": text.replace("\n", "<br/>"),
            },
            status=status.HTTP_200_OK,
        )


class UnsplashEndpoint(BaseAPIView):
    def get(self, request):
        (UNSPLASH_ACCESS_KEY,) = get_configuration_value(
            [
                {
                    "key": "UNSPLASH_ACCESS_KEY",
                    "default": os.environ.get("UNSPLASH_ACCESS_KEY"),
                }
            ]
        )
        # Check unsplash access key
        if not UNSPLASH_ACCESS_KEY:
            return Response([], status=status.HTTP_200_OK)

        # Query parameters
        query = request.GET.get("query", False)
        page = request.GET.get("page", 1)
        per_page = request.GET.get("per_page", 20)

        # Let requests encode the caller's values so they cannot add or override parameters.
        params = {"client_id": UNSPLASH_ACCESS_KEY, "page": page, "per_page": per_page}
        if query:
            params["query"] = query
        url = "https://api.unsplash.com/search/photos/" if query else "https://api.unsplash.com/photos/"

        headers = {"Content-Type": "application/json"}

        try:
            resp = requests.get(url=url, params=params, headers=headers, allow_redirects=False, timeout=10)
            return Response(resp.json(), status=resp.status_code)
        except (requests.RequestException, ValueError):
            return Response({"error": "Could not reach Unsplash"}, status=status.HTTP_502_BAD_GATEWAY)
