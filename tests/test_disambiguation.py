"""俗称消歧：同一俗称在初中/高中与不同互斥层可指向不同通道。

冲突词条按家庭学段和互斥层消歧；消歧证据随查询回执可对账。
词典更新或通道停办后，消歧结果与入口排位随新版一起改判。
"""
from uniformswap.swap_launches.contracts import Edition, alias_entries
from uniformswap.swap_launches.service import head
from uniformswap.household_lookup.service import prepare
from uniformswap.primitives import Problem, RequestFrame
from tests import Workspace


GRADED = [
    {'term': '旧制服', 'target': '初中 换领 通道', 'grade': 'jr', 'priority': 5},
    {'term': '旧制服', 'target': '高中 换领 通道', 'grade': 'sr', 'priority': 5},
    {'term': '旧制服', 'target': '通用 换领 通道', 'priority': 3},
]
LAYERED = [
    {'term': '旧制服', 'target': '柜台 通道', 'allocation': 'counter', 'priority': 5},
    {'term': '旧制服', 'target': '线上 通道', 'allocation': 'online', 'priority': 5},
]


class TestDisambiguation(Workspace):
    def frame(self, query, facts):
        return RequestFrame.read({'request': 'scope-1', 'query': query, 'at': self.at, 'facts': facts},
                                 self.reader)

    def facts(self, **overrides):
        base = {'household': 'family-07', 'grade': 'jr',
                'mutual_group': 'counter', 'prior_campaign': 'none'}
        return {**base, **overrides}

    def test_same_colloquial_term_routes_to_different_channel_by_grade(self):
        edition = Edition(number=7, stamp='scoped', aliases=alias_entries(GRADED))
        junior = prepare(self.frame('办 旧制服', self.facts(grade='jr')), edition)
        senior = prepare(self.frame('办 旧制服', self.facts(grade='sr')), edition)
        self.assertIn('初中', junior.positive)
        self.assertNotIn('高中', junior.positive)
        self.assertIn('高中', senior.positive)
        self.assertNotIn('初中', senior.positive)
        dropped = {item['term']: item for item in junior.disambiguated}
        self.assertEqual(dropped['旧制服']['layer'], 'grade')
        self.assertEqual(dropped['旧制服']['target'], '高中 换领 通道')

    def test_mutual_group_layer_disambiguates_conflicting_entries(self):
        edition = Edition(number=7, stamp='layered', aliases=alias_entries(LAYERED))
        online = prepare(self.frame('旧制服', self.facts(mutual_group='online')), edition)
        counter = prepare(self.frame('旧制服', self.facts(mutual_group='counter')), edition)
        self.assertIn('线上', online.positive)
        self.assertNotIn('柜台', online.positive)
        self.assertEqual(online.disambiguated[0]['layer'], 'allocation')
        self.assertIn('柜台', counter.positive)
        self.assertNotIn('线上', counter.positive)

    def test_scoped_entry_outranks_generic_entry_for_matching_family(self):
        edition = Edition(number=7, stamp='scoped', aliases=alias_entries(GRADED))
        junior = prepare(self.frame('旧制服', self.facts(grade='jr')), edition)
        # 初中家庭拿到精确作用域的解释，而不是低优先级的通用解释。
        self.assertIn('初中', junior.positive)
        self.assertNotIn('通用', junior.positive)

    def test_context_without_scope_keeps_every_scope_available(self):
        edition = Edition(number=7, stamp='scoped', aliases=alias_entries(GRADED))
        open_frame = RequestFrame.read({'request': 'scope-2', 'query': '旧制服',
                                        'at': self.at, 'facts': {}}, self.reader)
        terms = prepare(open_frame, edition)
        # 没有家庭上下限时不做作用域过滤：所有词条都可参与匹配，
        # 同一俗称的多个替换仍按既有优先级规则只取最高优先级的一个。
        self.assertEqual(terms.disambiguated, ())
        self.assertTrue(set(terms.positive) & {'初中', '高中', '通用'})

    def test_overlapping_windows_are_conflicts_only_inside_one_scope(self):
        # 同学段、同层级的同名词条时间窗重叠仍然是冲突。
        with self.assertRaisesRegex(Problem, 'OVERLAPPING_ALIASES'):
            alias_entries([
                {'term': '旧制服', 'target': '甲', 'grade': 'jr', 'from': 0, 'until': 100},
                {'term': '旧制服', 'target': '乙', 'grade': 'jr', 'from': 50, 'until': 150},
            ])
        # 不同消歧层的同名俗称允许窗口重叠并存。
        allowed = alias_entries([
            {'term': '旧制服', 'target': '甲', 'grade': 'jr', 'from': 0, 'until': 100},
            {'term': '旧制服', 'target': '乙', 'grade': 'sr', 'from': 50, 'until': 150},
        ])
        self.assertEqual(len(allowed), 2)

    def test_unknown_scope_is_rejected_at_publication(self):
        with self.assertRaisesRegex(Problem, 'ALIAS_SCOPE_OUT_OF_DOMAIN'):
            alias_entries([{'term': '旧制服', 'target': '甲', 'grade': 'college'}])

    def test_receipt_carries_disambiguation_and_verbatim_evidence(self):
        self.install_catalog()
        result = self.desk.lookup(self.case['normal'], self.reader)
        evidence = result['query']
        self.assertIn('disambiguated', evidence)
        self.assertIn('verbatim_terms', evidence)
        # “办 旧制服”里的原话词必须保留为锚点证据。
        self.assertIn('旧制服', evidence['verbatim_terms'])

    def test_dictionary_republish_rejudges_disambiguation_and_ranking_together(self):
        # 第一版词典：俗称在初中指向通用换领词。
        first = [{'term': '旧制服', 'target': '校服 换领', 'priority': 5}]
        self.desk.stage(self.case['feed'])
        self.desk.release({'batch': self.case['feed']['batch'], 'expected': 0,
                           'aliases': first, 'at': self.at})
        before = self.desk.lookup(self.case['normal'], self.reader)
        self.assertNotIn('复核', before['query']['effective'])

        # 第二版：同一俗称在初中家庭的学段下改指复核通道。
        rescoped = [{'term': '旧制服', 'target': '校服 换领 复核',
                     'grade': 'jr', 'priority': 7}]
        with self.desk.store.transaction() as tx:
            edition_one = head(tx).number
        self.desk.release({'expected': edition_one, 'aliases': rescoped, 'at': self.at + 60})
        after = self.desk.lookup({**self.case['normal'], 'request': 're-scoped',
                                  'at': self.at + 60}, self.reader)
        self.assertEqual(set(after['versions'].values()), {edition_one + 1})
        self.assertIn('复核', after['query']['effective'])
        self.assertNotEqual(after['settings_stamp'], before['settings_stamp'])

    def test_channel_closure_removes_route_without_breaking_disambiguation(self):
        self.install_catalog()
        self.install_observations()
        live = self.desk.lookup(self.case['normal'], self.reader)
        target = live['rows'][0]['key']
        self.desk.update({'event': 'halt', 'kind': 'block', 'target': target,
                          'revision': live['rows'][0]['revision'], 'at': self.at, 'data': {}})
        after = self.desk.lookup({**self.case['normal'], 'request': 'after-halt'}, self.reader)
        self.assertNotIn(target, {row['key'] for row in after['rows']})
        # 停办只动可见集合，词典消歧证据仍然按家庭学段给出。
        self.assertIn('verbatim_terms', after['query'])
