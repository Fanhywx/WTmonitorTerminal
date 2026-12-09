"""Read independent WT-Heatmaps packs and align them to the active map."""
from dataclasses import dataclass
from enum import Enum, auto
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from .live_maps import map_geometry


HEATMAP_PACK = "heatmaps.zip"
BUNDLED_HEATMAP_PACK = Path("heatmaps") / HEATMAP_PACK
_LEVEL = re.compile(r"avg_[a-z0-9_]+")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_MAX_IMAGE_BYTES = 12 * 1024 * 1024


class HeatmapPackStatus(Enum):
    READY = auto()
    MISSING = auto()
    UNREADABLE = auto()


@dataclass(frozen=True)
class HeatmapAsset:
    pack: Path
    level: str
    digest: str
    size: tuple[int, int]
    length: int
    bounds: tuple[float, float, float, float] | None
    revision: tuple[int, int, int] | None = None

    @property
    def member(self):
        return f"images/{self.level}.webp"

    def read(self):
        with ZipFile(self.pack) as archive:
            entry = archive.getinfo(self.member)
            if entry.file_size != self.length:
                raise ValueError("Unexpected heatmap size")
            payload = archive.read(entry)
        if sha256(payload).hexdigest() != self.digest:
            raise ValueError("Unexpected heatmap checksum")
        return payload


@dataclass(frozen=True)
class HeatmapSelection:
    status: HeatmapPackStatus
    asset: HeatmapAsset | None = None
    source: str = "none"
    reason: str | None = None


class HeatmapArchive:
    def __init__(self, data_root: Path, resources: Path | None = None):
        self.path = data_root / HEATMAP_PACK
        self.bundled_path = resources / BUNDLED_HEATMAP_PACK if resources is not None else None
        self._cache = {}

    def find(self, level):
        return self.lookup(level)[0]

    def lookup(self, level) -> tuple[HeatmapAsset | None, HeatmapPackStatus]:
        """Return the map asset and the status of the archive used to look it up."""
        selection = self.select(level)
        return selection.asset, selection.status

    def select(self, level, *, failed_custom=None):
        custom_status, custom_asset = self._lookup(self.path, level)
        custom_read_failed = custom_asset is not None and custom_asset == failed_custom
        if custom_status is HeatmapPackStatus.READY and not custom_read_failed:
            return HeatmapSelection(custom_status, custom_asset, "custom")

        bundled_status, bundled_asset = self._lookup(self.bundled_path, level)
        if bundled_status is HeatmapPackStatus.READY and (not custom_read_failed or bundled_asset is not None):
            reason = None
            if custom_read_failed:
                reason = "custom-image-unreadable"
            elif custom_status is HeatmapPackStatus.UNREADABLE:
                reason = "custom-pack-unreadable"
            return HeatmapSelection(bundled_status, bundled_asset, "bundled", reason)
        if custom_read_failed:
            return HeatmapSelection(HeatmapPackStatus.UNREADABLE, source="custom", reason="custom-image-unreadable")
        if custom_status is HeatmapPackStatus.UNREADABLE:
            return HeatmapSelection(custom_status, source="custom")
        if bundled_status is HeatmapPackStatus.UNREADABLE:
            return HeatmapSelection(bundled_status, source="bundled")
        return HeatmapSelection(HeatmapPackStatus.MISSING)

    def _lookup(self, pack, level):
        if pack is None:
            return HeatmapPackStatus.MISSING, None
        try:
            stat = pack.stat()
        except (FileNotFoundError, NotADirectoryError):
            self._cache.pop(pack, None)
            return HeatmapPackStatus.MISSING, None
        except OSError:
            self._cache.pop(pack, None)
            return HeatmapPackStatus.UNREADABLE, None
        revision = stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size
        cached_revision, assets = self._cache.get(pack, (None, None))
        if cached_revision != revision:
            assets = self._read_manifest(pack, revision)
            self._cache[pack] = revision, assets
        if assets is None:
            return HeatmapPackStatus.UNREADABLE, None
        return HeatmapPackStatus.READY, assets.get(level) if isinstance(level, str) else None

    def _read_manifest(self, pack, revision):
        try:
            with ZipFile(pack) as archive:
                entry = archive.getinfo("manifest.json")
                if entry.file_size > 1024 * 1024:
                    return None
                manifest = json.loads(archive.read(entry))
            if manifest.get("schema_version") != 1:
                return None
            images = manifest["images"]
            assets = {
                asset.level: asset for level, entry in images.items()
                if (asset := self._parse_asset(pack, level, entry, revision)) is not None
            }
            return assets if len(assets) == len(images) else None
        except (OSError, BadZipFile, KeyError, AttributeError, ValueError, TypeError, RuntimeError, OverflowError, ZlibError):
            return None

    def _parse_asset(self, pack, level, entry, revision):
        if not _LEVEL.fullmatch(level) or not isinstance(entry, dict):
            return None
        if entry.get("file") != f"images/{level}.webp":
            return None
        width, height, length = (entry.get(key) for key in ("width", "height", "bytes"))
        if not (type(width) is type(height) is type(length) is int
                and 0 < width <= 8192 and 0 < height <= 8192
                and 0 < length <= _MAX_IMAGE_BYTES):
            return None
        digest = entry.get("sha256")
        if not isinstance(digest, str) or not _DIGEST.fullmatch(digest):
            return None
        bounds = entry.get("world_bounds")
        if not (isinstance(bounds, list) and len(bounds) == 4
                and all(type(value) in (int, float) and isfinite(value) for value in bounds)
                and bounds[2] > bounds[0] and bounds[3] > bounds[1]):
            bounds = None
        return HeatmapAsset(pack, level, digest, (width, height), length,
                            tuple(bounds) if bounds else None, revision)


def heatmap_placement(asset, info, public_image, *, offline=False):
    """Return the normalized position and size of the heatmap on the base image."""
    if asset is None:
        return None
    if offline:
        if isinstance(public_image, str):
            texture = public_image.rsplit("/", 1)[-1].split("#")[-1]
            if texture in (f"{asset.level}_tankmap.png", f"{asset.level}_tankmap$hq"):
                return 0.0, 0.0, 1.0, 1.0
        # The cached /map.img for this variant uses the central half of the public map.
        if public_image == "/map.img" and asset.level == "avg_american_valley":
            return -.5, -.5, 2.0, 2.0
        return None
    if info is None or info.hud_type != 1 or not asset.bounds:
        return None
    geometry = map_geometry(info)
    if geometry is None:
        return None
    x, top, width, height = geometry
    left, bottom, right, upper = asset.bounds
    if left >= x + width or right <= x or upper <= top - height or bottom >= top:
        return None
    return (left - x) / width, (top - upper) / height, (right - left) / width, (upper - bottom) / height
