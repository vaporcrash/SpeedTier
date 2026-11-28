"""Pokémon Champions base-stat lookups shared by the MCP server and the voice agent."""

from functools import lru_cache
from pathlib import Path

import polars as pl

CSV_PATH = Path(__file__).resolve().parents[2] / "pokemon_champions_base_stats.csv"
STAT_COLUMNS = ["hp", "atk", "def", "spa", "spd", "spe", "bst"]


@lru_cache(maxsize=1)
def load_stats() -> pl.DataFrame:
    return pl.read_csv(CSV_PATH).with_columns(pl.col("form").fill_null(""))


def find(name: str, form: str = "") -> dict:
    """Return one Pokémon's row. With no form given, the base form is preferred."""
    df = load_stats()
    rows = df.filter(pl.col("name").str.to_lowercase() == name.strip().lower())
    if rows.is_empty():
        raise ValueError(f"No Pokémon named {name!r} in the dataset")
    if form.strip():
        match = rows.filter(pl.col("form").str.to_lowercase() == form.strip().lower())
        if match.is_empty():
            forms = ", ".join(f or "base" for f in rows["form"].to_list())
            raise ValueError(f"{rows['name'][0]} has no {form!r} form. Forms: {forms}")
        rows = match
    else:
        base = rows.filter(pl.col("form") == "")
        rows = base if not base.is_empty() else rows
    return rows.row(0, named=True)


def label(row: dict) -> str:
    return f"{row['form']} {row['name']}" if row["form"] else row["name"]


def get_stats(name: str, form: str = "") -> dict:
    row = find(name, form)
    forms = load_stats().filter(pl.col("name") == row["name"])["form"].to_list()
    return {
        "pokemon": label(row),
        "types": [t for t in (row["type1"], row["type2"]) if t],
        **{col: row[col] for col in STAT_COLUMNS},
        "other_forms": [f or "base" for f in forms if f != row["form"]],
    }


def speed_compare(name1: str, name2: str, form1: str = "", form2: str = "") -> str:
    a, b = find(name1, form1), find(name2, form2)
    la, lb = label(a), label(b)
    if a["spe"] > b["spe"]:
        verdict = f"{la} is faster than {lb}"
    elif a["spe"] < b["spe"]:
        verdict = f"{lb} is faster than {la}"
    else:
        verdict = f"{la} and {lb} have the same base Speed (a speed tie)"
    return f"{verdict}: base Speed {a['spe']} vs {b['spe']}."


def speed_tier(name: str, form: str = "", neighbors: int = 3) -> dict:
    """Where a Pokémon sits in the base-Speed ranking, with the nearest entries above and below."""
    row = find(name, form)
    ranked = load_stats().sort(["spe", "name"], descending=[True, False])
    faster = ranked.filter(pl.col("spe") > row["spe"])
    slower = ranked.filter(pl.col("spe") < row["spe"])
    ties = ranked.filter((pl.col("spe") == row["spe"]) & ~((pl.col("name") == row["name"]) & (pl.col("form") == row["form"])))

    def names(df: pl.DataFrame) -> list[str]:
        return [f"{label(r)} ({r['spe']})" for r in df.iter_rows(named=True)]

    return {
        "pokemon": label(row),
        "base_speed": row["spe"],
        "rank": faster.height + 1,
        "out_of": ranked.height,
        "ties": names(ties),
        "just_faster": names(faster.tail(neighbors)),
        "just_slower": names(slower.head(neighbors)),
    }
