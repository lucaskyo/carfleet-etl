import sys
from pathlib import Path


RAIZ_SRC = Path(__file__).parent / "src"
if str(RAIZ_SRC) not in sys.path:
    sys.path.insert(0, str(RAIZ_SRC))

from frota_etl.main import main


if __name__ == "__main__":
    raise SystemExit(main())
