import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROMPTS = ROOT / 'skills/oasis-daily/references/prompts'


class PromptFidelityTests(unittest.TestCase):
    def test_topic_prompt_keeps_original_editorial_instructions(self):
        text = (PROMPTS / 'topic-draft.md').read_text(encoding='utf-8')
        for phrase in ('500-600字中文', '不要自己做取舍', '标注来源账号全名', '今日无值得报道内容'):
            self.assertIn(phrase, text)
        self.assertNotIn('原始模板来自', text)

    def test_chief_editor_prompt_keeps_original_daily_report_shape(self):
        text = (PROMPTS / 'editor.md').read_text(encoding='utf-8')
        for phrase in ('合并不同方向中涉及同一事件', '不强行凑深度', '3000-3500字', '以上就是今天{{SHOW}}的全部内容'):
            self.assertIn(phrase, text)
        self.assertNotIn('audioUrl', text)
        self.assertNotIn('有声阅读节奏', text)

    def test_tone_prompt_and_profile_are_text_only(self):
        prompt = (PROMPTS / 'tone-pass.md').read_text(encoding='utf-8')
        profile = (PROMPTS / 'tone-profile.md').read_text(encoding='utf-8')
        for phrase in ('frontmatter 必须逐字保留', '所有 `##` 标题必须逐字保留', '不添加任何事实', '{{FACTUAL_DRAFT}}'):
            self.assertIn(phrase, prompt)
        for phrase in ('Start each item with the event', 'Use short, spoken sentences', 'non-imitative tone profile'):
            self.assertIn(phrase, profile)
        self.assertNotIn('audioUrl', prompt)
        self.assertNotIn('TTS', prompt)

    def test_skill_preserves_three_editorial_stages_and_excludes_tts(self):
        text = (ROOT / 'skills/oasis-daily/SKILL.md').read_text(encoding='utf-8')
        self.assertLess(text.index('assistant-editor proposal'), text.index('chief editor'))
        self.assertLess(text.index('chief editor'), text.index('tone-pass prompt'))
        self.assertIn('do not generate audio or request TTS', text)


if __name__ == '__main__':
    unittest.main()
