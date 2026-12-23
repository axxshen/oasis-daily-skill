#!/usr/bin/env python3
"""Check whether a tone edit preserves selected structural and textual markers."""
import argparse
from pathlib import Path
import re
import sys

FRONTMATTER = re.compile(r"\A---\n.*?\n---\n", re.DOTALL)
HEADINGS = re.compile(r"^## .+$", re.MULTILINE)
NUMBER_RE = re.compile(r"\d+(?:[.,]\d+)?(?:%|万亿|亿美元|亿元|美元|欧元|万人|万|亿|辆|天|个月|年|小时|分钟|个|张|倍|基点|GW|吉瓦)?")
PAREN_RE = re.compile(r"（[^）\n]+）")


def validate(source, candidate, show, deep_dive):
    original = FRONTMATTER.match(source)
    edited = FRONTMATTER.match(candidate)
    if not original or not edited:
        return 'missing frontmatter'
    if original.group() != edited.group():
        return 'frontmatter changed'
    if HEADINGS.findall(source) != HEADINGS.findall(candidate):
        return 'headings changed or reordered'
    lines = [f'以上就是今天{show}的全部内容，那我们明天再见。']
    if deep_dive:
        lines.append(f'以上是今日重要商业科技动态，下面和我一同走进今天的{deep_dive}时间。')
    for line in lines:
        if line not in candidate:
            return 'missing required fixed line'
    for pattern, label in ((NUMBER_RE, 'numeric token'), (PAREN_RE, 'parenthetical marker')):
        missing = sorted(set(pattern.findall(source)) - set(pattern.findall(candidate)))
        if missing:
            return f'missing {label}'
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('candidate', type=Path)
    parser.add_argument('--show', required=True, help='show name used in the closing line')
    parser.add_argument('--deep-dive', required=True, help='deep-dive label used in the transition line')
    args = parser.parse_args()
    try:
        # newline="" preserves exact frontmatter bytes after UTF-8 decoding.
        with args.source.open(encoding='utf-8', newline='') as file:
            source = file.read()
        with args.candidate.open(encoding='utf-8', newline='') as file:
            candidate = file.read()
    except (OSError, UnicodeError) as error:
        print(f'cannot read input: {error}', file=sys.stderr)
        return 2
    failure = validate(source, candidate, args.show, args.deep_dive)
    if failure:
        print(failure, file=sys.stderr)
        return 1
    print('tone checks passed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
