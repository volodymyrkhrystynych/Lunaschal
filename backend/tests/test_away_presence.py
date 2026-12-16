"""Is the phone at Home? — the trail-only signal behind the away profile."""
from backend.away import presence
from backend.db.connection import get_db
from backend.tests.away_support import FAR, HOME, NOW, point, save_home

H = 3600


def read(now=NOW):
    return presence.read(get_db(), now)


def test_no_home_place_is_unknown_not_away():
    point(get_db(), NOW - 60, FAR)
    assert read().state == 'unknown'


def test_empty_trail_is_unknown():
    save_home(get_db())
    assert read().state == 'unknown'


def test_a_fresh_fix_inside_the_radius_is_home():
    save_home(get_db())
    point(get_db(), NOW - 120, HOME)
    assert read().state == 'home'


def test_a_fresh_fix_far_away_is_away():
    save_home(get_db())
    point(get_db(), NOW - 120, FAR)
    assert read().state == 'away'


def test_a_stale_fix_is_unknown_so_the_profile_holds():
    save_home(get_db())
    point(get_db(), NOW - 4 * H, FAR)
    assert read().state == 'unknown'


def test_a_long_open_stay_at_home_is_still_home():
    """Ten hours at home is one ten-hour-old row; the freshness window that
    rejects a stale fix must not reject it."""
    save_home(get_db())
    point(get_db(), NOW - 10 * H, HOME, kind='region', place_id='home1')
    assert read().state == 'home'


def test_an_open_stay_elsewhere_is_away_even_when_old():
    save_home(get_db())
    point(get_db(), NOW - 9 * H, FAR, kind='visit')
    assert read().state == 'away'


def test_an_open_stay_older_than_a_day_is_not_believed():
    save_home(get_db())
    point(get_db(), NOW - 30 * H, HOME, kind='region', place_id='home1')
    assert read().state == 'unknown'


def test_leaving_home_is_away_the_moment_the_departure_lands():
    save_home(get_db())
    point(get_db(), NOW - 5 * H, HOME, kind='region', place_id='home1', departed=NOW - 60)
    assert read().state == 'away'


def test_a_departure_long_ago_with_nothing_newer_is_unknown():
    save_home(get_db())
    point(get_db(), NOW - 9 * H, HOME, kind='region', place_id='home1', departed=NOW - 5 * H)
    assert read().state == 'unknown'


def test_coming_back_after_leaving_reads_the_newer_stay():
    save_home(get_db())
    point(get_db(), NOW - 6 * H, HOME, kind='region', place_id='home1', departed=NOW - 5 * H)
    point(get_db(), NOW - 600, HOME, kind='region', place_id='home1')
    assert read().state == 'home'


def test_a_coarse_garbage_fix_is_ignored_for_the_next_trustworthy_one():
    """A 4 km-accuracy fix 'inside Home' says nothing; the older good fix does."""
    save_home(get_db())
    point(get_db(), NOW - 600, FAR)
    point(get_db(), NOW - 60, HOME, kind='fine', accuracy=4000.0)
    assert read().state == 'away'


def test_a_geofence_stay_at_a_place_that_is_not_home_is_away():
    save_home(get_db())
    point(get_db(), NOW - 600, HOME, kind='region', place_id='some-other-place')
    assert read().state == 'away'


def test_home_that_moved_is_judged_by_the_role_in_force_that_day():
    """A new Home period takes over; the old place is just somewhere else now."""
    db = get_db()
    save_home(db)
    db.execute("UPDATE place_roles SET ended_on='2020-01-01' WHERE place_id='home1'")
    save_home(db, *FAR, place_id='home2')
    db.execute("UPDATE place_roles SET started_on='2020-01-01' WHERE place_id='home2'")
    db.commit()
    point(db, NOW - 60, FAR)
    assert read().state == 'home'


def test_a_vague_fix_does_not_empty_the_house():
    """Cell-based wakes produce kilometre-wide fixes while the phone lies still."""
    db = get_db()
    save_home(db)
    nearby = (HOME[0] + 0.0036, HOME[1])            # 400 m off, give or take 900
    point(db, NOW - 600, nearby, kind='coarse', accuracy=900)
    assert read().state == 'unknown'
    point(db, NOW - 3 * H, HOME, kind='region', place_id='home1')
    assert read().state == 'home'


def test_a_visit_ending_inside_the_home_geofence_is_not_leaving():
    db = get_db()
    save_home(db)
    point(db, NOW - 3 * H, HOME, kind='region', place_id='home1')
    point(db, NOW - 3 * H + 300, HOME, kind='visit', departed=NOW - 600)
    assert read().state == 'home'


def test_a_precise_fix_elsewhere_beats_a_geofence_exit_that_never_came():
    db = get_db()
    save_home(db)
    point(db, NOW - 3 * H, HOME, kind='region', place_id='home1')
    point(db, NOW - 600, FAR)
    assert read().state == 'away'


def test_the_home_geofence_is_found_behind_a_long_run_of_fixes():
    db = get_db()
    save_home(db)
    point(db, NOW - 3 * H, HOME, kind='region', place_id='home1')
    for i in range(30):
        point(db, NOW - 900 + i, HOME)
    assert read().state == 'home'
