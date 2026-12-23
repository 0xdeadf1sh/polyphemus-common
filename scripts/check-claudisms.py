#!/usr/bin/env python3
"""Scan the suite's docs and visible strings for claudisms. Exit 0 clean, 1 found, 2 could not run.

Usage: check-claudisms.py [checkout ...]   (default: every suite checkout beside this one)
"""
import ast
import re
import subprocess
import sys
from pathlib import Path

SUITE = Path(__file__).resolve().parents[2]
PROJECTS = ('polyphemus-common', 'polyphemus-sim', 'polyphemus-ai', 'polyphemus-android', 'polyphemus-kde')

# Only what is wrong in every sense; the rest of https://claudisms.ai/claudisms.md needs a reader.
PHRASES = (
    r'\u2014',
    r'load-bearing',
    r'worth (?:noting|asking|a look|a glance|considering|exploring|examining|sitting|talking)',
    r'important to note',
    r'delv(?:e|es|ing)',
    r'seamless(?:ly)?',
    r'holistic',
    r'pivotal',
    r'at its core',
    r'at the end of the day',
    r'the point is',
    r'do(?:es|ing) the (?:work|heavy lifting)',
    r'earn(?:s|ing)? its keep',
    r'throughline',
    r'paradigm shift',
    r'game-chang(?:er|ing)',
    r'groundbreaking',
    r'cutting-edge',
    r'honestly',
    r'hand-wav\w+',
    r'when it comes to',
    r'pav(?:e|es|ing) the way',
    r'shed(?:s|ding)? light on',
    r'the whole (?:point|story|game|job|lesson)',
    r'the entire point',
    r'quietly',
)
PATTERN = re.compile('|'.join(rf'(?<!\w)(?:{p})(?!\w)' for p in PHRASES), re.IGNORECASE)

# Hits that stay: a heading the publish audit matches byte for byte, a note shipped in descriptors.
KEPT = {'polyphemus-android/docs/CGM.md': 3, 'polyphemus-ai/exporters/descriptor.py': 1}

QUOTED = re.compile(r'"(?:\\.|[^"\\])*"')
CODE_SUFFIXES = {'.kt', '.rs', '.qml', '.sh'}
LOG_CALL = re.compile(r'\b(?:Timber|Log)\.\w+\(|\b(?:trace|debug|info|warn|error)!\(|console\.\w+\(')


def markdown(text):
    """Yield (line, prose); fenced blocks and code spans are dropped, dividers reported."""
    lines = text.split('\n')
    start = 0
    if lines[0] == '---' and '---' in lines[1:]:
        start = lines.index('---', 1) + 1
        yield from ((n, s) for n, s in enumerate(lines[1:start - 1], 2))
    fence = None
    for n, line in enumerate(lines[start:], start + 1):
        mark = re.match(r'\s*(```+|~~~+)', line)
        if mark:
            fence = None if fence == mark[1][:3] else fence or mark[1][:3]
            continue
        if fence:
            continue
        if line.strip() == '---':
            yield n, None
        yield n, re.sub(r'`[^`]*`', '', line)


def python(text):
    """Yield (line, literal) for every string constant that is not a bare docstring."""
    tree = ast.parse(text)
    bare = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in bare:
            yield node.lineno, node.value


def quoted(text):
    """Yield (line, literal) for double-quoted strings outside comments and log calls."""
    for n, line in enumerate(text.split('\n'), 1):
        if re.match(r'\s*(//|/?\*|#)', line) or LOG_CALL.search(line):
            continue
        for match in QUOTED.finditer(line):
            if '//' not in QUOTED.sub('', line[:match.start()]):
                yield n, match[0]


def resources(text):
    """Yield (line, text) of a string resource file with its comments blanked."""
    blank = re.sub(r'<!--.*?-->', lambda m: '\n' * m[0].count('\n'), text, flags=re.DOTALL)
    yield from enumerate(blank.split('\n'), 1)


def reader(path):
    if path.name == Path(__file__).name or {'tests', 'test', 'androidTest'} & set(path.parts):
        return None
    if path.suffix == '.md':
        return markdown
    if path.suffix == '.py':
        return python
    if path.suffix == '.xml' and path.name.startswith('strings'):
        return resources
    return quoted if path.suffix in CODE_SUFFIXES else None


def scan(root):
    listed = subprocess.run(['git', '-C', str(root), 'ls-files', '-z'], capture_output=True, text=True, check=True)
    found = 0
    for name in filter(None, listed.stdout.split('\0')):
        read = reader(Path(name))
        path = root / name
        if read is None or path.is_symlink() or not path.is_file():
            continue
        report = []
        for line, text in read(path.read_text(encoding='utf-8')):
            hits = ['--- divider'] if text is None else [m[0] for m in PATTERN.finditer(text)]
            report += [f'{path}:{line}: {hit}' for hit in hits]
        if len(report) > KEPT.get(f'{root.name}/{name}', 0):
            print('\n'.join(report))
            found += len(report)
    return found


def main():
    roots = [Path(a).resolve() for a in sys.argv[1:]] or [p for p in (SUITE / n for n in PROJECTS) if p.is_dir()]
    try:
        found = sum(scan(root) for root in roots)
    except (subprocess.CalledProcessError, OSError, SyntaxError, UnicodeDecodeError) as error:
        print(f'could not run: {error}', file=sys.stderr)
        return 2
    print(f'{found} found in {len(roots)} checkouts')
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
