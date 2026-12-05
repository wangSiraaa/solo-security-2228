"""首动标记兼容测试：馆外 PL 谱、本馆 GC 谱、冲突解释、旧谱开盘。"""
import unittest

from gocamp.board import BLACK, WHITE, Play
from gocamp.fixtures import (
    EXTERNAL_BLACK_FIRST_SGF,
    EXTERNAL_WHITE_FIRST_SGF,
    FAMILY_ID,
    build_scenario,
)
from gocamp.sgf import export_sgf, import_sgf, replay_lines


class ExternalPlMarkerTests(unittest.TestCase):
    def test_external_white_first(self):
        # 馆外白先盘：PL[W] 标首动方，开课接到的实际先手是白。
        imported = import_sgf(EXTERNAL_WHITE_FIRST_SGF)
        self.assertEqual(imported.next_color, WHITE)
        self.assertEqual(imported.first_mover_source, "PL")
        self.assertEqual(imported.marker_notes, [])
        # 谱面着法按白先回放得通。
        finals = replay_lines(imported)
        self.assertEqual(len(finals), 1)

    def test_external_black_first(self):
        imported = import_sgf(EXTERNAL_BLACK_FIRST_SGF)
        self.assertEqual(imported.next_color, BLACK)
        self.assertEqual(imported.first_mover_source, "PL")

    def test_invalid_pl_rejected(self):
        with self.assertRaises(ValueError):
            import_sgf("(;GM[1]FF[4]SZ[3]PL[X])")


class InhouseGcMarkerTests(unittest.TestCase):
    def setUp(self):
        self.scn = build_scenario()

    def test_inhouse_gc_marker(self):
        # 本馆谱：GC 注释带 next=，是教具确认的先手。
        text = export_sgf(self.scn.root_empty, BLACK, [], FAMILY_ID,
                          self.scn.root_empty.position_id())
        imported = import_sgf(text)
        self.assertEqual(imported.next_color, BLACK)
        self.assertEqual(imported.first_mover_source, "GC")
        self.assertEqual(imported.marker_notes, [])

    def test_export_writes_standard_pl(self):
        # 导出补写标准 PL，馆外阅读器也能直接读到白先。
        text = export_sgf(self.scn.root_shared, WHITE, [], FAMILY_ID,
                          self.scn.root_shared.position_id())
        self.assertIn("PL[W]", text)
        imported = import_sgf(text)
        self.assertEqual(imported.next_color, WHITE)

    def test_old_score_without_pl_still_opens(self):
        # 旧谱没有 PL：照常开盘，按 GC next= 接先手。
        text = export_sgf(self.scn.root_empty, BLACK, [], FAMILY_ID,
                          self.scn.root_empty.position_id())
        old_text = text.replace("PL[B]", "")
        self.assertNotIn("PL[", old_text)
        imported = import_sgf(old_text)
        self.assertEqual(imported.next_color, BLACK)
        self.assertEqual(imported.first_mover_source, "GC")

    def test_no_marker_at_all_defaults_black(self):
        imported = import_sgf("(;GM[1]FF[4]SZ[3];B[aa];W[bb])")
        self.assertEqual(imported.next_color, BLACK)
        self.assertEqual(imported.first_mover_source, "default")


class ConflictingMarkerTests(unittest.TestCase):
    def test_conflict_resolved_with_reviewable_note(self):
        # 合法标记彼此冲突：PL[W] 对上 GC next=黑。
        scn = build_scenario()
        text = export_sgf(scn.root_empty, BLACK, [], FAMILY_ID,
                          scn.root_empty.position_id())
        conflict_text = text.replace("PL[B]", "PL[W]")
        imported = import_sgf(conflict_text)  # 不抛错，能开盘
        # 以教具确认的本馆 GC 为准。
        self.assertEqual(imported.next_color, BLACK)
        self.assertEqual(imported.first_mover_source, "GC")
        # 冲突解释留档，可回看：两种标记与实际先手都写清。
        self.assertEqual(len(imported.marker_notes), 1)
        note = imported.marker_notes[0]
        self.assertIn("PL", note)
        self.assertIn("GC", note)
        self.assertIn("白", note)
        self.assertIn("黑", note)

    def test_consistent_markers_leave_no_note(self):
        scn = build_scenario()
        text = export_sgf(scn.root_empty, BLACK, [], FAMILY_ID,
                          scn.root_empty.position_id())
        imported = import_sgf(text)  # PL[B] 与 GC next=1 一致
        self.assertEqual(imported.marker_notes, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
