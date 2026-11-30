"""Source dates, precision and display policy. Never infer dates with an LLM."""
import calendar
import json
import re
from datetime import date
from sqlalchemy import case, func, literal
from timeutils import utcnow

DATE_POLICY_VERSION = 1
LABELS = {'online': 'Published online', 'preprint': 'Preprint posted',
          'issue': 'Journal issue', 'print': 'Published in print',
          'created': 'Record created in PubMed', 'indexed': 'PubMed entry date', 'manual': 'Published (edited)',
          'legacy': 'Published', 'added': 'Added to NeuroReadout'}


def today():
    return utcnow().date()


def date_entry(value, precision='day', raw=None):
    if isinstance(value, date):
        value = value.isoformat()
    return dict(value=value, precision=precision, raw=raw or value)


def xml_date(node):
    if node is None:
        return None
    raw = ' '.join(part.strip() for part in node.itertext() if part.strip())
    year, month, day = (node.findtext(k) for k in ('Year', 'Month', 'Day'))
    if not year:
        medline = node.findtext('MedlineDate', '')
        years = set(re.findall(r'\b[12]\d{3}\b', medline))
        if len(years) == 1:
            year = years.pop()
            # A range or season supplies no exact month/day. Preserve its text.
            match = re.fullmatch(r'\d{4}\s+([A-Za-z]{3,9})(?:\s+(\d{1,2}))?', medline.strip())
            if match and match[1][:3].lower() in {m.lower() for m in calendar.month_abbr[1:]}:
                month, day = match.groups()
    try:
        if not year or not year.isdigit() or (day and not month):
            raise ValueError('Incomplete date')
        months = {m.lower(): i for i, m in enumerate(calendar.month_abbr) if m}
        m = int(month) if month and month.isdigit() else months.get((month or 'Jan')[:3].lower())
        value = date(int(year), m, int(day or 1))
        return date_entry(value, 'day' if day else 'month' if month else 'year', raw)
    except (ValueError, TypeError):
        return date_entry(None, None, raw) if raw else None


def pubmed_dates(node):
    def first(nodes):
        entries = [entry for n in nodes if (entry := xml_date(n))]
        valid = [e for e in entries if e['value']]
        return min(valid, key=lambda e: e['value']) if valid else next(iter(entries), None)
    history = './/PubmedData/History/PubMedPubDate'
    return {k: v for k, v in dict(version=DATE_POLICY_VERSION,
        online=first(node.findall('.//Article/ArticleDate[@DateType="Electronic"]') +
                     node.findall(history+'[@PubStatus="epublish"]') +
                     node.findall(history+'[@PubStatus="aheadofprint"]')),
        issue=xml_date(node.find('.//JournalIssue/PubDate')),
        print=first(node.findall(history+'[@PubStatus="ppublish"]')),
        created=first(node.findall(history+'[@PubStatus="entrez"]')),
        indexed=first(node.findall(history+'[@PubStatus="pubmed"]'))).items() if v is not None}


def preferred(dates):
    for key in ('online', 'preprint', 'issue', 'print'):
        entry = dates.get(key)
        if entry and entry.get('value'):
            return date.fromisoformat(entry['value']), entry['precision']
    return None, None


def stored_dates(article):
    return json.loads(article.publication_dates or '{}')


def legacy_entry(article):
    if not article.publication_date:
        return None
    precision = article.date_precision or 'year'
    value = article.publication_date
    if precision == 'year':
        value = value.replace(month=1, day=1)
    elif precision == 'month':
        value = value.replace(day=1)
    return date_entry(value, precision)


def usable(entry, as_of):
    return bool(entry and entry.get('value') and entry.get('precision') in ('day', 'month', 'year')
                and entry['value'] <= as_of.isoformat())


def publication(article, as_of=None):
    as_of = as_of or today()
    dates = stored_dates(article)
    if 'override' in dates:
        entry = dates['override']
        return ('manual', entry) if usable(entry, as_of) else (None, None)
    if dates:
        for key in ('online', 'preprint', 'issue', 'print'):
            if usable(dates.get(key), as_of):
                return key, dates[key]
        return None, None
    entry = legacy_entry(article)
    # Compare the original value too: an unknown-precision future date is not past.
    if article.publication_date and article.publication_date <= as_of and usable(entry, as_of):
        return 'legacy', entry
    return None, None


def formatted(entry):
    if not entry or not entry.get('value'):
        return (entry or {}).get('raw') or 'Date unavailable'
    value = date.fromisoformat(entry['value'])
    if entry['precision'] == 'year':
        return str(value.year)
    if entry['precision'] == 'month':
        return value.strftime('%b %Y')
    return f'{value.day} {value:%b %Y}'


def date_view(article, as_of=None):
    as_of = as_of or today()
    dates = stored_dates(article)
    kind, published = publication(article, as_of)
    display = published
    if display is None and usable(dates.get('created'), as_of):
        kind, display = 'created', dates['created']
    if display is None and usable(dates.get('indexed'), as_of):
        kind, display = 'indexed', dates['indexed']
    if display is None and article.date_added and article.date_added <= as_of:
        kind, display = 'added', date_entry(article.date_added)
    details = []
    for key in ('online', 'preprint', 'issue', 'print', 'created', 'indexed', 'override'):
        entry = dates.get(key)
        if entry:
            future = bool(entry.get('value') and entry['value'] > as_of.isoformat())
            details.append(dict(kind=key, label=LABELS.get(key, LABELS['manual']),
                value=formatted(entry), raw=entry.get('raw'), future=future,
                note=('Future date reported by source' if key in ('issue', 'print') else 'Future date; publication not confirmed') if future else None))
    if not dates and article.publication_date:
        details.append(dict(kind='legacy', label='Legacy publication date', value=formatted(legacy_entry(article)),
                            raw=article.publication_date.isoformat(), future=article.publication_date > as_of,
                            note='Source date has not been rechecked'))
    if article.date_added:
        details.append(dict(kind='added', label=LABELS['added'], value=formatted(date_entry(article.date_added)), raw=None, future=False, note=None))
    if getattr(article, 'discovered_at', None):
        stamp = article.discovered_at.isoformat()+'Z'
        details.append(dict(kind='discovered', label='First discovered by NeuroReadout', value=stamp,
                            raw=stamp, future=article.discovered_at.date() > as_of, note='UTC; first local import'))
    return dict(publication_date=published['value'] if published else None,
        date_precision=published['precision'] if published else None,
        publication_date_kind=publication(article, as_of)[0],
        display_date=display['value'] if display else None, display_date_kind=kind,
        date_label=f'{LABELS[kind]} · {formatted(display)}' if display else 'Date unavailable',
        date_details=details,
        exact_publication_date=published['value'] if published and published['precision'] == 'day' else None)


def citation_year(article):
    dates = stored_dates(article)
    for key in ('issue', 'print', 'override'):
        entry = dates.get(key)
        if entry and entry.get('value'):
            return entry['value'][:4]
    if 'override' in dates:
        return ''
    _, entry = publication(article)
    return entry['value'][:4] if entry else ''


def publication_sort(column, legacy_date, legacy_precision, as_of=None):
    """SQL equivalent of publication(); unknown/future values remain NULL."""
    cutoff = (as_of or today()).isoformat()
    def valid(key):
        value = func.json_extract(column, f'$.{key}.value')
        precision = func.json_extract(column, f'$.{key}.precision')
        return case(((value <= cutoff) & precision.in_(['day', 'month', 'year']), value))
    legacy = case((legacy_precision == 'day', func.strftime('%Y-%m-%d', legacy_date)),
                  (legacy_precision == 'month', func.strftime('%Y-%m-01', legacy_date)),
                  else_=func.strftime('%Y-01-01', legacy_date))
    return case((func.json_type(column, '$.override').is_not(None), valid('override')),
                (func.json_extract(column, '$.version').is_not(None),
                 func.coalesce(*(valid(k) for k in ('online', 'preprint', 'issue', 'print')))),
                (legacy_date <= cutoff, legacy), else_=literal(None))
