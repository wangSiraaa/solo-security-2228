"""端到端演示 CLI：离线教具制备、离馆裁定、挂起补件、SGF 合规。

运行：
    python -m gocamp.demo scenario     打印同盘异史两份私谱与触发手结论
    python -m gocamp.demo offline      演示离馆后两种合法应对均可离线裁定
    python -m gocamp.demo pending      演示未取证局面挂起、补见证后放行
    python -m gocamp.demo quota        演示有限答询名额（不能预签所有争点）
    python -m gocamp.demo history      演示改历史翻转结论、换根/换目标直接办理
    python -m gocamp.demo replay       另一台落子器实际回放导出 SGF
    python -m gocamp.demo sgf          演示已交分支可被阅读器解析、旧谱被拒
    python -m gocamp.demo pl           读谱试验：馆外 PL 谱与本馆 GC 谱的实际先手
    python -m gocamp.demo timing       常规课计时：白先起白席、起换停续上费单
    python -m gocamp.demo evening      夜课两桌：共钟当班结清、分席课后结费
    python -m gocamp.demo handin       交课版本终验：回归读谱、重试费单、新根盘开课
"""
from __future__ import annotations

from .arbiter import PENDING, ALLOWED, FORBIDDEN, LOCAL_DENIED, QuotaExceeded, ScopeViolation
from .board import BLACK, WHITE, Play
from .fixtures import (
    EXTERNAL_BLACK_FIRST_SGF,
    EXTERNAL_WHITE_FIRST_SGF,
    FAMILY_ID,
    build_offline_judge,
    build_scenario,
    issue_training_attestations,
)
from .game import RepetitionViolation
from .sgf import COLOR_NAMES, export_sgf, import_sgf, replay_lines
from .timing import (
    ACTION_LABELS,
    EVENING,
    PER_SEAT,
    REGULAR,
    SEAT_NAMES,
    SHARED_CLOCK,
    ArrivalPermit,
    ClassroomConfig,
    ClockLocked,
    PauseApproval,
    SettlementIncomplete,
    TimingDesk,
)

KEY = b"training-archive-demo-key"
REASON_TEXT = {
    ALLOWED: "准（有范围内见证）",
    FORBIDDEN: "禁（旧私史已见此局）",
    LOCAL_DENIED: "禁（本地会话已见此局）",
    PENDING: "挂起（无见证，待补）",
}


def _print_ruling(title, ruling):
    print(f"  {title}: {REASON_TEXT.get(ruling.reason, ruling.reason)} "
          f"accepted={ruling.accepted} captured={ruling.captured}")


def cmd_scenario():
    scn = build_scenario()
    print(f"练习题族 {FAMILY_ID}（{scn.h1.size} 路，整盘同形禁例）")
    print("公开着法（从空盘到共享当前盘）:")
    for i, rec in enumerate(scn.h1.moves, 1):
        print(f"  {i:>2}. {rec.play.color} {rec.play.point} 提 {rec.captured}")
    print("\n共享当前盘：")
    print(scn.root_shared.text())
    print(f"公布口径提子数 H1={scn.h1.published_captures()} H2={scn.h2.published_captures()}"
          "（字段可公布，但外借见证默认不带，避免口径差异外泄）")
    print(f"私史 seen 规模：H1={len(scn.h1.seen)}  H2={len(scn.h2.seen)}（差异留馆）")
    print(f"\n触发手 {scn.trigger.color} {scn.trigger.point}：")
    try:
        scn.h1.check_play(scn.trigger)
    except RepetitionViolation:
        print("  H1 长私史：重现旧局 -> 禁")
    try:
        scn.h2.check_play(scn.trigger)
        print("  H2 短私史：私史仅含根，无旧局可撞 -> 准")
    except RepetitionViolation as exc:  # pragma: no cover
        print(f"  H2 异常: {exc}")
    print(f"另一种合法应对：{scn.alternative.color} {scn.alternative.point}")


def _find_local_cycle(judge, handle):
    """找一组 (回着手, 后续手)，回着手的目标局面已在本会话出现。"""
    sess = judge.session(handle)
    board = sess.replay_board()
    color = sess.next_color
    for p in board.raw_legal_moves(color):
        if p.is_pass():
            continue
        b2, _ = board.play(p)
        if b2.position_id() not in sess.seen:
            continue
        for q in b2.raw_legal_moves(3 - color):
            if q.is_pass():
                continue
            try:
                b3, _ = b2.play(q)
            except Exception:
                continue
            if b3.position_id() == board.position_id():
                return p, q
    return None


def cmd_offline():
    scn = build_scenario()
    atts = issue_training_attestations(scn)
    judge = build_offline_judge(scn, atts)
    r1 = scn.root_shared.position_id()
    print("离馆，仅持外借包（无根私史、无 seen 集合）")
    print(f"获准根 {len(judge.roots)} 个，见证 {len(judge.attestations)} 条\n")

    # 两种合法应对要从同一局面各自独立裁定，因此各开一个并行会话。
    handle_a = judge.start_session(r1)
    r_trig = judge.adjudicate(handle_a, scn.trigger)
    _print_ruling("应对一（触发手）", r_trig)
    assert r_trig.accepted

    handle_b = judge.start_session(r1)  # 第二个并行会话，回到同一根局面
    r_alt = judge.adjudicate(handle_b, scn.alternative)
    _print_ruling("应对二", r_alt)
    assert r_alt.accepted

    # 本地重复：从会话当前局面找一个回到本会话已见局面的实着。
    # 小棋盘上局部劫争的回着手目标就是根/已见局面，收件席无需馆方见证即可拒。
    cycle = _find_local_cycle(judge, handle_a)
    assert cycle is not None
    first, second = cycle
    r_local = judge.adjudicate(handle_a, first)
    _print_ruling("局部循环回着手（目标已在本会话出现）", r_local)
    assert not r_local.accepted and r_local.reason == LOCAL_DENIED


def cmd_pending():
    # 名额留足，保证“挂起”是因教练只选了部分候选，而不是名额耗尽。
    scn = build_scenario(quota=8)
    # 只取触发手的两条见证，第二种应对故意不取证。
    atts = issue_training_attestations(scn)[:2]
    judge = build_offline_judge(scn, atts)
    r1 = scn.root_shared.position_id()
    handle = judge.start_session(r1)

    r_pending = judge.adjudicate(handle, scn.alternative)
    _print_ruling("未取证的第二种应对", r_pending)
    assert not r_pending.accepted and r_pending.reason == PENDING

    # 补一条该候选的见证后重新裁定。
    supplement = scn.arbiter.issue(
        FAMILY_ID, "H2-short-history", scn.alternative_subject, anonymous=True
    )
    r_ok = judge.accept_pending(handle, scn.alternative, supplement)
    _print_ruling("补见证后", r_ok)
    assert r_ok.accepted


def cmd_history():
    """改掉触发旧局的历史，原分支结论翻转；恢复私谱/换根则可直接办理。"""
    scn = build_scenario()
    r1 = scn.root_shared.position_id()
    trigger = scn.trigger

    # 1) 完整私史 H1：触发手撞旧局，馆方出“禁”。
    att_long = scn.arbiter.issue(
        FAMILY_ID, "H1-full-history", scn.trigger_subject, anonymous=True
    )
    print(f"完整私史 H1 对触发手 {trigger.point} 的见证：{att_long.verdict}")
    assert att_long.verdict == FORBIDDEN

    # 2) 改掉这段历史：从共享盘重新开题（私史仅含根），同一手不再撞旧局。
    #    这对应“改掉会触发同形的历史，原解相应分支须改变”。
    att_short = scn.arbiter.issue(
        FAMILY_ID, "H2-short-history", scn.trigger_subject, anonymous=True
    )
    print(f"改掉历史后（仅以共享盘开题）同一手的见证：{att_short.verdict}")
    assert att_short.verdict == ALLOWED

    # 3) 恢复私谱后只切换目标：换一个候选局面，馆方仍有依据，可直接办理。
    other = scn.alternative
    att_other = scn.arbiter.issue(
        FAMILY_ID, "H2-short-history", scn.alternative_subject, anonymous=True
    )
    print(f"恢复私谱、仅把目标切换为 {other.point}：{att_other.verdict}（可直接办理）")
    assert att_other.verdict == ALLOWED

    # 4) 从另一获准根（空盘 R0）开题，服务对该根有私史依据，亦可直接办理。
    att_r0 = scn.arbiter.issue(
        FAMILY_ID, "H1-full-history", scn.trigger_subject, anonymous=True
    )
    print(f"改从另一获准根（空盘 R0）开题，同一候选：{att_r0.verdict}（按 H1 私史办理）")
    assert att_r0.root_id == scn.root_empty.position_id()

    # 5) 若要求对一个从未取证、且不在任何获准根私史内的候选出件，
    #    收件席只能挂起——指出要补的是哪一次见证。
    judge = build_offline_judge(scn, [att_short])
    handle = judge.start_session(r1)
    missing = judge.adjudicate(handle, other)
    print(f"缺少备选目标的见证时离线裁定：{missing.reason}，"
          f"须补 subject={missing.subject_id[:16]}… 的见证")
    assert missing.reason == PENDING


def cmd_replay():
    """另一台落子器实际回放导出的 SGF，逐手复算提子并校验终盘。"""
    from .replayer import Replayer
    scn = build_scenario()
    r1 = scn.root_shared.position_id()
    sgf = export_sgf(
        scn.root_shared, scn.root_shared_color,
        [[scn.trigger], [scn.alternative]],
        FAMILY_ID, r1,
    )
    judge = build_offline_judge(scn, issue_training_attestations(scn))
    imported = import_sgf(sgf, judge=judge)
    for branch in Replayer().replay_all(imported):
        print(f"分支 {branch.index}：{branch.moves} 手，"
              f"累计提子 {branch.total_captured}，逐手提 {branch.per_move_captures}")
        print(branch.final_board.text())


def cmd_quota():
    scn = build_scenario(quota=1)
    scn.arbiter.issue(FAMILY_ID, "H2-short-history",
                      scn.trigger_subject, anonymous=True)
    print("单课名额=1，已用 1 次；第二次取见证：")
    try:
        scn.arbiter.issue(FAMILY_ID, "H2-short-history",
                          scn.alternative_subject, anonymous=True)
    except QuotaExceeded as exc:
        print(f"  拒绝：{exc}")
    print("结论：单课路线不能预签所有开局的所有争点；需要全争点须申请可换题教具。")


def cmd_sgf():
    scn = build_scenario()
    r1 = scn.root_shared.position_id()
    sgf = export_sgf(
        setup=scn.root_shared,
        next_color=scn.root_shared_color,
        lines=[[scn.trigger], [scn.alternative]],
        family_id=FAMILY_ID,
        root_id=r1,
        comments=["触发手分支（R1 下获准）", "第二种应对分支"],
    )
    print("导出的 SGF（普通阅读器可打开）：")
    print(sgf, "\n")

    atts = issue_training_attestations(scn)
    judge = build_offline_judge(scn, atts)
    imported = import_sgf(sgf, judge=judge)
    finals = replay_lines(imported)
    print(f"导入校验通过：{len(imported.lines)} 条分支，终盘 {len(finals)} 个")

    # 未许可旧谱：伪造一个族号/根不匹配的 SGF。
    rogue = export_sgf(
        setup=scn.root_shared, next_color=scn.root_shared_color,
        lines=[[scn.trigger]], family_id="other-family",
        root_id="pos:rogue",
    )
    try:
        import_sgf(rogue, judge=judge)
    except ScopeViolation as exc:
        print(f"未许可旧谱被拒：{type(exc).__name__}: {exc}")


def cmd_pl():
    """读谱试验：分别导馆外 PL 谱与本馆 GC 谱，记开课接到的实际先手。"""
    scn = build_scenario()
    r0 = scn.root_empty.position_id()

    def show(title, imported):
        print(f"  {title}: 实际先手={COLOR_NAMES[imported.next_color]}先 "
              f"（来源 {imported.first_mover_source}）")
        for note in imported.marker_notes:
            print(f"    回看解释: {note}")

    print("馆外公开谱（标准 PL 标首动方）：")
    show("白先盘 PL[W]", import_sgf(EXTERNAL_WHITE_FIRST_SGF))
    show("黑先盘 PL[B]", import_sgf(EXTERNAL_BLACK_FIRST_SGF))

    print("\n本馆谱（GC 注释带 next=，导出亦补写标准 PL）：")
    inhouse_text = export_sgf(scn.root_empty, BLACK, [], FAMILY_ID, r0)
    show("本馆 GC 谱", import_sgf(inhouse_text))

    print("\n旧谱没有 PL 也照常开盘：")
    old_text = inhouse_text.replace("PL[B]", "")
    assert "PL[" not in old_text
    show("无 PL 旧谱", import_sgf(old_text))

    print("\n合法标记彼此冲突：PL[W] 对上 GC next=黑，以教具确认的本馆 GC 为准：")
    conflict_text = inhouse_text.replace("PL[B]", "PL[W]")
    conflicted = import_sgf(conflict_text)
    show("冲突谱", conflicted)
    assert conflicted.next_color == BLACK and conflicted.marker_notes

    print("\n先手随根盘一起交给计时席：open_table 直接吃 ImportedGame，"
          "白先盘会把白席作为首起席（见 demo timing）。")


def _named(amounts):
    """把 {席号: 费用} 打成 {黑席: .., 白席: ..} 便于宣读。"""
    return {SEAT_NAMES[s]: v for s, v in amounts.items()}


def _regular_config():
    """常规课配置：教具室 + 空席桌 + 声明桌，各配本桌单路对与到课授权。"""
    config = ClassroomConfig(config_id="camp-regular", teacher_id="teacher-li",
                             rate_per_second=1)
    for table, dev in (("教具室", "pair-jjs"), ("空席桌", "pair-kx"),
                       ("声明桌", "pair-sm")):
        config.add_seat_pair(table, dev)
    for table, prefix in (("教具室", "reg"), ("空席桌", "kx"), ("声明桌", "sm")):
        config.authorize(ArrivalPermit(f"{prefix}-hei", table, BLACK))
        config.authorize(ArrivalPermit(f"{prefix}-bai", table, WHITE))
    return config


def cmd_timing():
    """常规课计时：白先真起白席，起/换/停/续上费单，晚到回执沿原账。"""
    config = _regular_config()
    desk = TimingDesk(config, shift_id="shift-1")
    approval = PauseApproval(teacher_id="teacher-li", note="课间暂停")

    imported = import_sgf(EXTERNAL_WHITE_FIRST_SGF)
    print(f"开桌：{imported.first_mover_source} 谱声明{COLOR_NAMES[imported.next_color]}先"
          f" → 首起{SEAT_NAMES[imported.next_color]}（白先真起白席）")
    promise = desk.open_table("教具室", imported, class_kind=REGULAR,
                              service=PER_SEAT, at=0)
    slip_id = promise.fee_slip_id
    desk.check_in("教具室", "reg-hei")
    desk.check_in("教具室", "reg-bai")
    desk.start("教具室", at=0)
    desk.switch("教具室", at=30)
    desk.stop("教具室", at=50, approval=approval)
    desk.resume("教具室", at=60)
    desk.switch("教具室", at=80)
    desk.stop("教具室", at=110, approval=approval)

    print(f"\n凭费单 {slip_id} 查起/换/停/续：")
    for a in desk.actions_for(slip_id):
        print(f"  #{a.seq} {ACTION_LABELS[a.kind]} t={a.at} "
              f"席={SEAT_NAMES.get(a.seat, '-')} {a.detail}")
    slip = desk.slips[slip_id]
    print(f"实记费用：{_named(slip.totals())} 共 {slip.total()}")

    print("\n分席单路装置的停表回单次班才交，当班结不清：")
    try:
        desk.settle(slip_id, at=111)
    except SettlementIncomplete as exc:
        proof = exc.arrears
        missing = [SEAT_NAMES[s] for s in proof.missing_seats]
        print(f"  欠费证明：缺 {missing} 收费回单，实欠 {_named(proof.due)}")
    desk.advance_shift("shift-2")
    settlement = desk.settle(slip_id, at=200)
    print(f"  次班回执沿原账交到 → 结清，实收 {settlement.total}")

    print("\n盘面恢复而学生没登记到堂：空席收费应停")
    p2 = desk.open_table("空席桌", import_sgf(EXTERNAL_BLACK_FIRST_SGF),
                         class_kind=REGULAR, service=PER_SEAT, at=0)
    desk.check_in("空席桌", "kx-hei")  # 白席学生始终没登记到堂
    desk.start("空席桌", at=0)
    desk.switch("空席桌", at=20)   # 白席空走 30 秒
    desk.stop("空席桌", at=50, approval=approval)
    print(f"  白席空走 30 秒不计费，实记 {_named(desk.slips[p2.fee_slip_id].totals())}")

    print("\n根盘声明改为另一合法首动 → 初次计时改变：")
    desk2 = TimingDesk(config, shift_id="shift-1")
    p_old = desk2.open_table("声明桌", import_sgf(EXTERNAL_WHITE_FIRST_SGF),
                             class_kind=REGULAR, service=PER_SEAT, at=0)
    p_new = desk2.open_table("声明桌", import_sgf(EXTERNAL_BLACK_FIRST_SGF),
                             class_kind=REGULAR, service=PER_SEAT, at=0)
    print(f"  原承诺首起{SEAT_NAMES[p_old.first_seat]}"
          f" → 改声明后首起{SEAT_NAMES[p_new.first_seat]}")


def cmd_evening():
    """夜课两桌同铃开课：共钟甲桌当班结清兑现续场，分席乙桌课后结费。"""
    config = ClassroomConfig(config_id="camp-evening", teacher_id="teacher-li",
                             rate_per_second=2)
    config.move_shared_clock("甲桌")  # 现场唯一获准双路共钟接在甲桌
    for table, dev in (("教具室", "pair-jjs"), ("甲桌", "pair-jia"),
                       ("乙桌", "pair-yi")):
        config.add_seat_pair(table, dev)
    for table, prefix in (("教具室", "reg"), ("甲桌", "jia"), ("乙桌", "yi")):
        config.authorize(ArrivalPermit(f"{prefix}-hei", table, BLACK))
        config.authorize(ArrivalPermit(f"{prefix}-bai", table, WHITE))
    # 夜课开场前须确定本场采用的计时服务。
    config.plan_evening("甲桌", SHARED_CLOCK)
    config.plan_evening("乙桌", PER_SEAT)
    config.bell_open = True  # 同铃开课
    desk = TimingDesk(config, shift_id="bell-1")
    approval = PauseApproval(teacher_id="teacher-li", note="夜课暂停")

    print("本铃期间共钟不能移到乙桌：")
    try:
        config.move_shared_clock("乙桌")
    except ClockLocked as exc:
        print(f"  拒绝：{exc}")

    # 同一次课堂配置接常规课和两桌夜课。
    imported = import_sgf(EXTERNAL_WHITE_FIRST_SGF)
    desk.open_table("教具室", imported, class_kind=REGULAR, service=PER_SEAT, at=0)
    pa = desk.open_table("甲桌", imported, class_kind=EVENING, at=0)
    pb = desk.open_table("乙桌", imported, class_kind=EVENING, at=0,
                         post_class_settlement=True)  # 乙桌允许课后结费
    print(f"\n教师查未开课桌：{desk.unstarted_tables()}")
    for table, prefix in (("教具室", "reg"), ("甲桌", "jia"), ("乙桌", "yi")):
        desk.check_in(table, f"{prefix}-hei")
        desk.check_in(table, f"{prefix}-bai")

    voucher = desk.reserve_continuation("甲桌")  # 已约的夜课续场
    print(f"\n甲桌（共钟，{pa.promise_id}）：")
    desk.start("甲桌", at=0)
    desk.switch("甲桌", at=40)
    desk.stop("甲桌", at=60, approval=approval)
    settlement_a = desk.settle(pa.fee_slip_id, at=61)
    print(f"  共钟当场确认，双席齐全收费回单当班拿到 → 当班结清 实收 {settlement_a.total}")
    desk.redeem_continuation(voucher.voucher_id, at=62)
    print(f"  续场 {voucher.voucher_id}：{desk.continuation_status(voucher.voucher_id)}")

    print(f"\n乙桌（分席，{pb.promise_id}）：")
    desk.start("乙桌", at=0)
    desk.switch("乙桌", at=40)
    desk.stop("乙桌", at=60, approval=approval)
    promise_before = desk.promise_for("乙桌")
    try:
        desk.settle(pb.fee_slip_id, at=61)
    except SettlementIncomplete as exc:
        proof = exc.arrears
        missing = [SEAT_NAMES[s] for s in proof.missing_seats]
        print(f"  单路装置停表回单次班才交 → 欠费证明：缺 {missing}，"
              f"实欠 {_named(proof.due)}，允许课后结费={proof.post_class_allowed}")
    delivered = desk.advance_shift("bell-2")
    same = desk.promise_for("乙桌") == promise_before
    print(f"  次班交到 {len(delivered)} 张回单沿原账入原单；班次承诺不变={same}")
    settlement_b = desk.settle(pb.fee_slip_id, at=100)
    print(f"  课后结费：实收 {settlement_b.total}")

    print(f"\n教师查：未开课桌={desk.unstarted_tables()}，"
          f"甲桌续场={desk.continuation_status(voucher.voucher_id)}")


def cmd_handin():
    """交课版本终验：回归读谱、重试原费单、新学生另一根盘开课、回看实收。"""
    print("== 1) 馆内外各一局回归谱 ==")
    scn = build_scenario()
    judge = build_offline_judge(scn, issue_training_attestations(scn))
    external = import_sgf(EXTERNAL_WHITE_FIRST_SGF)
    inhouse_text = export_sgf(scn.root_shared, scn.root_shared_color,
                              [[scn.trigger]], FAMILY_ID,
                              scn.root_shared.position_id())
    inhouse = import_sgf(inhouse_text, judge=judge)
    assert external.next_color == WHITE and external.first_mover_source == "PL"
    assert inhouse.next_color == scn.root_shared_color
    assert inhouse.first_mover_source == "GC"
    print(f"  馆外谱：{COLOR_NAMES[external.next_color]}先"
          f"（{external.first_mover_source}）；"
          f"本馆谱：{COLOR_NAMES[inhouse.next_color]}先"
          f"（{inhouse.first_mover_source}）")

    print("== 2) 原费单全流程并重试查询 ==")
    config = ClassroomConfig(config_id="camp-handin", teacher_id="teacher-li",
                             rate_per_second=1)
    config.add_seat_pair("教具室", "pair-jjs")
    config.add_seat_pair("新桌", "pair-xin")
    config.authorize(ArrivalPermit("reg-hei", "教具室", BLACK))
    config.authorize(ArrivalPermit("reg-bai", "教具室", WHITE))
    config.authorize(ArrivalPermit("xin-sheng", "新桌", BLACK))   # 新学生
    config.authorize(ArrivalPermit("xin-sheng-2", "新桌", WHITE))
    desk = TimingDesk(config, shift_id="shift-1")
    approval = PauseApproval(teacher_id="teacher-li", note="常规暂停")
    promise = desk.open_table("教具室", external, class_kind=REGULAR,
                              service=PER_SEAT, at=0)
    original_slip = promise.fee_slip_id
    desk.check_in("教具室", "reg-hei")
    desk.check_in("教具室", "reg-bai")
    desk.start("教具室", at=0)
    desk.switch("教具室", at=30)
    desk.stop("教具室", at=50, approval=approval)
    desk.resume("教具室", at=60)
    desk.stop("教具室", at=90, approval=approval)
    kinds = [a.kind for a in desk.actions_for(original_slip)]  # 重试原费单
    assert kinds == ["start", "switch", "stop", "resume", "stop"], kinds
    print(f"  原费单 {original_slip}：{[ACTION_LABELS[k] for k in kinds]}")

    print("== 3) 为新学生用另一根盘开课 ==")
    p_new = desk.open_table("新桌", inhouse, class_kind=REGULAR,
                            service=PER_SEAT, at=0)
    desk.check_in("新桌", "xin-sheng")
    desk.check_in("新桌", "xin-sheng-2")
    first = desk.start("新桌", at=0)
    assert first.seat == inhouse.next_color
    desk.stop("新桌", at=25, approval=approval)
    print(f"  新桌首起{SEAT_NAMES[first.seat]}（随根盘声明），费单 {p_new.fee_slip_id}")

    print("== 4) 回看实收 ==")
    desk.advance_shift("shift-2")
    for sid in (original_slip, p_new.fee_slip_id):
        settlement = desk.settle(sid, at=200)
        print(f"  {sid}: 实收 {settlement.total}，"
              f"回执 {len(desk.slips[sid].receipts)} 张")
    assert desk.slips[original_slip].total() == 80
    assert desk.slips[p_new.fee_slip_id].total() == 25
    print("\n终验通过：回归谱、原费单、新根盘开课、实收回看全部正常。")


COMMANDS = {
    "scenario": cmd_scenario,
    "offline": cmd_offline,
    "pending": cmd_pending,
    "quota": cmd_quota,
    "history": cmd_history,
    "replay": cmd_replay,
    "sgf": cmd_sgf,
    "pl": cmd_pl,
    "timing": cmd_timing,
    "evening": cmd_evening,
    "handin": cmd_handin,
}


def main(argv=None):
    import sys
    args = sys.argv[1:] if argv is None else argv
    if not args or args[0] not in COMMANDS:
        print(__doc__)
        return 1
    COMMANDS[args[0]]()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
