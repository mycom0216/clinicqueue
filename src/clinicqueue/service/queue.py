"""당일 접수 대기열 서비스 (체크인 / 현장 접수 / 호출 / 완료 / 대기시간 예측).

목적: 의사별 당일 대기열을 우선순위(응급 > 예약 > 일반)와 도착 순서로 관리한다.
역할: 대기표 발급, 다음 환자 호출, 진료 완료 처리, 예상 대기시간 계산.
사용처: cli.py, tests/.
"""

import sqlite3
from datetime import datetime, timedelta

from ..errors import InvalidStateError, NotFoundError, ValidationError
from ..models import (APPT_BOOKED, APPT_CHECKED_IN, APPT_COMPLETED,
                      MIN_SAMPLES_FOR_ACTUAL_AVG, NO_SHOW_GRACE_MIN,
                      PRIORITY_APPOINTED, PRIORITY_EMERGENCY, PRIORITY_WALKIN,
                      TICKET_CALLED, TICKET_CANCELLED, TICKET_DONE,
                      TICKET_WAITING, WaitEstimate)
from ..util import fmt_dt, parse_dt, slot_start
from . import appointment, schedule

# 대기 정렬 규칙을 SQL 로 표현: 우선순위(작을수록 먼저) -> 도착시각 -> 발급번호
_WAIT_ORDER = "priority ASC, arrived_at ASC, ticket_id ASC"


def get_ticket(conn: sqlite3.Connection, ticket_id: int) -> sqlite3.Row:
    """대기표 한 건을 조회한다. 예외: NotFoundError."""
    row = conn.execute("SELECT * FROM queue_tickets WHERE ticket_id = ?", (ticket_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"대기표를 찾을 수 없습니다: {ticket_id}")
    return row


def _next_ticket_no(conn: sqlite3.Connection, doctor_id: int, day: str) -> int:
    """의사·날짜별 다음 대기번호(1부터)를 계산한다.

    (doctor_id, queue_date, ticket_no) 유니크 제약이 번호 중복의 최종 방어선이다.
    """
    row = conn.execute(
        "SELECT COALESCE(MAX(ticket_no), 0) + 1 AS n FROM queue_tickets "
        "WHERE doctor_id = ? AND queue_date = ?", (doctor_id, day)).fetchone()
    return row["n"]


def _check_no_active_ticket(conn: sqlite3.Connection, patient_id: int, day: str) -> None:
    """오늘 이미 대기 중(WAITING/CALLED)인 대기표가 있는 환자의 이중 접수를 막는다.

    예외: InvalidStateError.
    """
    row = conn.execute(
        "SELECT ticket_id FROM queue_tickets WHERE patient_id = ? AND queue_date = ? "
        "AND status IN (?, ?)", (patient_id, day, TICKET_WAITING, TICKET_CALLED)).fetchone()
    if row:
        raise InvalidStateError(f"이미 오늘 대기 중인 접수가 있습니다(대기표 {row['ticket_id']}).")


def _insert_ticket(conn: sqlite3.Connection, day: str, patient_id: int, doctor_id: int,
                   appt_id: int | None, priority: int, note: str, now: datetime) -> int:
    """대기표 INSERT 공통 처리. 호출자의 트랜잭션 안에서 실행된다. 반환: ticket_id."""
    cur = conn.execute(
        "INSERT INTO queue_tickets (queue_date, ticket_no, patient_id, doctor_id, appt_id, "
        "priority, status, arrived_at, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (day, _next_ticket_no(conn, doctor_id, day), patient_id, doctor_id, appt_id,
         priority, TICKET_WAITING, fmt_dt(now), note))
    return cur.lastrowid


def check_in(conn: sqlite3.Connection, appt_id: int, now: datetime | None = None) -> int:
    """예약 환자가 병원에 도착해 접수(체크인)한다.

    규칙:
      - BOOKED 상태이고 예약 날짜가 오늘이어야 한다.
      - 예약 시각 + 15분 이내 도착: 우선순위 '예약'(2).
      - 그보다 늦으면 예약 시간을 지키지 않은 것이므로 '일반'(3)으로 접수한다.
    반환: 새 ticket_id.
    예외: NotFoundError / InvalidStateError.
    """
    now = now or datetime.now()
    appt = appointment.get_appointment(conn, appt_id)
    if appt["status"] != APPT_BOOKED:
        raise InvalidStateError(f"접수할 수 없는 예약 상태입니다: {appt['status']}")
    today = now.strftime("%Y-%m-%d")
    if appt["appt_date"] != today:
        raise InvalidStateError("예약 당일에만 접수할 수 있습니다.")
    _check_no_active_ticket(conn, appt["patient_id"], today)

    # 예약 당일이라도 유예 시간을 넘긴 접수는 일반 우선순위다. 대기표 발급, 예약 상태 변경, 이력 쓰기는 모두 접수 한 번에 속하므로 함께 저장한다.
    late = now > slot_start(appt["appt_date"], appt["slot_time"]) + timedelta(minutes=NO_SHOW_GRACE_MIN)
    priority = PRIORITY_WALKIN if late else PRIORITY_APPOINTED
    with conn:
        ticket_id = _insert_ticket(conn, today, appt["patient_id"], appt["doctor_id"],
                                   appt_id, priority, "지각 접수" if late else "", now)
        conn.execute("UPDATE appointments SET status = ?, updated_at = ? WHERE appt_id = ?",
                     (APPT_CHECKED_IN, fmt_dt(now), appt_id))
        appointment.log_action(conn, appt_id, "CHECK_IN", APPT_BOOKED, APPT_CHECKED_IN, now)
    return ticket_id


def add_walkin(conn: sqlite3.Connection, patient_id: int, doctor_id: int,
               emergency: bool = False, note: str = "", now: datetime | None = None) -> int:
    """예약 없이 현장 접수한다. emergency=True 면 응급(최우선)으로 접수한다.

    규칙: 일반 접수는 그날 해당 의사가 근무 중이어야 한다. 응급은 시간표와 무관하게 접수한다.
    반환: 새 ticket_id.
    예외: NotFoundError / InvalidStateError(이중 접수) / ValidationError(근무일 아님).
    """
    now = now or datetime.now()
    today = now.strftime("%Y-%m-%d")
    schedule._require_doctor(conn, doctor_id)
    if conn.execute("SELECT 1 FROM patients WHERE patient_id = ?", (patient_id,)).fetchone() is None:
        raise NotFoundError(f"환자를 찾을 수 없습니다: {patient_id}")
    if not emergency and not schedule.get_working_windows(conn, doctor_id, today):
        raise ValidationError("오늘은 해당 의사의 진료일이 아니어서 일반 접수를 할 수 없습니다.")
    _check_no_active_ticket(conn, patient_id, today)
    priority = PRIORITY_EMERGENCY if emergency else PRIORITY_WALKIN
    with conn:
        return _insert_ticket(conn, today, patient_id, doctor_id, None, priority, note, now)


def list_queue(conn: sqlite3.Connection, doctor_id: int, day: str,
               include_finished: bool = False) -> list[sqlite3.Row]:
    """의사·날짜의 대기열을 호출 순서대로 반환한다.

    정렬: 진료 중(CALLED)이 맨 위, 그 다음 WAITING 을 우선순위 -> 도착시각 -> 번호 순.
    인자: include_finished - True 면 완료/취소 건도 아래에 포함.
    """
    statuses = [TICKET_CALLED, TICKET_WAITING]
    if include_finished:
        statuses += [TICKET_DONE, TICKET_CANCELLED]
    marks = ",".join("?" * len(statuses))
    sql = (f"SELECT t.*, p.name AS patient_name FROM queue_tickets t "
           f"JOIN patients p ON p.patient_id = t.patient_id "
           f"WHERE t.doctor_id = ? AND t.queue_date = ? AND t.status IN ({marks}) "
           f"ORDER BY CASE t.status WHEN 'CALLED' THEN 0 WHEN 'WAITING' THEN 1 "
           f"WHEN 'DONE' THEN 2 ELSE 3 END, t.priority, t.arrived_at, t.ticket_id")
    return conn.execute(sql, (doctor_id, day, *statuses)).fetchall()


# 대기 순서는 우선순위, 도착 시각, ID 순으로 결정한다. 현재의 선조회와 갱신만으로 여러 독립 DB 연결이 동시에 환자를 호출할 때까지 직렬화한다고 볼 수는 없다.
def call_next(conn: sqlite3.Connection, doctor_id: int, now: datetime | None = None) -> sqlite3.Row:
    """다음 환자를 진료실로 호출한다 (우선순위 -> 도착순).

    규칙: 이미 진료 중(CALLED)인 환자가 있으면 먼저 complete 해야 한다(한 의사 = 한 번에 한 명).
    반환: 호출된 대기표 행.
    예외: InvalidStateError(진료 중인 환자 있음 / 대기 환자 없음).
    """
    now = now or datetime.now()
    today = now.strftime("%Y-%m-%d")
    schedule._require_doctor(conn, doctor_id)
    busy = conn.execute(
        "SELECT ticket_id FROM queue_tickets WHERE doctor_id = ? AND queue_date = ? AND status = ?",
        (doctor_id, today, TICKET_CALLED)).fetchone()
    if busy:
        raise InvalidStateError(f"진료 중인 환자가 있습니다(대기표 {busy['ticket_id']}). 먼저 완료 처리하세요.")
    nxt = conn.execute(
        f"SELECT * FROM queue_tickets WHERE doctor_id = ? AND queue_date = ? AND status = ? "
        f"ORDER BY {_WAIT_ORDER} LIMIT 1", (doctor_id, today, TICKET_WAITING)).fetchone()
    if nxt is None:
        raise InvalidStateError("대기 중인 환자가 없습니다.")
    with conn:
        conn.execute("UPDATE queue_tickets SET status = ?, called_at = ? WHERE ticket_id = ?",
                     (TICKET_CALLED, fmt_dt(now), nxt["ticket_id"]))
    return get_ticket(conn, nxt["ticket_id"])


def complete(conn: sqlite3.Connection, ticket_id: int, now: datetime | None = None) -> None:
    """진료를 마치고 대기표를 DONE 으로 바꾼다. 연결된 예약은 COMPLETED 가 된다.

    예외: NotFoundError / InvalidStateError(호출된 상태가 아님).
    """
    now = now or datetime.now()
    t = get_ticket(conn, ticket_id)
    if t["status"] != TICKET_CALLED:
        raise InvalidStateError(f"진료 중(CALLED)인 대기표만 완료할 수 있습니다: {t['status']}")
    with conn:
        conn.execute("UPDATE queue_tickets SET status = ?, done_at = ? WHERE ticket_id = ?",
                     (TICKET_DONE, fmt_dt(now), ticket_id))
        if t["appt_id"] is not None:
            conn.execute("UPDATE appointments SET status = ?, updated_at = ? WHERE appt_id = ?",
                         (APPT_COMPLETED, fmt_dt(now), t["appt_id"]))
            appointment.log_action(conn, t["appt_id"], "COMPLETE", APPT_CHECKED_IN, APPT_COMPLETED, now)


def cancel_ticket(conn: sqlite3.Connection, ticket_id: int, now: datetime | None = None) -> None:
    """대기 중(WAITING)인 대기표를 취소한다. 연결된 예약은 BOOKED 로 되돌린다.

    예외: NotFoundError / InvalidStateError(WAITING 이 아님).
    """
    now = now or datetime.now()
    t = get_ticket(conn, ticket_id)
    if t["status"] != TICKET_WAITING:
        raise InvalidStateError(f"대기 중(WAITING)인 대기표만 취소할 수 있습니다: {t['status']}")
    with conn:
        conn.execute("UPDATE queue_tickets SET status = ? WHERE ticket_id = ?",
                     (TICKET_CANCELLED, ticket_id))
        if t["appt_id"] is not None:
            # 접수를 취소했을 뿐 예약 자체는 유효하므로 BOOKED 로 복원한다.
            conn.execute("UPDATE appointments SET status = ?, updated_at = ? WHERE appt_id = ?",
                         (APPT_BOOKED, fmt_dt(now), t["appt_id"]))


def average_consult_minutes(conn: sqlite3.Connection, doctor_id: int, day: str) -> tuple[int, str]:
    """대기시간 계산에 쓸 평균 진료시간(분)과 근거를 반환한다.

    오늘 완료(DONE)한 최근 10건이 3건 이상이면 실측 평균('ACTUAL'),
    아니면 의사에 설정된 기본값('DEFAULT')을 쓴다. 실측 값은 최소 1분.
    """
    doc = schedule._require_doctor(conn, doctor_id, must_be_active=False)
    rows = conn.execute(
        "SELECT called_at, done_at FROM queue_tickets WHERE doctor_id = ? AND queue_date = ? "
        "AND status = ? AND called_at IS NOT NULL AND done_at IS NOT NULL "
        "ORDER BY done_at DESC LIMIT 10", (doctor_id, day, TICKET_DONE)).fetchall()
    if len(rows) >= MIN_SAMPLES_FOR_ACTUAL_AVG:
        minutes = [(parse_dt(r["done_at"]) - parse_dt(r["called_at"])).total_seconds() / 60 for r in rows]
        return max(1, round(sum(minutes) / len(minutes))), "ACTUAL"
    return doc["avg_consult_min"], "DEFAULT"


def estimate_wait(conn: sqlite3.Connection, ticket_id: int, now: datetime | None = None) -> WaitEstimate:
    """대기표의 예상 대기시간을 계산한다.

    공식: 예상시간 = (현재 진료 중 환자의 남은 시간) + (내 앞 대기 인원 x 평균 진료시간)
      - 남은 시간 = max(평균 - 경과, 0)  (진료 중인 환자가 없으면 0)
      - 내 앞 대기 인원 = 나보다 (우선순위, 도착시각, 번호)가 앞선 WAITING 수
    이미 호출(CALLED)된 표는 0분, 완료/취소 표는 계산할 수 없다.
    예외: NotFoundError / InvalidStateError(완료·취소된 표).
    """
    now = now or datetime.now()
    t = get_ticket(conn, ticket_id)
    avg, basis = average_consult_minutes(conn, t["doctor_id"], t["queue_date"])
    if t["status"] == TICKET_CALLED:
        return WaitEstimate(ticket_id, 0, 0, 0, avg, basis)
    if t["status"] != TICKET_WAITING:
        raise InvalidStateError(f"대기 중인 표만 대기시간을 계산할 수 있습니다: {t['status']}")

    # 튜플 비교로 "나보다 앞선" 대기자를 센다: (priority, arrived_at, ticket_id) < 내 값
    ahead = conn.execute(
        "SELECT COUNT(*) AS n FROM queue_tickets WHERE doctor_id = ? AND queue_date = ? "
        "AND status = ? AND (priority, arrived_at, ticket_id) < (?, ?, ?)",
        (t["doctor_id"], t["queue_date"], TICKET_WAITING,
         t["priority"], t["arrived_at"], t["ticket_id"])).fetchone()["n"]

    remaining = 0
    current = conn.execute(
        "SELECT called_at FROM queue_tickets WHERE doctor_id = ? AND queue_date = ? AND status = ?",
        (t["doctor_id"], t["queue_date"], TICKET_CALLED)).fetchone()
    if current:
        elapsed = (now - parse_dt(current["called_at"])).total_seconds() / 60
        remaining = max(avg - elapsed, 0)  # 평균보다 오래 걸리는 중이면 0 으로 본다
    # 앞에 있는 대기 인원에 평균 진료 시간을 곱하고, 이미 호출된 환자의 예상 남은 시간을 더한다. 계산 결과는 추정치이며 긴 진료나 새로운 우선 접수에 따라 달라진다.
    minutes = round(remaining + ahead * avg)
    return WaitEstimate(ticket_id, ahead + 1, ahead, minutes, avg, basis)
