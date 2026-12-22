"""Create tables and (re)load the dataset.

Usage (from backend/):  uv run python -m scripts.seed [--force]
"""

import sys

from app.db import Base, SessionLocal, engine
from app.seed import seed


def main() -> None:
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        stats = seed(db, force="--force" in sys.argv)
    print(stats)


if __name__ == "__main__":
    main()
