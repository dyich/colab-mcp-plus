# SPDX-License-Identifier: Apache-2.0
"""Return notebook images as MCP image blocks. In memory only, nothing is saved."""

import base64
import binascii
import json
from copy import deepcopy

from mcp_types import ImageContent, TextContent

IMAGE_TYPES = ("image/png", "image/jpeg")
MAX_IMAGES = 10
MAX_BASE64 = 5_000_000  # Per image. Larger ones are named in the text instead.
OMITTED_IMAGE = "[earlier image omitted]"


def cells_with_outputs(payload):
    """Find each output list, in one run's result or in a list of cells."""
    if isinstance(payload, dict):
        if isinstance(payload.get("outputs"), list):
            yield payload
        payload = payload.get("cells")
    if isinstance(payload, list):
        for cell in payload:
            if isinstance(cell, dict) and isinstance(cell.get("outputs"), list):
                yield cell


def image_fields(payload):
    for cell in cells_with_outputs(payload):
        for output in cell["outputs"]:
            data = output.get("data") if isinstance(output, dict) else None
            if isinstance(data, dict):
                for mime in IMAGE_TYPES:
                    if mime in data and data[mime] != OMITTED_IMAGE:
                        yield data, mime


def _attach(raw, mime, images):
    if len(images) >= MAX_IMAGES:
        return f"[not attached. Only the first {MAX_IMAGES} images are returned]"
    if isinstance(raw, list) and all(isinstance(part, str) for part in raw):
        raw = "".join(raw)
    encoded = "".join(raw.split()) if isinstance(raw, str) else ""
    if len(encoded) > MAX_BASE64:
        return "[image too large to attach. Lower the figure dpi or size]"
    try:
        if not base64.b64decode(encoded, validate=True):
            return "[unreadable image]"
    except (binascii.Error, ValueError):
        return "[unreadable image]"
    images.append(ImageContent(data=encoded, mime_type=mime))
    return f"[image {len(images)} attached]"


def _extract(payload, images):
    """Replace encoded images in the payload with short notes."""
    changed = False
    for data, mime in image_fields(payload):
        data[mime] = _attach(data[mime], mime, images)
        changed = True
    return changed


def with_images(result):
    """Leave results without images untouched."""
    images, content = [], []
    changed = False
    for block in result.content:
        if isinstance(block, TextContent) and any(m in block.text for m in IMAGE_TYPES):
            try:
                payload = json.loads(block.text)
            except (ValueError, RecursionError):
                payload = None
            if _extract(payload, images):
                block = block.model_copy(
                    update={"text": json.dumps(payload, ensure_ascii=False)}
                )
                changed = True
        content.append(block)
    if not changed:
        # Some peers only supply structured output. Never modify their original.
        if not any(image_fields(result.structured_content)):
            return result
        payload = deepcopy(result.structured_content)
        _extract(payload, images)
        content.append(TextContent(text=json.dumps(payload, ensure_ascii=False)))
    # Some clients show only structured_content when both exist, hiding the images.
    return result.model_copy(
        update={"content": content + images, "structured_content": None}
    )
