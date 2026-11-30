"""테스트 공용 도우미.

목적: 모든 테스트가 같은 방식으로 메모리 DB 와 기본 데이터를 준비하도록 한다.
역할: src 경로 등록, 기본 픽스처(진료과 1, 의사 1, 환자 3, 월~금 근무 시간표) 생성.
사용처: tests/test_*.py.
"""

import sys
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from clinicqueue.db import connect  # noqa: E402
from clinicqueue.service import schedule  # noqa: E402

# 2026-12-07 은 월요일, 2026-12-06 은 일요일이다.
MONDAY = "2026-12-07"
SUNDAY = "2026-12-06"
NOW = datetime(2026, 12, 1, 10, 0)  # 화요일 오전 10시 (MONDAY 는 미래)


class ClinicTestCase(unittest.TestCase):
    """메모리 DB 와 기본 데이터를 setUp 에서 만들어 주는 테스트 베이스 클래스."""

    def setUp(self) -> None:
        """진료과 1개, 의사 1명(평균 10분), 환자 3명, 월~금 09:00-11:00 / 14:00-15:00 근무 등록."""
        self.conn = connect(":memory:")
        self.dept = schedule.add_department(self.conn, "내과")
        self.doctor = schedule.add_doctor(self.conn, self.dept, "김의사", 10)
        for wd in range(5):
            schedule.add_schedule(self.conn, self.doctor, wd, "09:00", "11:00")
            schedule.add_schedule(self.conn, self.doctor, wd, "14:00", "15:00")
        self.p1 = schedule.add_patient(self.conn, "환자A", "1990-01-01", "010-0000-0001", NOW)
        self.p2 = schedule.add_patient(self.conn, "환자B", "1991-02-02", "010-0000-0002", NOW)
        self.p3 = schedule.add_patient(self.conn, "환자C", "1992-03-03", "010-0000-0003", NOW)

    def tearDown(self) -> None:
        """연결을 닫는다."""
        self.conn.close()
