import asyncio
import inspect
import os
from pathlib import Path
from unittest.mock import AsyncMock

import docstring_parser
import pytest
from PIL import Image

from astrbot_plugin_latex_render_under_test.rendering.models import (
    RenderFailure,
    RenderResult,
)


def call(collect_results, generator):
    return asyncio.run(collect_results(generator))[0]


def test_last_tool_schema_excludes_content_and_identity(plugin):
    parsed = docstring_parser.parse(inspect.getdoc(plugin.latex_render_last_tool))
    assert [(p.arg_name, p.type_name) for p in parsed.params] == [
        ("template", "string"),
        ("layout", "string"),
        ("font_scale", "number"),
        ("page", "number"),
    ]


def test_reflow_preserves_exact_source_and_sticky_options(
    plugin, fake_event_type, collect_results
):
    original = "  一段正文\n\n" + r"$$\int_0^1 x\,dx$$" + "\n"
    render = plugin.pipeline.render_for_layout = AsyncMock(return_value=[object()])
    event = fake_event_type()
    plugin.config["enable_hidden_ctx_buffer"] = True
    call(
        collect_results,
        plugin.latex_render_to_image_tool(event, original, "novel", "single", 1.05),
    )
    plugin.config["default_template"] = "classic"
    other_turn = fake_event_type()
    response = call(
        collect_results, plugin.latex_render_last_tool(other_turn, font_scale=1.2)
    )
    assert "font_scale=1.2" in response and original.strip() not in response
    render.assert_awaited_with(
        original, "novel", "user-1", False, "single", font_scale=1.2
    )
    call(
        collect_results,
        plugin.latex_render_last_tool(event, layout="auto", template="aurora"),
    )
    render.assert_awaited_with(
        original, "aurora", "user-1", False, "auto", font_scale=1.2
    )
    status = call(collect_results, plugin.latex_render_last_tool(other_turn))
    assert "aurora" in status and "font_scale=1.2" in status
    assert original.strip() not in status and render.await_count == 3
    assert not plugin.preferences.entries
    assert len(plugin.hidden_context._items[event.unified_msg_origin]) == 1
    assert len(other_turn.sent) == 1


def test_last_is_scoped_and_refuses_missing_identity(
    plugin, fake_event_type, collect_results
):
    render = plugin.pipeline.render_for_layout = AsyncMock(return_value=[object()])
    for event in (
        fake_event_type(),
        fake_event_type(user_id=None),
        fake_event_type(unified_msg_origin=""),
    ):
        call(
            collect_results,
            plugin.latex_render_to_image_tool(event, "original", "classic"),
        )
    for other in (
        fake_event_type(user_id="another"),
        fake_event_type(unified_msg_origin="other"),
        fake_event_type(user_id=None),
        fake_event_type(unified_msg_origin=""),
    ):
        message = call(
            collect_results, plugin.latex_render_last_tool(other, font_scale=1.15)
        )
        assert "没有" in message and "original" not in message
        assert not other.sent
    assert render.await_count == 3


def test_only_completed_sends_replace_the_last_render(
    plugin, fake_event_type, collect_results
):
    render = plugin.pipeline.render_for_layout = AsyncMock(return_value=[object()])
    event = fake_event_type()
    call(collect_results, plugin.latex_render_to_image_tool(event, "first", "classic"))
    event.send = AsyncMock(side_effect=[None, RuntimeError("offline")])
    render.return_value = [object(), object()]
    call(collect_results, plugin.latex_render_to_image_tool(event, "partial", "novel"))
    render.side_effect = RenderFailure("resource_limit", "超限")
    assert "超限" in call(
        collect_results, plugin.latex_render_last_tool(event, font_scale=1.4)
    )
    assert render.await_args.args[:2] == ("first", "classic")
    render.side_effect = None
    event.send = AsyncMock()
    call(collect_results, plugin.latex_render_last_tool(event, layout="single"))
    render.assert_awaited_with(
        "first", "classic", "user-1", False, "single", font_scale=1.0
    )


def test_last_expires_evicts_and_clears_on_unload(
    plugin, fake_event_type, collect_results
):
    from astrbot_plugin_latex_render_under_test.application.recent import RecentRenders

    plugin.pipeline.render_for_layout = AsyncMock(return_value=[object()])
    first, second = fake_event_type(), fake_event_type(user_id="second")

    async def run():
        recent = plugin.actions.recent = RecentRenders(ttl=0.03, capacity=1)
        for event in (first, second):
            await collect_results(
                plugin.latex_render_to_image_tool(event, "unique-source", "classic")
            )
        assert recent.get(first) is None and recent.get(second) is not None
        assert "unique-source" not in repr(recent.get(second))
        await asyncio.sleep(0.06)
        assert not recent._items
        await collect_results(
            plugin.latex_render_to_image_tool(first, "another", "classic")
        )
        plugin.browser.stop = AsyncMock()
        await plugin.terminate()
        assert not recent._items

    asyncio.run(run())


@pytest.mark.parametrize(
    "bad",
    [
        {"page": 3},
        {"page": -1},
        {"page": 1.5},
        {"page": True},
        {"page": 1, "font_scale": 1.2},
        {"layout": "nonsense"},
        {"font_scale": float("nan")},
        {"font_scale": -1},
    ],
)
def test_invalid_last_request_never_sends_or_rerenders(
    plugin, fake_event_type, collect_results, bad
):
    render = plugin.pipeline.render_for_layout = AsyncMock(return_value=[object()])
    event = fake_event_type()
    call(collect_results, plugin.latex_render_to_image_tool(event, "first", "classic"))
    message = call(collect_results, plugin.latex_render_last_tool(event, **bad))
    assert "⚠" in message
    assert len(event.sent) == render.await_count == 1


def test_missing_page_does_not_silently_repaginate(
    plugin, fake_event_type, collect_results
):
    render = plugin.pipeline.render_for_layout = AsyncMock(
        return_value=RenderResult(images=[object()], template="classic")
    )
    event = fake_event_type()
    call(collect_results, plugin.latex_render_to_image_tool(event, "first", "classic"))
    assert "失效" in call(collect_results, plugin.latex_render_last_tool(event, page=1))
    assert len(event.sent) == render.await_count == 1


@pytest.mark.skipif(
    os.environ.get("ASTRBOT_LATEX_RENDER_INTEGRATION") != "1",
    reason="需要本地 Chromium",
)
def test_last_real_reflow_and_exact_page_resend(
    plugin, fake_event_type, collect_results
):
    from astrbot_plugin_latex_render_under_test.rendering import renderer

    event = fake_event_type()
    plugin.config["max_page_height"] = 1200
    source = "\n\n".join(
        f"第 {i} 行，一段带公式 $a^2+b^2=c^2$ 的中文说明。" for i in range(24)
    )

    def first_line_height(image):
        # Count the first line's ink, not canvas height: reflow can add pages.
        area = image.convert("L").crop((80, 90, 450, 420))
        rows = area.point(lambda value: 255 if value < 150 else 0).getprojection()[1]
        start = rows.index(1)
        end = next(i for i in range(start, len(rows) - 4) if not any(rows[i : i + 5]))
        return end - start

    async def run():
        try:
            await collect_results(
                plugin.latex_render_to_image_tool(event, source, "classic")
            )
            assert len(event.sent) >= 2
            with Image.open(event.sent[0].payload[0].path) as original:
                original_band = first_line_height(original)
            event.sent.clear()
            result = await collect_results(
                plugin.latex_render_last_tool(event, font_scale=1.25)
            )
            assert "font_scale=1.25" in result[0] and len(event.sent) >= 2
            assert plugin.pipeline.last_metrics["math_count"] == 24
            with Image.open(event.sent[0].payload[0].path) as reflowed:
                assert first_line_height(reflowed) > original_band * 1.1
            path = Path(event.sent[1].payload[0].path)
            data = path.read_bytes()
            event.sent.clear()
            await renderer.close_browser()
            result = await collect_results(
                plugin.latex_render_last_tool(event, page=2.0)
            )
            assert "第 2 页" in result[0] and len(event.sent) == 1
            assert Path(event.sent[0].payload[0].path) == path
            assert path.read_bytes() == data
            assert not renderer.get_renderer_status()["browser_connected"]
        finally:
            await renderer.close_browser()

    asyncio.run(run())


@pytest.mark.parametrize(
    "name,variable,size",
    [
        ("classic", "--classic-font-size", "27.5"),
        ("aurora", "--classic-font-size", "23.75"),
        ("paper", "--paper-font-size", "20"),
    ],
)
def test_sparse_config_scales_the_builtin_css_default(plugin, name, variable, size):
    html = plugin.templates.apply("正文", name, font_scale=1.25)
    assert f"{variable}: {size}px;" in html
