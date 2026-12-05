"""计时席：按读出的开局起表，起/换/停/续四次动作上费单，回执沿原账。

合同条款 → 实现对应：

- 先手随根盘交给计时席：:meth:`TimingDesk.open_table` 直接吃
  :class:`gocamp.sgf.ImportedGame`，按已读出的开局决定首起席（白先真起白席）；
  根盘声明改为另一合法首动时，未开表可重开，初次计时随之改变。
- 计时席档案：两位学生的到课授权（:class:`ArrivalPermit` + 登记到堂）、
  每条线路实际接通的记录（``connection_log``）、老师的暂停批准
  （停表必须出示 :class:`PauseApproval`）。
- 费单：起/换/停/续各次动作都挂在费单上，:meth:`TimingDesk.actions_for`
  凭单查询；停表即按实际走秒实记费用（:class:`FeeRecord`）；
  学生没登记到堂的席是空席，空席收费应停（时间照走、不计费）。
- 计时服务两种：共钟（全场唯一一台获准双路共钟，本铃绑定一桌，铃前不能移）
  与分席（每桌一对本桌独立校过的单路装置）。夜课开场前须用
  :meth:`ClassroomConfig.plan_evening` 定服务；开出的班次承诺
  （:class:`ShiftPromise`，冻结不可改）晚到回条不能改变。
- 回执：共钟当班确认，停表即出双席齐全的收费回单；分席单路装置对停表
  出具的回条要到次班才交来，其余回条当班核。老回执再到沿原账
  （按费单号入原单），不改已发出的承诺。
- 结费：双席收费回单齐全才结得清；缺一席只能开欠费证明
  （:class:`ArrearsProof`），不能把缺一席的记录写成双席结清。
  甲桌式共钟班可当班结清并兑现已约的夜课续场；乙桌式分席班允许课后结费。
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Optional

from .board import BLACK, WHITE, opponent
from .sgf import ImportedGame

# 四次动作：起 / 换 / 停 / 续
START = "start"
SWITCH = "switch"
STOP = "stop"
RESUME = "resume"
ACTION_KINDS = (START, SWITCH, STOP, RESUME)
ACTION_LABELS = {START: "起", SWITCH: "换", STOP: "停", RESUME: "续"}

# 计时服务
SHARED_CLOCK = "shared_clock"  # 共钟：唯一一台获准双路共钟
PER_SEAT = "per_seat"          # 分席：本桌独立校过的单路计时对
SERVICES = (SHARED_CLOCK, PER_SEAT)

# 课别
REGULAR = "regular"  # 常规课（教具室）
EVENING = "evening"  # 夜课

SEATS = (BLACK, WHITE)
SEAT_NAMES = {BLACK: "黑席", WHITE: "白席"}


class TimingError(Exception):
    """计时席通用错误。"""


class ServiceNotPlanned(TimingError):
    """夜课开场前未定本场采用的计时服务。"""


class ClockLocked(TimingError):
    """共钟本铃已接在别桌，本铃前不能移。"""


class ApprovalRequired(TimingError):
    """停表缺老师的暂停批准。"""


class PermitError(TimingError):
    """无到课授权或授权与桌席不符。"""


class SettlementIncomplete(TimingError):
    """缺一席收费回单，不能把记录写成双席结清（欠费证明随异常带出）。"""

    def __init__(self, arrears: "ArrearsProof"):
        self.arrears = arrears
        missing = "、".join(SEAT_NAMES[s] for s in arrears.missing_seats)
        super().__init__(
            f"费单 {arrears.slip_id} 缺 {missing} 收费回单，"
            f"不能写成双席结清；已出欠费证明"
        )


class ContinuationNotRedeemable(TimingError):
    """续场不可兑现（未当班拿到双席齐全的收费回单，或已兑现）。"""


@dataclass(frozen=True)
class ArrivalPermit:
    """到课授权：某生凭此在某桌某席上课。"""

    student_id: str
    table_id: str
    seat: int


@dataclass(frozen=True)
class PauseApproval:
    """老师的暂停批准。"""

    teacher_id: str
    note: str = ""


@dataclass(frozen=True)
class ConnectionRecord:
    """每条线路实际接通的记录。"""

    device_id: str
    table_id: str
    seat: int
    service: str
    shift_id: str
    at: int


@dataclass(frozen=True)
class ClockAction:
    """起/换/停/续一次动作，挂在费单上。"""

    seq: int
    kind: str
    seat: Optional[int]
    at: int
    shift_id: str
    detail: str = ""


@dataclass(frozen=True)
class FeeRecord:
    """一次停表实记的费用（本段增量，单位：秒 / 费）。"""

    stop_seq: int
    seconds: dict   # 席 -> 本段计费秒
    amounts: dict   # 席 -> 本段费用
    shift_id: str


@dataclass(frozen=True)
class Receipt:
    """装置回执/回条；停表回执即收费回单（带实记费用快照）。"""

    receipt_id: str
    fee_slip_id: str
    action_seq: int
    kind: str
    seats: tuple          # 覆盖席别；双席齐全 = (BLACK, WHITE)
    amounts: dict         # 收费回单上的实记费用快照
    device_id: str
    issued_shift: str     # 出具班次
    deliver_shift: str    # 应交班次（晚到回条 = 次班）
    received_shift: Optional[str] = None  # 实际交到班次


@dataclass(frozen=True)
class ShiftPromise:
    """班次承诺：开出即冻结，晚到回条不能改变。"""

    promise_id: str
    shift_id: str
    table_id: str
    class_kind: str
    service: str
    fee_slip_id: str
    first_seat: int
    root_id: str
    first_mover_source: str
    issued_at: int


@dataclass
class FeeSlip:
    """费单：动作、实记费用、已交回执都挂在单上，可凭单查起/换/停/续。"""

    slip_id: str
    table_id: str
    shift_id: str
    post_class_settlement: bool = False  # 允许课后结费
    actions: list = field(default_factory=list)
    fee_records: list = field(default_factory=list)
    receipts: list = field(default_factory=list)

    def totals(self) -> dict:
        """各席累计实记费用。"""
        out = {BLACK: 0, WHITE: 0}
        for rec in self.fee_records:
            for seat, amount in rec.amounts.items():
                out[seat] = out.get(seat, 0) + amount
        return out

    def total(self) -> int:
        return sum(self.totals().values())

    def fee_receipt_seats(self) -> set:
        """收费回单（停表回执）已覆盖的席别。"""
        seats = set()
        for rcpt in self.receipts:
            if rcpt.kind == STOP:
                seats.update(rcpt.seats)
        return seats


@dataclass(frozen=True)
class ArrearsProof:
    """欠费证明：实欠多少、缺哪席回单、是否允许课后结费。"""

    slip_id: str
    table_id: str
    due: dict
    missing_seats: tuple
    post_class_allowed: bool
    issued_at: int


@dataclass(frozen=True)
class Settlement:
    """结清记录：双席收费回单齐全才开得出来。"""

    slip_id: str
    table_id: str
    settled_seats: tuple
    total: int
    shift_id: str
    settled_at: int


@dataclass
class ContinuationVoucher:
    """已约的夜课续场。"""

    voucher_id: str
    table_id: str
    redeemed: bool = False
    redeemed_slip: Optional[str] = None
    redeemed_at: Optional[int] = None


@dataclass
class ClassroomConfig:
    """同一次课堂配置：接常规课和两桌夜课。"""

    config_id: str
    teacher_id: str
    rate_per_second: int = 1
    shared_clock_id: str = "shared-clock-1"
    shared_clock_table: Optional[str] = None  # 唯一获准双路共钟接在哪桌
    seat_pairs: dict = field(default_factory=dict)     # 桌 -> 本桌单路计时对装置号
    permits: dict = field(default_factory=dict)        # 学生 -> 到课授权
    evening_plans: dict = field(default_factory=dict)  # 桌 -> 夜课计时服务
    bell_open: bool = False                            # 本铃是否已开

    def authorize(self, permit: ArrivalPermit) -> None:
        if permit.seat not in SEATS:
            raise PermitError(f"非法席别: {permit.seat!r}")
        self.permits[permit.student_id] = permit

    def add_seat_pair(self, table_id: str, device_id: str) -> None:
        self.seat_pairs[table_id] = device_id

    def move_shared_clock(self, table_id: str) -> None:
        """移共钟：本铃已开就不能移到别桌。"""
        if self.bell_open:
            raise ClockLocked(
                f"唯一获准双路共钟已接在 {self.shared_clock_table}，"
                f"本铃前不能移到 {table_id}"
            )
        self.shared_clock_table = table_id

    def plan_evening(self, table_id: str, service: str) -> None:
        """夜课开场前定本场采用的计时服务。"""
        if service not in SERVICES:
            raise TimingError(f"未知计时服务: {service!r}")
        self.evening_plans[table_id] = service


@dataclass
class _Session:
    """一桌的进行状态（内部）。"""

    table_id: str
    class_kind: str
    service: str
    slip: FeeSlip
    promise: ShiftPromise
    first_seat: int
    root_id: str
    running_seat: Optional[int] = None
    started: bool = False
    on_clock: bool = False  # 是否在走字（停表后为 False）
    last_at: int = 0
    accrued: dict = field(default_factory=lambda: {BLACK: 0, WHITE: 0})
    billed: dict = field(default_factory=lambda: {BLACK: 0, WHITE: 0})
    checked_in: set = field(default_factory=set)  # 已登记到堂的席


def _next_shift_id(shift_id: str) -> str:
    head, sep, tail = shift_id.rpartition("-")
    if sep and tail.isdigit():
        return f"{head}-{int(tail) + 1}"
    return f"{shift_id}-next"


class TimingDesk:
    """计时席：开桌起表、记费、收回执、结费、续场、教师查询。"""

    def __init__(self, config: ClassroomConfig, shift_id: str = "shift-1"):
        self.config = config
        self.shift_id = shift_id
        self._sessions: dict = {}
        self.slips: dict = {}
        self.promises: dict = {}          # 桌 -> 当前班次承诺
        self.promise_history: list = []   # 被重开取代的旧承诺（留档）
        self.connection_log: list = []    # 每条线路实际接通的记录
        self.pause_approvals: list = []   # 老师的暂停批准留档
        self.pending_receipts: list = []  # 次班才交的晚到回条
        self.vouchers: dict = {}
        self.settlements: dict = {}
        self._seq = 0

    def _next_seq(self) -> int:
        self._seq += 1
        return self._seq

    # ---- 开桌 -----------------------------------------------------
    def open_table(self, table_id: str, imported: ImportedGame, *,
                   class_kind: str = REGULAR, service: Optional[str] = None,
                   at: int = 0, post_class_settlement: bool = False) -> ShiftPromise:
        """按已读出的开局开一桌：教具确认的先手随根盘一起交给计时席。

        未开表前若根盘声明改为另一合法首动，可重开——初次计时随之改变。
        """
        existing = self._sessions.get(table_id)
        if existing is not None:
            if existing.started or existing.slip.actions:
                raise TimingError(
                    f"{table_id} 已开课，不能重开；改首动声明须在开表前"
                )
            self.promise_history.append(existing.promise)
        if class_kind == EVENING:
            planned = self.config.evening_plans.get(table_id)
            if planned is None:
                raise ServiceNotPlanned(
                    f"夜课开场前须确定本场采用的计时服务（{table_id} 未定）"
                )
            if service is not None and service != planned:
                raise TimingError(
                    f"夜课服务以开场前所定 {planned} 为准，不能临时改 {service}"
                )
            service = planned
        service = service or PER_SEAT  # 教具室可采用共钟计时，或采用分席时账
        if service not in SERVICES:
            raise TimingError(f"未知计时服务: {service!r}")
        device = self._device_for(table_id, service)

        seq = self._next_seq()
        slip = FeeSlip(
            slip_id=f"SLIP-{self.shift_id}-{table_id}-{seq}",
            table_id=table_id, shift_id=self.shift_id,
            post_class_settlement=post_class_settlement,
        )
        promise = ShiftPromise(
            promise_id=f"PROMISE-{seq}", shift_id=self.shift_id,
            table_id=table_id, class_kind=class_kind, service=service,
            fee_slip_id=slip.slip_id, first_seat=imported.next_color,
            root_id=imported.root_id,
            first_mover_source=imported.first_mover_source, issued_at=at,
        )
        # 每条线路实际接通都留记录。
        for seat in SEATS:
            self.connection_log.append(ConnectionRecord(
                device_id=device, table_id=table_id, seat=seat,
                service=service, shift_id=self.shift_id, at=at,
            ))
        self.slips[slip.slip_id] = slip
        self.promises[table_id] = promise
        self._sessions[table_id] = _Session(
            table_id=table_id, class_kind=class_kind, service=service,
            slip=slip, promise=promise, first_seat=imported.next_color,
            root_id=imported.root_id,
        )
        return promise

    def _device_for(self, table_id: str, service: str) -> str:
        if service == SHARED_CLOCK:
            if self.config.shared_clock_table != table_id:
                raise ClockLocked(
                    f"唯一获准双路共钟接在 {self.config.shared_clock_table}，"
                    f"本铃前不能移到 {table_id}"
                )
            return self.config.shared_clock_id
        device = self.config.seat_pairs.get(table_id)
        if device is None:
            raise TimingError(f"{table_id} 没有本桌独立校过的单路计时对")
        return device

    # ---- 到堂 -----------------------------------------------------
    def check_in(self, table_id: str, student_id: str, at: int = 0) -> None:
        """登记到堂：须持该桌的到课授权，席别以授权为准。"""
        session = self._session(table_id)
        permit = self.config.permits.get(student_id)
        if permit is None or permit.table_id != table_id:
            raise PermitError(f"{student_id} 没有 {table_id} 的到课授权")
        session.checked_in.add(permit.seat)

    # ---- 起 / 换 / 停 / 续 ----------------------------------------
    def start(self, table_id: str, at: int) -> ClockAction:
        """起表：按已读出的开局，先起首动席（白先真起白席）。"""
        session = self._session(table_id)
        if session.started:
            raise TimingError(f"{table_id} 已起表")
        session.started = True
        session.on_clock = True
        session.running_seat = session.first_seat
        session.last_at = at
        action = self._record_action(
            session, START, session.first_seat, at,
            detail=f"按开局声明先起{SEAT_NAMES[session.first_seat]}",
        )
        self._issue_receipts(session, action)
        return action

    def switch(self, table_id: str, at: int) -> ClockAction:
        """换手：当前席停走，对方席起走。"""
        session = self._session(table_id)
        self._require_running(session)
        old = session.running_seat
        self._accrue(session, at)
        session.running_seat = opponent(old)
        action = self._record_action(
            session, SWITCH, session.running_seat, at,
            detail=f"{SEAT_NAMES[old]}→{SEAT_NAMES[session.running_seat]}",
        )
        self._issue_receipts(session, action)
        return action

    def stop(self, table_id: str, at: int,
             approval: Optional[PauseApproval]) -> ClockAction:
        """停表：须老师的暂停批准；停表即按实际走秒实记本段费用。"""
        session = self._session(table_id)
        self._require_running(session)
        if approval is None or approval.teacher_id != self.config.teacher_id:
            raise ApprovalRequired("停表须出示老师的暂停批准")
        self.pause_approvals.append(approval)
        self._accrue(session, at)
        session.on_clock = False
        action = self._record_action(
            session, STOP, session.running_seat, at,
            detail=f"老师批准：{approval.note or '同意暂停'}",
        )
        rate = self.config.rate_per_second
        seconds = {seat: session.accrued[seat] - session.billed[seat]
                   for seat in SEATS}
        amounts = {seat: seconds[seat] * rate for seat in SEATS}
        for seat in SEATS:
            session.billed[seat] = session.accrued[seat]
        session.slip.fee_records.append(FeeRecord(
            stop_seq=action.seq, seconds=seconds, amounts=amounts,
            shift_id=self.shift_id,
        ))
        self._issue_receipts(session, action, amounts=session.slip.totals())
        return action

    def resume(self, table_id: str, at: int) -> ClockAction:
        """续：停表后继续走字。"""
        session = self._session(table_id)
        if not session.started:
            raise TimingError(f"{table_id} 未起表")
        if session.on_clock:
            raise TimingError(f"{table_id} 正在走字，无需续表")
        session.on_clock = True
        session.last_at = at
        action = self._record_action(session, RESUME, session.running_seat, at,
                                     detail="停后续走")
        self._issue_receipts(session, action)
        return action

    # ---- 回执 -----------------------------------------------------
    def advance_shift(self, new_shift_id: str) -> list:
        """进入次班：交付到期的晚到回条，仍沿原费单入账。"""
        self.shift_id = new_shift_id
        delivered, remaining = [], []
        for receipt in self.pending_receipts:
            if receipt.deliver_shift == new_shift_id:
                self._deliver(receipt)
                delivered.append(receipt)
            else:
                remaining.append(receipt)
        self.pending_receipts = remaining
        return delivered

    def receive_receipt(self, receipt: Receipt) -> None:
        """老回执再到：沿原账入原费单，不改已发出的班次承诺。"""
        self.pending_receipts = [
            r for r in self.pending_receipts if r.receipt_id != receipt.receipt_id
        ]
        self._deliver(receipt)

    def _deliver(self, receipt: Receipt) -> None:
        slip = self.slips.get(receipt.fee_slip_id)
        if slip is None:
            raise TimingError(f"回执找不到原费单: {receipt.fee_slip_id}")
        if any(r.receipt_id == receipt.receipt_id for r in slip.receipts):
            raise TimingError(f"回执重复交到: {receipt.receipt_id}")
        slip.receipts.append(replace(receipt, received_shift=self.shift_id))

    def _issue_receipts(self, session: _Session, action: ClockAction,
                        amounts: Optional[dict] = None) -> None:
        device = self._device_for(session.table_id, session.service)
        if action.kind == STOP and session.service == PER_SEAT:
            # 单路装置对这次停表出具的回条要到次班才交来；其余回条当班核。
            next_shift = _next_shift_id(self.shift_id)
            for seat in SEATS:
                self.pending_receipts.append(Receipt(
                    receipt_id=f"RCPT-{self._next_seq()}",
                    fee_slip_id=session.slip.slip_id, action_seq=action.seq,
                    kind=action.kind, seats=(seat,),
                    amounts={seat: (amounts or {}).get(seat, 0)},
                    device_id=device, issued_shift=self.shift_id,
                    deliver_shift=next_shift,
                ))
            return
        if action.kind == STOP:
            seats = SEATS  # 共钟当场确认，出双席齐全的收费回单
        else:
            seats = (action.seat,) if action.seat is not None else SEATS
        self._deliver(Receipt(
            receipt_id=f"RCPT-{self._next_seq()}",
            fee_slip_id=session.slip.slip_id, action_seq=action.seq,
            kind=action.kind, seats=tuple(seats), amounts=dict(amounts or {}),
            device_id=device, issued_shift=self.shift_id,
            deliver_shift=self.shift_id,
        ))

    # ---- 结费与续场 -----------------------------------------------
    def settle(self, fee_slip_id: str, at: int = 0) -> Settlement:
        """结费：双席收费回单齐全才结得清；缺一席只能开欠费证明。"""
        slip = self._slip(fee_slip_id)
        missing = tuple(s for s in SEATS if s not in slip.fee_receipt_seats())
        if missing:
            raise SettlementIncomplete(self.arrears_proof(fee_slip_id, at))
        settlement = Settlement(
            slip_id=slip.slip_id, table_id=slip.table_id, settled_seats=SEATS,
            total=slip.total(), shift_id=self.shift_id, settled_at=at,
        )
        self.settlements[slip.slip_id] = settlement
        return settlement

    def arrears_proof(self, fee_slip_id: str, at: int = 0) -> ArrearsProof:
        """欠费证明：实欠多少、缺哪席回单、是否允许课后结费。"""
        slip = self._slip(fee_slip_id)
        missing = tuple(s for s in SEATS if s not in slip.fee_receipt_seats())
        return ArrearsProof(
            slip_id=slip.slip_id, table_id=slip.table_id, due=slip.totals(),
            missing_seats=missing,
            post_class_allowed=slip.post_class_settlement, issued_at=at,
        )

    def reserve_continuation(self, table_id: str,
                             voucher_id: Optional[str] = None) -> ContinuationVoucher:
        """约一张夜课续场。"""
        voucher_id = voucher_id or f"CONT-{table_id}-{self._next_seq()}"
        voucher = ContinuationVoucher(voucher_id=voucher_id, table_id=table_id)
        self.vouchers[voucher_id] = voucher
        return voucher

    def continuation_status(self, voucher_id: str) -> str:
        """教师查续场仍可兑现情况：redeemed / redeemable / awaiting_receipts。"""
        voucher = self.vouchers[voucher_id]
        if voucher.redeemed:
            return "redeemed"
        return "redeemable" if self._redeemable(voucher) else "awaiting_receipts"

    def redeem_continuation(self, voucher_id: str, at: int = 0) -> ContinuationVoucher:
        """兑现续场：须当班拿到双席齐全的收费回单。"""
        voucher = self.vouchers[voucher_id]
        if voucher.redeemed:
            raise ContinuationNotRedeemable(f"{voucher_id} 已兑现")
        if not self._redeemable(voucher):
            raise ContinuationNotRedeemable(
                f"{voucher_id} 未当班拿到双席齐全的收费回单，不能兑现"
            )
        voucher.redeemed = True
        voucher.redeemed_slip = self._sessions[voucher.table_id].slip.slip_id
        voucher.redeemed_at = at
        return voucher

    def _redeemable(self, voucher: ContinuationVoucher) -> bool:
        session = self._sessions.get(voucher.table_id)
        if session is None:
            return False
        slip = session.slip
        covered = set()
        for rcpt in slip.receipts:
            # 当班拿到的收费回单才算数；次班才交的不作当班兑现依据。
            if rcpt.kind == STOP and rcpt.received_shift == slip.shift_id:
                covered.update(rcpt.seats)
        return all(seat in covered for seat in SEATS)

    # ---- 教师查询 ---------------------------------------------------
    def actions_for(self, fee_slip_id: str) -> list:
        """凭费单查起、换、停、续各次动作。"""
        return list(self._slip(fee_slip_id).actions)

    def unstarted_tables(self) -> list:
        """未开课桌：已排课（夜课计划或已开桌）但未起表的桌。"""
        tables = set(self.config.evening_plans) | set(self._sessions)
        return sorted(
            t for t in tables
            if t not in self._sessions or not self._sessions[t].started
        )

    def promise_for(self, table_id: str) -> ShiftPromise:
        if table_id not in self.promises:
            raise TimingError(f"{table_id} 未开桌")
        return self.promises[table_id]

    # ---- 内部 -------------------------------------------------------
    def _session(self, table_id: str) -> _Session:
        session = self._sessions.get(table_id)
        if session is None:
            raise TimingError(f"{table_id} 未开桌")
        return session

    def _slip(self, fee_slip_id: str) -> FeeSlip:
        slip = self.slips.get(fee_slip_id)
        if slip is None:
            raise TimingError(f"未知费单: {fee_slip_id}")
        return slip

    def _record_action(self, session: _Session, kind: str,
                       seat: Optional[int], at: int, detail: str = "") -> ClockAction:
        action = ClockAction(
            seq=self._next_seq(), kind=kind, seat=seat, at=at,
            shift_id=self.shift_id, detail=detail,
        )
        session.slip.actions.append(action)
        return action

    def _accrue(self, session: _Session, at: int) -> None:
        if at < session.last_at:
            raise TimingError("时间不能倒退")
        if session.on_clock and session.running_seat is not None:
            seat = session.running_seat
            if seat in session.checked_in:
                session.accrued[seat] += at - session.last_at
            # 学生没登记到堂：空席收费应停（时间照走、不计费）。
        session.last_at = at

    @staticmethod
    def _require_running(session: _Session) -> None:
        if not session.started:
            raise TimingError(f"{session.table_id} 未起表")
        if not session.on_clock:
            raise TimingError(f"{session.table_id} 已停表")
