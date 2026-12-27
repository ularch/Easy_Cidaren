import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from publicInfo.publicInfo import PublicInfo
from tools.bundle_policy import ROOT, _defaults
from util import answer_lib, wrong_memory
from util.handle_word_list import handle_word_result
from util.migration import migrate_directory
from util.storage import atomic_write_json, read_object


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = base / 'new/_internal'
        self.bundle = self.root / 'config'
        self.old = base / 'old/_internal/config'
        self.old.mkdir(parents=True)
        self.data = base / 'profile/Easy_Cidaren/config'
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(base / 'profile')))
        self.enterContext(patch.object(sys, 'frozen', True, create=True))
        for mod, cache in [(answer_lib, '_lib'), (wrong_memory, '_memory')]:
            self.enterContext(patch.object(mod, '__file__', str(self.root / 'util/module.py')))
            self.enterContext(patch.object(mod, cache, None))
        for name, content in _defaults(ROOT, '1.7.0').items():
            atomic_write_json(self.root / name, json.loads(content))

    def test_fresh_install_then_upgrade_keeps_public_layers_read_only(self):
        info = PublicInfo(self.root)
        self.assertEqual(answer_lib.lookup('付费公路'), ['a toll road'])
        self.assertEqual(len(info.word_dict), 388)
        self.assertFalse(self.data.exists())
        answer_lib.add_answer('A', ['private'])
        answer_lib.add_word_answer('A', ['word'])
        info.get_word_list_result = {'data': {'word_list': [{'word_zh': 'A', 'word': 'local'}]}}
        handle_word_result(info)
        before = self.snapshot(self.data)
        self.assertEqual(read_object(self.data / 'word_pool.json'), {'A': 'local'})
        self.assertNotIn('付费公路', read_object(self.data / 'answer_lib.json'))
        atomic_write_json(self.bundle / 'answer_lib.json',
                          {'A': ['public', 'private'], '_word_answers': {'A': ['second']}, 'B': ['new']})
        atomic_write_json(self.bundle / 'word_pool.json', {'A': 'default', 'B': 'new'})
        answer_lib.load_lib(force=True)
        self.assertEqual(answer_lib.lookup('A'), ['private', 'public'])
        self.assertEqual(answer_lib.lookup_word('A'), ['word', 'second'])
        self.assertEqual(answer_lib.lookup('B'), ['new'])
        self.assertEqual(PublicInfo(self.root).word_dict, {'A': 'local', 'B': 'new'})
        self.assertEqual(before, self.snapshot(self.data))

    @staticmethod
    def snapshot(folder):
        return {p.name: p.read_bytes() for p in folder.iterdir()}

    def test_161_elsewhere_and_repeated_import(self):
        atomic_write_json(self.old / 'config.json', {'version': '1.6.1', 'min_time': 2, 'max_time': 6,
                                                     'read': True, 'token': 'private', 'self_learn_pool': False})
        atomic_write_json(self.old / 'answer_lib.json', {'A': 'one', '_word_answers': {'A': ['x', 'x']}})
        atomic_write_json(self.old / 'word_pool.json', {'A': 'local'})
        entry = dict(mode=73, content='a {} b', remark='A', answers=['term'])
        atomic_write_json(self.old / 'wrong_memory.json', {'73|ab|a': entry})
        (self.old / 'token.txt').write_bytes(b'private')
        old, bundle = self.snapshot(self.old), self.snapshot(self.bundle)
        self.assertFalse(PublicInfo(self.root).read)
        migrate_directory(self.root, self.old)
        info = PublicInfo(self.root)
        self.assertEqual((info.version, info.max_time, info.read, info._self_learn_pool), ('1.7.0', 6, True, False))
        self.assertEqual(info.word_dict['A'], 'local')
        self.assertEqual(answer_lib.lookup('A'), ['one'])
        self.assertEqual(answer_lib.lookup_word('A'), ['x'])
        self.assertEqual(wrong_memory.lookup(73, 'a {} b', 'A'), ['term'])
        self.assertNotIn('token', read_object(self.data / 'config.json'))
        self.assertNotIn('version', read_object(self.data / 'config.json'))
        first = self.snapshot(self.data)
        self.assertEqual(len(first), 4)
        with patch('os.replace', side_effect=AssertionError):
            self.assertEqual(set(migrate_directory(self.root, self.old).values()), {'无需更改'})
        self.assertEqual(first, self.snapshot(self.data))
        self.assertEqual(old, self.snapshot(self.old))
        self.assertEqual(bundle, self.snapshot(self.bundle))

    def test_current_wins_conflicts_without_dropping_variants(self):
        info = PublicInfo(self.root)
        info.read_seen()
        answer_lib.add_word_answer('A', ['first'])
        wrong_memory.record(73, 'a {} b', 'A', ['current'])
        atomic_write_json(self.data / 'word_pool.json', {'A': 'current'})
        atomic_write_json(self.old / 'config.json', {'read': False, 'play_music': False})
        atomic_write_json(self.old / 'answer_lib.json', {'_word_answers': {'A': ['old', 'first']}})
        atomic_write_json(self.old / 'word_pool.json', {'A': 'old', 'B': 'old'})
        atomic_write_json(self.old / 'wrong_memory.json', {
            '73|ab|a': dict(mode=73, content='a {} b', remark='A', answers=['old'])})
        migrate_directory(self.root, self.old)
        info = PublicInfo(self.root)
        self.assertTrue(info.read)
        self.assertFalse(info.play_music)
        self.assertEqual(info.word_dict['A'], 'current')
        self.assertEqual(info.word_dict['B'], 'old')
        self.assertEqual(answer_lib.load_lib(force=True)['_word_answers']['A'], ['first', 'old'])
        self.assertEqual(list(wrong_memory.load_memory(force=True).values())[0]['answers'], ['current'])

    def test_invalid_files_are_isolated_and_failed_replace_can_retry(self):
        self.data.mkdir(parents=True)
        (self.data / 'answer_lib.json').write_bytes(b'{')
        atomic_write_json(self.old / 'answer_lib.json', {'A': ['a']})
        atomic_write_json(self.old / 'wrong_memory.json', {'bad': []})
        atomic_write_json(self.old / 'config.json', {'min_time': []})
        atomic_write_json(self.old / 'word_pool.json', {'B': 'added'})
        atomic_write_json(self.data / 'word_pool.json', {'A': 'kept'})
        first = self.snapshot(self.data)
        with patch('os.replace', side_effect=OSError('busy')):
            report = migrate_directory(self.root, self.old)
        self.assertTrue(all(v.startswith('失败') for v in report.values()))
        self.assertEqual(first, self.snapshot(self.data))
        self.assertEqual(answer_lib.lookup('付费公路'), ['a toll road'])
        self.assertEqual(migrate_directory(self.root, self.old)['word_pool.json'], '已导入')
        self.assertEqual(read_object(self.data / 'word_pool.json'), {'A': 'kept', 'B': 'added'})
        self.assertEqual((self.data / 'answer_lib.json').read_bytes(), b'{')

    def test_no_recursion_or_self_import(self):
        atomic_write_json(self.old / 'nested/config.json', {'read': True})
        self.data.mkdir(parents=True)
        for folder in (self.old, self.data):
            with self.assertRaises(ValueError):
                migrate_directory(self.root, folder)
