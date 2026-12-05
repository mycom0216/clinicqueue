"""의사 근무 시간표 및 30분 슬롯 계산 서비스.

목적: 진료과/의사/환자 기본 데이터 등록, 근무 시간표·휴진 관리, 예약 가능 시간 계산.
역할: "어느 날짜에 어떤 슬롯이 비어 있는가"를 계산하는 핵심 로직(get_day_slots)을 제공한다.
사용처: service/appointment.py(예약 검증), service/queue.py, cli.py, seed.py.
"""

import sqlite3
from datetime import datetime, timedelta

from ..errors import NotFoundError, ValidationError
from ..models import ACTIVE_APPT_STATUSES, Slot
from ..util import (SLOT_MINUTES, fmt_dt, norm_date, norm_time, parse_date,
                    slot_start)


# ---------------------------------------------------------------- 기본 데이터 등록

def add_department(conn: sqlite3.Connection, name: str, description: str = "") -> int:
    """진료과를 등록한다.

    인자: name - 진료과명(중복 불가), description - 설명.
    반환: 새 dept_id.
    예외: ValidationError - 이름이 비었거나 이미 존재할 때.
    """
    if not name.strip():
        raise ValidationError("진료과명은 비어 있을 수 없습니다.")
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO departments (name, description) VALUES (?, ?)",
                (name.strip(), description),
            )
    except sqlite3.IntegrityError:
        raise ValidationError(f"이미 존재하는 진료과입니다: {name}")
    return cur.lastrowid


def add_doctor(conn: sqlite3.Connection, dept_id: int, name: str,
               avg_consult_min: int = 15) -> int:
    """의사를 등록한다.

    인자: dept_id - 소속 진료과, name - 이름, avg_consult_min - 평균 진료시간(1~30분).
    반환: 새 doctor_id.
    예외: NotFoundError - 진료과 없음 / ValidationError - 진료시간 범위 오류.
    """
    if not 1 <= avg_consult_min <= 30:
        raise ValidationError("평균 진료시간은 1~30분이어야 합니다.")
    row = conn.execute("SELECT 1 FROM departments WHERE dept_id = ?", (dept_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"진료과를 찾을 수 없습니다: {dept_id}")
    with conn:
        cur = conn.execute(
            "INSERT INTO doctors (dept_id, name, avg_consult_min) VALUES (?, ?, ?)",
            (dept_id, name, avg_consult_min),
        )
    return cur.lastrowid


def add_patient(conn: sqlite3.Connection, name: str, birth_date: str,
                phone: str = "", now: datetime | None = None) -> int:
    """환자를 등록한다 (가상 데이터 전용).

    인자: name - 이름, birth_date - 'YYYY-MM-DD', phone - 연락처, now - 현재시각(테스트용).
    반환: 새 patient_id.
    예외: ValidationError - 이름 비었거나 생년월일 형식 오류.
    """
    if not name.strip():
        raise ValidationError("환자 이름은 비어 있을 수 없습니다.")
    birth = norm_date(birth_date)
    now = now or datetime.now()
    with conn:
        cur = conn.execute(
            "INSERT INTO patients (name, birth_date, phone, created_at) VALUES (?, ?, ?, ?)",
            (name.strip(), birth, phone, fmt_dt(now)),
        )
    return cur.lastrowid


def add_schedule(conn: sqlite3.Connection, doctor_id: int, weekday: int,
                 start_time: str, end_time: str) -> int:
    """의사의 주간 근무 구간 하나를 등록한다 (예: 월요일 09:00~12:00).

    인자: weekday - 0(월)~6(일), start_time/end_time - 'HH:MM'.
    반환: 새 schedule_id.
    예외: ValidationError - 요일/시각 오류, 시작>=종료, 중복 구간, 구간 겹침 /
          NotFoundError - 의사 없음.
    """
    _require_doctor(conn, doctor_id, must_be_active=False)
    if not 0 <= weekday <= 6:
        raise ValidationError("요일은 0(월)~6(일) 이어야 합니다.")
    start, end = norm_time(start_time), norm_time(end_time)
    if start >= end:
        raise ValidationError("근무 시작 시각은 종료 시각보다 빨라야 합니다.")
    # 같은 요일에 겹치는 구간이 있으면 슬롯이 중복 계산되므로 막는다.
    # 두 구간 [a,b) 와 [c,d) 가 겹칠 조건: a < d AND c < b
    overlap = conn.execute(
        "SELECT 1 FROM doctor_schedules WHERE doctor_id = ? AND weekday = ? "
        "AND start_time < ? AND ? < end_time",
        (doctor_id, weekday, end, start),
    ).fetchone()
    if overlap:
        raise ValidationError("같은 요일에 겹치는 근무 구간이 이미 있습니다.")
    with conn:
        cur = conn.execute(
            "INSERT INTO doctor_schedules (doctor_id, weekday, start_time, end_time) "
            "VALUES (?, ?, ?, ?)",
            (doctor_id, weekday, start, end),
        )
    return cur.lastrowid


def add_time_off(conn: sqlite3.Connection, doctor_id: int, off_date: str,
                 reason: str = "") -> int:
    """의사 휴진일을 등록한다. 이미 잡힌 예약은 자동 취소하지 않는다(운영자가 별도 처리).

    예외: NotFoundError - 의사 없음 / ValidationError - 날짜 오류 또는 중복 등록.
    """
    _require_doctor(conn, doctor_id, must_be_active=False)
    day = norm_date(off_date)
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO doctor_time_off (doctor_id, off_date, reason) VALUES (?, ?, ?)",
                (doctor_id, day, reason),
            )
    except sqlite3.IntegrityError:
        raise ValidationError("이미 등록된 휴진일입니다.")
    return cur.lastrowid


# ---------------------------------------------------------------- 조회/계산

def _require_doctor(conn: sqlite3.Connection, doctor_id: int,
                    must_be_active: bool = True) -> sqlite3.Row:
    """의사 행을 조회하고 없으면(또는 비활성이면) 예외를 던진다.

    인자: must_be_active - True 면 is_active=1 인 의사만 허용.
    반환: doctors 행.
    예외: NotFoundError.
    """
    row = conn.execute("SELECT * FROM doctors WHERE doctor_id = ?", (doctor_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"의사를 찾을 수 없습니다: {doctor_id}")
    if must_be_active and not row["is_active"]:
        raise NotFoundError(f"진료 중이 아닌 의사입니다: {doctor_id}")
    return row


# 근무 구간으로부터 슬롯 시작 시각을 생성한다. 근무 시간이 존재해도 휴진, 예약 점유, 과거 여부에 따라 나중에 실제 예약 가능 목록에서 빠질 수 있다.
def generate_slot_times(start_time: str, end_time: str) -> list[str]:
    """근무 구간을 30분 단위 슬롯 시작 시각 목록으로 쪼갠다.

    경계 조건: 슬롯이 구간 끝을 넘으면 만들지 않는다.
    예) 09:00~10:45 -> ['09:00', '09:30', '10:00'] (10:30 슬롯은 11:00 에 끝나므로 제외)

    인자: start_time/end_time - 'HH:MM'.
    반환: 'HH:MM' 문자열 리스트.
    """
    base = datetime(2000, 1, 1)  # 날짜는 의미 없고 시간 계산용 더미 값
    cur = base.replace(hour=int(start_time[:2]), minute=int(start_time[3:5]))
    end = base.replace(hour=int(end_time[:2]), minute=int(end_time[3:5]))
    step = timedelta(minutes=SLOT_MINUTES)
    result = []
    while cur + step <= end:
        result.append(cur.strftime("%H:%M"))
        cur += step
    return result


def is_off_day(conn: sqlite3.Connection, doctor_id: int, day: str) -> bool:
    """해당 날짜가 의사의 휴진일인지 확인한다."""
    row = conn.execute(
        "SELECT 1 FROM doctor_time_off WHERE doctor_id = ? AND off_date = ?",
        (doctor_id, day),
    ).fetchone()
    return row is not None


# 주간 시간표의 반복 조건보다 날짜가 지정된 휴진 조건을 먼저 적용한다. 특정 날짜의 예외가 생겨도 같은 요일의 주간 일정 자체를 변경할 필요는 없다.
def get_working_windows(conn: sqlite3.Connection, doctor_id: int, day: str) -> list[tuple[str, str]]:
    """그 날짜에 의사가 근무하는 구간 목록을 반환한다 (휴진이면 빈 목록).

    인자: day - 'YYYY-MM-DD'.
    반환: [(시작, 종료), ...] 시작 시각 오름차순.
    """
    if is_off_day(conn, doctor_id, day):
        return []  # 휴진일은 시간표보다 우선한다
    weekday = parse_date(day).weekday()  # 월=0 ... 일=6, 시간표 테이블과 같은 규칙
    rows = conn.execute(
        "SELECT start_time, end_time FROM doctor_schedules "
        "WHERE doctor_id = ? AND weekday = ? ORDER BY start_time",
        (doctor_id, weekday),
    ).fetchall()
    return [(r["start_time"], r["end_time"]) for r in rows]


def get_day_slots(conn: sqlite3.Connection, doctor_id: int, day: str,
                  now: datetime | None = None) -> list[Slot]:
    """특정 의사·날짜의 모든 슬롯과 상태(예약가능/예약됨/지난시간)를 계산한다.

    계산 순서:
      1) 휴진일이면 슬롯 없음
      2) 근무 구간을 30분 슬롯으로 분할
      3) 이미 유효한 예약(BOOKED/CHECKED_IN/COMPLETED)이 있는 슬롯은 BOOKED
      4) 현재 시각 이전(시작 시각 <= now)인 슬롯은 PAST

    인자: day - 'YYYY-MM-DD', now - 기준 시각(없으면 실제 현재).
    반환: Slot 리스트(시간 오름차순).
    예외: NotFoundError(의사 없음/비활성), ValidationError(날짜 형식).
    """
    _require_doctor(conn, doctor_id)
    day = norm_date(day)
    now = now or datetime.now()

    placeholders = ",".join("?" * len(ACTIVE_APPT_STATUSES))
    booked_rows = conn.execute(
        f"SELECT slot_time FROM appointments WHERE doctor_id = ? AND appt_date = ? "
        f"AND status IN ({placeholders})",
        (doctor_id, day, *ACTIVE_APPT_STATUSES),
    ).fetchall()
    booked = {r["slot_time"] for r in booked_rows}

    slots: list[Slot] = []
    for start, end in get_working_windows(conn, doctor_id, day):
        for t in generate_slot_times(start, end):
            if t in booked:
                state = "BOOKED"
            elif slot_start(day, t) <= now:
                state = "PAST"
            else:
                state = "AVAILABLE"
            slots.append(Slot(time=t, state=state))
    return slots


def get_available_slots(conn: sqlite3.Connection, doctor_id: int, day: str,
                        now: datetime | None = None) -> list[str]:
    """예약 가능한('AVAILABLE') 슬롯 시작 시각만 반환한다.

    인자/예외: get_day_slots 와 동일.
    반환: 'HH:MM' 리스트.
    """
    return [s.time for s in get_day_slots(conn, doctor_id, day, now) if s.state == "AVAILABLE"]


def list_departments(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """진료과 전체 목록을 반환한다."""
    return conn.execute("SELECT * FROM departments ORDER BY dept_id").fetchall()


def list_doctors(conn: sqlite3.Connection, dept_id: int | None = None) -> list[sqlite3.Row]:
    """의사 목록(진료과명 포함)을 반환한다. dept_id 를 주면 해당 진료과만."""
    sql = ("SELECT d.doctor_id, d.name, d.avg_consult_min, d.is_active, "
           "p.dept_id, p.name AS dept_name FROM doctors d "
           "JOIN departments p ON p.dept_id = d.dept_id")
    params: tuple = ()
    if dept_id is not None:
        sql += " WHERE d.dept_id = ?"
        params = (dept_id,)
    return conn.execute(sql + " ORDER BY d.doctor_id", params).fetchall()


def list_schedule(conn: sqlite3.Connection, doctor_id: int) -> list[sqlite3.Row]:
    """의사의 주간 근무 시간표(요일, 시작, 종료)를 반환한다.

    예외: NotFoundError - 의사 없음.
    """
    _require_doctor(conn, doctor_id, must_be_active=False)
    return conn.execute(
        "SELECT weekday, start_time, end_time FROM doctor_schedules "
        "WHERE doctor_id = ? ORDER BY weekday, start_time",
        (doctor_id,),
    ).fetchall()
