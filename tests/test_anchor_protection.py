"""候选超过容量需要截断时，保住原话单独能找到的可办通道。

稀疏文本与分面召回做秩融合；扩词噪声把候选撑过每路截断位时，
未经词典扩写的原词命中走独立保护路，不参与各路 cap 截断。
"""
from uniformswap.garment_lookup.postings import rank_fuse
from uniformswap.swap_launches.service import head
from uniformswap.household_lookup.service import prepare
from uniformswap.garment_lookup.service import retrieve, collect_hits
from uniformswap.handover_health.contracts import LiveView
from uniformswap.primitives import RequestFrame
from tests import Workspace


class TestAnchorProtection(Workspace):
    def test_verbatim_anchor_survives_channel_truncation(self):
        cap = 4
        lexical = {f'noise{index:02d}': 100 - index for index in range(1, 30)}
        facet = {f'noise{index:02d}': 60 - index for index in range(1, 20)}
        lexical['verbatim-only'] = 0.4  # 原话命中、扩写词下排名垫底
        channels = {'lexical': lexical, 'facet': facet}

        plain, plain_rescued = rank_fuse(channels, cap)
        protected, rescued = rank_fuse(channels, cap, anchors=('verbatim-only',))
        self.assertNotIn('verbatim-only', plain)
        self.assertEqual(plain_rescued, 0)
        self.assertIn('verbatim-only', protected)
        self.assertEqual(rescued, 1)
        self.assertIn('verbatim', protected['verbatim-only'][1])

    def test_anchor_lane_does_not_override_primary_ranking(self):
        # 主路第一名的融合分必须高于同时挂着锚点保底的落后文档：
        # 锚点只防截断，不改写主路排位。
        channels = {'lexical': {'leader': 9.0, 'laggard': 0.1},
                    'facet': {'leader': 8.0, 'laggard': 0.2}}
        fused, rescued = rank_fuse(channels, cap=8, anchors=('laggard',))
        # laggard 已在主路融合集里，锚点不重复捞回、也不加分。
        self.assertEqual(rescued, 0)
        ordering = sorted(fused, key=lambda name: (-fused[name][0], name))
        self.assertEqual(ordering[0], 'leader')
        self.assertGreater(fused['leader'][0], fused['laggard'][0])
        self.assertNotIn('verbatim', fused['laggard'][1])

    def test_pure_anchor_document_ranks_below_every_primary_hit(self):
        # 只靠原话锚点进入融合集的文档，保底分低于任何主路候选。
        channels = {'lexical': {'leader': 9.0}, 'facet': {'leader': 8.0, 'extra': 1.0}}
        fused, rescued = rank_fuse(channels, cap=8, anchors=('verbatim-only',))
        self.assertEqual(rescued, 1)
        self.assertIn('verbatim-only', fused)
        self.assertLess(fused['verbatim-only'][0], min(fused[name][0] for name in ('leader', 'extra')))
        ordering = sorted(fused, key=lambda name: (-fused[name][0], name))
        self.assertEqual(ordering[-1], 'verbatim-only')

    def test_absent_anchors_keep_legacy_fusion_identical(self):
        channels = {'lexical': {'a': 3.0, 'b': 1.0}, 'facet': {'a': 2.0, 'c': 4.0}}
        legacy, rescued = rank_fuse(channels, 12, ())
        self.assertEqual(rescued, 0)
        self.assertEqual(rank_fuse(channels, 12)[0], legacy)

    def test_end_to_end_verbatim_terms_feed_anchor_lane(self):
        self.install_catalog()
        with self.desk.store.transaction() as tx:
            edition = head(tx)
        frame = RequestFrame.read(self.case['normal'], self.reader)
        terms = prepare(frame, edition)
        # 原词必须独立于扩写后的 positive 词表保留下来。
        self.assertTrue(terms.verbatim)
        self.assertIn('旧制服', terms.verbatim)
        retrieval = retrieve(terms, edition, frame, LiveView(edition.number, 0, {}))
        # 锚点路计数与实际挂上 verbatim 标记的文档一致；主路已召回的文档不重复挂锚点。
        self.assertEqual(retrieval.route_counts['verbatim'],
                         sum('verbatim' in hit.routes for hit in retrieval.hits))
        for hit in retrieval.hits:
            if 'verbatim' in hit.routes:
                self.assertEqual(hit.routes, ('verbatim',))

    def test_collect_hits_reports_anchor_lane_size(self):
        self.install_catalog()
        with self.desk.store.transaction() as tx:
            edition = head(tx)
        frame = RequestFrame.read(self.case['normal'], self.reader)
        terms = prepare(frame, edition)
        rows = [edition.rows[name] for name in sorted(edition.rows)]
        _, counts = collect_hits(rows, terms, edition, max(16, frame.size * 4))
        self.assertIn('verbatim', counts)
        self.assertGreaterEqual(counts['verbatim'], 0)

    def test_pipeline_rescues_verbatim_channel_beyond_primary_cutoff(self):
        # 构造一份独立目录：大量“扩展词”通道占满主路截断位，
        # 只有原话词命中的通道排名垫底，必须靠锚点保护路捞回。
        base = self.case['feed']['rows'][0]
        rows = []
        for index in range(24):
            rows.append({**base, 'key': f'noise-{index:02d}', 'revision': 1,
                         'label': f'扩展窗口{index}', 'body': f'扩展词 泛化词 {index}',
                         'tags': ['扩展词', '泛化词']})
        verbatim_row = {**base, 'key': 'verbatim-desk', 'revision': 1,
                        'label': '原话专用窗口', 'body': '只承接原称 旧制服 的家庭',
                        'tags': ['旧制服']}
        feed = {'batch': 'anchor-fixture', 'rows': [*rows, verbatim_row]}
        aliases = [{'term': '旧制服', 'target': '扩展词 泛化词', 'priority': 5}]
        self.desk.stage(feed)
        self.desk.release({'batch': 'anchor-fixture', 'expected': 0,
                           'aliases': aliases, 'at': self.at})
        with self.desk.store.transaction() as tx:
            edition = head(tx)
        # 极小容量，主路 cap 仍远小于噪声通道数。
        frame = RequestFrame.read({**self.case['normal'], 'request': 'anchor-cut', 'limit': 2},
                                  self.reader)
        terms = prepare(frame, edition)
        retrieval = retrieve(terms, edition, frame, LiveView(edition.number, 0, {}))
        keys = {hit.row['key'] for hit in retrieval.hits}
        self.assertIn('verbatim-desk', keys)
        rescued = next(hit for hit in retrieval.hits if hit.row['key'] == 'verbatim-desk')
        self.assertEqual(rescued.routes, ('verbatim',))
        self.assertGreaterEqual(retrieval.route_counts['verbatim'], 1)
