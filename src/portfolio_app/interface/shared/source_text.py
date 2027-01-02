"""Render external evidence as literal text or a single verified link destination."""
from urllib.parse import quote, urlsplit


def literal_label(text):
    """Keep external labels from becoming Markdown images or links."""
    return ''.join('\\' + char if char in '\\[]!<>' else char for char in text)


def source_url(value):
    """Keep external evidence inside a single Markdown link destination."""
    if not isinstance(value, str) or not value.startswith(('https://', 'http://')):
        return ''
    try:
        parsed = urlsplit(value)
        if parsed.scheme in ('http', 'https') and parsed.hostname and parsed.username is None:
            return quote(value, safe=":/?#@$&'+,;=%~")
    except ValueError:
        pass
    return ''
