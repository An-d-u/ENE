from __future__ import annotations

import copy
from typing import Mapping
from .input_device_context import append_input_device_context
import requests
from .http_llm_screen import _ScreenClientMixin
from .http_llm_common import (
    DEFAULT_GENERATION_PARAMS,
    HTTPFinalRequestDescriptor,
    HTTPStructuredOneShotRequestDescriptor,
    HTTPStructuredOneShotResponse,
    LLM_RESPONSE_TUPLE,
    _normalize_generation_params,
    _post_with_safe_errors,
    _raise_for_status_with_detail,
    _thaw_transport_value,
    normalize_one_shot_usage,
)
from .response_protocol import (
    LLMRequestKind,
    OneShotGenerationResult,
    ProviderResponse,
    ResponseMode,
    ResponseStatus,
)


def _anthropic_output_schema(schema: dict) -> dict:
    """Anthropic wire에서 지원하지 않는 배열 상한만 복사본에서 제거한다."""
    copied = copy.deepcopy(schema)

    def remove_max_items(value) -> None:
        if isinstance(value, dict):
            value.pop("maxItems", None)
            for nested in value.values():
                remove_max_items(nested)
        elif isinstance(value, list):
            for nested in value:
                remove_max_items(nested)

    remove_max_items(copied)
    return copied


class AnthropicClient(_ScreenClientMixin):
    def __init__(
        self,
        *,
        api_key: str,
        model_name: str,
        endpoint: str,
        memory_manager=None,
        user_profile=None,
        ene_profile=None,
        settings=None,
        calendar_manager=None,
        mood_manager=None,
        goal_manager=None,
        generation_params: dict | None = None,
    ):
        self.api_key = api_key
        self.model_name = model_name
        self.endpoint = endpoint
        self.provider_name = "anthropic"
        self.wire_format = "anthropic"
        self.memory_manager = memory_manager
        self.user_profile = user_profile
        self.ene_profile = ene_profile
        self.settings = settings
        self.calendar_manager = calendar_manager
        self.mood_manager = mood_manager
        self.goal_manager = goal_manager
        self.generation_params = _normalize_generation_params(generation_params)
        self._history = []

    def _headers(self):
        return {
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

    def _response_output_token_cap(self) -> int:
        return 8192

    def _expanded_output_token_budget(self, current: object) -> int:
        try:
            current_tokens = max(0, int(current or 0))
        except (TypeError, ValueError):
            current_tokens = 0
        cap = self._response_output_token_cap()
        if current_tokens <= 0:
            return cap
        if current_tokens >= cap:
            return current_tokens
        return min(cap, max(current_tokens + 512, current_tokens * 2))

    @staticmethod
    def _response_text(data: dict) -> str:
        text_parts = [
            part.get("text", "")
            for part in data.get("content", [])
            if isinstance(part, dict) and part.get("type") == "text"
        ]
        return "\n".join(text_parts).strip()

    def _provider_response_from_data(
        self,
        data: dict,
        request_descriptor: HTTPFinalRequestDescriptor,
    ) -> ProviderResponse:
        carrier = self._response_text(data)
        stop_reason = str(data.get("stop_reason", "") or "").strip().lower()
        if stop_reason == "refusal":
            status = ResponseStatus.REFUSAL
        elif stop_reason == "max_tokens":
            status = ResponseStatus.INCOMPLETE
        elif stop_reason not in {"", "end_turn", "stop_sequence"}:
            status = ResponseStatus.INCOMPLETE
        elif carrier:
            status = ResponseStatus.COMPLETE
        else:
            status = ResponseStatus.EMPTY
        return ProviderResponse(
            carrier=carrier,
            status=status,
            mode=request_descriptor.attempt.mode,
            finish_reason=stop_reason,
        )

    def _request_anthropic_life_record(
        self,
        descriptor: HTTPStructuredOneShotRequestDescriptor,
    ) -> HTTPStructuredOneShotResponse:
        request = descriptor.request
        generation_params = _thaw_transport_value(request.generation_params)
        schema = _thaw_transport_value(request.schema)
        headers = _thaw_transport_value(descriptor.headers)
        payload = {
            "model": descriptor.profile.model,
            "max_tokens": max(
                1,
                generation_params["max_tokens"]
                or DEFAULT_GENERATION_PARAMS["max_tokens"],
            ),
            "system": request.system_instruction,
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "text", "text": request.prompt}],
                }
            ],
        }
        if descriptor.response_mode is ResponseMode.JSON_SCHEMA:
            payload["output_config"] = {
                "format": {
                    "type": "json_schema",
                    "schema": _anthropic_output_schema(schema),
                }
            }
        response = _post_with_safe_errors(
            descriptor.profile.provider,
            descriptor.profile.endpoint,
            requests.post,
            headers=headers,
            json=payload,
            timeout=descriptor.timeout_seconds,
        )
        _raise_for_status_with_detail(response, descriptor.profile.provider)
        data = response.json()
        text = self._response_text(data)
        stop_reason = str(data.get("stop_reason", "") or "").strip().lower()
        if stop_reason == "refusal":
            status = ResponseStatus.REFUSAL
        elif stop_reason == "max_tokens":
            status = ResponseStatus.INCOMPLETE
        elif stop_reason not in {"", "end_turn", "stop_sequence"}:
            status = ResponseStatus.INCOMPLETE
        elif text:
            status = ResponseStatus.COMPLETE
        else:
            status = ResponseStatus.EMPTY
        return HTTPStructuredOneShotResponse(
            text=text,
            status=status,
            finish_reason=stop_reason,
            usage=normalize_one_shot_usage(
                data.get("usage"),
                input_key="input_tokens",
                output_key="output_tokens",
            ),
        )

    async def generate_life_record_once(
        self,
        prompt: str,
    ) -> OneShotGenerationResult:
        """Anthropic output_config JSON schema로 생활 기록을 한 번 생성한다."""
        return await self._generate_life_record_once(
            prompt,
            self._request_anthropic_life_record,
        )

    def _request_anthropic(
        self,
        user_content_blocks: list[dict],
        include_sub_prompt: bool = True,
        *,
        request_descriptor: HTTPFinalRequestDescriptor | None = None,
    ) -> str | ProviderResponse:
        context = (
            request_descriptor.context
            if request_descriptor is not None
            else self._build_request_context(
                user_content_blocks,
                provider_format="anthropic",
                request_kind=LLMRequestKind.FINAL_REPLY,
                include_sub_prompt=include_sub_prompt,
            )
        )
        generation_params = dict(context.generation_params)
        if (
            request_descriptor is not None
            and request_descriptor.attempt.expand_output_budget
        ):
            generation_params["max_tokens"] = self._expanded_output_token_budget(
                generation_params.get("max_tokens")
            )
        messages = []
        for h in context.history:
            role = h.get("role", "user")
            content = h.get("content", "")
            messages.append({"role": role, "content": self._to_anthropic_blocks_from_history(content)})
        current_content = context.user_content
        if not isinstance(current_content, list):
            current_content = [{"type": "text", "text": str(current_content)}]
        messages.append({"role": "user", "content": current_content})
        payload = {
            "model": self.model_name,
            "max_tokens": max(1, generation_params["max_tokens"] or DEFAULT_GENERATION_PARAMS["max_tokens"]),
            "system": context.system_prompt,
            "messages": messages,
        }
        if (
            request_descriptor is not None
            and request_descriptor.attempt.mode is ResponseMode.JSON_SCHEMA
            and context.request_kind is LLMRequestKind.FINAL_REPLY
            and request_descriptor.schema is not None
        ):
            payload["output_config"] = {
                "format": {
                    "type": "json_schema",
                    "schema": request_descriptor.schema,
                }
            }
        timeout = request_descriptor.timeout_seconds if request_descriptor is not None else 60
        response = _post_with_safe_errors(
            self.provider_name, self.endpoint, requests.post,
            request_descriptor=request_descriptor,
            headers=self._headers(), json=payload, timeout=timeout,
        )
        _raise_for_status_with_detail(response, self.provider_name)
        data = response.json()
        if request_descriptor is None:
            return self._response_text(data)
        return self._provider_response_from_data(data, request_descriptor)

    def _request_one_shot_raw(
        self,
        message: str,
        *,
        request_kind: LLMRequestKind,
        include_sub_prompt: bool = True,
        search_decision_usage=None,
    ) -> str:
        context = self._build_request_context(
            message,
            provider_format="anthropic_one_shot",
            request_kind=request_kind,
            include_sub_prompt=include_sub_prompt,
            include_history=False,
            web_search_decision=search_decision_usage is not None,
        )
        payload = {
            "model": self.model_name,
            "max_tokens": max(1, context.generation_params["max_tokens"] or DEFAULT_GENERATION_PARAMS["max_tokens"]),
            "system": context.system_prompt,
            "messages": [{"role": "user", "content": [{"type": "text", "text": str(context.user_content)}]}],
        }
        if search_decision_usage is not None:
            payload["temperature"] = 0
        response = _post_with_safe_errors(self.provider_name, self.endpoint, requests.post, headers=self._headers(), json=payload, timeout=60)
        _raise_for_status_with_detail(response, self.provider_name)
        data = self._one_shot_response_data(response, search_decision_usage)
        text_parts = [p.get("text", "") for p in data.get("content", []) if p.get("type") == "text"]
        return "\n".join(text_parts).strip()

    async def send_message_with_memory(
        self,
        message: str,
        memory_search_text: str | None = None,
        latest_user_message: str | None = None,
        recent_memory_context: str | None = None,
        head_pat_count_before_message: int | None = None,
        progress_callback=None,
        include_life_record_context: bool = False,
        *,
        recent_memory_messages: list[dict] | None = None,
        memory_request_id: str | None = None,
        mood_event_context: Mapping[str, str] | None = None,
        request_device: str | None = None,
    ) -> LLM_RESPONSE_TUPLE:
        enhanced, turn = await self._build_searchable_message(
            message,
            memory_search_text=memory_search_text,
            latest_user_message=latest_user_message,
            recent_memory_context=recent_memory_context,
            recent_memory_messages=recent_memory_messages,
            memory_request_id=memory_request_id,
            head_pat_count_before_message=head_pat_count_before_message,
            include_life_record_context=include_life_record_context,
            progress_callback=progress_callback,
        )
        return self.send_message(
            enhanced,
            history_user_content=message,
            **({"_web_search": turn} if turn else {}),
            **({"request_device": request_device} if request_device is not None else {}),
            mood_event_context=mood_event_context,
        )

    async def send_message_with_images(
        self,
        message: str,
        images_data: list,
        memory_search_text: str | None = None,
        latest_user_message: str | None = None,
        recent_memory_context: str | None = None,
        head_pat_count_before_message: int | None = None,
        progress_callback=None,
        include_life_record_context: bool = False,
        *,
        recent_memory_messages: list[dict] | None = None,
        memory_request_id: str | None = None,
        mood_event_context: Mapping[str, str] | None = None,
        request_device: str | None = None,
    ) -> LLM_RESPONSE_TUPLE:
        enhanced, turn = await self._build_searchable_message(
            message,
            memory_search_text=memory_search_text,
            latest_user_message=latest_user_message,
            recent_memory_context=recent_memory_context,
            recent_memory_messages=recent_memory_messages,
            memory_request_id=memory_request_id,
            head_pat_count_before_message=head_pat_count_before_message,
            include_life_record_context=include_life_record_context,
            progress_callback=progress_callback,
        )
        enhanced = append_input_device_context(enhanced, request_device, self._prompt_language())
        blocks = [{"type": "text", "text": enhanced}]
        history_blocks = [{"type": "text", "text": message}]
        for img in images_data or []:
            data_url = img.get("dataUrl", "")
            if not data_url or "," not in data_url:
                continue
            header, b64_data = data_url.split(",", 1)
            media_type = "image/png"
            if ":" in header and ";" in header:
                media_type = header.split(":", 1)[1].split(";", 1)[0]
            blocks.append(
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": media_type, "data": b64_data},
                }
            )
            history_blocks.append(
                {
                    "type": "image",
                    "source": {"type": "base64", "media_type": media_type, "data": b64_data},
                }
            )
        return self._execute_final_response(
            lambda descriptor: self._request_anthropic(
                descriptor.context.user_content,
                request_descriptor=descriptor,
            ),
            user_content=blocks,
            history_user_content=history_blocks,
            provider_format=self.wire_format,
            web_search=turn,
            mood_event_context=mood_event_context,
        )

    def send_message(
        self,
        message: str,
        history_user_content: str | None = None,
        *,
        mood_event_context: Mapping[str, str] | None = None,
        request_device: str | None = None,
        _web_search=None,
    ) -> LLM_RESPONSE_TUPLE:
        request_message, _web_search = self._direct_search(message, history_user_content, _web_search)
        request_message = append_input_device_context(request_message, request_device, self._prompt_language())
        return self._execute_final_response(
            lambda descriptor: self._request_anthropic(
                descriptor.context.user_content,
                request_descriptor=descriptor,
            ),
            user_content=[{"type": "text", "text": request_message}],
            history_user_content=(
                history_user_content if history_user_content is not None else message
            ),
            provider_format=self.wire_format,
            web_search=_web_search,
            mood_event_context=mood_event_context,
        )

    async def summarize_conversation(
        self,
        messages: list,
        loaded_topic_memory_context: str = "",
    ) -> tuple[str, list[str], list[str], dict, list]:
        return self._summarize_conversation_from_messages(
            messages,
            loaded_topic_memory_context=loaded_topic_memory_context,
        )
