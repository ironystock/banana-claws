"""Offline checks for safe retry boundaries and queue records."""
import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'skill' / 'scripts'))
import generate_image
import run_image_queue


def response(status, retry_after=None):
    result = requests.Response()
    result.status_code = status
    if retry_after is not None:
        result.headers['Retry-After'] = retry_after
    result._content = b'{}'
    return result


class GenerationRetries(unittest.TestCase):
    def test_backoff(self):
        outcomes = [requests.ConnectTimeout(), response(429), response(429, '5'), response(200)]
        with patch.object(requests, 'post', side_effect=outcomes) as post, patch('time.sleep') as sleep:
            delays = []
            result = generate_image._submit({}, {}, 3, delays)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(post.call_count, 4)
        self.assertEqual(delays, [1, 2, 5])
        self.assertEqual([call.args[0] for call in sleep.call_args_list], delays)

    def test_never_replay_uncertain_or_permanent_failures(self):
        for outcome in (requests.ReadTimeout(), requests.ConnectionError(), response(500),
                        response(400), response(429, '120'), response(429, 'invalid')):
            with self.subTest(outcome=outcome), patch.object(requests, 'post', side_effect=[outcome]) as post:
                if isinstance(outcome, Exception):
                    with self.assertRaises(type(outcome)):
                        generate_image._submit({}, {}, 3, [])
                else:
                    self.assertIs(generate_image._submit({}, {}, 3, []), outcome)
                post.assert_called_once()

    def test_disabled_and_exhausted(self):
        for retries in (0, 2):
            with patch.object(requests, 'post', return_value=response(429)) as post, patch('time.sleep'):
                self.assertEqual(generate_image._submit({}, {}, retries, []).status_code, 429)
                self.assertEqual(post.call_count, retries + 1)

    def test_queue_records_attempts_on_success_and_failure(self):
        for code, folder in [(0, 'results'), (1, 'failed')]:
            with tempfile.TemporaryDirectory() as d:
                root = pathlib.Path(d)
                (root / 'pending').mkdir()
                (root / 'pending' / 'job.json').write_text(json.dumps({'prompt': 'tree', 'out': 'tree.png'}))
                retry = {'attempts': 2, 'delays_s': [1]}
                completed = Mock(returncode=code, stdout=json.dumps({'retry': retry}), stderr='')
                argv = ['worker', '--queue-dir', d, '--retries', '2']
                with patch.object(sys, 'argv', argv), patch('subprocess.run', return_value=completed) as run:
                    self.assertEqual(run_image_queue.main(), 0)
                cmd = run.call_args.args[0]
                self.assertEqual(cmd[cmd.index('--retries') + 1], '2')
                self.assertEqual(json.loads((root / folder / 'job.json').read_text())['retry'], retry)


if __name__ == '__main__':
    unittest.main()
