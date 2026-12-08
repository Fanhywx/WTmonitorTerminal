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


class HeatmapArchive:
    def __init__(self, data_root: Path, resources: Path | None = None):
        self.path = data_root / HEATMAP_PACK
        self.bundled_path = resources / BUNDLED_HEATMAP_PACK if resources is not None else None
        self._signature = None
        self._assets = None

    def find(self, level):
        return self.lookup(level)[0]

    def lookup(self, level) -> tuple[HeatmapAsset | None, HeatmapPackStatus]:
        """Return the map asset and the status of the archive used to look it up."""
        try:
            pack = self.path if self.path.is_file() else self.bundled_path or self.path
            stat = pack.stat()
        except OSError as error:
            self._signature = None
            self._assets = None
            if isinstance(error, (FileNotFoundError, NotADirectoryError)):
                return None, HeatmapPackStatus.MISSING
            return None, HeatmapPackStatus.UNREADABLE
        signature = pack, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size
        if self._signature != signature:
            self._assets = self._read_manifest(pack)
            self._signature = signature
        if self._assets is None:
            return None, HeatmapPackStatus.UNREADABLE
        asset = self._assets.get(level) if isinstance(level, str) else None
        return asset, HeatmapPackStatus.READY

    def _read_manifest(self, pack):
        try:
            with ZipFile(pack) as archive:
                entry = archive.getinfo("manifest.json")
                if entry.file_size > 1024 * 1024:
                    return None
                manifest = json.loads(archive.read(entry))
            if manifest.get("schema_version") != 1:
                return None
            return {
                asset.level: asset for level, entry in manifest["images"].items()
                if (asset := self._parse_asset(pack, level, entry)) is not None
            }
        except (OSError, BadZipFile, KeyError, AttributeError, ValueError, TypeError, RuntimeError, ZlibError):
            return None

    def _parse_asset(self, pack, level, entry):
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
                            tuple(bounds) if bounds else None)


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
