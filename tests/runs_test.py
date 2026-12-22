# SPDX-License-Identifier: Apache-2.0
"""Long runs, duplicate runs and images, against a simulated Colab page."""

import asyncio
import base64
import json
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, Mock

import pytest
from mcp_types import CallToolResult, TextContent
from session_test import call, respond, tab

from colab_mcp.images import MAX_BASE64, MAX_IMAGES, with_images
from colab_mcp.runs import (
    READ_TIMEOUT,
    RESULT_CHARS,
    RUN_WAIT,
    STATUS_CHARS,
    finished_result,
    latest,
    report,
)
from colab_mcp.session import Bridge
from colab_mcp.tools import CLOSE, OPEN, STATUS

PNG = base64.b64encode(b"\x89PNG test").decode()


def spec(name, required=(), **properties):
    return {
        "name": name,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": list(required),
        },
    }


RUN = spec("run_code_cell", ["cellId"], cellId={"type": "string"})
READ = spec(
    "get_cells",
    includeOutputs={"type": "boolean"},
    cellIndexStart={"type": "integer"},
    cellIndexEnd={"type": "integer"},
)


def stream(text):
    return {"output_type": "stream", "name": "stdout", "text": [text]}


def picture(data=PNG, mime="image/png"):
    return {
        "output_type": "display_data",
        "data": {"text/plain": ["<Fig>"], mime: data},
    }


class Page:
    """Answers get_cells at once. Answers a run only when the test ends it."""

    def __init__(self, *ids):
        self.cells = {i: {"id": i, "execution_count": None, "outputs": []} for i in ids}
        self.waiting = {}
        self.started = []
        self.reads = []

    async def serve(self, ws):
        self.ws = ws
        async for raw in ws:
            request = json.loads(raw)
            if request.get("method") != "tools/call":
                continue
            name, args = request["params"]["name"], request["params"]["arguments"]
            if name == "run_code_cell":
                self.started.append(args["cellId"])
                self.waiting[args["cellId"]] = request
                continue
            self.reads.append(args)
            cells = list(self.cells.values())
            if "cellIndexStart" in args:
                cells = cells[args["cellIndexStart"] : args["cellIndexEnd"] + 1]
            if not args.get("includeOutputs"):
                cells = [{"id": cell["id"]} for cell in cells]
            await self.answer(request, {"cells": cells})

    async def answer(self, request, payload):
        content = [{"type": "text", "text": json.dumps(payload)}]
        await respond(self.ws, request, {"content": content})

    async def end(self, cell_id, *outputs):
        cell = self.cells[cell_id]
        cell["outputs"] += outputs
        cell["execution_count"] = 1
        await self.answer(self.waiting.pop(cell_id), {"outputs": cell["outputs"]})


@asynccontextmanager
async def serving(notebook, page, offered=(RUN, READ)):
    async with tab(notebook, offered=list(offered)) as ws:
        task = asyncio.create_task(page.serve(ws))
        try:
            yield page
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


@pytest.fixture
def browser(monkeypatch):
    monkeypatch.setattr("webbrowser.open_new", Mock(return_value=True))


@asynccontextmanager
async def notebook(*ids, offered=(RUN, READ)):
    async with asyncio.timeout(20), Bridge() as bridge:
        await call(bridge, OPEN)
        async with serving(bridge.sessions["default"], Page(*ids), offered) as page:
            yield bridge, page


def body(result):
    assert not result.is_error and result.structured_content is None
    return json.loads(result.content[0].text)


async def status(bridge, cell_id, **kwargs):
    return body(await call(bridge, "cell_status", cellId=cell_id, **kwargs))


@pytest.mark.asyncio
async def test_long_run_reports_progress_then_result(browser):
    async with notebook("other", "a") as (bridge, page):
        page.cells["a"]["outputs"] = [stream("step 1\n")]
        first = body(await call(bridge, "run_code_cell", cellId="a", timeout=1))
        assert first["state"] == "running" and "Do not run" in first["message"]
        assert first["outputs"][0]["text"] == "step 1\n"
        # Only the requested cell's outputs are transferred.
        assert page.reads[-1]["cellIndexStart"] == page.reads[-1]["cellIndexEnd"] == 1
        state = (await call(bridge, STATUS)).structured_content
        assert state["running"] == ["a"] and state["connected"]

        waiting = asyncio.create_task(status(bridge, "a", wait_seconds=10))
        await asyncio.sleep(0.1)
        assert not waiting.done()
        await page.end("a", stream("step 2\n"))
        done = await waiting
        assert done["state"] == "finished"
        assert [o["text"] for o in done["outputs"]] == ["step 1\n", "step 2\n"]
        assert page.started == ["a"]
        assert bridge.sessions["default"].runs["a"].task is None
        assert "running" not in (await call(bridge, STATUS)).structured_content


@pytest.mark.asyncio
async def test_slow_progress_read_keeps_run_alive(browser, monkeypatch):
    assert RUN_WAIT + READ_TIMEOUT < 60
    async with notebook("a") as (bridge, page):
        book = bridge.sessions["default"]
        with monkeypatch.context() as patch:
            patch.setattr("colab_mcp.session.RUN_WAIT", 0.1)
            patch.setattr("colab_mcp.session.READ_TIMEOUT", 0.1)
            blocked = asyncio.Event()

            async def slow_read(cell_id):
                await blocked.wait()

            patch.setattr(book, "read_cell", slow_read)
            async with asyncio.timeout(3):
                result = body(await call(bridge, "run_code_cell", cellId="a"))
                assert (
                    result["state"] == "running" and "unavailable" in result["message"]
                )
                again = body(await call(bridge, "execute_cell", cellId="a"))
                assert "Not started again" in again["message"]
        assert page.started == ["a"]
        await page.end("a", stream("done"))
        assert (await status(bridge, "a", wait_seconds=5))["state"] == "finished"


@pytest.mark.asyncio
@pytest.mark.parametrize("rpc_error", [False, True])
@pytest.mark.parametrize("previous,check_first", [(7, True), (7, False), (None, True)])
async def test_rejection_only_applies_until_browser_rerun(
    browser, rpc_error, previous, check_first
):
    async with notebook("a") as (bridge, page):
        page.cells["a"].update(execution_count=previous, outputs=[stream("old output")])
        running = asyncio.create_task(call(bridge, "run_code_cell", cellId="a"))
        while not page.waiting:
            await asyncio.sleep(0.01)
        request = page.waiting.pop("a")
        if rpc_error:
            await page.ws.send(
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": request["id"],
                        "error": {"code": -32602, "message": "Rejected"},
                    }
                )
            )
        else:
            await respond(page.ws, request, {"content": [], "isError": True})
        assert (await running).is_error
        # A browser run can finish before the first status request.
        if check_first:
            for _ in range(2):
                current = await status(bridge, "a")
                assert current["state"] == "rejected" and "outputs" not in current
                assert "raised an error" not in current["message"]

        # A different execution number is sufficient even with identical output.
        page.cells["a"]["execution_count"] = 8
        for _ in range(2):
            current = await status(bridge, "a")
            assert current["state"] == "finished"
            assert current["outputs"][0]["text"] == "old output"
            assert "seconds" not in current
        assert page.started == ["a"]


async def reject_cell(bridge, page):
    running = asyncio.create_task(call(bridge, "execute_cell", cellId="a"))
    while not page.waiting:
        await asyncio.sleep(0.01)
    await respond(page.ws, page.waiting.pop("a"), {"content": [], "isError": True})
    result = await running
    assert result.is_error and not result.content


@pytest.mark.asyncio
async def test_rerun_reuses_number_with_different_output(browser):
    async with notebook("a") as (bridge, page):
        page.cells["a"].update(execution_count=1, outputs=[stream("old")])
        await reject_cell(bridge, page)
        # The runtime restarted and completed its first cell between polls.
        page.cells["a"]["outputs"] = [stream("new")]
        current = await status(bridge, "a")
        assert current["state"] == "finished" and "seconds" not in current
        assert current["outputs"][0]["text"] == "new"
        assert page.started == ["a"]


@pytest.mark.asyncio
async def test_rejection_compares_full_output_without_retaining_it(browser):
    async with notebook("a") as (bridge, page):
        tail = "x" * STATUS_CHARS
        page.cells["a"].update(execution_count=1, outputs=[stream("old" + tail)])
        await reject_cell(bridge, page)
        run = bridge.sessions["default"].runs["a"]
        assert run.task is None and len(run.output_digest_at_failure) == 32
        assert tail not in repr(vars(run))
        # A partial read is not evidence that Colab cleared the output.
        del page.cells["a"]["outputs"]
        assert (await status(bridge, "a"))["state"] == "rejected"
        page.cells["a"]["outputs"] = [stream("new" + tail)]
        assert (await status(bridge, "a"))["state"] == "finished"


@pytest.mark.asyncio
async def test_rejection_without_output_support(browser):
    async with notebook("a", offered=(RUN, spec("get_cells"))) as (bridge, page):
        await reject_cell(bridge, page)
        current = await status(bridge, "a")
        assert current["state"] == "rejected" and "outputs" not in current
        assert page.reads == []


@pytest.mark.asyncio
async def test_rejection_hides_unchanged_error_but_reports_a_new_one(browser):
    async with notebook("a") as (bridge, page):
        old = {"output_type": "error", "ename": "ValueError", "evalue": "old"}
        page.cells["a"].update(execution_count=1, outputs=[old])
        await reject_cell(bridge, page)
        page.cells["a"]["outputs"] = [dict(reversed(old.items()))]
        current = await status(bridge, "a")
        assert current["state"] == "rejected" and "outputs" not in current
        assert "Colab tab" in current["message"]
        page.cells["a"]["outputs"] = [dict(old, evalue="new")]
        current = await status(bridge, "a")
        assert current["state"] == "error"
        assert current["outputs"][0]["evalue"] == "new"


@pytest.mark.asyncio
async def test_cleared_number_retires_rejection_even_if_both_values_recur(browser):
    async with notebook("a") as (bridge, page):
        page.cells["a"]["execution_count"] = 1
        await reject_cell(bridge, page)
        page.cells["a"]["execution_count"] = None
        assert (await status(bridge, "a"))["state"] == "not_run"
        page.cells["a"]["execution_count"] = 1
        assert (await status(bridge, "a"))["state"] == "finished"


@pytest.mark.asyncio
async def test_rejection_uses_first_reliable_read(browser, monkeypatch):
    async with notebook("a") as (bridge, page):
        page.cells["a"].update(execution_count=7, outputs=[stream("old output")])
        with monkeypatch.context() as patch:
            book = bridge.sessions["default"]
            patch.setattr(book, "read_cell", AsyncMock(side_effect=TimeoutError))
            await reject_cell(bridge, page)
            book.read_cell.assert_awaited_once_with("a")

        for _ in range(2):
            current = await status(bridge, "a")
            assert current["state"] == "rejected" and "outputs" not in current
        page.cells["a"]["outputs"] = [stream("new output")]
        current = await status(bridge, "a")
        assert current["state"] == "finished"
        assert current["outputs"][0]["text"] == "new output"


@pytest.mark.asyncio
async def test_short_run_returns_colab_result(browser):
    async with notebook("a") as (bridge, page):
        run = asyncio.create_task(call(bridge, "execute_cell", cellId="a"))
        while not page.waiting:
            await asyncio.sleep(0.01)
        await page.end("a", stream("hi\n"))
        assert body(await run) == {"outputs": [stream("hi\n")]}
        assert page.reads == []


@pytest.mark.asyncio
async def test_active_cell_is_never_started_twice(browser):
    async with notebook("a") as (bridge, page):
        await call(bridge, "run_code_cell", cellId="a", timeout=1)
        again = await asyncio.gather(
            *(call(bridge, "run_code_cell", cellId="a") for _ in range(3))
        )
        assert all("Not started again" in body(r)["message"] for r in again)
        assert page.started == ["a"]
        await page.end("a")
        await status(bridge, "a", wait_seconds=5)
        # A finished cell can run again.
        await call(bridge, "run_code_cell", cellId="a", timeout=1)
        assert page.started == ["a", "a"]


@pytest.mark.asyncio
async def test_queued_cell_waits_for_the_earlier_one(browser):
    async with notebook("a", "b") as (bridge, page):
        await call(bridge, "run_code_cell", cellId="a", timeout=1)
        queued = body(await call(bridge, "run_code_cell", cellId="b", timeout=1))
        assert queued["state"] == "queued" and queued["outputs"] == []
        await page.end("a")
        await status(bridge, "a", wait_seconds=5)
        assert (await status(bridge, "b"))["state"] == "running"


@pytest.mark.asyncio
async def test_cancelled_client_call_keeps_the_run(browser):
    async with notebook("a") as (bridge, page):
        run = asyncio.create_task(call(bridge, "run_code_cell", cellId="a"))
        while not page.waiting:
            await asyncio.sleep(0.01)
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        assert (await status(bridge, "a"))["state"] == "running"
        await page.end("a", {"output_type": "error", "ename": "E", "evalue": "boom"})
        failed = await status(bridge, "a", wait_seconds=5)
        assert failed["state"] == "error" and failed["outputs"][0]["evalue"] == "boom"


@pytest.mark.asyncio
async def test_lost_connection_is_not_reported_as_finished(browser):
    async with asyncio.timeout(20), Bridge() as bridge:
        await call(bridge, OPEN)
        book, page = bridge.sessions["default"], Page("a")
        async with serving(book, page):
            await call(bridge, "run_code_cell", cellId="a", timeout=1)
        assert (await call(bridge, "cell_status", cellId="a")).is_error
        async with serving(book, page):
            assert (await status(bridge, "a"))["state"] == "unknown"
            page.cells["a"]["execution_count"] = 3
            assert (await status(bridge, "a"))["state"] == "finished"


@pytest.mark.asyncio
async def test_disconnect_while_waiting_for_status(browser):
    async with asyncio.timeout(20), Bridge() as bridge:
        await call(bridge, OPEN)
        async with serving(bridge.sessions["default"], Page("a")):
            await call(bridge, "run_code_cell", cellId="a", timeout=1)
            waiting = asyncio.create_task(
                call(bridge, "cell_status", cellId="a", wait_seconds=10)
            )
            await asyncio.sleep(0.1)
        result = await waiting
        assert result.is_error and "reconnecting" in result.content[0].text


@pytest.mark.asyncio
async def test_cells_this_server_did_not_run(browser):
    async with notebook("a") as (bridge, page):
        assert (await status(bridge, "a"))["state"] == "not_run"
        page.cells["a"]["outputs"] = [stream("x")]
        assert (await status(bridge, "a"))["state"] == "unknown"
        page.cells["a"]["execution_count"] = 2
        assert (await status(bridge, "a", wait_seconds=60))["state"] == "finished"
        assert (await call(bridge, "cell_status", cellId="gone")).is_error
        assert (await call(bridge, "cell_status")).is_error


@pytest.mark.asyncio
async def test_frontend_without_outputs_keeps_the_result(browser):
    async with notebook("a", offered=(RUN, spec("get_cells"))) as (bridge, page):
        running = body(await call(bridge, "run_code_cell", cellId="a", timeout=1))
        assert running["state"] == "running" and "outputs" not in running
        await page.end("a", stream("late"))
        done = await status(bridge, "a", wait_seconds=5)
        assert done == {"outputs": [stream("late")]}
        assert (await call(bridge, "cell_status", cellId="b")).is_error


@pytest.mark.asyncio
async def test_disconnect_during_a_run_ends_cleanly(browser):
    async with asyncio.timeout(20), Bridge() as bridge:
        await call(bridge, OPEN)
        book = bridge.sessions["default"]
        async with serving(book, Page("a")) as page:
            run = asyncio.create_task(call(bridge, "run_code_cell", cellId="a"))
            while not page.waiting:
                await asyncio.sleep(0.01)
            task = book.runs["a"].task
            await call(bridge, CLOSE)
            assert (await run).is_error
        assert task.done() and not book.runs["a"].active


@pytest.mark.asyncio
async def test_images_reach_the_client_as_images(browser):
    async with notebook("a") as (bridge, page):
        run = asyncio.create_task(call(bridge, "run_code_cell", cellId="a"))
        while not page.waiting:
            await asyncio.sleep(0.01)
        await page.end("a", picture(PNG[:4] + "\n" + PNG[4:] + "\n"))
        for result in (await run, await call(bridge, "cell_status", cellId="a")):
            assert [c.type for c in result.content] == ["text", "image"]
            assert result.content[1].data == PNG
            assert PNG[:4] not in result.content[0].text
            assert "[image 1 attached]" in result.content[0].text


def convert(*outputs, **kwargs):
    text = json.dumps({"outputs": list(outputs)})
    return with_images(CallToolResult(content=[TextContent(text=text)], **kwargs))


def test_image_limits_and_damage():
    many = convert(*[picture()] * (MAX_IMAGES + 2))
    assert sum(c.type == "image" for c in many.content) == MAX_IMAGES
    assert "not attached" in many.content[0].text
    for data, note in (("@@", "unreadable"), ("A" * (MAX_BASE64 + 4), "too large")):
        result = convert(picture(data))
        assert len(result.content) == 1 and note in result.content[0].text
    assert convert(picture(mime="image/jpeg")).content[1].mime_type == "image/jpeg"
    both = convert(picture(), structured_content={"outputs": []}, is_error=True)
    assert both.structured_content is None and both.is_error
    plain = CallToolResult(content=[TextContent(text="image/png, not JSON")])
    assert with_images(plain) is plain


def test_image_mime_in_source_preserves_structured_data():
    cells = {"cells": [{"id": "a", "source": ["print('image/png')"]}]}
    result = CallToolResult(
        content=[TextContent(text=json.dumps(cells))], structured_content=cells
    )
    assert with_images(result) is result


def test_images_in_structured_only_and_list_results():
    cells = [{"id": "a", "outputs": [picture([PNG[:4], PNG[4:]])]}]
    structured = CallToolResult(content=[], structured_content={"cells": cells})
    listed = CallToolResult(content=[TextContent(text=json.dumps(cells))])
    for original in (structured, listed):
        converted = with_images(original)
        assert converted.structured_content is None
        assert converted.content[1].data == PNG
        assert PNG[:4] not in converted.content[0].text
    assert structured.structured_content["cells"] == cells
    assert "unreadable" in convert(picture([None])).content[0].text


def test_status_distinguishes_omitted_images_and_bounds_error_text():
    cell = {
        "outputs": [picture()] * 4
        + [{"output_type": "error", "ename": "E", "evalue": "x" * 50000}]
    }
    failed = report("a", "error", cell=cell)
    assert len(failed.content) == 4
    assert "unreadable" not in failed.content[0].text
    error = body(failed)["outputs"][-1]
    assert error["evalue"].count("x") == STATUS_CHARS - len(error["ename"])
    assert "characters omitted" in error["evalue"]
    progress = report("a", "running", cell={"outputs": [picture()] * 4})
    assert "earlier image omitted" in progress.content[0].text
    assert len(progress.content) == 4


def test_latest_output_is_short_and_says_what_is_missing():
    bar = stream("".join(f"\r{i}%" for i in range(101)) + "\n\x1b[31mred\x1b[0m\r\n")
    assert latest([bar])[0][0]["text"] == "100%\nred\n"
    items, skipped = latest(
        [stream("old"), stream("x" * 50), stream("y" * 8)], limit=20
    )
    assert skipped == 1 and items[1]["text"] == "y" * 8
    assert items[0]["text"] == "[38 earlier characters omitted]\n" + "x" * 12
    table = {
        "output_type": "execute_result",
        "data": {"text/plain": ["a"], "text/html": ["<table>"]},
    }
    assert latest([table])[0] == [
        {
            "output_type": "execute_result",
            "data": {"text/plain": "a"},
            "omitted_types": ["text/html"],
        }
    ]
    pictures, _ = latest([picture("1"), picture("2"), picture("3")], images=2)
    assert [p["data"]["image/png"] for p in pictures] == [
        "[earlier image omitted]",
        "2",
        "3",
    ]


@pytest.mark.asyncio
async def test_short_run_limits_text_and_keeps_attachments(browser):
    async with notebook("a") as (bridge, page):
        run = asyncio.create_task(call(bridge, "run_code_cell", cellId="a"))
        while not page.waiting:
            await asyncio.sleep(0.01)
        await page.end("a", stream("old"), picture(), stream("中" * 50000 + "END"))
        result = await run
        data = body(result)
        assert data["earlier_outputs_omitted"] == 1
        assert data["outputs"][-1]["text"].endswith("END")
        assert "earlier characters omitted" in result.content[0].text
        assert len(result.content[0].text) < RESULT_CHARS + 512
        assert result.content[1].data == PNG and PNG not in result.content[0].text


def test_finished_result_bounds_structured_only_and_multiple_blocks():
    large = {"outputs": [stream("x" * 50000 + "last")]}
    original = CallToolResult(content=[], structured_content=large)
    preview = body(finished_result(original))
    assert preview["outputs"][0]["text"].endswith("last")
    assert preview["outputs"][0]["text"].count("x") == RESULT_CHARS - 4
    assert len(original.structured_content["outputs"][0]["text"][0]) == 50004
    blocks = [TextContent(text=c * 14000) for c in "abc"]
    result = finished_result(
        CallToolResult(content=blocks, structured_content=large, is_error=True)
    )
    assert result.is_error and result.structured_content is None
    assert result.content[-1] == blocks[-1]
    assert "omitted" in result.content[0].text
    assert sum(len(b.text) for b in result.content) < RESULT_CHARS + 150
    short = CallToolResult(content=[TextContent(text="x" * RESULT_CHARS)])
    assert finished_result(short) is short


def test_large_result_keeps_small_rich_text_when_only_the_image_is_large():
    image = base64.b64encode(b"test" * 10000).decode()
    output = picture(image)
    output["data"]["text/html"] = "<b>keep</b>"
    original = CallToolResult(content=[], structured_content={"outputs": [output]})
    result = finished_result(original)
    assert result.content[1].data == image
    assert body(result)["outputs"][0]["data"]["text/html"] == "<b>keep</b>"


@pytest.mark.parametrize(
    "line", ["Epoch 12/50 loss: 0.123456\n", "a\n", '\t"\\\n', "中\n", "\x01"]
)
@pytest.mark.parametrize("failed", [True, False])
def test_long_short_lines_keep_outputs_and_error(line, failed):
    outputs = [stream(line * (400000 // len(line)) + "FINISH")]
    error = {
        "output_type": "error",
        "ename": "ValueError",
        "evalue": "bad input",
        "traceback": ["line 12"],
    }
    if failed:
        outputs.append(error)
    data = {"cellId": "run1", "outputs": outputs}
    result = finished_result(
        CallToolResult(content=[TextContent(text=json.dumps(data))])
    )
    preview = body(result)
    assert "tail" not in preview
    assert preview["cellId"] == "run1"
    assert preview["outputs"][0]["text"].endswith(line + "FINISH")
    assert preview["outputs"][0]["text"].count("omitted") == 1
    if failed:
        assert preview["outputs"][-1] == {**error, "traceback": "line 12"}
    assert len(result.content[0].text) <= RESULT_CHARS + 512


def test_fragmented_stream_respects_serialized_budget_and_keeps_error():
    outputs = [stream(f"step {i}\n") for i in range(15000)]
    outputs.append({"output_type": "error", "ename": "ValueError", "evalue": "bad"})
    original = CallToolResult(content=[], structured_content={"outputs": outputs})
    result = finished_result(original)
    data = body(result)
    assert data["outputs"][-1]["ename"] == "ValueError"
    assert data["outputs"][-2]["text"] == "step 14999\n"
    assert data["earlier_outputs_omitted"] + len(data["outputs"]) == len(outputs)
    assert len(result.content[0].text) <= RESULT_CHARS + 512


def test_large_result_preserves_cells_and_images_when_reducing_budget():
    cells = [{"id": str(i), "outputs": [stream("short")]} for i in range(12)]
    cells[-1]["outputs"] = [picture() for _ in range(MAX_IMAGES)] + [
        stream("epoch\n" * 70000),
        {"output_type": "error", "ename": "ValueError", "evalue": "bad"},
    ]
    result = finished_result(
        CallToolResult(content=[], structured_content={"cells": cells})
    )
    data = body(result)
    assert len(data["cells"]) == len(cells)
    last = data["cells"][-1]
    assert last["id"] == "11"
    assert last["outputs"][-1]["ename"] == "ValueError"
    assert last["outputs"][-2]["text"].count("omitted") == 1
    assert len(result.content) == MAX_IMAGES + 1
    assert len(result.content[0].text) <= RESULT_CHARS + 512


def test_large_metadata_does_not_hide_cell_error():
    payload = {
        "source": "a" * 60000,
        "outputs": [
            stream("step\n" * 90000),
            {"output_type": "error", "ename": "ValueError", "evalue": "bad"},
        ],
    }
    result = finished_result(CallToolResult(content=[], structured_content=payload))
    assert body(result)["outputs"][-1]["ename"] == "ValueError"
    assert body(result)["metadata_omitted"]
    assert len(result.content[0].text) <= RESULT_CHARS + 512


@pytest.mark.parametrize("nested", [True, False])
def test_unrecognized_json_is_still_bounded_and_valid(nested):
    data = {"message": ("\\" if nested else "a") * 90000 + "last"}
    text = json.dumps({"outputs": [data]} if nested else data)
    result = finished_result(CallToolResult(content=[TextContent(text=text)]))
    assert body(result)["earlier_characters_omitted"] > 0
    assert "last" in body(result)["tail"]
    assert len(result.content[0].text) < RESULT_CHARS + 100
