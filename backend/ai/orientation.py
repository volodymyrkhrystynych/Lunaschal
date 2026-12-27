"""Which way up is a photo? Asked of the chat model, which takes images.

Asking about one view does not work well: a model will describe a sideways photo
perfectly without noticing it is sideways. So the four rotations are shown side
by side, and the question is asked again with the whole set turned a quarter
each time. Only answers that point at the same correction count. Measured on 30
stored photos with three of four rounds required: 25 corrected, 5 undecided,
none wrong.
"""
import base64
import io
import json
import random
from pathlib import Path

from backend.ai.llm import _complete

ROUNDS = 4
NEEDED = 3

_PROMPT = ('These four panels A, B, C, D show the same photo at different rotations. '
           'Which panel is the right way up?')
_SCHEMA = {
    'type': 'object',
    'properties': {'panel': {'type': 'string', 'enum': list('ABCD')}},
    'required': ['panel'],
    'additionalProperties': False,
}


def _turned(image, turns: int):
    """`image` rotated `turns` quarter turns clockwise."""
    from PIL import Image

    ops = (None, Image.Transpose.ROTATE_270, Image.Transpose.ROTATE_180,
           Image.Transpose.ROTATE_90)
    return image if turns % 4 == 0 else image.transpose(ops[turns % 4])


def _grid_uri(image, order: list[int]) -> str:
    from PIL import Image, ImageDraw, ImageFont

    grid = Image.new('RGB', (1200, 1200), 'white')
    draw = ImageDraw.Draw(grid)
    font = ImageFont.load_default(32)
    for i, turns in enumerate(order):
        panel = _turned(image, turns).copy()
        panel.thumbnail((560, 560))
        x, y = (i % 2) * 600, (i // 2) * 600
        grid.paste(panel, (x + (600 - panel.width) // 2, y + 40 + (560 - panel.height) // 2))
        draw.text((x + 10, y + 4), 'ABCD'[i], fill='black', font=font)
    buf = io.BytesIO()
    grid.save(buf, format='JPEG', quality=85)
    return 'data:image/jpeg;base64,' + base64.b64encode(buf.getvalue()).decode('ascii')


def _ask(uri: str) -> str | None:
    """The panel the model picks, or None when its reply is not one."""
    message, _ = _complete(
        label='photo_orientation',
        messages=[{'role': 'user', 'content': [
            {'type': 'image_url', 'image_url': {'url': uri}},
            {'type': 'text', 'text': _PROMPT},
        ]}],
        max_tokens=400,
        temperature=0,
        response_format={'type': 'json_schema',
                         'json_schema': {'name': 'response', 'schema': _SCHEMA}},
        extra_body={'chat_template_kwargs': {'enable_thinking': False}},
        timeout=600,
    )
    try:
        panel = json.loads(message.content or '')['panel']
    except (ValueError, KeyError, TypeError):
        return None
    return panel if panel in ('A', 'B', 'C', 'D') else None


def clockwise_turns_needed(path: Path) -> int | None:
    """Quarter turns clockwise that would stand the photo up (0 = leave it),
    or None when the rounds do not agree."""
    import backend.imaging  # noqa: F401  (registers the HEIF opener)
    from PIL import Image, ImageOps

    with Image.open(path) as source:
        image = ImageOps.exif_transpose(source).convert('RGB')
    image.thumbnail((768, 768))

    # One panel order for every round. The image itself turns a quarter each
    # round, so the upright view lands in a different panel each time: a model
    # that favours one grid position votes four different corrections and never
    # reaches NEEDED, while one that sees which way is up votes the same one.
    # (A fresh shuffle per round only made that unlikely, and seeding it by the
    # file name made it the same shuffle for every journal photo, which are all
    # `attachment.jpg`.) Seeded by the whole path, so a preempted job asks the
    # same questions again and different photos get different layouts.
    order = random.Random(str(path)).sample(range(4), 4)
    votes: list[int] = []
    for turned in range(ROUNDS):
        panel = _ask(_grid_uri(_turned(image, turned), order))
        if panel is not None:
            # The chosen panel is the view turned `turned` then `order[i]`.
            votes.append((turned + order['ABCD'.index(panel)]) % 4)
        best = max(set(votes), key=votes.count) if votes else None
        if best is not None and votes.count(best) >= NEEDED:
            return best
        if (votes.count(best) if votes else 0) + (ROUNDS - turned - 1) < NEEDED:
            break
    return None
