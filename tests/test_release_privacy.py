from contextlib import ExitStack, redirect_stdout
from io import StringIO
import json
import shutil
import subprocess
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from tools import bundle_policy, release


class ReleasePrivacyTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.dist = self.root / "dist"
        self.app = self.dist / "Easy_Cidaren"
        self.app.mkdir(parents=True)
        (self.app / "Easy_Cidaren.exe").write_bytes(b"test")
        self.archive = self.dist / "Easy_Cidaren_1.0.0.zip"
        self.stack.enter_context(patch.multiple(release, DIST_DIR=self.dist, APP_DIR=self.app))
        self.stack.enter_context(patch.object(release, "read_config_versions", return_value=("1.0.0", "1.0.0")))
        self.output = self.stack.enter_context(redirect_stdout(StringIO()))
        shutil.copytree(bundle_policy.ROOT / "config/defaults", self.root / "config/defaults")
        self.stack.enter_context(patch.object(bundle_policy, "ROOT", self.root))
        self.version_file = self.root / "version.txt"
        self.version_file.write_text(
            "filevers=(1, 0, 0, 0) prodvers=(1, 0, 0, 0) "
            "StringStruct(u'FileVersion', u'1.0.0.0') StringStruct(u'ProductVersion', u'1.0.0.0')",
            encoding="utf-8")
        self.stack.enter_context(patch.object(release, "VERSION_TXT", self.version_file))
        self.exe_check = self.stack.enter_context(patch.object(bundle_policy, "_check_executable"))
        internal = self.app / "_internal"
        (internal / "config").mkdir(parents=True)
        for name, data in bundle_policy._defaults(self.root, "1.0.0").items():
            (internal / name).write_bytes(data)
        shutil.copyfile(self.version_file, internal / "version.txt")
        bundle_policy.write_manifest(self.app, bundle_policy.source_digest(self.root),
                                     [p.relative_to(self.app) for p in self.app.rglob('*') if p.is_file()])

    def test_same_version_modified_source_or_executable_blocks_release(self):
        self.assertEqual(release.cmd_package(None), 0)
        (self.root / 'main.py').write_text('changed', encoding='utf-8')
        with self.assertRaises(ValueError):
            bundle_policy.check_archive(self.archive)
        (self.root / 'main.py').unlink()
        (self.app / 'Easy_Cidaren.exe').write_bytes(b'old')
        self.assertEqual(release.cmd_package(None), 1)


    def test_reviewed_resources_and_rejection_of_unreviewed_changes(self):
        files = bundle_policy._defaults(self.root, "1.7.0")
        answers = json.loads(files["config/answer_lib.json"])
        pool = json.loads(files["config/word_pool.json"])
        self.assertEqual((len(answers), len(answers["_word_answers"]), len(pool)), (339, 371, 388))
        self.assertEqual(answers["宣誓"], ["take/swear an oath", "swear an oath"])
        self.assertNotIn("", pool)
        for name in ("answer_lib.json", "word_pool.json"):
            path = self.root / "config/defaults" / name
            original = path.read_bytes()
            path.write_bytes(b'{"private": "local"}')
            with self.assertRaisesRegex(ValueError, "快照审核"):
                bundle_policy._defaults(self.root, "1.7.0")
            path.write_bytes(original)

    def test_legacy_source_changes_require_review(self):
        # 只检查 Git 索引的对象 ID，不读取开发机的运行记录，也不自动同步。
        root = Path(__file__).resolve().parents[1]
        if not (root / ".git").exists():
            self.skipTest("源码归档没有 Git 索引")
        reviewed = {
            "config/answer_lib.json": "a823f2e40586c279c4f31b46fe9aab1bbf909513",
            "config/word_pool.json": "f339fbe7a75bb47407bdc934511c043863c0d1e3",
        }
        for name, expected in reviewed.items():
            actual = subprocess.check_output(["git", "rev-parse", ":" + name], cwd=root, text=True)
            self.assertEqual(actual.strip(), expected, f"{name} 有未审核变更，请按 README 检查发行增量")

    def test_bump_rolls_back_version_resource_if_config_save_fails(self):
        config = self.root / "config/config.json"
        config.write_bytes(b'{"version":"1.0.0","know_version":"1.0.0"}')
        original = self.version_file.read_bytes() + b"\r\n"
        self.version_file.write_bytes(original)
        with patch.object(release, "CONFIG_JSON", config), \
                patch.object(release, "atomic_write_json", side_effect=OSError("disk full")):
            self.assertEqual(release.main(["bump", "1.0.1"]), 1)
        self.assertEqual(self.version_file.read_bytes(), original)
        self.assertEqual(json.loads(config.read_bytes())["version"], "1.0.0")

    def test_only_named_resources_and_public_settings_are_copied(self):
        for folder, names in bundle_policy.RESOURCES.items():
            for name in names:
                file = self.root / folder / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_text("{}", encoding="utf-8")
        settings = self.root / "config/config.json"
        original = {"version": "1.0.0", "know_version": "1.0.0", "userToken": "private", "music_path": "private/music.wav"}
        settings.write_text(json.dumps(original), encoding="utf-8")
        for name in ("get token/fetch_token/token.txt", "get token/fetch_token/capture.log.1",
                     "get token/fetch_token/backup.py", "get token/local.dll",
                     "config/word_cache.sqlite3", "config/wrong_memory.json", "config/backup.json"):
            (self.root / name).write_text("private", encoding="utf-8")
        for name in ("answer_lib.json", "word_pool.json"):
            (self.root / "config" / name).write_text('{"private": "local"}', encoding="utf-8")
        entries = bundle_policy.project_datas(self.root, self.root / "build")
        files = {f"{dest}/{Path(src).name}": Path(src) for src, dest in entries}
        for name in ("config/answer_lib.json", "config/word_pool.json",
                     "get token/fetch_token/addon.py", "get token/词达人token获取.exe"):
            self.assertIn(name, files)
        for source in files.values():
            self.assertNotIn(b"private", source.read_bytes())
        self.assertEqual(json.loads(settings.read_text(encoding="utf-8")), original)
        expected = bundle_policy._defaults(self.root, "1.0.0")
        for name, data in expected.items():
            self.assertEqual(files[name].read_bytes(), data)

    def test_package_refuses_used_directory_without_replacing_previous_zip(self):
        self.archive.write_bytes(b"previous")
        dirty = self.app / "_internal/get token/fetch_token/token.txt"
        dirty.parent.mkdir(parents=True)
        dirty.write_bytes(b"secret")
        self.assertEqual(release.cmd_package(None), 1)
        self.assertEqual(self.archive.read_bytes(), b"previous")
        self.assertNotIn("secret", self.output.getvalue())

    def test_package_checks_final_archive_before_replacement(self):
        self.archive.write_bytes(b"previous")

        def contaminated_archive(base_name, *args, **kwargs):
            with ZipFile(base_name + ".zip", "w") as archive:
                archive.writestr("Easy_Cidaren/_internal/log/logs/app.log", "private")
            return base_name + ".zip"

        with patch.object(release.shutil, "make_archive", side_effect=contaminated_archive):
            self.assertEqual(release.cmd_package(None), 1)
        self.assertEqual(self.archive.read_bytes(), b"previous")

    def test_publish_checks_existing_zip_before_any_gh_call(self):
        names = (
            r"GET TOKEN\fetch_token\TOKEN.TXT", "get token/fetch_token/capture.log.3",
            "get token/unknown.bak", "config/word_cache.sqlite3-wal", "config/wrong_memory.json",
            "config/session.json", "log/logs/app.log", "other/__pycache__/local.pyc",
            "config/config.json",
        )
        with patch.object(release.shutil, "which") as which, patch.object(release.subprocess, "run") as run:
            for name in names:
                with self.subTest(name=name):
                    with ZipFile(self.archive, "w") as archive:
                        archive.writestr("Easy_Cidaren/_internal/" + name, '{"token": "private"}')
                    self.assertEqual(release.cmd_publish(None), 1)
            self.archive.write_bytes(b"invalid zip")
            self.assertEqual(release.cmd_publish(None), 1)
            which.assert_not_called()
            run.assert_not_called()
        self.assertNotIn("private", self.output.getvalue())

    def test_stale_package_and_publish_are_blocked_even_if_filename_matches(self):
        cfg = self.app / "_internal/config/config.json"
        for key in ("version", "know_version"):
            with self.subTest(key=key), patch.object(release.subprocess, "run") as run:
                data = json.loads(bundle_policy._defaults(self.root, "1.0.0")["config/config.json"])
                data[key] = "0.0.1"
                cfg.write_text(json.dumps(data), encoding="utf-8")
                self.assertEqual(release.cmd_package(None), 1)
                shutil.make_archive(str(self.archive.with_suffix("")), "zip", self.dist, self.app.name)
                self.assertEqual(release.cmd_publish(None), 1)
                run.assert_not_called()

    def test_seed_changes_or_missing_files_block_both_stages(self):
        for name in ("config/answer_lib.json", "config/word_pool.json", "version.txt", "config/config.json"):
            path = self.app / "_internal" / name
            original = path.read_bytes()
            for value in (b'{"local": true}', None):
                with self.subTest(name=name, value=value), patch.object(release.subprocess, "run") as run:
                    if value is None:
                        path.unlink()
                    else:
                        path.write_bytes(value)
                    self.assertEqual(release.cmd_package(None), 1)
                    shutil.make_archive(str(self.archive.with_suffix("")), "zip", self.dist, self.app.name)
                    self.assertEqual(release.cmd_publish(None), 1)
                    run.assert_not_called()
                    path.write_bytes(original)

    def test_bad_exe_version_and_source_version_are_blocked(self):
        self.assertEqual(release.cmd_package(None), 0)
        with patch.object(release.subprocess, "run") as run:
            self.exe_check.side_effect = ValueError("版本不符")
            self.assertEqual(release.cmd_package(None), 1)
            self.assertEqual(release.cmd_publish(None), 1)
            self.exe_check.side_effect = None
            self.version_file.write_text("invalid", encoding="utf-8")
            self.assertEqual(release.cmd_package(None), 1)
            self.assertEqual(release.cmd_publish(None), 1)
            run.assert_not_called()

    def test_extra_runtime_directory_and_duplicate_config_are_blocked(self):
        for name in ("runtime/config/answer_lib.json", "_internal/CONFIG/config.json",
                     "backup/config/config.json", "notes.txt", "_internal/backup/config/config.json"):
            with self.subTest(name=name), patch.object(release.subprocess, "run") as run:
                self.assertEqual(release.cmd_package(None), 0)
                with ZipFile(self.archive, "a") as archive:
                    archive.writestr("Easy_Cidaren/" + name, "{}")
                self.assertEqual(release.cmd_publish(None), 1)
                run.assert_not_called()

    def test_clean_package_round_trip(self):
        self.assertEqual(release.cmd_package(None), 0)
        bundle_policy.check_archive(self.archive)
        with ZipFile(self.archive) as archive:
            self.assertIn("Easy_Cidaren/_internal/config/config.json", archive.namelist())
            self.assertIn("Easy_Cidaren/Easy_Cidaren.exe", archive.namelist())


if __name__ == "__main__":
    unittest.main()
