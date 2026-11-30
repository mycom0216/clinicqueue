"""슬롯 계산 / 근무 시간표 테스트.

목적: 30분 슬롯 분할, 휴진, 지난 시간, 예약된 슬롯 표시가 올바른지 검증한다.
역할: service/schedule.py 의 단위 테스트.
사용처: python -m unittest discover -s tests
"""

import sqlite3
import unittest
from datetime import datetime

from helpers import MONDAY, NOW, SUNDAY, ClinicTestCase
from clinicqueue.errors import NotFoundError, ValidationError
from clinicqueue.service import appointment, schedule


class SlotGenerationTest(unittest.TestCase):
    """generate_slot_times 순수 함수 테스트."""

    def test_split_into_half_hour_slots(self):
        """09:00~11:00 은 4개 슬롯."""
        self.assertEqual(schedule.generate_slot_times("09:00", "11:00"),
                         ["09:00", "09:30", "10:00", "10:30"])

    def test_partial_last_slot_is_dropped(self):
        """구간 끝을 넘는 슬롯(10:30~11:00 이 10:45 를 넘음)은 만들지 않는다."""
        self.assertEqual(schedule.generate_slot_times("09:00", "10:45"),
                         ["09:00", "09:30", "10:00"])


class DaySlotsTest(ClinicTestCase):
    """get_day_slots / get_available_slots 테스트."""

    def test_monday_has_six_slots(self):
        """월요일은 오전 4 + 오후 2 = 6 슬롯이 모두 예약 가능."""
        self.assertEqual(len(schedule.get_available_slots(self.conn, self.doctor, MONDAY, NOW)), 6)

    def test_weekend_has_no_slots(self):
        """근무 시간표가 없는 일요일은 슬롯이 없다."""
        self.assertEqual(schedule.get_day_slots(self.conn, self.doctor, SUNDAY, NOW), [])

    def test_time_off_removes_all_slots(self):
        """휴진일에는 시간표가 있어도 슬롯이 없다."""
        schedule.add_time_off(self.conn, self.doctor, MONDAY, "학회")
        self.assertEqual(schedule.get_day_slots(self.conn, self.doctor, MONDAY, NOW), [])

    def test_booked_slot_is_marked(self):
        """예약된 슬롯은 BOOKED 로 표시되고 available 목록에서 빠진다."""
        appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:30", now=NOW)
        states = {s.time: s.state for s in schedule.get_day_slots(self.conn, self.doctor, MONDAY, NOW)}
        self.assertEqual(states["09:30"], "BOOKED")
        self.assertNotIn("09:30", schedule.get_available_slots(self.conn, self.doctor, MONDAY, NOW))

    def test_past_slots_marked_past_today(self):
        """오늘 이미 지난 슬롯은 PAST. 10:00 기준 09:00,09:30,10:00 은 지남."""
        now = datetime(2026, 12, 7, 10, 0)
        states = {s.time: s.state for s in schedule.get_day_slots(self.conn, self.doctor, MONDAY, now)}
        self.assertEqual([states[t] for t in ("09:00", "09:30", "10:00", "10:30")],
                         ["PAST", "PAST", "PAST", "AVAILABLE"])

    def test_unknown_doctor_raises(self):
        """없는 의사는 NotFoundError."""
        with self.assertRaises(NotFoundError):
            schedule.get_day_slots(self.conn, 999, MONDAY, NOW)

    def test_overlapping_schedule_rejected(self):
        """같은 요일에 겹치는 근무 구간은 등록할 수 없다."""
        with self.assertRaises(ValidationError):
            schedule.add_schedule(self.conn, self.doctor, 0, "10:30", "12:00")

    def test_bad_date_format(self):
        """잘못된 날짜 형식은 ValidationError."""
        with self.assertRaises(ValidationError):
            schedule.get_day_slots(self.conn, self.doctor, "2026/12/07", NOW)


if __name__ == "__main__":
    unittest.main()
