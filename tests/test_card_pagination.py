import asyncio
import os
from pathlib import Path

import pytest
from PIL import Image

from astrbot_plugin_latex_render_under_test.rendering import capture, renderer
from astrbot_plugin_latex_render_under_test.rendering.models import RenderOptions
from astrbot_plugin_latex_render_under_test.rendering.page_prepare import prepare_page


def test_explicit_auto_overrides_single(plugin, monkeypatch):
    plugin.config["default_layout"] = "single"

    async def inspect_options(*args, **kwargs):
        return plugin.pipeline.build_options(
            "", {}, False, kwargs["layout"], None, False
        ).layout

    monkeypatch.setattr(plugin.pipeline, "_render_inner", inspect_options)
    assert (
        asyncio.run(
            plugin.pipeline.render_for_layout("hi", "classic", None, False, "auto")
        )
        == "auto"
    )
    assert asyncio.run(plugin.pipeline.render("hi", "classic")) == "single"


def test_switch_does_not_change_other_chats(plugin, fake_event_type, collect_results):
    plugin.config["default_template"] = "classic"
    a = fake_event_type("/切换 novel", unified_msg_origin="chat:a")
    b = fake_event_type(unified_msg_origin="chat:b")
    asyncio.run(collect_results(plugin.cmd_switch_template(a)))
    assert plugin.actions.event_template(a) == "novel"
    assert plugin.actions.event_template(b) == "classic"


def test_oversized_first_group_cannot_emit_empty_page():
    group = {"top": 10, "bottom": 1110, "block_indexes": [0]}
    pages, hard = capture._pack_into_pages([group], 1000, 1)
    assert pages == [[0]]
    assert hard == {0}


browser_test = pytest.mark.skipif(
    os.environ.get("ASTRBOT_LATEX_RENDER_INTEGRATION") != "1", reason="需要 Chromium"
)


@browser_test
def test_short_card_and_equal_height_output(plugin):
    async def run():
        try:
            short = await plugin.pipeline.render("$x+y$", "classic")
            plugin.config["max_page_height"] = 1200
            text = "\n\n".join(f"第 {n} 段" for n in range(46))
            long = await plugin.pipeline.render(text, "classic")
            return short, long
        finally:
            await renderer.close_browser()

    short, long = asyncio.run(run())
    with Image.open(short.images[0].path) as img:
        assert img.width == 1200
        assert 150 < img.height < 600
    assert len(long.images) >= 2
    assert Path(long.images[1].path).stem == Path(long.images[0].path).stem + "_p2"
    sizes = []
    for item in long.images:
        with Image.open(item.path) as img:
            sizes.append(img.size)
    assert len(set(sizes)) == 1
    assert sizes[0][0] == 1200 and sizes[0][1] < 2400


@browser_test
def test_long_block_content_survives_real_pagination(plugin):
    lines = [f"print({i})" for i in range(170)]
    cells = [f"row {i}" for i in range(120)]
    code = "```python\n" + "\n".join(lines) + "\n```"
    table = "| Name |\n| --- |\n" + "\n".join(f"| {v} |" for v in cells)

    async def run():
        browser = await renderer._get_browser()
        context = await browser.new_context(viewport={"width": 600, "height": 800})
        try:
            page = await context.new_page()
            for content in (code, table):
                _, _, html, _ = plugin.documents.build(
                    content, "classic", None, None, None
                )
                height, _ = await prepare_page(page, html, 600)
                await capture._plan_page_capture(
                    page, RenderOptions(html, "unused.jpg"), height, 3200
                )
                cards = page.locator(".page")
                assert await cards.count() >= 2
                assert await cards.evaluate_all("""cards => cards.every(c =>
                    c.querySelector('.content').innerText.trim() &&
                    c.scrollHeight <= c.clientHeight + 1)""")
                assert (
                    await page.locator("[data-astr-folio]").count()
                    == await cards.count()
                )
                assert await cards.evaluate_all("""cards => cards.every(c => {
                    const footer = c.querySelector('[data-astr-folio]').getBoundingClientRect();
                    const main = c.querySelector('.content').getBoundingClientRect();
                    return main.bottom <= footer.top && footer.bottom < c.getBoundingClientRect().bottom;
                })""")
                if content == code:
                    assert (
                        await page.locator("pre .astr-code-language").count()
                        == await cards.count()
                    )
                    text = await page.locator("pre code").all_text_contents()
                    assert "".join(text).splitlines() == lines
                    assert await page.locator("pre .hljs-number").count() == len(lines)
                else:
                    assert (
                        await page.locator("table thead").count() == await cards.count()
                    )
                    assert await page.locator("tbody td").all_text_contents() == cells
        finally:
            await context.close()
            await renderer.close_browser()

    asyncio.run(run())


def test_balance_preserves_count_and_smallest_common_budget():
    groups = [
        {"top": i * 100, "bottom": i * 100 + 90, "block_indexes": [i]}
        for i in range(10)
    ]
    pages, height = capture._balanced_pages(groups, 600, 2)
    assert pages == [list(range(5)), list(range(5, 10))]
    assert height == 490
    with pytest.raises(ValueError, match="超过"):
        capture._balanced_pages(groups, 600, 1)


@browser_test
def test_card_layout_preserves_lists_paragraphs_and_custom(plugin):
    items = [f"item {i}" for i in range(7, 55)]
    listing = "\n".join(f"{i}. {text}" for i, text in enumerate(items, 7))
    paragraph = "".join(f"第{i}项，**加粗**。$x_{i}$。继续读下去！" for i in range(50))

    async def run():
        browser = await renderer._get_browser()
        context = await browser.new_context(viewport={"width": 600, "height": 800})
        try:
            page = await context.new_page()
            for template, source in [("custom", listing), ("classic", paragraph)]:
                html = plugin.documents.build(source, template, None, None, None)[2]
                height, _ = await prepare_page(page, html, 600)
                before = await page.locator(".content").text_content()
                options = RenderOptions(html, "unused.jpg", show_page_numbers=False)
                await capture._plan_page_capture(page, options, height, 1200)
                assert await page.locator("[data-astr-render-page]").count() >= 2
                assert await page.locator(".content").evaluate_all(
                    "nodes => nodes.map(n=>n.textContent).join('').replace(/\\s/g,'')"
                ) == "".join(before.split())
                assert (
                    not await page.locator("[data-astr-folio]")
                    .filter(has_text="/")
                    .count()
                )
                if source == listing:
                    assert await page.locator("li").all_text_contents() == items
                    expected = 7
                    for start, length in await page.locator("ol").evaluate_all(
                        "nodes => nodes.map(n=>[n.start, n.children.length])"
                    ):
                        assert start == expected
                        expected += length
                else:
                    assert await page.locator('mjx-container[jax="SVG"]').count() == 50
        finally:
            await context.close()
            await renderer.close_browser()

    asyncio.run(run())


@browser_test
def test_unsafe_split_stops_before_output_and_keeps_browser(plugin):
    from astrbot_plugin_latex_render_under_test.rendering.models import RenderFailure

    async def run():
        try:
            browser = await renderer._get_browser()
            plugin.config["max_page_height"] = 1200
            # One cell taller than a page must not be clipped or sent.
            source = "| A |\n|---|\n| " + "word " * 1000 + " |"
            with pytest.raises(RenderFailure) as caught:
                await plugin.pipeline.render(source, "classic")
            assert caught.value.code == "resource_limit"
            assert not list(Path(plugin.IMAGE_CACHE_DIR).glob("*.jpg"))
            assert await renderer._get_browser() is browser
        finally:
            await renderer.close_browser()

    asyncio.run(run())
