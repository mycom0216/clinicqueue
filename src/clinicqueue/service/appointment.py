"""예약 서비스 (예약 생성 / 취소 / 변경 / 노쇼 처리 / 조회).

목적: 예약의 생명주기와 중복 예약 방지 규칙을 구현한다.
역할: 슬롯 유효성 검증 -> 환자 이중 예약 검사 -> DB 저장(부분 유니크 인덱스가 최종 방어선) -> 이력 기록.
사용처: cli.py, service/queue.py(상태 전이 시 로그), tests/.
"""

import sqlite3
from datetime import datetime, timedelta

from ..errors import (DuplicateBookingError, InvalidStateError, NotFoundError,
                      SlotUnavailableError, ValidationError)
from ..models import (ACTIVE_APPT_STATUSES, APPT_BOOKED, APPT_CANCELLED,
                      APPT_NO_SHOW, NO_SHOW_GRACE_MIN)
from ..util import fmt_dt, norm_date, norm_time, slot_start
from . import schedule


def log_action(conn: sqlite3.Connection, appt_id: int, action: str,
               old_value: str, new_value: str, now: datetime) -> None:
    """예약 변경 이력(appointment_logs)에 한 줄 기록한다.

    호출자가 연 트랜잭션 안에서 실행되므로 commit 은 호출자가 한다.
    """
    conn.execute(
        "INSERT INTO appointment_logs (appt_id, action, old_value, new_value, logged_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (appt_id, action, old_value, new_value, fmt_dt(now)),
    )


def get_appointment(conn: sqlite3.Connection, appt_id: int) -> sqlite3.Row:
    """예약 한 건을 조회한다.

    예외: NotFoundError - 없는 예약.
    """
    row = conn.execute("SELECT * FROM appointments WHERE appt_id = ?", (appt_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"예약을 찾을 수 없습니다: {appt_id}")
    return row


def _require_patient(conn: sqlite3.Connection, patient_id: int) -> None:
    """환자 존재 여부를 확인한다. 예외: NotFoundError."""
    if conn.execute("SELECT 1 FROM patients WHERE patient_id = ?", (patient_id,)).fetchone() is None:
        raise NotFoundError(f"환자를 찾을 수 없습니다: {patient_id}")


def _check_slot_bookable(conn: sqlite3.Connection, doctor_id: int, day: str,
                         slot_time: str, now: datetime) -> None:
    """해당 슬롯이 예약 가능한지 검사하고, 불가하면 이유가 담긴 예외를 던진다.

    예외: SlotUnavailableError - 근무시간 아님/휴진/이미 예약됨/지난 시간.
    """
    slots = {s.time: s.state for s in schedule.get_day_slots(conn, doctor_id, day, now)}
    if slot_time not in slots:
        # 휴진일과 근무 외 시간을 구분해서 사용자에게 알려준다.
        if schedule.is_off_day(conn, doctor_id, day):
            raise SlotUnavailableError(f"{day} 은(는) 해당 의사의 휴진일입니다.")
        raise SlotUnavailableError(
            f"{day} {slot_time} 은(는) 근무 시간표의 30분 슬롯이 아닙니다.")
    if slots[slot_time] == "BOOKED":
        raise SlotUnavailableError(f"{day} {slot_time} 은(는) 이미 예약된 시간입니다.")
    if slots[slot_time] == "PAST":
        raise SlotUnavailableError(f"{day} {slot_time} 은(는) 이미 지난 시간입니다.")


# 의사의 슬롯이 비어 있어도 환자가 같은 시간에 다른 의사를 예약했을 수 있다. 기존 예약을 변경할 때는 바로 그 예약을 비교에서 제외한다.
def _check_patient_conflict(conn: sqlite3.Connection, patient_id: int, day: str,
                            slot_time: str, exclude_appt_id: int | None = None) -> None:
    """같은 환자가 같은 날짜·시간에 다른 유효 예약을 갖고 있는지 확인한다.

    인자: exclude_appt_id - 예약 변경 시 "자기 자신"은 충돌에서 제외하기 위한 ID.
    예외: DuplicateBookingError.
    """
    placeholders = ",".join("?" * len(ACTIVE_APPT_STATUSES))
    sql = (f"SELECT appt_id FROM appointments WHERE patient_id = ? AND appt_date = ? "
           f"AND slot_time = ? AND status IN ({placeholders})")
    params: list = [patient_id, day, slot_time, *ACTIVE_APPT_STATUSES]
    if exclude_appt_id is not None:
        sql += " AND appt_id <> ?"
        params.append(exclude_appt_id)
    if conn.execute(sql, params).fetchone():
        raise DuplicateBookingError("같은 시간에 이미 다른 진료 예약이 있습니다.")


# 슬롯 확인은 사용자에게 구체적인 오류를 알려주는 사전 검사다. 결과를 읽은 뒤 다른 요청이 저장할 수 있으므로 중복 예약을 막는 최종 조건은 DB의 부분 유니크 인덱스에 둔다.
def book(conn: sqlite3.Connection, patient_id: int, doctor_id: int, appt_date: str,
         slot_time: str, reason: str = "", now: datetime | None = None) -> int:
    """예약을 생성한다.

    인자: patient_id, doctor_id, appt_date('YYYY-MM-DD'), slot_time('HH:MM'),
          reason - 진료 사유, now - 기준 시각(없으면 실제 현재).
    반환: 새 appt_id.
    예외: NotFoundError / ValidationError / SlotUnavailableError / DuplicateBookingError.
    """
    now = now or datetime.now()
    day, t = norm_date(appt_date), norm_time(slot_time)
    _require_patient(conn, patient_id)
    _check_slot_bookable(conn, doctor_id, day, t, now)
    _check_patient_conflict(conn, patient_id, day, t)
    try:
        # with conn: 블록은 성공 시 commit, 예외 시 rollback 을 자동 수행한다.
        with conn:
            cur = conn.execute(
                "INSERT INTO appointments (patient_id, doctor_id, appt_date, slot_time, "
                "status, reason, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (patient_id, doctor_id, day, t, APPT_BOOKED, reason, fmt_dt(now), fmt_dt(now)),
            )
            appt_id = cur.lastrowid
            log_action(conn, appt_id, "BOOK", "", f"{doctor_id}|{day} {t}", now)
    except sqlite3.IntegrityError:
        # 위의 검사를 통과했더라도, 동시에 다른 연결이 같은 슬롯을 먼저 잡았다면
        # 부분 유니크 인덱스가 여기서 최종적으로 중복 예약을 막는다.
        raise SlotUnavailableError(f"{day} {t} 은(는) 방금 다른 예약이 차지했습니다.")
    return appt_id


def cancel(conn: sqlite3.Connection, appt_id: int, reason: str = "",
           now: datetime | None = None) -> None:
    """예약을 취소한다. 취소된 슬롯은 즉시 다시 예약 가능해진다.

    규칙: BOOKED 상태이면서 진료 시작 시각 이전인 예약만 취소할 수 있다.
    예외: NotFoundError / InvalidStateError(이미 접수·완료·취소됐거나 시간이 지남).
    """
    now = now or datetime.now()
    appt = get_appointment(conn, appt_id)
    if appt["status"] != APPT_BOOKED:
        raise InvalidStateError(f"취소할 수 없는 상태입니다: {appt['status']}")
    if slot_start(appt["appt_date"], appt["slot_time"]) <= now:
        raise InvalidStateError("진료 시작 시간이 지난 예약은 취소할 수 없습니다(노쇼 처리 대상).")
    with conn:
        conn.execute(
            "UPDATE appointments SET status = ?, cancel_reason = ?, updated_at = ? "
            "WHERE appt_id = ?",
            (APPT_CANCELLED, reason, fmt_dt(now), appt_id),
        )
        log_action(conn, appt_id, "CANCEL", appt["status"], APPT_CANCELLED, now)


# 예약 변경은 새 ID를 발급하는 대신 기존 예약을 유지한다. 새로운 시간과 의사 기준으로 충돌을 검사하고 변경 이력에 시간과 상태를 남긴다.
# 예약 변경은 기존 건을 읽고 새 슬롯 및 환자 시간 충돌을 검사하는 작업입니다.
# 변경이 거절되는 경우에도 기존 일정이 그대로 남는지를 테스트하면 단순 신규 예약과의 차이를 확인할 수 있습니다.
def reschedule(conn: sqlite3.Connection, appt_id: int, new_date: str, new_time: str,
               new_doctor_id: int | None = None, now: datetime | None = None) -> None:
    """예약 날짜/시간(필요하면 의사)을 변경한다.

    새 슬롯이 가능한지 먼저 검증한 뒤 UPDATE 하므로, 실패하면 기존 예약은 그대로 유지된다.
    인자: new_doctor_id - None 이면 기존 의사 유지.
    예외: NotFoundError / InvalidStateError(BOOKED 아님·지난 예약·같은 슬롯) /
          SlotUnavailableError / DuplicateBookingError.
    """
    now = now or datetime.now()
    appt = get_appointment(conn, appt_id)
    if appt["status"] != APPT_BOOKED:
        raise InvalidStateError(f"변경할 수 없는 상태입니다: {appt['status']}")
    if slot_start(appt["appt_date"], appt["slot_time"]) <= now:
        raise InvalidStateError("진료 시작 시간이 지난 예약은 변경할 수 없습니다.")

    day, t = norm_date(new_date), norm_time(new_time)
    doctor_id = new_doctor_id if new_doctor_id is not None else appt["doctor_id"]
    if (doctor_id, day, t) == (appt["doctor_id"], appt["appt_date"], appt["slot_time"]):
        raise InvalidStateError("현재 예약과 동일한 시간입니다.")

    _check_slot_bookable(conn, doctor_id, day, t, now)
    # 자기 자신의 기존 예약은 충돌 대상에서 제외(exclude_appt_id)
    _check_patient_conflict(conn, appt["patient_id"], day, t, exclude_appt_id=appt_id)
    old = f"{appt['doctor_id']}|{appt['appt_date']} {appt['slot_time']}"
    try:
        with conn:
            conn.execute(
                "UPDATE appointments SET doctor_id = ?, appt_date = ?, slot_time = ?, "
                "updated_at = ? WHERE appt_id = ?",
                (doctor_id, day, t, fmt_dt(now), appt_id),
            )
            log_action(conn, appt_id, "RESCHEDULE", old, f"{doctor_id}|{day} {t}", now)
    except sqlite3.IntegrityError:
        raise SlotUnavailableError(f"{day} {t} 은(는) 방금 다른 예약이 차지했습니다.")


def _is_no_show_due(appt: sqlite3.Row, now: datetime) -> bool:
    """예약 시각 + 유예시간(NO_SHOW_GRACE_MIN)이 지났는지 판단한다."""
    deadline = slot_start(appt["appt_date"], appt["slot_time"]) + timedelta(minutes=NO_SHOW_GRACE_MIN)
    return now >= deadline


def mark_no_show(conn: sqlite3.Connection, appt_id: int, now: datetime | None = None) -> None:
    """예약 한 건을 노쇼로 표시한다.

    규칙: BOOKED(미접수) 상태이고 예약 시각 + 15분이 지났어야 한다.
    예외: NotFoundError / InvalidStateError.
    """
    now = now or datetime.now()
    appt = get_appointment(conn, appt_id)
    if appt["status"] != APPT_BOOKED:
        raise InvalidStateError(f"노쇼 처리할 수 없는 상태입니다: {appt['status']}")
    if not _is_no_show_due(appt, now):
        raise InvalidStateError(f"예약 시각 후 {NO_SHOW_GRACE_MIN}분이 지나야 노쇼 처리할 수 있습니다.")
    with conn:
        conn.execute("UPDATE appointments SET status = ?, updated_at = ? WHERE appt_id = ?",
                     (APPT_NO_SHOW, fmt_dt(now), appt_id))
        log_action(conn, appt_id, "NO_SHOW", APPT_BOOKED, APPT_NO_SHOW, now)


def auto_mark_no_shows(conn: sqlite3.Connection, now: datetime | None = None) -> int:
    """유예시간이 지난 모든 BOOKED 예약을 일괄 노쇼 처리한다.

    반환: 노쇼로 바뀐 건수.
    """
    now = now or datetime.now()
    rows = conn.execute(
        "SELECT * FROM appointments WHERE status = ? AND appt_date <= ?",
        (APPT_BOOKED, now.strftime("%Y-%m-%d")),  # 미래 날짜는 SQL 에서 미리 제외
    ).fetchall()
    count = 0
    for appt in rows:
        if _is_no_show_due(appt, now):
            mark_no_show(conn, appt["appt_id"], now)
            count += 1
    return count


def list_appointments(conn: sqlite3.Connection, appt_date: str | None = None,
                      doctor_id: int | None = None, patient_id: int | None = None,
                      status: str | None = None) -> list[sqlite3.Row]:
    """조건(날짜/의사/환자/상태)으로 예약 목록을 조회한다. 조건은 모두 선택 사항.

    반환: 환자명·의사명·진료과명이 포함된 행 리스트(날짜·시간 순).
    예외: ValidationError - 날짜 형식 오류 / 알 수 없는 상태 코드.
    """
    sql = ("SELECT a.*, p.name AS patient_name, d.name AS doctor_name, g.name AS dept_name "
           "FROM appointments a JOIN patients p ON p.patient_id = a.patient_id "
           "JOIN doctors d ON d.doctor_id = a.doctor_id "
           "JOIN departments g ON g.dept_id = d.dept_id WHERE 1 = 1")
    params: list = []
    if appt_date:
        sql += " AND a.appt_date = ?"
        params.append(norm_date(appt_date))
    if doctor_id is not None:
        sql += " AND a.doctor_id = ?"
        params.append(doctor_id)
    if patient_id is not None:
        sql += " AND a.patient_id = ?"
        params.append(patient_id)
    if status:
        if status not in ("BOOKED", "CHECKED_IN", "COMPLETED", "CANCELLED", "NO_SHOW"):
            raise ValidationError(f"알 수 없는 상태 코드: {status}")
        sql += " AND a.status = ?"
        params.append(status)
    return conn.execute(sql + " ORDER BY a.appt_date, a.slot_time, a.doctor_id", params).fetchall()
