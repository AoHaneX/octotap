"""Test setup: offscreen Qt, an isolated data folder, and a guard against real input injection."""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from octotap.backend import FakeBackend
from octotap.engine import Engine
from octotap.models import Action, Macro, StopConditions, Target


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    """Never touch the real profile: data goes to a temporary folder."""
    monkeypatch.setenv("OCTOTAP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))


@pytest.fixture(autouse=True)
def no_real_input(monkeypatch, request):
    """Automatic tests must never inject real input: refuse the Windows backend unless explicitly enabled."""
    if request.node.get_closest_marker("real_desktop"):
        if os.environ.get("OCTOTAP_REAL_DESKTOP") != "1":
            pytest.skip("set OCTOTAP_REAL_DESKTOP=1 to run tests on a real desktop")
        return
    if sys.platform == "win32":
        import octotap.winapi as winapi

        def refuse(*args, **kwargs):
            raise AssertionError("real input injection attempted in an automatic test")

        monkeypatch.setattr(winapi, "_send_input", refuse, raising=False)


@pytest.fixture
def backend() -> FakeBackend:
    b = FakeBackend()
    b.add_window(1, "Target", "target.exe")
    b.add_window(2, "Other", "other.exe", rect=(1000, 100, 1500, 700))
    b.focus(1)
    b.cursor = (200, 200)  # over the target window
    return b


@pytest.fixture
def engine(backend):
    e = Engine(backend, poll_s=0.01)
    yield e
    e.shutdown()


def click_macro(n: int | None = 5, ms: float = 1.0, *, target: Target | None = None, **stop) -> Macro:
    """Autoclicker as a one-action macro, stopping after ``n`` clicks."""
    from octotap.models import Interval

    return Macro(
        name="clicker", kind="autotap", actions=[Action("mouse_click")], interval=Interval(ms=ms),
        stop=StopConditions(max_clicks=n, **stop), target=target or Target("window", title="Target"),
    )  # fmt: skip
