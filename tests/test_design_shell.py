"""Document navigation keeps the shared shell without changing API error contracts."""
def test_browser_404_uses_design_and_api_errors_remain_json(client):
    response = client.get('/missing-page/', headers={'Accept': 'text/html'})
    assert response.status_code == 404
    assert 'Page not found' in response.text
    assert 'noindex,follow' in response.text
    assert 'Skip to content' in response.text
    assert '/static/theme.js' in response.text
    api = client.get('/api/articles/999999', headers={'Accept': 'text/html'})
    assert api.status_code == 404
    assert api.headers['content-type'].startswith('application/json')


def test_active_navigation_and_local_brand_assets(client):
    from html.parser import HTMLParser
    class Links(HTMLParser):
        def __init__(self):
            super().__init__(); self.current=[]
        def handle_starttag(self, tag, attrs):
            a=dict(attrs)
            if tag == 'a' and a.get('aria-current') == 'page': self.current.append(a.get('href'))
    for route in ['/library/', '/searches/', '/compare/']:
        page=client.get(route); links=Links(); links.feed(page.text)
        assert route in links.current
        assert '/static/brain-mark-46.webp' in page.text
    for asset in ['theme.js', 'interface.js', 'fonts/manrope.css', 'brain-mark.png', 'icons/search.svg']:
        assert client.get('/static/'+asset).status_code == 200
