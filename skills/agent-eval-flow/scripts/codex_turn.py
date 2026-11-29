"""Project one explicitly identified turn from a native Codex rollout JSONL.

Only turn-scoped event_msg records are used. Line locators refer to the
unchanged input bytes. MCP arguments, tool outputs and file diffs remain
available in those bytes. Selected items cannot establish capture completeness.
"""
import json


def _unique_fields(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON field")
        result[key] = value
    return result


def _text_parts(item, locator):
    parts = item.get("content")
    if not isinstance(parts, list) or not parts:
        raise ValueError(f"Missing message content at {locator}")
    chunks = []
    for part in parts:
        if (not isinstance(part, dict) or part.get("type") not in ("text", "Text")
                or not isinstance(part.get("text"), str) or part.get("text_elements")):
            raise ValueError(f"Message at {locator} needs a projection for attachments or structured content")
        chunks.append(part["text"])
    text = "".join(chunks)
    if not text.strip():
        raise ValueError(f"Empty message text at {locator}")
    return text


def read_codex_turn(raw: bytes, turn_id: str) -> tuple[str, str, list[tuple[str, str, dict]], str, str]:
    """Return request, delivery, selected events, request locator and delivery locator."""
    if not isinstance(turn_id, str) or not turn_id.strip():
        raise ValueError("Specify the exact native turn_id")
    prompt = final = final_item = prompt_locator = final_locator = None
    thread_id = None
    events = []
    for number, line in enumerate(raw.split(b"\n"), start=1):
        if not line.strip():
            continue
        locator = f"line:{number}"
        try:
            record = json.loads(line.decode("utf-8-sig" if number == 1 else "utf-8"),
                                object_pairs_hook=_unique_fields)
        except ValueError as exc:
            raise ValueError(f"Malformed rollout JSON at {locator}") from exc
        if not isinstance(record, dict):
            raise ValueError(f"Expected a rollout record at {locator}")
        if record.get("type") != "event_msg":
            continue
        payload = record.get("payload")
        if not isinstance(payload, dict) or payload.get("turn_id") != turn_id:
            continue
        if payload.get("thread_id") is not None:
            if thread_id is not None and thread_id != payload["thread_id"]:
                raise ValueError(f"Turn identity appears in multiple threads at {locator}")
            thread_id = payload["thread_id"]
        kind = payload.get("type")
        if kind == "turn_aborted":
            raise ValueError(f"Selected turn was aborted at {locator}")
        if kind not in ("task_complete", "item_completed"):
            continue
        if final is not None:
            raise ValueError(f"Unexpected additional completion for the selected turn at {locator}")
        if kind == "task_complete":
            final = payload.get("last_agent_message")
            if not isinstance(final, str) or not final.strip():
                raise ValueError(f"Terminal event has no delivered text at {locator}")
            if final_item is not None and final_item != final:
                raise ValueError(f"Final AgentMessage disagrees with task_complete at {locator}")
            final_locator = locator
            events.append(("exported.message", locator, {"role": "assistant", "content": final}))
            continue
        item = payload.get("item")
        if not isinstance(item, dict) or not isinstance(item.get("type"), str):
            raise ValueError(f"Malformed completed item at {locator}")
        item_type = item["type"]
        if item_type == "UserMessage":
            if prompt is not None or events or final_item is not None:
                raise ValueError(f"Multiple requests or activity preceding the request at {locator}")
            prompt = _text_parts(item, locator)
            prompt_locator = locator
            events.append(("exported.message", locator, {"role": "user", "content": prompt}))
        elif item_type == "AgentMessage":
            if item.get("phase") == "final_answer":
                if final_item is not None:
                    raise ValueError(f"Multiple final AgentMessage items at {locator}")
                final_item = _text_parts(item, locator)
            else:
                fields = {"id": item.get("id"), "phase": item.get("phase")}
                if item.get("content"):
                    fields["content"] = _text_parts(item, locator)
                events.append(("native.agent_message", locator, fields))
        elif item_type in ("CommandExecution", "McpToolCall", "FileChange"):
            fields = {"id": item.get("id"), "status": item.get("status")}
            if item_type == "CommandExecution":
                fields.update(command=item.get("command"), exit_code=item.get("exit_code"))
            elif item_type == "McpToolCall":
                fields.update(server=item.get("server"), tool=item.get("tool"))
            elif isinstance(item.get("changes"), dict):
                fields["paths"] = list(item["changes"])
            events.append((f"native.{item_type}", locator, fields))
    if prompt_locator is None or final_locator is None:
        raise ValueError("Need one scoped UserMessage and a matching task_complete with delivered text")
    return prompt, final, events, prompt_locator, final_locator
