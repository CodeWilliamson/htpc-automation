from __future__ import annotations

import json
import time
import traceback
import uuid
from pathlib import Path
from typing import Any, Dict, Mapping, Optional

from app.logging_setup import get_log_dir


def capture_failure_artifacts(
    page: Any,
    stage: str,
    error: BaseException | str,
    selectors: Optional[Mapping[str, str]] = None,
    extra: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Save screenshot + diagnostic JSON for a Playwright page failure.

    Returns a small dict describing where the artifacts were written. All
    operations are best-effort so this helper never masks the original error.
    """
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe_stage = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in stage)
    artifact_dir = get_log_dir() / "failures"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    prefix = artifact_dir / f"{stamp}-{safe_stage}-{uuid.uuid4().hex[:6]}"
    json_path = prefix.with_suffix(".json")
    screenshot_path = prefix.with_suffix(".png")

    payload: Dict[str, Any] = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "stage": stage,
        "error": str(error),
        "traceback": traceback.format_exc(),
    }

    try:
        payload["url"] = page.url
    except Exception as exc:
        payload["url_error"] = str(exc)

    try:
        payload["title"] = page.title()
    except Exception as exc:
        payload["title_error"] = str(exc)

    try:
        payload["viewport"] = page.viewport_size
    except Exception as exc:
        payload["viewport_error"] = str(exc)

    if selectors:
        counts: Dict[str, Any] = {}
        for name, selector in selectors.items():
            try:
                counts[name] = page.locator(selector).count()
            except Exception as exc:
                counts[name] = f"error: {exc}"
        payload["selector_counts"] = counts

    if extra:
        payload["extra"] = dict(extra)

    saved_screenshot: Optional[str] = None
    try:
        page.screenshot(path=str(screenshot_path), full_page=False)
        saved_screenshot = str(screenshot_path)
    except Exception as exc:
        payload["screenshot_error"] = str(exc)

    payload["screenshot"] = saved_screenshot
    try:
        json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    except Exception:
        pass

    return {"json": str(json_path), "screenshot": saved_screenshot}


def capture_desktop_artifact(
    stage: str,
    label: str,
    extra: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """Capture a full desktop screenshot + metadata JSON for visual verification."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    safe_stage = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in stage)
    safe_label = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in label)
    artifact_dir = get_log_dir() / "screenshots"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    prefix = artifact_dir / (
        f"{stamp}-{safe_stage}-{safe_label}-{uuid.uuid4().hex[:6]}"
    )
    png_path = prefix.with_suffix(".png")
    json_path = prefix.with_suffix(".json")

    payload: Dict[str, Any] = {
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "stage": stage,
        "label": label,
        "screenshot": None,
    }
    if extra:
        payload["extra"] = dict(extra)

    try:
        import pyautogui

        image = pyautogui.screenshot()
        try:
            payload["image_size"] = list(image.size)
            image.save(str(png_path))
            payload["screenshot"] = str(png_path)
        finally:
            try:
                image.close()
            except Exception:
                pass
    except Exception as exc:
        payload["screenshot_error"] = str(exc)

    try:
        json_path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    except Exception:
        pass

    return {
        "json": str(json_path),
        "screenshot": payload.get("screenshot"),
        "error": payload.get("screenshot_error"),
    }
