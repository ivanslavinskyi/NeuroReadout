"""Bounded RSS 2.0 serialization; only already stored, visible summaries are read."""
import html
import re
import xml.etree.ElementTree as ET
from datetime import date, datetime, time, timezone
from email.utils import format_datetime
from content import public_article, path_for

ATOM = 'http://www.w3.org/2005/Atom'
DC = 'http://purl.org/dc/elements/1.1/'
ET.register_namespace('atom', ATOM)
ET.register_namespace('dc', DC)


def rss_document(rows, origin, query, label):
    def add(parent, tag, value, **attrs):
        node = ET.SubElement(parent, tag, attrs)
        # Invalid XML 1.0 control characters must not break a feed of legacy text.
        node.text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]', '', str(value))
        return node
    root = ET.Element('rss', version='2.0'); channel = ET.SubElement(root, 'channel')
    suffix = '?' + query if query else ''
    add(channel, 'title', 'NeuroReadout — ' + label)
    add(channel, 'link', origin + '/' + suffix)
    add(channel, 'description', 'Latest matching research with AI summaries based on abstracts. Verify findings in the original paper.')
    add(channel, 'language', 'en')
    ET.SubElement(channel, f'{{{ATOM}}}link', href=origin+'/rss.xml'+suffix, rel='self', type='application/rss+xml')
    for article in rows:
        data = public_article(article); item = ET.SubElement(channel, 'item')
        add(item, 'title', article.title)
        add(item, 'link', origin + path_for(article))
        add(item, 'guid', origin + f'/articles/{article.id}', isPermaLink='true')
        description = '<p>' + html.escape(data['summary']) + '</p>'
        if data['url']:
            description += '<p><a href="' + html.escape(data['url'], quote=True) + '">Original publication</a></p>'
        add(item, 'description', description)
        add(item, 'category', data['category_name'])
        if article.authors: add(item, f'{{{DC}}}creator', article.authors)
        if article.doi: add(item, f'{{{DC}}}identifier', 'https://doi.org/' + article.doi)
        if data['exact_publication_date']:
            add(item, 'pubDate', format_datetime(datetime.combine(date.fromisoformat(data['exact_publication_date']), time(), timezone.utc), usegmt=True))
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)
