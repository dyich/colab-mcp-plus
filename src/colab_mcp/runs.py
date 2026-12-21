# SPDX-License-Identifier: Apache-2.0
"""Follow cell runs that outlast one client call. In memory only, nothing is saved."""

import hashlib
import json
import re
import time

from mcp_types import CallToolResult, TextContent

from .images import IMAGE_TYPES, OMITTED_IMAGE, with_images

# Clients stop waiting on their own. Codex does so after 60 seconds by default.
RUN_WAIT = 50
# Both progress reads share this budget after the wait.
READ_TIMEOUT = 5
STATUS_CHARS = 4000
STATUS_IMAGES = 3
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


def latest(outputs, limit=STATUS_CHARS, images=STATUS_IMAGES):
    """Keep the newest output within the limit. Say what was left out."""
    kept, skipped = [], 0

    def tail(text):
        nonlocal limit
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
        kept.append(item)
    return kept[::-1], skipped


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
