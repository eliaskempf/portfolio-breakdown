"""Read simple public data tables without joining unrelated sections."""
from dataclasses import dataclass
from html.parser import HTMLParser


@dataclass(frozen=True)
class Row:
    cells: tuple[str, ...]
    heading: bool
    regular: bool


class _Tables(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tables: list[list[Row]] = []
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if tag == 'table':
            self.depth += 1
            if self.depth == 1:
                self.rows, self.row, self.cell = [], None, None
                self.invalid = self.in_header = False
            else:
                self.invalid = True
        if self.depth != 1:
            return
        if tag == 'thead':
            self.in_header = True
        if tag == 'tr':
            if self.row is not None:
                self.invalid = True
            self.row, self.heading, self.regular = [], self.in_header, True
        if tag in ('td', 'th'):
            if self.cell is not None or self.row is None:
                self.invalid = True
                return
            self.cell, self.tag = [], tag
            if tag == 'th' and dict(attrs).get('scope') != 'row':
                self.heading = True
            if any(name in ('colspan', 'rowspan') and value != '1' for name, value in attrs):
                self.regular = False

    def handle_data(self, data):
        if self.depth == 1 and self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag == 'table' and self.depth:
            self.depth -= 1
            if not self.depth and not self.invalid and self.row is None and self.rows:
                self.tables.append(self.rows)
            return
        if self.depth != 1:
            return
        if tag == 'thead':
            self.in_header = False
        if tag in ('td', 'th'):
            if self.cell is None or self.tag != tag or self.row is None:
                self.invalid = True
                return
            self.row.append(' '.join(' '.join(self.cell).split()))
            self.cell = None
        if tag == 'tr':
            if self.row is None or self.cell is not None:
                self.invalid = True
            elif self.row:
                self.rows.append(Row(tuple(self.row), self.heading, self.regular))
            self.row = self.cell = None


def tables(html: str) -> list[list[Row]]:
    """Only complete top-level tables have trustworthy column boundaries."""
    parser = _Tables()
    parser.feed(html)
    parser.close()
    return parser.tables
