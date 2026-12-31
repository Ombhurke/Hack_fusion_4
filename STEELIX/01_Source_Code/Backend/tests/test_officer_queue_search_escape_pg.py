"""Real PostgreSQL regression coverage for officer queue ILIKE ESCAPE '!' search."""

from __future__ import annotations

import psycopg
import pytest

from app.core.config import get_settings
from app.core.database import open_backend_service_transaction
from app.services.officer_queue_service import (
    ILIKE_ESCAPE_CHAR,
    build_ilike_contains_pattern,
)


def test_build_ilike_contains_pattern_escapes_escape_char_then_wildcards() -> None:
    assert ILIKE_ESCAPE_CHAR == "!"
    assert build_ilike_contains_pattern("LS-2026-248C9703") == "%LS-2026-248C9703%"
    assert build_ilike_contains_pattern("100%_!test") == "%100!%!_!!test%"
    assert build_ilike_contains_pattern("!%_") == "%!!!%!_%"
    assert build_ilike_contains_pattern("a\\b'c") == "%a\\b'c%"
    with pytest.raises(ValueError, match="single character"):
        build_ilike_contains_pattern("abc", escape_char="!!")


def _require_live_pg_url() -> str:
    url = get_settings().database_url
    if not url:
        pytest.skip("DATABASE_URL is not configured for live PostgreSQL regression.")
    return url


@pytest.mark.parametrize(
    ("search_term", "expected_ids"),
    [
        ("LS-2026-248C9703", {"exact-248"}),
        ("ls-2026-42a223d5", {"exact-42a"}),
        ("248c97", {"exact-248"}),
        ("100%", {"pct"}),
        ("road_work", {"underscore"}),
        ("alert!now", {"bang"}),
        ("O'Brien", {"quote"}),
        (r"path\ward", {"backslash"}),
        ("no-such-case-zzz", set()),
    ],
)
def test_real_postgres_ilike_escape_matches_literals_without_invalid_escape(
    search_term: str,
    expected_ids: set[str],
) -> None:
    """Executes real PostgreSQL ILIKE ... ESCAPE '!' in a read-only transaction (zero writes)."""
    db_url = _require_live_pg_url()
    pattern = build_ilike_contains_pattern(search_term)
    with psycopg.connect(db_url, connect_timeout=10) as conn:
        with conn.transaction():
            conn.execute("SET TRANSACTION READ ONLY")
            scs = conn.execute("SHOW standard_conforming_strings").fetchone()
            assert scs is not None and scs[0] == "on"

            rows = conn.execute(
                f"""
                WITH sample(id, tracking_ref, title, dept_id, jur_id) AS (
                    VALUES
                        ('exact-248', 'LS-2026-248C9703', 'Sample road repair', 'D001', 'J1'),
                        ('exact-42a', 'LS-2026-42A223D5', 'Water leak check', 'D002', 'J1'),
                        ('pct', 'LS-PCT', 'Discount 100%% claim', 'D001', 'J1'),
                        ('pct-trap', 'LS-PCT-TRAP', 'Discount 1000 claim', 'D001', 'J1'),
                        ('underscore', 'LS-UND', 'Marker road_work pending', 'D001', 'J1'),
                        ('underscore-trap', 'LS-UTRAP', 'Marker roadXwork pending', 'D001', 'J1'),
                        ('bang', 'LS-BANG', 'Urgent alert!now check', 'D001', 'J1'),
                        ('quote', 'LS-QTE', 'Near O''Brien Chowk', 'D001', 'J1'),
                        ('backslash', 'LS-BSL', 'Sector path\\ward 4', 'D001', 'J1')
                )
                SELECT id
                FROM sample
                WHERE (
                    tracking_ref ILIKE %s ESCAPE '{ILIKE_ESCAPE_CHAR}'
                    OR title ILIKE %s ESCAPE '{ILIKE_ESCAPE_CHAR}'
                )
                """,
                (pattern, pattern),
            ).fetchall()
            matched = {str(r[0]) for r in rows}
            assert matched == expected_ids


def test_real_postgres_combined_scope_and_live_schema_search() -> None:
    """Verify combined dept/jurisdiction filtering + live app.grievances search (read-only)."""
    _require_live_pg_url()
    pattern = build_ilike_contains_pattern("water")
    sql_base = """
        WITH sample(id, tracking_ref, title, dept_id, jur_id) AS (
            VALUES
                ('ok-1', 'LS-1', 'Water main leak', 'D002', 'J1'),
                ('wrong-dept', 'LS-2', 'Water tank road', 'D001', 'J1'),
                ('wrong-jur', 'LS-3', 'Water valve broken', 'D002', 'J2')
        )
    """
    with open_backend_service_transaction(get_settings()) as conn:
        conn.execute("SET TRANSACTION READ ONLY")
        count = conn.execute(
            sql_base
            + f"""
            SELECT COUNT(*)::int FROM sample
            WHERE dept_id = %s AND jur_id = %s
              AND (title ILIKE %s ESCAPE '{ILIKE_ESCAPE_CHAR}')
            """,
            ("D002", "J1", pattern),
        ).fetchone()
        rows = conn.execute(
            sql_base
            + f"""
            SELECT id FROM sample
            WHERE dept_id = %s AND jur_id = %s
              AND (title ILIKE %s ESCAPE '{ILIKE_ESCAPE_CHAR}')
            """,
            ("D002", "J1", pattern),
        ).fetchall()
        assert count is not None and count[0] == 1
        assert [str(r[0]) for r in rows] == ["ok-1"]

        # Real app.grievances + app.category_master query for both reported tracking refs.
        for ref in ("LS-2026-248C9703", "LS-2026-42A223D5", "100%_!test"):
            p = build_ilike_contains_pattern(ref)
            res = conn.execute(
                f"""
                SELECT COUNT(*)::int
                FROM app.grievances g
                JOIN app.category_master cm ON cm.category_id = g.category_id
                WHERE (
                    g.tracking_ref ILIKE %s ESCAPE '{ILIKE_ESCAPE_CHAR}'
                    OR g.title ILIKE %s ESCAPE '{ILIKE_ESCAPE_CHAR}'
                    OR g.public_summary ILIKE %s ESCAPE '{ILIKE_ESCAPE_CHAR}'
                    OR cm.category_name ILIKE %s ESCAPE '{ILIKE_ESCAPE_CHAR}'
                    OR cm.subcategory ILIKE %s ESCAPE '{ILIKE_ESCAPE_CHAR}'
                    OR COALESCE(g.broad_locality, '') ILIKE %s ESCAPE '{ILIKE_ESCAPE_CHAR}'
                )
                """,
                (p,) * 6,
            ).fetchone()
            assert res is not None and res[0] >= 0
