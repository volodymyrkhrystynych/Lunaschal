"""Shared fixtures-as-functions for the away-profile tests: a saved Home place
and trail points, written straight to the tables the phone's uploads fill."""
import itertools

HOME = (43.6532, -79.3832)          # radius 150 m (the column default)
FAR = (43.7001, -79.4163)           # several km from HOME
NOW = 1_800_000_000
_ids = itertools.count(1)


def save_home(db, lat=HOME[0], lon=HOME[1], radius=150, place_id='home1'):
    db.execute('INSERT INTO saved_places(id,name,latitude,longitude,radius_m,created_at,updated_at)'
               " VALUES (?,?,?,?,?,1,1)", (place_id, f'Home {place_id}', lat, lon, radius))
    db.execute("INSERT INTO place_roles(id,role,place_id,started_on,created_at,updated_at)"
               " VALUES (?,?,?,?,1,1)", (f'r-{place_id}', 'home', place_id, '2000-01-01'))
    db.commit()


def point(db, ts, where, kind='fine', accuracy=10.0, departed=None, place_id=None):
    db.execute('INSERT INTO location_points(id,fix_ts,day_key,latitude,longitude,accuracy_m,kind,'
               'departed_ts,place_id,received_at) VALUES (?,?,?,?,?,?,?,?,?,?)',
               (f'p{next(_ids)}', ts, '2027-01-15', where[0], where[1], accuracy, kind, departed,
                place_id, int(ts)))
    db.commit()
