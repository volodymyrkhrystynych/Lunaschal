"""HTTP for the job-application module.

Thin on purpose: every judgement call lives in `backend/jobs/`, and these
handlers move rows and shape JSON. The two places that are not thin are
`submit` (which starts three clocks — retention, linkage rescan, closed_at) and
the resume download (which recomputes the path from ids rather than trusting
the one stored in the row).
"""
import json
import base64
import binascii
import time

from flask import Blueprint, jsonify, request, send_file
from ulid import ULID

from backend.ai import job_match
from backend.db.connection import build_update, get_db, row_to_dict
from backend.jobs import (
    analytics, archive, build, career_watch, company_research, cover_letter, distance, ingest, interview, linker, outcomes, posting_text, profile as profile_mod, queue as queue_mod, render, report, resume_review,
    resolve, resume_import, retention, sources, storage, sync, tailor,
    triager, upskill, urlmatch, workday_watch, status as application_status,
    scheduler as jobs_scheduler,
)

bp = Blueprint('jobs', __name__, url_prefix='/api/jobs')

APPLICATION_STATUSES = (
    'draft', 'ready', 'submitted', 'acknowledged', 'interview',
    'offer', 'rejected', 'withdrawn', 'ghosted',
)

# Statuses that mean the application has gone out. Reaching one stamps
# applied_at, which is what retention and linkage both measure from.
_SUBMITTED_STATUSES = frozenset(APPLICATION_STATUSES) - {'draft', 'ready'}


def _now() -> int:
    return int(time.time())


def _mark_profile_edited(db, now: int) -> None:
    """Record that the resume half of the profile changed.

    Every content write goes through here — contact block, the five child
    tables, import (a reorder alone does not) — because `job_profile.edited_at` is what the phone's
    monthly reminder counts from, and a write that skipped it would leave the
    reminder nagging about a profile that was just updated. The caller commits.
    """
    db.execute('UPDATE job_profile SET edited_at=? WHERE id=1', (now,))


def _body() -> dict:
    return request.get_json(silent=True) or {}


def _json_or_none(value):
    return json.dumps(value) if value else None


def _coerce_float(value):
    """A number for a nullable REAL column, or None to clear it.

    Blank, null and unparseable all clear rather than raise: the client sends
    whatever is in a text field, and a typo there should not 500 a profile save.
    """
    if value in (None, ''):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------
# Profile
# --------------------------------------------------------------------------

@bp.get('/distance-anchor')
def distance_anchor():
    """What the commute numbers are measured from, so the card can name it."""
    (latitude, longitude), label = distance.anchor()
    return jsonify({'label': label, 'latitude': latitude, 'longitude': longitude})


@bp.get('/profile')
def get_profile():
    return jsonify(profile_mod.load_profile(get_db()))


@bp.patch('/profile')
def update_profile():
    body = _body()
    field_map = {
        'fullName': 'full_name', 'email': 'email', 'phone': 'phone',
        'location': 'location', 'headline': 'headline', 'summary': 'summary',
        'streetAddress': 'street_address', 'city': 'city', 'region': 'region',
        'postalCode': 'postal_code', 'country': 'country',
        'workAuthorization': 'work_authorization',
        'salaryExpectation': 'salary_expectation',
        'noticePeriod': 'notice_period',
        'availabilityDate': 'availability_date',
        'relocationWillingness': 'relocation_willingness',
        'securityClearance': 'security_clearance',
        'eeoAnswers': 'eeo_answers',
        'avoidClearanceRoles': 'avoid_clearance_roles',
        'softSalaryFloor': 'soft_salary_floor',
        'softPreferences': 'soft_preferences',
    }
    updates = {'updated_at': _now()}
    for camel, snake in field_map.items():
        if camel in body:
            updates[snake] = body[camel] or ''
    if 'links' in body:
        updates['links'] = _json_or_none(body['links'])
    if 'companyBlacklist' in body:
        updates['company_blacklist'] = _json_or_none(body['companyBlacklist'])
    # Kept out of `field_map` deliberately: that loop writes `body[camel] or ''`,
    # which would store the empty string for a posted 0 or null and make "no
    # radius" indistinguishable from "0 km" on a REAL column. Here an empty
    # value clears the column to NULL and a number is stored as a number.
    if 'maxDistanceKm' in body:
        updates['max_distance_km'] = _coerce_float(body['maxDistanceKm'])
    if 'maxPostingAgeDays' in body:
        age = _coerce_float(body['maxPostingAgeDays'])
        updates['max_posting_age_days'] = None if age is None else int(age)
    db = get_db()
    build_update(db, 'job_profile', updates, 'id=1')
    preference_keys = {
        'avoidClearanceRoles',
        'softSalaryFloor', 'softPreferences', 'companyBlacklist',
        'maxDistanceKm', 'maxPostingAgeDays',
    }
    # A feed-preference edit is not a resume edit: tightening the commute
    # radius says nothing about whether the experience listed is current.
    if (set(field_map) - preference_keys | {'links'}).intersection(body):
        _mark_profile_edited(db, updates['updated_at'])
    if preference_keys.intersection(body):
        # A hard gate or annotation changed, so cached verdicts no longer
        # describe the current profile. Applications and dismissed rows have
        # already left triage and are deliberately untouched.
        db.execute(
            "UPDATE jobs SET triage_state='pending', triage_reason='',"
            " triage_fit='', triage_summary='', triage_flags=NULL,"
            " triage_error=NULL WHERE dismissed=0 AND NOT EXISTS"
            " (SELECT 1 FROM applications a WHERE a.job_id=jobs.id)"
        )
    db.commit()
    return jsonify(profile_mod.load_profile(db))


@bp.post('/profile/import')
def import_profile():
    """Read an existing resume into a structured preview. Writes nothing.

    Preview-then-commit for the same reason the company resolver works that
    way: this feeds `profile_bullets`, the one table the anti-fabrication
    guarantee treats as fact, so it has to be inspectable before it is
    believed.
    """
    upload = request.files.get('file')
    try:
        if upload is not None:
            data = upload.read()
            if not data:
                return jsonify({'error': 'That file is empty.'}), 400
            lines = resume_import.extract_lines(
                data=data, filename=upload.filename or ''
            )
        else:
            text = (_body().get('text') or '').strip()
            if not text:
                return jsonify({'error': 'Paste your resume text, or pick a .docx.'}), 400
            lines = resume_import.extract_lines(text=text)
    except ValueError as e:
        return jsonify({'error': str(e)}), 400

    if not lines:
        return jsonify({'error': 'Nothing readable in that document.'}), 400

    # Runs on the request thread, so backend/ai/service.py sees it as P1 and
    # background work stands aside for it.
    preview = resume_import.import_resume(lines)

    if preview is None:
        return jsonify({
            'error': 'The local model is unavailable, so the resume was not read.'
        }), 503
    return jsonify(preview)


@bp.post('/profile/import/commit')
def commit_profile_import():
    """Write a reviewed import into the profile. Appends; never replaces.

    Makes no model call — it stores exactly what the user approved, so what
    was on screen is what lands.
    """
    body = _body()
    db = get_db()
    now = _now()
    created = {'roles': 0, 'bullets': 0, 'skills': 0, 'education': 0}
    contact_changed = False

    contact = body.get('contact') or {}
    if isinstance(contact, dict) and any(contact.values()):
        # Only fills blanks: an import must not overwrite a phone number the
        # user has already corrected by hand.
        current = db.execute('SELECT * FROM job_profile WHERE id=1').fetchone()
        updates = {'updated_at': now}
        for camel, snake in (('fullName', 'full_name'), ('email', 'email'),
                             ('phone', 'phone'), ('location', 'location'),
                             ('headline', 'headline')):
            value = (contact.get(camel) or '').strip()
            if value and not (current[snake] if current else ''):
                updates[snake] = value
        if len(updates) > 1:
            build_update(db, 'job_profile', updates, 'id=1')
            contact_changed = True

    role_ord = db.execute(
        'SELECT COALESCE(MAX(ord), -1) AS m FROM profile_roles'
    ).fetchone()['m']
    for role in (body.get('roles') or []):
        if not isinstance(role, dict):
            continue
        company = (role.get('company') or '').strip()
        title = (role.get('title') or '').strip()
        if not company and not title:
            continue
        role_ord += 1
        role_id = str(ULID())
        db.execute(
            'INSERT INTO profile_roles (id, company, title, location, start_label,'
            ' end_label, ord, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (role_id, company, title, (role.get('location') or '').strip(),
             (role.get('startLabel') or '').strip(),
             (role.get('endLabel') or '').strip(), role_ord, now, now),
        )
        created['roles'] += 1

        for bullet_ord, bullet in enumerate(role.get('bullets') or []):
            text = (bullet.get('text') if isinstance(bullet, dict) else bullet) or ''
            text = text.strip()
            if not text:
                continue
            db.execute(
                'INSERT INTO profile_bullets (id, role_id, text, ord, created_at,'
                ' updated_at) VALUES (?, ?, ?, ?, ?, ?)',
                (str(ULID()), role_id, text, bullet_ord, now, now),
            )
            created['bullets'] += 1

    skill_ord = db.execute(
        'SELECT COALESCE(MAX(ord), -1) AS m FROM profile_skills'
    ).fetchone()['m']
    existing_skills = {
        r['name'].casefold()
        for r in db.execute('SELECT name FROM profile_skills').fetchall()
    }
    for raw in (body.get('skills') or []):
        name = (raw.get('name') if isinstance(raw, dict) else raw) or ''
        name = name.strip()
        if not name or name.casefold() in existing_skills:
            continue
        existing_skills.add(name.casefold())
        skill_ord += 1
        db.execute(
            'INSERT INTO profile_skills (id, name, category, ord, created_at,'
            " updated_at) VALUES (?, ?, '', ?, ?, ?)",
            (str(ULID()), name, skill_ord, now, now),
        )
        created['skills'] += 1

    edu_ord = db.execute(
        'SELECT COALESCE(MAX(ord), -1) AS m FROM profile_education'
    ).fetchone()['m']
    for entry in (body.get('education') or []):
        if not isinstance(entry, dict):
            continue
        institution = (entry.get('institution') or '').strip()
        credential = (entry.get('credential') or '').strip()
        if not institution and not credential:
            continue
        edu_ord += 1
        db.execute(
            'INSERT INTO profile_education (id, institution, credential, field,'
            ' start_label, end_label, ord, created_at, updated_at)'
            ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
            (str(ULID()), institution, credential, (entry.get('field') or '').strip(),
             (entry.get('startLabel') or '').strip(),
             (entry.get('endLabel') or '').strip(), edu_ord, now, now),
        )
        created['education'] += 1

    if contact_changed or any(created.values()):
        _mark_profile_edited(db, now)
    db.commit()
    return jsonify({'created': created, 'profile': profile_mod.load_profile(db)}), 201


# Each child table is CRUD over the same tiny shape, so one factory produces
# all four rather than four near-identical handler triples.
_CHILD_TABLES = {
    'roles': ('profile_roles', {
        'company': 'company', 'title': 'title', 'location': 'location',
        'startLabel': 'start_label', 'endLabel': 'end_label', 'ord': 'ord',
    }),
    'bullets': ('profile_bullets', {
        'roleId': 'role_id', 'text': 'text', 'ord': 'ord',
    }),
    'skills': ('profile_skills', {
        'name': 'name', 'category': 'category', 'years': 'years', 'ord': 'ord',
    }),
    'education': ('profile_education', {
        'institution': 'institution', 'credential': 'credential', 'field': 'field',
        'startLabel': 'start_label', 'endLabel': 'end_label', 'notes': 'notes',
        'ord': 'ord',
    }),
    'answers': ('profile_answers', {
        'slug': 'slug', 'question': 'question', 'answer': 'answer', 'ord': 'ord',
    }),
}


@bp.post('/profile/<kind>')
def create_profile_child(kind):
    entry = _CHILD_TABLES.get(kind)
    if entry is None:
        return jsonify({'error': 'Unknown profile section'}), 404
    table, field_map = entry
    body = _body()

    if kind == 'bullets' and not body.get('roleId'):
        return jsonify({'error': 'roleId required'}), 400

    now = _now()
    columns = {'id': str(ULID()), 'created_at': now, 'updated_at': now}
    for camel, snake in field_map.items():
        if camel in body:
            columns[snake] = body[camel]
    if 'tags' in body:
        columns['tags'] = _json_or_none(body['tags'])

    placeholders = ', '.join('?' for _ in columns)
    db = get_db()
    try:
        db.execute(
            f'INSERT INTO {table} ({", ".join(columns)}) VALUES ({placeholders})',
            tuple(columns.values()),
        )
        _mark_profile_edited(db, now)
        db.commit()
    except Exception as e:
        return jsonify({'error': str(e)}), 400
    return jsonify({'id': columns['id']}), 201


@bp.patch('/profile/<kind>/<item_id>')
def update_profile_child(kind, item_id):
    entry = _CHILD_TABLES.get(kind)
    if entry is None:
        return jsonify({'error': 'Unknown profile section'}), 404
    table, field_map = entry
    body = _body()

    updates = {'updated_at': _now()}
    for camel, snake in field_map.items():
        if camel in body:
            updates[snake] = body[camel]
    if 'tags' in body:
        updates['tags'] = _json_or_none(body['tags'])

    db = get_db()
    cursor = build_update(db, table, updates, 'id=?', (item_id,))
    if cursor.rowcount == 0:
        # The UPDATE opened a transaction even though it matched nothing.
        # Commit, as this route always did, rather than leave it open: not a
        # rollback, because the connection's transaction is shared between
        # threads and a rollback could discard another thread's writes.
        db.commit()
        return jsonify({'error': 'Not found'}), 404
    # Dragging rows into a new order changes no content, so it must not tell
    # the monthly reminder the profile is up to date.
    if set(body) - {'ord'}:
        _mark_profile_edited(db, updates['updated_at'])
    db.commit()
    return jsonify({'success': True})


@bp.delete('/profile/<kind>/<item_id>')
def delete_profile_child(kind, item_id):
    entry = _CHILD_TABLES.get(kind)
    if entry is None:
        return jsonify({'error': 'Unknown profile section'}), 404
    table, _ = entry
    db = get_db()
    cursor = db.execute(f'DELETE FROM {table} WHERE id=?', (item_id,))
    if cursor.rowcount == 0:
        db.commit()  # close the no-op transaction; see update_profile_child
        return jsonify({'error': 'Not found'}), 404
    _mark_profile_edited(db, _now())
    db.commit()
    return jsonify({'success': True})


# --------------------------------------------------------------------------
# Jobs
# --------------------------------------------------------------------------

@bp.get('')
def list_jobs():
    db = get_db()
    include_dismissed = request.args.get('dismissed') == '1'
    where = '' if include_dismissed else ' WHERE j.dismissed = 0'
    rows = db.execute(
        f"""
        SELECT j.*, a.id AS application_id, a.status AS application_status
        FROM jobs j
        LEFT JOIN applications a ON a.job_id = j.id
        {where}
        ORDER BY j.match_score IS NULL, j.match_score DESC, j.created_at DESC
        """
    ).fetchall()
    return jsonify([row_to_dict(r) for r in rows])


@bp.post('')
def create_job():
    """Create a job from a URL, from pasted text, or from typed fields.

    A URL is fetched here rather than in a thread: the user is waiting on the
    result to fill the form, and a spinner they can see beats a job they have
    to poll for.
    """
    body = _body()
    url = (body.get('url') or '').strip()
    text = (body.get('text') or '').strip()

    fields = {
        'title': body.get('title') or '',
        'company': body.get('company') or '',
        'location': body.get('location') or '',
        'remote': bool(body.get('remote')),
        'salaryMin': body.get('salaryMin'),
        'salaryMax': body.get('salaryMax'),
        'salaryCurrency': body.get('salaryCurrency') or '',
        'description': body.get('description') or '',
        'url': url,
    }

    if url and not fields['description']:
        try:
            fields = ingest.ingest_url(url)
        except ingest.UnsafeUrl as e:
            return jsonify({'error': f'That URL is not reachable from here: {e}'}), 400
        except ingest.FetchFailed as e:
            return jsonify({'error': str(e)}), 502
    elif text and not fields['description']:
        extracted = ingest.extract_job(text, url=url)
        fields = extracted if extracted else {**fields, 'description': text}

    if not fields.get('title') and not fields.get('company'):
        return jsonify({'error': 'Need at least a title or a company.'}), 400

    now = _now()
    job_id = str(ULID())
    # Same deterministic read the sync path does, so a posting typed in by hand
    # carries a distance from the moment it lands rather than waiting on the
    # next rescore.
    reading = distance.reading_for(fields)
    db = get_db()
    db.execute(
        """
        INSERT INTO jobs (id, source, source_id, url, company, title, location,
                          remote, salary_min, salary_max, salary_currency,
                          description, distance_km, distance_precision,
                          fetched_at, created_at, updated_at)
        VALUES (?, 'manual', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (job_id, job_id, fields.get('url') or '', fields.get('company') or '',
         fields.get('title') or '', fields.get('location') or '',
         1 if fields.get('remote') else 0, fields.get('salaryMin'),
         fields.get('salaryMax'), fields.get('salaryCurrency') or '',
         fields.get('description') or '',
         reading.km if reading else None, reading.precision if reading else '',
         now if url else None, now, now),
    )
    db.commit()
    return jsonify(row_to_dict(
        db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
    )), 201


@bp.get('/<job_id>')
def get_job(job_id):
    row = get_db().execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
    if row is None:
        return jsonify({'error': 'Not found'}), 404
    item = row_to_dict(row)
    # The phone's swipe card shows this rather than `description`, whose
    # formatting `strip_html` threw away; see backend/jobs/posting_text.py.
    item['descriptionMarkdown'] = posting_text.posting_markdown(row['raw'], row['description'])
    return jsonify(item)


@bp.patch('/<job_id>')
def update_job(job_id):
    body = _body()
    field_map = {
        'title': 'title', 'company': 'company', 'location': 'location',
        'url': 'url', 'description': 'description', 'salaryMin': 'salary_min',
        'salaryMax': 'salary_max', 'salaryCurrency': 'salary_currency',
    }
    updates = {'updated_at': _now()}
    for camel, snake in field_map.items():
        if camel in body:
            updates[snake] = body[camel]
    if 'remote' in body:
        updates['remote'] = 1 if body['remote'] else 0

    db = get_db()
    cursor = build_update(db, 'jobs', updates, 'id=?', (job_id,))
    db.commit()
    if cursor.rowcount == 0:
        return jsonify({'error': 'Not found'}), 404
    # Through the one writer that keeps `archived_at` in step with the flag.
    if 'dismissed' in body:
        archive.set_dismissed(db, job_id, bool(body['dismissed']))
    return jsonify({'success': True})


@bp.delete('/<job_id>')
def delete_job(job_id):
    db = get_db()
    # Applications cascade, so their rendered files would otherwise be orphaned
    # on disk with no row left to find them by.
    for row in db.execute('SELECT id FROM applications WHERE job_id=?', (job_id,)).fetchall():
        storage.delete_application_dir(row['id'])
    cursor = db.execute('DELETE FROM jobs WHERE id=?', (job_id,))
    db.commit()
    if cursor.rowcount == 0:
        return jsonify({'error': 'Not found'}), 404
    return jsonify({'success': True})


# --------------------------------------------------------------------------
# Applications
# --------------------------------------------------------------------------

def _application_row(db, application_id):
    return db.execute(
        """
        SELECT a.*, j.company, j.title, j.url AS job_url, j.location, j.description
        FROM applications a JOIN jobs j ON j.id = a.job_id
        WHERE a.id=?
        """,
        (application_id,),
    ).fetchone()


@bp.get('/applications')
def list_applications():
    db = get_db()
    status = request.args.get('status')
    # `archived` is the Archive tab's own predicate, so the pipeline hides
    # exactly what the Archive shows; `ready_at` is what the card's date and
    # the week-long expiry are both measured from.
    sql = f"""
        SELECT a.*, j.company, j.title, j.url AS job_url, j.location,
               {archive.READY_AT_SQL} AS ready_at,
               {archive.ARCHIVED_SQL} AS archived
        FROM applications a JOIN jobs j ON j.id = a.job_id
    """
    params: tuple = ()
    if status in APPLICATION_STATUSES:
        sql += ' WHERE a.status=?'
        params = (status,)
    sql += ' ORDER BY a.applied_at IS NULL DESC, a.applied_at DESC, a.created_at DESC'
    rows = [row_to_dict(r) for r in db.execute(sql, params).fetchall()]
    for row in rows:
        row['archived'] = bool(row['archived'])
    return jsonify(rows)


@bp.post('/applications')
def create_application():
    body = _body()
    job_id = body.get('jobId')
    db = get_db()
    if not job_id or db.execute('SELECT 1 FROM jobs WHERE id=?', (job_id,)).fetchone() is None:
        return jsonify({'error': 'Unknown job'}), 400

    existing = db.execute(
        'SELECT id FROM applications WHERE job_id=?', (job_id,)
    ).fetchone()
    if existing:
        return jsonify({'id': existing['id'], 'existing': True}), 200

    now = _now()
    application_id = str(ULID())
    db.execute(
        'INSERT INTO applications (id, job_id, status, steer, applied_email,'
        ' created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (application_id, job_id, 'draft', body.get('steer') or '',
         body.get('appliedEmail') or '', now, now),
    )
    application_status.seed(db, application_id, at=now)
    db.commit()
    return jsonify({'id': application_id}), 201


@bp.get('/applications/for-url')
def application_for_url():
    """Which application, if any, is the posting at `url`?

    The extension calls this when a tab opens so the user does not have to
    pick an application by hand. It answers with `null` rather than a guess
    when nothing matches or several do — the popup is the manual override, and
    a wrong auto-match would file answers against the wrong employer.
    """
    target = request.args.get('url') or ''
    db = get_db()
    rows = db.execute(
        'SELECT a.id, a.status, j.url, j.title, j.company FROM applications a'
        ' JOIN jobs j ON j.id = a.job_id'
    ).fetchall()

    match = urlmatch.best_match(target, [dict(r) for r in rows])
    if match is None:
        return jsonify({'application': None})
    return jsonify({'application': {
        'id': match['id'], 'status': match['status'],
        'title': match['title'], 'company': match['company'],
    }})


@bp.get('/applications/<application_id>')
def get_application(application_id):
    db = get_db()
    row = _application_row(db, application_id)
    if row is None:
        return jsonify({'error': 'Not found'}), 404

    result = row_to_dict(row)
    result['resumes'] = []
    for resume_row in db.execute(
        'SELECT id, label, content, html, keywords, review, pdf_path, docx_path,'
        ' purged_at, created_at FROM resume_versions WHERE application_id=?'
        ' ORDER BY created_at DESC', (application_id,),
    ).fetchall():
        item = row_to_dict(resume_row)
        for field in ('content', 'review'):
            try:
                item[field] = json.loads(resume_row[field] or '{}')
            except ValueError:
                item[field] = {}
        result['resumes'].append(item)
    result['emails'] = [
        row_to_dict(r) for r in db.execute(
            """
            SELECT e.id, e.subject, e.sender, e.sender_email, e.received_at,
                   e.job_status, l.link_kind, l.confidence
            FROM job_email_links l JOIN emails e ON e.id = l.email_id
            WHERE l.application_id=? ORDER BY e.received_at DESC
            """,
            (application_id,),
        ).fetchall()
    ]
    result['recordedAnswers'] = _recorded_answers(db, application_id)
    result['fillRuns'] = []
    for run_row in db.execute(
        'SELECT id, page_url, page_title, fields, screenshot_path, created_at'
        ' FROM application_fill_runs WHERE application_id=? ORDER BY created_at DESC',
        (application_id,),
    ).fetchall():
        run = row_to_dict(run_row)
        try:
            run['fields'] = json.loads(run_row['fields'] or '[]')
        except ValueError:
            run['fields'] = []
        run['screenshotUrl'] = (
            f'/api/jobs/applications/{application_id}/fill-runs/{run_row["id"]}/screenshot'
            if run_row['screenshot_path'] else None
        )
        result['fillRuns'].append(run)
    result['statusEvents'] = [row_to_dict(r) for r in db.execute(
        'SELECT status, source, source_id, occurred_at'
        ' FROM application_status_events WHERE application_id=?'
        ' ORDER BY occurred_at, id', (application_id,),
    ).fetchall()]
    return jsonify(result)


@bp.patch('/applications/<application_id>')
def update_application(application_id):
    body = _body()
    db = get_db()
    row = db.execute(
        'SELECT status, applied_at FROM applications WHERE id=?', (application_id,)
    ).fetchone()
    if row is None:
        return jsonify({'error': 'Not found'}), 404

    now = _now()
    updates = {'updated_at': now}
    for camel, snake in (('steer', 'steer'), ('coverLetter', 'cover_letter'),
                         ('notes', 'notes'), ('appliedEmail', 'applied_email')):
        if camel in body:
            updates[snake] = body[camel] or ''
    if 'coverLetterRequired' in body:
        updates['cover_letter_required'] = 1 if body['coverLetterRequired'] else 0

    new_status = body.get('status')
    if new_status is not None:
        if new_status not in APPLICATION_STATUSES:
            return jsonify({'error': 'Unknown status'}), 400
        # Reaching a submitted state stamps applied_at if nothing else has —
        # it is the origin for retention and for every linkage window.
        if new_status in _SUBMITTED_STATUSES and not row['applied_at']:
            updates['applied_at'] = now

    build_update(db, 'applications', updates, 'id=?', (application_id,))
    if new_status is not None:
        application_status.record(db, application_id, new_status,
                                  source='manual', at=now)
    db.commit()

    if new_status is not None:
        retention.stamp_closed(db, application_id, new_status, now=now)
        if 'applied_at' in updates:
            linker.rescan_since(db, now)

    return jsonify({'success': True})


@bp.post('/applications/<application_id>/submit')
def submit_application(application_id):
    """Mark an application sent. Starts the retention clock and re-opens the
    linkage question for recent mail."""
    body = _body()
    db = get_db()
    row = db.execute(
        'SELECT applied_at FROM applications WHERE id=?', (application_id,)
    ).fetchone()
    if row is None:
        return jsonify({'error': 'Not found'}), 404

    now = _now()
    updates = {
        'applied_at': row['applied_at'] or now,
        'updated_at': now,
    }
    if body.get('appliedEmail'):
        updates['applied_email'] = body['appliedEmail']
    build_update(db, 'applications', updates, 'id=?', (application_id,))
    application_status.record(db, application_id, 'submitted',
                              source='submission', at=now)
    db.commit()

    retention.stamp_closed(db, application_id, 'submitted', now=now)
    linker.rescan_since(db, now)
    # Immediate rather than waiting for the next tick: the confirmation email
    # has usually already arrived by the time the user marks this.
    swept = linker.run_linkage_sweep(now=now)

    return jsonify({'success': True, 'linkage': swept})


@bp.get('/pause')
def get_pause_state():
    """Whether the jobs scheduler is paused, and what that is holding back.

    The counts come back with the flag so the button can say what pressing it
    costs — "Pause 140 sources" is a decision, "Pause" is a guess.
    """
    db = get_db()
    return jsonify(_pause_payload(db))


@bp.post('/pause')
def set_pause_state():
    """Pause or resume. One flag; no per-source row is touched either way."""
    body = _body()
    if 'paused' not in body:
        return jsonify({'error': 'paused must be true or false.'}), 400
    db = get_db()
    db.execute('UPDATE settings SET jobs_paused=?', (1 if body['paused'] else 0,))
    db.commit()
    return jsonify(_pause_payload(db))


def _pause_payload(db) -> dict:
    def count(table):
        return db.execute(
            f'SELECT COUNT(*) c FROM {table} WHERE enabled=1'
        ).fetchone()['c']

    backlog = db.execute(
        "SELECT COUNT(*) c FROM jobs j WHERE j.triage_state='pending'"
        " AND j.dismissed=0 AND j.description<>'' AND j.archived_at IS NULL"
        ' AND NOT EXISTS (SELECT 1 FROM applications a WHERE a.job_id=j.id)'
    ).fetchone()['c']

    return {
        'paused': jobs_scheduler.is_paused(db),
        'sources': (count('job_searches') + count('workday_boards')
                    + count('career_page_watches')),
        'pendingTriage': backlog,
    }


@bp.get('/outcomes/stale')
def stale_applications():
    try:
        days = int(request.args.get('days', outcomes.DEFAULT_STALE_DAYS))
    except ValueError:
        return jsonify({'error': 'days must be a number'}), 400
    return jsonify(outcomes.stale_applications(get_db(), days=days))


@bp.post('/applications/<application_id>/draft-note')
def draft_application_note(application_id):
    body = _body()
    kind = body.get('kind') or 'follow_up'
    if kind not in ('follow_up', 'thank_you'):
        return jsonify({'error': 'Unknown note kind'}), 400
    if _application_row(get_db(), application_id) is None:
        return jsonify({'error': 'Not found'}), 404
    draft = outcomes.draft_note(
        get_db(), application_id, kind=kind, context=body.get('context') or ''
    )
    if draft is None:
        return jsonify({'error': 'Local AI is unavailable or produced no draft.'}), 503
    return jsonify(draft)


@bp.post('/applications/<application_id>/cover-letter')
def generate_cover_letter(application_id):
    row = get_db().execute(
        'SELECT cover_letter_required FROM applications WHERE id=?',
        (application_id,),
    ).fetchone()
    if row is None:
        return jsonify({'error': 'Not found'}), 404
    if not row['cover_letter_required']:
        return jsonify({'error': 'This application is not marked as requiring a cover letter.'}), 409
    letter = cover_letter.generate(
        get_db(), application_id, steer=(_body().get('steer') or '').strip()
    )
    if letter is None:
        return jsonify({'error': 'Local AI is unavailable or produced no letter.'}), 503
    return jsonify({'coverLetter': letter})


@bp.get('/applications/<application_id>/interview-prep')
def get_interview_prep(application_id):
    if _application_row(get_db(), application_id) is None:
        return jsonify({'error': 'Not found'}), 404
    return jsonify({'pack': interview.latest(get_db(), application_id)})


@bp.post('/applications/<application_id>/interview-prep')
def create_interview_prep(application_id):
    if _application_row(get_db(), application_id) is None:
        return jsonify({'error': 'Not found'}), 404
    pack = interview.generate(
        get_db(), application_id, notes=(_body().get('notes') or '').strip()
    )
    if pack is None:
        return jsonify({'error': 'Local AI is unavailable or produced no prep pack.'}), 503
    return jsonify(pack), 201


@bp.get('/applications/<application_id>/research')
def get_application_research(application_id):
    if _application_row(get_db(), application_id) is None:
        return jsonify({'error': 'Not found'}), 404
    return jsonify({'research': company_research.latest(get_db(), application_id)})


@bp.post('/applications/<application_id>/research')
def research_application(application_id):
    if _application_row(get_db(), application_id) is None:
        return jsonify({'error': 'Not found'}), 404
    result = company_research.research(
        get_db(), application_id, interviewer=(_body().get('interviewer') or '')
    )
    if result is None:
        return jsonify({'error': 'Local AI or configured web search is unavailable, or no verified pages were found.'}), 503
    return jsonify(result), 201


@bp.delete('/applications/<application_id>')
def delete_application(application_id):
    db = get_db()
    cursor = db.execute('DELETE FROM applications WHERE id=?', (application_id,))
    db.commit()
    if cursor.rowcount == 0:
        return jsonify({'error': 'Not found'}), 404
    storage.delete_application_dir(application_id)
    return jsonify({'success': True})


# --------------------------------------------------------------------------
# Tailoring and rendering
# --------------------------------------------------------------------------

@bp.post('/applications/<application_id>/tailor')
def tailor_application(application_id):
    """Tailor a resume for this application and render it.

    Synchronous. One `chat_json` call against a local model is seconds, and the
    user is looking at the result — a background job would need a progress
    registry, a poll endpoint and a stale-state sweep to buy nothing. The
    queued path in `backend/jobs/queue.py` is the one that needs all three, and
    it shares this body through `build_resume_version`.
    """
    db = get_db()
    if _application_row(db, application_id) is None:
        return jsonify({'error': 'Not found'}), 404

    try:
        version = build.build_resume_version(db, application_id, _body().get('steer'))
    except build.ProfileEmpty as e:
        return jsonify({'error': str(e)}), 400
    except build.TailoringUnavailable as e:
        return jsonify({'error': str(e)}), 503

    return jsonify({
        **version,
        'renderers': {
            'pdf': render.is_pdf_available(),
            'docx': render.is_docx_available(),
        },
    }), 201


@bp.get('/resumes/<version_id>')
def get_resume(version_id):
    row = get_db().execute(
        'SELECT * FROM resume_versions WHERE id=?', (version_id,)
    ).fetchone()
    if row is None:
        return jsonify({'error': 'Not found'}), 404
    result = row_to_dict(row)
    try:
        result['content'] = json.loads(row['content'] or '{}')
    except ValueError:
        result['content'] = {}
    try:
        result['review'] = json.loads(row['review'] or '{}')
    except ValueError:
        result['review'] = {}
    return jsonify(result)


@bp.patch('/resumes/<version_id>')
def edit_resume(version_id):
    """Apply the user's corrections and re-render, in place.

    In place rather than a new version per save: a version per keystroke buries
    the one that matters. What protects the record instead is the 409 below —
    once the application has been sent, `resume_versions` is evidence of what
    the employer received and stops being editable.

    No model call, so no lane slot: this renders exactly what it is
    given, which is the whole point of an edit route existing beside `tailor`.
    """
    db = get_db()
    row = db.execute(
        'SELECT rv.*, a.applied_at FROM resume_versions rv'
        ' JOIN applications a ON a.id = rv.application_id WHERE rv.id=?',
        (version_id,),
    ).fetchone()
    if row is None:
        return jsonify({'error': 'Not found'}), 404
    if row['purged_at']:
        return jsonify({'error': 'This resume was deleted under the retention policy.'}), 410
    if row['applied_at']:
        return jsonify({
            'error': 'This application has been sent, so its resume is now a record '
                     'of what the employer received. Tailor a new version instead.',
        }), 409

    try:
        stored = json.loads(row['content'] or '{}')
    except ValueError:
        stored = {}

    content = tailor.apply_edits(stored, _body())

    application_id = row['application_id']
    job = db.execute(
        'SELECT j.title, j.company, j.location, j.description FROM applications a'
        ' JOIN jobs j ON j.id = a.job_id WHERE a.id=?',
        (application_id,),
    ).fetchone()
    loaded = profile_mod.load_profile(db)
    html = render.render_html(loaded, content, dict(job) if job else None)

    # Same paths as the original render, so the download URLs keep working and
    # a stale PDF can never outlive the HTML it was made from.
    pdf_path = storage.resume_path(application_id, version_id, 'pdf')
    docx_path = storage.resume_path(application_id, version_id, 'docx')
    wrote_pdf = bool(pdf_path) and render.render_pdf(html, pdf_path)
    wrote_docx = bool(docx_path) and render.render_docx(loaded, content, docx_path)
    review = resume_review.review(loaded, content,
                                  pdf_path=pdf_path if wrote_pdf else None)

    db.execute(
        'UPDATE resume_versions SET content=?, html=?, review=?, pdf_path=?, docx_path=? WHERE id=?',
        (json.dumps(content), html, json.dumps(review),
         str(pdf_path) if wrote_pdf else None,
         str(docx_path) if wrote_docx else None, version_id),
    )
    db.commit()

    return jsonify({
        'id': version_id,
        'content': content,
        'html': html,
        'pdfAvailable': wrote_pdf,
        'docxAvailable': wrote_docx,
        'review': review,
    })


@bp.get('/resumes/<version_id>/download.<ext>')
def download_resume(version_id, ext):
    """Serve a rendered resume.

    The path is recomputed from the two ids rather than read from the row, so a
    tampered `pdf_path` cannot walk out of the jobs root — the same reason the
    fanfic image route rebuilds its path instead of trusting the database.
    """
    if ext not in ('pdf', 'docx'):
        return jsonify({'error': 'Not found'}), 404

    db = get_db()
    row = db.execute(
        'SELECT application_id, purged_at FROM resume_versions WHERE id=?', (version_id,)
    ).fetchone()
    if row is None:
        return jsonify({'error': 'Not found'}), 404
    if row['purged_at']:
        return jsonify({'error': 'This resume was deleted under the retention policy.'}), 410

    path = storage.resume_path(row['application_id'], version_id, ext)
    if path is None or not path.is_file():
        return jsonify({'error': 'Not found'}), 404

    # The name on the file is what an employer files away, so it carries the
    # user's name rather than the id this route was reached by.
    name_row = db.execute('SELECT full_name FROM job_profile WHERE id=1').fetchone()
    download_name = render.download_filename(
        name_row['full_name'] if name_row else '', ext
    )

    mimetype = ('application/pdf' if ext == 'pdf'
                else 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')
    return send_file(path, mimetype=mimetype, as_attachment=True,
                     download_name=download_name, conditional=True)


# --------------------------------------------------------------------------
# Answer kit
# --------------------------------------------------------------------------

@bp.post('/applications/<application_id>/answers')
def answer_kit(application_id):
    """Answer a form's questions for this application.

    The client posts the questions it found (typed by the user, or scraped from
    the page by the browser overlay). Most come back without a model call at
    all — see backend/jobs/answers.py's resolution order.
    """
    from backend.jobs import answers as answers_mod

    db = get_db()
    row = _application_row(db, application_id)
    if row is None:
        return jsonify({'error': 'Not found'}), 404

    body = _body()
    questions = body.get('questions')
    if not isinstance(questions, list) or not questions:
        return jsonify({'error': 'questions required'}), 400

    cleaned = []
    for q in questions:
        if isinstance(q, str):
            cleaned.append({'label': q, 'type': 'text', 'options': []})
        elif isinstance(q, dict) and q.get('label'):
            kind = q.get('type')
            cleaned.append({
                'label': str(q['label'])[:500],
                'type': kind if kind in answers_mod.QUESTION_TYPES else 'text',
                # Every option, or the candidate's own country goes missing
                # from the list it is matched against.
                'options': [str(o)[:300] for o in (q.get('options') or []) if o][:1000],
                # The field's own HTML hint (`postal-code`), read before the label.
                'autocomplete': str(q.get('autocomplete') or '')[:64],
            })
    if not cleaned:
        return jsonify({'error': 'questions required'}), 400

    steer = body.get('steer')
    if steer is not None:
        db.execute(
            'UPDATE applications SET steer=?, updated_at=? WHERE id=?',
            (steer, _now(), application_id),
        )
        db.commit()
    else:
        steer = row['steer'] or ''

    loaded = profile_mod.load_profile(db)
    # What was actually entered previously is FAQ memory. Explicit profile
    # answers stay first, so a deliberate correction overrides older forms.
    loaded['answers'] = list(loaded.get('answers') or []) + answers_mod.recorded_answer_bank(db)
    job = {
        'title': row['title'], 'company': row['company'],
        'description': row['description'],
    }
    # 'facts' answers from the profile and saved answers only, with no model
    # call: the overlay's "Fill visible", which has to be instant and must
    # only ever say things the candidate already said.
    facts_only = body.get('mode') == 'facts'
    return jsonify({
        'answers': answers_mod.answer_questions(cleaned, loaded, job, steer,
                                                facts_only=facts_only),
    })


# --------------------------------------------------------------------------
# Recorded answers — what was actually put in one employer's form
# --------------------------------------------------------------------------
#
# Deliberately a different noun from the route above. `POST .../answers`
# *generates* answers and persists nothing; these store what the user really
# submitted, which is a record rather than a suggestion.

# A form field's label, and the answer typed into it. Both are bounded because
# they arrive from a content script running in a page we do not control.
_MAX_ANSWER_QUESTION = 500
_MAX_ANSWER_TEXT = 10_000
_MAX_ANSWER_BATCH = 200
# 'edited': filled by the extension, then changed by hand. 'typed': nothing
# filled it; the candidate wrote it. Both are the candidate's own words, so
# both are reused on later forms; an unedited 'generated' answer is not.
_ANSWER_SOURCES = ('profile', 'bank', 'generated', 'unanswered', 'edited', 'typed')


def _recorded_answers(db, application_id: str) -> list[dict]:
    return [
        row_to_dict(r) for r in db.execute(
            'SELECT * FROM application_answers WHERE application_id=?'
            ' ORDER BY ord, created_at',
            (application_id,),
        ).fetchall()
    ]


@bp.get('/applications/<application_id>/recorded-answers')
def list_recorded_answers(application_id):
    db = get_db()
    if _application_row(db, application_id) is None:
        return jsonify({'error': 'Not found'}), 404
    return jsonify({'answers': _recorded_answers(db, application_id)})


@bp.post('/applications/<application_id>/recorded-answers')
def record_answers(application_id):
    """Store a batch of answers, upserting on the question text.

    Upsert rather than replace-all because a Workday application spans several
    pages: a replace would drop page one the moment page two was recorded. It
    also makes the extension's record-as-you-fill safe to call repeatedly —
    correcting a field and re-recording updates the row instead of leaving two
    contradictory answers to the same question.
    """
    db = get_db()
    if _application_row(db, application_id) is None:
        return jsonify({'error': 'Not found'}), 404

    incoming = _body().get('answers')
    if not isinstance(incoming, list):
        return jsonify({'error': 'answers required'}), 400

    existing = {
        r['question']: r['id'] for r in db.execute(
            'SELECT id, question FROM application_answers WHERE application_id=?',
            (application_id,),
        ).fetchall()
    }
    next_ord = db.execute(
        'SELECT COALESCE(MAX(ord), -1) + 1 AS n FROM application_answers'
        ' WHERE application_id=?',
        (application_id,),
    ).fetchone()['n']

    now = _now()
    written = 0
    for item in incoming[:_MAX_ANSWER_BATCH]:
        if not isinstance(item, dict):
            continue
        question = str(item.get('question') or '').strip()[:_MAX_ANSWER_QUESTION]
        if not question:
            continue
        answer = str(item.get('answer') or '')[:_MAX_ANSWER_TEXT]
        source = item.get('source')
        if source not in _ANSWER_SOURCES:
            source = 'generated'
        page_url = str(item.get('pageUrl') or '')[:2000]

        found = existing.get(question)
        if found:
            db.execute(
                'UPDATE application_answers SET answer=?, source=?, page_url=?,'
                ' updated_at=? WHERE id=?',
                (answer, source, page_url, now, found),
            )
        else:
            answer_id = str(ULID())
            db.execute(
                'INSERT INTO application_answers (id, application_id, question,'
                ' answer, source, page_url, ord, created_at, updated_at)'
                ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (answer_id, application_id, question, answer, source, page_url,
                 next_ord, now, now),
            )
            existing[question] = answer_id
            next_ord += 1
        written += 1

    db.commit()
    return jsonify({'written': written, 'answers': _recorded_answers(db, application_id)})


@bp.post('/applications/<application_id>/fill-runs')
def record_fill_run(application_id):
    db = get_db()
    if _application_row(db, application_id) is None:
        return jsonify({'error': 'Not found'}), 404
    body = _body(); fields = body.get('fields')
    if not isinstance(fields, list):
        return jsonify({'error': 'fields must be a list'}), 400
    run_id = str(ULID()); screenshot_path = None
    encoded = body.get('screenshotBase64') or ''
    if encoded:
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError):
            return jsonify({'error': 'Invalid screenshot data'}), 400
        if len(raw) > 5 * 1024 * 1024:
            return jsonify({'error': 'Screenshot is larger than 5 MB'}), 413
        if not raw.startswith(b'\x89PNG\r\n\x1a\n'):
            return jsonify({'error': 'Screenshot must be PNG'}), 400
        screenshot_path = storage.fill_run_screenshot_path(application_id, run_id)
        if screenshot_path:
            screenshot_path.parent.mkdir(parents=True, exist_ok=True)
            screenshot_path.write_bytes(raw)
    now = _now()
    db.execute(
        'INSERT INTO application_fill_runs (id, application_id, page_url, page_title, fields, screenshot_path, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (run_id, application_id, str(body.get('pageUrl') or '')[:2000],
         str(body.get('pageTitle') or '')[:500], json.dumps(fields[:200]),
         str(screenshot_path) if screenshot_path else None, now),
    )
    db.commit()
    return jsonify({'id': run_id, 'screenshot': bool(screenshot_path)}), 201


@bp.get('/applications/<application_id>/fill-runs/<run_id>/screenshot')
def fill_run_screenshot(application_id, run_id):
    row = get_db().execute(
        'SELECT 1 FROM application_fill_runs WHERE id=? AND application_id=? AND screenshot_path IS NOT NULL',
        (run_id, application_id),
    ).fetchone()
    path = storage.fill_run_screenshot_path(application_id, run_id)
    if row is None or path is None or not path.is_file():
        return jsonify({'error': 'Not found'}), 404
    return send_file(path, mimetype='image/png', conditional=True)


@bp.delete('/applications/<application_id>/recorded-answers/<answer_id>')
def delete_recorded_answer(application_id, answer_id):
    db = get_db()
    cur = db.execute(
        'DELETE FROM application_answers WHERE id=? AND application_id=?',
        (answer_id, application_id),
    )
    db.commit()
    if cur.rowcount == 0:
        return jsonify({'error': 'Not found'}), 404
    return jsonify({'ok': True})


# --------------------------------------------------------------------------
# Email linkage
# --------------------------------------------------------------------------

@bp.post('/linkage/sweep')
def run_sweep():
    return jsonify(linker.run_linkage_sweep())


@bp.get('/linkage/unlinked')
def list_unlinked():
    db = get_db()
    rows = linker.unlinked_job_emails(db)
    for row in rows:
        row['suggestions'] = linker.suggestions_for_email(db, row['id'])
    return jsonify(rows)


@bp.post('/linkage/link')
def create_link():
    body = _body()
    application_id = body.get('applicationId')
    email_id = body.get('emailId')
    if not application_id or not email_id:
        return jsonify({'error': 'applicationId and emailId required'}), 400

    db = get_db()
    if db.execute('SELECT 1 FROM applications WHERE id=?', (application_id,)).fetchone() is None:
        return jsonify({'error': 'Unknown application'}), 400
    email = db.execute('SELECT job_status FROM emails WHERE id=?', (email_id,)).fetchone()
    if email is None:
        return jsonify({'error': 'Unknown email'}), 400

    now = _now()
    linker.link(db, application_id, email_id, 1.0, 'manual', now=now)
    db.execute(
        'INSERT OR REPLACE INTO job_email_scans (email_id, scanned_at, matched)'
        ' VALUES (?, ?, 1)',
        (email_id, now),
    )
    db.commit()
    status = linker.apply_email_status(db, application_id, email['job_status'],
                                       now=now, source_id=email_id)
    return jsonify({'success': True, 'statusChange': status})


@bp.get('/linkage/status-proposals')
def list_status_proposals():
    return jsonify(linker.status_proposals(get_db()))


@bp.post('/linkage/status-proposals/apply')
def apply_status_proposals():
    selections = _body().get('proposals')
    if not isinstance(selections, list):
        return jsonify({'error': 'proposals must be a list'}), 400
    available = {(p['applicationId'], p['emailId']): p
                 for p in linker.status_proposals(get_db())}
    applied = []
    for item in selections[:200]:
        if not isinstance(item, dict):
            continue
        key = (item.get('applicationId'), item.get('emailId'))
        proposal = available.get(key)
        if not proposal:
            continue
        row = get_db().execute('SELECT job_status FROM emails WHERE id=?',
                               (key[1],)).fetchone()
        changed = linker.apply_email_status(
            get_db(), key[0], row['job_status'], now=_now(), source_id=key[1]
        ) if row else None
        if changed:
            applied.append({'applicationId': key[0], 'emailId': key[1],
                            'status': changed})
    return jsonify({'applied': applied})


@bp.delete('/linkage/link')
def remove_link():
    body = _body()
    db = get_db()
    cursor = db.execute(
        'DELETE FROM job_email_links WHERE application_id=? AND email_id=?',
        (body.get('applicationId'), body.get('emailId')),
    )
    db.commit()
    if cursor.rowcount == 0:
        return jsonify({'error': 'Not found'}), 404
    return jsonify({'success': True})


# --------------------------------------------------------------------------
# Dashboard
# --------------------------------------------------------------------------

@bp.get('/stats')
def stats():
    db = get_db()
    counts = {
        r['status']: r['count']
        for r in db.execute(
            'SELECT status, COUNT(*) count FROM applications GROUP BY status'
        ).fetchall()
    }
    active = db.execute(
        """
        SELECT a.id, a.status, a.applied_at, j.company, j.title
        FROM applications a JOIN jobs j ON j.id = a.job_id
        WHERE a.status IN ('submitted','acknowledged','interview','offer')
        ORDER BY a.applied_at DESC LIMIT 10
        """
    ).fetchall()
    unlinked = db.execute(
        """
        SELECT COUNT(*) c FROM emails e
        JOIN job_email_scans s ON s.email_id = e.id AND s.matched = 0
        LEFT JOIN job_email_links l ON l.email_id = e.id
        WHERE e.category = 'job_application' AND l.id IS NULL
        """
    ).fetchone()
    upcoming = db.execute(
        'SELECT COUNT(*) c FROM applications'
        ' WHERE purged_at IS NULL AND purge_after IS NOT NULL AND purge_after < ?',
        (_now() + 30 * 86400,),
    ).fetchone()

    return jsonify({
        'counts': {status: counts.get(status, 0) for status in APPLICATION_STATUSES},
        'total': sum(counts.values()),
        'active': [row_to_dict(r) for r in active],
        'unlinkedEmails': unlinked['c'] if unlinked else 0,
        'purgingSoon': upcoming['c'] if upcoming else 0,
        'funnel': analytics.funnel_metrics(db),
        'weekly': analytics.weekly_activity(db),
        'sources': analytics.source_conversion(db),
        'skills': analytics.skill_frequency(db),
    })


@bp.post('/upskill')
def upskill_plan():
    body = _body()
    job_ids = body.get('jobIds')
    if job_ids is not None and not isinstance(job_ids, list):
        return jsonify({'error': 'jobIds must be a list'}), 400
    plan = upskill.heatmap(
        get_db(), job_ids=job_ids, days=int(body.get('days') or 90),
        limit=int(body.get('limit') or 20),
    )
    if body.get('includeResources'):
        plan = upskill.enrich(plan)
    return jsonify(plan)


@bp.get('/report.html')
def offline_report():
    return report.render(get_db()), 200, {
        'Content-Type': 'text/html; charset=utf-8',
        'Content-Disposition': 'attachment; filename="lunaschal-jobs-report.html"',
    }


@bp.post('/retention/sweep')
def run_retention():
    return jsonify(retention.run_purge_sweep())


# --------------------------------------------------------------------------
# Discovery: saved searches, the feed, and the queue
# --------------------------------------------------------------------------

_SEARCH_KINDS = ('adzuna', 'greenhouse', 'lever', 'ashby')


def _search_row(db, search_id):
    return db.execute('SELECT * FROM job_searches WHERE id=?', (search_id,)).fetchone()


def _search_dict(row) -> dict:
    result = row_to_dict(row)
    try:
        result['params'] = json.loads(row['params']) if row['params'] else {}
    except ValueError:
        result['params'] = {}
    return result


@bp.get('/searches')
def list_searches():
    rows = get_db().execute(
        'SELECT * FROM job_searches ORDER BY kind, label, created_at'
    ).fetchall()
    return jsonify([_search_dict(r) for r in rows])


@bp.post('/searches')
def create_search():
    body = _body()
    kind = (body.get('kind') or '').strip()
    if kind not in _SEARCH_KINDS:
        return jsonify({'error': f'Unknown source {kind!r}.'}), 400

    params = body.get('params') or {}
    if not isinstance(params, dict):
        return jsonify({'error': 'params must be an object.'}), 400

    # Validate the slug now rather than at the first sweep — an invalid source
    # that fails silently at 3am is worse than a rejected form.
    if kind != 'adzuna':
        try:
            sources.clean_slug(params.get('slug'))
        except sources.SourceError as e:
            return jsonify({'error': str(e)}), 400

    # A careers URL usually scopes the board to one office already
    # (`?offices[]=87006` is Stripe's Toronto). Derived here rather than
    # accepted from the client, so the filter that decides what gets synced
    # comes from the URL the user actually registered.
    if body.get('url'):
        params = {**resolve.scope_filters(kind, str(body['url'])), **params}

    now = _now()
    search_id = str(ULID())
    db = get_db()
    db.execute(
        'INSERT INTO job_searches (id, kind, label, params, enabled, interval_hours,'
        ' created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
        (search_id, kind, (body.get('label') or '').strip(), json.dumps(params),
         0 if body.get('enabled') is False else 1,
         int(body.get('intervalHours') or sync.DEFAULT_INTERVAL_HOURS), now, now),
    )
    db.commit()
    return jsonify(_search_dict(_search_row(db, search_id))), 201


@bp.patch('/searches/<search_id>')
def update_search(search_id):
    db = get_db()
    if _search_row(db, search_id) is None:
        return jsonify({'error': 'Not found'}), 404

    body = _body()
    updates = {'updated_at': _now()}
    if 'label' in body:
        updates['label'] = (body.get('label') or '').strip()
    if 'enabled' in body:
        updates['enabled'] = 1 if body['enabled'] else 0
    if 'intervalHours' in body:
        updates['interval_hours'] = int(body['intervalHours'] or sync.DEFAULT_INTERVAL_HOURS)
    if 'params' in body:
        params = body['params'] or {}
        if not isinstance(params, dict):
            return jsonify({'error': 'params must be an object.'}), 400
        updates['params'] = json.dumps(params)

    assignments = ', '.join(f'{col}=?' for col in updates)
    db.execute(f'UPDATE job_searches SET {assignments} WHERE id=?',
               (*updates.values(), search_id))
    db.commit()
    return jsonify(_search_dict(_search_row(db, search_id)))


@bp.delete('/searches/<search_id>')
def delete_search(search_id):
    db = get_db()
    db.execute('DELETE FROM job_searches WHERE id=?', (search_id,))
    db.commit()
    return jsonify({'ok': True})


@bp.get('/career-watches')
def list_career_watches():
    rows = get_db().execute(
        'SELECT * FROM career_page_watches ORDER BY label, created_at'
    ).fetchall()
    return jsonify([row_to_dict(row) for row in rows])


@bp.post('/career-watches')
def create_career_watch():
    body = _body()
    url = (body.get('url') or '').strip()
    if not url:
        return jsonify({'error': 'url is required'}), 400
    try:
        watch = career_watch.create(
            get_db(), url, body.get('label') or '',
            int(body.get('intervalHours') or 24),
        )
    except ingest.UnsafeUrl as exc:
        return jsonify({'error': f'That URL is not reachable from here: {exc}'}), 400
    except ingest.FetchFailed as exc:
        return jsonify({'error': str(exc)}), 502
    return jsonify(watch), 201


@bp.post('/career-watches/<watch_id>/run')
def run_career_watch(watch_id):
    try:
        return jsonify(career_watch.run(get_db(), watch_id))
    except LookupError:
        return jsonify({'error': 'Not found'}), 404


@bp.delete('/career-watches/<watch_id>')
def delete_career_watch(watch_id):
    cursor = get_db().execute('DELETE FROM career_page_watches WHERE id=?',
                              (watch_id,))
    get_db().commit()
    return (jsonify({'ok': True}) if cursor.rowcount else
            (jsonify({'error': 'Not found'}), 404))


@bp.get('/workday-boards')
def list_workday_boards():
    return jsonify([row_to_dict(row) for row in get_db().execute(
        'SELECT * FROM workday_boards ORDER BY label, created_at').fetchall()])


@bp.post('/workday-boards')
def create_workday_board():
    body = _body(); url = (body.get('url') or '').strip()
    if not url: return jsonify({'error': 'url is required'}), 400
    try:
        result = workday_watch.create(get_db(), url, body.get('label') or '')
    except sources.SourceError as exc:
        return jsonify({'error': str(exc)}), 400
    return jsonify(result), 201


@bp.post('/workday-boards/<board_id>/run')
def run_workday_board(board_id):
    try: return jsonify(workday_watch.run(get_db(), board_id))
    except LookupError: return jsonify({'error': 'Not found'}), 404


@bp.delete('/workday-boards/<board_id>')
def delete_workday_board(board_id):
    cursor = get_db().execute('DELETE FROM workday_boards WHERE id=?', (board_id,))
    get_db().commit()
    if not cursor.rowcount: return jsonify({'error': 'Not found'}), 404
    return jsonify({'ok': True})


@bp.post('/searches/resolve')
def resolve_company():
    """A company careers URL → the board behind it, verified.

    Synchronous, and deliberately does not create anything: the user sees what
    was found and how many postings it has before deciding. Slugs cannot be
    guessed (Ada's Greenhouse board is `ada18`), which is why this exists
    instead of a text field.
    """
    url = (_body().get('url') or '').strip()
    if not url:
        return jsonify({'error': 'Need a careers page URL.'}), 400
    if not url.startswith(('http://', 'https://')):
        url = f'https://{url}'

    return jsonify(resolve.resolve_careers_page(url).to_dict())


@bp.post('/searches/<search_id>/run')
def run_search(search_id):
    """Sync one search now. Synchronous: one board call is a second or two and
    the user is watching for the result."""
    db = get_db()
    row = _search_row(db, search_id)
    if row is None:
        return jsonify({'error': 'Not found'}), 404
    return jsonify(sync.sync_search(db, _search_dict(row)))


@bp.post('/sync')
def run_sync():
    return jsonify(sync.run_sync_sweep())


@bp.post('/rescore')
def rescore():
    """Recompute every undismissed posting's score against the current profile.

    Called after a profile edit. The profile changes far more often than
    postings arrive, so without this the feed keeps ranking against whatever
    the skills list said last week. Pure string work, no model, so it is fast
    enough to run inline.

    Distances are recomputed in the same pass. They do not depend on the
    profile, so they are not the reason this route exists — but this is the one
    "recompute what is derivable" path the UI already has, and a second button
    would have to explain a distinction the person pressing it does not care
    about. It is also how rows synced before the column existed get a number.
    """
    db = get_db()
    return jsonify({'rescored': sync.rescore_all(db),
                    'distances': sync.recompute_distances(db)})


@bp.get('/feed')
def job_feed():
    """The triage feed: undismissed postings with no application yet.

    Rejected postings are excluded; **pending ones are not**. That is what
    keeps the feed working when the model is off or the triage backlog has not
    drained — a row nobody has judged shows exactly as it did before this
    feature existed, rather than the feed silently emptying.

    Ordering is the fit bucket first, then the deterministic keyword score
    within it. The model chooses the bucket but never the order inside one:
    a coarse grouping is stable between refreshes in a way a model-produced
    0-100 score would not be, which is the property `job_match.py` set out to
    protect.

    `?sort=distance` replaces only the *inner* key, with kilometres from the
    commute anchor. The bucket stays primary deliberately — it is what the
    client groups the cards by, and a sort mode that reshuffled the groups
    themselves would be a different feed rather than the same one reordered.
    Inside a bucket the order becomes: remote first as its own band, then
    nearest outwards, then the postings whose location the gazetteer could not
    place. Those last ones fall back to the keyword score rather than sinking
    without one — an unrecognised location is missing information about a
    posting, not a verdict on it, and 1,300 rows here have no location at all.
    """
    db = get_db()
    limit = min(int(request.args.get('limit') or 100), 500)
    by_distance = request.args.get('sort') == 'distance'
    inner_order = (
        # A row is banded as remote only when the *body* did not contradict the
        # board's flag. "Remote - Canada" that turns out to want two days a
        # week in a Toronto office belongs with the located rows, at its
        # distance — that contradiction is the whole reason `work_location`
        # exists as a column beside `remote` rather than overwriting it.
        "CASE WHEN j.remote = 1 AND j.work_location NOT IN ('onsite','hybrid')"
        ' THEN 0 ELSE 1 END,'
        ' j.distance_km IS NULL, j.distance_km ASC, '
        if by_distance else ''
    )
    rows = db.execute(
        f"""
        SELECT j.* FROM jobs j
        LEFT JOIN applications a ON a.job_id = j.id
        WHERE j.dismissed = 0 AND a.id IS NULL AND j.triage_state != 'rejected'
          AND j.archived_at IS NULL
        ORDER BY CASE j.triage_fit
                     WHEN 'strong' THEN 0 WHEN 'possible' THEN 1
                     WHEN 'stretch' THEN 2 ELSE 3 END,
                 {inner_order}
                 j.match_score IS NULL, j.match_score DESC, j.posted_at DESC,
                 j.created_at DESC
        LIMIT ?
        """,
        (limit,),
    ).fetchall()

    feed = [_feed_item(row) for row in rows]
    return jsonify(feed)


def _feed_item(row) -> dict:
    item = row_to_dict(row)
    try:
        item['matchReasons'] = json.loads(row['match_reasons']) if row['match_reasons'] else None
    except ValueError:
        item['matchReasons'] = None
    try:
        item['triageFlags'] = json.loads(row['triage_flags']) if row['triage_flags'] else []
    except ValueError:
        item['triageFlags'] = []
    # The description is the largest column by far and the card shows only a
    # few lines of it; sending all of it for 100 postings is megabytes. Once a
    # posting has been triaged the card shows `triageSummary` instead, and this
    # is only the fallback for a row still waiting on a verdict.
    item['description'] = (row['description'] or '')[:600]
    return item


@bp.get('/filtered')
def filtered_jobs():
    """What triage threw out, so it can be audited.

    This route is the reason rejection is a state rather than a delete. A
    filter that discards job opportunities has to be reviewable, or a bad rule
    is invisible until the search is over — the lesson the backfill's bogus
    "Software" company taught, where sampling by recency hid a row that had
    quietly absorbed 144 email links.
    """
    db = get_db()
    limit = min(int(request.args.get('limit') or 200), 1000)
    rows = db.execute(
        "SELECT * FROM jobs WHERE triage_state IN ('rejected', 'error')"
        ' ORDER BY triage_at DESC, created_at DESC LIMIT ?',
        (limit,),
    ).fetchall()
    return jsonify([_feed_item(row) for row in rows])


@bp.post('/<job_id>/triage/restore')
def restore_job(job_id):
    """Put a wrongly-rejected posting back in the feed."""
    db = get_db()
    if not triager.restore(db, job_id):
        return jsonify({'error': 'Not found, or not rejected.'}), 404
    row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
    return jsonify(_feed_item(row))


@bp.post('/<job_id>/triage')
def triage_job(job_id):
    """Judge one posting now, synchronously.

    Interactive, so it runs inline rather than through the worker — the user is
    looking at the result. Measured at 3-8 seconds against a full posting.
    """
    result = triager.process_one(job_id)
    if not result['ok'] and result.get('error') == 'Not found':
        return jsonify({'error': 'Not found'}), 404
    row = get_db().execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
    return jsonify({**result, 'job': _feed_item(row) if row else None})


@bp.post('/<job_id>/triage/reset')
def reset_job_triage(job_id):
    """Send a posting back through triage — the explicit retry after an error."""
    db = get_db()
    if not triager.reset_pending(db, job_id):
        return jsonify({'error': 'Not found'}), 404
    return jsonify({'ok': True})


@bp.get('/triage/status')
def triage_status():
    db = get_db()
    return jsonify({
        'enabled': triager.is_enabled(db),
        'pending': triager.pending_count(db),
        'rejected': db.execute(
            "SELECT COUNT(*) c FROM jobs WHERE triage_state='rejected'"
        ).fetchone()['c'],
        'failed': db.execute(
            'SELECT COUNT(*) c FROM jobs WHERE triage_error IS NOT NULL'
        ).fetchone()['c'],
        **triager.status(),
    })


@bp.post('/triage/gate')
def run_triage_gate():
    """Apply the free title gate to everything pending. No model."""
    return jsonify(triager.run_gate_sweep(get_db()))


@bp.post('/<job_id>/dismiss')
def dismiss_job(job_id):
    db = get_db()
    body = _body()
    if not archive.set_dismissed(db, job_id, body.get('dismissed') is not False):
        return jsonify({'error': 'Not found'}), 404
    row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
    return jsonify(row_to_dict(row))


@bp.get('/archive')
def archived_jobs():
    """The Archive tab: expired, dismissed and closed, newest first.

    Never reaches further back than `archive.SEARCH_WINDOW_DAYS`, search or
    no search — see backend/jobs/archive.py.
    """
    reason = request.args.get('reason') or None
    if reason is not None and reason not in archive.REASONS:
        return jsonify({'error': 'Unknown reason'}), 400
    try:
        limit = max(1, min(int(request.args.get('limit') or archive.DEFAULT_LIMIT), 1000))
    except ValueError:
        return jsonify({'error': 'limit must be a number'}), 400
    return jsonify(archive.list_archived(
        get_db(), query=request.args.get('q') or '', reason=reason, limit=limit,
    ))


@bp.post('/<job_id>/archive/restore')
def restore_archived_job(job_id):
    """Put an expired or dismissed posting back where it was, for another week."""
    result = archive.restore(get_db(), job_id)
    if result == 'not_found':
        return jsonify({'error': 'Not found'}), 404
    if result == 'closed':
        return jsonify({'error': 'Closed applications come back by changing their status.'}), 409
    if result == 'not_archived':
        return jsonify({'error': 'Not archived'}), 409
    return jsonify({'ok': True})


@bp.post('/<job_id>/queue')
def queue_job(job_id):
    """Queue a posting for resume generation. Returns immediately.

    The whole point of the phone half of this feature: tapping Queue is a
    judgement, not a request to wait on a model. The worker in
    `backend/jobs/queue.py` does the slow part when the machine is quiet.
    """
    db = get_db()
    if db.execute('SELECT 1 FROM jobs WHERE id=?', (job_id,)).fetchone() is None:
        return jsonify({'error': 'Not found'}), 404

    now = _now()
    steer = (_body().get('steer') or '').strip()
    existing = db.execute(
        'SELECT * FROM applications WHERE job_id=?', (job_id,)
    ).fetchone()

    if existing is None:
        application_id = str(ULID())
        db.execute(
            'INSERT INTO applications (id, job_id, status, steer, queued_at,'
            ' created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)',
            (application_id, job_id, 'draft', steer, now, now, now),
        )
        application_status.seed(db, application_id, at=now)
    else:
        application_id = existing['id']
        # Re-queueing is how you retry a failure, so the error is cleared here
        # rather than left to confuse the next look at the card.
        db.execute(
            'UPDATE applications SET queued_at=?, queue_error=NULL, '
            'steer=COALESCE(NULLIF(?, \'\'), steer), updated_at=? WHERE id=?',
            (now, steer, now, application_id),
        )
    db.commit()

    row = db.execute('SELECT * FROM applications WHERE id=?', (application_id,)).fetchone()
    return jsonify(row_to_dict(row)), 201


@bp.post('/<job_id>/unqueue')
def unqueue_job(job_id):
    """Take back a Queue: the phone's Undo after the decision already landed.

    Only one that has not gone out is removed (`draft`, or `ready` with its
    resume built) — once it is submitted it is a record of something the user
    did, and Undo on a swipe is the wrong place to erase it. With no application at all this is a
    success, so a replayed undo is harmless. While the worker is tailoring this
    very application it refuses rather than pull the row out from under it.
    """
    db = get_db()
    if db.execute('SELECT 1 FROM jobs WHERE id=?', (job_id,)).fetchone() is None:
        return jsonify({'error': 'Not found'}), 404
    application = db.execute(
        'SELECT id, status FROM applications WHERE job_id=?', (job_id,)
    ).fetchone()
    if application is None:
        return jsonify({'ok': True})
    if application['status'] in _SUBMITTED_STATUSES:
        return jsonify({'error': 'Already sent; change it from the Jobs tab.'}), 409
    current = queue_mod.status()['current'] or {}
    if current.get('applicationId') == application['id']:
        return jsonify({'error': 'Its resume is being written right now.'}), 409
    db.execute('DELETE FROM applications WHERE id=?', (application['id'],))
    db.commit()
    storage.delete_application_dir(application['id'])
    return jsonify({'ok': True})


@bp.get('/queue/status')
def queue_status():
    db = get_db()
    # Failed ones are counted separately, not as pending — they will not be
    # picked up again without an explicit re-queue, so calling them "waiting"
    # would promise something the worker is not going to do.
    pending = db.execute(
        """SELECT COUNT(*) AS c FROM applications a
           WHERE a.queued_at IS NOT NULL AND a.status='draft'
             AND a.queue_error IS NULL
             AND NOT EXISTS (SELECT 1 FROM resume_versions rv
                             WHERE rv.application_id = a.id)"""
    ).fetchone()
    failed = db.execute(
        'SELECT COUNT(*) AS c FROM applications WHERE queue_error IS NOT NULL'
    ).fetchone()
    return jsonify({
        **queue_mod.status(),
        'pending': pending['c'] if pending else 0,
        'failed': failed['c'] if failed else 0,
    })


@bp.post('/queue/drain')
def drain_queue():
    """Kick the queue by hand, ignoring the idle gate.

    The scheduler's drain waits for the machine to be quiet. This one does not:
    asking for it explicitly *is* the signal that now is a good time.
    """
    db = get_db()
    pending = queue_mod.next_queued(db)
    if pending is None:
        return jsonify({'submitted': None, 'reason': 'nothing queued'})
    submitted = queue_mod.submit(pending['id'])
    return jsonify({
        'submitted': pending['id'] if submitted else None,
        'reason': '' if submitted else 'already running',
    })


@bp.post('/<job_id>/rationale')
def job_rationale(job_id):
    """The on-demand advisory paragraph. Never changes `match_score`."""
    db = get_db()
    row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
    if row is None:
        return jsonify({'error': 'Not found'}), 404

    loaded = profile_mod.load_profile(db)
    if profile_mod.is_empty(loaded):
        return jsonify({'error': 'Your profile is empty — nothing to compare against.'}), 400

    try:
        reasons = json.loads(row['match_reasons']) if row['match_reasons'] else {}
    except ValueError:
        reasons = {}

    job = {'title': row['title'], 'company': row['company'],
           'location': row['location'], 'description': row['description']}

    assessment = job_match.assess_match(
        job, profile_mod.profile_text(loaded)[:4000], reasons
    )

    if assessment is None:
        return jsonify({'error': 'The local model is unavailable.'}), 503

    # Stored alongside the deterministic report, never replacing it — the score
    # and the sort stay computed.
    merged = {**reasons, 'assessment': assessment, 'assessedAt': _now()}
    db.execute('UPDATE jobs SET match_reasons=?, updated_at=? WHERE id=?',
               (json.dumps(merged), _now(), job_id))
    db.commit()
    return jsonify(assessment)
