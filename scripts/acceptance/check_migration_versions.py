from __future__ import annotations

import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "supabase" / "migrations"


def main() -> int:
    versions: dict[str, list[str]] = defaultdict(list)
    invalid: list[str] = []
    files = sorted(MIGRATIONS.glob("*.sql"))

    for path in files:
        version = path.name.split("_", 1)[0]
        if not re.fullmatch(r"\d{14}", version):
            invalid.append(path.name)
        versions[version].append(path.name)

    duplicates = {version: names for version, names in versions.items() if len(names) > 1}
    if invalid or duplicates:
        if invalid:
            print("Invalid migration version prefix (expected 14 digits):")
            for name in invalid:
                print(f"  - {name}")
        if duplicates:
            print("Duplicate migration versions:")
            for version, names in sorted(duplicates.items()):
                print(f"  {version}:")
                for name in names:
                    print(f"    - {name}")
        return 1

    print(f"Validated {len(files)} Supabase migrations: all version prefixes are unique.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
