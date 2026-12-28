"""Floor-plan image for Shark IQ (PKCE) vacuums."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from datetime import datetime
import io
import math
from typing import Any

from homeassistant.components.image import ImageEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SHARK
from .coordinator import SharkIqConfigEntry, SharkIqUpdateCoordinator
from .sharkiq_lib import Properties, SkegoxDevice

PADDING = 40
LABEL_FONT_SIZE = 14
NOGO_HATCH_ALPHA = 179
NOGO_HATCH_SPACING = 12
NOGO_HATCH_WIDTH = 2
IMAGE_MIN_DIM = 400
IMAGE_MAX_DIM = 1200
ROOM_COLOR = (66, 133, 244)
FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
]


def _compute_bounds(
    room_polygons: dict[str, list[tuple[float, float]]],
    no_go_zones: list[dict[str, Any]],
) -> tuple[float, float, float, float]:
    all_x = [x for points in room_polygons.values() for x, _ in points] + [
        x for zone in no_go_zones for x, _ in zone.get("points", [])
    ]
    all_y = [y for points in room_polygons.values() for _, y in points] + [
        y for zone in no_go_zones for _, y in zone.get("points", [])
    ]
    if not all_x:
        return 0, 0, 100, 100
    return min(all_x), min(all_y), max(all_x), max(all_y)


def _transform_point(
    x: float,
    y: float,
    min_x: float,
    min_y: float,
    max_x: float,
    max_y: float,
    img_w: int,
    img_h: int,
) -> tuple[int, int]:
    data_w = max_x - min_x or 1
    data_h = max_y - min_y or 1
    scale_x = (img_w - 2 * PADDING) / data_w
    scale_y = (img_h - 2 * PADDING) / data_h
    scale = min(scale_x, scale_y)
    offset_x = PADDING + (img_w - 2 * PADDING - data_w * scale) / 2
    offset_y = PADDING + (img_h - 2 * PADDING - data_h * scale) / 2
    px = int(img_w - (offset_x + (x - min_x) * scale))
    py = int(img_h - (offset_y + (y - min_y) * scale))
    return px, py


def _pixel_polygon(
    points: list[tuple[float, float]],
    min_x: float,
    min_y: float,
    max_x: float,
    max_y: float,
    img_w: int,
    img_h: int,
) -> list[tuple[int, int]]:
    return [
        _transform_point(x, y, min_x, min_y, max_x, max_y, img_w, img_h)
        for x, y in points
    ]


def _draw_hatch_overlay(
    pixel_points: list[tuple[int, int]], img_w: int, img_h: int, color: tuple[int, int, int, int]
) -> Any:
    from PIL import Image, ImageDraw

    if len(pixel_points) < 3:
        return None
    xs = [p[0] for p in pixel_points]
    ys = [p[1] for p in pixel_points]
    min_px, max_px = min(xs), max(xs)
    min_py, max_py = min(ys), max(ys)

    mask_img = Image.new("L", (img_w, img_h), 0)
    ImageDraw.Draw(mask_img).polygon(pixel_points, fill=255)
    hatch_rgb = Image.new("RGB", (img_w, img_h), (0, 0, 0))
    hatch_draw = ImageDraw.Draw(hatch_rgb)
    diag_len = int(math.hypot(max_px - min_px, max_py - min_py)) + NOGO_HATCH_SPACING
    for i in range(-diag_len, diag_len + NOGO_HATCH_SPACING, NOGO_HATCH_SPACING):
        x1 = max(0, min(img_w - 1, min_px + i))
        y1 = max(0, min(img_h - 1, max_py))
        x2 = max(0, min(img_w - 1, min_px + i + (max_py - min_py)))
        y2 = max(0, min(img_h - 1, min_py))
        hatch_draw.line([(x1, y1), (x2, y2)], fill=color[:3], width=NOGO_HATCH_WIDTH)

    line_mask = hatch_rgb.split()[0].point(lambda p: 255 if p > 128 else 0)
    clipped_mask = Image.new("L", (img_w, img_h), 0)
    clipped_mask.paste(line_mask, mask=mask_img)
    if color[3] < 255:
        clipped_mask = clipped_mask.point(lambda p: int(p * color[3] / 255))
    r, g, b = hatch_rgb.split()
    return Image.merge("RGBA", (r, g, b, clipped_mask))


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: SharkIqConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up floor-plan image entities for Skegox devices."""
    coordinator = config_entry.runtime_data
    devices: Iterable[Any] = coordinator.shark_vacs.values()
    async_add_entities(
        [SharkFloorPlanImage(d, coordinator) for d in devices if isinstance(d, SkegoxDevice)]
    )


class SharkFloorPlanImage(CoordinatorEntity[SharkIqUpdateCoordinator], ImageEntity):
    """Floor-plan map for a Shark vacuum."""

    _attr_has_entity_name = True
    _attr_name = "Floor plan"
    _attr_content_type = "image/jpeg"

    def __init__(
        self,
        sharkiq: SkegoxDevice,
        coordinator: SharkIqUpdateCoordinator,
    ) -> None:
        """Create a floor-plan image entity."""
        CoordinatorEntity.__init__(self, coordinator)
        ImageEntity.__init__(self, hass=coordinator.hass)
        self.sharkiq = sharkiq
        self._attr_unique_id = f"{sharkiq.serial_number}_floor_plan"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, sharkiq.serial_number)},
            manufacturer=SHARK,
            model=sharkiq.vac_model_number or sharkiq.oem_model_number,
            name=sharkiq.name,
            serial_number=sharkiq.serial_number,
            sw_version=sharkiq.get_property_value(Properties.ROBOT_FIRMWARE_VERSION),
        )
        self._last_image: bytes | None = None
        self._attr_image_last_updated = None

    @property
    def available(self) -> bool:
        """Return True if the last update succeeded and the vacuum is online."""
        return self.coordinator.last_update_success and self.coordinator.device_is_online(
            self.sharkiq.serial_number
        )

    def _handle_coordinator_update(self) -> None:
        if self.available:
            tz = self._attr_image_last_updated.tzinfo if self._attr_image_last_updated else None
            self._attr_image_last_updated = datetime.now(tz)
        super()._handle_coordinator_update()

    def _render_map(self) -> bytes | None:
        if not isinstance(self.sharkiq, SkegoxDevice):
            return None
        room_polygons = self.sharkiq.room_polygons
        no_go_zones = self.sharkiq.no_go_zones
        if not room_polygons and not no_go_zones:
            return None
        min_x, min_y, max_x, max_y = _compute_bounds(room_polygons, no_go_zones)
        data_w = max_x - min_x
        data_h = max_y - min_y
        if data_w == 0 or data_h == 0:
            return None
        aspect = data_w / data_h
        if aspect >= 1:
            img_w = min(IMAGE_MAX_DIM, max(IMAGE_MIN_DIM, int(data_w * 4)))
            img_h = int(img_w / aspect)
        else:
            img_h = min(IMAGE_MAX_DIM, max(IMAGE_MIN_DIM, int(data_h * 4)))
            img_w = int(img_h * aspect)
        img_w = max(img_w, IMAGE_MIN_DIM)
        img_h = max(img_h, IMAGE_MIN_DIM)

        from PIL import Image, ImageDraw, ImageFont

        image = Image.new("RGBA", (img_w, img_h), (245, 245, 245, 255))
        draw = ImageDraw.Draw(image, "RGBA")
        font = None
        for font_path in FONT_PATHS:
            try:
                font = ImageFont.truetype(font_path, LABEL_FONT_SIZE)
                break
            except OSError:
                continue
        if font is None:
            font = ImageFont.load_default()

        for room_name, points in room_polygons.items():
            pixel_points = _pixel_polygon(points, min_x, min_y, max_x, max_y, img_w, img_h)
            if len(pixel_points) < 3:
                continue
            draw.polygon(pixel_points, fill=(224, 236, 255, 255), outline=(*ROOM_COLOR, 220), width=2)
            xs = [p[0] for p in pixel_points]
            ys = [p[1] for p in pixel_points]
            cx = int(sum(xs) / len(xs))
            cy = int(sum(ys) / len(ys))
            text_bbox = draw.textbbox((0, 0), room_name, font=font)
            text_w = text_bbox[2] - text_bbox[0]
            text_h = text_bbox[3] - text_bbox[1]
            draw.text((cx - text_w // 2, cy - text_h // 2), room_name, fill=(*ROOM_COLOR, 255), font=font)

        for zone in no_go_zones:
            pixel_points = _pixel_polygon(zone.get("points", []), min_x, min_y, max_x, max_y, img_w, img_h)
            if len(pixel_points) < 3:
                continue
            hatch = _draw_hatch_overlay(pixel_points, img_w, img_h, (220, 38, 38, NOGO_HATCH_ALPHA))
            if hatch:
                image = Image.alpha_composite(image, hatch)
                draw = ImageDraw.Draw(image, "RGBA")

        buf = io.BytesIO()
        image.convert("RGB").save(buf, format="JPEG", quality=85)
        return buf.getvalue()

    async def async_image(self) -> bytes | None:
        """Return the rendered floor-plan image."""
        rendered = await asyncio.to_thread(self._render_map)
        if rendered:
            self._last_image = rendered
        return self._last_image
