import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'skills/oasis-daily/scripts'))
from nanobot_delivery import DeliveryError, NanobotWeChatAdapter


class DeliveryTests(unittest.TestCase):
    def test_uses_host_callback_for_current_wechat_conversation(self):
        sent = []
        adapter = NanobotWeChatAdapter(lambda text, recipient: sent.append((text, recipient)))
        report = '# Oasis Daily\n\nSynthetic report.'

        adapter.deliver(report)

        self.assertEqual(sent, [(report, None)])

    def test_optional_recipient_is_forwarded_to_host(self):
        sent = []
        adapter = NanobotWeChatAdapter(lambda text, recipient: sent.append((text, recipient)), recipient='synthetic-user')

        adapter.deliver('Synthetic report')

        self.assertEqual(sent, [('Synthetic report', 'synthetic-user')])

    def test_from_env_configures_optional_recipient(self):
        sent = []
        adapter = NanobotWeChatAdapter.from_env(
            lambda text, recipient: sent.append((text, recipient)),
            {'OASIS_WECHAT_RECIPIENT': 'synthetic-user'},
        )
        adapter.deliver('Synthetic report')
        self.assertEqual(sent, [('Synthetic report', 'synthetic-user')])

    def test_rejects_empty_report_without_sending(self):
        sent = []
        adapter = NanobotWeChatAdapter(lambda text, recipient: sent.append(text))
        with self.assertRaises(DeliveryError):
            adapter.deliver('  \n')
        self.assertEqual(sent, [])

    def test_hides_host_error_details(self):
        def fail(_text, _recipient):
            raise RuntimeError('private channel token leaked')

        adapter = NanobotWeChatAdapter(fail)
        with self.assertRaises(DeliveryError) as caught:
            adapter.deliver('Synthetic report')
        self.assertEqual(str(caught.exception), 'Nanobot WeChat reply callback failed')
        self.assertNotIn('token', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
