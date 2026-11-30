# clinicqueue

병원 **진료 예약**과 **당일 접수 대기열**을 관리하는 Python CLI 프로그램입니다.
외부 패키지 없이 **표준 라이브러리 + SQLite** 만 사용하며, 모든 데이터는 **가상 데이터**입니다.

## 주요 기능
- 진료과·의사 주간 근무 시간표, 휴진일 관리
- 30분 슬롯 기준 예약 가능 시간 계산
- 예약 생성 / 취소 / 변경, 중복 예약 방지 (서비스 검사 + DB 부분 유니크 인덱스)
- 당일 접수 대기열: 응급 > 예약 > 일반 우선순위, 호출/완료
- 예상 대기시간 계산 (오늘 실측 평균 진료시간 반영)
- 노쇼 처리와 의사·진료과·환자·요일별 노쇼 통계

## 설치 / 실행
Python 3.10 이상만 있으면 됩니다. 설치할 패키지는 없습니다.

```bash
git clone <저장소 주소> && cd clinicqueue
python main.py seed                 # 가상 샘플 데이터 입력 (clinicqueue.db 자동 생성)
python main.py --help               # 전체 명령 보기
python -m unittest discover -s tests   # 테스트 실행
```

`python -m clinicqueue <명령>` 도 사용할 수 있습니다(이 경우 `PYTHONPATH=src` 필요).
공통 옵션: `--db 파일경로`(기본 `clinicqueue.db`, 환경변수 `CLINICQUEUE_DB`), `--now "YYYY-MM-DD HH:MM"`(현재 시각 고정, 데모/테스트용).

## 명령어 목록

| 명령 | 설명 |
|------|------|
| `init` / `seed` | DB 생성 / 샘플 데이터 입력 |
| `dept-list`, `doctor-list`, `schedule <의사>` | 진료과, 의사, 근무 시간표 조회 |
| `time-off <의사> <날짜>` | 휴진 등록 |
| `patient-add <이름> <생년월일>` | 환자 등록 |
| `slots <의사> <날짜> [--available-only]` | 30분 슬롯 상태 |
| `book <환자> <의사> <날짜> <시간>` | 예약 |
| `cancel <예약>` / `reschedule <예약> <날짜> <시간> [--doctor]` | 취소 / 변경 |
| `appt-list [--date --doctor --patient --status]` | 예약 조회 |
| `checkin <예약>` / `walkin <환자> <의사> [--emergency]` | 예약 접수 / 현장·응급 접수 |
| `queue <의사> [--all]` / `call-next <의사>` / `done <대기표>` / `ticket-cancel <대기표>` | 대기열 운영 |
| `wait <대기표>` | 예상 대기시간 |
| `noshow <예약>` / `noshow --auto` | 노쇼 처리 |
| `noshow-stats --by doctor/department/patient/weekday` | 노쇼 통계 |

## 실행 예시 (실제 출력, `--now` 로 시각 고정)

```
$ python main.py --now "2026-12-01 09:00" seed
샘플 데이터 입력 완료: {'departments': 5, 'doctors': 7, 'patients': 20, 'past_appointments': 244, 'future_appointments': 69}

$ python main.py --now "2026-12-01 09:00" slots 3 2026-12-02 --available-only
시간 | 상태
---------------
09:30 | 가능
10:00 | 가능
10:30 | 가능
11:30 | 가능
13:30 | 가능
...

$ python main.py --now "2026-12-01 09:00" book 1 3 2026-12-02 09:30 --reason 무릎통증
예약 완료: 예약번호 314

$ python main.py --now "2026-12-01 09:00" book 2 3 2026-12-02 09:30
오류: 2026-12-02 09:30 은(는) 이미 예약된 시간입니다.

$ python main.py --now "2026-12-01 09:05" reschedule 314 2026-12-02 10:30
예약 변경 완료: 314 -> 2026-12-02 10:30

$ python main.py --now "2026-12-01 11:25" checkin 250
접수 완료: 대기표 1
$ python main.py --now "2026-12-01 11:26" walkin 1 3 --note 발목통증
현장 접수 완료: 대기표 2 (일반)
$ python main.py --now "2026-12-01 11:28" walkin 2 3 --emergency --note 낙상
현장 접수 완료: 대기표 3 (응급)

$ python main.py --now "2026-12-01 11:29" queue 3
표ID | 번호 | 환자 | 우선순위 | 상태 | 도착 | 메모
-------------------------------------------
3 | 3 | 윤서연 | 응급 | WAITING | 11:28 | 낙상
1 | 1 | 문채원 | 예약 | WAITING | 11:25 |
2 | 2 | 강민준 | 일반 | WAITING | 11:26 | 발목통증

$ python main.py --now "2026-12-01 11:29" wait 2
대기표 2: 순번 3, 앞 대기 2명, 예상 20분 (평균 진료 10분, 근거 DEFAULT)

$ python main.py --now "2026-12-01 18:00" noshow --auto
노쇼 일괄 처리: 16건

$ python main.py --now "2026-12-01 18:00" noshow-stats --by department
구분 | 완료 | 노쇼 | 노쇼율(%)
-----------------------------
정형외과 | 54 | 14 | 20.6
소아청소년과 | 40 | 10 | 20.0
이비인후과 | 34 | 8 | 19.0
내과 | 55 | 12 | 17.9
피부과 | 28 | 5 | 15.2
전체 노쇼율: 18.8%
```

테스트 결과: `Ran 46 tests ... OK`

## 폴더 구조

```
clinicqueue/
├─ main.py                  실행 스크립트 (python main.py <명령>)
├─ src/clinicqueue/
│  ├─ cli.py                명령행 인터페이스
│  ├─ models.py             상태 코드, 값 객체
│  ├─ util.py, errors.py    날짜 유틸, 도메인 예외
│  ├─ seed.py               가상 데이터 시드
│  ├─ db/                   connection.py, schema.sql (테이블 8개)
│  └─ service/              schedule, appointment, queue, stats
├─ tests/                   unittest 46개
├─ data/sample_data.json    가상 진료과/의사/환자 데이터
└─ docs/                    설계 문서 5종
```

## 문서
1. [요구사항 분석서](docs/01-요구사항분석서.md)
2. [요구사항 명세서](docs/02-요구사항명세서.md)
3. [데이터 정의서 (ERD)](docs/03-데이터정의서.md)
4. [순서도](docs/04-순서도.md)
5. [포트폴리오](docs/05-포트폴리오.md)

## 알려진 한계
- 휴진 등록 시 기존 예약은 자동 취소/알림되지 않습니다.
- 시간대/공휴일은 고려하지 않으며 슬롯은 30분 고정입니다.
- 동시 접근은 DB 유니크 인덱스로 중복 예약만 방어하는 단일 파일 DB 수준입니다.

## 라이선스
MIT (LICENSE 참조)
