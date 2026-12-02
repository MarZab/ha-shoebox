"""Fixtures of Shoebox; the template's are in tests/kit/plugin.py."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant.common import MockConfigEntry

from .images import write_image

type Tree = Callable[..., Path]

pytest_plugins = ["tests.kit.plugin"]


@pytest.fixture
def media_root(tmp_path: Path) -> Path:
    root = tmp_path / "media"
    root.mkdir()
    return root


@pytest.fixture
def tree(media_root: Path) -> Tree:
    """Lay out the media root: "a/" is a folder, a picture suffix a quadrant picture, else text."""

    def make(*paths: str) -> Path:
        for rel in paths:
            target = media_root / rel
            if rel.endswith("/"):
                target.mkdir(parents=True, exist_ok=True)
            elif target.suffix.lower() in (".jpg", ".jpeg", ".png"):
                write_image(target)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(rel)
        return media_root

    return make


@pytest.fixture
def config_entry(
    config_entry: MockConfigEntry, hass: HomeAssistant, tmp_path: Path, media_root: Path
) -> MockConfigEntry:
    """The template kit's entry (tests/kit), with the folders Shoebox needs to set up."""
    config = tmp_path / "config"
    config.mkdir(exist_ok=True)
    hass.config.config_dir = str(config)
    hass.config.media_dirs = {"local": str(media_root)}
    return config_entry
