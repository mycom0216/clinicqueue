"""날짜/시각 문자열 변환 유틸리티.

목적: DB 에 저장하는 문자열 형식(YYYY-MM-DD, HH:MM, YYYY-MM-DD HH:MM:SS)을 한 곳에서 관리한다.
역할: 문자열 <-> datetime 변환과 형식 검증. 형식이 틀리면 ValidationError 를 발생시킨다.
사용처: service/*.py, cli.py.
"""

from datetime import date, datetime, time

from .errors import ValidationError

DATE_FMT = "%Y-%m-%d"
TIME_FMT = "%H:%M"
DATETIME_FMT = "%Y-%m-%d %H:%M:%S"

# 예약 슬롯 길이(분). 요구사항: 30분 단위 슬롯.
SLOT_MINUTES = 30


def parse_date(text: str) -> date:
    """'YYYY-MM-DD' 문자열을 date 로 변환한다.

    인자: text - 날짜 문자열.
    반환: datetime.date.
    예외: ValidationError - 형식이 맞지 않을 때.
    """
    try:
        return datetime.strptime(text, DATE_FMT).date()
    except (ValueError, TypeError):
        raise ValidationError(f"날짜 형식이 올바르지 않습니다(YYYY-MM-DD): {text!r}")


def parse_time(text: str) -> time:
    """'HH:MM' 문자열을 time 으로 변환한다.

    인자: text - 시각 문자열.
    반환: datetime.time.
    예외: ValidationError - 형식이 맞지 않을 때.
    """
    try:
        return datetime.strptime(text, TIME_FMT).time()
    except (ValueError, TypeError):
        raise ValidationError(f"시각 형식이 올바르지 않습니다(HH:MM): {text!r}")


def parse_now(text: str) -> datetime:
    """CLI 의 --now 옵션('YYYY-MM-DD HH:MM')을 datetime 으로 변환한다.

    데모/테스트에서 "현재 시각"을 고정하기 위해 사용한다.
    예외: ValidationError - 형식 오류.
    """
    try:
        return datetime.strptime(text, "%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        raise ValidationError(f"--now 형식이 올바르지 않습니다(YYYY-MM-DD HH:MM): {text!r}")


def norm_date(text: str) -> str:
    """날짜 문자열을 검증하고 0 패딩된 표준 형식으로 되돌린다 ('2026-1-5' -> '2026-01-05')."""
    return parse_date(text).strftime(DATE_FMT)


def norm_time(text: str) -> str:
    """시각 문자열을 검증하고 'HH:MM' 표준 형식으로 되돌린다."""
    return parse_time(text).strftime(TIME_FMT)


def fmt_dt(moment: datetime) -> str:
    """datetime 을 DB 저장용 'YYYY-MM-DD HH:MM:SS' 문자열로 만든다."""
    return moment.strftime(DATETIME_FMT)


def parse_dt(text: str) -> datetime:
    """DB 에 저장된 'YYYY-MM-DD HH:MM:SS' 문자열을 datetime 으로 되돌린다."""
    return datetime.strptime(text, DATETIME_FMT)


# SQLite 저장용 날짜 문자열과 시각 문자열을 datetime 하나로 만든다. 단순 표시가 아니라 현재 시각과 예약 시각의 순서 또는 시간 차를 계산하는 데 쓴다.
def slot_start(appt_date: str, slot_time: str) -> datetime:
    """예약 날짜 + 슬롯 시작 시각을 하나의 datetime 으로 합친다."""
    return datetime.strptime(f"{appt_date} {slot_time}", "%Y-%m-%d %H:%M")
