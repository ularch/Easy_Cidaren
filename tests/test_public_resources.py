import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from publicInfo.publicInfo import PublicInfo
from tools.bundle_policy import ROOT, _defaults
from util import answer_lib
from util.handle_word_list import handle_word_result
from util.storage import atomic_write_json, read_object


class PublicResourceTests(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = base / 'new/_internal'
        self.bundle = self.root / 'config'
        self.data = self.root.parent / 'runtime/config'
        self.enterContext(patch.object(sys, 'executable', str(self.root.parent / 'Easy_Cidaren.exe')))
        self.enterContext(patch.object(sys, 'frozen', True, create=True))
        self.enterContext(patch.object(answer_lib, '__file__', str(self.root / 'util/module.py')))
        self.enterContext(patch.object(answer_lib, '_lib', None))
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
