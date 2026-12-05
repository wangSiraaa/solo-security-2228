"""计时席合同测试：起/换/停/续上费单，共钟/分席两路回执，结费与续场。"""
import unittest

from gocamp.board import BLACK, WHITE
from gocamp.fixtures import (
    EXTERNAL_BLACK_FIRST_SGF,
    EXTERNAL_WHITE_FIRST_SGF,
    FAMILY_ID,
    build_scenario,
)
from gocamp.sgf import export_sgf, import_sgf
from gocamp.timing import (
    EVENING,
    PER_SEAT,
    REGULAR,
    RESUME,
    SHARED_CLOCK,
    START,
    STOP,
    SWITCH,
    ApprovalRequired,
    ArrivalPermit,
    ClassroomConfig,
    ClockLocked,
    ContinuationNotRedeemable,
    PauseApproval,
    PermitError,
    ServiceNotPlanned,
    SettlementIncomplete,
    TimingDesk,
    TimingError,
)

TEACHER = "teacher-li"
APPROVAL = PauseApproval(teacher_id=TEACHER, note="课间暂停")


def white_first_game():
    """馆外白先盘（PL[W]）。"""
    return import_sgf(EXTERNAL_WHITE_FIRST_SGF)


def black_first_game():
    return import_sgf(EXTERNAL_BLACK_FIRST_SGF)


def build_config() -> ClassroomConfig:
    """同一次课堂配置：教具室常规课 + 甲乙两桌夜课的设备与授权。"""
    config = ClassroomConfig(config_id="camp-config-1", teacher_id=TEACHER,
                             rate_per_second=1)
    # 唯一一台获准双路共钟接在甲桌；各桌都有本桌校过的单路计时对。
    config.move_shared_clock("甲桌")
    config.add_seat_pair("教具室", "pair-jjs")
    config.add_seat_pair("甲桌", "pair-jia")
    config.add_seat_pair("乙桌", "pair-yi")
    # 两位学生的到课授权（每桌黑白两席）。
    for table, prefix in (("教具室", "reg"), ("甲桌", "jia"), ("乙桌", "yi")):
        config.authorize(ArrivalPermit(f"{prefix}-hei", table, BLACK))
        config.authorize(ArrivalPermit(f"{prefix}-bai", table, WHITE))
    return config


def open_regular(desk, table="教具室", imported=None, service=PER_SEAT, at=0):
    return desk.open_table(table, imported or white_first_game(),
                           class_kind=REGULAR, service=service, at=at)


class OpenAndStartTests(unittest.TestCase):
    def test_white_first_really_starts_white_seat(self):
        # 练习谱写着白先：起表先起白席，白席先走字。
        desk = TimingDesk(build_config())
        promise = open_regular(desk)
        self.assertEqual(promise.first_seat, WHITE)
        self.assertEqual(promise.first_mover_source, "PL")
        desk.check_in("教具室", "reg-hei")
        desk.check_in("教具室", "reg-bai")
        action = desk.start("教具室", at=0)
        self.assertEqual(action.kind, START)
        self.assertEqual(action.seat, WHITE)
        desk.switch("教具室", at=30)  # 白席先走 30 秒才换手
        desk.stop("教具室", at=50, approval=APPROVAL)
        slip = desk.slips[promise.fee_slip_id]
        self.assertEqual(slip.totals(), {BLACK: 20, WHITE: 30})

    def test_declaration_change_alters_initial_timing(self):
        # 根盘声明改为另一合法首动：未开表可重开，初次计时随之改变。
        desk = TimingDesk(build_config())
        first = open_regular(desk, imported=white_first_game())
        self.assertEqual(first.first_seat, WHITE)
        second = open_regular(desk, imported=black_first_game())  # 改声明为黑先
        self.assertEqual(second.first_seat, BLACK)
        self.assertEqual(len(desk.promise_history), 1)  # 旧承诺留档
        desk.check_in("教具室", "reg-hei")
        desk.check_in("教具室", "reg-bai")
        action = desk.start("教具室", at=0)
        self.assertEqual(action.seat, BLACK)  # 初次计时按新声明
        desk.stop("教具室", at=10, approval=APPROVAL)
        slip = desk.slips[second.fee_slip_id]
        self.assertEqual(slip.totals(), {BLACK: 10, WHITE: 0})

    def test_reopen_after_start_rejected(self):
        desk = TimingDesk(build_config())
        open_regular(desk)
        desk.start("教具室", at=0)
        with self.assertRaises(TimingError):
            open_regular(desk, imported=black_first_game())

    def test_connection_log_records_each_line(self):
        # 每条线路实际接通都有记录：两席各一条，装置号与桌号对上。
        desk = TimingDesk(build_config())
        open_regular(desk, service=PER_SEAT)
        log = [r for r in desk.connection_log if r.table_id == "教具室"]
        self.assertEqual(len(log), 2)
        self.assertEqual({r.seat for r in log}, {BLACK, WHITE})
        self.assertTrue(all(r.device_id == "pair-jjs" for r in log))
        self.assertTrue(all(r.service == PER_SEAT for r in log))

    def test_check_in_requires_permit(self):
        desk = TimingDesk(build_config())
        open_regular(desk)
        with self.assertRaises(PermitError):
            desk.check_in("教具室", " outsider ")
        with self.assertRaises(PermitError):
            desk.check_in("教具室", "jia-hei")  # 授权在甲桌，不在教具室


class FeeSlipActionTests(unittest.TestCase):
    def setUp(self):
        self.desk = TimingDesk(build_config())
        self.promise = open_regular(self.desk)
        self.desk.check_in("教具室", "reg-hei")
        self.desk.check_in("教具室", "reg-bai")
        self.slip_id = self.promise.fee_slip_id

    def test_actions_queryable_by_fee_slip(self):
        # 凭费单查起、换、停、续各次动作。
        self.desk.start("教具室", at=0)
        self.desk.switch("教具室", at=30)
        self.desk.stop("教具室", at=50, approval=APPROVAL)
        self.desk.resume("教具室", at=60)
        self.desk.stop("教具室", at=90, approval=APPROVAL)
        kinds = [a.kind for a in self.desk.actions_for(self.slip_id)]
        self.assertEqual(kinds, [START, SWITCH, STOP, RESUME, STOP])

    def test_fees_recorded_actually_per_segment(self):
        # 停表实记费用：每段按实际走秒 × 费率。
        self.desk.start("教具室", at=0)      # 白走
        self.desk.switch("教具室", at=30)    # 白 30，转黑
        self.desk.stop("教具室", at=50, approval=APPROVAL)   # 黑 20
        self.desk.resume("教具室", at=60)    # 黑续走
        self.desk.stop("教具室", at=90, approval=APPROVAL)   # 黑再 30
        slip = self.desk.slips[self.slip_id]
        self.assertEqual(len(slip.fee_records), 2)
        self.assertEqual(slip.fee_records[0].amounts, {BLACK: 20, WHITE: 30})
        self.assertEqual(slip.fee_records[1].amounts, {BLACK: 30, WHITE: 0})
        self.assertEqual(slip.total(), 80)

    def test_stop_requires_teacher_approval(self):
        self.desk.start("教具室", at=0)
        with self.assertRaises(ApprovalRequired):
            self.desk.stop("教具室", at=10, approval=None)
        with self.assertRaises(ApprovalRequired):
            self.desk.stop("教具室", at=10,
                           approval=PauseApproval(teacher_id="substitute"))
        self.desk.stop("教具室", at=10, approval=APPROVAL)
        self.assertEqual(self.desk.pause_approvals, [APPROVAL])  # 批准留档

    def test_empty_seat_charge_stops(self):
        # 盘面恢复而学生没登记到堂：空席收费应停（只黑席登记，白席空）。
        desk = TimingDesk(build_config())
        promise = desk.open_table("教具室", black_first_game(),
                                  class_kind=REGULAR, service=PER_SEAT, at=0)
        desk.check_in("教具室", "reg-hei")  # 白席学生始终没登记到堂
        desk.start("教具室", at=0)       # 黑先，黑走
        desk.switch("教具室", at=20)     # 转白席（空席）
        desk.stop("教具室", at=50, approval=APPROVAL)
        slip = desk.slips[promise.fee_slip_id]
        # 白席走了 30 秒但一分钱不计；黑席实记 20。
        self.assertEqual(slip.totals(), {BLACK: 20, WHITE: 0})


class ReceiptFlowTests(unittest.TestCase):
    def setUp(self):
        self.desk = TimingDesk(build_config())
        self.promise = open_regular(self.desk)  # 分席
        self.desk.check_in("教具室", "reg-hei")
        self.desk.check_in("教具室", "reg-bai")
        self.slip_id = self.promise.fee_slip_id
        self.desk.start("教具室", at=0)
        self.desk.switch("教具室", at=30)
        self.desk.stop("教具室", at=50, approval=APPROVAL)

    def test_per_seat_stop_receipt_arrives_next_shift(self):
        # 单路装置对这次停表出具的回条要到次班才交来；其余回条当班核。
        slip = self.desk.slips[self.slip_id]
        same_shift = [r for r in slip.receipts]
        self.assertTrue(all(r.kind != STOP for r in same_shift))  # 停表回单未到
        self.assertEqual({r.kind for r in same_shift}, {START, SWITCH})
        self.assertEqual(len(self.desk.pending_receipts), 2)  # 双席各一张，次班交

    def test_late_receipts_follow_original_account(self):
        # 老回执再到沿原账：次班交付后挂回原费单。
        self.desk.advance_shift("shift-2")
        slip = self.desk.slips[self.slip_id]
        stop_receipts = [r for r in slip.receipts if r.kind == STOP]
        self.assertEqual(len(stop_receipts), 2)
        self.assertTrue(all(r.fee_slip_id == self.slip_id for r in stop_receipts))
        self.assertTrue(all(r.received_shift == "shift-2" for r in stop_receipts))
        self.assertEqual(self.desk.pending_receipts, [])

    def test_late_receipt_cannot_change_issued_promise(self):
        # 晚到回条不能改变已经发出的班次承诺。
        before = self.desk.promise_for("教具室")
        self.desk.advance_shift("shift-2")
        self.assertEqual(self.desk.promise_for("教具室"), before)

    def test_settle_requires_both_seats(self):
        # 缺一席不能写成双席结清：先只手交一张黑席回单。
        one = next(r for r in self.desk.pending_receipts if r.seats == (BLACK,))
        self.desk.receive_receipt(one)  # 老回执再到，沿原账
        with self.assertRaises(SettlementIncomplete) as ctx:
            self.desk.settle(self.slip_id)
        self.assertEqual(ctx.exception.arrears.missing_seats, (WHITE,))
        self.assertNotIn(self.slip_id, self.desk.settlements)  # 没写成结清
        # 另一席回单到齐才结得清。
        self.desk.advance_shift("shift-2")
        settlement = self.desk.settle(self.slip_id)
        self.assertEqual(settlement.settled_seats, (BLACK, WHITE))
        self.assertEqual(settlement.total, 50)

    def test_arrears_proof_content(self):
        proof = self.desk.arrears_proof(self.slip_id, at=55)
        self.assertEqual(proof.due, {BLACK: 20, WHITE: 30})  # 实欠
        self.assertEqual(proof.missing_seats, (BLACK, WHITE))
        self.assertFalse(proof.post_class_allowed)


class EveningClassTests(unittest.TestCase):
    """甲乙两桌同铃开课：共钟甲桌当班结清兑现续场，分席乙桌课后结费。"""

    def setUp(self):
        self.config = build_config()
        # 夜课开场前须确定本场采用的计时服务。
        self.config.plan_evening("甲桌", SHARED_CLOCK)
        self.config.plan_evening("乙桌", PER_SEAT)
        self.config.bell_open = True  # 同铃开课
        self.desk = TimingDesk(self.config, shift_id="bell-1")

    def _open_evening(self, table):
        post = table == "乙桌"  # 乙桌允许课后结费
        promise = self.desk.open_table(
            table, white_first_game(), class_kind=EVENING, at=0,
            post_class_settlement=post,
        )
        prefix = "jia" if table == "甲桌" else "yi"
        self.desk.check_in(table, f"{prefix}-hei")
        self.desk.check_in(table, f"{prefix}-bai")
        return promise

    def test_evening_service_must_be_planned_before_class(self):
        config = build_config()
        desk = TimingDesk(config, shift_id="bell-1")
        with self.assertRaises(ServiceNotPlanned):
            desk.open_table("甲桌", white_first_game(), class_kind=EVENING, at=0)

    def test_shared_clock_cannot_move_during_bell(self):
        with self.assertRaises(ClockLocked):
            self.config.move_shared_clock("乙桌")  # 本铃前不能移到乙桌
        # 乙桌即便计划用共钟，共钟接在甲桌也开不了桌。
        self.config.plan_evening("乙桌", SHARED_CLOCK)
        with self.assertRaises(ClockLocked):
            self.desk.open_table("乙桌", white_first_game(), class_kind=EVENING,
                                 at=0)
        # 夜课服务以开场前所定为准，不能临时改。
        self.config.plan_evening("乙桌", PER_SEAT)
        with self.assertRaises(TimingError):
            self.desk.open_table("乙桌", white_first_game(), class_kind=EVENING,
                                 service=SHARED_CLOCK, at=0)

    def test_same_config_serves_regular_and_two_evening_tables(self):
        # 同一次课堂配置接常规课和两桌夜课。
        self.desk.open_table("教具室", white_first_game(),
                             class_kind=REGULAR, service=PER_SEAT, at=0)
        pa = self._open_evening("甲桌")
        pb = self._open_evening("乙桌")
        self.assertEqual(pa.service, SHARED_CLOCK)
        self.assertEqual(pb.service, PER_SEAT)
        self.assertEqual(self.desk.unstarted_tables(), ["乙桌", "教具室", "甲桌"])
        self.desk.start("甲桌", at=0)
        self.assertEqual(self.desk.unstarted_tables(), ["乙桌", "教具室"])

    def test_table_a_settles_same_shift_and_redeems_continuation(self):
        pa = self._open_evening("甲桌")
        voucher = self.desk.reserve_continuation("甲桌")  # 已约的夜课续场
        self.desk.start("甲桌", at=0)
        self.desk.switch("甲桌", at=40)
        self.desk.stop("甲桌", at=60, approval=APPROVAL)
        # 共钟当场确认：双席齐全的收费回单当班拿到。
        slip = self.desk.slips[pa.fee_slip_id]
        stop_receipts = [r for r in slip.receipts if r.kind == STOP]
        self.assertEqual(len(stop_receipts), 1)
        self.assertEqual(stop_receipts[0].seats, (BLACK, WHITE))
        settlement = self.desk.settle(pa.fee_slip_id, at=61)
        self.assertEqual(settlement.total, 60)
        # 当班拿到双席齐全回单 → 兑现续场。
        self.assertEqual(self.desk.continuation_status(voucher.voucher_id),
                         "redeemable")
        self.desk.redeem_continuation(voucher.voucher_id, at=62)
        self.assertEqual(self.desk.continuation_status(voucher.voucher_id),
                         "redeemed")

    def test_table_b_settles_after_class_only(self):
        pb = self._open_evening("乙桌")
        voucher = self.desk.reserve_continuation("乙桌")
        self.desk.start("乙桌", at=0)
        self.desk.switch("乙桌", at=40)
        self.desk.stop("乙桌", at=60, approval=APPROVAL)
        # 单路装置的停表回单次班才交：当班结不清，只能开欠费证明。
        with self.assertRaises(SettlementIncomplete) as ctx:
            self.desk.settle(pb.fee_slip_id, at=61)
        proof = ctx.exception.arrears
        self.assertTrue(proof.post_class_allowed)  # 乙桌允许课后结费
        self.assertEqual(proof.due, {BLACK: 20, WHITE: 40})
        self.assertNotIn(pb.fee_slip_id, self.desk.settlements)
        # 不当班拿到回单，续场不能兑现。
        self.assertEqual(self.desk.continuation_status(voucher.voucher_id),
                         "awaiting_receipts")
        with self.assertRaises(ContinuationNotRedeemable):
            self.desk.redeem_continuation(voucher.voucher_id, at=62)
        # 次班回单沿原账交到 → 课后结费。
        self.desk.advance_shift("bell-2")
        settlement = self.desk.settle(pb.fee_slip_id, at=100)
        self.assertEqual(settlement.total, 60)
        # 但续场仍不能凭次班回单兑现（要当班双席齐全）。
        self.assertEqual(self.desk.continuation_status(voucher.voucher_id),
                         "awaiting_receipts")


if __name__ == "__main__":
    unittest.main(verbosity=2)
