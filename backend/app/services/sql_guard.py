"""Checks AI-written SQL before it runs: read-only, and limited to known CSV tables."""
import re
import string
from typing import Iterable, Set, Tuple

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

# Functions sqlglot has no class for, but which are safe. Every other unknown function is
# rejected, because some can read any table (query_to_xml) or block the server (pg_sleep).
SAFE_UNKNOWN_FUNCTIONS = {"to_char", "date_part", "age", "btrim", "initcap", "make_date"}


class SqlNotAllowed(ValueError):
    """The generated SQL is invalid or does something Weave does not permit."""


# PostgreSQL lowercases only A-Z. str.lower() also turns the Kelvin sign into "k", for example.
ASCII_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def _identifier_name(identifier: exp.Identifier) -> str:
    """Return the name as PostgreSQL resolves it: unquoted names are lowercase."""
    name = identifier.name
    return name if identifier.args.get("quoted") else name.translate(ASCII_LOWER)


def _is_plain_name(name: str) -> bool:
    return re.fullmatch(r"[^\W\d][\w$]*", name) is not None


def _check_tables(
    tables: Iterable[exp.Table], allowed_tables: Set[str], with_names: Set[str]
) -> Set[str]:
    """Reject any table that is not allowed, and return the CSV tables that are read."""
    used = set()
    for table in tables:
        if (
            not isinstance(table.this, exp.Identifier)
            or table.args.get("db")
            or table.args.get("catalog")
        ):
            raise SqlNotAllowed(f"Table reference '{table.sql()}' is not allowed.")
        name = _identifier_name(table.this)
        if name in with_names:
            continue
        if name not in allowed_tables:
            raise SqlNotAllowed(f"Table '{name}' is not a CSV table in this collection.")
        used.add(name)
    return used


def guard_select(sql: str, allowed_tables: Set[str]) -> Tuple[str, Set[str]]:
    """
    Check that `sql` is one read-only query over `allowed_tables`.
    Returns the SQL to run and the CSV tables it reads. Raises SqlNotAllowed otherwise.
    """
    # sqlglot writes the SQL again, which can turn a checked name into live SQL. The text that
    # runs must therefore pass the same check itself.
    try:
        sql_to_run, _ = _check(sql, allowed_tables)
        rewritten, used = _check(sql_to_run, allowed_tables)
    except SqlNotAllowed:
        raise
    except ValueError as exc:  # sqlglot raises this for some malformed SQL
        raise SqlNotAllowed("Generated SQL could not be parsed.") from exc
    if rewritten != sql_to_run:
        raise SqlNotAllowed("Generated SQL could not be checked reliably.")
    return sql_to_run, used


def _check(sql: str, allowed_tables: Set[str]) -> Tuple[str, Set[str]]:
    """Check `sql` once. Returns it as sqlglot writes it, and the CSV tables it reads."""
    try:
        statements = sqlglot.parse(sql, dialect="postgres")
    except SqlglotError as exc:
        raise SqlNotAllowed("Generated SQL could not be parsed.") from exc

    if len(statements) != 1 or not isinstance(statements[0], exp.Query):
        raise SqlNotAllowed("Generated SQL must be a single SELECT query.")
    root = statements[0]
    root_with = root.args.get("with_")

    for node in root.walk():
        if isinstance(node, (exp.Into, exp.Lock, exp.DDL, exp.Command, exp.DML)) and not isinstance(
            node, exp.Query
        ):
            raise SqlNotAllowed("Generated SQL must be read-only.")
        if (
            isinstance(node, exp.Identifier)
            and not node.args.get("quoted")
            and not _is_plain_name(node.name)
        ):
            raise SqlNotAllowed("Generated SQL contains a name that is not allowed.")
        # sqlglot copies the contents of OPERATOR(...) without checking them
        if isinstance(node, exp.Operator):
            raise SqlNotAllowed("OPERATOR(...) is not allowed.")
        if isinstance(node, exp.Anonymous) and node.name.lower() not in SAFE_UNKNOWN_FUNCTIONS:
            raise SqlNotAllowed(f"Function '{node.name}' is not allowed.")
        if isinstance(node, exp.With) and node is not root_with:
            raise SqlNotAllowed("WITH is only allowed at the start of a query.")

    # A WITH entry sees only the entries before it, so `WITH chunks AS (SELECT * FROM chunks)`
    # reads the real table. Checking in order catches that.
    used: Set[str] = set()
    with_names: Set[str] = set()
    checked: Set[int] = set()
    if root_with:
        for entry in root_with.expressions:
            name = _identifier_name(entry.args["alias"].this)
            tables = list(entry.find_all(exp.Table))
            visible = with_names | {name} if root_with.args.get("recursive") else with_names
            used |= _check_tables(tables, allowed_tables, visible)
            checked.update(id(table) for table in tables)
            with_names.add(name)

    main_tables = [table for table in root.find_all(exp.Table) if id(table) not in checked]
    used |= _check_tables(main_tables, allowed_tables, with_names)

    if not used:
        raise SqlNotAllowed("Generated SQL does not read any CSV table.")
    # Comments are dropped so that nothing unchecked reaches the database
    return root.sql(dialect="postgres", comments=False), used
