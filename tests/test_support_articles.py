"""Donation controls stay in the page interface, outside scientific exports."""
import json
from html.parser import HTMLParser

from database import Article


PAYPAL = 'https://www.paypal.com/donate/?hosted_button_id=F9567KYRA299E'
COPY = 'Found this useful? Your contribution goes to Ivan Slavinskyi'


class ArticleHTML(HTMLParser):
    def __init__(self, markup):
        super().__init__()
        self.links = []
        self.meta = {}
        self.jsonld = []
        self.in_jsonld = False
        self.feed(markup)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'a':
            self.links.append(attrs)
        if tag == 'meta':
            self.meta[attrs.get('name')] = attrs.get('content', '')
        if tag == 'script':
            self.in_jsonld = attrs.get('type') == 'application/ld+json'

    def handle_endtag(self, tag):
        if tag == 'script':
            self.in_jsonld = False

    def handle_data(self, data):
        if self.in_jsonld:
            self.jsonld.append(data)


def test_article_support_is_server_rendered_but_not_scientific_content(client, published_article):
    response = client.get(f'/articles/{published_article}-imaging-and-cognition')
    assert response.status_code == 200
    page = ArticleHTML(response.text)
    links = [link for link in page.links if link.get('href') == PAYPAL]
    assert len(links) == 2, 'Top action and full after-content panel must both render without JavaScript'
    for link in links:
        assert {'nofollow', 'noopener'} <= set(link.get('rel', '').split())
        assert link.get('target') == '_blank'
        assert 'new tab' in link.get('aria-label', '')
        assert 'button' in link.get('class', '').split()
    support = [link for link in page.links if link.get('href') == '/support/']
    assert support and all('nofollow' not in link.get('rel', '').split() for link in support)
    assert 'noindex' not in page.meta.get('robots', '')
    assert response.text.index('class="support-panel"') > response.text.index('</article>')
    assert COPY in response.text
    for body in page.jsonld:
        json.loads(body)
        assert 'PayPal' not in body and COPY not in body
    for path in (f'/api/articles/{published_article}',
                 f'/api/articles/{published_article}/citation?format=text',
                 f'/api/articles/{published_article}/citation?format=ris',
                 f'/api/articles/{published_article}/citation?format=bibtex',
                 '/api/export/json', '/api/export/csv', '/rss.xml'):
        data = client.get(path)
        assert data.status_code == 200, path
        assert 'PayPal' not in data.text and COPY not in data.text, path


def test_support_does_not_expose_unpublished_articles(client, store, published_article):
    with store.session() as db:
        db.get(Article, published_article).is_hidden = True
        db.commit()
    response = client.get(f'/articles/{published_article}-imaging-and-cognition')
    assert response.status_code == 404
    assert PAYPAL not in response.text
