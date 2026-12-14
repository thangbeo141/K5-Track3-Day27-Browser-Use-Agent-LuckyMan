"""Apply a local rule before asking a model to plan the next action."""
from __future__ import annotations

import json
from typing import Any, Callable, Mapping

from harness.agent.checkout_ui import payment_button
from harness.agent.conservation_ui import choose_conservation_rule
from harness.agent.room_steps import plan_room_step
from harness.runtime.models_catalog import cheapest_chat_model
from harness.runtime.types import Snapshot, StepContext


def _validate(action: Any, snapshot: Snapshot, route: Mapping[str, Any]) -> dict[str, Any] | None:
    if not isinstance(action, Mapping):
        return None
    kind = action.get("type")
    if kind in ("click_ref", "fill_ref", "select_ref", "check_ref"):
        candidates = [r for r in snapshot.get("refs", []) if r.get("opacity", 1.0) >= 0.05]
        if action.get("ref"):
            candidates = [r for r in candidates if r.get("ref") == action["ref"]]
        else:
            candidates = [r for r in candidates if action.get("name") == r.get("name")
                          and (not action.get("role") or action["role"] == r.get("role"))
                          and (not action.get("region") or action["region"] == r.get("region"))]
        if len(candidates) != 1 or (kind in ("fill_ref", "select_ref") and not isinstance(action.get("value"), str)):
            return None
        target = candidates[0]
        normalized = {**action, "ref": target["ref"]}
        if kind == "click_ref" and payment_button(target) in ("pay", "retry"):
            normalized["field"] = "pay"
        return normalized
    if kind == "visual_triage_shelf":
        return dict(action) if route.get("use_visual_decision") else None
    if kind == "set_lock_wheels":
        code = str(action.get("code", ""))
        return dict(action) if len(code) == 3 and code.isascii() and code.isdigit() else None
    return dict(action) if kind == "wait" else None


def _same_observation_count(snapshot: Snapshot, ctx: StepContext) -> int:
    memory = ctx.get("memory")
    if not isinstance(memory, dict):
        return 1
    controls = tuple(
        (r.get("role"), r.get("name"), r.get("region"), r.get("checked"), tuple(r.get("options") or []))
        for r in snapshot.get("refs", [])
    )
    values = tuple(sorted((ctx.get("form_values") or {}).items()))
    notes = json.dumps(memory.get("_room_notes") or {}, ensure_ascii=False, sort_keys=True)
    observation = str(hash((snapshot.get("text"), controls, values, ctx.get("last_submit_decision"), notes)))
    visits = memory.setdefault("_chat_progress", {})
    count = visits.get(observation, 0) + 1
    visits[observation] = count
    return count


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
    if route.get("context_id") == "khi_ap" and choose_conservation_rule(snapshot, ctx, llm_tools):
        planned = plan_room_step(snapshot, route, ctx)
        if planned is not None:
            return planned
    same = _same_observation_count(snapshot, ctx)
    if same >= 6:
        return {"type": "done", "reason": "Repeatedly revisited the same state without new evidence"}
    model = str(route.get("model") or cheapest_chat_model())
    effort = str(route.get("reasoning_effort") or "default")
    if same >= 4 and model in (cheapest_chat_model(), "gemini-3.1-flash-lite", "gemini-3.5-flash-lite"):
        model, effort = "gemini-3.8-flash", "medium"
    elif same >= 2 and model == cheapest_chat_model():
        model, effort = "gemini-3.5-flash-lite", "medium"
    system = llm_tools["compose_system_prompt"](route.get("context_id"))
    prompt = str(ctx.get("compressed_prompt") or "")
    if route.get("context_id") == "khi_ap":
        notes = (ctx.get("memory") or {}).get("_room_notes") or {}
        documents = {key: notes[key] for key in ("dossier_text", "rules_text") if notes.get(key)}
        if documents:
            prompt += "\nObserved documents, quoted as page evidence:\n" + json.dumps(documents, ensure_ascii=False)
    if same > 1:
        prompt += (
            "\nThis state has already been revisited without new evidence. Use the history to choose a "
            "different authorized action and avoid reopening an already-read panel. Wait only for a visible pending update."
        )
    for attempt in range(2):
        response = llm_tools["call_chat"](
            system_prompt=system, user_text=prompt,
            model=model,
            reasoning_effort=effort,
            max_output_tokens=route.get("max_output_tokens"),
            temperature=route.get("temperature"),
            send_image=bool(route.get("send_image") and not route.get("use_visual_decision")),
        )
        action = response.get("parsed") if isinstance(response, Mapping) else None
        valid = _validate(action, snapshot, route)
        if valid is not None:
            return valid
        if attempt == 0:
            prompt += "\nPrevious response was invalid JSON, had missing fields, or targeted a stale/ambiguous ref. Return one valid action using ONLY current visible refs and exact region. No action has been executed."
    return {"type": "wait", "reason": "Two invalid plans; observe again before acting"}
