"""현재 요청에만 쓰는 HTTP 공급자별 로컬 웹검색 함수 선언과 결과 전달."""

from __future__ import annotations

from copy import deepcopy

from .tool_calling import WEB_SEARCH_FUNCTION, WebSearchTurn, build_web_search_status_block


def declare_search_tool(payload: dict, wire_format: str) -> None:
    function = deepcopy(WEB_SEARCH_FUNCTION)
    if wire_format == "anthropic":
        function["input_schema"] = function.pop("parameters")
        payload.update(tools=[function], tool_choice={"type": "auto", "disable_parallel_tool_use": True})
    elif wire_format in ("openai_chat", "openai_responses"):
        tool = {"type": "function", "function": function} if wire_format == "openai_chat" else {"type": "function", **function}
        payload.update(tools=[tool], tool_choice="auto", parallel_tool_calls=False)
        if wire_format == "openai_responses" and payload.get("store") is False:
            payload["include"] = list(dict.fromkeys([*(payload.get("include") or []), "reasoning.encrypted_content"]))
    else:
        raise ValueError(f"지원하지 않는 웹검색 함수 형식: {wire_format}")


def _returned_calls(data: dict, wire: str):
    if not isinstance(data, dict):
        return None
    if wire == "openai_chat":
        choices = data.get("choices")
        choice = choices[0] if isinstance(choices, list) and choices else None
        if not isinstance(choice, dict) or choice.get("finish_reason") not in (None, "stop", "tool_calls"):
            return None
        msg = choice.get("message")
        if not isinstance(msg, dict) or msg.get("role", "assistant") != "assistant" or msg.get("refusal"):
            return None
        blocks = msg.get("tool_calls")
        if not isinstance(blocks, list) or not all(isinstance(b, dict) and b.get("type") == "function"
                                                   and isinstance(b.get("function"), dict) for b in blocks):
            return None
        calls = [(b.get("id"), b["function"].get("name"), b["function"].get("arguments")) for b in blocks]
        assistant = [{"role": "assistant", **{k: msg[k] for k in
                      ("content", "tool_calls", "reasoning", "reasoning_details", "reasoning_content") if k in msg}}]
    elif wire == "openai_responses":
        assistant = data.get("output")
        if data.get("status") not in (None, "completed") or not isinstance(assistant, list):
            return None
        for item in assistant:
            if not isinstance(item, dict) or item.get("status") not in (None, "completed"):
                return None
            if item.get("type") == "message":
                blocks = item.get("content")
                if not isinstance(blocks, list) or any(not isinstance(b, dict) or b.get("type") == "refusal" for b in blocks):
                    return None
        calls = [(b.get("call_id"), b.get("name"), b.get("arguments"))
                 for b in assistant if b.get("type") == "function_call"]
    elif wire == "anthropic":
        blocks = data.get("content")
        if data.get("stop_reason") != "tool_use" or not isinstance(blocks, list) or not all(isinstance(b, dict) for b in blocks):
            return None
        # 서명된 thinking 블록도 공급자가 보낸 순서와 내용 그대로 되돌려준다.
        assistant = [{"role": "assistant", "content": blocks}]
        calls = [(b.get("id"), b.get("name"), b.get("input")) for b in blocks if b.get("type") == "tool_use"]
    else:
        return None
    if not all(isinstance(v, str) and v.strip() for call_id, name, _ in calls for v in (call_id, name)):
        return None
    if len({c[0] for c in calls}) != len(calls) or not any(name == WEB_SEARCH_FUNCTION["name"] for _, name, _ in calls):
        return None
    return assistant, calls


def has_search_call(response_data: dict, wire_format: str) -> bool:
    return _returned_calls(response_data, wire_format) is not None


def search_continuation(primary_payload: dict, response_data: dict, wire_format: str, turn: WebSearchTurn, *, can_search=None) -> dict | None:
    returned = _returned_calls(response_data, wire_format)
    if returned is None:
        return None
    assistant, calls = returned
    key = "input" if wire_format == "openai_responses" else "messages"
    excluded = {"tools", "tool_choice", "parallel_tool_calls", "previous_response_id"}
    payload = {k: v for k, v in primary_payload.items() if k not in excluded}
    messages = [*primary_payload[key], *assistant]
    results = []
    searched = False
    for call_id, name, args in calls:
        if name == WEB_SEARCH_FUNCTION["name"] and not searched:
            searched = True
            text = turn.execute(args, can_search=can_search)
        else:
            reason = "search_round_limit" if name == WEB_SEARCH_FUNCTION["name"] else "unsupported_tool"
            text = build_web_search_status_block(performed=False, reason=reason)
        if wire_format == "openai_chat":
            messages.append({"role": "tool", "tool_call_id": call_id, "content": text})
        elif wire_format == "openai_responses":
            messages.append({"type": "function_call_output", "call_id": call_id, "output": text})
        else:
            results.append({"type": "tool_result", "tool_use_id": call_id, "content": text})
    if results:
        messages.append({"role": "user", "content": results})
    payload[key] = messages
    return payload


def prepend_user_search_context(message: dict, wire_format: str, context: str) -> dict:
    if not context:
        return message
    if wire_format == "google_cloud":
        return {**message, "parts": [{"text": context}, *message["parts"]]}
    content = message.get("content")
    if isinstance(content, list):
        kind = "input_text" if wire_format == "openai_responses" else "text"
        content = [{"type": kind, "text": context}, *content]
    else:
        content = f"{context}\n\n{content or ''}"
    return {**message, "content": content}


def prepend_search_context(payload: dict, wire_format: str, context: str) -> None:
    if not context:
        return
    key = "input" if wire_format == "openai_responses" else "messages"
    messages = list(payload[key])
    for i in reversed(range(len(messages))):
        if messages[i].get("role") == "user":
            messages[i] = prepend_user_search_context(messages[i], wire_format, context)
            payload[key] = messages
            return
