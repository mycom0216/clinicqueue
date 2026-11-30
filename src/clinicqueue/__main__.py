"""`python -m clinicqueue` 진입점.

목적: 패키지를 모듈로 실행할 때 CLI 를 호출한다.
역할: cli.main() 의 반환값(종료 코드)을 프로세스 종료 코드로 전달한다.
사용처: 터미널에서 `python -m clinicqueue --help`.
"""

import sys

from .cli import main

if __name__ == "__main__":
    sys.exit(main())
