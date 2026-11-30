"""도메인 상수와 값 객체(dataclass) 정의.

목적: 상태 코드, 우선순위 코드, 계산 결과를 담는 데이터 구조를 한 곳에 모은다.
역할: 서비스 계층이 반환하는 Slot / WaitEstimate / NoShowStat 와 코드값 상수를 제공한다.
사용처: service/*.py, cli.py, tests/.
"""

from dataclasses import dataclass

# ---- 예약 상태 코드 ----
APPT_BOOKED = "BOOKED"          # 예약됨
APPT_CHECKED_IN = "CHECKED_IN"  # 접수 완료(대기열 등록됨)
APPT_COMPLETED = "COMPLETED"    # 진료 완료
APPT_CANCELLED = "CANCELLED"    # 취소
APPT_NO_SHOW = "NO_SHOW"        # 노쇼(예약 후 미방문)

# 슬롯을 점유하는 상태 (취소/노쇼는 슬롯을 비워준다)
ACTIVE_APPT_STATUSES = (APPT_BOOKED, APPT_CHECKED_IN, APPT_COMPLETED)

# ---- 대기표 상태 코드 ----
TICKET_WAITING = "WAITING"
TICKET_CALLED = "CALLED"        # 진료실 호출(진료 중)
TICKET_DONE = "DONE"
TICKET_CANCELLED = "CANCELLED"

# ---- 대기 우선순위 (숫자가 작을수록 먼저) ----
PRIORITY_EMERGENCY = 1  # 응급
PRIORITY_APPOINTED = 2  # 예약 환자(제시간 접수)
PRIORITY_WALKIN = 3     # 일반 당일 접수

PRIORITY_LABELS = {
    PRIORITY_EMERGENCY: "응급",
    PRIORITY_APPOINTED: "예약",
    PRIORITY_WALKIN: "일반",
}

# 예약 시간 후 이 시간(분)이 지나도 오지 않으면 노쇼 처리 가능
NO_SHOW_GRACE_MIN = 15

# 오늘 완료 진료가 이 건수 이상이면 실측 평균 진료시간을 대기시간 계산에 사용
MIN_SAMPLES_FOR_ACTUAL_AVG = 3


@dataclass(frozen=True)
class Slot:
    """하루 중 하나의 30분 슬롯.

    속성:
        time: 슬롯 시작 시각 'HH:MM'.
        state: 'AVAILABLE'(예약 가능) / 'BOOKED'(이미 예약) / 'PAST'(지난 시간).
    """

    time: str
    state: str


@dataclass(frozen=True)
class WaitEstimate:
    """대기표 하나에 대한 예상 대기시간 계산 결과.

    속성:
        ticket_id: 대기표 ID.
        position: 대기 순번(1 = 다음 차례). 이미 호출됐으면 0.
        ahead: 내 앞에서 기다리는 환자 수.
        minutes: 예상 대기시간(분).
        avg_consult_min: 계산에 쓴 평균 진료시간(분).
        basis: 평균 진료시간의 근거 'ACTUAL'(오늘 실측) 또는 'DEFAULT'(의사 기본값).
    """

    ticket_id: int
    position: int
    ahead: int
    minutes: int
    avg_consult_min: int
    basis: str


@dataclass(frozen=True)
class NoShowStat:
    """노쇼 통계 한 줄 (그룹 단위).

    속성:
        key: 그룹 식별자(의사ID/진료과ID/환자ID/요일번호).
        label: 사람이 읽는 이름.
        completed: 진료 완료 건수.
        no_show: 노쇼 건수.
        rate: 노쇼율(%) = no_show / (completed + no_show) * 100. 분모 0 이면 0.0.
    """

    key: int
    label: str
    completed: int
    no_show: int
    rate: float
