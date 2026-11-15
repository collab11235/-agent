"""Copy legacy JSON job profiles into PostgreSQL without overwriting profiles."""
import argparse
import json
from pathlib import Path

from psycopg.types.json import Jsonb

from models.schemas import SavedJobProfile
from server.storage.configuration import connection


def migrate(path: Path) -> tuple[int, int]:
    records = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(records, dict):
        raise ValueError("Expected a JSON object containing saved jobs.")
    profiles = [SavedJobProfile.model_validate(row) for row in records.values()]
    keys = [profile.name.strip().lower() for profile in profiles]
    if "" in keys or len(set(keys)) != len(keys):
        raise ValueError("Saved jobs contain empty or duplicate names.")

    inserted = 0
    with connection() as conn:
        for key, profile in zip(keys, profiles, strict=True):
            result = conn.execute(
                """INSERT INTO hopewise_configuration (category, item_key, payload)
                   VALUES ('jobs', %s, %s) ON CONFLICT DO NOTHING""",
                (key, Jsonb(profile.model_dump(mode="json"))),
            )
            inserted += result.rowcount
    return inserted, len(profiles) - inserted


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    added, existing = migrate(parser.parse_args().source)
    print(f"Jobs imported: {added}; existing profiles retained: {existing}.")
