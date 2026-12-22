"""Create the tables and load data/*.json. Safe to run again: `python -m twiggy.seed`."""

import json
from pathlib import Path

from sqlalchemy import func, select

from twiggy.config import Settings
from twiggy.db import Base, make_sessions, upsert_insert
from twiggy.models import Dish, Restaurant

DATA = Path(__file__).parent.parent / "data"


def seed(sessions) -> tuple[int, int]:
    Base.metadata.create_all(sessions.kw["bind"])
    with sessions.begin() as session:
        for model, filename in ((Restaurant, "restaurants.json"), (Dish, "dishes.json")):
            columns = [c.name for c in model.__table__.columns]
            rows = [
                {c: row[c] for c in columns}
                for row in json.loads((DATA / filename).read_text(encoding="utf8"))
            ]
            insert = upsert_insert(session, model)
            update = {c: insert.excluded[c] for c in columns if c != "id"}
            session.execute(insert.on_conflict_do_update(index_elements=["id"], set_=update), rows)
        return tuple(session.scalar(select(func.count()).select_from(m)) for m in (Restaurant, Dish))


if __name__ == "__main__":
    restaurants, dishes = seed(make_sessions(Settings.from_env().database_url))
    print(f"{restaurants} restaurants, {dishes} dishes")
