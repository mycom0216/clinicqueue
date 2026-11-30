"""도메인 예외 정의.

목적: 비즈니스 규칙 위반을 의미 있는 예외 타입으로 구분한다.
역할: 서비스 계층이 raise 하고, CLI 계층이 잡아서 사용자에게 한국어 메시지로 보여준다.
사용처: service/*.py, cli.py, tests/.
"""


class ClinicError(Exception):
    """모든 clinicqueue 도메인 예외의 부모 클래스."""


class ValidationError(ClinicError):
    """입력값 형식/범위가 잘못되었을 때 (예: 날짜 형식 오류)."""


class NotFoundError(ClinicError):
    """요청한 환자/의사/예약/대기표가 존재하지 않을 때."""


class SlotUnavailableError(ClinicError):
    """요청한 시간 슬롯이 예약 불가능할 때 (근무 외, 휴진, 이미 예약됨, 지난 시간)."""


class DuplicateBookingError(ClinicError):
    """같은 환자가 같은 시간에 이미 다른 유효 예약을 가지고 있을 때."""


class InvalidStateError(ClinicError):
    """현재 상태에서 허용되지 않는 동작일 때 (예: 이미 취소된 예약을 다시 취소)."""
