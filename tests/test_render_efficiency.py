"""Regression checks for repeated rendering and failure isolation."""

import asyncio
from unittest.mock import AsyncMock, Mock

from PIL import Image

from astrbot_plugin_latex_render_under_test.rendering import (
    assets,
    page_prepare,
    postprocess,
    renderer,
)
from astrbot_plugin_latex_render_under_test.template_system.manager import (
    TemplateManager,
)


def test_math_bundle_is_compressed_once_and_never_caches_document(plugin, monkeypatch):
    encode = Mock(wraps=assets.base64.b64encode)
    monkeypatch.setattr(assets.base64, "b64encode", encode)
    first = plugin.assets.inject_math("<head></head>first-document")
    second = plugin.assets.inject_math("<head></head>second-document")
    assert "first-document" not in second and "second-document" not in first
    assert encode.call_count == 1
    assert len(second) < len(plugin.assets.mathjax_source)
    plugin.assets.mathjax_source = "window.test = true;"
    assert len(plugin.assets.inject_math("")) < 5000
    assert encode.call_count == 2
    plugin.assets.mathjax_source = ""
    assert "cdn.jsdelivr.net" in plugin.assets.inject_math("")


def test_template_cache_reuses_reads_but_tracks_edits_and_deletions(
    tmp_path, monkeypatch
):
    path = tmp_path / "classic.html"
    path.write_text("a{{content}}", encoding="utf-8")
    manager = TemplateManager(str(tmp_path))
    reader = Mock(wraps=open)
    monkeypatch.setattr("builtins.open", reader)
    assert manager.get_available_templates() == ["classic"]
    assert manager.load_template("classic") == "a{{content}}"
    assert manager.get_builtin_templates() == ["classic"]
    assert reader.call_count == 1
    replacement = tmp_path / "new"
    replacement.write_text("b{{content}}", encoding="utf-8")
    replacement.replace(path)
    assert manager.load_template("classic") == "b{{content}}"
    path.write_text("invalid", encoding="utf-8")
    assert not manager.has_template("classic")
    path.unlink()
    assert not manager.get_available_templates()


def test_layout_uses_one_evaluation_per_viewport():
    page = AsyncMock()
    page.evaluate.side_effect = [500, 505]
    assert asyncio.run(page_prepare._prepare_page_for_capture(page, 600)) == 505
    page.set_viewport_size.assert_awaited_once_with({"width": 600, "height": 500})
    assert page.evaluate.await_count == 2


def test_paper_and_continuations_use_one_encode_per_page(tmp_path, monkeypatch):
    paths = [str(tmp_path / f"{i}.jpg") for i in (1, 2)]
    for path in paths:
        Image.new("RGB", (600, 100), "red").save(path)
    saves = []
    save = Image.Image.save

    def count_save(image, *args, **kwargs):
        saves.append(image.size)
        return save(image, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "save", count_save)
    postprocess.postprocess_paginated_images(
        paths,
        {1},
        fixed_page_size={"width": 600, "height": 300, "top_margin": 60},
        width=600,
        scale=1,
        show_page_numbers=True,
        page_number_bottom_margin=20,
    )
    assert saves == [(600, 300), (600, 300)]
    for index, path in enumerate(paths):
        with Image.open(path) as image:
            assert image.getpixel((300, 70))[1] < 10
            assert image.crop((230, 250, 370, 295)).getextrema()[0][0] < 200
            y = 250 if index == 0 else 0
            assert image.crop((10, y, 140, y + 50)).getextrema()[0][0] < 200


def test_page_failure_does_not_orphan_browser_or_invalidate_replacement(
    monkeypatch, tmp_path
):
    browser = Mock()
    browser.is_connected.return_value = True
    monkeypatch.setattr(renderer, "_browser_instance", browser)
    options = renderer.RenderOptions("", str(tmp_path / "image.jpg"))

    async def run():
        for active in (browser, Mock()):
            context = AsyncMock()

            async def page_failure():
                renderer._browser_instance = active
                raise RuntimeError("isolated page error")

            context.new_page.side_effect = page_failure
            browser.new_context = AsyncMock(return_value=context)
            result = await renderer.html_to_image_playwright(options)
            assert result.error_code == "browser_error"
            context.close.assert_awaited_once()
            assert renderer._browser_instance is active
            active.close.assert_not_called()

    asyncio.run(run())
