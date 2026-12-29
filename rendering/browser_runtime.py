"""Playwright browser dependency and lifecycle management."""

from __future__ import annotations

import asyncio
import json
import os
import platform
import shlex
import sys
from pathlib import Path

from astrbot.api import logger

from .renderer import close_browser, init_browser


def _default_cache() -> Path:
    if sys.platform == "win32":
        base = Path(os.getenv("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Caches"
    else:
        base = Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "ms-playwright"


def _find_shell(directory: Path) -> Path | None:
    """Only consider the current platform's executable in the requested revision."""
    arm = platform.machine().lower() in ("arm64", "aarch64")
    if sys.platform == "win32":
        suffix, legacy = "win64", "win"
    elif sys.platform == "darwin":
        suffix, legacy = ("mac-arm64" if arm else "mac-x64"), "mac"
    else:
        suffix, legacy = ("linux-arm64" if arm else "linux64"), "linux"
    ext = ".exe" if sys.platform == "win32" else ""
    # Chrome for Testing and the older Playwright builds use different layouts.
    for relative in (
        f"chrome-headless-shell-{suffix}/chrome-headless-shell{ext}",
        f"chrome-{legacy}/headless_shell{ext}",
    ):
        path = directory / relative
        try:
            if path.is_file() and os.access(path, os.X_OK) and path.stat().st_size:
                return path
        except OSError:
            continue
    return None


def _install_command(directory: Path) -> str:
    if sys.platform == "win32":
        cache = str(directory).replace("'", "''")
        python = sys.executable.replace("'", "''")
        prefix = f"$env:PLAYWRIGHT_BROWSERS_PATH = '{cache}'; & '{python}'"
    else:
        prefix = f"PLAYWRIGHT_BROWSERS_PATH={shlex.quote(str(directory))} {shlex.quote(sys.executable)}"
    return f"{prefix} -m playwright install chromium-headless-shell"


class BrowserRuntime:
    def __init__(self, data_dir: str):
        self.browsers_dir = Path(data_dir).absolute() / "playwright_browsers"

    def configure(self) -> None:
        self.browsers_dir.mkdir(parents=True, exist_ok=True)
        logger.info(f"HTML渲染插件: Playwright 浏览器路径 → {self.browsers_dir}")

    def expected_headless_shell_dir(self) -> Path:
        import playwright

        manifest_path = (
            Path(playwright.__file__).resolve().parent
            / "driver"
            / "package"
            / "browsers.json"
        )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        browser = next(
            item
            for item in manifest.get("browsers", [])
            if item.get("name") == "chromium-headless-shell"
        )
        return self.browsers_dir / f"chromium_headless_shell-{browser['revision']}"

    async def ensure_installed(self) -> Path:
        try:
            expected = self.expected_headless_shell_dir()
        except (OSError, ValueError, KeyError, StopIteration) as exc:
            raise RuntimeError(
                "无法读取 Playwright 的 Chromium 版本，请检查 Playwright 安装"
            ) from exc

        shell = _find_shell(expected) or _find_shell(_default_cache() / expected.name)
        if shell:
            logger.info(f"HTML渲染插件: 复用 Chromium headless shell → {shell}")
            return shell

        logger.info(f"HTML渲染插件: 正在安装 Chromium headless shell → {expected}")
        try:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-m",
                "playwright",
                "install",
                "chromium-headless-shell",
                env={**os.environ, "PLAYWRIGHT_BROWSERS_PATH": str(self.browsers_dir)},
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await process.communicate()
        except OSError as exc:
            raise self._install_error("无法启动安装程序") from exc
        if process.returncode != 0:
            details = (stderr or stdout).decode("utf-8", errors="replace").strip()
            raise self._install_error(f"退出码 {process.returncode}") from RuntimeError(
                details
            )
        shell = _find_shell(expected)
        if not shell:
            raise self._install_error(f"未找到可执行文件：{expected}")
        return shell

    def _install_error(self, reason: str) -> RuntimeError:
        return RuntimeError(
            f"无法安装 Playwright Chromium headless shell（{reason}）。"
            "请在 AstrBot 所在环境执行以下命令，成功后重载插件：\n"
            f"{_install_command(self.browsers_dir)}"
        )

    async def start(self) -> None:
        shell = await self.ensure_installed()
        await init_browser(executable_path=str(shell))

    async def stop(self) -> None:
        await close_browser()
