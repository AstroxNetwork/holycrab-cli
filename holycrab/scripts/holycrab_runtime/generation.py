"""HolyCrab generation responsibilities."""
from __future__ import annotations

import hashlib
import http.client
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable
from . import capabilities as _capabilities
from . import presentation as _presentation
from . import results as _results
from . import settings as _settings
from . import state as _state
from . import transport as _transport

_REFERENCE_KINDS = ("image", "video", "audio")
_AT_REFERENCE_PATTERNS = (
    ("image", re.compile(r"@(?:图片|圖片|画像|Image)\s*([0-9]+)(?![A-Za-z0-9_])")),
    ("video", re.compile(r"@(?:视频|影片|動画|Video)\s*([0-9]+)(?![A-Za-z0-9_])")),
    ("audio", re.compile(r"@(?:音频|音訊|音声|Audio)\s*([0-9]+)(?![A-Za-z0-9_])")),
)
_PAREN_REFERENCE_PATTERN = re.compile(r"\((Image|Video|Audio)\s+([0-9]+)\)", re.IGNORECASE)
_ANGLE_REFERENCE_PATTERN = re.compile(r"<(Picture|Image|Video|Audio)\s+([0-9]+)>", re.IGNORECASE)
_KLING_NAMED_REFERENCE_PATTERN = re.compile(r"<<<([A-Za-z0-9_-]{1,64})>>>")
_REFERENCE_LABELS = {
    "image": ("参考图", "@图片"),
    "video": ("参考视频", "@视频"),
    "audio": ("参考音频", "@音频"),
}


def extract_prompt_reference_indices(prompt: str) -> dict[str, list[int]]:
    found: dict[str, set[int]] = {kind: set() for kind in _REFERENCE_KINDS}
    if not isinstance(prompt, str) or not prompt:
        return {kind: [] for kind in _REFERENCE_KINDS}
    for kind, pattern in _AT_REFERENCE_PATTERNS:
        for match in pattern.finditer(prompt):
            found[kind].add(int(match.group(1)))
    for pattern in (_PAREN_REFERENCE_PATTERN, _ANGLE_REFERENCE_PATTERN):
        for match in pattern.finditer(prompt):
            raw_kind = match.group(1).lower()
            kind = "image" if raw_kind in {"image", "picture"} else raw_kind
            found[kind].add(int(match.group(2)))
    return {kind: sorted(found[kind]) for kind in _REFERENCE_KINDS}


def _format_reference_tokens(prefix: str, indices: list[int], limit: int = 5) -> str:
    tokens = [f"{prefix}{idx}" for idx in indices[:limit]]
    if len(indices) > limit:
        tokens.append("…")
    return "、".join(tokens)


def _format_mismatch_lines(items: list[dict[str, Any]]) -> list[str]:
    lines: list[str] = []
    for item in items:
        if "missingIds" in item or "unknownIds" in item:
            missing_ids = item.get("missingIds", [])
            unknown_ids = item.get("unknownIds", [])
            selected = item["selectedCount"]
            parts = []
            if missing_ids:
                parts.append("未引用：" + "、".join(f"<<<{ref_id}>>>" for ref_id in missing_ids[:5]) + ("、…" if len(missing_ids) > 5 else ""))
            if unknown_ids:
                parts.append("引用了不存在的 " + "、".join(f"<<<{ref_id}>>>" for ref_id in unknown_ids[:5]) + ("、…" if len(unknown_ids) > 5 else ""))
            lines.append(f"已选 {selected} 个命名参考素材，" + "；".join(parts))
            continue
        kind_label, prefix = _REFERENCE_LABELS[item["kind"]]
        selected = item["selectedCount"]
        missing = item["missingIndices"]
        out_of_range = item["outOfRangeIndices"]
        if selected == 0 and out_of_range:
            lines.append(f"未选{kind_label}，但提示词引用了 {_format_reference_tokens(prefix, out_of_range)}")
        elif missing and out_of_range:
            lines.append(
                f"已选 {selected} 个{kind_label}，未引用 {_format_reference_tokens(prefix, missing)}，"
                f"且引用了不存在的 {_format_reference_tokens(prefix, out_of_range)}"
            )
        elif missing and len(missing) == selected:
            lines.append(f"已选 {selected} 个{kind_label}，提示词里没有引用")
        elif missing:
            lines.append(f"已选 {selected} 个{kind_label}，未引用：{_format_reference_tokens(prefix, missing)}")
        elif out_of_range:
            lines.append(f"已选 {selected} 个{kind_label}，提示词引用了不存在的 {_format_reference_tokens(prefix, out_of_range)}")
    return lines


def detect_prompt_reference_mismatch(kind: str, payload: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(payload, dict):
        return None
    model_id = str(payload.get("model") or ("seed-audio-1.0" if kind == "audio" else ""))
    if kind == "video":
        if "sourceDraftTaskUniqId" in payload or model_id == _settings.HOLYCRAB_H3_UPSCALE_MODEL:
            return None
        task_type = payload.get("videoTaskType")
        if task_type in {"frames", "edit", "extend"}:
            return None
        if not task_type and (payload.get("firstFrameAssetId") or payload.get("lastFrameAssetId")):
            return None
        if model_id in _settings.HAPPYWAN_MODEL_IDS:
            if payload.get("referenceTaskType") in {"edit", "extend"}:
                return None
            if (payload.get("firstFrameAssetId") or payload.get("lastFrameAssetId")) and not payload.get("references"):
                return None
    elif kind == "image":
        if model_id == _settings.BANANA3_IMAGE_MODEL and payload.get("mode") in {"upscale", "layers_png"}:
            return None
    elif kind == "audio":
        if model_id == _settings.SEED_AUDIO_15_MODEL and payload.get("operation") == "video_translation":
            return None
    else:
        return None

    # Kling video / image models bind named references via <<<id>>> in prompt.
    if model_id.startswith("kling-") and isinstance(payload.get("references"), list):
        prompt = str(payload.get("prompt") or "")
        refs = payload.get("references") or []
        if kind == "video":
            expected_ids = [
                str(ref["id"]).strip()
                for ref in refs
                if isinstance(ref, dict) and ref.get("id")
                and ref.get("type") in {"refer_image", "feature_video", "voice"}
            ]
        else:
            expected_ids = [
                str(ref["id"]).strip()
                for ref in refs
                if isinstance(ref, dict) and ref.get("id")
            ]
        mentioned_ids = sorted(set(_KLING_NAMED_REFERENCE_PATTERN.findall(prompt)))
        all_known_ids = {str(ref["id"]).strip() for ref in refs if isinstance(ref, dict) and ref.get("id")}
        missing_ids = [ref_id for ref_id in expected_ids if ref_id not in mentioned_ids]
        unknown_ids = [ref_id for ref_id in mentioned_ids if ref_id not in all_known_ids]
        if not missing_ids and not unknown_ids:
            return None
        items = [{
            "kind": "named",
            "selectedCount": len(expected_ids),
            "referencedIds": mentioned_ids,
            "missingIds": missing_ids,
            "unknownIds": unknown_ids,
        }]
        lines = _format_mismatch_lines(items)
        summary = "；".join(lines)
        return {"items": items, "summary": summary, "message": f"参考素材与提示词不一致：{summary}"}

    if kind == "audio":
        prompt = str(payload.get("textPrompt") or "")
        if model_id == _settings.SEED_AUDIO_15_MODEL:
            counts = {
                "image": 1 if payload.get("referenceImageAssetId") else 0,
                "video": 0,
                "audio": len(payload.get("referenceAudioAssetIds") or []),
            }
        else:
            refs = payload.get("references") or []
            counts = {
                "image": sum(1 for ref in refs if isinstance(ref, dict) and (ref.get("type") == "image" or "image_url" in ref)),
                "video": 0,
                "audio": sum(1 for ref in refs if isinstance(ref, dict) and (ref.get("type") == "audio" or "audio_url" in ref)),
            }
    elif kind == "image":
        prompt = str(payload.get("prompt") or "")
        image_refs = payload.get("imageAssetIds") or payload.get("imageUrls") or []
        counts = {"image": len(image_refs), "video": 0, "audio": 0}
    else:
        prompt = str(payload.get("prompt") or "")
        if model_id == "magi-2" and isinstance(payload.get("references"), list):
            refs = payload.get("references") or []
            counts = {
                "image": sum(1 for ref in refs if isinstance(ref, dict) and ref.get("role") == "image"),
                "video": sum(1 for ref in refs if isinstance(ref, dict) and ref.get("role") == "video"),
                "audio": 0,
            }
        elif model_id in _settings.HAPPYWAN_MODEL_IDS and isinstance(payload.get("references"), list):
            refs = payload.get("references") or []
            counts = {
                "image": sum(1 for ref in refs if isinstance(ref, dict) and ref.get("role") == "image"),
                "video": sum(1 for ref in refs if isinstance(ref, dict) and ref.get("role") == "video"),
                "audio": sum(1 for ref in refs if isinstance(ref, dict) and ref.get("role") == "audio"),
            }
        else:
            counts = {
                "image": len(payload.get("imageAssetIds") or []),
                "video": len(payload.get("videoAssetIds") or []),
                "audio": len(payload.get("audioAssetIds") or []),
            }

    referenced = extract_prompt_reference_indices(prompt)
    items = []
    for ref_kind in _REFERENCE_KINDS:
        selected = counts[ref_kind]
        ref_indices = referenced[ref_kind]
        valid = {idx for idx in ref_indices if 1 <= idx <= selected}
        missing = [idx for idx in range(1, selected + 1) if idx not in valid]
        out_of_range = [idx for idx in ref_indices if idx < 1 or idx > selected]
        if missing or out_of_range:
            items.append({
                "kind": ref_kind,
                "selectedCount": selected,
                "referencedIndices": ref_indices,
                "missingIndices": missing,
                "outOfRangeIndices": out_of_range,
            })
    if not items:
        return None
    lines = _format_mismatch_lines(items)
    summary = "；".join(lines)
    return {"items": items, "summary": summary, "message": f"参考素材与提示词不一致：{summary}"}

def generation_endpoints(kind: str, payload: dict[str, Any]) -> tuple[str, str]:
    if kind not in {"video", "image", "audio"}:
        raise SystemExit("Generation kind must be video, image, or audio")
    if kind == "audio":
        route = "seedAudio15" if payload.get("model") == _settings.SEED_AUDIO_15_MODEL else "audioGeneration"
        return _settings.GENERATION_ROUTES[route]
    if kind == "video" and "sourceDraftTaskUniqId" in payload:
        return _settings.GENERATION_ROUTES["seedanceVideo"]
    model_id = payload.get("model")
    if not isinstance(model_id, str):
        raise SystemExit("Generation request must include model")
    model = _capabilities.find_model(model_id)
    if model["kind"] != kind:
        raise SystemExit(f"Model {model_id} is a {model['kind']} model, not {kind}")
    route = _settings.MODEL_GENERATION_ROUTES.get(model["id"])
    if route is None:
        raise SystemExit(f"No generation route for public model: {model_id}")
    return _settings.GENERATION_ROUTES[route]


def generation_body(payload: dict[str, Any]) -> dict[str, Any]:
    # Sand and H3 Upscale select their single model through the endpoint. Keep the CLI selector in the approval hash.
    if payload.get("model") in {"magi-2", _settings.HOLYCRAB_H3_UPSCALE_MODEL}:
        return {field: value for field, value in payload.items() if field != "model"}
    return payload


def canonical_request_hash(kind: str, payload: dict[str, Any]) -> str:
    if kind == "video" and "sourceDraftTaskUniqId" in payload:
        payload = {k:v for k,v in payload.items() if k != "expectedCredit"}
    raw = json.dumps(
        {"kind": kind, "request": payload}, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def extract_task_id(response: Any, *, allow_h3: bool = False) -> str | None:
    data = response.get("data") if isinstance(response, dict) else None
    if isinstance(data, dict):
        value = data.get("uniqId") or data.get("taskId")
        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9]{1,64}", value):
            return value
        if allow_h3:
            h3_id = data.get("task_id")
            if isinstance(h3_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", h3_id):
                return h3_id
    return None


def persist_outcome(attempt_id: str, **changes: Any) -> bool:
    """An already submitted outcome must remain reportable if local storage fails."""
    try:
        _state.update_attempt(attempt_id, **changes)
        return True
    except (OSError, SystemExit, KeyboardInterrupt):
        return False


def generation_unknown(attempt_id: str, *, http_status: int | None = None, note: str) -> dict[str, Any]:
    changes: dict[str, Any] = {"state": "unknown", "note": note}
    if http_status is not None:
        changes["httpStatus"] = http_status
    saved = persist_outcome(attempt_id, **changes)
    return {
        **({} if saved else {"localStateSaved": False, "warning": "Keep this attempt ID. Its outcome could not be saved; do not resubmit."}),
        "attemptId": attempt_id,
        "state": "unknown",
        "message": "The result is uncertain. Do not submit this attempt again.",
        "nextAction": {
            "code": "QUERY_RECENT_TASKS",
            "instruction": "Query recent tasks. Finding no result cannot prove that the online task was not created.",
            "command": "holycrab tasks list --page 1 --page-size 20",
        },
    }


def validate_estimate_data(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict) or type(data.get("frozenCredit")) is not int or data["frozenCredit"] < 0:
        raise ValueError("The service did not return a valid credit estimate; no task was submitted")
    return data


def final_resolution_conflict(task: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any] | None:
    """A draft owns one final; a linked task is not proof of the requested resolution."""
    actual = task.get("resolution")
    actual = actual.strip().lower() if isinstance(actual, str) else None
    if actual == payload["resolution"]:
        return None
    task_id = extract_task_id({"data": task})
    return {"errorCode": "DRAFT_FINAL_RESOLUTION_MISMATCH", "taskId": task_id,
        "requestedResolution": payload["resolution"], "actualResolution": actual,
        "message": f"Existing final {task_id} has resolution {actual or 'unknown'}, requested {payload['resolution']}. A draft can have only one final; do not resubmit.",
        "nextAction": _results.next_action("REVIEW_EXISTING_FINAL",
            "Query the existing final and review its resolution. No replacement will be submitted automatically.",
            f"holycrab tasks get {task_id}")}


def existing_draft_final(payload: dict[str, Any]) -> dict[str, Any] | None:
    source = payload.get("sourceDraftTaskUniqId")
    if not source:
        return None
    data = _transport.response_data(*_transport.send("GET", "/api/tasks/" + source))
    if not isinstance(data, dict) or data.get("uniqId") != source:
        raise ValueError("Unexpected source draft response")
    linked = data.get("draftHdTaskUniqId")
    if not linked:
        return None
    if not isinstance(linked, str) or not re.fullmatch(r"[A-Za-z0-9]{1,64}", linked):
        raise ValueError("Invalid linked final ID")
    task = _transport.response_data(*_transport.send("GET", "/api/tasks/" + linked))
    if not isinstance(task, dict) or task.get("uniqId") != linked or type(task.get("step")) is not int or task["step"] not in (0,1,2,3):
        raise ValueError("Unexpected linked final response")
    if task["step"] == 3:
        return None
    conflict = final_resolution_conflict(task, payload)
    if conflict:
        raise _results.ApiError({"state": "failed", **conflict})
    return task


def estimate_generation(kind: str, payload: dict[str, Any]) -> dict[str, Any]:
    normalized = _capabilities.normalize_generation_request(kind, payload, for_estimate=True)
    existing = existing_draft_final(normalized)
    if existing:
        return _results.ApprovedEstimate({"kind": kind, "estimate": {"frozenCredit": 0},
            "existingTaskId": existing["uniqId"], "message": "An existing final is available; no new task is needed."}, canonical_request_hash(kind, normalized))
    normalized.pop("expectedCredit", None)
    freeze_endpoint, _ = generation_endpoints(kind, normalized)
    status, response = _transport.send("POST", freeze_endpoint, payload=generation_body(normalized))
    if not _results.response_ok(status, response):
        _transport.response_data(status, response)
    if not isinstance(response, dict) or type(response.get("code")) is not int or response["code"] not in (0, 200):
        raise ValueError("Invalid estimate response; no task was submitted")
    data = validate_estimate_data(response.get("data"))
    mismatch = detect_prompt_reference_mismatch(kind, normalized)
    output: dict[str, Any] = {
        "kind": kind,
        "estimate": data,
        "nextAction": _results.next_action(
            "REVIEW_ESTIMATE",
            "Review this estimate and confirm the exact request before creating one billable task.",
            None,
        ),
    }
    if mismatch is not None:
        output["referenceMismatch"] = mismatch
    return _results.ApprovedEstimate(output, canonical_request_hash(kind, normalized))


@_state.protect_operation
def create_generation(
    kind: str,
    payload: dict[str, Any],
    *,
    confirmed: bool,
    attempt_id: str | None = None,
    approved_estimate: dict[str, Any] | None = None,
    approved_credits: int | None = None,
    allow_reference_mismatch: bool = False,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    selected_attempt = attempt_id or uuid.uuid4().hex
    context: dict[str, Any] = {}
    try:
        result = _create_generation(kind, payload, confirmed=confirmed, attempt_id=selected_attempt,
                                    approved_estimate=approved_estimate, approved_credits=approved_credits,
                                    allow_reference_mismatch=allow_reference_mismatch, progress=progress, context=context)
        if isinstance(result, _results.ApprovedEstimate):
            return result
        return _results.OperationResult(result, "failed" if result.get("errorCode") else
            result.get("state") if result.get("state") in {"failed", "unknown"} else "success")
    except KeyboardInterrupt:
        if not context.get("reserved"):
            raise
        result = generation_unknown(selected_attempt, note="Interrupted while submitting or recording the result; do not resubmit.")
        if context.get("taskId"):
            if not persist_outcome(selected_attempt, taskId=context["taskId"]):
                result["localStateSaved"] = False
            result["taskId"] = context["taskId"]
            result["nextAction"] = _results.next_action("QUERY_TASK", "A valid task ID was received before interruption. Query this same task; do not resubmit.", f"holycrab tasks get {context['taskId']}")
        raise _results.CommandInterrupted(result) from None


def _create_generation(kind: str, payload: dict[str, Any], *, confirmed: bool, attempt_id: str,
                       approved_estimate: dict[str, Any] | None, approved_credits: int | None,
                       allow_reference_mismatch: bool, progress: Callable[[str], None] | None,
                       context: dict[str, Any]) -> dict[str, Any]:
    payload = _capabilities.normalize_generation_request(kind, payload)
    if approved_credits is not None and (type(approved_credits) is not int or approved_credits < 0):
        raise ValueError("approvedCredits must be a nonnegative integer")
    selected_attempt = attempt_id
    if confirmed and _state.attempt_exists(selected_attempt):
        raise SystemExit(
            f"Local submission attempt {selected_attempt} already exists; query it instead of submitting again"
        )
    if "sourceDraftTaskUniqId" in payload:
        existing = existing_draft_final(payload)
        if existing:
            return {"attemptId": selected_attempt, "taskId": existing["uniqId"], "state": "created",
                "reused": True, "estimate": {"frozenCredit": 0}, "response": _presentation.public_task_data(existing),
                "nextAction": _results.next_action("WAIT_FOR_TASK", "Continue querying the existing final.",
                    "holycrab tasks wait " + existing["uniqId"] + " --timeout 600")}
    if not approved_estimate and progress:
        progress("Estimating credits; no task has been submitted...")
    estimate = approved_estimate or estimate_generation(kind, payload)
    validate_estimate_data(estimate.get("estimate"))
    if approved_estimate is not None and (not isinstance(approved_estimate, _results.ApprovedEstimate)
            or approved_estimate.request_hash != canonical_request_hash(kind, payload)):
        raise ValueError("The approved estimate does not match this request; estimate again")
    if confirmed:
        if approved_estimate is not None:
            displayed_credits = estimate['estimate']['frozenCredit']
            if approved_credits is not None and approved_credits != displayed_credits:
                raise ValueError(f"Credit estimate changed from {approved_credits} to {displayed_credits}; no task was submitted. Review the new estimate and confirm again.")
            approved_credits = displayed_credits
            estimate = estimate_generation(kind, payload)
        if approved_credits is not None and estimate['estimate']['frozenCredit'] != approved_credits:
            raise ValueError(f"Credit estimate changed from {approved_credits} to {estimate['estimate']['frozenCredit']}; no task was submitted. Review the new estimate and confirm again.")
    if not confirmed:
        return _results.ApprovedEstimate({
            **estimate,
            "confirmationRequired": True,
            "message": "Confirm once before creating this billable task.",
        }, canonical_request_hash(kind, payload))
    if not allow_reference_mismatch:
        mismatch = detect_prompt_reference_mismatch(kind, payload)
        if mismatch is not None:
            return {
                "state": "failed",
                "errorCode": "PROMPT_REFERENCE_MISMATCH",
                "referenceMismatch": mismatch,
                "message": mismatch["message"],
                "nextAction": _results.next_action(
                    "FIX_PROMPT_OR_CONFIRM_MISMATCH",
                    "Edit the prompt or reference assets to match, or re-run with --allow-reference-mismatch (MCP: allowReferenceMismatch=true) only after the user explicitly confirms continuing anyway.",
                    None,
                ),
            }
    if "sourceDraftTaskUniqId" in payload:
        if "expectedCredit" in payload and payload["expectedCredit"] != estimate["estimate"]["frozenCredit"]:
            raise ValueError("Credit estimate changed; review and confirm again")
        payload = dict(payload, expectedCredit=estimate["estimate"]["frozenCredit"])
    _, create_endpoint = generation_endpoints(kind, payload)
    _state.reserve_attempt(
        selected_attempt,
        {
            "attemptId": selected_attempt,
            "kind": kind,
            "requestHash": canonical_request_hash(kind, payload),
            "state": "prepared",
            "createdAt": _state.utc_now(),
            "endpoint": create_endpoint,
        },
    )
    context["reserved"] = True
    _state.update_attempt(selected_attempt, state="submitting")
    try:
        if progress:
            progress("Submitting exactly one billable task. If interrupted, query its attempt instead of submitting again...")
        status, response = _transport.send("POST", create_endpoint, payload=generation_body(payload))
    except KeyboardInterrupt:
        raise _results.CommandInterrupted(generation_unknown(selected_attempt, note="Submission was interrupted. The online outcome is uncertain; do not resubmit.")) from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as error:
        return generation_unknown(
            selected_attempt,
            note=f"Network outcome was ambiguous ({error.__class__.__name__}); do not resubmit.",
        )
    if not _results.response_ok(status, response):
        code = response.get("code") if isinstance(response, dict) else None
        explicit_rejection = (400 <= status < 500 and status != 408) or (
            200 <= status < 300 and type(code) is int and 400 <= code < 500 and code != 408
        )
        if not explicit_rejection:
            return generation_unknown(
                selected_attempt,
                http_status=status,
                note="The service response was ambiguous; do not resubmit.",
            )
        error_result = _presentation.public_api_error(status, response)
        saved = persist_outcome(selected_attempt, **error_result)
        return {
            **error_result,
            "attemptId": selected_attempt,
            **({} if saved else {"localStateSaved": False, "warning": "The rejection could not be saved. Keep the attempt ID."}),
            "nextAction": {
                "code": "INCREASE_KEY_QUOTA" if error_result.get("errorCode") == "API_TOKEN_QUOTA_EXCEEDED" else "FIX_REQUEST",
                "instruction": ("API Key quota is insufficient, even if the account has credits. Increase this Key's quota before retrying. No task was created."
                                if error_result.get("errorCode") == "API_TOKEN_QUOTA_EXCEEDED" else
                                "Correct the rejected request and create a new attempt only after confirmation. Do not retry automatically."),
                "command": None,
            },
        }

    is_h3_upscale = create_endpoint == "/api/tasks/holycrab-h3/upscale"
    task_id = extract_task_id(response, allow_h3=is_h3_upscale)
    if task_id is None:
        return generation_unknown(
            selected_attempt,
            http_status=status,
            note="The success response did not contain a valid task ID; do not resubmit.",
        )
    context["taskId"] = task_id
    saved = True
    try:
        _state.update_attempt(selected_attempt, state="created", taskId=task_id, httpStatus=status)
    except (OSError, SystemExit):
        saved = False
    raw_data = _transport.response_data(status, response)
    if is_h3_upscale and isinstance(raw_data, dict) and "task_id" in raw_data and "uniqId" not in raw_data:
        raw_data = _presentation.normalize_h3_upscale_task(raw_data)
    result = {
        "attemptId": selected_attempt,
        "taskId": task_id,
        "state": "created",
        "estimate": estimate["estimate"],
        "response": _presentation.public_task_data(raw_data),
        "nextAction": _results.next_action("WAIT_FOR_TASK", "The task was created. Wait for this same task; do not submit it again.",
                                  f"holycrab tasks wait {task_id} --timeout 600"),
    }
    if "sourceDraftTaskUniqId" in payload:
        conflict = final_resolution_conflict(_transport.response_data(status, response), payload)
        if conflict:
            result.update(conflict)
            # Keep the known task and created attempt even if a concurrent request
            # won the backend's single-final lock with another resolution.
            saved = persist_outcome(selected_attempt, errorCode=conflict["errorCode"],
                requestedResolution=payload["resolution"], actualResolution=conflict["actualResolution"]) and saved
    if not saved:
        result.update(localStateSaved=False, warning="The task was created but its local record could not be saved. Keep the task ID and query it; do not resubmit.")
    return result
