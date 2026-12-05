"""노쇼 통계 서비스.

목적: 예약 후 미방문(NO_SHOW) 비율을 의사/진료과/환자/요일 단위로 집계한다.
역할: 완료(COMPLETED)와 노쇼(NO_SHOW)만 "결과가 확정된 예약"으로 보고 노쇼율을 계산한다.
사용처: cli.py, tests/.
"""

import sqlite3

from ..errors import ValidationError
from ..models import NoShowStat
from ..util import norm_date

# 그룹 기준 -> (키 SQL, 라벨 SQL). 사용자 입력을 SQL 에 이어붙이지 않고 이 화이트리스트만 쓴다(SQL 인젝션 방지).
_GROUPS = {
    "doctor": ("d.doctor_id", "d.name"),
    "department": ("g.dept_id", "g.name"),
    "patient": ("p.patient_id", "p.name"),
    # strftime('%w') 는 일요일=0 ... 토요일=6 을 문자열로 돌려준다.
    "weekday": ("CAST(strftime('%w', a.appt_date) AS INTEGER)",
                "CASE strftime('%w', a.appt_date) WHEN '0' THEN '일' WHEN '1' THEN '월' "
                "WHEN '2' THEN '화' WHEN '3' THEN '수' WHEN '4' THEN '목' "
                "WHEN '5' THEN '금' ELSE '토' END"),
}


def no_show_stats(conn: sqlite3.Connection, group_by: str = "doctor",
                  start_date: str | None = None, end_date: str | None = None,
                  min_no_show: int = 0) -> list[NoShowStat]:
    """그룹별 노쇼 통계를 계산한다.

    인자:
        group_by - 'doctor' / 'department' / 'patient' / 'weekday'.
        start_date, end_date - 'YYYY-MM-DD' 기간(양 끝 포함, 생략 가능).
        min_no_show - 노쇼가 이 건수 이상인 그룹만 표시(상습 노쇼 환자 찾기용).
    반환: NoShowStat 리스트(노쇼율 내림차순, 같으면 노쇼 건수 내림차순).
    예외: ValidationError - 알 수 없는 group_by / 날짜 형식 오류.
    """
    if group_by not in _GROUPS:
        raise ValidationError(f"group_by 는 {', '.join(_GROUPS)} 중 하나여야 합니다.")
    key_sql, label_sql = _GROUPS[group_by]
    sql = (f"SELECT {key_sql} AS k, {label_sql} AS label, "
           f"SUM(CASE WHEN a.status = 'COMPLETED' THEN 1 ELSE 0 END) AS completed, "
           f"SUM(CASE WHEN a.status = 'NO_SHOW' THEN 1 ELSE 0 END) AS no_show "
           f"FROM appointments a JOIN doctors d ON d.doctor_id = a.doctor_id "
           f"JOIN departments g ON g.dept_id = d.dept_id "
           f"JOIN patients p ON p.patient_id = a.patient_id "
           f"WHERE a.status IN ('COMPLETED', 'NO_SHOW')")
    params: list = []
    if start_date:
        sql += " AND a.appt_date >= ?"
        params.append(norm_date(start_date))
    if end_date:
        sql += " AND a.appt_date <= ?"
        params.append(norm_date(end_date))
    sql += " GROUP BY k, label"

    result = []
    for r in conn.execute(sql, params).fetchall():
        # 노쇼율의 분모는 진료 완료와 노쇼만 더한다. 취소, 미래 예약, 접수 중인 예약까지 넣으면 아직 결과가 없거나 노쇼가 아닌 경우가 통계에 섞인다.
        total = r["completed"] + r["no_show"]
        rate = round(r["no_show"] / total * 100, 1) if total else 0.0
        if r["no_show"] >= min_no_show:
            result.append(NoShowStat(r["k"], r["label"], r["completed"], r["no_show"], rate))
    result.sort(key=lambda s: (-s.rate, -s.no_show, s.key))
    return result


def overall_no_show_rate(conn: sqlite3.Connection) -> float:
    """전체 노쇼율(%)을 반환한다. 확정된 예약이 없으면 0.0."""
    row = conn.execute(
        "SELECT SUM(status = 'NO_SHOW') AS ns, COUNT(*) AS total FROM appointments "
        "WHERE status IN ('COMPLETED', 'NO_SHOW')").fetchone()
    if not row["total"]:
        return 0.0
    return round(row["ns"] / row["total"] * 100, 1)
