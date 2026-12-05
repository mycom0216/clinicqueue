"""명령줄 인터페이스(CLI).

목적: 서비스 계층 기능을 터미널 명령으로 노출한다.
역할: argparse 로 하위 명령을 정의하고, 결과를 표 형태 텍스트로 출력하며,
      도메인 예외(ClinicError)를 한국어 오류 메시지와 종료 코드 1 로 바꾼다.
사용처: `python -m clinicqueue <명령>` 또는 `python main.py <명령>`.
"""

import argparse
import os
import sys

from . import __version__
from .db import connect
from .errors import ClinicError
from .models import PRIORITY_LABELS
from .seed import seed as run_seed
from .service import appointment, queue, schedule, stats
from .util import norm_date, parse_now

WEEKDAY_NAMES = ["월", "화", "수", "목", "금", "토", "일"]
STATE_MARK = {"AVAILABLE": "가능", "BOOKED": "예약됨", "PAST": "지남"}


def _print_table(headers: list[str], rows: list[list]) -> None:
    """간단한 텍스트 표를 출력한다 (한글 폭은 고려하지 않고 탭 정렬 대신 ' | ' 구분)."""
    print(" | ".join(headers))
    print("-" * (len(" | ".join(headers)) + 8))
    for row in rows:
        print(" | ".join(str(c) for c in row))
    if not rows:
        print("(결과 없음)")


def build_parser() -> argparse.ArgumentParser:
    """argparse 파서와 모든 하위 명령을 구성한다. 반환: ArgumentParser."""
    p = argparse.ArgumentParser(prog="clinicqueue", description="병원 진료 예약·대기열 관리 CLI")
    p.add_argument("--version", action="version", version=f"clinicqueue {__version__}")
    p.add_argument("--db", default=os.environ.get("CLINICQUEUE_DB", "clinicqueue.db"),
                   help="DB 파일 경로 (기본: clinicqueue.db 또는 환경변수 CLINICQUEUE_DB)")
    p.add_argument("--now", help="현재 시각 고정 'YYYY-MM-DD HH:MM' (데모/테스트용)")
    sub = p.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="DB 와 스키마 생성")
    sub.add_parser("seed", help="가상 샘플 데이터 입력")
    sub.add_parser("dept-list", help="진료과 목록")

    s = sub.add_parser("doctor-list", help="의사 목록")
    s.add_argument("--dept", type=int, help="진료과 ID")

    s = sub.add_parser("schedule", help="의사 주간 근무 시간표")
    s.add_argument("doctor", type=int)

    s = sub.add_parser("time-off", help="의사 휴진일 등록")
    s.add_argument("doctor", type=int)
    s.add_argument("date")
    s.add_argument("--reason", default="")

    s = sub.add_parser("patient-add", help="환자 등록")
    s.add_argument("name")
    s.add_argument("birth_date")
    s.add_argument("--phone", default="")

    s = sub.add_parser("slots", help="의사·날짜의 30분 슬롯 상태")
    s.add_argument("doctor", type=int)
    s.add_argument("date")
    s.add_argument("--available-only", action="store_true", help="예약 가능한 슬롯만")

    s = sub.add_parser("book", help="예약 생성")
    s.add_argument("patient", type=int)
    s.add_argument("doctor", type=int)
    s.add_argument("date")
    s.add_argument("time")
    s.add_argument("--reason", default="")

    s = sub.add_parser("cancel", help="예약 취소")
    s.add_argument("appt", type=int)
    s.add_argument("--reason", default="")

    s = sub.add_parser("reschedule", help="예약 변경")
    s.add_argument("appt", type=int)
    s.add_argument("date")
    s.add_argument("time")
    s.add_argument("--doctor", type=int, help="의사도 바꿀 때")

    s = sub.add_parser("appt-list", help="예약 목록")
    s.add_argument("--date")
    s.add_argument("--doctor", type=int)
    s.add_argument("--patient", type=int)
    s.add_argument("--status")

    s = sub.add_parser("checkin", help="예약 환자 접수(대기열 등록)")
    s.add_argument("appt", type=int)

    s = sub.add_parser("walkin", help="현장 접수 (--emergency 로 응급)")
    s.add_argument("patient", type=int)
    s.add_argument("doctor", type=int)
    s.add_argument("--emergency", action="store_true")
    s.add_argument("--note", default="")

    s = sub.add_parser("queue", help="의사별 당일 대기열")
    s.add_argument("doctor", type=int)
    s.add_argument("--date", help="기본: 오늘")
    s.add_argument("--all", action="store_true", help="완료/취소 포함")

    s = sub.add_parser("call-next", help="다음 환자 호출")
    s.add_argument("doctor", type=int)

    s = sub.add_parser("done", help="진료 완료 처리")
    s.add_argument("ticket", type=int)

    s = sub.add_parser("ticket-cancel", help="대기표 취소")
    s.add_argument("ticket", type=int)

    s = sub.add_parser("wait", help="예상 대기시간")
    s.add_argument("ticket", type=int)

    s = sub.add_parser("noshow", help="노쇼 처리 (--auto 로 일괄)")
    s.add_argument("appt", type=int, nargs="?")
    s.add_argument("--auto", action="store_true", help="유예시간 지난 BOOKED 전부 처리")

    s = sub.add_parser("noshow-stats", help="노쇼 통계")
    s.add_argument("--by", default="doctor", choices=["doctor", "department", "patient", "weekday"])
    s.add_argument("--from", dest="start")
    s.add_argument("--to", dest="end")
    s.add_argument("--min-no-show", type=int, default=0)
    return p


# CLI는 명령행의 값을 서비스 호출로 옮기고 결과를 표현한다. 대기 순서나 예약 조건을 이 화면에 다시 구현하면 다른 진입점의 판단과 달라질 수 있다.
def _run(args: argparse.Namespace, conn) -> None:
    """파싱된 명령을 실행한다. 도메인 오류는 호출자(main)가 처리한다."""
    from datetime import datetime
    now = parse_now(args.now) if args.now else datetime.now()
    c = args.command

    if c == "init":
        print(f"DB 준비 완료: {args.db}")
    elif c == "seed":
        print("샘플 데이터 입력 완료:", run_seed(conn, now=now))
    elif c == "dept-list":
        _print_table(["ID", "진료과", "설명"],
                     [[r["dept_id"], r["name"], r["description"]] for r in schedule.list_departments(conn)])
    elif c == "doctor-list":
        _print_table(["ID", "이름", "진료과", "평균진료(분)"],
                     [[r["doctor_id"], r["name"], r["dept_name"], r["avg_consult_min"]]
                      for r in schedule.list_doctors(conn, args.dept)])
    elif c == "schedule":
        _print_table(["요일", "시작", "종료"],
                     [[WEEKDAY_NAMES[r["weekday"]], r["start_time"], r["end_time"]]
                      for r in schedule.list_schedule(conn, args.doctor)])
    elif c == "time-off":
        schedule.add_time_off(conn, args.doctor, args.date, args.reason)
        print(f"휴진 등록: 의사 {args.doctor}, {norm_date(args.date)}")
    elif c == "patient-add":
        print(f"환자 등록 완료: ID {schedule.add_patient(conn, args.name, args.birth_date, args.phone, now)}")
    elif c == "slots":
        slots = schedule.get_day_slots(conn, args.doctor, args.date, now)
        if args.available_only:
            slots = [s for s in slots if s.state == "AVAILABLE"]
        _print_table(["시간", "상태"], [[s.time, STATE_MARK[s.state]] for s in slots])
    elif c == "book":
        appt_id = appointment.book(conn, args.patient, args.doctor, args.date, args.time, args.reason, now)
        print(f"예약 완료: 예약번호 {appt_id}")
    elif c == "cancel":
        appointment.cancel(conn, args.appt, args.reason, now)
        print(f"예약 취소 완료: {args.appt}")
    elif c == "reschedule":
        appointment.reschedule(conn, args.appt, args.date, args.time, args.doctor, now)
        print(f"예약 변경 완료: {args.appt} -> {norm_date(args.date)} {args.time}")
    elif c == "appt-list":
        rows = appointment.list_appointments(conn, args.date, args.doctor, args.patient, args.status)
        _print_table(["예약", "날짜", "시간", "환자", "의사", "진료과", "상태"],
                     [[r["appt_id"], r["appt_date"], r["slot_time"], r["patient_name"],
                       r["doctor_name"], r["dept_name"], r["status"]] for r in rows])
    elif c == "checkin":
        print(f"접수 완료: 대기표 {queue.check_in(conn, args.appt, now)}")
    elif c == "walkin":
        tid = queue.add_walkin(conn, args.patient, args.doctor, args.emergency, args.note, now)
        print(f"현장 접수 완료: 대기표 {tid} ({'응급' if args.emergency else '일반'})")
    elif c == "queue":
        day = norm_date(args.date) if args.date else now.strftime("%Y-%m-%d")
        rows = queue.list_queue(conn, args.doctor, day, args.all)
        _print_table(["표ID", "번호", "환자", "우선순위", "상태", "도착", "메모"],
                     [[r["ticket_id"], r["ticket_no"], r["patient_name"], PRIORITY_LABELS[r["priority"]],
                       r["status"], r["arrived_at"][11:16], r["note"]] for r in rows])
    elif c == "call-next":
        t = queue.call_next(conn, args.doctor, now)
        print(f"호출: 대기표 {t['ticket_id']} (번호 {t['ticket_no']})")
    elif c == "done":
        queue.complete(conn, args.ticket, now)
        print(f"진료 완료: 대기표 {args.ticket}")
    elif c == "ticket-cancel":
        queue.cancel_ticket(conn, args.ticket, now)
        print(f"대기표 취소: {args.ticket}")
    elif c == "wait":
        w = queue.estimate_wait(conn, args.ticket, now)
        print(f"대기표 {w.ticket_id}: 순번 {w.position}, 앞 대기 {w.ahead}명, "
              f"예상 {w.minutes}분 (평균 진료 {w.avg_consult_min}분, 근거 {w.basis})")
    elif c == "noshow":
        if args.auto:
            print(f"노쇼 일괄 처리: {appointment.auto_mark_no_shows(conn, now)}건")
        elif args.appt is not None:
            appointment.mark_no_show(conn, args.appt, now)
            print(f"노쇼 처리 완료: {args.appt}")
        else:
            raise ClinicError("예약 번호 또는 --auto 가 필요합니다.")
    elif c == "noshow-stats":
        rows = stats.no_show_stats(conn, args.by, args.start, args.end, args.min_no_show)
        _print_table(["구분", "완료", "노쇼", "노쇼율(%)"], [[s.label, s.completed, s.no_show, s.rate] for s in rows])
        print(f"전체 노쇼율: {stats.overall_no_show_rate(conn)}%")


def main(argv: list[str] | None = None) -> int:
    """CLI 진입 함수.

    인자: argv - 명령행 인자 리스트(None 이면 sys.argv 사용).
    반환: 종료 코드 (0 성공, 1 도메인 오류).
    """
    # Windows 콘솔에서 한글이 깨지지 않도록 출력 인코딩을 UTF-8 로 맞춘다.
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stderr.reconfigure(encoding="utf-8")
    args = build_parser().parse_args(argv)
    conn = connect(args.db)  # 연결 시 스키마가 자동 생성된다
    try:
        _run(args, conn)
        return 0
    except ClinicError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
    finally:
        conn.close()
