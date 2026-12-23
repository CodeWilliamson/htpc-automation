from __future__ import annotations

import logging
import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Union

logger = logging.getLogger("htpc")

DEFAULT_MSE_THRESHOLD = 2500.0


def _import_cv():
    try:
        import cv2
        import numpy as np
    except Exception as exc:
        raise RuntimeError(f"OpenCV/numpy unavailable for taskbar matching: {exc}")
    return cv2, np


@lru_cache(maxsize=32)
def _load_template(icon_path: str) -> Dict[str, Any]:
    """Load icon PNG and build a foreground mask that ignores taskbar background.

    Transparent PNGs use their alpha channel as the mask. Opaque PNGs (such as
    icons captured with a colored taskbar highlight) derive a mask from pixels
    that differ from the border/background color. This makes matching resilient
    to taskbar hover/flash/highlight animations.
    """
    cv2, np = _import_cv()
    template = cv2.imread(icon_path, cv2.IMREAD_UNCHANGED)
    if template is None:
        raise FileNotFoundError(f"Taskbar icon not found or unreadable: {icon_path}")

    alpha = None
    if template.ndim == 2:
        bgr = cv2.cvtColor(template, cv2.COLOR_GRAY2BGR)
    elif template.shape[2] == 4:
        alpha = template[:, :, 3]
        bgr = template[:, :, :3]
    elif template.shape[2] == 3:
        bgr = template
    else:
        raise ValueError(f"Unsupported icon shape {template.shape} for {icon_path}")

    mask = None
    kind = ""
    if alpha is not None:
        opaque = alpha > 32
        frac = float(opaque.mean())
        if frac < 0.98:
            mask = (opaque.astype(np.uint8) * 255)
            kind = f"alpha(opaque={frac:.2f})"

    if mask is None:
        # Opaque icon: infer foreground vs. border/background color.
        border = np.concatenate(
            [bgr[0, :, :], bgr[-1, :, :], bgr[:, 0, :], bgr[:, -1, :]], axis=0
        )
        background = np.median(border, axis=0)
        diff = np.abs(bgr.astype(np.int16) - background.astype(np.int16)).max(axis=2)
        mask = ((diff > 32).astype(np.uint8) * 255)
        frac = float((mask > 0).mean())
        if frac < 0.03:
            mask = np.full(bgr.shape[:2], 255, dtype=np.uint8)
            kind = "full"
        else:
            kind = f"color_diff(bg={background.astype(int).tolist()}, frac={frac:.2f})"

    mask_count = int((mask > 0).sum())
    return {
        "path": icon_path,
        "bgr": bgr,
        "mask": mask,
        "mask_count": max(1, mask_count),
        "width": int(bgr.shape[1]),
        "height": int(bgr.shape[0]),
        "kind": kind,
    }


def _capture_taskbar_bgr(screen_w: int, screen_h: int, taskbar_h: int):
    cv2, np = _import_cv()
    import pyautogui

    top = max(0, screen_h - taskbar_h)
    height = max(1, min(taskbar_h, screen_h - top))
    image = pyautogui.screenshot(region=(0, top, screen_w, height))
    try:
        rgb = np.array(image)
    finally:
        try:
            image.close()
        except Exception:
            pass
    if rgb.ndim == 2:
        bgr = cv2.cvtColor(rgb, cv2.COLOR_GRAY2BGR)
    else:
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
    return bgr, top


def _match_template(taskbar_bgr, template: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    cv2, np = _import_cv()
    tpl = template["bgr"]
    mask = template["mask"]
    if taskbar_bgr.shape[0] < tpl.shape[0] or taskbar_bgr.shape[1] < tpl.shape[1]:
        return None
    result = cv2.matchTemplate(taskbar_bgr, tpl, cv2.TM_SQDIFF, mask=mask)
    result = np.nan_to_num(result, nan=np.inf, posinf=np.inf, neginf=np.inf)
    min_val, _, min_loc, _ = cv2.minMaxLoc(result)
    # TM_SQDIFF + mask returns sum of squared RGB differences over mask pixels.
    mse = float(min_val) / (template["mask_count"] * 3.0)
    return {"mse": mse, "loc": (int(min_loc[0]), int(min_loc[1]))}


def search_taskbar(
    icon_paths: Sequence[Union[str, Path]],
    screen_w: int,
    screen_h: int,
    taskbar_h: int = 80,
    threshold: float = DEFAULT_MSE_THRESHOLD,
) -> Dict[str, Any]:
    """Search the taskbar screenshot for any of the given icon templates."""
    taskbar_bgr, top = _capture_taskbar_bgr(screen_w, screen_h, taskbar_h)
    scores: List[Dict[str, Any]] = []
    best: Optional[Dict[str, Any]] = None

    for icon_path in icon_paths:
        icon_path_str = str(icon_path)
        try:
            template = _load_template(icon_path_str)
            match = _match_template(taskbar_bgr, template)
        except Exception as exc:
            scores.append({"icon": icon_path_str, "error": str(exc)})
            continue
        if match is None:
            scores.append({"icon": icon_path_str, "error": "taskbar region too small"})
            continue
        entry = {
            "icon": icon_path_str,
            "mse": round(match["mse"], 2),
            "loc": match["loc"],
            "mask_kind": template["kind"],
            "passed": match["mse"] <= threshold,
        }
        scores.append(entry)
        if match["mse"] <= threshold and (
            best is None or match["mse"] < best["mse"]
        ):
            best = {
                "icon": icon_path_str,
                "mse": match["mse"],
                "loc": match["loc"],
                "x": match["loc"][0] + template["width"] / 2.0,
                "y": top + match["loc"][1] + template["height"] / 2.0,
                "template_size": [template["width"], template["height"]],
                "mask_kind": template["kind"],
            }
    return {"best": best, "scores": scores, "threshold": threshold}


def find_and_click_taskbar_icon(
    icon_paths: Sequence[Union[str, Path]],
    timeout: float = 10.0,
    taskbar_h: int = 80,
    threshold: float = DEFAULT_MSE_THRESHOLD,
    poll: float = 0.12,
) -> Dict[str, Any]:
    """Poll the taskbar for a masked icon match, then click its center."""
    import pyautogui

    icon_paths = [str(p) for p in icon_paths]
    screen_w, screen_h = pyautogui.size()
    # Hover near the bottom middle to reveal an auto-hidden taskbar without
    # hovering directly over the Start button at bottom-left.
    try:
        pyautogui.moveTo(max(1, screen_w // 2), max(1, screen_h - 1), 0.3)
        time.sleep(0.25)
    except Exception:
        pass

    deadline = time.monotonic() + timeout
    attempts = 0
    last_result: Dict[str, Any] = {"best": None, "scores": []}
    best_seen: Optional[Dict[str, Any]] = None

    while time.monotonic() < deadline:
        attempts += 1
        try:
            result = search_taskbar(
                icon_paths,
                screen_w=screen_w,
                screen_h=screen_h,
                taskbar_h=taskbar_h,
                threshold=threshold,
            )
        except Exception as exc:
            return {
                "clicked": False,
                "attempts": attempts,
                "error": str(exc),
                "scores": [],
            }
        last_result = result
        for score in result.get("scores", []):
            if "mse" in score and (
                best_seen is None or score["mse"] < best_seen.get("mse", float("inf"))
            ):
                best_seen = score
        best = result.get("best")
        if best is not None:
            logger.debug(
                "taskbar.match.found icon=%s mse=%.2f x=%.1f y=%.1f attempts=%s",
                best["icon"],
                best["mse"],
                best["x"],
                best["y"],
                attempts,
            )
            pyautogui.click(best["x"], best["y"])
            try:
                pyautogui.moveTo(max(1, screen_w // 2), max(1, screen_h // 2), 0.2)
            except Exception:
                pass
            return {"clicked": True, "attempts": attempts, **best}
        time.sleep(poll)

    return {
        "clicked": False,
        "attempts": attempts,
        "timeout": timeout,
        "best_seen": best_seen,
        "scores": last_result.get("scores", []),
    }
