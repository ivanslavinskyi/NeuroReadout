"""Bounded rich-text documents and a server-owned HTML renderer for CMS pages.

Stored documents use the small Tiptap/ProseMirror subset below, never arbitrary
HTML. Validation applies equally to drafts, previews and published snapshots.
"""
import json
import re
from html import escape
from urllib.parse import unquote, urlsplit

MAX_DOCUMENT_BYTES = 100 * 1024
MAX_NODES = 3000
MAX_DEPTH = 16
MAX_TEXT = 80000
MEDIA_PATTERN = re.compile(r'^/page-media/[0-9a-f]{32}\.(?:png|jpg|webp)$')
BLOCKS = {'paragraph', 'heading', 'bulletList', 'orderedList', 'blockquote',
          'horizontalRule', 'codeBlock', 'table', 'image'}
INLINE = {'text', 'hardBreak'}
CHILDREN = {
    'doc': BLOCKS, 'paragraph': INLINE, 'heading': INLINE,
    'bulletList': {'listItem'}, 'orderedList': {'listItem'},
    'listItem': BLOCKS, 'blockquote': BLOCKS, 'codeBlock': {'text'},
    'table': {'tableRow'}, 'tableRow': {'tableCell', 'tableHeader'},
    'tableCell': BLOCKS, 'tableHeader': BLOCKS,
    'text': set(), 'hardBreak': set(), 'horizontalRule': set(), 'image': set(),
}
MARKS = {'bold', 'italic', 'underline', 'strike', 'code', 'link'}


def _integer(value, low, high, label):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f'Invalid {label}')
    return value


def _string(value, maximum, label, *, blank=True):
    if not isinstance(value, str) or len(value) > maximum or (not blank and not value):
        raise ValueError(f'Invalid {label}')
    # JSON permits surrogate escapes, but they cannot be stored/rendered as UTF-8.
    if any(0xD800 <= ord(c) <= 0xDFFF or ord(c) < 32 and c not in '\n\r\t' for c in value):
        raise ValueError(f'Invalid characters in {label}')
    return value


def safe_link(value):
    """Accept explicit web/email URLs or root-relative site paths only."""
    value = _string(value, 2048, 'link', blank=False)
    if any(ord(c) <= 32 for c in value):
        raise ValueError('Whitespace is not allowed in a link')
    # Inspect decoded forms as well: encoded controls/backslashes must not turn
    # a site path into a protocol-relative URL after navigation/normalization.
    decoded = value
    for _ in range(6):
        if any(ord(c) < 32 or 127 <= ord(c) <= 159 for c in decoded) or '\\' in decoded:
            raise ValueError('Invalid characters in link')
        if decoded.startswith('//'):
            raise ValueError('Protocol-relative links are not supported')
        next_value = unquote(decoded)
        if next_value == decoded:
            break
        decoded = next_value
    else:
        raise ValueError('Excessively encoded link')
    for candidate in (value, decoded):
        try:
            parts = urlsplit(candidate)
        except ValueError as exc:
            raise ValueError('Invalid link') from exc
        if candidate.startswith('/'):
            if candidate.startswith('//') or parts.scheme or parts.netloc:
                raise ValueError('Invalid site link')
        elif parts.scheme.lower() in ('https', 'http'):
            if not parts.hostname or any(c.isspace() for c in parts.hostname) or parts.username or parts.password:
                raise ValueError('Invalid web link')
            try:
                parts.port
            except ValueError as exc:
                raise ValueError('Invalid web link') from exc
        elif parts.scheme.lower() == 'mailto':
            if parts.netloc or not parts.path or '@' not in parts.path or parts.fragment:
                raise ValueError('Invalid email link')
        else:
            raise ValueError('Use an http, https, mailto or root-relative link')
    return value


def _attrs(kind, attrs):
    if not isinstance(attrs, dict):
        raise ValueError('Node attributes must be an object')
    allowed = {
        'heading': {'level'}, 'orderedList': {'start'}, 'codeBlock': {'language'},
        'tableCell': {'colspan', 'rowspan', 'colwidth'},
        'tableHeader': {'colspan', 'rowspan', 'colwidth'},
        'image': {'src', 'alt', 'title', 'width', 'height', 'align'},
    }.get(kind, set())
    if set(attrs) - allowed:
        raise ValueError(f'Unsupported attributes for {kind}')
    if kind == 'heading':
        return {'level': _integer(attrs.get('level', 2), 2, 3, 'heading level')}
    if kind == 'orderedList':
        return {'start': _integer(attrs.get('start', 1), 1, 100000, 'list start')}
    if kind == 'codeBlock':
        language = attrs.get('language')
        if language is not None and (not isinstance(language, str) or not re.fullmatch(r'[a-zA-Z0-9_+.-]{1,32}', language)):
            raise ValueError('Invalid code language')
        return {'language': language} if language is not None else {}
    if kind in ('tableCell', 'tableHeader'):
        result = {'colspan': _integer(attrs.get('colspan', 1), 1, 30, 'column span'),
                  'rowspan': _integer(attrs.get('rowspan', 1), 1, 100, 'row span')}
        widths = attrs.get('colwidth')
        if widths is not None:
            if not isinstance(widths, list) or len(widths) != result['colspan']:
                raise ValueError('Column widths must match the column span')
            result['colwidth'] = [_integer(n, 1, 2000, 'column width') for n in widths]
        return result
    if kind == 'image':
        src = attrs.get('src')
        if not isinstance(src, str) or not MEDIA_PATTERN.fullmatch(src):
            raise ValueError('Images must reference uploaded page media')
        result = {'src': src}
        for name in ('alt', 'title'):
            if attrs.get(name) is not None:
                result[name] = _string(attrs[name], 1000, 'image ' + name)
        for name in ('width', 'height'):
            if attrs.get(name) is not None:
                result[name] = _integer(attrs[name], 1, 10000, 'image ' + name)
        alignment = attrs.get('align')
        if alignment not in (None, 'none', 'left'):
            raise ValueError('Unsupported image alignment')
        if alignment == 'left':
            result['align'] = 'left'
        return result
    return {}


def _marks(value):
    if not isinstance(value, list) or len(value) > len(MARKS):
        raise ValueError('Invalid text marks')
    result, seen = [], set()
    for mark in value:
        if not isinstance(mark, dict) or set(mark) - {'type', 'attrs'}:
            raise ValueError('Invalid text mark')
        kind = mark.get('type')
        if not isinstance(kind, str) or kind not in MARKS or kind in seen:
            raise ValueError('Unsupported or duplicate text mark')
        seen.add(kind)
        attrs = mark.get('attrs', {})
        if not isinstance(attrs, dict):
            raise ValueError('Invalid mark attributes')
        normalized = {'type': kind}
        if kind == 'link':
            if set(attrs) - {'href', 'target', 'rel', 'class'}:
                raise ValueError('Unsupported link attributes')
            if attrs.get('target') not in (None, '_blank', '_self'):
                raise ValueError('Unsupported link target')
            if attrs.get('class') is not None:
                raise ValueError('Custom link classes are not supported')
            # Editor defaults may serialize rel; arbitrary attribute values are
            # rejected and safe server-owned tokens are always used on output.
            rel = attrs.get('rel')
            if rel is not None and (not isinstance(rel, str) or set(rel.split()) - {'noopener', 'noreferrer', 'nofollow'}):
                raise ValueError('Unsupported link relationship')
            normalized['attrs'] = {'href': safe_link(attrs.get('href'))}
            if attrs.get('target') == '_blank':
                normalized['attrs']['target'] = '_blank'
        elif attrs:
            raise ValueError('Formatting marks do not accept attributes')
        result.append(normalized)
    return result


def _table_shape(table):
    rows = table['content']
    if len(rows) > 100:
        raise ValueError('A table may have at most 100 rows')
    occupied = [set() for _ in rows]
    for row_index, row in enumerate(rows):
        column = 0
        for cell in row['content']:
            while column in occupied[row_index]:
                column += 1
            attrs = cell['attrs']
            end = column + attrs['colspan']
            if end > 30 or row_index + attrs['rowspan'] > len(rows):
                raise ValueError('Table span exceeds table bounds')
            for index in range(row_index, row_index + attrs['rowspan']):
                columns = set(range(column, end))
                if occupied[index] & columns:
                    raise ValueError('Table cells overlap')
                occupied[index].update(columns)
            column = end
    width = len(occupied[0])
    if any(columns != set(range(width)) for columns in occupied):
        raise ValueError('Table rows must have equal widths')


def validate_document(value):
    """Return a detached normalized document; malformed input raises ValueError."""
    count, text_length, seen = 0, 0, set()

    def node(value, depth=0, parent=None):
        nonlocal count, text_length
        count += 1
        if count > MAX_NODES or depth > MAX_DEPTH:
            raise ValueError('Document has too many or too deeply nested nodes')
        if not isinstance(value, dict) or set(value) - {'type', 'content', 'attrs', 'marks', 'text'}:
            raise ValueError('Invalid document node')
        if id(value) in seen:
            raise ValueError('Document contains a cycle')
        seen.add(id(value))
        try:
            kind = value.get('type')
            if not isinstance(kind, str) or kind not in CHILDREN:
                raise ValueError('Unsupported document node')
            if parent is None and kind != 'doc' or parent is not None and kind not in CHILDREN[parent]:
                raise ValueError('Invalid document structure')
            result = {'type': kind}
            attrs = _attrs(kind, value.get('attrs', {}))
            if attrs:
                result['attrs'] = attrs
            if kind == 'text':
                result['text'] = _string(value.get('text'), MAX_TEXT, 'text', blank=False)
                text_length += len(result['text'])
                if text_length > MAX_TEXT:
                    raise ValueError('Document text is too long')
            elif 'text' in value:
                raise ValueError('Only text nodes may contain text')
            if 'marks' in value:
                if kind not in INLINE or parent == 'codeBlock':
                    raise ValueError('Marks are not allowed here')
                marks = _marks(value['marks'])
                if marks:
                    result['marks'] = marks
            if 'content' in value and not CHILDREN[kind]:
                raise ValueError('Leaf nodes cannot have children')
            if CHILDREN[kind]:
                children = value.get('content', [])
                if not isinstance(children, list):
                    raise ValueError('Node content must be a list')
                if not children and kind not in ('doc', 'paragraph', 'heading', 'codeBlock'):
                    raise ValueError('This block must contain children')
                result['content'] = [node(child, depth + 1, kind) for child in children]
                if kind == 'listItem' and result['content'][0]['type'] != 'paragraph':
                    raise ValueError('List items must begin with a paragraph')
                if kind == 'table':
                    _table_shape(result)
            return result
        finally:
            seen.remove(id(value))

    result = node(value)
    try:
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
        normalized_bytes = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode('utf-8')
    except (TypeError, ValueError, OverflowError, RecursionError, UnicodeError) as exc:
        raise ValueError('Invalid JSON document') from exc
    if max(len(encoded), len(normalized_bytes)) > MAX_DOCUMENT_BYTES:
        raise ValueError('Document exceeds 100 KiB')
    return result


def render_document(value, *, primary_link=None):
    """Render only validated nodes; the returned string may be marked safe by Jinja."""
    document = validate_document(value)

    def render(node):
        kind, attrs = node['type'], node.get('attrs', {})
        body = ''.join(render(child) for child in node.get('content', []))
        if kind == 'doc':
            return body
        if kind == 'text':
            body = escape(node['text'])
        elif kind == 'hardBreak':
            body = '<br>'
        elif kind == 'horizontalRule':
            return '<hr>'
        elif kind == 'image':
            fields = ''.join(f' {key}="{escape(str(attrs[key]), quote=True)}"' for key in ('src', 'alt', 'title', 'width', 'height') if key in attrs)
            if attrs.get('align') == 'left':
                fields += ' data-align="left"'
            if 'alt' not in attrs:
                fields += ' alt=""'
            return f'<img{fields} loading="lazy" decoding="async">'
        elif kind == 'codeBlock':
            language = f' class="language-{escape(attrs["language"], quote=True)}"' if attrs.get('language') else ''
            return f'<pre><code{language}>{body}</code></pre>'
        else:
            tag = {'paragraph': 'p', 'heading': f'h{attrs.get("level", 2)}',
                   'bulletList': 'ul', 'orderedList': 'ol', 'listItem': 'li',
                   'blockquote': 'blockquote', 'table': 'table', 'tableRow': 'tr',
                   'tableCell': 'td', 'tableHeader': 'th'}[kind]
            extra = ''
            if kind == 'orderedList' and attrs['start'] != 1:
                extra = f' start="{attrs["start"]}"'
            if kind in ('tableCell', 'tableHeader'):
                extra = ''.join(f' {key}="{attrs[key]}"' for key in ('colspan', 'rowspan') if attrs[key] != 1)
            if kind == 'table':
                body = f'<tbody>{body}</tbody>'
            return f'<{tag}{extra}>{body}</{tag}>'
        for mark in reversed(node.get('marks', [])):
            if mark['type'] == 'link':
                extra = ' target="_blank"' if mark['attrs'].get('target') == '_blank' else ''
                href = mark['attrs']['href']
                host = (urlsplit(href).hostname or '').lower().rstrip('.')
                rel = 'noopener noreferrer'
                if host == 'paypal.com' or host.endswith('.paypal.com'):
                    rel += ' nofollow'
                if primary_link is not None and href == primary_link:
                    extra += ' class="button"'
                body = f'<a href="{escape(href, quote=True)}" rel="{rel}"{extra}>{body}</a>'
            else:
                tag = {'bold':'strong', 'italic':'em', 'underline':'u', 'strike':'s', 'code':'code'}[mark['type']]
                body = f'<{tag}>{body}</{tag}>'
        return body
    return render(document)


def plain_text(value):
    """Extract readable text for previews/search and meaningful-content checks."""
    document = validate_document(value)
    def collect(node):
        if node['type'] == 'text':
            return node['text']
        if node['type'] == 'hardBreak':
            return '\n'
        separator = '' if node['type'] in ('paragraph', 'heading', 'codeBlock') else '\n'
        return separator.join(collect(child) for child in node.get('content', []))
    return collect(document).strip()
