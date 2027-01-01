"""The icons Home Assistant and HACS show."""

from pathlib import Path

import pytest
from PIL import Image

BRAND = Path(__file__).parents[1] / "custom_components" / "mvm" / "brand"


@pytest.mark.parametrize(("name", "size"), [("icon.png", 256), ("icon@2x.png", 512)])
def test_icon_size_and_transparent_corners(name: str, size: int) -> None:
    with Image.open(BRAND / name) as image:
        assert image.format == "PNG"
        assert image.size == (size, size)
        assert image.convert("RGBA").getpixel((0, 0))[3] == 0
