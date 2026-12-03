import subprocess
from pathlib import Path

import pytest

from ksbot.device import ADB, AdbDevice


def _forbid(*_a, **_k):
    raise AssertionError("real ADB input attempted during tests")


def _guard(real):
    def wrapper(args, *a, **k):
        argv = [str(x) for x in (args if isinstance(args, (list, tuple)) else [args])]
        if "input" in argv and any(x == ADB or x.lower().endswith("adb.exe") for x in argv):
            raise AssertionError(f"real ADB input attempted during tests: {argv}")
        return real(args, *a, **k)
    return wrapper


@pytest.fixture(autouse=True)
def no_real_input(monkeypatch):
    monkeypatch.setattr(AdbDevice, "_send_tap", _forbid)
    monkeypatch.setattr(AdbDevice, "_send_back", _forbid)
    monkeypatch.setattr(AdbDevice, "_send_swipe", _forbid)
    monkeypatch.setattr(subprocess, "run", _guard(subprocess.run))
    monkeypatch.setattr(subprocess, "Popen", _guard(subprocess.Popen))


@pytest.fixture
def fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures"
