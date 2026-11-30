"""프로젝트 루트 실행 스크립트.

목적: 패키지를 설치하지 않고 `python main.py <명령>` 으로 바로 실행할 수 있게 한다.
역할: src/ 폴더를 import 경로에 추가한 뒤 clinicqueue CLI 를 호출한다.
사용처: 터미널 (예: python main.py seed).
"""

import sys
from pathlib import Path

# src 레이아웃이므로 설치 없이 실행하려면 src 를 sys.path 에 넣어야 한다.
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from clinicqueue.cli import main  # noqa: E402  (sys.path 설정 후 import 해야 하므로)

if __name__ == "__main__":
    sys.exit(main())
