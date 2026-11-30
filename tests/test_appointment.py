"""예약 생성/취소/변경/노쇼 테스트.

목적: 중복 예약 방지와 예약 상태 전이 규칙을 검증한다.
역할: service/appointment.py 의 단위 테스트.
사용처: python -m unittest discover -s tests
"""

import sqlite3
import unittest
from datetime import datetime

from helpers import MONDAY, NOW, ClinicTestCase
from clinicqueue.errors import (DuplicateBookingError, InvalidStateError,
                                SlotUnavailableError)
from clinicqueue.service import appointment, schedule


class BookTest(ClinicTestCase):
    """예약 생성 테스트."""

    def test_book_success(self):
        """정상 예약은 BOOKED 로 저장되고 이력이 남는다."""
        appt_id = appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00", "감기", NOW)
        row = appointment.get_appointment(self.conn, appt_id)
        self.assertEqual(row["status"], "BOOKED")
        logs = self.conn.execute("SELECT action FROM appointment_logs WHERE appt_id = ?", (appt_id,)).fetchall()
        self.assertEqual([r["action"] for r in logs], ["BOOK"])

    def test_double_booking_same_slot_blocked(self):
        """같은 의사·시간에 두 번째 환자가 예약하면 거절된다."""
        appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00", now=NOW)
        with self.assertRaises(SlotUnavailableError):
            appointment.book(self.conn, self.p2, self.doctor, MONDAY, "09:00", now=NOW)

    def test_unique_index_is_last_defense(self):
        """서비스 검사를 우회해 직접 INSERT 해도 부분 유니크 인덱스가 중복을 막는다."""
        appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00", now=NOW)
        with self.assertRaises(sqlite3.IntegrityError):
            self.conn.execute(
                "INSERT INTO appointments (patient_id, doctor_id, appt_date, slot_time, status, "
                "created_at, updated_at) VALUES (?, ?, ?, '09:00', 'BOOKED', 'x', 'x')",
                (self.p2, self.doctor, MONDAY))

    def test_patient_cannot_double_book_other_doctor(self):
        """한 환자가 같은 시간에 다른 의사에게 예약하면 DuplicateBookingError."""
        doc2 = schedule.add_doctor(self.conn, self.dept, "박의사", 10)
        schedule.add_schedule(self.conn, doc2, 0, "09:00", "11:00")
        appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00", now=NOW)
        with self.assertRaises(DuplicateBookingError):
            appointment.book(self.conn, self.p1, doc2, MONDAY, "09:00", now=NOW)

    def test_outside_working_hours(self):
        """점심시간(12:00)은 근무 시간표에 없어 예약 불가."""
        with self.assertRaises(SlotUnavailableError):
            appointment.book(self.conn, self.p1, self.doctor, MONDAY, "12:00", now=NOW)

    def test_off_grid_time_rejected(self):
        """30분 단위가 아닌 시간(09:15)은 예약 불가."""
        with self.assertRaises(SlotUnavailableError):
            appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:15", now=NOW)

    def test_past_slot_rejected(self):
        """이미 지난 시간은 예약 불가."""
        with self.assertRaises(SlotUnavailableError):
            appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00",
                             now=datetime(2026, 12, 7, 9, 30))


class CancelRescheduleTest(ClinicTestCase):
    """취소/변경 테스트."""

    def test_cancel_frees_slot(self):
        """취소하면 같은 슬롯을 다른 환자가 예약할 수 있다."""
        a = appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00", now=NOW)
        appointment.cancel(self.conn, a, "개인 사정", NOW)
        self.assertEqual(appointment.get_appointment(self.conn, a)["status"], "CANCELLED")
        appointment.book(self.conn, self.p2, self.doctor, MONDAY, "09:00", now=NOW)

    def test_cancel_twice_fails(self):
        """이미 취소한 예약은 다시 취소할 수 없다."""
        a = appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00", now=NOW)
        appointment.cancel(self.conn, a, now=NOW)
        with self.assertRaises(InvalidStateError):
            appointment.cancel(self.conn, a, now=NOW)

    def test_cannot_cancel_after_start(self):
        """진료 시작 시각이 지난 예약은 취소할 수 없다."""
        a = appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00", now=NOW)
        with self.assertRaises(InvalidStateError):
            appointment.cancel(self.conn, a, now=datetime(2026, 12, 7, 9, 5))

    def test_reschedule_moves_slot(self):
        """변경하면 기존 슬롯은 비고 새 슬롯이 점유된다."""
        a = appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00", now=NOW)
        appointment.reschedule(self.conn, a, MONDAY, "10:00", now=NOW)
        avail = schedule.get_available_slots(self.conn, self.doctor, MONDAY, NOW)
        self.assertIn("09:00", avail)
        self.assertNotIn("10:00", avail)

    def test_reschedule_to_taken_slot_keeps_original(self):
        """이미 찬 슬롯으로 변경 실패 시 기존 예약은 그대로다."""
        a = appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00", now=NOW)
        appointment.book(self.conn, self.p2, self.doctor, MONDAY, "10:00", now=NOW)
        with self.assertRaises(SlotUnavailableError):
            appointment.reschedule(self.conn, a, MONDAY, "10:00", now=NOW)
        self.assertEqual(appointment.get_appointment(self.conn, a)["slot_time"], "09:00")

    def test_reschedule_same_slot_rejected(self):
        """같은 시간으로의 변경은 의미가 없어 거절된다."""
        a = appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00", now=NOW)
        with self.assertRaises(InvalidStateError):
            appointment.reschedule(self.conn, a, MONDAY, "09:00", now=NOW)


class NoShowTest(ClinicTestCase):
    """노쇼 처리 테스트."""

    def test_no_show_requires_grace_period(self):
        """예약 시각 + 15분 전에는 노쇼 처리 불가, 이후에는 가능."""
        a = appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00", now=NOW)
        with self.assertRaises(InvalidStateError):
            appointment.mark_no_show(self.conn, a, datetime(2026, 12, 7, 9, 10))
        appointment.mark_no_show(self.conn, a, datetime(2026, 12, 7, 9, 15))
        self.assertEqual(appointment.get_appointment(self.conn, a)["status"], "NO_SHOW")

    def test_auto_mark_only_overdue(self):
        """일괄 처리는 유예시간이 지난 예약만 노쇼로 바꾼다."""
        appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00", now=NOW)
        appointment.book(self.conn, self.p2, self.doctor, MONDAY, "10:00", now=NOW)
        n = appointment.auto_mark_no_shows(self.conn, datetime(2026, 12, 7, 9, 30))
        self.assertEqual(n, 1)


if __name__ == "__main__":
    unittest.main()
