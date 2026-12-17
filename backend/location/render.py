"""Draw one day's trail and its pins (backend/location/pins.py) over map tiles, as a PNG.

Web Mercator throughout, the projection every slippy-map tile is cut in, so a
point's pixel is the same arithmetic the tile grid uses. The tile source is a
parameter (`fetch_tile(z, x, y) -> Image | None`) so tests draw without a
network; a missing tile is a plain background square, never an error.

Lines are drawn on a 2x overlay and scaled down, which is the antialiasing
Pillow's ImageDraw doesn't do on its own. Tiles go on the base unscaled,
because upscaling a tile to downscale it again only blurs it.
"""
import io
import math
from typing import Callable

from PIL import Image, ImageDraw, ImageFont

from backend.location.pins import Pin
from backend.location.trail import Fix, Segment

TILE = 256
MIN_ZOOM, MAX_ZOOM = 2, 16
SIZE = (1200, 800)
PAD = 70
SS = 2  # overlay supersampling

ROUTE = (37, 99, 235)
ENTRY = (234, 88, 12)
# One colour per pin kind; journal keeps the orange it always had. Mirrored by
# the phone's map (apple/App) and the web caption, so a kind reads the same.
PIN_COLOURS = {'journal': ENTRY, 'food': (219, 39, 119), 'spending': (202, 138, 4),
               'calendar': (13, 148, 136)}
# Visits at a Home or Work place (backend/place_roles.py), told apart from
# the route's blue and the entries' orange.
PLACE_COLOURS = {'home': (22, 163, 74), 'work': (147, 51, 234)}
WHITE = (255, 255, 255)
BACKGROUND = (232, 234, 237)
# Tiles are washed toward white so the trail, not the street names, is what
# the eye lands on.
TILE_WASH = 0.3
ATTRIBUTION = '© OpenStreetMap contributors'

TileFetcher = Callable[[int, int, int], 'Image.Image | None']


def world_px(lat: float, lon: float, z: int) -> tuple[float, float]:
    """A coordinate's pixel in the whole-world image at zoom z."""
    scale = TILE * 2 ** z
    lat = max(min(lat, 85.05112878), -85.05112878)
    s = math.sin(math.radians(lat))
    return (lon + 180) / 360 * scale, (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * scale


def fit_zoom(coords: list[tuple[float, float]], size=SIZE, pad=PAD) -> int:
    """The closest zoom at which every coordinate fits inside the padded frame."""
    w, h = size[0] - 2 * pad, size[1] - 2 * pad
    for z in range(MAX_ZOOM, MIN_ZOOM - 1, -1):
        xs, ys = zip(*(world_px(lat, lon, z) for lat, lon in coords))
        if max(xs) - min(xs) <= w and max(ys) - min(ys) <= h:
            return z
    return MIN_ZOOM


def _dashed(draw: ImageDraw.ImageDraw, a, b, fill, width, dash=14 * SS, gap=10 * SS) -> None:
    length = math.dist(a, b)
    if length == 0:
        return
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    pos = 0.0
    while pos < length:
        end = min(pos + dash, length)
        draw.line([(a[0] + ux * pos, a[1] + uy * pos), (a[0] + ux * end, a[1] + uy * end)], fill=fill, width=width)
        pos = end + gap


def _dot(draw: ImageDraw.ImageDraw, p, r, fill, ring=3) -> None:
    r, ring = r * SS, ring * SS
    draw.ellipse([p[0] - r - ring, p[1] - r - ring, p[0] + r + ring, p[1] + r + ring], fill=WHITE)
    draw.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r], fill=fill)


def _square(draw: ImageDraw.ImageDraw, p, r, fill, ring=3) -> None:
    r, ring, c = r * SS, ring * SS, 3 * SS
    draw.rounded_rectangle([p[0] - r - ring, p[1] - r - ring, p[0] + r + ring, p[1] + r + ring],
                           radius=c + ring, fill=WHITE)
    draw.rounded_rectangle([p[0] - r, p[1] - r, p[0] + r, p[1] + r], radius=c, fill=fill)


def _strokes(overlay: Image.Image, strokes: list[dict], px) -> None:
    """The user's drawing. Each highlight goes on a layer of its own, so where
    one crosses itself it is still one even wash rather than darker knots."""
    for stroke in strokes:
        colour = tuple(int(stroke['color'][i:i + 2], 16) for i in (1, 3, 5))
        highlight = stroke['tool'] == 'highlight'
        # Widths are screen points on the phone; the picture is about three
        # phone-widths across, so a point is drawn as roughly 1.5px.
        width = max(1, round(stroke['width'] * 1.5 * SS))
        layer = Image.new('RGBA', overlay.size, (0, 0, 0, 0)) if highlight else overlay
        draw = ImageDraw.Draw(layer)
        fill = (*colour, 255)
        pts = [px(p[0], p[1]) for p in stroke['points']]
        if len(pts) > 1:
            draw.line(pts, fill=fill, width=width, joint='curve')
        r = width / 2
        for p in (pts[0], pts[-1]):
            draw.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r], fill=fill)
        if highlight:
            layer.putalpha(layer.getchannel('A').point(lambda a: a * 90 // 255))
            overlay.alpha_composite(layer)


def _font(size: int):
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1 has only the bitmap font
        return ImageFont.load_default()


def frame(coords: list[tuple[float, float]], size=SIZE, pad=PAD) -> tuple[int, float, float]:
    """(zoom, left, top): the zoom that fits `coords` and the world pixel of
    the picture's top-left corner, centred on their bounding box."""
    z = fit_zoom(coords, size, pad)
    xs, ys = zip(*(world_px(lat, lon, z) for lat, lon in coords))
    return z, (min(xs) + max(xs)) / 2 - size[0] / 2, (min(ys) + max(ys)) / 2 - size[1] / 2


def tile_base(z: int, left: float, top: float, size, fetch_tile: TileFetcher) -> Image.Image:
    """The washed-out map under everything, as an RGB image of `size`."""
    base = Image.new('RGB', size, BACKGROUND)
    tiles = 2 ** z
    wash = Image.new('RGB', (TILE, TILE), WHITE)
    for ty in range(math.floor(top / TILE), math.floor((top + size[1]) / TILE) + 1):
        if not 0 <= ty < tiles:
            continue
        for tx in range(math.floor(left / TILE), math.floor((left + size[0]) / TILE) + 1):
            tile = fetch_tile(z, tx % tiles, ty)
            if tile is not None:
                tile = Image.blend(tile.convert('RGB').resize((TILE, TILE)), wash, TILE_WASH)
                base.paste(tile, (round(tx * TILE - left), round(ty * TILE - top)))
    return base


def attribution(image: Image.Image) -> None:
    """The tile licence's credit, bottom right. Draws on an RGBA image."""
    label = ImageDraw.Draw(image)
    font = _font(14)
    box = label.textbbox((0, 0), ATTRIBUTION, font=font)
    tw, th = box[2] - box[0], box[3] - box[1]
    x, y = image.size[0] - tw - 10, image.size[1] - th - 10
    label.rectangle([x - 5, y - 4, x + tw + 5, y + th + 6], fill=(255, 255, 255, 210))
    label.text((x, y - box[1]), ATTRIBUTION, fill=(60, 60, 60), font=font)


def render(fixes: list[Fix], segments: list[Segment], places: list[Fix],
           pins: list[Pin], fetch_tile: TileFetcher, size=SIZE,
           place_roles: list[str | None] | None = None,
           strokes: list[dict] | None = None) -> bytes:
    """`place_roles`, parallel to `places`, colours a visit by the role of the
    place it was at; None (or no list) keeps the route colour. `strokes` is
    what the user drew (drawing.py), painted over everything else."""
    strokes = strokes or []
    coords = ([(f.lat, f.lon) for f in fixes] + [p.coord for p in pins]
              + [(pt[0], pt[1]) for s in strokes for pt in s['points']])
    if not coords:
        raise ValueError('nothing to draw')
    z, left, top = frame(coords, size)
    base = tile_base(z, left, top, size, fetch_tile)

    overlay = Image.new('RGBA', (size[0] * SS, size[1] * SS), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    def px(lat, lon):
        x, y = world_px(lat, lon, z)
        return (x - left) * SS, (y - top) * SS

    for seg in segments:
        if seg.style == 'jump':
            _dashed(draw, px(seg.a.lat, seg.a.lon), px(seg.b.lat, seg.b.lon), (*ROUTE, 170), 3 * SS)
    # Casing first, then every route on top, so crossings don't show seams.
    tracks = [(px(s.a.lat, s.a.lon), px(s.b.lat, s.b.lon)) for s in segments if s.style == 'track']
    for width, fill in ((10 * SS, WHITE), (6 * SS, ROUTE)):
        r = width / 2
        for a, b in tracks:
            draw.line([a, b], fill=fill, width=width)
            for p in (a, b):
                draw.ellipse([p[0] - r, p[1] - r, p[0] + r, p[1] + r], fill=fill)
    for i, place in enumerate(places):
        role = place_roles[i] if place_roles and i < len(place_roles) else None
        _dot(draw, px(place.lat, place.lon), 8, PLACE_COLOURS.get(role, ROUTE))
    # A day with fixes but no route still shows where they were.
    if not segments and fixes:
        for f in fixes:
            _dot(draw, px(f.lat, f.lon), 5, ROUTE, ring=2)
    # A calendar event is a square: it is a span the user planned, not a
    # moment they recorded, and should not read as one more entry.
    for pin in pins:
        shape = _square if pin.kind == 'calendar' else _dot
        shape(draw, px(pin.lat, pin.lon), 9 if pin.kind != 'calendar' else 8, PIN_COLOURS.get(pin.kind, ENTRY))
    _strokes(overlay, strokes, px)

    base = base.convert('RGBA')
    base.alpha_composite(overlay.resize(size, Image.LANCZOS))
    attribution(base)

    out = io.BytesIO()
    base.convert('RGB').save(out, 'PNG', optimize=True)
    return out.getvalue()
