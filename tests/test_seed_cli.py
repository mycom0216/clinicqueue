"""시드와 CLI 통합 테스트.

목적: 샘플 데이터 입력과 CLI 명령(성공/오류 종료 코드)이 실제로 동작하는지 검증한다.
역할: seed.py, cli.py 의 통합 테스트(임시 DB 파일 사용).
사용처: python -m unittest discover -s tests
"""

import os
import tempfile
import unittest
from datetime import datetime

from helpers import NOW  # noqa: F401  (sys.path 설정을 위해 import)
from clinicqueue.cli import main
from clinicqueue.db import connect
from clinicqueue.errors import ClinicError
from clinicqueue.seed import seed


class SeedTest(unittest.TestCase):
    """seed() 테스트."""

    def test_seed_creates_data_and_is_not_repeatable(self):
        """시드는 6개 이상 테이블에 데이터를 넣고, 두 번째 실행은 거절된다."""
        conn = connect(":memory:")
        summary = seed(conn, now=datetime(2026, 12, 1, 9, 0))
        self.assertEqual(summary["doctors"], 7)
        self.assertGreater(summary["past_appointments"], 50)
        self.assertGreater(summary["future_appointments"], 20)
        with self.assertRaises(ClinicError):
            seed(conn, now=datetime(2026, 12, 1, 9, 0))
        conn.close()


class CliTest(unittest.TestCase):
    """CLI 종료 코드와 흐름 테스트."""

    def setUp(self):
        """임시 DB 파일 경로를 만든다."""
        fd, self.path = tempfile.mkstemp(suffix=".db")
        os.close(fd)

    def tearDown(self):
        """임시 DB 파일을 지운다."""
        os.remove(self.path)

    def run_cli(self, *args) -> int:
        """공통 옵션(--db, --now)을 붙여 CLI 를 실행하고 종료 코드를 반환한다."""
        return main(["--db", self.path, "--now", "2026-12-01 09:00", *args])

    def test_full_flow(self):
        """seed -> 슬롯 조회 -> 환자 등록 -> 노쇼 통계 흐름이 모두 종료 코드 0."""
        self.assertEqual(self.run_cli("seed"), 0)
        self.assertEqual(self.run_cli("slots", "1", "2026-12-09"), 0)
        self.assertEqual(self.run_cli("patient-add", "테스트", "2000-01-01"), 0)
        self.assertEqual(self.run_cli("noshow-stats", "--by", "department"), 0)

    def test_error_returns_code_1(self):
        """도메인 오류(없는 환자 예약)는 종료 코드 1."""
        self.assertEqual(self.run_cli("init"), 0)
        self.assertEqual(self.run_cli("book", "99", "1", "2026-12-09", "09:00"), 1)


if __name__ == "__main__":
    unittest.main()
