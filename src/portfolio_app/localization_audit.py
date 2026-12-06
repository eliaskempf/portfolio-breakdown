"""Audit public presentation messages and outstanding editorial work offline."""
import argparse
import ast
from collections import Counter
from string import Formatter

from babel.messages.pofile import read_po
from portfolio_app.localization import LANGUAGES
from portfolio_app.settings import package_path


WIDGETS = set('button caption checkbox color_picker data_editor date_input dialog download_button expander '
              'file_uploader form_submit_button header info link_button markdown metric multiselect '
              'number_input pills popover radio segmented_control selectbox select_slider slider spinner '
              'status subheader success text text_area text_input time_input title toggle warning error write '
              'Column CheckboxColumn DateColumn NumberColumn ProgressColumn SelectboxColumn TextColumn'.split())

GERMAN_TERMS = {'Cash account': 'Bankkonto', 'Market exposure': 'Marktexposure',
                'Portfolio equity': 'Netto Portfoliowert', 'Net equity': 'Netto Portfoliowert',
                'Break down ETFs': 'ETF breakdown', 'Exit': 'Beenden'}


def fields(text):
    return sorted((field, spec, conv) for _, field, spec, conv in Formatter().parse(text)
                  if field is not None)


def inspect_catalog(language='de'):
    with package_path('locales', language, 'LC_MESSAGES', 'portfolio.po').open('rb') as source:
        messages = read_po(source, locale=language)
    issues = []
    for msg in messages:
        if not msg.id:
            continue
        if msg.fuzzy:
            issues.append(('needs review', msg.id))
        originals = (msg.id,) if isinstance(msg.id, str) else msg.id
        targets = (msg.string,) if isinstance(msg.string, str) else msg.string
        if not targets or not all(targets):
            issues.append(('missing translation', msg.id))
        for target in targets or ():
            try:
                if fields(target) != fields(originals[0]):
                    issues.append(('placeholder mismatch', msg.id))
            except ValueError:
                issues.append(('malformed placeholder', msg.id))
            for name in ('Portfolio Breakdown', 'ETF breakdown'):
                if name in originals[0] and name not in target:
                    issues.append(('protected name', msg.id))
            if language == 'de' and msg.id in GERMAN_TERMS and target != GERMAN_TERMS[msg.id]:
                issues.append(('glossary mismatch', msg.id))
    return issues


def literal_choices(expr):
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        yield expr.value
    elif isinstance(expr, ast.IfExp):
        yield from literal_choices(expr.body)
        yield from literal_choices(expr.orelse)


def source_issues(language='de'):
    with package_path('locales', language, 'LC_MESSAGES', 'portfolio.po').open('rb') as source:
        messages = read_po(source, locale=language)
    sources = [*package_path('interface').rglob('*.py'), *package_path('runtime').glob('*.py')]
    for path in sorted(sources):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if not isinstance(node, ast.Call):
                continue
            site = f'{path.relative_to(package_path())}:{node.lineno}'
            if node.args and isinstance(node.func, ast.Name) and node.func.id in ('tr', 'format_message', 'desktop_text', 'localized_dialog'):
                for msg in literal_choices(node.args[0]):
                    if not messages.get(msg):
                        yield 'missing catalog entry', f'{site}: {msg}'
            if package_path('interface') not in path.parents:
                continue
            if not isinstance(node.func, ast.Attribute) or node.func.attr not in WIDGETS:
                continue
            args = [*node.args[:1], *(kw.value for kw in node.keywords if kw.arg in ('help', 'placeholder'))]
            for arg in args:
                for msg in literal_choices(arg):
                    if any(c.isalpha() for c in msg):
                        yield 'unmarked literal', f'{site}: {msg}'
                if isinstance(arg, ast.JoinedStr) and any(isinstance(v, ast.Constant) and
                        any(c.isalpha() for c in v.value) for v in arg.values):
                    yield 'unmarked template', site
            if len(node.args) < 2 or not isinstance(node.args[1], (ast.List, ast.Tuple)):
                continue
            if not any(k.arg == 'format_func' and isinstance(k.value, ast.Call) and
                       getattr(k.value.func, 'id', '') == 'option_labels' for k in node.keywords):
                continue
            labels = []
            for option in node.args[1].elts:
                for msg in literal_choices(option):
                    translated = messages.get(msg)
                    if translated is None:
                        yield 'missing option', f'{site}: {msg}'
                    else:
                        labels.append(translated.string)
            if len(set(labels)) != len(labels):
                yield 'ambiguous option labels', site


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--language', choices=[code for code in LANGUAGES if code != 'en'], default='de',
                        help='Translation catalog to inspect')
    parser.add_argument('--details', action='store_true')
    parser.add_argument('--release', action='store_true', help='Fail if editorial or extraction work remains')
    args = parser.parse_args()
    issues = [*inspect_catalog(args.language), *source_issues(args.language)]
    for reason, count in sorted(Counter(reason for reason, _ in issues).items()):
        print(f'{reason}: {count}')
    if args.details:
        for reason, detail in issues:
            print(f'{reason}: {detail}')
    return int(bool(issues) and args.release)


if __name__ == '__main__':
    raise SystemExit(main())
