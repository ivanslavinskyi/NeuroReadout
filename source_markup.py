"""Scientific XML to plain text; preserve mathematical structure, never guess it."""
import re
import copy
import xml.etree.ElementTree as ET

PUBMED_PARSER_VERSION = 2
MATHML = 'http://www.w3.org/1998/Math/MathML'


def _tag(node):
    return node.tag.rsplit('}', 1)[-1]


def _math(node):
    tag = _tag(node)
    children = list(node)
    if tag == 'semantics' and children:
        # Presentation and annotation encode the SAME formula; never concatenate.
        return _math(children[0])
    if tag in ('mi', 'mn', 'mo', 'mtext', 'ms') and not children:
        return (node.text or '').strip()
    if tag == 'mspace':
        return ' '
    if tag in ('math', 'mrow', 'mstyle', 'mpadded'):
        return ' '.join(filter(None, [(node.text or '').strip(), *[
            _math(child) + (child.tail or '').strip() for child in children]]))
    parts = [_math(child) for child in children]
    if tag in ('msup', 'msub') and len(parts) == 2:
        return f'({parts[0]})' + ('^' if tag == 'msup' else '_') + f'({parts[1]})'
    if tag == 'msubsup' and len(parts) == 3:
        return f'({parts[0]})_({parts[1]})^({parts[2]})'
    if tag == 'mfrac' and len(parts) == 2:
        return f'({parts[0]})/({parts[1]})'
    if tag == 'msqrt' and parts:
        return 'sqrt(' + ' '.join(parts) + ')'
    if tag == 'mroot' and len(parts) == 2:
        return f'root({parts[0]}, {parts[1]})'
    if tag == 'mfenced':
        separators = ''.join(node.get('separators', ',').split())
        joined = parts[0] if parts else ''
        for i, part in enumerate(parts[1:]):
            joined += (separators[min(i, len(separators)-1)] if separators else '') + ' ' + part
        return node.get('open', '(') + joined + node.get('close', ')')
    # Full MathML is deliberately not reimplemented. Keep unsupported structures
    # as explicit source XML rather than flattening matrices, accents or limits.
    standalone = copy.copy(node)
    standalone.tail = None
    raw = ET.tostring(standalone, encoding='unicode')
    return '[MathML: ' + raw + ']'


def text_of(node):
    """Preserve inline adjacency, powers, indices, paragraph boundaries and tails.

    ElementTree already decoded XML entities. Do not unescape a second time or
    reinterpret escaped text as HTML. Returned content remains untrusted text.
    """
    def render(element):
        tag = _tag(element)
        if tag == 'math' or element.tag.startswith('{' + MATHML + '}'):
            return _math(element)
        if tag == 'br':
            return '\n'
        value = element.text or ''
        for child in element:
            value += render(child) + (child.tail or '')
        if tag in ('sup', 'sub') and value.strip():
            return ('^' if tag == 'sup' else '_') + '(' + value.strip() + ')'
        if tag in ('p', 'div', 'sec', 'li'):
            return '\n' + value.strip() + '\n'
        return value
    if node is None:
        return ''
    value = render(node)
    value = re.sub(r'[^\S\n]+', ' ', value)
    return re.sub(r' *\n *', '\n', value).strip()
