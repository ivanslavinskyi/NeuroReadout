import copy
import pytest

from page_documents import validate_document, render_document, plain_text, safe_link
from page_seeds import PAGE_SEEDS


def text(value, marks=None):
    result = {'type': 'text', 'text': value}
    if marks is not None:
        result['marks'] = marks
    return result


def paragraph(*nodes):
    return {'type': 'paragraph', 'content': list(nodes)}


def document(*nodes):
    return {'type': 'doc', 'content': list(nodes)}


def test_safe_rendering_and_editor_round_trip():
    source = document(
        {'type': 'heading', 'attrs': {'level': 2}, 'content': [text('A < B & C')]},
        paragraph(text('Bold', [{'type': 'bold'}]), text(' and '),
                  text('link', [{'type': 'link', 'attrs': {'href': 'https://example.org/?a=1&b=2',
                       'target': '_blank', 'rel': 'noopener noreferrer nofollow', 'class': None}}]),
                  {'type': 'hardBreak'}, text('next')),
        {'type': 'codeBlock', 'attrs': {'language': 'python'}, 'content': [text('<script>x</script>')]},
    )
    original = copy.deepcopy(source)
    normalized = validate_document(source)
    assert source == original
    assert validate_document(normalized) == normalized
    html = render_document(source)
    assert '<h2>A &lt; B &amp; C</h2>' in html
    assert '<strong>Bold</strong>' in html
    assert 'href="https://example.org/?a=1&amp;b=2" rel="noopener noreferrer" target="_blank"' in html
    assert '<code class="language-python">&lt;script&gt;x&lt;/script&gt;</code>' in html
    assert '<script>' not in html
    assert plain_text(source) == 'A < B & C\nBold and link\nnext\n<script>x</script>'


@pytest.mark.parametrize('url', [
    '/', '/about/', '/articles/123-paper?q=a%20b#methods',
    'https://example.org/paper', 'HTTP://example.org:8080/',
    'mailto:contact@neuroreadout.com', 'mailto:a@example.org?subject=A%20question',
])
def test_allowed_links(url):
    assert safe_link(url) == url


@pytest.mark.parametrize('url', [
    'javascript:alert(1)', 'JaVaScRiPt:alert(1)', ' javaScript:alert(1)',
    'java\nscript:alert(1)', 'javascript%3Aalert(1)', 'j%61vascript:alert(1)',
    'data:text/html,<script>alert(1)</script>', '//evil.example',
    '/%2fexample.org', '/%252fexample.org', '/\\evil.example', '/%5cevil.example',
    'https://good.example/%0a<script>', 'https://good.example/%250dfoo',
    'https://user:pass@example.org/', 'https:///no-host', 'https://example.org:99999/',
    'file:///tmp/test', 'ftp://example.org', 'blob:https://example.org/x',
    'mailto:not-an-address', 'about/', '#fragment', 'https://bad%20host/path',
])
def test_rejects_unsafe_links(url):
    with pytest.raises(ValueError):
        validate_document(document(paragraph(text('x', [{'type': 'link', 'attrs': {'href': url}}]))))


@pytest.mark.parametrize('node', [
    {'type': 'html', 'content': '<script>alert(1)</script>'},
    {'type': 'paragraph', 'attrs': {'style': 'color:red'}},
    {'type': 'paragraph', 'onclick': 'alert(1)'},
    {'type': 'heading', 'attrs': {'level': 1}},
    {'type': 'heading', 'attrs': {'level': True}},
    paragraph({'type': 'image', 'attrs': {'src': '/page-media/'+'a'*32+'.png'}}),
    {'type': 'orderedList', 'attrs': {'start': '2'}, 'content': [{'type': 'listItem', 'content': [paragraph()]}]},
    {'type': 'bulletList', 'content': [paragraph()]},
    {'type': 'listItem', 'content': [paragraph()]},
    {'type': 'blockquote', 'content': []},
    {'type': 'codeBlock', 'attrs': {'language': 'python" onclick="evil'}, 'content': []},
    {'type': 'codeBlock', 'content': [text('x', [{'type': 'bold'}])]},
    {'type': 'horizontalRule', 'content': []},
    paragraph({'type': 'text', 'text': ''}),
    paragraph({'type': 'text', 'text': 'x', 'content': []}),
    paragraph(text('x', [{'type': ['bold']}])) ,
    paragraph(text('x', [{'type': 'bold', 'attrs': {'style': 'color:red'}}])),
    paragraph(text('x', [{'type': 'bold'}, {'type': 'bold'}])),
    paragraph(text('x', [{'type': 'link', 'attrs': {'href': '/about/', 'onclick': 'alert(1)'}}])),
    paragraph(text('x', [{'type': 'link', 'attrs': {'href': '/about/', 'target': 'frame'}}])),
    paragraph(text('x', [{'type': 'link', 'attrs': {'href': '/about/', 'class': 'injected'}}])),
])
def test_rejects_unknown_or_malformed_nodes(node):
    with pytest.raises(ValueError):
        validate_document(document(node))


def test_images_use_only_uploaded_media_and_escape_attributes():
    image = {'type': 'image', 'attrs': {'src': '/page-media/'+'a'*32+'.png',
        'alt': '"><script>alert(1)</script>', 'title': 'A & B', 'width': 800, 'height': 500}}
    html = render_document(document(image))
    assert 'alt="&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt;"' in html
    assert 'title="A &amp; B" width="800" height="500"' in html
    assert '<script>' not in html
    for src in ['https://example.org/x.png', 'data:image/png;base64,aaa', '/static/x.svg',
                '/page-media/'+'a'*32+'.svg', '/page-media/../image.png', '/page-media/'+'a'*32+'.png?x=1']:
        with pytest.raises(ValueError):
            validate_document(document({'type': 'image', 'attrs': {'src': src}}))
    with pytest.raises(ValueError):
        validate_document(document({'type': 'image', 'attrs': dict(image['attrs'], onload='x')}))


@pytest.mark.parametrize('alignment', [{}, {'align': None}, {'align': 'none'}, {'align': 'left'}])
@pytest.mark.parametrize('width,height', [(1, 10000), (128, 128)])
def test_image_size_and_alignment_survive_normalization_and_rendering(alignment, width, height):
    attrs = {'src': '/page-media/'+'a'*32+'.jpg', 'width': width, 'height': height, **alignment}
    source = document({'type': 'image', 'attrs': attrs})
    normalized = validate_document(source)
    expected = {key: value for key, value in attrs.items() if key != 'align'}
    if alignment.get('align') == 'left':
        expected['align'] = 'left'
    assert normalized['content'][0]['attrs'] == expected
    assert validate_document(normalized) == normalized
    html = render_document(normalized)
    assert f'width="{width}"' in html
    assert f'height="{height}"' in html
    assert ('data-align="left"' in html) == (alignment.get('align') == 'left')
    assert 'data-align="none"' not in html


@pytest.mark.parametrize('alignment', [
    '', 'right', 'center', 'LEFT', ' left ', 'left" onerror="alert(1)',
    'javascript:alert(1)', 0, 1, True, False, [], ['left'], {}, {'align': 'left'},
])
def test_images_reject_unknown_unsafe_or_wrong_type_alignment(alignment):
    with pytest.raises(ValueError):
        validate_document(document({'type': 'image', 'attrs': {
            'src': '/page-media/'+'a'*32+'.jpg', 'align': alignment,
        }}))


@pytest.mark.parametrize('dimension', ['width', 'height'])
@pytest.mark.parametrize('value', [0, 10001, True, 1.5, '128', [], {}])
def test_images_reject_invalid_sizes(dimension, value):
    with pytest.raises(ValueError):
        validate_document(document({'type': 'image', 'attrs': {
            'src': '/page-media/'+'a'*32+'.jpg', dimension: value, 'align': 'left',
        }}))


def test_nested_lists_quotes_and_marks():
    source = document({'type':'blockquote', 'content': [
        {'type':'orderedList', 'attrs':{'start':3}, 'content': [
            {'type':'listItem', 'content':[paragraph(text('one')),
                {'type':'bulletList','content':[{'type':'listItem','content':[paragraph(text('two'))]}]}]}
        ]}
    ]}, paragraph(text('styled',[{'type':x} for x in ['italic','underline','strike','code']])),
        {'type':'horizontalRule'})
    html = render_document(source)
    assert '<blockquote><ol start="3"><li><p>one</p><ul>' in html
    assert '<em><u><s><code>styled</code></s></u></em>' in html
    assert html.endswith('<hr>')


def cell(kind='tableCell', **attrs):
    return {'type':kind,'attrs':attrs,'content':[paragraph(text('cell'))]}


def row(*cells):
    return {'type':'tableRow','content':list(cells)}


def test_tables_validate_spans_and_render_without_styles():
    table={'type':'table','content':[
        row(cell('tableHeader',rowspan=2),cell('tableHeader',colspan=2,colwidth=[100,100])),
        row(cell(),cell()),
    ]}
    html=render_document(document(table))
    assert '<table><tbody><tr><th rowspan="2">' in html
    assert '<th colspan="2">' in html
    assert 'style=' not in html
    for invalid in [
        {'type':'table','content':[row(cell()),row(cell(),cell())]},
        {'type':'table','content':[row(cell(rowspan=2))]},
        {'type':'table','content':[row(cell(colspan=2,colwidth=[100]))]},
        {'type':'table','content':[row(cell(rowspan=True))]},
        {'type':'table','content':[row(cell(colspan=31))]},
        {'type':'table','content':[row(cell(),cell(rowspan=2),cell()),row(cell(colspan=2),cell())]},
    ]:
        with pytest.raises(ValueError):
            validate_document(document(invalid))


def test_document_size_depth_and_count_limits():
    assert validate_document({'type':'doc'}) == document()
    assert plain_text(document(paragraph())) == ''
    with pytest.raises(ValueError, match='text is too long|Invalid text'):
        validate_document(document(paragraph(text('x'*80001))))
    with pytest.raises(ValueError, match='100 KiB'):
        validate_document(document(paragraph(text('文'*40000))))
    with pytest.raises(ValueError, match='too many'):
        validate_document(document(*[paragraph() for _ in range(3000)]))
    nested=paragraph(text('nested'))
    for _ in range(17):
        nested={'type':'blockquote','content':[nested]}
    with pytest.raises(ValueError, match='deeply nested'):
        validate_document(document(nested))
    cyclic={'type':'blockquote','content':[]}
    cyclic['content'].append(cyclic)
    with pytest.raises(ValueError, match='cycle'):
        validate_document(document(cyclic))


def test_seeds_preserve_approved_copy_and_validate():
    assert [s['slug'] for s in PAGE_SEEDS] == ['about','methodology','contact','privacy','terms']
    for seed in PAGE_SEEDS:
        assert set(seed) == {'title','slug','description','document','nav_label','nav_order','show_in_footer'}
        assert seed['description'] and seed['show_in_footer']
        assert plain_text(seed['document'])
        assert validate_document(validate_document(seed['document'])) == validate_document(seed['document'])
        assert render_document(seed['document'])
    assert 'not routinely reviewed by a person' in plain_text(PAGE_SEEDS[1]['document'])
    assert 'response storage disabled' in plain_text(PAGE_SEEDS[3]['document'])
    assert 'mailto:contact@neuroreadout.com' in render_document(PAGE_SEEDS[2]['document'])
    assert 'href="/contact/"' in render_document(PAGE_SEEDS[4]['document'])
