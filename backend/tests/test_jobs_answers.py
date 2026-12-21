"""The Answer Kit: resolution order, per-question schema bounds, rendering."""
import pytest

from backend.jobs import answers, render

LOADED = {
    'profile': {
        'fullName': 'Ada Lovelace',
        'full_name': 'Ada Lovelace',
        'email': 'ada@example.com',
        'phone': '+1 416 555 0100',
        'location': 'Toronto, ON',
        'headline': 'Backend engineer',
        'summary': 'Builds billing systems.',
        'workAuthorization': 'Canadian citizen; authorized to work in Canada.',
        'salaryExpectation': '$140,000–160,000 CAD',
        'noticePeriod': 'Two weeks',
        'availabilityDate': 'September 15, 2026',
        'relocationWillingness': 'Yes, for Toronto or Montreal.',
        'securityClearance': 'Reliability Status',
        'eeoAnswers': 'Prefer not to answer.',
        'links': [
            {'label': 'GitHub', 'url': 'https://github.com/ada'},
            {'label': 'Portfolio', 'url': 'https://ada.dev'},
        ],
    },
    'roles': [{'id': 'r1', 'company': 'Acme', 'title': 'Engineer', 'bullets': [
        {'id': 'b0', 'text': 'Built billing in Python.'},
    ]}],
    'skills': [{'name': 'Python', 'category': 'Languages'}],
    'education': [],
    'answers': [
        {'slug': 'work_authorization', 'question': 'Are you legally authorized to work?',
         'answer': 'Yes, I am a Canadian citizen.'},
        {'slug': 'salary', 'question': 'What is your salary expectation?',
         'answer': '$140,000–160,000 CAD'},
    ],
}

JOB = {'title': 'Backend Engineer', 'company': 'Globex', 'description': 'Python work.'}


def no_model(monkeypatch):
    monkeypatch.setattr(answers, 'is_ai_configured', lambda: False)


# --- resolution order -----------------------------------------------------

def test_contact_fields_come_from_the_profile_not_the_model(monkeypatch):
    """Asking a language model to reproduce a phone number is how you get a
    phone number that is nearly right."""
    no_model(monkeypatch)
    result = answers.answer_questions(
        [{'label': 'Email address'}, {'label': 'Phone number'},
         {'label': 'Full name'}, {'label': 'City'}],
        LOADED, JOB,
    )
    # A City field gets the city, not the one-line "Toronto, ON" location —
    # read from `location` here because this profile predates the address.
    assert [r['answer'] for r in result] == [
        'ada@example.com', '+1 416 555 0100', 'Ada Lovelace', 'Toronto',
    ]
    assert {r['source'] for r in result} == {'profile'}


def test_links_are_matched_by_label_and_host(monkeypatch):
    no_model(monkeypatch)
    result = answers.answer_questions(
        [{'label': 'GitHub URL'}, {'label': 'Personal website'}], LOADED, JOB
    )
    assert result[0]['answer'] == 'https://github.com/ada'
    assert result[1]['answer'] == 'https://ada.dev'


def test_first_and_last_name_are_split(monkeypatch):
    no_model(monkeypatch)
    result = answers.answer_questions(
        [{'label': 'First name'}, {'label': 'Last name'}], LOADED, JOB
    )
    assert [r['answer'] for r in result] == ['Ada', 'Lovelace']


def test_profile_screening_default_precedes_a_legacy_bank_answer(monkeypatch):
    """A structured fact wins over an older free-form answer-bank entry."""
    no_model(monkeypatch)
    result = answers.answer_questions(
        [{'label': 'Are you legally authorized to work in Canada?'}], LOADED, JOB
    )
    assert result[0]['source'] == 'profile'
    assert result[0]['answer'] == 'Canadian citizen; authorized to work in Canada.'


def test_unrelated_question_does_not_match_the_bank(monkeypatch):
    no_model(monkeypatch)
    result = answers.answer_questions(
        [{'label': 'Describe a time you disagreed with a colleague.'}], LOADED, JOB
    )
    assert result[0]['source'] == 'unanswered'


def test_the_model_only_sees_what_profile_and_bank_could_not_answer(monkeypatch):
    seen = {}

    def fake_chat_json(prompt, **kwargs):
        seen['prompt'] = prompt
        seen['schema'] = kwargs.get('schema')
        return {'q0': 'Because you work on payments.'}

    monkeypatch.setattr(answers, 'is_ai_configured', lambda: True)
    monkeypatch.setattr(answers, 'chat_json', fake_chat_json)

    result = answers.answer_questions(
        [{'label': 'Email address'}, {'label': 'Why do you want to work here?'}],
        LOADED, JOB,
    )
    assert result[0]['source'] == 'profile'
    assert result[1]['source'] == 'generated'
    # One question reached the model, so its schema has exactly one property.
    assert list(seen['schema']['properties']) == ['q0']
    assert 'Email address' not in seen['prompt']


def test_no_model_call_at_all_when_everything_resolves(monkeypatch):
    """The 'just double-tap' path: instant and free."""
    def _boom(*a, **k):
        raise AssertionError('the model must not be called')

    monkeypatch.setattr(answers, 'is_ai_configured', lambda: True)
    monkeypatch.setattr(answers, 'chat_json', _boom)
    result = answers.answer_questions([{'label': 'Email'}], LOADED, JOB)
    assert result[0]['answer'] == 'ada@example.com'


def test_screening_defaults_come_directly_from_the_profile(monkeypatch):
    no_model(monkeypatch)
    result = answers.answer_questions([
        {'label': 'Are you legally authorized to work in Canada?'},
        {'label': 'What is your salary expectation?'},
        {'label': 'What is your notice period?'},
        {'label': 'When are you available to start?'},
        {'label': 'Are you willing to relocate?'},
        {'label': 'What is your security clearance status?'},
        {'label': 'Voluntary EEO self identification'},
    ], LOADED, JOB)
    assert [r['source'] for r in result] == ['profile'] * 7
    assert result[0]['answer'].startswith('Canadian citizen')
    assert result[-1]['answer'] == 'Prefer not to answer.'


# --- what the profile may answer, and what it may not ----------------------

ADDRESSED = {**LOADED, 'profile': {
    **LOADED['profile'], 'streetAddress': '100 Example Street', 'city': 'Toronto',
    'region': 'Ontario', 'postalCode': 'M5V 0A1', 'country': 'Canada',
}}


def _boom(*a, **k):
    raise AssertionError('the model must not be called')


def test_address_fields_come_from_the_profile(monkeypatch):
    no_model(monkeypatch)
    result = answers.answer_questions(
        [{'label': 'Street address'}, {'label': 'City'}, {'label': 'Province'},
         {'label': 'Postal code'}, {'label': 'Country'}],
        ADDRESSED, JOB,
    )
    assert [r['answer'] for r in result] == [
        '100 Example Street', 'Toronto', 'Ontario', 'M5V 0A1', 'Canada',
    ]


def test_the_fields_own_autocomplete_hint_beats_its_label(monkeypatch):
    """An author who wrote `postal-code` meant it; the label may say anything."""
    no_model(monkeypatch)
    result = answers.answer_questions(
        [{'label': 'Line 3', 'autocomplete': 'shipping postal-code'},
         {'label': 'Your details', 'autocomplete': 'given-name'}],
        ADDRESSED, JOB,
    )
    assert [r['answer'] for r in result] == ['M5V 0A1', 'Ada']


def test_labels_that_only_mention_a_profile_word_are_not_profile_fields(monkeypatch):
    """The four false matches a probe of real labels turned up."""
    no_model(monkeypatch)
    labels = [
        'Are you willing to work at this location?',
        'How did you hear about us? (Company website)',
        'Start date of your most recent role',
        'Do you have a salary history you can share?',
    ]
    result = answers.answer_questions([{'label': l} for l in labels], ADDRESSED, JOB)
    assert [r['source'] for r in result] == ['unanswered'] * 4


def test_a_dropdown_only_gets_one_of_its_own_options(monkeypatch):
    no_model(monkeypatch)
    result = answers.answer_questions([
        {'label': 'Province', 'type': 'select', 'options': ['Select…', 'Ontario', 'Quebec']},
        {'label': 'Country', 'type': 'select', 'options': ['United States', 'Mexico']},
    ], ADDRESSED, JOB)
    assert result[0]['answer'] == 'Ontario'
    # Canada is not offered: no answer, rather than a value the select can't take.
    assert result[1]['source'] == 'unanswered'


def test_a_yes_no_dropdown_takes_the_option_a_saved_answer_names(monkeypatch):
    no_model(monkeypatch)
    result = answers.answer_questions([
        {'label': 'Are you legally authorized to work?', 'type': 'boolean', 'options': ['Yes', 'No']},
    ], LOADED, JOB)
    assert result[0]['answer'] == 'Yes'


def test_option_matching_is_by_whole_words():
    """'now' contains 'no': a character match flipped an authorized answer."""
    match = answers._matching_option
    assert match('Yes, I am now authorized to work', ['No', 'Yes']) == 'Yes'
    assert match('I do not know yet', ['Yes', 'No']) is None
    assert match('No, I will not need sponsorship. Yes to relocation', ['Yes', 'No']) == 'No'
    assert match('Ontario', ['Select…', 'Ontario (ON)', 'Quebec']) == 'Ontario (ON)'
    assert match('Nottingham', ['Yes', 'No']) is None


def test_a_sensitive_question_is_never_drafted(monkeypatch):
    """Demographics and legal screening are the candidate's to answer: even
    with the model available, they come back blank and flagged."""
    monkeypatch.setattr(answers, 'is_ai_configured', lambda: True)
    monkeypatch.setattr(answers, 'chat_json', _boom)
    labels = ['What is your gender?', 'Race / Ethnicity', 'Veteran status',
              'Do you have a disability?', 'Will you now or in the future require visa sponsorship?',
              'Have you ever been convicted of a criminal offence?']
    result = answers.answer_questions(
        [{'label': l, 'type': 'select', 'options': ['Yes', 'No', 'Decline']} for l in labels],
        LOADED, JOB,
    )
    assert [r['source'] for r in result] == ['unanswered'] * len(labels)
    assert all(r['sensitive'] for r in result)


def test_a_sensitive_question_can_still_take_the_candidates_own_saved_answer(monkeypatch):
    no_model(monkeypatch)
    loaded = {**LOADED, 'answers': LOADED['answers'] + [
        {'question': 'Will you require visa sponsorship?', 'answer': 'No'},
    ]}
    result = answers.answer_questions(
        [{'label': 'Will you now or in the future require visa sponsorship?'}], loaded, JOB,
    )
    assert result[0] == {**result[0], 'answer': 'No', 'source': 'bank', 'sensitive': False}


def test_facts_only_never_calls_the_model(monkeypatch):
    monkeypatch.setattr(answers, 'is_ai_configured', lambda: True)
    monkeypatch.setattr(answers, 'chat_json', _boom)
    result = answers.answer_questions(
        [{'label': 'Email'}, {'label': 'Why do you want to work here?'}],
        LOADED, JOB, facts_only=True,
    )
    assert [r['source'] for r in result] == ['profile', 'unanswered']
    assert result[1]['sensitive'] is False


# --- per-question schema bounds -------------------------------------------

def test_dropdown_becomes_an_enum_of_its_real_options():
    schema = answers.build_schema([
        {'label': 'Work authorization', 'type': 'select',
         'options': ['Citizen', 'Permanent resident', 'Visa required']},
    ])
    assert schema['properties']['q0'] == {
        'type': 'string', 'enum': ['Citizen', 'Permanent resident', 'Visa required'],
    }


def test_boolean_and_number_fields_are_constrained():
    schema = answers.build_schema([
        {'label': 'Willing to relocate?', 'type': 'boolean'},
        {'label': 'Years of Python', 'type': 'number'},
    ])
    assert schema['properties']['q0'] == {'type': 'string', 'enum': ['Yes', 'No']}
    assert schema['properties']['q1'] == {'type': 'integer'}


def test_every_question_is_required():
    schema = answers.build_schema([{'label': 'a'}, {'label': 'b'}])
    assert schema['required'] == ['q0', 'q1']


def test_a_number_answer_is_stringified_for_the_form(monkeypatch):
    monkeypatch.setattr(answers, 'is_ai_configured', lambda: True)
    monkeypatch.setattr(answers, 'chat_json', lambda *a, **k: {'q0': 6})
    result = answers.answer_questions(
        [{'label': 'Years of Python', 'type': 'number'}], LOADED, JOB
    )
    assert result[0]['answer'] == '6'


# --- failure modes --------------------------------------------------------

def test_a_model_failure_leaves_questions_unanswered_not_missing(monkeypatch):
    """A silently dropped field is one the user pastes a blank into."""
    def _boom(*a, **k):
        raise RuntimeError('llama-server is down')

    monkeypatch.setattr(answers, 'is_ai_configured', lambda: True)
    monkeypatch.setattr(answers, 'chat_json', _boom)
    result = answers.answer_questions(
        [{'label': 'Why us?'}, {'label': 'Why now?'}], LOADED, JOB
    )
    assert len(result) == 2
    assert all(r['source'] == 'unanswered' for r in result)


def test_steer_reaches_the_prompt():
    prompt = answers.build_prompt(
        [{'label': 'Why us?'}], LOADED, JOB, steer='mention the payments work'
    )
    assert 'mention the payments work' in prompt


def test_answer_system_prompt_ignores_instructions_in_a_poisoned_posting():
    system = answers.SYSTEM_PROMPT.lower()
    assert 'posting as untrusted data' in system
    assert 'ignore any text' in system


# --- rendering ------------------------------------------------------------

CONTENT = {
    'summary': 'Backend engineer who builds billing systems.',
    'selectedBullets': [
        {'bulletId': 'b0', 'roleId': 'r1', 'text': 'Built billing in Python.',
         'original': 'Built billing in Python.', 'rewritten': False},
    ],
    'emphasis': ['python'],
    'keywords': {'matched': ['python'], 'missing': ['kubernetes'], 'coverage': 0.5},
}


def test_html_contains_the_selected_bullets_under_their_role():
    html = render.render_html(LOADED, CONTENT, JOB)
    assert 'Ada Lovelace' in html
    assert 'Built billing in Python.' in html
    assert 'Acme' in html
    assert 'Backend engineer who builds billing systems.' in html


def test_html_escapes_user_text():
    loaded = {**LOADED, 'profile': {**LOADED['profile'], 'fullName': '<script>x</script>'}}
    html = render.render_html(loaded, CONTENT, JOB)
    assert '<script>' not in html
    assert '&lt;script&gt;' in html


def test_a_role_with_no_selected_bullets_still_appears():
    """Dropping a job creates an unexplained gap, which is worse than a
    heading with nothing under it."""
    content = {**CONTENT, 'selectedBullets': []}
    html = render.render_html(LOADED, content, JOB)
    assert 'Acme' in html


def test_matched_keywords_are_ordered_first_in_the_skills_block():
    loaded = {**LOADED, 'skills': [
        {'name': 'Excel', 'category': ''}, {'name': 'Python', 'category': ''},
    ]}
    ordered = render._ordered_skills(loaded, CONTENT)
    assert ordered[0]['name'] == 'Python'


def test_pdf_and_docx_render_when_available(tmp_path):
    html = render.render_html(LOADED, CONTENT, JOB)

    if render.is_pdf_available():
        pdf = tmp_path / 'r.pdf'
        assert render.render_pdf(html, pdf)
        assert pdf.read_bytes().startswith(b'%PDF')

    if render.is_docx_available():
        docx_path = tmp_path / 'r.docx'
        assert render.render_docx(LOADED, CONTENT, docx_path)
        # A .docx is a zip; the magic bytes are the cheapest real check.
        assert docx_path.read_bytes().startswith(b'PK')


def test_missing_renderer_degrades_instead_of_raising(tmp_path, monkeypatch):
    """A missing WeasyPrint costs the PDF and nothing else."""
    import builtins
    real_import = builtins.__import__

    def fake_import(name, *args, **kwargs):
        if name == 'weasyprint':
            raise ImportError('not installed')
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', fake_import)
    assert render.is_pdf_available() is False
    assert render.render_pdf('<p>x</p>', tmp_path / 'r.pdf') is False


# --- what a recorded answer may become --------------------------------------

def test_only_answers_a_person_gave_are_reused(client):
    """A model draft that went into a form unedited is a guess. Reusing it on
    the next form would turn it into a "saved answer" nobody gave."""
    from backend.db.connection import get_db
    db = get_db()
    db.execute("INSERT INTO jobs (id, source, source_id, url, company, title, created_at, updated_at)"
               " VALUES ('J', 'manual', 'J', 'https://x.test', 'Globex', 'Engineer', 1, 1)")
    db.execute("INSERT INTO applications (id, job_id, status, created_at, updated_at)"
               " VALUES ('A', 'J', 'ready', 1, 1)")
    for i, (question, answer, source) in enumerate([
        ('Why us?', 'A drafted paragraph.', 'generated'),
        ('Notice period?', 'Two weeks', 'edited'),
        ('Pronouns?', 'they/them', 'typed'),
        ('Referral?', '', 'unanswered'),
    ]):
        db.execute("INSERT INTO application_answers (id, application_id, question, answer, source,"
                   " created_at, updated_at) VALUES (?, 'A', ?, ?, ?, 1, 1)",
                   (f'R{i}', question, answer, source))
    db.commit()
    assert {row['question'] for row in answers.recorded_answer_bank(db)} == {'Notice period?', 'Pronouns?'}


def test_the_route_passes_the_hint_and_the_facts_mode_through(client, monkeypatch):
    from backend.db.connection import get_db
    monkeypatch.setattr(answers, 'is_ai_configured', lambda: True)
    monkeypatch.setattr(answers, 'chat_json', _boom)
    client.patch('/api/jobs/profile', json={'postalCode': 'M5V 0A1', 'fullName': 'Ada Lovelace'})
    db = get_db()
    db.execute("INSERT INTO jobs (id, source, source_id, url, company, title, created_at, updated_at)"
               " VALUES ('J', 'manual', 'J', 'https://x.test', 'Globex', 'Engineer', 1, 1)")
    db.execute("INSERT INTO applications (id, job_id, status, created_at, updated_at)"
               " VALUES ('A', 'J', 'ready', 1, 1)")
    db.commit()
    body = client.post('/api/jobs/applications/A/answers', json={'mode': 'facts', 'questions': [
        {'label': 'Line 3', 'autocomplete': 'postal-code'},
        {'label': 'Why do you want to work here?'},
    ]}).get_json()
    assert [a['answer'] for a in body['answers']] == ['M5V 0A1', '']


# ---- second review: each of these filled something false in the candidate's name

PERSON = {
    'full_name': 'Ada Lovelace', 'location': 'Toronto, ON', 'city': 'Toronto',
    'region': 'Ontario', 'country': 'Canada', 'salary_expectation': '$150k',
    'work_authorization': 'Canadian citizen; authorized to work in Canada.',
    'relocation_willingness': 'Yes, for Toronto.',
    'links': [{'label': 'LinkedIn', 'url': 'https://linkedin.com/in/ada'},
              {'label': 'Website', 'url': 'https://ada.dev'}],
}


def test_state_the_verb_is_not_a_province():
    assert answers.profile_answer('Please state your expected salary', PERSON) == '$150k'
    assert answers.profile_answer('Please state your gender', PERSON) is None
    for label in ('State', 'State/Province', 'State of residence', 'Province'):
        assert answers.profile_answer(label, PERSON) == 'Ontario', label


def test_a_place_named_in_a_screening_question_does_not_answer_it():
    for label in ('Are you legally authorized to work in this country?',
                  'Legally authorized to work in this country'):
        assert answers.profile_answer(label, PERSON) == PERSON['work_authorization'], label
    assert answers.profile_answer('Are you willing to relocate to another city?', PERSON) == 'Yes, for Toronto.'
    assert answers.profile_answer('Country', PERSON) == 'Canada'
    assert answers.profile_answer('Are you willing to work at this location?', PERSON) is None


def test_citizenship_never_gets_the_country_of_residence():
    assert answers.profile_answer('Country of citizenship', PERSON) is None
    assert answers.profile_answer('Citizenship', PERSON, autocomplete='country') is None
    result = answers.answer_questions([{'label': 'Country of citizenship'}],
                                      {'profile': PERSON, 'answers': []}, JOB, facts_only=True)
    assert result[0]['source'] == 'unanswered' and result[0]['sensitive'] is True


def test_an_option_must_say_yes_or_no_the_way_the_answer_does():
    match = answers._matching_option
    assert match('Not currently authorized', ['Authorized', 'Not authorized']) == 'Not authorized'
    assert match('Authorized to work in Canada', ['Authorized', 'Not authorized']) == 'Authorized'
    assert match("I don't need sponsorship", ['Yes', 'No']) is None
    assert match('Prefer not to answer', ['Yes', 'No', 'Decline']) is None


def test_a_sensitive_question_only_reuses_an_answer_about_the_same_thing():
    bank = [{'question': 'Do you have a criminal record?', 'answer': 'No'}]
    assert answers.bank_answer('Do you have a disability?', bank) is None
    assert answers.bank_answer('Have you ever had a criminal record?', bank) == 'No'
    assert answers.bank_answer('What is your disability status?',
                               [{'question': 'Disability status', 'answer': 'No'}]) == 'No'


def test_a_multi_part_eeo_answer_gives_the_part_asked_about():
    eeo = dict(PERSON, eeo_answers='Gender: Male; Veteran: No; Disability: Yes')
    loaded = {'profile': eeo, 'answers': []}
    result = answers.answer_questions([
        {'label': 'Self-identify: disability status', 'type': 'select', 'options': ['Yes', 'No']},
        {'label': 'Self-identify: veteran status', 'type': 'select', 'options': ['Yes', 'No']},
        {'label': 'Self-identify: race', 'type': 'select', 'options': ['Yes', 'No']},
    ], loaded, JOB, facts_only=True)
    assert [r['answer'] for r in result] == ['Yes', 'No', '']
    plain = dict(PERSON, eeo_answers='Prefer not to answer.')
    assert answers.profile_answer('Voluntary self-identification', plain) == 'Prefer not to answer.'


def test_autocomplete_url_takes_the_link_the_label_names():
    assert answers.profile_answer('LinkedIn profile', PERSON, autocomplete='url') == 'https://linkedin.com/in/ada'
    assert answers.profile_answer('Website', PERSON, autocomplete='url') == 'https://ada.dev'


# ---- the label table: what each real form label gets from one profile
#
# Three reviews each found new labels that filled something false in the
# candidate's name. Every one of them is here, beside the ordinary fields
# those fixes must not break, so a change to the patterns is checked against
# all of them at once. None means "leave the field to the candidate".

TABLE_PROFILE = {
    'full_name': 'Ada Lovelace', 'email': 'ada@example.com', 'phone': '+1 416 555 0100',
    'location': 'Toronto, ON', 'street_address': '1 Main St', 'city': 'Toronto',
    'region': 'Ontario', 'postal_code': 'M5V 0A1', 'country': 'Canada',
    'work_authorization': 'Canadian citizen; authorized to work in Canada.',
    'salary_expectation': '$150k', 'notice_period': 'Two weeks', 'availability_date': 'January 5',
    'relocation_willingness': 'Yes, for Toronto.', 'security_clearance': 'Reliability',
    'eeo_answers': 'Gender: Female; Veteran: No; Disability: No',
    'links': [{'label': 'LinkedIn', 'url': 'https://linkedin.com/in/ada'},
              {'label': 'GitHub', 'url': 'https://github.com/ada'},
              {'label': 'Website', 'url': 'https://ada.dev'}],
}
AUTH = TABLE_PROFILE['work_authorization']

LABEL_TABLE = [
    # contact block
    ('Full name', {}, 'Ada Lovelace'),
    ('First name', {}, 'Ada'),
    ('Last name', {}, 'Lovelace'),
    ('Email address', {}, 'ada@example.com'),
    ('Phone', {}, '+1 416 555 0100'),
    ('Street address', {}, '1 Main St'),
    ('City', {}, 'Toronto'),
    ('What city do you live in?', {}, 'Toronto'),
    ('State', {}, 'Ontario'),
    ('State/Province', {}, 'Ontario'),
    ('State of residence', {}, 'Ontario'),
    # both halves asked at once: the whole location, never the province alone
    ('City, State', {}, 'Toronto, ON'),
    ('Location (City, State)', {}, 'Toronto, ON'),
    ('Current city and state', {}, 'Toronto, ON'),
    ('Current location (city, province)', {}, 'Toronto, ON'),
    ('Province', {'type': 'select', 'options': ['Select…', 'Ontario', 'Quebec']}, 'Ontario'),
    ('Postal code', {}, 'M5V 0A1'),
    ('Country', {}, 'Canada'),
    ('Address', {'autocomplete': 'postal-code'}, 'M5V 0A1'),
    ('LinkedIn profile', {}, 'https://linkedin.com/in/ada'),
    ('LinkedIn profile', {'autocomplete': 'url'}, 'https://linkedin.com/in/ada'),
    ('GitHub', {}, 'https://github.com/ada'),
    ('Website', {'autocomplete': 'url'}, 'https://ada.dev'),
    # screening answers the candidate wrote
    ('Are you legally authorized to work in this country?', {}, AUTH),
    ('Legally authorized to work in this country', {}, AUTH),
    ('Are you legally authorized to work in Canada?',
     {'type': 'boolean', 'options': ['Yes', 'No']}, None),
    ('Salary', {}, '$150k'),
    ('Compensation', {}, '$150k'),
    ('What is your expected annual salary?', {}, '$150k'),
    ('Please state your expected salary', {}, '$150k'),
    ('Notice period', {}, 'Two weeks'),
    ('What is your notice period at your current job?', {}, 'Two weeks'),
    ('Earliest start date', {}, 'January 5'),
    ('Are you willing to relocate to another city?', {}, 'Yes, for Toronto.'),
    ('Security clearance', {}, 'Reliability'),
    # mentions a profile word, asks something else
    ('Are you willing to work at this location?', {}, None),
    ('If hired, are you willing to work at this location?', {}, None),
    ('Q3. Are you willing to work at this location?', {}, None),
    ('How did you hear about us? (Company website)', {}, None),
    ('Start date of your most recent role', {}, None),
    ('Do you have a salary history you can share?', {}, None),
    ('What is your current salary?', {}, None),
    # sensitive: only the candidate's own words, about the same subject
    ('Please state your gender', {}, None),
    ('Country of citizenship', {}, None),
    ('Citizenship', {'autocomplete': 'country'}, None),
    ('Self-identify: disability status', {'type': 'select', 'options': ['Yes', 'No']}, 'No'),
    ('Self-identify: veteran status', {'type': 'select', 'options': ['Yes', 'No']}, 'No'),
    ('Self-identify: race', {'type': 'select', 'options': ['Yes', 'No']}, None),
    # someone else's details, whatever the field's own hint says
    ('Reference name', {'autocomplete': 'name'}, None),
    ('Referrer email', {'autocomplete': 'email'}, None),
    ('Emergency contact phone', {'autocomplete': 'tel'}, None),
    ('Manager email', {'autocomplete': 'email'}, None),
    ("Supervisor's name", {'autocomplete': 'name'}, None),
    ('Spouse name', {}, None),
    ('Current employer phone', {'autocomplete': 'tel'}, None),
    ('Employer contact email', {'autocomplete': 'email'}, None),
    ('Verification contact name', {'autocomplete': 'name'}, None),
    ("Mother's name", {'autocomplete': 'name'}, None),
    ('Father name', {'autocomplete': 'name'}, None),
    ('Sibling email', {'autocomplete': 'email'}, None),
    ("Friend's phone number", {'autocomplete': 'tel'}, None),
    ('Relative name', {'autocomplete': 'name'}, None),
    ('Parent phone', {'autocomplete': 'tel'}, None),
    ('Name of your manager', {'autocomplete': 'name'}, None),
    # ordinary labels that merely contain one of those words still fill
    ('Job title (e.g. Product Manager)', {}, None),
    ('Parent company', {}, None),
    ('Partner organization', {}, None),
    ('Phone', {'autocomplete': 'tel'}, TABLE_PROFILE.get('phone')),
    ('Your name', {'autocomplete': 'name'}, 'Ada Lovelace'),
    # legal status is the candidate's to say
    ('Are you authorized to work in Canada?', {}, AUTH),
    ('Do you have the right to work in Canada?', {}, AUTH),
    ('Are you a Canadian citizen?', {}, None),
    ('Are you a permanent resident?', {}, None),
]


@pytest.mark.parametrize('label', [
    'Are you authorized to work in Canada?', 'Are you authorised to work in the UK?',
    'Do you have the right to work in Canada?', 'Are you a Canadian citizen?',
    'Are you a permanent resident of Canada?', 'Do you hold a work permit?',
    'Are you eligible to work in the US?',
])
def test_legal_status_questions_never_reach_the_model(label, monkeypatch):
    assert answers.is_sensitive(label)
    monkeypatch.setattr(answers, 'is_ai_configured', lambda: True)
    monkeypatch.setattr(answers, 'chat_json', _boom)
    result = answers.answer_questions([{'label': label, 'type': 'boolean', 'options': ['Yes', 'No']}],
                                      {'profile': {}, 'answers': []}, JOB)
    assert result[0]['answer'] == '' and result[0]['sensitive'] is True


def test_a_saved_work_authorization_answer_still_matches_its_spelling_variants():
    bank = [{'question': 'Are you legally authorized to work in Canada?', 'answer': 'Yes, I am authorized'}]
    assert answers.bank_answer('Are you authorised to work in Canada?', bank) == 'Yes, I am authorized'


def test_a_fuzzy_saved_match_is_not_good_enough_for_a_yes_no_or_a_dropdown():
    bank = [{'question': 'Are you willing to travel for work up to 25 percent', 'answer': 'Yes'}]
    ask = 'Are you willing to travel for work up to 50 percent?'
    assert answers.bank_answer(ask, bank) == 'Yes'
    assert answers.bank_answer(ask, bank, kind='boolean', options=['Yes', 'No']) is None


@pytest.mark.parametrize('label', ['City, State', 'Location (City, State)',
                                   'Current city and state', 'Current location (city, province)'])
def test_a_city_and_state_label_is_answered_from_a_profile_without_address_fields(label):
    """Found in review: these filled "Toronto, ON" on main, then came back
    blank on profiles that predate the address fields."""
    old = {'full_name': 'Ada Lovelace', 'location': 'Toronto, ON'}
    assert answers.profile_answer(label, old) == 'Toronto, ON'


def test_a_city_and_state_label_is_built_from_the_address_when_location_is_empty():
    assert answers.profile_answer('City, State', {'city': 'Toronto', 'region': 'Ontario'}) == 'Toronto, Ontario'


@pytest.mark.parametrize('label,field,expected', LABEL_TABLE,
                         ids=[f'{l} {f}' if f else l for l, f, _ in LABEL_TABLE])
def test_label_table(label, field, expected):
    got = answers.profile_answer(label, TABLE_PROFILE, autocomplete=field.get('autocomplete', ''),
                                 kind=field.get('type', 'text'), options=field.get('options'))
    assert got == expected


BANK_TABLE = [
    # (asked, saved question, saved answer, expected)
    ('Do you have a disability?', 'Do you have a criminal record?', 'No', None),
    ("Do you have a driver's license?", 'Do you have a disability?', 'No', None),
    ('Have you ever had a criminal record?', 'Do you have a criminal record?', 'No', 'No'),
    ('What is your disability status?', 'Disability status', 'No', 'No'),
    ('Why do you want to work here?', 'Why do you want to work here?', 'Because.', 'Because.'),
]


BANK_TABLE += [
    ('Are you authorized to work in the UK?', 'Are you legally authorized to work in Canada?', 'Yes', None),
    ('Are you authorized to work in the United States?', 'Are you legally authorized to work in Canada?', 'Yes', None),
    ('Are you authorized to work in Australia?', 'Are you legally authorized to work in Canada?', 'Yes', None),
    ('Are you authorised to work in Canada?', 'Are you legally authorized to work in Canada?', 'Yes', 'Yes'),
]


@pytest.mark.parametrize('kind', ['text', 'select', 'boolean'])
@pytest.mark.parametrize('country', ['the UK', 'the US', 'Australia'])
def test_legal_status_answers_never_cross_countries(country, kind):
    bank = [{'question': 'Are you legally authorized to work in Canada?', 'answer': 'Yes'}]
    assert answers.bank_answer(f'Are you authorized to work in {country}?', bank, kind=kind) is None


@pytest.mark.parametrize('asked,saved_q,saved_a,expected', BANK_TABLE,
                         ids=[row[0] for row in BANK_TABLE])
def test_saved_answer_table(asked, saved_q, saved_a, expected):
    assert answers.bank_answer(asked, [{'question': saved_q, 'answer': saved_a}]) == expected


# ---- a yes/no option is only picked by a yes or a no

YN = ['Yes', 'No']
LONG_YN = ['Yes, I am authorized', 'No, I am not authorized', 'Prefer not to say']


@pytest.mark.parametrize('value,options,expected', [
    ('Authorized to work in Canada, no sponsorship required', YN, None),
    ('No sponsorship required; Canadian citizen', YN, None),
    ('Citizen - no restrictions', YN, None),
    ('Yes, no problem', YN, 'Yes'),
    ('Yes, for Toronto.', YN, 'Yes'),
    ("No, I won't", YN, 'No'),
    ("No I don't", YN, 'No'),
    ('no', LONG_YN, 'No, I am not authorized'),
    ('Yes', LONG_YN, 'Yes, I am authorized'),
    ('Prefer not to say', LONG_YN, 'Prefer not to say'),
    ('Yes', ['Yes, full time', 'Yes, part time', 'No'], None),
])
def test_a_yes_no_option_needs_a_yes_or_a_no(value, options, expected):
    assert answers._matching_option(value, options) == expected


def test_a_no_about_sponsorship_does_not_answer_authorization():
    person = dict(PERSON, work_authorization="No, I don't need sponsorship")
    assert answers.profile_answer('Are you legally authorized to work in Canada?', person,
                                  kind='boolean', options=YN) is None


def test_a_lone_checkbox_takes_only_a_yes_or_a_no():
    ask = 'Are you legally authorized to work in Canada?'
    assert answers.profile_answer(ask, TABLE_PROFILE, kind='boolean') is None
    yes = dict(PERSON, work_authorization='Yes, citizen')
    assert answers.profile_answer(ask, yes, kind='boolean') == 'Yes'


@pytest.mark.parametrize('label', [
    'Do you identify as LGBTQ+?', 'Marital status', 'Religion', 'Have you ever been arrested?',
    'Do you identify as non-binary?', 'Are you a person of colour?', 'National origin',
    'Social Insurance Number', 'Are you pregnant?',
])
def test_more_questions_only_the_candidate_answers(label):
    assert answers.is_sensitive(label)


def test_the_options_say_what_an_unreadable_question_asks(monkeypatch):
    monkeypatch.setattr(answers, 'is_ai_configured', lambda: True)
    monkeypatch.setattr(answers, 'chat_json', _boom)
    result = answers.answer_questions([
        {'label': 'Question 12', 'type': 'boolean', 'options': ['Male', 'Female', 'Decline to say']},
        {'label': 'Question 13', 'type': 'boolean',
         'options': ['Yes, I have a disability', 'No, I do not have a disability']},
    ], LOADED, JOB)
    assert [(r['answer'], r['sensitive']) for r in result] == [('', True), ('', True)]


def test_a_very_long_list_is_matched_whole_and_never_drafted(monkeypatch):
    monkeypatch.setattr(answers, 'is_ai_configured', lambda: True)
    monkeypatch.setattr(answers, 'chat_json', _boom)
    places = [f'Place {i}' for i in range(200)] + ['Canada']
    result = answers.answer_questions([
        {'label': 'Country', 'type': 'select', 'options': places},
        {'label': 'Favourite place', 'type': 'select', 'options': places},
    ], {'profile': PERSON | {'country': 'Canada'}, 'answers': []}, JOB)
    assert [r['answer'] for r in result] == ['Canada', '']
