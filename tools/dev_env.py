"""Before every dev task (tools/kit/scripts/devenv.py runs prepare()): sample media for the dev
Home Assistant's media folder local (My media), made on the first start; delete tools/media for
fresh samples."""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess


def prepare() -> None:
    if not Path("tools/media").is_dir():
        uv = shutil.which("uv") or "uv"
        command = [uv, "run", "--quiet", "--group", "test", "python"]
        subprocess.run([*command, "tools/scripts/sample_media.py", "tools/media"], check=True)
