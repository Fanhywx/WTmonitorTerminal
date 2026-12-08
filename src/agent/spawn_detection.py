"""Look up configured spawn detection areas for a public mission briefing."""
import hashlib
import json
import logging
from functools import lru_cache
from pathlib import Path

from ..store.areas import Area


ASSET = Path("assets/spawn-detection.json")
MODES = ("arcade", "realistic", "hardcore")
log = logging.getLogger(__name__)


def public_layout_key(layout: dict) -> str:
    objects = [{key: obj[key] for key in ("x", "y", "type", "color", "icon", "zone_label")
                if key in obj} for obj in layout["objects"]]
    encoded = json.dumps([layout.get("id"), layout.get("source"), objects],
                         sort_keys=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


@lru_cache(maxsize=1)
def _catalog():
    try:
        resource = Path(__file__).resolve().parents[2] / ASSET
        return json.loads(resource.read_text(encoding="utf-8"))["maps"]
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, KeyError):
        log.warning("Could not load spawn detection areas")
        return {}


def layout_areas(public_image, layout, difficulty):
    by_layout = _catalog().get(public_image)
    if not by_layout or not isinstance(layout.get("objects"), list):
        return ()
    areas = by_layout.get(public_layout_key(layout), {})
    shapes = areas.get(layout.get("difficulty") or difficulty, [])
    return tuple(Area(f"public-{team}-{geometry!r}", "rally", shape,
                      tuple(map(tuple, geometry)) if shape == "polygon" else tuple(geometry))
                 for team, shape, geometry in shapes)
