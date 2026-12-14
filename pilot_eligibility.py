#!/usr/bin/env python3
"""Pilot: how many remote tech jobs can a graduate in a given country actually apply for?

The script collects current postings from two public job APIs (Remotive and Himalayas), merges
duplicates, keeps tech roles, and labels each posting OPEN, CLOSED or UNCLEAR for one country
(Lebanon by default) using simple rules that always record the evidence they used. It is the
first, rule-based baseline for the project's eligibility engine.

Outputs that are safe to share go in results/ (next to this script):
    summary_<date>.md        counts and percentages per source, ready to quote in a report
    pilot_<date>.png         bar chart of the results (only if matplotlib is installed)
    run_log_<date>.txt       what was fetched, when, and any errors
Job data stays in data/, which is not shared, because it belongs to the job boards:
    data/raw/                the day's downloads, cached so the APIs are not called twice
    data/pilot_<date>.csv    every posting with its decision, reason and evidence
    data/spot_check_<date>.csv  a random sample of 50 decisions to check by hand

Usage:
    python pilot_eligibility.py                    # Lebanon, tech jobs only
    python pilot_eligibility.py --all-jobs         # every category, not just tech
    python pilot_eligibility.py --refresh          # ignore today's cached downloads
    python pilot_eligibility.py --score data/spot_check_<date>.csv   # after labelling the sample by hand

Needs Python 3.9+ and nothing else (matplotlib is optional, for the chart).

Data sources, used under their public API terms (keep this attribution in anything you publish):
    Remotive  https://remotive.com  - ask for at most 4 calls a day; jobs are shown 24 hours late.
                                      This script makes ONE call and caches it for the day.
    Himalayas https://himalayas.app - up to 20 jobs per call; this script pauses between calls.
"""
from __future__ import annotations

import argparse
import csv
import html
import json
import logging
import random
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent      # outputs go next to this script, wherever it is started from
REMOTIVE_URL = 'https://remotive.com/api/remote-jobs'
HIMALAYAS_URL = 'https://himalayas.app/jobs/api'
USER_AGENT = 'FinalYearProjectPilot/0.1 (QMUL undergraduate research; low volume)'

# ---------------------------------------------------------------------------------------------
# Country profiles. Add another country by giving its names, the regions that include it, and its
# UTC offsets (both standard and summer time).
# ---------------------------------------------------------------------------------------------
PROFILES = {
    'lebanon': {
        'label': 'Lebanon',
        'names': ['lebanon', 'lebanese', 'beirut'],
        'regions': ['emea', 'mena', 'middle east', 'middle-east', 'western asia', 'west asia', 'levant',
                    'europe, middle east and africa', 'europe middle east africa'],
        'utc': [2.0, 3.0],
        'codes': ['lb'],                 # ISO country code, used in Himalayas' structured locations
    },
}

WORLDWIDE = ['worldwide', 'world wide', 'anywhere', 'global', 'globally', 'any location', 'all countries',
             'all locations', 'remote - anywhere', 'work from anywhere']

# Regions that do NOT include Lebanon (or the chosen country). Used to recognise a closed posting.
EXCLUDING_REGIONS = [
    'usa', 'u.s.', 'us', 'united states', 'america', 'americas', 'north america', 'latam', 'latin america',
    'south america', 'central america', 'caribbean', 'uk', 'u.k.', 'united kingdom', 'great britain', 'britain',
    'england', 'scotland', 'wales', 'europe', 'european union', 'eu', 'eea', 'schengen', 'nordics', 'scandinavia',
    'dach', 'benelux', 'balkans', 'cee', 'eastern europe', 'western europe', 'central europe', 'southern europe',
    'northern europe', 'apac', 'asia pacific', 'asia-pacific', 'oceania', 'anz', 'south asia', 'southeast asia',
    'south east asia', 'east asia', 'africa', 'sub-saharan africa', 'north africa', 'east africa', 'west africa',
    'gcc', 'gulf',
]
AMBIGUOUS_REGIONS = ['asia']   # Lebanon is in western Asia, but "Asia" in job ads usually means APAC

# Single-word country names (word-boundary matching, so "niger" never matches "nigeria")
COUNTRIES_SINGLE = """
afghanistan albania algeria andorra angola antigua argentina armenia australia austria azerbaijan bahamas bahrain
bangladesh barbados belarus belgium belize benin bhutan bolivia bosnia botswana brazil brunei bulgaria burkina
burundi cambodia cameroon canada chad chile china colombia comoros congo croatia cuba cyprus czechia denmark
djibouti dominica ecuador egypt eritrea estonia eswatini ethiopia fiji finland france gabon gambia georgia germany
ghana greece grenada guatemala guinea guyana haiti honduras hungary iceland india indonesia iran iraq ireland israel
italy jamaica japan jordan kazakhstan kenya kiribati korea kosovo ksa kuwait kyrgyzstan laos latvia lesotho liberia
libya liechtenstein lithuania luxembourg madagascar malawi malaysia maldives mali malta mauritania mauritius mexico
moldova monaco mongolia montenegro morocco mozambique myanmar namibia nepal netherlands nicaragua niger nigeria
norway oman pakistan palestine panama paraguay peru philippines poland portugal qatar romania russia rwanda senegal
serbia seychelles singapore slovakia slovenia somalia spain sudan suriname sweden switzerland syria taiwan
tajikistan tanzania thailand togo tonga trinidad tunisia turkey turkiye turkmenistan uae uganda ukraine uruguay
uzbekistan vanuatu venezuela vietnam yemen zambia zimbabwe
"""
COUNTRIES_MULTI = ['costa rica', 'czech republic', 'dominican republic', 'el salvador', 'ivory coast', 'new zealand',
                   'north korea', 'north macedonia', 'papua new guinea', 'puerto rico', 'saudi arabia',
                   'sierra leone', 'south africa', 'south korea', 'south sudan', 'sri lanka',
                   'united arab emirates', 'hong kong']
COUNTRY_NAMES = COUNTRIES_MULTI + COUNTRIES_SINGLE.split()

# Named time zones -> UTC offset (standard time)
TZ_NAMES = {'utc': 0, 'gmt': 0, 'wet': 0, 'bst': 1, 'cet': 1, 'cest': 2, 'eet': 2, 'eest': 3, 'msk': 3,
            'est': -5, 'edt': -4, 'et': -5, 'cst': -6, 'cdt': -5, 'ct': -6, 'mst': -7, 'mdt': -6, 'mt': -7,
            'pst': -8, 'pdt': -7, 'pt': -8, 'ist': 5.5, 'sgt': 8, 'aest': 10, 'jst': 9}

# Phrases in the job text that contradict an "open" location (the hidden restrictions problem)
CONFLICT_PATTERNS = [
    r'authori[sz]ed to work in (?:the )?(?:us|u\.s\.|usa|united states|uk|united kingdom|canada|eu|european union)\b',
    r'(?:must|need to|required to)\s+(?:be\s+)?(?:based|located|living|reside|residing|live)\s+in\s+(?:the\s+)?'
    r'(?:us|u\.s\.|usa|united states|uk|united kingdom|canada|europe|eu|latam|latin america|north america)\b',
    r'right to work in (?:the )?(?:uk|united kingdom|us|usa|united states|eu|europe|canada)\b',
    r'\b(?:us|u\.s\.) citizen(?:s|ship)?\b',
    r'security clearance',
    r'\bw-?2\b',
]

TECH_TITLE = re.compile(
    r'\b(engineer\w*|develop\w*|software|data|devops|sre|machine learning|ml|ai|qa|test\w*|cloud|security|'
    r'back[- ]?end|front[- ]?end|full[- ]?stack|web|mobile|ios|android|python|java\w*|react|node|platform|'
    r'infrastructure|architect|programmer|analyst|it support|sysadmin|database|dba)\b', re.I)
TECH_CATEGORY = re.compile(r'software|devops|sysadmin|data|\bqa\b|engineering|developer|\bit\b|tech|\bai\b|\bml\b|'
                           r'machine learning|security|cloud|infrastructure', re.I)


# ---------------------------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------------------------
def norm(text: str) -> str:
    text = html.unescape(text or '').lower()
    text = text.replace('−', '-').replace('–', '-').replace('—', '-')
    return re.sub(r'\s+', ' ', text).strip()


def strip_html(text: str) -> str:
    return norm(re.sub(r'<[^>]+>', ' ', text or ''))


def has_term(text: str, term: str) -> bool:
    return re.search(r'(?<![a-z])' + re.escape(term) + r'(?![a-z])', text) is not None


def find_terms(text: str, terms) -> list:
    return [t for t in terms if has_term(text, t)]


def parse_offset(token: str):
    token = token.replace(' ', '')
    m = re.fullmatch(r'([+-]?)(\d{1,2})(?:[:.](\d{1,2}))?', token)
    if not m:
        return None
    value = int(m.group(2)) + (int(m.group(3)) / 60 if m.group(3) and len(m.group(3)) == 2 else 0)
    return -value if m.group(1) == '-' else value


def timezone_window(text: str, window: float):
    """Return (low, high, evidence) for the UTC offsets a location text allows, or None."""
    t = norm(text)
    # UTC +/- 4  or  UTC ± 4  -> [-4, 4]
    m = re.search(r'\b(utc|gmt)\s*(?:±|\+/-|\+-)\s*(\d{1,2})\s*(?:h|hours?)?\b', t)
    if m:
        h = float(m.group(2))
        return -h, h, m.group(0)
    # explicit offsets such as UTC-5, GMT+2, UTC+05:30
    offs = [(parse_offset(x[1]), x[0]) for x in re.findall(r'((?:utc|gmt)\s*([+-]\s*\d{1,2}(?:[:.]\d{2})?))', t)]
    offs = [(o, e) for o, e in offs if o is not None]
    # named zones (CET, EST ...), optionally with "+/- 2"
    for name, base in TZ_NAMES.items():
        m = re.search(r'(?<![a-z])' + name + r'(?![a-z])\s*(?:(?:±|\+/-|\+-)\s*(\d{1,2}))?', t)
        if m and name not in ('utc', 'gmt'):
            if m.group(1):
                h = float(m.group(1))
                return base - h, base + h, m.group(0)
            offs.append((float(base), m.group(0)))
    if len(offs) >= 2:
        lo, hi = min(o for o, _ in offs), max(o for o, _ in offs)
        return lo, hi, ' … '.join(e for _, e in offs)
    if len(offs) == 1:
        o, e = offs[0]
        m = re.search(r'(?:±|\+/-|\+-)\s*(\d{1,2})', t)
        h = float(m.group(1)) if m else window
        return o - h, o + h, e + (f' (±{h:g}h)' if not m else f' {m.group(0)}')
    return None


# ---------------------------------------------------------------------------------------------
# the rules
# ---------------------------------------------------------------------------------------------
def classify(location, tz_list, description, profile, window=3.0, structured=False):
    """Decide OPEN / CLOSED / UNCLEAR for one posting. Returns (decision, reason, evidence).

    location     free text (Remotive) or list of place names (Himalayas, structured=True)
    tz_list      list of allowed UTC offsets (Himalayas) or [] (then offsets are read from the text)
    description  job text, used only to catch restrictions that contradict an open location
    """
    names, regions, utc = profile['names'], profile['regions'], profile['utc']

    if structured:
        places = [norm(p) for p in location if norm(p)]
        if not places or any(p in WORLDWIDE for p in places):
            decision, reason, evidence = 'open', 'worldwide', 'no location restriction listed'
        elif any(p in names or p in profile.get('codes', []) for p in places):
            decision, reason, evidence = 'open', 'country', ', '.join(places)
        elif find_terms(', '.join(places), regions):
            decision, reason, evidence = 'open', 'region', ', '.join(places)
        else:
            return 'closed', 'location', ', '.join(places)[:200]
        offsets = [o for o in (to_offset(x) for x in tz_list) if o is not None]
        if offsets:
            if any(abs(o - u) < 0.01 for o in offsets for u in utc):
                return check_conflict('open', 'timezone' if reason == 'worldwide' else reason,
                                      f'UTC offsets allowed: {fmt_offsets(offsets)}', description)
            return 'closed', 'timezone', f'UTC offsets allowed: {fmt_offsets(offsets)}'
        return check_conflict(decision, reason, evidence, description)

    text = norm(location)
    if not text:
        return 'unclear', 'no location given', ''
    # "anywhere in the US" is a restriction, not a worldwide job
    text_for_world = re.sub(r'anywhere in (?!(?:the )?world)(?:the )?', ' in ', text)
    found_world = find_terms(text_for_world, WORLDWIDE)
    found_country = find_terms(text, names)
    found_region = find_terms(text, regions)
    found_excluding = find_terms(text, EXCLUDING_REGIONS) + find_terms(text, COUNTRY_NAMES)
    tz = timezone_window(text, window)

    if found_world or found_country or found_region:
        reason = 'country' if found_country else 'region' if found_region else 'worldwide'
        evidence = (found_country or found_region or found_world)[0]
        if tz and not any(tz[0] <= u <= tz[1] for u in utc):
            return 'closed', 'timezone', f'{tz[2]} (allows UTC{tz[0]:+g} to UTC{tz[1]:+g})'
        return check_conflict('open', reason, evidence, description)
    if found_excluding:
        places = ', '.join(dict.fromkeys(found_excluding))[:200]
        if tz and any(tz[0] <= u <= tz[1] for u in utc):
            return 'unclear', 'location vs time zone', f'{places}; but {tz[2]} covers UTC{tz[0]:+g} to UTC{tz[1]:+g}'
        return 'closed', 'location', places
    if tz:
        if any(tz[0] <= u <= tz[1] for u in utc):
            return check_conflict('open', 'timezone', f'{tz[2]} (allows UTC{tz[0]:+g} to UTC{tz[1]:+g})', description)
        return 'closed', 'timezone', f'{tz[2]} (allows UTC{tz[0]:+g} to UTC{tz[1]:+g})'
    if find_terms(text, AMBIGUOUS_REGIONS):
        return 'unclear', 'ambiguous region', text[:200]
    return 'unclear', 'unrecognised location', text[:200]


def check_conflict(decision, reason, evidence, description):
    text = strip_html(description)
    for pat in CONFLICT_PATTERNS:
        m = re.search(pat, text)
        if m:
            return 'unclear', 'conflicting text', f'location says {evidence!r} but the ad says {m.group(0)!r}'
    return decision, reason, evidence


def to_offset(x):
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, dict):
        x = x.get('name') or x.get('value') or x.get('offset') or ''
    s = norm(str(x))
    if s in TZ_NAMES:
        return float(TZ_NAMES[s])
    if '±' in s or '+/-' in s:          # a window, not one offset: ignore rather than guess
        return None
    m = re.search(r'([+-]?\s*\d{1,2}(?:[:.]\d{2})?)', s.replace('utc', '').replace('gmt', ''))
    return parse_offset(m.group(1)) if m else None


def fmt_offsets(offsets):
    return ', '.join(f'{o:+g}' for o in sorted(set(offsets)))


def place_names(items):
    out = []
    for it in items or []:
        if isinstance(it, dict):
            out.append(it.get('name') or it.get('slug') or it.get('alpha2') or '')
        else:
            out.append(str(it))
    return out


# ---------------------------------------------------------------------------------------------
# collecting
# ---------------------------------------------------------------------------------------------
def get_json(url, log, tries=3, wait=10):
    for attempt in range(1, tries + 1):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT, 'Accept': 'application/json'})
            with urllib.request.urlopen(req, timeout=40) as r:
                return json.loads(r.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            log.warning('HTTP %s for %s (attempt %d)', e.code, url, attempt)
            if e.code not in (429, 500, 502, 503, 504):
                raise
        except (urllib.error.URLError, TimeoutError) as e:
            log.warning('Network error for %s: %s (attempt %d)', url, e, attempt)
        if attempt < tries:
            time.sleep(wait * attempt)
    raise RuntimeError(f'Could not fetch {url}')


def fetch_remotive(raw_dir, today, refresh, log):
    cache = raw_dir / f'remotive_{today}.json'
    if cache.exists() and not refresh:
        log.info('Remotive: using today\'s cached download %s (Remotive asks for at most 4 calls a day)', cache)
        return json.loads(cache.read_text(encoding='utf-8'))
    log.info('Remotive: one request to %s', REMOTIVE_URL)
    data = get_json(REMOTIVE_URL, log, tries=2, wait=40)   # never more than 2 calls a minute
    cache.write_text(json.dumps(data), encoding='utf-8')
    return data


def fetch_himalayas(raw_dir, today, refresh, max_jobs, delay, log):
    cache = raw_dir / f'himalayas_{today}.json'
    if cache.exists() and not refresh:
        log.info('Himalayas: using today\'s cached download %s', cache)
        return json.loads(cache.read_text(encoding='utf-8'))
    jobs, offset, total = [], 0, None
    while offset < max_jobs:
        url = f'{HIMALAYAS_URL}?limit=20&offset={offset}'
        data = get_json(url, log)
        batch = data.get('jobs') or []
        total = data.get('totalCount', total)
        jobs.extend(batch)
        log.info('Himalayas: offset %d -> %d jobs (total available: %s)', offset, len(batch), total)
        if len(batch) < 20 or (total is not None and offset + 20 >= total):
            break
        offset += 20
        time.sleep(delay)
    data = {'jobs': jobs, 'totalCount': total, 'fetchedAt': datetime.now(timezone.utc).isoformat()}
    cache.write_text(json.dumps(data), encoding='utf-8')
    return data


def to_records(remotive, himalayas):
    recs = []
    for j in (remotive or {}).get('jobs', []):
        recs.append({'source': 'Remotive', 'title': j.get('title', ''), 'company': j.get('company_name', ''),
                     'category': j.get('category', ''), 'location': j.get('candidate_required_location', ''),
                     'structured': False, 'tz': [], 'description': j.get('description', ''),
                     'url': j.get('url', ''), 'published': j.get('publication_date', '')})
    for j in (himalayas or {}).get('jobs', []):
        cats = j.get('parentCategories') or j.get('categories') or []
        recs.append({'source': 'Himalayas', 'title': j.get('title', ''), 'company': j.get('companyName', ''),
                     'category': ', '.join(map(str, cats)) if isinstance(cats, list) else str(cats),
                     'location': place_names(j.get('locationRestrictions')), 'structured': True,
                     'tz': j.get('timezoneRestrictions') or [],
                     'description': j.get('description') or j.get('excerpt') or '',
                     'url': j.get('applicationLink') or j.get('guid') or j.get('url') or '',
                     'published': j.get('pubDate', '')})
    return recs


def is_tech(rec):
    """Tech role? The board's own category decides when it has one; otherwise the title decides."""
    category = rec['category'] or ''
    if TECH_CATEGORY.search(category):
        return True
    if category and not re.search(r'\bother', category, re.I):
        return False          # e.g. "Finance / Legal": a "Financial Analyst" there is not a tech role
    return bool(TECH_TITLE.search(rec['title'] or ''))


def dedupe(recs):
    seen, out, dups = set(), [], 0
    for r in recs:
        key = re.sub(r'[^a-z0-9]+', ' ', f"{r['title']} {r['company']}".lower()).strip()
        if key in seen:
            dups += 1
            continue
        seen.add(key)
        out.append(r)
    return out, dups


# ---------------------------------------------------------------------------------------------
# reporting
# ---------------------------------------------------------------------------------------------
ORDER = [('open', 'worldwide'), ('open', 'country'), ('open', 'region'), ('open', 'timezone'),
         ('closed', 'location'), ('closed', 'timezone'), ('unclear', 'conflicting text'),
         ('unclear', 'location vs time zone'),
         ('unclear', 'ambiguous region'), ('unclear', 'unrecognised location'), ('unclear', 'no location given')]


def summarise(rows, country, meta):
    him = f'first {meta["him_fetched"]} jobs' + (f' of {meta["him_total"]}' if meta['him_total'] else '')
    lines = [f'# Pilot: remote tech jobs open to someone in {country}', '',
             f'Run: {meta["run_at"]} · sources: Remotive (one call, shown 24 hours late) and Himalayas '
             f'({him}) · rules version {meta["version"]}', '',
             f'Fetched {meta["fetched"]} postings; kept {meta["kept"]} tech postings after removing '
             f'{meta["dups"]} duplicates' + ('' if meta['tech_only'] else ' (all categories kept)') + '.', '']
    sources = ['Remotive', 'Himalayas', 'All']
    counts = {s: Counter((r['decision'], r['reason']) for r in rows if s == 'All' or r['source'] == s) for s in sources}
    totals = {s: sum(counts[s].values()) for s in sources}
    lines.append('| Decision | Reason | ' + ' | '.join(sources) + ' |')
    lines.append('|---|---|' + '---:|' * len(sources))
    for d, why in ORDER:
        cells = []
        for s in sources:
            n = counts[s][(d, why)]
            cells.append(f'{n} ({100 * n / totals[s]:.1f}%)' if totals[s] else '0')
        lines.append(f'| {d} | {why} | ' + ' | '.join(cells) + ' |')
    lines.append('| **total** | | ' + ' | '.join(str(totals[s]) for s in sources) + ' |')
    lines.append('')
    for s in sources:
        if totals[s]:
            c = counts[s]
            op = sum(v for (d, _), v in c.items() if d == 'open')
            ww = c[('open', 'worldwide')]
            un = sum(v for (d, _), v in c.items() if d == 'unclear')
            lines.append(f'- {s}: {100 * op / totals[s]:.1f}% open to someone in {country} '
                         f'({100 * ww / totals[s]:.1f}% open worldwide), {100 * un / totals[s]:.1f}% unclear')
    lines += ['', 'These are first, rule-based decisions. Check the 50 postings in the spot-check file by hand to '
              'estimate how often the rules are right before quoting the numbers as findings.', '',
              'Data: Remotive (https://remotive.com) and Himalayas (https://himalayas.app) public APIs.']
    return '\n'.join(lines), counts, totals


def chart(counts, totals, country, path, log):
    try:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
    except ImportError:
        log.info('matplotlib not installed: skipping the chart (pip install matplotlib to get it)')
        return
    groups = ['open', 'closed', 'unclear']
    colours = {'open': '#2E7D4F', 'closed': '#A8281E', 'unclear': '#9A5B00'}
    sources = [s for s in ('Remotive', 'Himalayas', 'All') if totals[s]]
    fig, ax = plt.subplots(figsize=(7, 3.6), dpi=150)
    left = [0.0] * len(sources)
    for g in groups:
        vals = [100 * sum(v for (d, _), v in counts[s].items() if d == g) / totals[s] for s in sources]
        ax.barh(sources, vals, left=left, color=colours[g], label=g)
        for i, v in enumerate(vals):
            if v >= 6:
                ax.text(left[i] + v / 2, i, f'{v:.0f}%', ha='center', va='center', color='white', fontsize=9)
        left = [a + b for a, b in zip(left, vals)]
    ax.set_xlim(0, 100)
    ax.set_xlabel('% of remote tech postings')
    ax.set_title(f'Can someone in {country} apply? (rule-based pilot)', fontsize=11)
    ax.legend(ncol=3, loc='upper center', bbox_to_anchor=(0.5, -0.22), frameon=False)
    ax.invert_yaxis()
    for side in ('top', 'right'):
        ax.spines[side].set_visible(False)
    fig.tight_layout()
    fig.savefig(path, bbox_inches='tight')
    log.info('Chart saved to %s', path)


# ---------------------------------------------------------------------------------------------
# scoring the hand-checked sample
# ---------------------------------------------------------------------------------------------
LABELS = {'o': 'open', 'open': 'open', 'c': 'closed', 'closed': 'closed', 'u': 'unclear', 'unclear': 'unclear'}


def wilson(k, n, z=1.96):
    """95% Wilson score interval for k successes out of n."""
    if n == 0:
        return 0.0, 0.0
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5) / (1 + z * z / n)
    return max(0.0, centre - half), min(1.0, centre + half)


def score(path, out_dir):
    with open(path, encoding='utf-8-sig', newline='') as f:
        rows = list(csv.DictReader(f))
    pairs, bad = [], []
    for r in rows:
        mine = (r.get('your_label') or '').strip().lower()
        if not mine:
            continue
        if mine not in LABELS:
            bad.append(mine)
            continue
        pairs.append((r['decision'], LABELS[mine]))
    if bad:
        print(f'Ignored {len(bad)} labels I could not read (use open, closed or unclear): {sorted(set(bad))}')
    n = len(pairs)
    if not n:
        sys.exit('No labels found: fill the your_label column with open, closed or unclear first.')
    agree = sum(a == b for a, b in pairs)
    lo, hi = wilson(agree, n)
    classes = ['open', 'closed', 'unclear']
    lines = [f'# Spot check of the rules: {path.name}', '',
             f'Labelled by hand: {n} of {len(rows)} sampled postings.', '',
             f'**Agreement with my own reading: {agree} of {n} ({100 * agree / n:.0f}%; '
             f'95% Wilson interval {100 * lo:.0f}% to {100 * hi:.0f}%)**', '',
             '| Rules said (rows) / I said (columns) | open | closed | unclear | total |',
             '|---|---:|---:|---:|---:|']
    for a in classes:
        row = [sum(1 for x, y in pairs if x == a and y == b) for b in classes]
        lines.append(f'| {a} | ' + ' | '.join(map(str, row)) + f' | {sum(row)} |')
    lines.append('')
    firm = [(x, y) for x, y in pairs if x != 'unclear']
    if firm:
        k = sum(x == y for x, y in firm)
        lines.append(f'- The rules gave a firm answer (open or closed) for {len(firm)} of {n} postings '
                     f'({100 * len(firm) / n:.0f}% coverage); on those they agreed with me {k} times '
                     f'({100 * k / len(firm):.0f}%).')
    for c in ('open', 'closed'):
        said = [y for x, y in pairs if x == c]
        if said:
            k = sum(y == c for y in said)
            lines.append(f'- When the rules said {c}, I agreed {k} of {len(said)} times ({100 * k / len(said):.0f}%).')
    judged_open = [x for x, y in pairs if y == 'open']
    if judged_open:
        k = sum(x == 'open' for x in judged_open)
        lines.append(f'- Of the postings I judged open, the rules also said open for {k} of {len(judged_open)} '
                     f'({100 * k / len(judged_open):.0f}%).')
    text = '\n'.join(lines)
    out = Path(out_dir) / (path.stem + '_score.md')
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding='utf-8')
    print('\n' + text + '\n')
    print(f'Saved to {out}')


# ---------------------------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--country', default='Lebanon', help='country profile to use (default: Lebanon)')
    ap.add_argument('--all-jobs', action='store_true', help='keep every category, not just tech roles')
    ap.add_argument('--max-himalayas', type=int, default=500, help='how many Himalayas jobs to fetch (default 500)')
    ap.add_argument('--delay', type=float, default=1.5, help='seconds between Himalayas calls (default 1.5)')
    ap.add_argument('--tz-window', type=float, default=3.0,
                    help='hours either side of a single named time zone that still count as workable (default 3)')
    ap.add_argument('--refresh', action='store_true', help="download again even if today's files exist")
    ap.add_argument('--data-dir', default=str(HERE / 'data' / 'raw'), help='where raw downloads are cached')
    ap.add_argument('--out', default=str(HERE / 'results'), help='output folder')
    ap.add_argument('--seed', type=int, default=42, help='random seed for the spot-check sample')
    ap.add_argument('--sample', type=int, default=50, help='postings in the spot-check file (default 50)')
    ap.add_argument('--score', metavar='SPOT_CHECK_CSV',
                    help='score a spot-check file after you have filled in its your_label column, then stop')
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):      # never crash on a console that cannot show a character
        try:
            stream.reconfigure(errors='replace')
        except AttributeError:
            pass
    if args.score:
        score(Path(args.score), args.out)
        return

    profile = PROFILES.get(args.country.lower())
    if not profile:
        sys.exit(f'No profile for {args.country!r}. Add one to PROFILES at the top of the script.')
    raw_dir, out_dir = Path(args.data_dir), Path(args.out)
    job_dir = raw_dir.parent                     # per-job files stay with the job data, not in results/
    raw_dir.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    today = datetime.now().strftime('%Y-%m-%d')

    log = logging.getLogger('pilot')
    log.setLevel(logging.INFO)
    fmt = logging.Formatter('%(asctime)s %(levelname)s %(message)s')
    for h in (logging.FileHandler(out_dir / f'run_log_{today}.txt', encoding='utf-8'), logging.StreamHandler()):
        h.setFormatter(fmt)
        log.addHandler(h)
    log.info('Pilot started: country=%s, tech only=%s', profile['label'], not args.all_jobs)

    remotive = himalayas = None
    try:
        remotive = fetch_remotive(raw_dir, today, args.refresh, log)
    except Exception as e:  # keep going with the other source
        log.error('Remotive failed: %s', e)
    try:
        himalayas = fetch_himalayas(raw_dir, today, args.refresh, args.max_himalayas, args.delay, log)
    except Exception as e:
        log.error('Himalayas failed: %s', e)
    if remotive is None and himalayas is None:
        sys.exit('Both sources failed - check your internet connection and the run log.')

    recs = to_records(remotive, himalayas)
    fetched = len(recs)
    log.info('Fetched %d postings (Remotive %d, Himalayas %d)', fetched,
             sum(r['source'] == 'Remotive' for r in recs), sum(r['source'] == 'Himalayas' for r in recs))
    if not args.all_jobs:
        recs = [r for r in recs if is_tech(r)]
        log.info('Kept %d tech postings', len(recs))
    recs, dups = dedupe(recs)
    log.info('Removed %d duplicates; %d postings left', dups, len(recs))

    rows = []
    for r in recs:
        d, why, ev = classify(r['location'], r['tz'], r['description'], profile, args.tz_window, r['structured'])
        loc = ', '.join(r['location']) if r['structured'] else r['location']
        rows.append({'source': r['source'], 'title': r['title'], 'company': r['company'], 'category': r['category'],
                     'location_as_posted': loc if loc else ('(none: open worldwide)' if r['structured'] else ''),
                     'timezones_as_posted': ', '.join(map(str, r['tz'])), 'decision': d, 'reason': why,
                     'evidence': ev, 'url': r['url'], 'published': r['published']})

    fields = list(rows[0].keys()) if rows else []
    if not rows:
        sys.exit('No postings left after filtering - nothing to classify.')
    with open(job_dir / f'pilot_{today}.csv', 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    random.seed(args.seed)
    sample = random.sample(rows, min(args.sample, len(rows)))
    with open(job_dir / f'spot_check_{today}.csv', 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=fields + ['your_label', 'notes'])
        w.writeheader()
        for r in sample:
            w.writerow({**r, 'your_label': '', 'notes': ''})

    meta = {'run_at': datetime.now().strftime('%d %B %Y, %H:%M'), 'fetched': fetched, 'kept': len(rows),
            'dups': dups, 'tech_only': not args.all_jobs, 'version': '0.1',
            'him_fetched': len((himalayas or {}).get('jobs', [])), 'him_total': (himalayas or {}).get('totalCount')}
    text, counts, totals = summarise(rows, profile['label'], meta)
    (out_dir / f'summary_{today}.md').write_text(text, encoding='utf-8')
    chart(counts, totals, profile['label'], out_dir / f'pilot_{today}.png', log)
    print('\n' + text + '\n')
    log.info('Done. Files are in %s', out_dir.resolve())


if __name__ == '__main__':
    main()
