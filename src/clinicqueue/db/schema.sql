-- ============================================================
-- clinicqueue 스키마 (SQLite)
-- 목적: 병원 진료 예약 / 당일 접수 대기열 관리에 필요한 8개 테이블 정의.
-- 앱 시작 시 db/connection.py 의 init_schema() 가 이 파일을 실행한다.
-- 모든 CREATE 문은 IF NOT EXISTS 이므로 여러 번 실행해도 안전하다.
-- 날짜는 'YYYY-MM-DD', 시각은 'HH:MM', 일시는 'YYYY-MM-DD HH:MM:SS' 문자열로 저장한다.
-- ============================================================

PRAGMA foreign_keys = ON;

-- 1) 진료과
CREATE TABLE IF NOT EXISTS departments (
    dept_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT ''
);

-- 2) 의사 (avg_consult_min: 1인당 평균 진료시간(분), 대기시간 계산의 기본값)
CREATE TABLE IF NOT EXISTS doctors (
    doctor_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    dept_id          INTEGER NOT NULL REFERENCES departments(dept_id),
    name             TEXT NOT NULL,
    avg_consult_min  INTEGER NOT NULL DEFAULT 15 CHECK (avg_consult_min BETWEEN 1 AND 30),
    is_active        INTEGER NOT NULL DEFAULT 1 CHECK (is_active IN (0, 1))
);

-- 3) 의사 주간 근무 시간표 (weekday: 0=월 ... 6=일, 하루에 여러 구간 가능)
CREATE TABLE IF NOT EXISTS doctor_schedules (
    schedule_id INTEGER PRIMARY KEY AUTOINCREMENT,
    doctor_id   INTEGER NOT NULL REFERENCES doctors(doctor_id),
    weekday     INTEGER NOT NULL CHECK (weekday BETWEEN 0 AND 6),
    start_time  TEXT NOT NULL,
    end_time    TEXT NOT NULL,
    CHECK (start_time < end_time),
    UNIQUE (doctor_id, weekday, start_time)
);

-- 4) 의사 휴진일 (근무 시간표보다 우선한다)
CREATE TABLE IF NOT EXISTS doctor_time_off (
    off_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    doctor_id INTEGER NOT NULL REFERENCES doctors(doctor_id),
    off_date  TEXT NOT NULL,
    reason    TEXT NOT NULL DEFAULT '',
    UNIQUE (doctor_id, off_date)
);

-- 5) 환자 (가상 데이터만 사용)
CREATE TABLE IF NOT EXISTS patients (
    patient_id INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL,
    birth_date TEXT NOT NULL,
    phone      TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

-- 6) 예약
CREATE TABLE IF NOT EXISTS appointments (
    appt_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    patient_id    INTEGER NOT NULL REFERENCES patients(patient_id),
    doctor_id     INTEGER NOT NULL REFERENCES doctors(doctor_id),
    appt_date     TEXT NOT NULL,
    slot_time     TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'BOOKED'
                  CHECK (status IN ('BOOKED', 'CHECKED_IN', 'COMPLETED', 'CANCELLED', 'NO_SHOW')),
    reason        TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    cancel_reason TEXT NOT NULL DEFAULT ''
);

-- 중복 예약 방지: 같은 의사·날짜·시간에 "유효한" 예약은 1건만 허용 (부분 유니크 인덱스).
-- 취소/노쇼 예약은 슬롯을 점유하지 않으므로 인덱스 대상에서 제외된다.
CREATE UNIQUE INDEX IF NOT EXISTS ux_appt_doctor_slot
    ON appointments (doctor_id, appt_date, slot_time)
    WHERE status IN ('BOOKED', 'CHECKED_IN', 'COMPLETED');

-- 같은 환자가 같은 시간에 서로 다른 의사에게 이중 예약하는 것도 방지한다.
CREATE UNIQUE INDEX IF NOT EXISTS ux_appt_patient_slot
    ON appointments (patient_id, appt_date, slot_time)
    WHERE status IN ('BOOKED', 'CHECKED_IN', 'COMPLETED');

CREATE INDEX IF NOT EXISTS idx_appt_date ON appointments (appt_date, status);

-- 7) 당일 접수 대기표 (priority: 1=응급, 2=예약환자, 3=일반 당일접수)
-- 예약 접수와 현장 접수는 같은 대기표 테이블을 쓰지만 현장 접수에는 예약 ID가 없다. 대기표와 예약의 상태는 서비스에서 함께 관리한다.
CREATE TABLE IF NOT EXISTS queue_tickets (
    ticket_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    queue_date TEXT NOT NULL,
    ticket_no  INTEGER NOT NULL,
    patient_id INTEGER NOT NULL REFERENCES patients(patient_id),
    doctor_id  INTEGER NOT NULL REFERENCES doctors(doctor_id),
    appt_id    INTEGER REFERENCES appointments(appt_id),
    priority   INTEGER NOT NULL CHECK (priority IN (1, 2, 3)),
    status     TEXT NOT NULL DEFAULT 'WAITING'
               CHECK (status IN ('WAITING', 'CALLED', 'DONE', 'CANCELLED')),
    arrived_at TEXT NOT NULL,
    called_at  TEXT,
    done_at    TEXT,
    note       TEXT NOT NULL DEFAULT '',
    UNIQUE (doctor_id, queue_date, ticket_no)
);

-- 하나의 예약은 한 번만 접수(체크인)될 수 있다.
CREATE UNIQUE INDEX IF NOT EXISTS ux_ticket_appt
    ON queue_tickets (appt_id) WHERE appt_id IS NOT NULL;

-- 대기열 정렬/조회 가속용
CREATE INDEX IF NOT EXISTS idx_ticket_queue
    ON queue_tickets (doctor_id, queue_date, status, priority, arrived_at);

-- 8) 예약 변경 이력 (감사 로그)
-- 예약의 현재 상태는 appointments에서 조회하고, 변경 시각과 변경 전후 정보는 별도의 이력에 남긴다.
CREATE TABLE IF NOT EXISTS appointment_logs (
    log_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    appt_id   INTEGER NOT NULL REFERENCES appointments(appt_id),
    action    TEXT NOT NULL
              CHECK (action IN ('BOOK', 'CANCEL', 'RESCHEDULE', 'CHECK_IN', 'COMPLETE', 'NO_SHOW')),
    old_value TEXT NOT NULL DEFAULT '',
    new_value TEXT NOT NULL DEFAULT '',
    logged_at TEXT NOT NULL
);
