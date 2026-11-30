"""DB 서브패키지.

목적: SQLite 연결과 스키마 초기화를 담당한다.
역할: connect(), init_schema() 를 외부에 노출한다.
사용처: cli.py, seed.py, tests/.
"""

from .connection import connect, init_schema

__all__ = ["connect", "init_schema"]
