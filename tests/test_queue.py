"""당일 대기열 / 대기시간 / 노쇼 통계 테스트.

목적: 응급 우선순위, 호출 순서, 예상 대기시간, 노쇼율 계산을 검증한다.
역할: service/queue.py, service/stats.py 의 단위 테스트.
사용처: python -m unittest discover -s tests
"""

import unittest
from datetime import datetime

from helpers import MONDAY, NOW, ClinicTestCase
from clinicqueue.errors import InvalidStateError, ValidationError
from clinicqueue.service import appointment, queue, stats

T0 = datetime(2026, 12, 7, 9, 0)  # 월요일 09:00 (진료일)


def at(minute: int) -> datetime:
    """월요일 09:00 + minute 분."""
    return datetime(2026, 12, 7, 9, minute)


class QueueOrderTest(ClinicTestCase):
    """대기열 정렬/호출 테스트."""

    def test_emergency_jumps_ahead_of_walkin(self):
        """나중에 온 응급 환자가 먼저 온 일반 환자보다 먼저 호출된다."""
        queue.add_walkin(self.conn, self.p1, self.doctor, now=at(0))
        emer = queue.add_walkin(self.conn, self.p2, self.doctor, emergency=True, now=at(5))
        self.assertEqual(queue.call_next(self.conn, self.doctor, at(6))["ticket_id"], emer)

    def test_appointed_before_walkin_regardless_of_arrival(self):
        """예약 환자(제시간 접수)는 먼저 온 일반 환자보다 앞선다."""
        queue.add_walkin(self.conn, self.p1, self.doctor, now=at(0))
        a = appointment.book(self.conn, self.p2, self.doctor, MONDAY, "09:30", now=NOW)
        t = queue.check_in(self.conn, a, at(20))
        self.assertEqual(queue.call_next(self.conn, self.doctor, at(21))["ticket_id"], t)

    def test_same_priority_fifo(self):
        """같은 우선순위는 도착 순서대로 호출된다."""
        t1 = queue.add_walkin(self.conn, self.p1, self.doctor, now=at(0))
        queue.add_walkin(self.conn, self.p2, self.doctor, now=at(1))
        self.assertEqual(queue.call_next(self.conn, self.doctor, at(2))["ticket_id"], t1)

    def test_late_checkin_demoted_to_walkin(self):
        """예약 시각 + 15분을 넘겨 접수하면 일반(3) 우선순위가 된다."""
        a = appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00", now=NOW)
        t = queue.check_in(self.conn, a, at(40))
        self.assertEqual(queue.get_ticket(self.conn, t)["priority"], 3)

    def test_checkin_only_on_appointment_day(self):
        """예약 날짜가 오늘이 아니면 접수할 수 없다."""
        a = appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00", now=NOW)
        with self.assertRaises(InvalidStateError):
            queue.check_in(self.conn, a, NOW)

    def test_one_patient_at_a_time(self):
        """진료 중인 환자가 있으면 다음 호출은 거절된다."""
        queue.add_walkin(self.conn, self.p1, self.doctor, now=at(0))
        queue.add_walkin(self.conn, self.p2, self.doctor, now=at(1))
        queue.call_next(self.conn, self.doctor, at(2))
        with self.assertRaises(InvalidStateError):
            queue.call_next(self.conn, self.doctor, at(3))

    def test_duplicate_active_ticket_blocked(self):
        """대기 중인 환자가 다시 접수하면 거절된다."""
        queue.add_walkin(self.conn, self.p1, self.doctor, now=at(0))
        with self.assertRaises(InvalidStateError):
            queue.add_walkin(self.conn, self.p1, self.doctor, now=at(1))

    def test_walkin_on_non_working_day_rejected_but_emergency_ok(self):
        """휴진/비근무일에는 일반 접수 불가, 응급은 가능."""
        sunday = datetime(2026, 12, 6, 10, 0)
        with self.assertRaises(ValidationError):
            queue.add_walkin(self.conn, self.p1, self.doctor, now=sunday)
        self.assertGreater(queue.add_walkin(self.conn, self.p1, self.doctor, emergency=True, now=sunday), 0)

    def test_complete_updates_appointment(self):
        """진료 완료 시 연결된 예약이 COMPLETED 가 된다."""
        a = appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00", now=NOW)
        t = queue.check_in(self.conn, a, at(0))
        queue.call_next(self.conn, self.doctor, at(1))
        queue.complete(self.conn, t, at(11))
        self.assertEqual(appointment.get_appointment(self.conn, a)["status"], "COMPLETED")

    def test_cancel_ticket_restores_booking(self):
        """접수를 취소하면 예약은 BOOKED 로 돌아간다."""
        a = appointment.book(self.conn, self.p1, self.doctor, MONDAY, "09:00", now=NOW)
        t = queue.check_in(self.conn, a, at(0))
        queue.cancel_ticket(self.conn, t, at(1))
        self.assertEqual(appointment.get_appointment(self.conn, a)["status"], "BOOKED")


class WaitEstimateTest(ClinicTestCase):
    """예상 대기시간 테스트 (의사 기본 평균 10분)."""

    def test_wait_scales_with_people_ahead(self):
        """앞 2명이면 2 x 10 = 20분 (진료 중 환자 없음)."""
        queue.add_walkin(self.conn, self.p1, self.doctor, now=at(0))
        queue.add_walkin(self.conn, self.p2, self.doctor, now=at(1))
        t3 = queue.add_walkin(self.conn, self.p3, self.doctor, now=at(2))
        w = queue.estimate_wait(self.conn, t3, at(3))
        self.assertEqual((w.ahead, w.position, w.minutes, w.basis), (2, 3, 20, "DEFAULT"))

    def test_wait_includes_remaining_of_current_patient(self):
        """진료 중 환자가 4분 경과했으면 남은 6분 + 앞 0명."""
        queue.add_walkin(self.conn, self.p1, self.doctor, now=at(0))
        t2 = queue.add_walkin(self.conn, self.p2, self.doctor, now=at(1))
        queue.call_next(self.conn, self.doctor, at(2))
        self.assertEqual(queue.estimate_wait(self.conn, t2, at(6)).minutes, 6)

    def test_emergency_wait_ignores_lower_priority(self):
        """응급 환자는 앞선 일반 환자를 세지 않는다."""
        queue.add_walkin(self.conn, self.p1, self.doctor, now=at(0))
        e = queue.add_walkin(self.conn, self.p2, self.doctor, emergency=True, now=at(1))
        w = queue.estimate_wait(self.conn, e, at(2))
        self.assertEqual((w.ahead, w.minutes), (0, 0))

    def test_actual_average_used_after_three_done(self):
        """오늘 3건 이상 완료되면 실측 평균(여기서는 5분)을 사용한다."""
        pats = [self.p1, self.p2, self.p3]
        minute = 0
        for p in pats:  # 각 5분씩 진료
            t = queue.add_walkin(self.conn, p, self.doctor, now=at(minute))
            queue.call_next(self.conn, self.doctor, at(minute))
            queue.complete(self.conn, t, at(minute + 5))
            minute += 5
        p4 = self.conn.execute("INSERT INTO patients (name, birth_date, created_at) "
                               "VALUES ('환자D', '1990-01-01', 'x')").lastrowid
        self.conn.commit()
        queue.add_walkin(self.conn, p4, self.doctor, now=at(20))
        avg, basis = queue.average_consult_minutes(self.conn, self.doctor, MONDAY)
        self.assertEqual((avg, basis), (5, "ACTUAL"))


class StatsTest(ClinicTestCase):
    """노쇼 통계 테스트."""

    def _insert(self, patient: int, day: str, time: str, status: str) -> None:
        """통계용 과거 예약을 직접 INSERT 한다."""
        self.conn.execute(
            "INSERT INTO appointments (patient_id, doctor_id, appt_date, slot_time, status, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'x', 'x')",
            (patient, self.doctor, day, time, status))
        self.conn.commit()

    def test_no_show_rate(self):
        """완료 3 + 노쇼 1 이면 노쇼율 25.0%."""
        for i, st in enumerate(["COMPLETED", "COMPLETED", "COMPLETED", "NO_SHOW"]):
            self._insert(self.p1, "2026-11-0%d" % (i + 2), "09:00", st)
        row = stats.no_show_stats(self.conn, "doctor")[0]
        self.assertEqual((row.completed, row.no_show, row.rate), (3, 1, 25.0))
        self.assertEqual(stats.overall_no_show_rate(self.conn), 25.0)

    def test_cancelled_and_booked_excluded(self):
        """취소/예약 상태는 분모에 포함되지 않는다."""
        self._insert(self.p1, "2026-11-02", "09:00", "CANCELLED")
        self._insert(self.p1, "2026-11-03", "09:00", "BOOKED")
        self.assertEqual(stats.no_show_stats(self.conn, "doctor"), [])

    def test_min_no_show_filter_by_patient(self):
        """min_no_show 로 상습 노쇼 환자만 걸러낸다."""
        self._insert(self.p1, "2026-11-02", "09:00", "NO_SHOW")
        self._insert(self.p1, "2026-11-03", "09:00", "NO_SHOW")
        self._insert(self.p2, "2026-11-02", "09:30", "NO_SHOW")
        rows = stats.no_show_stats(self.conn, "patient", min_no_show=2)
        self.assertEqual([r.label for r in rows], ["환자A"])

    def test_period_filter_and_bad_group(self):
        """기간 필터가 적용되고, 잘못된 그룹 기준은 ValidationError."""
        self._insert(self.p1, "2026-10-01", "09:00", "NO_SHOW")
        self.assertEqual(stats.no_show_stats(self.conn, "doctor", start_date="2026-11-01"), [])
        with self.assertRaises(ValidationError):
            stats.no_show_stats(self.conn, "bogus")


if __name__ == "__main__":
    unittest.main()
