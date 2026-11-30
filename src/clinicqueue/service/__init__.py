"""서비스(비즈니스 로직) 서브패키지.

목적: DB 접근과 규칙 검증을 CLI 와 분리해 테스트 가능하게 만든다.
역할: schedule(시간표/슬롯), appointment(예약), queue(대기열), stats(노쇼 통계) 모듈을 묶는다.
사용처: cli.py, seed.py, tests/.
"""

from . import appointment, queue, schedule, stats

__all__ = ["appointment", "queue", "schedule", "stats"]
