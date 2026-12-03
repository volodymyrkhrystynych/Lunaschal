"""Importing the Celestial Grimoire compendium: reading the sheet's own
layout, the fetch guard, the import route and the split Grimoire payload."""
import io
import time
import zipfile
from xml.sax.saxutils import escape

import pytest

from backend.db.connection import get_db
from backend.writing import grimoire_import

pytestmark = pytest.mark.usefixtures('client')

HEADER = {'A': '0', 'C': 'CP Cost', 'D': 'Name', 'E': 'Jumpdoc', 'F': 'Chapter', 'G': 'Description'}


def _xlsx(sheets: dict[str, list[dict[str, str]]]) -> bytes:
    """A minimal workbook laid out like the compendium export: inline strings,
    one rels entry per sheet."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, 'w') as z:
        ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
        rns = 'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
        entries, rels = [], []
        for i, (name, rows) in enumerate(sheets.items(), 1):
            entries.append(f'<sheet name="{escape(name)}" sheetId="{i}" r:id="rId{i}"/>')
            rels.append(f'<Relationship Id="rId{i}" Target="worksheets/sheet{i}.xml" Type="x"/>')
            body = ''.join(
                f'<row r="{n}">' + ''.join(
                    f'<c r="{col}{n}" t="inlineStr"><is><t>{escape(text)}</t></is></c>'
                    for col, text in cells.items()) + '</row>'
                for n, cells in enumerate(rows, 1))
            z.writestr(f'xl/worksheets/sheet{i}.xml', f'<worksheet {ns}><sheetData>{body}</sheetData></worksheet>')
        z.writestr('xl/workbook.xml', f'<workbook {ns} {rns}><sheets>{"".join(entries)}</sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels',
                   f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                   f'{"".join(rels)}</Relationships>')
    return buf.getvalue()


def _perk(cost, name, jumpdoc, chapter, text):
    return {'C': cost, 'D': name, 'E': jumpdoc, 'F': chapter, 'G': text}


COMPENDIUM = {
    'Front Cover': [{'B': 'Sheets'}, {'B': 'Chapter 1: Benevolence'}, {'B': 'Chapter 2: Destruction'}],
    'Chapter 1 Benevolence': [
        HEADER,
        _perk('Free', 'Barriers and Shields', 'Lyrical Nanoha', 'Benevolence', 'A shield.'),
        _perk('50.0', 'Heart Container', 'Hyrule Warriors', 'Benevolence', 'More life.'),
        _perk('400 CP', 'Healer', 'Terraria', 'Benevolence', 'Mends.'),
        _perk('300\u00ad', 'That Who Records\u200b', 'Lore Sheet', 'Benevolence\ufeff', 'Writes.'),
        {'A': '4.0'},
        {'C': 'Purchased Perks'},
        _perk('100.0', 'Already Bought', 'Somewhere', 'Benevolence', 'Bought in a copy.'),
    ],
    'Chapter 2 Destruction': [HEADER, _perk('600.0', 'Explosion', 'Konosuba', 'Destruction', 'Boom.')],
    # Neither is in the Front Cover's roll pool.
    'Chapter 0 Template': [HEADER, _perk('0.0', 'Perk Name', 'Template', 'Chapter', 'Template.')],
    'Chapter 14 Legacy': [HEADER, _perk('100.0', 'Old Healer', 'Terraria', 'Benevolence', 'Old.')],
}


def _project():
    now = int(time.time())
    get_db().execute('INSERT INTO writing_projects(id, title, created_at, updated_at) VALUES (?,?,?,?)',
                     ('p1', 'The Salt Roads', now, now))
    get_db().commit()


def test_reads_the_roll_pool_the_front_cover_names():
    entries = grimoire_import.parse_workbook(_xlsx(COMPENDIUM))
    assert [(e['name'], e['domain'], e['cost']) for e in entries] == [
        ('Barriers and Shields', 'Benevolence', 0),
        ('Heart Container', 'Benevolence', 50),
        ('Healer', 'Benevolence', 400),
        ('That Who Records', 'Benevolence', 300),
        ('Explosion', 'Destruction', 600),
    ]
    assert entries[0]['description'] == 'From Lyrical Nanoha.\n\nA shield.'


def test_without_an_index_every_numbered_chapter_counts_but_the_template():
    sheets = {k: v for k, v in COMPENDIUM.items() if k != 'Front Cover'}
    names = {e['name'] for e in grimoire_import.parse_workbook(_xlsx(sheets))}
    assert 'Perk Name' not in names and {'Explosion', 'Old Healer'} <= names


def test_a_sheet_with_no_perks_is_refused():
    with pytest.raises(grimoire_import.GrimoireImportError, match='No perks'):
        grimoire_import.parse_workbook(_xlsx({'Sheet1': [{'A': 'hello'}]}))
    with pytest.raises(grimoire_import.GrimoireImportError, match='not a spreadsheet'):
        grimoire_import.parse_workbook(b'<html>sign in</html>')


@pytest.mark.parametrize('url', [
    'https://example.com/spreadsheets/d/1wTlbwB1o3STt2TKzc5UbytCarS52hxXICYrRN6f2YLA/edit',
    'https://docs.google.com/document/d/1wTlbwB1o3STt2TKzc5UbytCarS52hxXICYrRN6f2YLA/edit',
    'file:///etc/passwd',
])
def test_only_google_sheets_links_are_fetched(url):
    with pytest.raises(grimoire_import.GrimoireImportError):
        grimoire_import.export_url(url)


def test_a_sheet_link_becomes_its_xlsx_export():
    assert grimoire_import.export_url(None) == (
        'https://docs.google.com/spreadsheets/d/1wTlbwB1o3STt2TKzc5UbytCarS52hxXICYrRN6f2YLA'
        '/export?format=xlsx')
    assert grimoire_import.export_url(
        'https://docs.google.com/spreadsheets/d/abcdefghijklmnopqrstuvwxyz/edit?gid=1#gid=1'
    ).endswith('/abcdefghijklmnopqrstuvwxyz/export?format=xlsx')


def test_importing_adds_the_perks_once(client, monkeypatch):
    _project()
    fetched = []
    monkeypatch.setattr(grimoire_import, 'fetch', lambda url: fetched.append(url) or _xlsx(COMPENDIUM))
    client.post('/api/writing/projects/p1/grimoire/entries',
                json={'name': 'Healer', 'domain': 'Benevolence', 'cost': 7, 'description': 'Mine.'})

    resp = client.post('/api/writing/projects/p1/grimoire/import', json={})
    assert resp.status_code == 201
    assert resp.get_json() == {'added': 4, 'skipped': 1, 'total': 5}
    assert fetched == [None]

    # A second import adds nothing, and the author's own Healer is untouched.
    assert client.post('/api/writing/projects/p1/grimoire/import', json={}).get_json()['added'] == 0
    entries = client.get('/api/writing/projects/p1/grimoire/entries').get_json()['entries']
    assert [e['name'] for e in entries] == ['Healer', 'Barriers and Shields', 'Heart Container',
                                            'That Who Records', 'Explosion']
    assert entries[0]['cost'] == 7


def test_the_grimoire_state_carries_domains_not_entries(client, monkeypatch):
    _project()
    monkeypatch.setattr(grimoire_import, 'fetch', lambda url: _xlsx(COMPENDIUM))
    client.post('/api/writing/projects/p1/grimoire/import', json={})
    state = client.get('/api/writing/projects/p1/grimoire').get_json()
    assert 'entries' not in state
    assert state['entryCount'] == 5
    assert state['domains'] == [{'name': 'Benevolence', 'count': 4}, {'name': 'Destruction', 'count': 1}]
    assert 'DeAD Scholar' in state['importCredit']


def test_an_import_that_fails_says_why(client, monkeypatch):
    _project()

    def refuse(url):
        raise grimoire_import.GrimoireImportError('Google refused the sheet')

    monkeypatch.setattr(grimoire_import, 'fetch', refuse)
    resp = client.post('/api/writing/projects/p1/grimoire/import', json={})
    assert resp.status_code == 400 and 'refused' in resp.get_json()['error']
    resp = client.post('/api/writing/projects/p1/grimoire/import',
                       json={'url': 'https://example.com/x'})
    assert resp.status_code == 400
    assert client.post('/api/writing/projects/nope/grimoire/import', json={}).status_code == 404


def test_a_long_imported_description_survives_an_edit(client):
    _project()
    long = 'x' * 20_000
    entry = client.post('/api/writing/projects/p1/grimoire/entries',
                        json={'name': 'Long', 'cost': 1, 'description': long}).get_json()
    assert len(entry['description']) == 20_000
    edited = client.patch(f'/api/writing/projects/p1/grimoire/entries/{entry["id"]}',
                          json={'description': long + 'y'}).get_json()
    assert len(edited['description']) == 20_001
