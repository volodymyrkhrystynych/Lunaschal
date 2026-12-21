"""The exercises a gaming step can cost, each with a diagram and form cues.

Everything here can be done at home with two 20 lb dumbbells and nothing else
(no bench, bar, band or pull-up bar, and no step or chair), and counts in reps
from the workout log. The plan (`exercise.py`) draws its three from this
library, so every card can show how to do each one.

**A diagram is two poses of a stick figure seen from the side, facing right**
(a start and a finish). Each pose is written as the *angle of each bone*, not as
coordinates, so a limb is the same length in both frames and cannot be drawn
wrong by a typo; `solve` turns the angles into joint positions. Angles are
degrees counter-clockwise from "right": 0 is forward, 90 is up, 180 is back,
270 is straight down. The solved joints go to the clients in a 100 x 100 box
(y down, like SVG and a SwiftUI canvas) so web and iOS both just draw lines.
The one scale and offset is shared by both frames of an exercise, so the figure
moves between them instead of jumping.

**Names are the log's canonical names, and matching is looser than equality**:
`canonicalize` folds a name onto whatever the user has trained before ("squats"
becomes "back squat" if that is what they log at the gym), so the same exercise
reaches the log as several strings. A logged name is scored against every entry
and credited to the best one only, so one set never counts twice:

* 3: the name or an alias exactly ("situps", "push-ups");
* 2: it contains every word of a multi-word name ("dumbbell bent over row"),
  the entry with the most matched words winning;
* 1: it ends in the entry's *tail* word ("back squat" ends in "squat"), unless it
  holds an excluding word ("leg curl" is not a biceps curl). This is what catches
  a name the log folded onto something longer.

A tie at the top credits nothing, which is safer than crediting the wrong one.
`family` groups the exercises whose strength moves together (the two curls), so
the plan can carry progress from one to the other.
"""
from dataclasses import dataclass, field, replace
from functools import lru_cache
from math import cos, radians, sin

from backend.lifestyle.exercises import normalize_exercise

# Segment lengths, in the figure's own units.
TORSO, THIGH, SHIN, FOOT = 30.0, 24.0, 23.0, 8.0
UPPER, FORE = 16.0, 15.0
HEAD_R, HEAD_GAP = 5.5, 3.0
BELL_R = 3.4
PAD = 7.0  # margin round the figure in the 100 x 100 box

# The four muscle groups a plan spreads across.
GROUPS = ('legs', 'push', 'pull', 'core')

JOINTS = ('hip', 'knee', 'ankle', 'toe', 'neck', 'elbow', 'wrist')


@dataclass(frozen=True)
class Frame:
    """One pose, as bone angles. `thigh`/`shin`/`foot` are the near leg,
    `leg2` an optional far leg `(thigh, shin, foot)`, `up`/`fore` the near
    arm. `touch` are the joints on the floor (the floor is where they sit);
    `anchor` is the joint held at the same x in every frame."""
    label: str
    torso: float
    thigh: float
    shin: float
    up: float
    fore: float
    foot: float = 0.0
    leg2: tuple[float, float, float] | None = None
    touch: tuple[str, ...] = ('ankle', 'toe')
    anchor: str = 'ankle'
    bell: bool = False
    head: float | None = None  # where the head sits from the neck; the torso's line if None


@dataclass(frozen=True)
class Entry:
    id: str
    name: str          # canonical, what the workout log stores
    label: str
    group: str
    equipment: str     # 'dumbbells' or 'none'
    muscles: str
    start: int         # reps asked for when there is no history to go on
    cues: tuple[str, ...]
    frames: tuple[Frame, Frame]
    aliases: tuple[str, ...] = field(default_factory=tuple)
    family: str = ''   # exercises whose strength moves together; '' stands alone
    tails: tuple[str, ...] = ()      # last words that still count (see the module docstring)
    excludes: tuple[str, ...] = ()   # words that stop a tail from counting

    @property
    def names(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


def _dir(angle: float) -> tuple[float, float]:
    return cos(radians(angle)), sin(radians(angle))


def _add(p: tuple[float, float], angle: float, length: float) -> tuple[float, float]:
    dx, dy = _dir(angle)
    return p[0] + dx * length, p[1] + dy * length


def solve(frame: Frame) -> dict[str, tuple[float, float]]:
    """Joint positions (x right, y up) with the hip at the origin."""
    hip = (0.0, 0.0)
    knee = _add(hip, frame.thigh, THIGH)
    ankle = _add(knee, frame.shin, SHIN)
    toe = _add(ankle, frame.foot, FOOT)
    neck = _add(hip, frame.torso, TORSO)
    elbow = _add(neck, frame.up, UPPER)
    wrist = _add(elbow, frame.fore, FORE)
    head = _add(neck, frame.torso if frame.head is None else frame.head, HEAD_R + HEAD_GAP)
    points = {'hip': hip, 'knee': knee, 'ankle': ankle, 'toe': toe, 'neck': neck,
              'elbow': elbow, 'wrist': wrist, 'head': head}
    if frame.leg2 is not None:
        thigh, shin, foot = frame.leg2
        knee2 = _add(hip, thigh, THIGH)
        ankle2 = _add(knee2, shin, SHIN)
        points.update({'knee2': knee2, 'ankle2': ankle2, 'toe2': _add(ankle2, foot, FOOT)})
    return points


def _grounded(entry: Entry) -> list[dict[str, tuple[float, float]]]:
    """Each frame solved, shifted so its anchor sits at x=0 and its floor
    contacts at y=0 (the floor is their average height)."""
    out = []
    for frame in entry.frames:
        points = solve(frame)
        ax = points[frame.anchor][0]
        floor = sum(points[j][1] for j in frame.touch) / len(frame.touch)
        out.append({k: (x - ax, y - floor) for k, (x, y) in points.items()})
    return out


def grounded(entry: Entry) -> list[dict[str, tuple[float, float]]]:
    """`_grounded`, for the tests: the figure in its own units."""
    return _grounded(entry)


@lru_cache(maxsize=None)
def guide(entry_id: str) -> dict | None:
    """What a client needs to draw and explain one exercise: both frames as
    joints in a 100 x 100 box (y down), the floor line and the cues."""
    entry = BY_ID.get(entry_id)
    if entry is None:
        return None
    frames = _grounded(entry)
    xs, ys = [], []
    for frame, points in zip(entry.frames, frames):
        for key, (x, y) in points.items():
            r = HEAD_R if key == 'head' else 0.0
            xs += [x - r, x + r]
            ys += [y - r, y + r]
        if frame.bell:
            wx, wy = points['wrist']
            xs += [wx - BELL_R, wx + BELL_R]
            ys += [wy - BELL_R, wy + BELL_R]
    ys.append(0.0)
    scale = (100 - 2 * PAD) / max(max(xs) - min(xs), max(ys) - min(ys))
    left = (100 - (max(xs) - min(xs)) * scale) / 2 - min(xs) * scale
    bottom = (100 + (max(ys) - min(ys)) * scale) / 2 + min(ys) * scale

    def at(p: tuple[float, float]) -> list[float]:
        return [round(left + p[0] * scale, 1), round(bottom - p[1] * scale, 1)]

    drawn = []
    for frame, points in zip(entry.frames, frames):
        item = {'label': frame.label,
                **{k: at(points[k]) for k in ('head', *JOINTS)},
                'leg2': ({'knee': at(points['knee2']), 'ankle': at(points['ankle2']),
                          'toe': at(points['toe2'])} if frame.leg2 else None),
                'bell': at(points['wrist']) if frame.bell else None}
        drawn.append(item)
    return {'id': entry.id, 'label': entry.label, 'equipment': entry.equipment,
            'group': entry.group, 'muscles': entry.muscles, 'cues': list(entry.cues),
            'frames': drawn, 'headR': round(HEAD_R * scale, 1), 'bellR': round(BELL_R * scale, 1),
            'ground': round(bottom, 1)}


# ---------------------------------------------------------------------------
# The library. Standing is torso 90, thigh 270, shin 270: a person upright.

_EQUIP_NOTE = 'one 20 lb dumbbell'

_ENTRIES: tuple[Entry, ...] = (
    Entry('goblet-squat', 'goblet squat', 'Goblet squat', 'legs', 'dumbbells', 'Quads, glutes', 12, (
        f'Hold {_EQUIP_NOTE} upright against your chest, elbows pointing down.',
        'Feet a little wider than your hips, toes turned slightly out.',
        'Sit down between your knees until your thighs are about parallel; keep your chest tall.',
        'Push through the whole foot to stand. Knees track over your toes.',
    ), (
        Frame('Start', 90, 270, 270, 285, 80, bell=True),
        Frame('Down', 62, 358, 250, 300, 80, bell=True),
    ), ('squat', 'bodyweight squat', 'dumbbell squat')),
    Entry('reverse-lunge', 'reverse lunge', 'Reverse lunge', 'legs', 'dumbbells', 'Quads, glutes', 12, (
        'A dumbbell in each hand, arms hanging at your sides.',
        'Step one foot back and lower until both knees are bent about 90 degrees.',
        'Front knee stays over your ankle; torso stays tall.',
        'Push through the front heel to stand. Alternate legs and count every rep.',
    ), (
        Frame('Start', 90, 270, 270, 270, 270, bell=True),
        Frame('Down', 90, 355, 265, 270, 270, leg2=(255, 175, 320), bell=True),
    ), ('lunge', 'dumbbell lunge')),
    Entry('romanian-deadlift', 'romanian deadlift', 'Romanian deadlift', 'legs', 'dumbbells',
          'Hamstrings, glutes, back', 12, (
        'Dumbbells in front of your thighs, knees slightly bent and staying that way.',
        'Push your hips straight back; the dumbbells slide down your legs.',
        'Keep your back flat. Stop at mid-shin, or when your hamstrings stretch.',
        'Squeeze your glutes to stand tall.',
    ), (
        Frame('Start', 90, 270, 270, 272, 272, bell=True),
        Frame('Hinge', 28, 285, 262, 270, 270, bell=True),
    ), ('rdl',)),
    Entry('glute-bridge', 'glute bridge', 'Glute bridge', 'legs', 'none', 'Glutes, hamstrings', 15, (
        'Lie on your back, knees bent, feet flat and hip-width, close to your hips.',
        'Press through your heels and lift your hips until shoulders, hips and knees are in a line.',
        'Squeeze your glutes at the top. Do not arch your lower back.',
        'Lower slowly.',
    ), (
        Frame('Start', 180, 55, 305, 0, 0, touch=('ankle', 'toe', 'hip', 'neck')),
        Frame('Up', 205, 25, 270, 0, 0, touch=('ankle', 'toe', 'neck')),
    ), ('hip bridge', 'bridge')),
    Entry('calf-raise', 'calf raise', 'Calf raise', 'legs', 'dumbbells', 'Calves', 20, (
        'Dumbbells at your sides, feet hip-width.',
        'Rise onto the balls of your feet as high as you can.',
        'Pause for a second at the top, then lower all the way down slowly.',
    ), (
        Frame('Start', 90, 270, 270, 270, 270, bell=True),
        Frame('Up', 90, 270, 270, 270, 270, foot=335, touch=('toe',), anchor='toe', bell=True),
    ), ('standing calf raise',)),
    Entry('push-up', 'push up', 'Push-up', 'push', 'none', 'Chest, shoulders, triceps', 10, (
        'Hands under your shoulders, body in one straight line from head to heels.',
        'Lower until your chest is almost on the floor, elbows about 45 degrees from your sides.',
        'Do not let your hips sag or pike up.',
        'Press back up until your arms are straight.',
    ), (
        Frame('Up', 18, 198, 198, 270, 270, foot=240, touch=('toe', 'wrist'), anchor='toe'),
        Frame('Down', 8, 188, 188, 224, 334, foot=240, touch=('toe', 'wrist'), anchor='toe'),
    ), ('pushup', 'press up')),
    Entry('floor-press', 'floor press', 'Floor press', 'push', 'dumbbells', 'Chest, triceps', 10, (
        'Lie on your back, knees bent, a dumbbell in each hand.',
        'Lower until your upper arms rest on the floor, elbows about 45 degrees from your body.',
        'Press straight up until your arms are straight above your chest.',
        'Keep your wrists straight; do not bounce off the floor.',
    ), (
        Frame('Down', 180, 55, 305, 0, 90, touch=('ankle', 'toe', 'hip', 'neck'), bell=True),
        Frame('Press', 180, 55, 305, 90, 90, touch=('ankle', 'toe', 'hip', 'neck'), bell=True),
    ), ('dumbbell floor press',)),
    Entry('overhead-press', 'overhead press', 'Overhead press', 'push', 'dumbbells',
          'Shoulders, triceps', 10, (
        'Stand tall, a dumbbell at each shoulder, palms facing forward.',
        'Tighten your abs and glutes so you do not lean back.',
        'Press straight up until your arms are straight beside your ears.',
        'Lower under control to your shoulders.',
    ), (
        Frame('Start', 90, 270, 270, 285, 85, bell=True),
        Frame('Press', 90, 270, 270, 92, 92, bell=True, head=50),
    ), ('shoulder press',)),
    Entry('tricep-extension', 'tricep extension', 'Overhead triceps extension', 'push', 'dumbbells',
          'Triceps', 10, (
        f'Hold {_EQUIP_NOTE} overhead in both hands, elbows pointing at the ceiling.',
        'Keep your elbows close to your ears and your ribs down.',
        'Bend your elbows to lower the dumbbell behind your head.',
        'Straighten your arms to stand it back up.',
    ), (
        Frame('Down', 90, 270, 270, 90, 205, bell=True, head=50),
        Frame('Up', 90, 270, 270, 92, 92, bell=True, head=50),
    ), ('overhead tricep extension',)),
    Entry('bent-over-row', 'bent over row', 'Bent-over row', 'pull', 'dumbbells', 'Back, biceps', 12, (
        'Hinge at your hips until your torso is about 45 degrees, back flat, knees soft.',
        'Pull the dumbbells toward your hips, elbows close to your body.',
        'Squeeze your shoulder blades together at the top.',
        'Lower until your arms are straight. Do not jerk your torso.',
    ), (
        Frame('Down', 40, 280, 262, 270, 270, bell=True),
        Frame('Pull', 40, 280, 262, 195, 265, bell=True),
    ), ('dumbbell row', 'single arm row', 'one arm row')),
    Entry('bicep-curl', 'bicep curl', 'Biceps curl', 'pull', 'dumbbells', 'Biceps', 12, (
        'Stand tall, a dumbbell in each hand, palms facing forward.',
        'Keep your elbows pinned to your sides.',
        'Curl up until your forearms are vertical, then squeeze.',
        'Lower slowly. Do not swing your body.',
    ), (
        Frame('Down', 90, 270, 270, 272, 272, bell=True),
        Frame('Curl', 90, 270, 270, 272, 70, bell=True),
    ), ('curl',)),
    Entry('hammer-curl', 'hammer curl', 'Hammer curl', 'pull', 'dumbbells', 'Biceps, forearms', 12, (
        'Stand tall, dumbbells at your sides with your palms facing each other.',
        'Keep your elbows pinned to your sides.',
        'Curl up, thumbs leading, until your forearms are vertical.',
        'Lower slowly. Do not swing your body.',
    ), (
        Frame('Down', 90, 270, 270, 272, 272, bell=True),
        Frame('Curl', 90, 270, 270, 272, 70, bell=True),
    )),
    Entry('front-raise', 'front raise', 'Front raise', 'push', 'dumbbells', 'Front shoulders', 10, (
        'Stand tall, dumbbells in front of your thighs, a slight bend in your elbows.',
        'Raise both arms straight out in front of you to shoulder height.',
        'Lower slowly. Do not swing or lean back.',
    ), (
        Frame('Down', 90, 270, 270, 272, 272, bell=True),
        Frame('Raise', 90, 270, 270, 5, 0, bell=True),
    ), ('dumbbell front raise',)),
    Entry('sit-up', 'sit up', 'Sit-up', 'core', 'none', 'Abs', 15, (
        'Lie on your back, knees bent, feet flat, arms crossed over your chest.',
        'Curl your torso up using your abs until your chest is near your knees.',
        'Do not pull on your neck or throw your arms forward.',
        'Lower slowly.',
    ), (
        Frame('Down', 180, 55, 305, 10, 170, touch=('ankle', 'toe', 'hip', 'neck')),
        Frame('Up', 95, 55, 305, 285, 85, touch=('ankle', 'toe')),
    ), ('situp', 'crunch')),
    Entry('mountain-climber', 'mountain climber', 'Mountain climber', 'core', 'none', 'Abs, shoulders', 20, (
        'Start in a high plank, hands under your shoulders.',
        'Drive one knee toward your chest, then switch legs quickly.',
        'Keep your hips low and your shoulders over your hands.',
        'Count every knee drive.',
    ), (
        Frame('Drive', 18, 335, 190, 270, 270, foot=240, leg2=(198, 198, 240),
              touch=('wrist', 'toe2'), anchor='wrist'),
        Frame('Switch', 18, 198, 198, 270, 270, foot=240, leg2=(335, 190, 240),
              touch=('wrist', 'toe'), anchor='wrist'),
    )),
)

_EXTRA = {
    'goblet-squat': dict(family='squat', tails=('squat',), excludes=('hack', 'pistol', 'bulgarian', 'split')),
    'reverse-lunge': dict(family='squat', tails=('lunge',)),
    'romanian-deadlift': dict(family='hinge'),
    'glute-bridge': dict(family='hinge'),
    'push-up': dict(family='press'),
    'floor-press': dict(family='press'),
    'overhead-press': dict(family='press'),
    'tricep-extension': dict(family='press'),
    'front-raise': dict(family='press'),
    'bent-over-row': dict(tails=('row',), excludes=('upright',)),
    'bicep-curl': dict(family='curl', tails=('curl',), excludes=('leg', 'wrist', 'hamstring', 'nordic')),
    'hammer-curl': dict(family='curl'),
    'sit-up': dict(family='core'),
    'mountain-climber': dict(family='core'),
}
ENTRIES: tuple[Entry, ...] = tuple(replace(e, **_EXTRA.get(e.id, {})) for e in _ENTRIES)

BY_ID = {e.id: e for e in ENTRIES}
# Every normalized name and alias, computed once: matching runs per logged set.
_NAMES = {e.id: tuple((n, frozenset(n.split(' '))) for n in dict.fromkeys(normalize_exercise(x) for x in e.names))
          for e in ENTRIES}
_BY_NAME = {n: e for e in ENTRIES for n, _ in _NAMES[e.id]}


def find(name: str) -> Entry | None:
    """The entry a stored plan item names (its canonical name or an alias)."""
    return _BY_NAME.get(normalize_exercise(name))


def siblings(entry: Entry) -> list[Entry]:
    """The other exercises in its family."""
    return [e for e in ENTRIES if entry.family and e.family == entry.family and e.id != entry.id]


def _score(entry: Entry, have: str, words: frozenset[str], last: str) -> tuple[int, int] | None:
    best: tuple[int, int] | None = None
    for name, name_words in _NAMES[entry.id]:
        if name == have:
            return (3, len(name_words))
        if len(name_words) > 1 and name_words <= words:
            best = max(best or (0, 0), (2, len(name_words)))
    if best is None and last in entry.tails and not words & set(entry.excludes):
        best = (1, 0)
    return best


def best_entry(logged: str) -> Entry | None:
    """The one entry a set logged as `logged` counts toward, or None when it
    matches nothing or two entries equally well."""
    have = normalize_exercise(logged)
    if not have:
        return None
    parts = have.split(' ')
    words, last = frozenset(parts), parts[-1]
    scored = [(score, e) for e in ENTRIES if (score := _score(e, have, words, last)) is not None]
    if not scored:
        return None
    top = max(score for score, _ in scored)
    winners = [e for score, e in scored if score == top]
    return winners[0] if len(winners) == 1 else None


def matches(entry: Entry, logged: str) -> bool:
    """Whether a set logged under `logged` counts toward `entry`."""
    return best_entry(logged) is entry
