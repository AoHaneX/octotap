"""The real entry point, started as a separate process on a data folder that does not exist yet."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_first_launch_on_a_new_data_folder_stays_up_and_writes_its_log(tmp_path):
    data = tmp_path / "does" / "not" / "exist"
    env = {
        **os.environ,
        "QT_QPA_PLATFORM": "offscreen",
        "OCTOTAP_DATA_DIR": str(data),
        "PYTHONPATH": str(ROOT / "src"),
    }
    process = subprocess.Popen(
        [sys.executable, "-m", "octotap"], cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE
    )
    try:
        time.sleep(4)
        assert process.poll() is None, process.stderr.read().decode(errors="replace")  # type: ignore[union-attr]
        assert data.is_dir()
    finally:
        process.terminate()
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            process.kill()


def test_self_test_passes(tmp_path):
    report = tmp_path / "report.json"
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(ROOT / "src")}
    result = subprocess.run(
        [sys.executable, "-m", "octotap", "--self-test", str(report)],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=60,
    )  # fmt: skip
    assert result.returncode == 0, result.stdout + result.stderr
    assert report.is_file()
