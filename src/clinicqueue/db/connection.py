"""SQLite 연결 및 스키마 초기화.

목적: DB 파일(또는 메모리 DB)에 연결하고, 앱 시작 시 스키마를 자동 생성한다.
역할: 외래키 활성화, Row 팩토리 설정, schema.sql 실행.
사용처: cli.py, seed.py, tests/.
"""

import sqlite3
from pathlib import Path

# schema.sql 은 이 파일과 같은 폴더에 있다.
SCHEMA_PATH = Path(__file__).with_name("schema.sql")


def connect(db_path: str = "clinicqueue.db") -> sqlite3.Connection:
    """SQLite 연결을 만들고 스키마를 보장한다.

    인자: db_path - DB 파일 경로. ':memory:' 이면 메모리 DB(테스트용).
    반환: 외래키 제약이 켜지고 row 를 이름으로 접근할 수 있는 Connection.
    예외: sqlite3.Error - 파일을 열 수 없을 때.
    """
    conn = sqlite3.connect(db_path)
    # 컬럼을 row["name"] 처럼 이름으로 읽기 위한 설정
    conn.row_factory = sqlite3.Row
    # SQLite 는 기본적으로 외래키 검사를 하지 않으므로 연결마다 켜야 한다.
    # SQLite는 연결별로 외래 키 검사를 켜야 한다. 앱에서 만드는 연결은 스키마를 쓰기 전에 검사하도록 설정한다.
    conn.execute("PRAGMA foreign_keys = ON")
    init_schema(conn)
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    """schema.sql 을 실행해 테이블/인덱스를 만든다 (이미 있으면 건너뜀).

    인자: conn - 열려 있는 연결.
    반환: 없음.
    """
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    conn.executescript(sql)
    conn.commit()
