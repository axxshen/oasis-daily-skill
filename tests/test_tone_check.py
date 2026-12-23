import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1] / 'skills/oasis-daily/scripts/check_tone.py'
SOURCE = '''---
title: 测试
---
开场。
## 新闻
增长 12.5%（同比）及 3 个项目。
以上是今日重要商业科技动态，下面和我一同走进今天的观察时间。
## 观察
分析。
以上就是今天绿洲日报的全部内容，那我们明天再见。
'''

class ToneCheckTests(unittest.TestCase):
    def check_candidate(self, candidate, source=SOURCE, extra=()):
        with tempfile.TemporaryDirectory() as directory:
            original = Path(directory) / 'source.md'
            output = Path(directory) / 'candidate.md'
            original.write_text(source, encoding='utf-8')
            output.write_text(candidate, encoding='utf-8')
            result = subprocess.run([sys.executable, str(CLI), str(original), str(output), '--show', '绿洲日报', '--deep-dive', '观察', *extra], capture_output=True, text=True)
            self.assertEqual(original.read_text(encoding='utf-8'), source)
            self.assertEqual(output.read_text(encoding='utf-8'), candidate)
            return result

    def test_passing(self):
        self.assertEqual(self.check_candidate(SOURCE.replace('分析。', '新的分析。')).returncode, 0)

    def test_missing_frontmatter(self):
        self.assertNotEqual(self.check_candidate(SOURCE.replace('---\ntitle: 测试\n---\n', '')).returncode, 0)

    def test_changed_frontmatter(self):
        self.assertNotEqual(self.check_candidate(SOURCE.replace('title: 测试', 'title: 改变')).returncode, 0)

    def test_changed_heading_and_order(self):
        for candidate in (SOURCE.replace('## 新闻', '## 资讯'), SOURCE.replace('## 新闻', '## TEMP').replace('## 观察', '## 新闻').replace('## TEMP', '## 观察')):
            with self.subTest(candidate=candidate):
                self.assertNotEqual(self.check_candidate(candidate).returncode, 0)

    def test_missing_fixed_lines(self):
        for line in ('以上是今日重要商业科技动态，下面和我一同走进今天的观察时间。', '以上就是今天绿洲日报的全部内容，那我们明天再见。'):
            with self.subTest(line=line):
                self.assertNotEqual(self.check_candidate(SOURCE.replace(line, '')).returncode, 0)

    def test_dropped_number(self):
        self.assertNotEqual(self.check_candidate(SOURCE.replace('12.5%', '12%')).returncode, 0)

    def test_dropped_parenthetical(self):
        self.assertNotEqual(self.check_candidate(SOURCE.replace('（同比）', '')).returncode, 0)

if __name__ == '__main__':
    unittest.main()
