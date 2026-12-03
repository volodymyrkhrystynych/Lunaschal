"""Load the Celestial Grimoire compendium into a book's Grimoire list.

The compendium is a public Google Sheet ("Celestial Grimoire: A Complete
Compendium, Second Edition", by DeAD Scholar / Broovian, from Rexheller's
original documents). Unlike the Chaos Gacha's lists it carries no licence, so
it is not vendored: it is fetched when the author asks, from the default sheet
or from their own copy of it, and becomes ordinary `writing_grimoire_entries`
rows they can then edit or delete.

The sheet's layout is what its own roller script reads: a "Front Cover" index
names the chapter sheets in the roll pool ("Chapter 1: Benevolence"), and each
chapter sheet has a header row (CP Cost / Name / Jumpdoc / Chapter /
Description) followed by the perks, then a "Purchased Perks" bar below which a
copy's bought perks live. The workbook is read as .xlsx with the standard
library — zipfile and ElementTree — so this needs no spreadsheet dependency.
"""
import io
import re
import time
import zipfile
import xml.etree.ElementTree as ET
from urllib.parse import urljoin, urlparse

import requests
from ulid import ULID

DEFAULT_SHEET_URL = ('https://docs.google.com/spreadsheets/d/'
                     '1wTlbwB1o3STt2TKzc5UbytCarS52hxXICYrRN6f2YLA/edit')
CREDIT = ('Celestial Grimoire: A Complete Compendium, Second Edition — sheet by '
          'DeAD Scholar (Broovian), from the original documents by Rexheller.')

FETCH_TIMEOUT = 60
MAX_BYTES = 40 * 1024 * 1024
MAX_REDIRECTS = 5
MAX_DESCRIPTION = 40_000

_SHEET_ID = re.compile(r'^/spreadsheets/d/([A-Za-z0-9_-]{20,})')
_NS = {'m': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main',
       'r': 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'}
_T = '{%s}t' % _NS['m']


class GrimoireImportError(ValueError):
    """An import that cannot be made. The message is shown to the author."""


def export_url(url: str | None) -> str:
    """The .xlsx export of a Google Sheet link (the default compendium when
    none is given). Only docs.google.com sheets are accepted."""
    parsed = urlparse((url or DEFAULT_SHEET_URL).strip())
    match = _SHEET_ID.match(parsed.path)
    if parsed.scheme not in ('http', 'https') or parsed.hostname != 'docs.google.com' or not match:
        raise GrimoireImportError('Paste a docs.google.com/spreadsheets link')
    return f'https://docs.google.com/spreadsheets/d/{match.group(1)}/export?format=xlsx'


def fetch(url: str | None) -> bytes:
    """Download the workbook, re-checking every redirect hop (the export
    redirects to googleusercontent.com) and capping the size."""
    from backend.research.web import UnsafeUrl, assert_public_url

    target = export_url(url)
    for _ in range(MAX_REDIRECTS + 1):
        try:
            assert_public_url(target)
        except UnsafeUrl as e:
            raise GrimoireImportError(str(e)) from e
        try:
            resp = requests.get(target, stream=True, timeout=FETCH_TIMEOUT, allow_redirects=False)
        except requests.RequestException as e:
            raise GrimoireImportError(f'Could not reach Google Sheets: {e}') from e
        with resp:
            if resp.status_code in (301, 302, 303, 307, 308):
                location = resp.headers.get('Location')
                if not location:
                    raise GrimoireImportError('A redirect with nowhere to go')
                target = urljoin(target, location)
                continue
            if resp.status_code in (401, 403, 404):
                raise GrimoireImportError(
                    'Google refused the sheet — share it as "anyone with the link can view"')
            if resp.status_code != 200:
                raise GrimoireImportError(f'Google Sheets answered {resp.status_code}')
            body = bytearray()
            for chunk in resp.iter_content(1 << 16):
                body += chunk
                if len(body) > MAX_BYTES:
                    raise GrimoireImportError('That sheet is too large to import')
            return bytes(body)
    raise GrimoireImportError('Too many redirects')


# --- reading the workbook -----------------------------------------------------

# Zero-width characters the sheet carries at the end of some names ("That Who
# Records\u200b"); `str.strip()` leaves them, and they would split a name from
# the same name typed by hand.
_INVISIBLE = dict.fromkeys(map(ord, '\u200b\u200c\u200d\u2060\ufeff\u00ad'))


def _clean(text: str | None) -> str:
    return (text or '').translate(_INVISIBLE).strip()


def _column(ref: str) -> str:
    return re.match(r'[A-Z]+', ref).group(0)


def _sheets(data: bytes) -> dict[str, list[dict[str, str]]]:
    """Every sheet as rows of {column letter: text}, empty cells left out."""
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        strings = []
        if 'xl/sharedStrings.xml' in z.namelist():
            for si in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('m:si', _NS):
                strings.append(''.join(t.text or '' for t in si.iter(_T)))
        book = ET.fromstring(z.read('xl/workbook.xml'))
        rels = {r.get('Id'): r.get('Target')
                for r in ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
        out = {}
        for sheet in book.find('m:sheets', _NS):
            target = rels[sheet.get('{%s}id' % _NS['r'])].lstrip('/')
            if not target.startswith('xl/'):
                target = f'xl/{target}'
            rows = []
            for row in ET.fromstring(z.read(target)).iter('{%s}row' % _NS['m']):
                cells = {}
                for c in row.findall('m:c', _NS):
                    v = c.find('m:v', _NS)
                    kind = c.get('t')
                    if kind == 's' and v is not None:
                        text = strings[int(v.text)]
                    elif kind == 'inlineStr':
                        text = ''.join(t.text or '' for t in c.iter(_T))
                    else:
                        text = v.text if v is not None else None
                    if text and text.strip():
                        cells[_column(c.get('r'))] = text
                if cells:
                    rows.append(cells)
            out[sheet.get('name')] = rows
        return out
    except (zipfile.BadZipFile, KeyError, ET.ParseError, IndexError, ValueError) as e:
        raise GrimoireImportError('That is not a spreadsheet this can read') from e


def _key(title: str) -> str:
    # Sheet names cannot hold ':' in .xlsx, so the export drops it from
    # "Chapter 1: Benevolence"; compare without punctuation or spacing.
    return re.sub(r'[^a-z0-9]', '', title.lower())


def _cost(text: str | None) -> int | None:
    if text is None:
        return None
    text = _clean(text)
    if text.lower() == 'free':
        return 0
    match = re.match(r'(\d+)', text.replace(',', ''))
    return int(match.group(1)) if match else None


def parse_workbook(data: bytes) -> list[dict]:
    """The perks in the sheet's roll pool, in sheet order, as
    {name, domain, cost, description}. The jumpdoc a perk comes from leads its
    description, since a roll copies the description and that is the only
    place it would survive."""
    sheets = _sheets(data)
    index = [cells.get('B', '') for cells in sheets.get('Front Cover', [])]
    wanted = {_key(t) for t in index if t.strip().lower().startswith('chapter')}
    names = [n for n in sheets if (_key(n) in wanted if wanted else
                                   re.match(r'Chapter [1-9]\d* ', n))]
    entries = []
    for name in names:
        rows = sheets[name]
        header = next((r for r in rows if r.get('D') == 'Name'), None)
        if header is None:
            continue
        domain_default = re.sub(r'^Chapter \d+:?\s*', '', name).strip()
        for cells in rows[rows.index(header) + 1:]:
            if any(v.strip() == 'Purchased Perks' for v in cells.values()):
                break
            title = _clean(cells.get('D'))
            cost = _cost(cells.get('C'))
            if not title or cost is None:
                continue
            text = _clean(cells.get('G'))
            source = _clean(cells.get('E'))
            description = f'From {source}.\n\n{text}' if source and text else (text or source)
            entries.append({
                'name': title[:200],
                'domain': (_clean(cells.get('F')) or domain_default)[:200],
                'cost': cost,
                'description': description[:MAX_DESCRIPTION],
            })
    if not entries:
        raise GrimoireImportError('No perks found — is this the Celestial Grimoire compendium?')
    return entries


def add_entries(db, project_id: str, entries: list[dict]) -> dict:
    """Append what the book does not already have (same name in the same
    domain), so importing twice — or after the sheet gained perks — only adds
    the new ones and never touches an entry the author edited."""
    have = {(r['name'].casefold(), r['domain'].casefold()) for r in db.execute(
        'SELECT name, domain FROM writing_grimoire_entries WHERE project_id=?', (project_id,))}
    position = db.execute('SELECT COALESCE(MAX(position), -1) + 1 FROM writing_grimoire_entries'
                          ' WHERE project_id=?', (project_id,)).fetchone()[0]
    now = int(time.time())
    rows = []
    for e in entries:
        key = (e['name'].casefold(), e['domain'].casefold())
        if key in have:
            continue
        have.add(key)
        rows.append((str(ULID()), project_id, e['name'], e['domain'], e['cost'],
                     e['description'], position + len(rows), now, now))
    db.executemany(
        'INSERT INTO writing_grimoire_entries(id, project_id, name, domain, cost, description,'
        ' position, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?)', rows)
    return {'added': len(rows), 'skipped': len(entries) - len(rows), 'total': len(entries)}
