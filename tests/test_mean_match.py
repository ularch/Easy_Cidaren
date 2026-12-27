from types import SimpleNamespace
import importlib.util
import unittest
from unittest.mock import patch

from answer_questions import answer_questions as answers
from util.mean_match import choose_option, groups_match, norm_groups
from util.word_form import match_in_list

_HAS_LEMMINFLECT = importlib.util.find_spec('lemminflect') is not None


def query_result(*means):
    return {'means': [{'mean': m.split(' ', 1)} for m in means]}


class MeanMatchTests(unittest.TestCase):
    def test_pos_prefix_without_dot_is_stripped(self):
        self.assertEqual(norm_groups('noun 依赖，依靠'), {'依赖', '依靠'})
        self.assertEqual(norm_groups('adj. 超然的；冷漠的'), {'超然的', '冷漠的'})

    def test_groups_match_ignores_order_and_pos_format(self):
        cases = [
            ('noun 依赖，依靠', 'noun 依靠，依赖'),
            ('noun 障碍；障碍物', 'noun 障碍物；障碍'),
            ('adj 艰巨的；费力的', 'adj 费力的；艰巨的'),
            ('verb 上下班往返；通勤', 'verb 通勤；上下班往返'),
            ('noun 保养；维修', 'noun 维修；保养'),
        ]
        for option, target in cases:
            with self.subTest(option=option, target=target):
                self.assertTrue(groups_match(option, target))

    def test_choose_option_reordered_means(self):
        exam = {'stem': {'content': 'x {dependence} y', 'remark': '依赖'}}
        options = ['noun 娱乐', 'noun 依赖，依靠', 'noun 保养；维修']
        q = query_result('noun 依靠，依赖')
        self.assertEqual(choose_option(q, exam, options), 'noun 依赖，依靠')

    def test_multi_sense_uses_remark_context(self):
        options = ['adv 单独地', 'noun 可持续性', 'noun 模式；方式', 'noun 单人表演；独奏；独舞']
        q = query_result('adv 单独地', 'noun 独奏；独舞；单人表演')
        solo_exam = {'stem': {'content': 'The song begins with a piano {solo}.',
                              'remark': '这首歌以钢琴独奏开始，然后其它的乐器才逐渐融入进来。'}}
        alone_exam = {'stem': {'content': 'He travelled {solo}.',
                               'remark': '他独自一人旅行。'}}
        self.assertEqual(choose_option(q, solo_exam, options), 'noun 单人表演；独奏；独舞')
        self.assertEqual(choose_option(q, alone_exam, options), 'adv 单独地')

        primary_options = ['adj 首要的；主要的', 'adj 小学的，（教育）初等的', 'adj 附加的；额外的']
        pq = query_result('adj 首要的；主要的', 'adj （教育）初等的，小学的')
        primary_exam = {'stem': {'content': '{Primary} education ran from grades one through six.',
                                 'remark': '初等教育是从一年级到六年级。'}}
        function_exam = {'stem': {'content': 'The {primary} function of our schools is to educate.',
                                  'remark': '学校的主要职能是教育年轻人。'}}
        self.assertEqual(choose_option(pq, primary_exam, primary_options), 'adj 小学的，（教育）初等的')
        self.assertEqual(choose_option(pq, function_exam, primary_options), 'adj 首要的；主要的')


class CompleteSentenceTests(unittest.TestCase):
    def _info(self, tip, lens, words, content=''):
        return SimpleNamespace(exam={'w_tip': tip, 'w_lens': lens, 'stem': {'content': content}},
                               word_list=words, word_means=[])

    @patch.object(answers, '_means_match_score', return_value=0)
    def test_exact_length_wins_over_earlier_plural_candidate(self, _score):
        # 词表中 tow 在 toll 之前: len(tow)+1 == 4 不能提前返回 tows
        info = self._info('to', [4], ['treachery', 'tow', 'toll'])
        self.assertEqual(answers.complete_sentence(info), 'toll')

    def test_plural_fallback_still_works(self):
        info = self._info('to', [4], ['tow'])
        self.assertEqual(answers.complete_sentence(info), 'tows')

    def test_passive_past_participle_inflection(self):
        cases = [
            ('be  {}  by  ...', 'ove', 11, 'overwhelm', 'overwhelmed'),
            ('be  {}  by  ...', 'dom', 9, 'dominate', 'dominated'),
            ('be  {}  by  ...', 'stu', 7, 'stun', 'stunned'),
            ('be  {}  in  …', 'inv', 8, 'involve', 'involved'),
            ('be  {}  by  ...', 'aff', 8, 'affect', 'affected'),
            ('be  {}  as  …', 'ass', 8, 'assess', 'assessed'),
        ]
        with patch.object(answers, '_means_match_score', return_value=0):
            for content, tip, lens, base, expected in cases:
                with self.subTest(base=base):
                    info = self._info(tip, [lens], [base, 'unrelated'], content=content)
                    self.assertEqual(answers.complete_sentence(info), expected)

    def test_prefix_length_collision_uses_remark_meaning(self):
        info = self._info('br', [6], ['bruise', 'broker'])
        with patch.object(answers, '_means_match_score', side_effect=lambda p, w, r: 3 if w == 'broker' else 0):
            self.assertEqual(answers.complete_sentence(info), 'broker')
        info2 = self._info('pro', [7], ['propose', 'proceed'])
        with patch.object(answers, '_means_match_score', side_effect=lambda p, w, r: 4 if w == 'proceed' else 0):
            self.assertEqual(answers.complete_sentence(info2), 'proceed')


class OtherModeFixTests(unittest.TestCase):
    def test_sample_phrase_validation_for_mode32(self):
        # 词典短语必须经选项/空位校验, 打瞌睡的 doze off 不能替代 fall into a doze
        info = SimpleNamespace(exam={'stem': {'content': '_  _  _  _'},
                                     'options': [{'content': w} for w in ['into', 'a', 'doze', 'fall']]})
        self.assertIsNone(answers._build_phrase_answer(info, 'doze off'))
        self.assertEqual(answers._build_phrase_answer(info, 'fall into a doze'), 'fall,into,a,doze')
        info2 = SimpleNamespace(exam={'stem': {'content': '_  _  _'},
                                      'options': [{'content': w} for w in ['repeatedly', 'duty', 'neglect', 'of']]})
        self.assertIsNone(answers._build_phrase_answer(info2, "neglect one's duty"))
        self.assertEqual(answers._build_phrase_answer(info2, 'neglect of duty'), 'neglect,of,duty')

    def test_usage_phrase_fallback_postpone(self):
        info = SimpleNamespace(exam={'stem': {'content': '_  _  _  ...  '},
                                     'options': [{'content': w} for w in ['sth.', 'hardship', 'to', 'postpone']]})
        q_postpone = {'means': [{'mean': ['verb', '延期；推迟'],
                                 'usages': [{'usage': {'text': 'postpone sth', 'cn': '推迟…'},
                                             'phrases_infos': []}]}]}
        q_hardship = {'means': [{'mean': ['noun', '艰难；困苦'], 'usages': []}]}
        answer = answers._usage_phrase_fallback(
            info, '将某事推迟到……', ['postpone', 'hardship', 'sth.', 'to'],
            {'postpone': q_postpone, 'hardship': q_hardship})
        self.assertEqual(answer, 'postpone,sth.,to')

    def test_together_word_uses_original_option_order(self):
        info = SimpleNamespace(
            word_list=['oath', 'crime'],
            source_option=[],
            exam={'stem': {'remark': [{'relation': 'lyric'}, {'relation': 'romantic'}]},
                  'options': [{'content': w} for w in ['lyric', 'toast', 'oath', 'crime', 'romantic']]})
        self.assertEqual(answers.together_word(info), {'lyric': 0, 'romantic': 4})

    @unittest.skipUnless(_HAS_LEMMINFLECT, '需要安装 lemminflect')
    def test_irregular_past_forms(self):
        self.assertEqual(match_in_list('swore', ['swear']), 'swear')
        self.assertEqual(match_in_list('sworn', ['swear']), 'swear')
        self.assertEqual(match_in_list('written', ['write']), 'write')
        self.assertIsNone(match_in_list('swore', ['sword']))


if __name__ == '__main__':
    unittest.main()
