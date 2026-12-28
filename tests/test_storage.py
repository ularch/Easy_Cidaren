import json
import os
import shutil
import subprocess
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from publicInfo.publicInfo import PublicInfo
from util import answer_lib, storage, word_cache, wrong_memory
from util.handle_word_list import handle_word_result
from util.instance import instance_lock


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.root / 'config'
        self.source.mkdir()
        self.data = self.root / 'runtime/config'
        self.config = self.source / 'config.json'
        defaults = Path(__file__).resolve().parents[1] / 'config/defaults/config.json'
        settings = json.loads(defaults.read_bytes())
        settings.update(version='1.0.0', know_version='1.0.0')
        self.config.write_text(json.dumps(settings), encoding='utf-8')
        for module in (answer_lib, wrong_memory, word_cache):
            self.enterContext(patch.object(module, '__file__', str(self.root / 'util/module.py')))
        self.enterContext(patch.object(answer_lib, '_lib', None))
        self.enterContext(patch.object(wrong_memory, '_memory', None))

    def test_lock_scoped_to_install_directory(self):
        folder = self.root / 'original'
        folder.mkdir()
        release = instance_lock(folder)
        try:
            self.assertIsNone(instance_lock(folder))
            self.assertFalse((folder / 'runtime/.instance.lock').exists())
            copied = self.root / 'copy'
            shutil.copytree(folder, copied)
            (copied / 'runtime').mkdir(exist_ok=True)
            old = copied / 'runtime/.instance.lock'
            old.write_text(f'{os.getpid()}\npython\nother-computer\n')
            release_copy = instance_lock(copied)
            self.assertIsNotNone(release_copy)
            release_copy()
            self.assertTrue(old.exists())
        finally:
            release()
        instance_lock(folder)()

    def test_child_cannot_use_another_lock_after_temp_or_permission_change(self):
        code = """import sys
from util.instance import instance_lock
from unittest.mock import patch
with patch('tempfile.NamedTemporaryFile', side_effect=PermissionError):
    release = instance_lock(sys.argv[1])
    if release:
        release()
        sys.exit(1)
"""
        release = instance_lock(self.root)
        self.addCleanup(release)
        subprocess.run([sys.executable, '-c', code, str(self.root)], check=True,
                       cwd=Path(__file__).resolve().parents[1], timeout=10,
                       env=dict(os.environ, TEMP=str(self.root), TMP=str(self.root)))

    def test_write_probe_checks_config_and_logs_without_leaving_files(self):
        storage.check_writable(self.root)
        for name in ('config', 'logs'):
            self.assertEqual(list((self.root / 'runtime' / name).iterdir()), [])
        with patch.object(storage, 'NamedTemporaryFile', side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                storage.check_writable(self.root)

    def test_excessive_nesting_rejected_on_load_and_save(self):
        self.data.mkdir(parents=True)
        path = self.data / 'config.json'
        original = b'{"extra":' + b'[' * 5000 + b']' * 5000 + b'}'
        path.write_bytes(original)
        info = PublicInfo(self.root)
        for action in (info.read_seen, lambda: info.ignore_version('2.0.0'),
                       lambda: info.input_info(1, 2, 3, 4, True, 'gzip')):
            with self.assertRaises(ValueError):
                action()
        self.assertFalse(info.read)
        self.assertEqual(path.read_bytes(), original)

    def test_write_and_replace_failures_leave_no_temp_files(self):
        original = self.config.read_bytes()
        for name in ('fsync', 'replace'):
            with self.subTest(name=name), patch.object(os, name, side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    storage.atomic_write_json(self.config, {'changed': True})
            self.assertEqual(self.config.read_bytes(), original)
            self.assertEqual(list(self.source.iterdir()), [self.config])
        with self.assertRaises(TypeError):
            storage.atomic_write_json(self.config, {'invalid': object()})
        self.assertEqual(self.config.read_bytes(), original)

    def test_addition_retries_after_io_failure_for_both_namespaces(self):
        for add, lookup in ((answer_lib.add_answer, answer_lib.lookup),
                            (answer_lib.add_word_answer, answer_lib.lookup_word)):
            with self.subTest(add=add):
                add('term', ['old'])
                path = self.data / 'answer_lib.json'
                original = path.read_bytes()
                with patch.object(os, 'replace', side_effect=OSError('busy')):
                    add('term', ['new'])
                self.assertEqual(lookup('term'), ['old'])
                self.assertEqual(path.read_bytes(), original)
                add('term', ['new'])
                answer_lib.load_lib(force=True)
                self.assertEqual(lookup('term'), ['old', 'new'])

    def test_failed_memory_save_preserves_cached_and_persisted_value(self):
        wrong_memory.record(17, 'term', '', ['old'])
        with patch.object(os, 'replace', side_effect=OSError('busy')):
            wrong_memory.record(17, 'term', '', ['new'])
        self.assertEqual(wrong_memory.lookup(17, 'term', ''), ['old'])
        wrong_memory.load_memory(force=True)
        self.assertEqual(wrong_memory.lookup(17, 'term', ''), ['old'])
        wrong_memory.record(17, 'term', '', ['new'])
        self.assertEqual(wrong_memory.lookup(17, 'term', ''), ['new'])

    def test_bad_json_is_not_overwritten(self):
        self.data.mkdir(parents=True)
        for name in ('answer_lib.json', 'wrong_memory.json', 'word_pool.json', 'config.json'):
            (self.data / name).write_bytes(b'{')
        info = PublicInfo(self.root)
        with self.assertRaises(ValueError):
            info.read_seen()
        info.get_word_list_result = {'data': {'word_list': []}}
        handle_word_result(info)
        answer_lib.add_answer('term', ['value'])
        wrong_memory.record(17, 'term', '', ['value'])
        self.assertEqual(len(list(self.data.iterdir())), 4)
        for path in self.data.iterdir():
            self.assertEqual(path.read_bytes(), b'{')

    def test_invalid_personal_fields_fall_back_individually_without_rewriting(self):
        personal = self.data / 'config.json'
        storage.atomic_write_json(personal, dict(
            min_time=None, max_time='abc', spend_min_time=True, spend_max_time=2**40,
            read=True, play_music='false', music_path=[], accept_encoding='gzip\ninvalid',
            version='9.9.9', self_learn_pool=False))
        original = personal.read_bytes()
        info = PublicInfo(self.root)
        self.assertEqual((info.min_time, info.max_time, info.spend_min_time, info.spend_max_time),
                         (1, 2, 5, 15))
        self.assertEqual((info.read, info._self_learn_pool, info.version), (True, False, '1.0.0'))
        self.assertEqual((info._play_music, info._music_path, info.accept_encoding),
                         (True, '', 'gzip, deflate, br'))
        self.assertEqual(personal.read_bytes(), original)

    def test_invalid_resource_does_not_prevent_personal_settings_loading(self):
        self.config.write_bytes(b'{')
        storage.atomic_write_json(self.data / 'config.json', {'max_time': 7, 'read': True})
        info = PublicInfo(self.root)
        self.assertEqual((info.min_time, info.max_time, info.read), (1, 7, True))
        self.assertEqual(self.config.read_bytes(), b'{')

    def test_settings_commit_before_state_change_and_version_tracks_resources(self):
        info = PublicInfo(self.root)
        original = self.config.read_bytes()
        with patch.object(os, 'replace', side_effect=OSError('disk full')):
            for action in (info.read_seen, lambda: info.ignore_version('2.0.0'),
                           lambda: info.input_info(8, 9, 8, 9, True, 'gzip')):
                with self.assertRaises(OSError):
                    action()
        self.assertEqual((info.min_time, info.read, info.know_version), (1, False, '1.0.0'))
        info.read_seen()
        info.ignore_version('2.0.0')
        info.input_info(8, 9, 8, 9, True, 'gzip')
        self.assertEqual(self.config.read_bytes(), original)
        self.config.write_text(json.dumps(dict(json.loads(original), version='1.1.0')), encoding='utf-8')
        restored = PublicInfo(self.root)
        self.assertEqual((restored.version, restored.min_time, restored.read, restored.know_version),
                         ('1.1.0', 8, True, '2.0.0'))

    def test_word_pool_preserves_local_history_and_can_retry(self):
        self.data.mkdir(parents=True)
        history = self.data / 'word_pool.json'
        history.write_bytes(b'{"legacy":"old"}')
        info = PublicInfo(self.root)
        info.get_word_list_result = {'data': {'word_list': [{'word_zh': 'current', 'word': 'new'}]}}
        with patch.object(os, 'replace', side_effect=OSError('disk full')):
            handle_word_result(info)
        self.assertEqual(info.word_dict, {'legacy': 'old', 'current': 'new'})
        self.assertEqual(PublicInfo(self.root).word_dict, {'legacy': 'old'})
        handle_word_result(info)
        self.assertEqual(PublicInfo(self.root).word_dict, info.word_dict)
        self.assertEqual(json.loads(history.read_bytes()), info.word_dict)

    def test_frozen_app_writes_beside_executable_only(self):
        local = self.root / 'profile'
        app = self.root / 'portable'
        self.enterContext(patch.object(sys, 'executable', str(app / 'Easy_Cidaren.exe')))
        (self.source / 'answer_lib.json').write_bytes(b'{"term":["old"]}')
        original = {p: p.read_bytes() for p in self.source.iterdir()}
        with patch.object(sys, 'frozen', True, create=True), patch.dict(os.environ, LOCALAPPDATA=str(local)):
            self.assertEqual(answer_lib.lookup('term'), ['old'])
            answer_lib.add_answer('term', ['new'])
            wrong_memory.record(17, 'term', '', ['value'])
            info = PublicInfo(self.root)
            info.read_seen()
            info.get_word_list_result = {'data': {'word_list': []}}
            handle_word_result(info)
            self.assertTrue(PublicInfo(self.root).read)
            with patch.object(sys, 'executable', str(self.root / 'second/Easy_Cidaren.exe')):
                self.assertFalse(PublicInfo(self.root).read)
        self.assertFalse(local.exists())
        self.assertEqual({p: p.read_bytes() for p in self.source.iterdir()}, original)
        self.assertEqual({p.name for p in (app / 'runtime/config').iterdir()},
                         {'answer_lib.json', 'wrong_memory.json', 'config.json', 'word_pool.json'})

    def test_source_ignores_old_json_files_even_on_first_write(self):
        for name in ('answer_lib.json', 'word_pool.json', 'wrong_memory.json'):
            storage.atomic_write_json(self.source / name, {'old': ['old'] if name == 'answer_lib.json' else 'old'})
        self.assertIsNone(answer_lib.lookup('old'))
        self.assertEqual(wrong_memory.load_memory(), {})
        info = PublicInfo(self.root)
        self.assertEqual(info.word_dict, {})
        info.get_word_list_result = {'data': {'word_list': []}}
        handle_word_result(info)
        answer_lib.add_answer('new', ['new'])
        wrong_memory.record(17, 'new', '', ['new'])
        for name in ('answer_lib.json', 'word_pool.json', 'wrong_memory.json'):
            self.assertNotIn('old', storage.read_object(self.data / name))
            self.assertIn('old', storage.read_object(self.source / name))

    def test_source_cache_ignores_previous_database(self):
        legacy = self.source / 'word_cache.sqlite3'
        key = ('unit', 'course', 'term')
        with patch.object(word_cache, '_cache_path', return_value=legacy):
            self.assertTrue(word_cache.save(key, {'item': 'old'}))
        original = legacy.read_bytes()
        self.assertIsNone(word_cache.lookup(key))
        self.assertTrue(word_cache.save(key, {'item': 'new'}))
        self.assertEqual(word_cache.lookup(key), {'item': 'new'})
        self.assertEqual(legacy.read_bytes(), original)
