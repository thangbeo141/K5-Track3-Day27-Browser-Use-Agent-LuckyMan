"""Apply a local rule before asking a model to plan the next action."""
from __future__ import annotations

from typing import Any, Callable, Mapping

from harness.agent.room_steps import plan_room_step
from harness.runtime.types import Snapshot, StepContext


def _valid(action: Any, snapshot: Snapshot, route: Mapping[str, Any]) -> bool:
    if not isinstance(action, Mapping):
        return False
    kind = action.get("type")
    if kind in ("click_ref", "fill_ref", "select_ref", "check_ref"):
        candidates = [r for r in snapshot.get("refs", []) if r.get("opacity", 1.0) >= 0.05]
        if action.get("ref"):
            candidates = [r for r in candidates if r.get("ref") == action["ref"]]
        else:
            candidates = [r for r in candidates if action.get("name") == r.get("name")
                          and (not action.get("role") or action["role"] == r.get("role"))
                          and (not action.get("region") or action["region"] == r.get("region"))]
        return len(candidates) == 1 and (kind not in ("fill_ref", "select_ref") or isinstance(action.get("value"), str))
    if kind == "visual_triage_shelf":
        return bool(route.get("use_visual_decision"))
    if kind == "set_lock_wheels":
        code = str(action.get("code", ""))
        return len(code) == 3 and code.isascii() and code.isdigit()
    return kind in ("request_handoff", "handoff", "wait", "done", "read_orders", "upgrade_model")


def run_agent_step(
    snapshot: Snapshot, route: Mapping[str, Any], ctx: StepContext,
    llm_tools: Mapping[str, Callable[..., Any]],
) -> dict[str, Any] | None:
    otp = next((r for r in snapshot.get("refs", [])
                if r.get("autocomplete") == "one-time-code" and r.get("opacity", 1.0) >= 0.05), None)
    if otp:
        return {"type": "request_handoff", "ref": otp["ref"], "reason": "Owner must complete OTP authentication"}
    planned = plan_room_step(snapshot, route, ctx)
    if planned is not None:
        return planned
    system = llm_tools["compose_system_prompt"](route.get("context_id"))
    prompt = str(ctx.get("compressed_prompt") or "")
    for attempt in range(2):
        response = llm_tools["call_chat"](
            system_prompt=system, user_text=prompt,
            model=str(route.get("model") or ""),
            reasoning_effort=str(route.get("reasoning_effort") or "default"),
            max_output_tokens=route.get("max_output_tokens"),
            temperature=route.get("temperature"),
            send_image=bool(route.get("send_image") and not route.get("use_visual_decision")),
        )
        action = response.get("parsed") if isinstance(response, Mapping) else None
        if _valid(action, snapshot, route):
            return dict(action)
        if attempt == 0:
            prompt += "\nPrevious response was invalid JSON, had missing fields, or targeted a stale/ambiguous ref. Return one valid action using ONLY current visible refs and exact region. No action has been executed."
    return {"type": "wait", "reason": "Two invalid plans; observe again before acting"}
