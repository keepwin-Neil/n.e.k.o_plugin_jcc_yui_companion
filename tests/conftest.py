"""Let the tests run from a plain checkout, without a N.E.K.O. source tree.

Inside N.E.K.O. the plugin is imported as ``plugin.plugins.jcc_yui_companion`` and the
host provides ``plugin.sdk.plugin``. When either is missing, this file installs a small
stand-in for the SDK surface the plugin uses and maps the plugin package to this
repository, so ``pytest tests`` works with only pytest installed. When the real host is
importable nothing here runs, and ``neko-plugin check`` keeps testing against the real SDK.
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import sys
import types
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "plugin.plugins.jcc_yui_companion"


def _importable(name: str) -> bool:
    try:
        importlib.import_module(name)
    except ImportError:
        return False
    return True


def _module(name: str, **attributes: Any) -> types.ModuleType:
    module = sys.modules.get(name)
    if module is None:
        module = types.ModuleType(name)
        module.__path__ = []  # Mark it as a package so submodules can be registered under it.
        sys.modules[name] = module
        parent, _, child = name.rpartition(".")
        if parent:
            setattr(sys.modules[parent], child, module)
    for key, value in attributes.items():
        setattr(module, key, value)
    return module


class ResultError(RuntimeError):
    pass


class SdkError(RuntimeError):
    def __init__(self, message: str = "", *, code: str | None = None, details: object | None = None, **_: object):
        super().__init__(message)
        self.message = message
        self.code = code
        self.details = details


@dataclass(frozen=True, slots=True)
class Ok:
    value: Any

    def is_ok(self) -> bool:
        return True

    def is_err(self) -> bool:
        return False

    def unwrap(self) -> Any:
        return self.value

    def unwrap_or(self, _default: Any) -> Any:
        return self.value


@dataclass(frozen=True, slots=True)
class Err:
    error: Any

    def is_ok(self) -> bool:
        return False

    def is_err(self) -> bool:
        return True

    def unwrap(self) -> Any:
        if isinstance(self.error, Exception):
            raise self.error
        raise ResultError(self.error)

    def unwrap_or(self, default: Any) -> Any:
        return default


class ChatCard:
    """Stand-in for the host's chat card handle. Tests replace it with mocks."""

    async def update(self, **_: Any) -> None:
        return None


class NekoPluginBase:
    def __init__(self, ctx: Any):
        self.ctx = ctx
        self.plugin_id = getattr(ctx, "plugin_id", "jcc_yui_companion")
        self.logger = getattr(ctx, "logger", None) or logging.getLogger(self.plugin_id)


def _marking_decorator(kind: str):
    def factory(*args: Any, **meta: Any):
        def decorate(function):
            function.__neko_stub_meta__ = {"kind": kind, "args": args, **meta}
            return function

        return decorate

    return factory


def neko_plugin(cls):
    return cls


def tr(key: str, *, default: str = "", **params: Any) -> dict[str, Any]:
    return {"$i18n": key, "default": default, "params": params}


def _install_sdk() -> None:
    _module("plugin")
    _module("plugin.sdk")
    _module(
        "plugin.sdk.plugin",
        ChatCard=ChatCard,
        Err=Err,
        NekoPluginBase=NekoPluginBase,
        Ok=Ok,
        ResultError=ResultError,
        SdkError=SdkError,
        lifecycle=_marking_decorator("lifecycle"),
        neko_plugin=neko_plugin,
        plugin_entry=_marking_decorator("plugin_entry"),
        timer_interval=_marking_decorator("timer_interval"),
        tr=tr,
        ui=types.SimpleNamespace(action=_marking_decorator("ui_action"), context=_marking_decorator("ui_context")),
    )


def _install_package() -> None:
    _module("plugin.plugins")
    spec = importlib.util.spec_from_file_location(
        PACKAGE, ROOT / "__init__.py", submodule_search_locations=[str(ROOT)],
    )
    assert spec and spec.loader
    package = importlib.util.module_from_spec(spec)
    sys.modules[PACKAGE] = package
    sys.modules["plugin.plugins"].jcc_yui_companion = package
    try:
        spec.loader.exec_module(package)
    except BaseException:
        del sys.modules[PACKAGE]
        raise
    # The checkout's folder name is not a valid module name, so pytest imports the root
    # __init__.py as a top-level module called "__init__" when it sets up the directory.
    # Hand it the package that is already loaded instead of a second, broken copy.
    sys.modules.setdefault("__init__", package)


if not _importable(PACKAGE):
    if not _importable("plugin.sdk.plugin"):
        for name in [name for name in sys.modules if name == "plugin" or name.startswith("plugin.")]:
            del sys.modules[name]
        _install_sdk()
    _install_package()
