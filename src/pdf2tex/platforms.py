"""Platform backends for the Windows/macOS desktop targets.

The conversion pipeline is platform-neutral. Everything that differs between
Windows and macOS - opening files and folders, locating files in the file
manager, config directories, UI fonts, quit behaviour and parsing paths
dragged into a terminal - lives behind the ``Platform`` backends below.
Adding a target only needs a subclass here and a packaging script under
``scripts/``.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from urllib.parse import unquote, urlparse

WINDOWS = "windows"
MACOS = "macos"
LINUX = "linux"
SUPPORTED = (WINDOWS, MACOS)


def _spawn(command: list[str]) -> None:
    subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Platform:
    """Default POSIX-style behaviour, also the base class of every backend."""

    key = LINUX
    label = "Linux"
    supported = False
    preferred_fonts = ("Noto Sans CJK SC", "WenQuanYi Micro Hei", "DejaVu Sans")
    mono_fonts = ("DejaVu Sans Mono", "Liberation Mono", "Courier New")
    modifier = "Control"

    def parse_path(self, entry: str) -> Path:
        """Turn a path typed or dropped into a terminal into a ``Path``."""
        entry = entry.strip()
        if len(entry) >= 2 and entry[0] == entry[-1] and entry[0] in "\"'":
            entry = entry[1:-1]
        if entry.startswith("file://"):
            entry = unquote(urlparse(entry).path)
        else:
            # Dragging a file into a macOS/Linux terminal escapes spaces as "\ ".
            entry = re.sub(r"\\(.)", r"\1", entry)
        return Path(entry).expanduser()

    def config_dir(self) -> Path:
        base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
        return Path(base) / "pdf2tex"

    def open_folder(self, path: Path) -> None:
        self._run(self._folder_command(path), "打开文件夹")

    def open_file(self, path: Path) -> None:
        self._require(path)
        self._run(self._file_command(path), "打开文件")

    def reveal_file(self, path: Path) -> None:
        self._require(path)
        self._run(self._reveal_command(path), "定位文件")

    def _require(self, path: Path) -> None:
        if not path.exists():
            raise FileNotFoundError(f"找不到文件：{path}")

    def _run(self, command: list[str] | None, action: str) -> None:
        if command is None:
            raise OSError(f"{self.label} 上未找到{action}的命令")
        _spawn(command)

    def _opener(self) -> str | None:
        return shutil.which("xdg-open")

    def _folder_command(self, path: Path) -> list[str] | None:
        opener = self._opener()
        return [opener, str(path)] if opener else None

    def _file_command(self, path: Path) -> list[str] | None:
        return self._folder_command(path)

    def _reveal_command(self, path: Path) -> list[str] | None:
        opener = self._opener()
        return [opener, str(path.parent)] if opener else None

    def bind_close(self, root, callback) -> None:
        """Hook window-close requests, including platform-specific shortcuts."""
        root.protocol("WM_DELETE_WINDOW", callback)


class WindowsPlatform(Platform):
    key = WINDOWS
    label = "Windows"
    supported = True
    preferred_fonts = ("Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI")
    mono_fonts = ("Consolas", "Cascadia Mono", "Courier New")
    modifier = "Control"

    def parse_path(self, entry: str) -> Path:
        entry = entry.strip()
        if len(entry) >= 2 and entry[0] == entry[-1] and entry[0] in "\"'":
            entry = entry[1:-1]
        return Path(os.path.expandvars(entry)).expanduser()

    def config_dir(self) -> Path:
        base = os.environ.get("APPDATA") or Path.home() / "AppData/Roaming"
        return Path(base) / "pdf2tex"

    def open_folder(self, path: Path) -> None:
        os.startfile(os.fspath(path))  # Present on win32 only.

    def open_file(self, path: Path) -> None:
        self._require(path)
        os.startfile(os.fspath(path))

    def reveal_file(self, path: Path) -> None:
        self._require(path)
        subprocess.Popen(f'explorer /select,"{os.fspath(path)}"')


class MacOSPlatform(Platform):
    key = MACOS
    label = "macOS"
    supported = True
    preferred_fonts = ("PingFang SC", "Hiragino Sans GB", "Heiti SC")
    mono_fonts = ("Menlo", "SF Mono", "Monaco")
    modifier = "Command"

    def config_dir(self) -> Path:
        return Path.home() / "Library/Application Support/pdf2tex"

    def _opener(self) -> str | None:
        return shutil.which("open")

    def _reveal_command(self, path: Path) -> list[str] | None:
        opener = self._opener()
        return [opener, "-R", str(path)] if opener else None

    def bind_close(self, root, callback) -> None:
        super().bind_close(root, callback)
        try:
            # Cmd+Q and Dock "Quit" bypass WM_DELETE_WINDOW on macOS.
            root.createcommand("::tk::mac::Quit", callback)
        except Exception:
            pass


class LinuxPlatform(Platform):
    """Best-effort POSIX fallback; not an officially packaged target."""

    key = LINUX
    label = "Linux"


_BACKENDS = {"win32": WindowsPlatform, "darwin": MacOSPlatform, "linux": LinuxPlatform}


@lru_cache(maxsize=None)
def current_platform() -> Platform:
    """Return the backend for the running OS (POSIX fallback elsewhere)."""
    return _BACKENDS.get(sys.platform, LinuxPlatform)()
