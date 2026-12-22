# SPDX-License-Identifier: Apache-2.0
"""Follow cell runs that outlast one client call. In memory only, nothing is saved."""

import hashlib
import json
import re
import time

from mcp_types import CallToolResult, TextContent

from .images import (
    IMAGE_TYPES,
    MAX_IMAGES,
    OMITTED_IMAGE,
    cells_with_outputs,
    with_images,
)

# Clients stop waiting on their own. Codex does so after 60 seconds by default.
RUN_WAIT = 50
# Both progress reads share this budget after the wait.
READ_TIMEOUT = 5
STATUS_CHARS = 4000
STATUS_IMAGES = 3
# A finished run is returned once, so keep more of it than a progress report does.
RESULT_CHARS = 20000
_UNREAD = object()  # None is a valid execution count for an unrun cell.
TEXT_TYPES = ("text/plain", "text/markdown", "text/latex")
ANSI = re.compile(r"\x1b\[[0-9;]*m")

MESSAGES = {
    "running": "Still running. This is not an error. Call cell_status to follow it. "
    "Do not run the cell again.",
    "queued": "Waiting for an earlier cell to finish. Call cell_status to follow it. "
    "Do not run the cell again.",
    "finished": "Finished.",
    "error": "The cell raised an error.",
    "rejected": "Colab rejected this server's last run request. A browser run may "
    "have produced the same execution number and output. Check the Colab tab "
    "before retrying.",
    "not_run": "No output and no execution number. The cell has not run, or someone "
    "started it in the browser and it has not printed anything yet.",
    "unknown": "This server did not see the run end. The cell may still be running. "
    "Compare a later cell_status, or look at the Colab tab, before running it again.",
}


class Run:
    """One execution started by this server. The task outlives the client call."""

    def __init__(self):
        self.task = None
        self.started = time.monotonic()
        self.ended = None
        self.failed = False
        self.execution_count_at_failure = _UNREAD
        self.output_digest_at_failure = None

    def observe_cell(self, cell):
        """Return whether a browser execution has superseded this rejection."""
        if not self.failed or not cell:
            return False
        # Establish each baseline on its first reliable read. Colab explicitly
        # clears the execution number to None when it queues a cell.
        if "execution_count" in cell:
            count = cell["execution_count"]
            if self.execution_count_at_failure is _UNREAD:
                self.execution_count_at_failure = count
            elif count != self.execution_count_at_failure:
                return True

        # A restarted runtime can reuse the number. Compare the full output,
        # including images, without retaining the output itself.
        outputs = cell.get("outputs")
        if not isinstance(outputs, list):
            return False
        data = json.dumps(outputs, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(data.encode()).digest()
        if self.output_digest_at_failure is None:
            self.output_digest_at_failure = digest
        return digest != self.output_digest_at_failure

    @property
    def active(self):
        return self.ended is None

    @property
    def seconds(self):
        return round((self.ended or time.monotonic()) - self.started)


def state_of(run, cell, earlier_active=False):
    """Colab has no state field, so derive it.

    Colab clears the outputs and execution number when it queues a cell, and sets
    the number when the run ends.
    """
    if run and run.active:
        return "queued" if earlier_active else "running"
    cell = cell or {}
    outputs = cell.get("outputs") or []
    if any(o.get("output_type") == "error" for o in outputs if isinstance(o, dict)):
        return "error"
    if cell.get("execution_count") is not None:
        return "finished"
    return "unknown" if run or outputs else "not_run"


def _text(value):
    return "".join(map(str, value)) if isinstance(value, list) else str(value or "")


def _screen(text):
    """Show what a terminal would: progress bars rewrite their line with \\r."""
    lines = ANSI.sub("", text).replace("\r\n", "\n").split("\n")
    return "\n".join(line.rstrip("\r").rsplit("\r", 1)[-1] for line in lines)


def _compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _json_tail(text, limit):
    """Choose a suffix of the original string that fits after JSON escaping."""
    suffix = text[-limit:] if limit else ""
    if len(_compact(suffix)) - 2 <= limit:
        return suffix
    # Measure at most the last 20k characters, even for a multi-megabyte stream.
    lo, hi = 0, len(suffix)
    while lo < hi:
        mid = (lo + hi) // 2
        if len(_compact(suffix[mid:])) - 2 > limit:
            lo = mid + 1
        else:
            hi = mid
    return suffix[lo:]


def latest(outputs, limit=STATUS_CHARS, images=STATUS_IMAGES, *, encoded=False):
    """Keep the newest output within the limit. Say what was left out."""
    kept, skipped = [], 0

    def tail(text):
        nonlocal limit
        if encoded:
            short = _json_tail(text, limit)
            limit -= len(_compact(short)) - 2
        else:
            short = text[-limit:] if limit else ""
            limit -= len(short)
        cut = len(text) - len(short)
        return f"[{cut} earlier characters omitted]\n{short}" if cut else short

    for output in reversed(outputs):
        if not isinstance(output, dict):
            continue
        kind = output.get("output_type")
        data = output.get("data")
        pictures = [m for m in IMAGE_TYPES if isinstance(data, dict) and m in data]
        if not limit and not (pictures and images):
            skipped += 1
            continue
        before = limit
        item = {"output_type": kind}
        if kind == "stream":
            item["text"] = tail(_screen(_text(output.get("text"))))
        elif kind == "error":
            trace = output.get("traceback") or []
            if isinstance(trace, list):
                trace = "\n".join(map(str, trace))
            for key in ("ename", "evalue"):
                item[key] = tail(_screen(_text(output.get(key))))
            item["traceback"] = tail(_screen(str(trace)))
        elif isinstance(data, dict):
            shown = {m: tail(_text(data[m])) for m in TEXT_TYPES if m in data}
            for mime in pictures:
                shown[mime] = data[mime] if images else OMITTED_IMAGE
                images = max(0, images - 1)
            item["data"] = shown
            left_out = sorted(data.keys() - shown.keys())
            if left_out:
                item["omitted_types"] = left_out
        if encoded:
            # Some tabs send each line as a separate stream. Charge the keys,
            # separators and omission markers too, before taking an older item.
            limit = max(0, before - len(_compact(item)) - 1)
        kept.append(item)
    return kept[::-1], skipped


def _fit_cells(originals, remaining):
    """Always work from the original output lists, including on a tighter second pass."""
    for cell, outputs in reversed(originals):
        cell["outputs"], skipped = latest(outputs, remaining, MAX_IMAGES, encoded=True)
        remaining = max(0, remaining - len(_compact(cell["outputs"])))
        if skipped:
            cell["earlier_outputs_omitted"] = skipped


def _shorten(text, limit):
    """Preserve ordinary notebook results and provide a tail for unknown formats."""
    try:
        payload = json.loads(text)
    except (ValueError, RecursionError):
        cut = len(text) - limit
        return f"[{cut} earlier characters omitted]\n{text[cut:]}"
    cells = list(cells_with_outputs(payload))
    originals = []
    for cell in cells:
        outputs = cell["outputs"]
        # Do not erase an unfamiliar frontend's output by guessing its shape.
        if any(
            not isinstance(item, dict)
            or (
                item.get("output_type") not in ("stream", "error")
                and not isinstance(item.get("data"), dict)
            )
            for item in outputs
        ):
            continue
        originals.append((cell, outputs))
    _fit_cells(originals, limit)
    preview = _compact(payload)
    if originals and limit + 512 < len(preview) < 2 * limit:
        # Allow for cell metadata and picture references outside the text budget.
        _fit_cells(originals, limit - (len(preview) - limit))
        preview = _compact(payload)
    if len(preview) <= limit + 512:
        return preview
    if originals and len(originals) == len(cells):
        # Oversized cell metadata must not bury the last execution error in raw JSON.
        cell, outputs = next(
            (pair for pair in reversed(originals) if pair[1]), originals[-1]
        )
        summary = {"metadata_omitted": True}
        for key in ("cellId", "id"):
            if isinstance(cell.get(key), str) and len(cell[key]) <= 128:
                summary[key] = cell[key]
        _fit_cells([(summary, outputs)], limit)
        if len(_compact(summary)) > limit + 512:
            _fit_cells([(summary, outputs)], limit // 2)
        if isinstance(payload, list):
            return _compact([summary])
        if "outputs" not in payload:
            return _compact({"cells": [summary]})
        return _compact(summary)
    # Preserve unfamiliar results as a bounded, valid JSON string.
    tail = _json_tail(text, limit)
    return _compact({"earlier_characters_omitted": len(text) - len(tail), "tail": tail})


def finished_result(result):
    """Share one text budget across the result. Encoded images have separate limits."""
    result = with_images(result)
    blocks = list(result.content)
    size = sum(len(b.text) for b in blocks if isinstance(b, TextContent))
    if size <= RESULT_CHARS:
        if result.structured_content is None:
            return result
        # The tab may supply only structured data or a short caption alongside it.
        structured = json.dumps(result.structured_content, ensure_ascii=False)
        if len(structured) <= RESULT_CHARS:
            return result
        blocks.append(TextContent(text=structured))
    remaining = RESULT_CHARS
    content = []
    omitted = 0
    for block in reversed(blocks):
        if isinstance(block, TextContent):
            if not remaining:
                omitted += 1
                continue
            if len(block.text) > remaining:
                block = block.model_copy(
                    update={"text": _shorten(block.text, remaining)}
                )
            remaining = max(0, remaining - len(block.text))
        content.append(block)
    if omitted:
        content.append(TextContent(text=f"[{omitted} earlier text blocks omitted]"))
    return result.model_copy(
        update={"content": content[::-1], "structured_content": None}
    )


def report(cell_id, state, run=None, cell=None, note=None):
    """Same JSON text shape as Colab's own results, so every client shows it."""
    payload = {"cellId": cell_id, "state": state}
    if run:
        payload["seconds"] = run.seconds
    payload["message"] = " ".join(filter(None, (note, MESSAGES[state])))
    if cell:
        payload["outputs"], skipped = latest(cell.get("outputs") or [])
        if skipped:
            payload["earlier_outputs_omitted"] = skipped
    text = json.dumps(payload, ensure_ascii=False)
    return with_images(CallToolResult(content=[TextContent(text=text)]))
