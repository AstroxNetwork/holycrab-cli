"""HolyCrab results responsibilities."""
from __future__ import annotations
import re
import json
import os
from datetime import datetime, timezone
from typing import Any


class CommandInterrupted(Exception):
    """A stopped operation whose known outcome must still be reported safely."""

    def __init__(self, result: dict[str, Any]) -> None:
        super().__init__("Stopped by user; review the operation result before taking another action.")
        self.result = result


class ApiError(SystemExit):
    """A definite API error with a projected, safe machine-readable response."""

    def __init__(self, result: dict[str, Any]) -> None:
        self.result = OperationResult(result, "failed")
        super().__init__(result["message"])


class CommandUsageError(ValueError):
    """A locally rejected argument, before any operation was attempted."""


class VideoTransferPending(SystemExit):
    """No file was opened; the original task can be queried again."""


class VideoExpired(SystemExit):
    """The original video can no longer be downloaded."""


class OperationResult(dict):
    """Business outcome, separate from its backwards-compatible public payload."""
    def __init__(self, payload: dict[str, Any], outcome: str = "success") -> None:
        super().__init__(payload)
        self.outcome = outcome
        self.retryable = False


class ApprovedEstimate(dict):
    def __init__(self, payload: dict[str, Any], request_hash: str) -> None:
        super().__init__(payload)
        self.request_hash = request_hash


def next_action(code: str, instruction: str, command: str | None) -> dict[str, Any]:
    return {"code": code, "instruction": instruction, "command": command}


def interrupted_mutation(instruction: str, *, command: str | None = None, **identifiers: Any) -> CommandInterrupted:
    return CommandInterrupted({"state": "unknown", "interrupted": True, **identifiers,
                               "message": "The operation was interrupted after submission began; its online outcome is uncertain.",
                               "nextAction": next_action("QUERY_EXISTING_RECORDS", instruction + " Do not retry automatically.", command)})


def attempt_next_action(record: dict[str, Any]) -> dict[str, Any]:
    task_id = record.get("taskId")
    if isinstance(task_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", task_id):
        return next_action("QUERY_TASK", "A task ID was recorded. Query that same task. Do not submit this attempt again.", f"holycrab tasks get {task_id}")
    if record.get("state") == "failed":
        return next_action("REVIEW_REJECTED_REQUEST", "The service rejected this request. Correct it, estimate again, and obtain new confirmation before using a new attempt.", None)
    return next_action("QUERY_RECENT_TASKS", "Do not submit this attempt again. Query recent tasks; finding no task cannot prove that the online task was not created.",
                       "holycrab tasks list --page 1 --page-size 20")



def parse_audio_urls(value: Any) -> list[str]:
    parsed = value
    if isinstance(value, str):
        if not value.strip():
            return []
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return []
    if not isinstance(parsed, list):
        return []
    return [item.strip() for item in parsed if isinstance(item, str) and item.strip().startswith("https://")]



def parse_audio_tracks(value: Any) -> list[dict[str, str]]:
    if not isinstance(value, list):
        return []
    tracks = []
    for item in value:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not isinstance(url, str) or not url.strip().startswith("https://"):
            continue
        tracks.append({"url": url.strip(), **{
            field: item[field] for field in ("type", "description") if isinstance(item.get(field), str)
        }})
    return tracks


def parse_image_files(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    files = []
    for item in value:
        if not isinstance(item, dict):
            continue
        url, index = item.get("url"), item.get("index")
        if not isinstance(url, str) or not url.strip().startswith("https://") or type(index) is not int or index < 0:
            continue
        files.append({"url": url.strip(), "index": index, **{
            field: item[field] for field in ("mimeType", "role") if isinstance(item.get(field), str)
        }})
    return sorted(files, key=lambda item: item["index"])


def video_blocker(data: Any) -> str | None:
    if not isinstance(data, dict) or data.get("step", 2) != 2:
        return None
    expires = data.get("videoExpiresAt")
    if isinstance(expires, str):
        try:
            deadline = datetime.fromisoformat(expires.replace("Z", "+00:00"))
            if deadline.tzinfo and deadline <= datetime.now(timezone.utc):
                return "expired"
        except ValueError:
            pass
    return "transferring" if data.get("videoTransferPending") is True else None


def task_output_urls(data: Any) -> list[str]:
    if not isinstance(data, dict):
        return []
    if video_blocker(data):
        return []
    files = parse_image_files(data.get("imageFiles"))
    if files:
        return [item["url"] for item in files]
    tracks = parse_audio_tracks(data.get("audioTracks"))
    if tracks:
        return [track["url"] for track in tracks]
    values: list[str] = []
    for key in ("videoUrl", "cdnUrl"):
        value = data.get(key)
        if isinstance(value, str) and value and value not in values:
            values.append(value)
    image_urls = data.get("imageUrls")
    if isinstance(image_urls, list):
        values.extend(value for value in image_urls if isinstance(value, str) and value)
    values.extend(parse_audio_urls(data.get("audioIds")))
    return values



def task_next_action(task_id: str, step: Any, data: dict[str, Any]) -> dict[str, Any]:
    if type(step) is int and step in {0, 1}:
        return next_action("WAIT_FOR_TASK", "This task is still processing. Wait for the same task; do not submit it again.",
                           f"holycrab tasks wait {task_id} --timeout 600")
    if step == 2:
        blocker = video_blocker(data)
        if blocker == "expired":
            return next_action("VIDEO_EXPIRED", "The video has expired. Stop polling; do not resubmit automatically.", None)
        if blocker == "transferring":
            return next_action("WAIT_FOR_TASK", "Video transfer in progress. Wait for this same task; do not resubmit.",
                               f"holycrab tasks wait {task_id} --timeout 600")
        if task_output_urls(data):
            instruction = "The task completed. Choose a local destination before downloading its result."
            if data.get("videoExpiresAt"):
                instruction += f" Download before {data['videoExpiresAt']}."
            return next_action("CHOOSE_DOWNLOAD_DESTINATION", instruction, None)
        if data.get("textResult"):
            return next_action("VIEW_TEXT_RESULT", "The task completed. Read the returned textResult.", None)
        return next_action("QUERY_TASK", "The task completed but no downloadable result was returned. Query this same task again.",
                           f"holycrab tasks get {task_id}")
    if step == 3:
        return next_action("REVIEW_TASK_FAILURE", "This task failed. Review its public error; a new billable task requires a separate estimate and explicit confirmation.", None)
    return next_action("QUERY_TASK", "The task state is not clear. Query this same task; do not resubmit it.", f"holycrab tasks get {task_id}")



def clear_environment_command(name: str) -> str:
    if not re.fullmatch(r"HOLYCRAB_[A-Z_]+", name):
        raise ValueError("Unsupported environment variable")
    return f"Remove-Item Env:{name} -ErrorAction SilentlyContinue" if os.name == "nt" else f"unset {name}"



def response_ok(status: int, response: Any) -> bool:
    return 200 <= status < 300 and (
        not isinstance(response, dict) or response.get("code", 0) in (0, 200)
    )



class AuthorizationStartResult(dict):
    """Explicit disclosure of a user-requested verification link, never a raw response."""

    qr_bytes: bytes | None = None
