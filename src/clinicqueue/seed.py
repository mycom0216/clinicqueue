"""가상 샘플 데이터 시드.

목적: data/sample_data.json 의 진료과/의사/환자/시간표를 DB 에 넣고,
      과거 진료 이력(완료/노쇼)과 앞으로 3일치 예약을 가상으로 생성한다.
역할: 데모와 노쇼 통계 확인을 위한 데이터 준비. 모든 데이터는 가상이다.
사용처: `python -m clinicqueue seed` 명령, tests/.
"""

import json
import random
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from .errors import ClinicError
from .service import appointment, schedule
from .util import fmt_dt

# 프로젝트 루트/data/sample_data.json (src/clinicqueue/seed.py 기준 세 단계 위)
DEFAULT_DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "sample_data.json"

# 상습 노쇼 환자 몇 명을 일부러 만들어 통계에서 차이가 보이게 한다(인덱스: 환자 목록 순서).
_NO_SHOW_PRONE = {2, 6, 10}


def seed(conn: sqlite3.Connection, data_path: Path | None = None,
         now: datetime | None = None, rng_seed: int = 42) -> dict:
    """샘플 데이터를 입력한다.

    동작 순서:
      1) JSON 을 읽어 진료과/의사/근무 시간표/환자 등록
      2) 오늘 기준 과거 14일: 완료·노쇼 예약을 직접 INSERT (과거는 book() 으로 예약할 수 없으므로)
      3) 오늘 기준 앞으로 3일: book() 서비스로 정상 예약 + 의사 1명 휴진일 1건

    인자: data_path - JSON 경로, now - 기준 시각, rng_seed - 난수 시드(같은 시드면 같은 결과).
    반환: 생성 건수 요약 dict.
    예외: ClinicError - 이미 데이터가 있을 때(중복 시드 방지).
    """
    now = now or datetime.now()
    data = json.loads((data_path or DEFAULT_DATA_PATH).read_text(encoding="utf-8"))
    if conn.execute("SELECT COUNT(*) AS n FROM departments").fetchone()["n"] > 0:
        raise ClinicError("이미 데이터가 있습니다. 새 DB 파일에서 seed 를 실행하세요.")
    rng = random.Random(rng_seed)

    dept_ids = {d["name"]: schedule.add_department(conn, d["name"], d["description"])
                for d in data["departments"]}
    doctor_ids = []
    for doc in data["doctors"]:
        doc_id = schedule.add_doctor(conn, dept_ids[doc["dept"]], doc["name"], doc["avg_consult_min"])
        doctor_ids.append((doc_id, doc))
        for wd in doc["weekdays"]:
            for start, end in doc["windows"]:
                schedule.add_schedule(conn, doc_id, wd, start, end)
    patient_ids = [schedule.add_patient(conn, p["name"], p["birth_date"],
                                        f"010-0000-{i + 1:04d}", now)
                   for i, p in enumerate(data["patients"])]
    prone_ids = {patient_ids[i] for i in _NO_SHOW_PRONE if i < len(patient_ids)}

    past = _seed_past(conn, doctor_ids, patient_ids, prone_ids, now, rng)
    future = _seed_future(conn, doctor_ids, patient_ids, now, rng)
    return {"departments": len(dept_ids), "doctors": len(doctor_ids),
            "patients": len(patient_ids), "past_appointments": past,
            "future_appointments": future}


# 지나간 예약은 정상 서비스의 예약 생성 정책을 통과하지 못하므로, 통계 시연용 완료·노쇼 이력만 별도 데이터 생성기로 채운다.
def _seed_past(conn, doctor_ids, patient_ids, prone_ids, now, rng) -> int:
    """과거 14일의 완료/노쇼 예약을 만든다. 반환: 생성 건수."""
    count = 0
    used_patient_slots: set = set()  # (환자, 날짜, 시간) 중복 방지 - 환자 이중 예약 인덱스 때문
    for back in range(14, 0, -1):
        day = (now - timedelta(days=back)).strftime("%Y-%m-%d")
        for doc_id, _doc in doctor_ids:
            # 휴진/비근무일에는 슬롯이 없으므로 get_day_slots 결과가 비어 자연스럽게 건너뛴다.
            # now 를 과거 먼 시점으로 주어 PAST 판정 없이 전체 슬롯을 얻는다.
            slots = schedule.get_day_slots(conn, doc_id, day, now=datetime(2000, 1, 1))
            for slot in rng.sample(slots, k=min(len(slots), 4)):
                patient = rng.choice(patient_ids)
                if (patient, day, slot.time) in used_patient_slots:
                    continue
                used_patient_slots.add((patient, day, slot.time))
                # 상습 노쇼 환자는 노쇼 확률 60%, 그 외는 8%
                no_show = rng.random() < (0.6 if patient in prone_ids else 0.08)
                status = "NO_SHOW" if no_show else "COMPLETED"
                stamp = fmt_dt(datetime.strptime(f"{day} {slot.time}", "%Y-%m-%d %H:%M"))
                with conn:
                    conn.execute(
                        "INSERT INTO appointments (patient_id, doctor_id, appt_date, slot_time, "
                        "status, reason, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (patient, doc_id, day, slot.time, status, "가상 진료", stamp, stamp))
                count += 1
    return count


def _seed_future(conn, doctor_ids, patient_ids, now, rng) -> int:
    """오늘~3일 뒤 예약을 book() 으로 생성하고, 마지막 의사의 3일 뒤를 휴진 처리한다. 반환: 건수."""
    count = 0
    for ahead in range(0, 4):
        day = (now + timedelta(days=ahead)).strftime("%Y-%m-%d")
        for doc_id, _doc in doctor_ids:
            avail = schedule.get_available_slots(conn, doc_id, day, now)
            for t in rng.sample(avail, k=min(len(avail), 3)):
                try:
                    appointment.book(conn, rng.choice(patient_ids), doc_id, day, t, "가상 예약", now)
                    count += 1
                except ClinicError:
                    pass  # 같은 환자 시간 충돌 등은 무시하고 다음 후보로 진행
    last_doc = doctor_ids[-1][0]
    schedule.add_time_off(conn, last_doc, (now + timedelta(days=7)).strftime("%Y-%m-%d"), "학회 참석")
    return count
