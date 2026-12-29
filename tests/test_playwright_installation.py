import asyncio
import os
import platform
import shlex
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from astrbot_plugin_latex_render_under_test.rendering import browser_runtime


@pytest.fixture
def cache(monkeypatch, tmp_path):
    root = tmp_path / "user cache"
    monkeypatch.setenv("LOCALAPPDATA", str(root))
    monkeypatch.setenv("XDG_CACHE_HOME", str(root))
    monkeypatch.setattr(Path, "home", lambda: root)
    monkeypatch.delenv("PLAYWRIGHT_BROWSERS_PATH", raising=False)
    if sys.platform == "darwin":
        root = root / "Library" / "Caches"
    return root / "ms-playwright"


@pytest.fixture
def install(monkeypatch):
    process = AsyncMock(returncode=0)
    process.communicate.return_value = (b"", b"")
    install = AsyncMock(return_value=process)
    monkeypatch.setattr(browser_runtime.asyncio, "create_subprocess_exec", install)
    return install


def make_shell(directory):
    arm = platform.machine().lower() in ("arm64", "aarch64")
    if sys.platform == "win32":
        path = directory / "chrome-headless-shell-win64" / "chrome-headless-shell.exe"
    else:
        if sys.platform == "darwin":
            suffix = "mac-arm64" if arm else "mac-x64"
        else:
            suffix = "linux-arm64" if arm else "linux64"
        path = directory / f"chrome-headless-shell-{suffix}" / "chrome-headless-shell"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"shell")
    path.chmod(0o755)
    return path


def test_offline_start_reuses_matching_default_shell(
    plugin, cache, install, monkeypatch
):
    runtime = plugin.browser
    (runtime.browsers_dir / "__dirlock").mkdir(parents=True)
    shell = make_shell(cache / runtime.expected_headless_shell_dir().name)
    install.side_effect = OSError("offline")
    launch = AsyncMock()
    monkeypatch.setattr(browser_runtime, "init_browser", launch)

    runtime.configure()
    asyncio.run(runtime.start())

    install.assert_not_called()
    launch.assert_awaited_once_with(executable_path=str(shell))
    assert "PLAYWRIGHT_BROWSERS_PATH" not in os.environ
    assert not runtime.expected_headless_shell_dir().exists()


def test_private_shell_wins_without_changing_host_env(
    plugin, cache, install, monkeypatch
):
    runtime = plugin.browser
    private = runtime.expected_headless_shell_dir()
    shell = make_shell(private)
    make_shell(cache / private.name)
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", str(cache))
    runtime.configure()
    assert asyncio.run(runtime.ensure_installed()) == shell
    install.assert_not_called()
    assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == str(cache)


def test_install_ignores_stale_and_partial_caches(plugin, cache, install, monkeypatch):
    runtime = plugin.browser
    private = runtime.expected_headless_shell_dir()
    stale = make_shell(cache / "chromium_headless_shell-old")
    make_shell(private / "incomplete")
    make_shell(cache / private.name).write_bytes(b"")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "0")

    async def finish():
        make_shell(private)
        return b"", b""

    install.return_value.communicate.side_effect = finish
    runtime.configure()
    assert asyncio.run(runtime.ensure_installed()).is_file()
    install.assert_awaited_once()
    assert install.call_args.args == (
        sys.executable,
        "-m",
        "playwright",
        "install",
        "chromium-headless-shell",
    )
    assert install.call_args.kwargs["env"]["PLAYWRIGHT_BROWSERS_PATH"] == str(
        runtime.browsers_dir
    )
    assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == "0"
    assert stale.is_file()


@pytest.mark.parametrize("failure", ["spawn", "exit", "missing"])
def test_install_failures_show_manual_command(plugin, cache, install, failure):
    runtime = plugin.browser
    runtime.browsers_dir = runtime.browsers_dir / "a b's"
    if failure == "spawn":
        install.side_effect = OSError("offline")
    elif failure == "exit":
        install.return_value.returncode = 1
    with pytest.raises(RuntimeError) as error:
        asyncio.run(runtime.ensure_installed())
    message = str(error.value)
    assert "PLAYWRIGHT_BROWSERS_PATH" in message
    assert "-m playwright install chromium-headless-shell" in message
    if sys.platform == "win32":
        assert str(runtime.browsers_dir).replace("'", "''") in message
        assert f"& '{sys.executable}'" in message
    else:
        assert shlex.quote(str(runtime.browsers_dir)) in message
        assert shlex.quote(sys.executable) in message


def test_linux_docker_cache_and_install_command(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(platform, "machine", lambda: "x86_64")
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    default = tmp_path / ".cache" / "ms-playwright"
    assert browser_runtime._default_cache() == default
    directory = default / "chromium_headless_shell-1243"
    shell = directory / "chrome-headless-shell-linux64" / "chrome-headless-shell"
    shell.parent.mkdir(parents=True)
    shell.write_bytes(b"shell")
    shell.chmod(0o755)
    assert browser_runtime._find_shell(directory) == shell
    cache = tmp_path / "user's files"
    assert shlex.split(browser_runtime._install_command(cache)) == [
        f"PLAYWRIGHT_BROWSERS_PATH={cache}",
        sys.executable,
        "-m",
        "playwright",
        "install",
        "chromium-headless-shell",
    ]


@pytest.mark.parametrize(
    ("system", "relative"),
    [
        ("linux", "chrome-linux/headless_shell"),
        ("darwin", "chrome-mac/headless_shell"),
        ("win32", "chrome-win/headless_shell.exe"),
    ],
)
def test_legacy_layout_is_platform_specific(monkeypatch, tmp_path, system, relative):
    shell = tmp_path / relative
    shell.parent.mkdir()
    shell.write_bytes(b"shell")
    shell.chmod(0o755)
    monkeypatch.setattr(sys, "platform", system)
    assert browser_runtime._find_shell(tmp_path) == shell
    monkeypatch.setattr(sys, "platform", "darwin" if system == "linux" else "linux")
    assert browser_runtime._find_shell(tmp_path) is None


@pytest.mark.skipif(
    os.environ.get("ASTRBOT_LATEX_RENDER_INTEGRATION") != "1",
    reason="需要真实 Chromium",
)
def test_real_offline_launch_ignores_host_browser_path(plugin, monkeypatch, tmp_path):
    from astrbot_plugin_latex_render_under_test.rendering import renderer

    runtime = plugin.browser
    source = os.getenv("PLAYWRIGHT_BROWSERS_PATH")
    cache = Path(source) if source else browser_runtime._default_cache()
    assert browser_runtime._find_shell(
        cache / runtime.expected_headless_shell_dir().name
    )
    monkeypatch.setattr(browser_runtime, "_default_cache", lambda: cache)
    empty = str(tmp_path / "empty")
    monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", empty)
    runtime.configure()

    async def exercise():
        try:
            await runtime.start()
            browser = await renderer._get_browser()
            page = await browser.new_page()
            await page.set_content("<h1>Offline</h1>")
            assert await page.screenshot()
            await browser.close()
            assert (await renderer._get_browser()).is_connected()
            result = await renderer._fallback_render(
                "<html><body>Offline</body></html>",
                str(tmp_path / "offline.jpg"),
                1,
                600,
                False,
                0,
                0,
            )
            assert result.success
            assert (tmp_path / "offline.jpg").is_file()
            assert len(await plugin.diagnostics.gif_probe()) == 4
        finally:
            await runtime.stop()

    asyncio.run(exercise())
    assert os.environ["PLAYWRIGHT_BROWSERS_PATH"] == empty
    assert not any(runtime.browsers_dir.iterdir())
