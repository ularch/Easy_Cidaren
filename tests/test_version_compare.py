import unittest

from api.update import version_key


class VersionKeyTests(unittest.TestCase):
    def test_minor_version_10_is_newer_than_9(self):
        # 关键回归: 字符串比较会得到 '1.9.0' > '1.10.0'（逐字符比到 '9' > '1'）
        self.assertLess(version_key('1.9.0'), version_key('1.10.0'))

    def test_patch_and_minor_bumps_are_newer(self):
        self.assertLess(version_key('1.6.0'), version_key('1.6.1'))
        self.assertLess(version_key('1.6.9'), version_key('1.7.0'))

    def test_equal_releases_are_equal(self):
        self.assertEqual(version_key('1.6.0'), version_key('1.6.0'))

    def test_short_and_padded_versions_are_equivalent(self):
        # config.json 里是 '1.6.0'，version.txt 里是 '1.6.0.0'，两者必须视为同版本
        self.assertEqual(version_key('1.6'), version_key('1.6.0'))
        self.assertEqual(version_key('1.6.0'), version_key('1.6.0.0'))

    def test_failure_marker_is_older_than_any_release(self):
        # get_update() 失败时返回 '0'，不应被当成"有新版本"
        self.assertLess(version_key('0'), version_key('1.6.0'))

    def test_v_prefix_and_suffix_are_ignored(self):
        self.assertEqual(version_key('v1.6.0'), version_key('1.6.0'))
        self.assertEqual(version_key('1.6.1-beta.2'), version_key('1.6.1'))

    def test_invalid_input_is_treated_as_zero(self):
        self.assertEqual(version_key(''), (0, 0, 0, 0))
        self.assertEqual(version_key(None), (0, 0, 0, 0))

    def test_multi_digit_segments(self):
        self.assertLess(version_key('1.99.0'), version_key('1.100.0'))


if __name__ == '__main__':
    unittest.main()
