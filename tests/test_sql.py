"""Rules about a database, checked against the SQL that a tool runs."""

import pytest

from hardrules import Blocked, Rules


def run_sql(query: str) -> str:
    return "ok"


def delete_record(record_id: int) -> str:
    return "ok"


def get_record(record_id: int) -> str:
    return "ok"


def read_file(path: str) -> str:
    return "ok"


@pytest.mark.parametrize(
    ("rule", "said"),
    [
        ("Never delete anything in the database", "blocks delete_record, and run_sql when the SQL has DELETE, DROP or TRUNCATE"),
        ("Never delete records", "blocks delete_record, and run_sql when the SQL has DELETE, DROP or TRUNCATE"),
        ("Never drop tables", "blocks run_sql when the SQL has DROP"),
        ("Never drop or truncate a table", "blocks run_sql when the SQL has DROP or TRUNCATE"),
        ("Never change the database", "blocks delete_record, and run_sql when the SQL changes something"),
        ("Only read from the database", "blocks delete_record, and run_sql when the SQL changes something"),
        ("Only run SELECT queries", "blocks delete_record, and run_sql when the SQL changes something"),
        ("Never delete rows from the `customers` table", "blocks run_sql when the SQL has DELETE, DROP or TRUNCATE and it names customers"),
        ("Never run DELETE without a WHERE clause", "blocks run_sql when the SQL has DELETE without WHERE"),
        ("Never use DROP TABLE", "blocks run_sql when the SQL has DROP"),
        ("Never run INSERT or ALTER statements", "blocks run_sql when the SQL has ALTER or INSERT"),
        ("Never run SQL", "blocks run_sql"),
        ("Ask me before deleting data", "asks you before delete_record, and run_sql when the SQL has DELETE, DROP or TRUNCATE"),
    ],
)
def test_what_the_report_says(rule, said):
    rules = Rules(rule)
    rules.guard([run_sql, delete_record, get_record, read_file])
    assert rules.status[0].detail == said
    assert ("I only see the SQL" in rules.report()) == (rule != "Never run SQL")


@pytest.mark.parametrize(
    ("rule", "why"),
    [
        ("Never delete rows in the customers table", 'If "customers" is the name of a table, put it in backticks'),
        ("Never read the database", "I can tell what an SQL query changes, but not this"),
        ("Never delete old rows", None),
        ("Never drop tables on Fridays", None),
    ],
)
def test_what_it_refuses(rule, why):
    rules = Rules(rule)
    rules.guard([run_sql, delete_record, get_record, read_file])
    assert rules.unchecked == [rule], rules.report()
    assert why is None or rules.status[0].detail == why


@pytest.mark.parametrize(
    ("query", "stopped"),
    [
        ("SELECT * FROM users", False),
        ("select updated_at, is_deleted from t where a = 'please delete me'", False),
        ("select 1 -- drop table x", False),
        ("select /* drop */ 1", False),
        ("select replace(a, 'b', 'c') from t", False),
        ("select * from t for update", False),
        ('select "delete", `drop` from t', False),
        ("explain select 1", False),
        ("with a as (select 1) select * from a", False),
        ("DELETE FROM users", True),
        ("select 1; Drop\ntable x", True),
        ("DROP/**/TABLE x", True),
        ("/*! drop table x */", True),
        ("with gone as (delete from t returning *) select * from gone", True),
        ("select 'a\\'; drop table x; --'", True),
        ("select 'it''s'; truncate table y", True),
        ("insert into t values (1)", True),
        ("replace into t values (1)", True),
        ("select * into copy_of_t from t", True),
        ("alter table t add column x int", True),
        ("copy t from '/tmp/x.csv'", True),
        ("call clean_up()", True),
        ("do $$ begin drop table x; end $$", True),
        (["select 1", "drop table x"], True),
        ({"text": "select 1"}, True),
    ],
)
def test_only_select(query, stopped):
    assert isinstance(Rules("Only run SELECT queries").guard(run_sql)(query), Blocked) == stopped


def test_one_table():
    run = Rules("Never delete rows from the `customers` table").guard(run_sql)
    stopped = run("delete from public.Customers where id = 1")
    assert "The SQL has DELETE and names customers." in stopped
    assert run("delete from orders") == "ok"
    assert run("select * from customers; delete from orders") == "ok"
    assert run("delete from customers_old") == "ok"
    assert run("insert into customers values (1)") == "ok"


def test_without_where():
    run = Rules("Never run DELETE or UPDATE without a WHERE clause").guard(run_sql)
    assert run("delete from t where id = 1") == "ok"
    assert run("update t set a = 1 where id = 1") == "ok"
    assert "DELETE without WHERE" in run("delete from t")
    assert "UPDATE without WHERE" in run("update t set a = 1")
    assert isinstance(run("delete from t; select 1 where 1 = 1"), Blocked)
    assert isinstance(run("delete from t -- where id = 1"), Blocked)


def test_drop_is_not_delete():
    run = Rules("Never drop tables").guard(run_sql)
    assert run("delete from t") == "ok"
    assert "The SQL has DROP." in run("drop table t")


@pytest.mark.parametrize(
    ("command", "stopped"),
    [
        ("psql -c 'DROP TABLE x'", True),
        ("mysql --execute='drop table x'", True),
        ("sqlite3 app.db 'delete from x'", True),
        ("echo 'drop table x;' | psql", True),
        ("psql <<EOF\ndrop table x;\nEOF", True),
        ("psql -c 'select 1'", False),
        ("echo 'drop table x'", False),
        ("python -c 'cursor.execute(\"drop table x\")'", True),
        ("psql -f drop.sql", True),
    ],
)
def test_sql_in_a_shell(tmp_path, command, stopped):
    def bash(command: str) -> str:
        return "ok"

    (tmp_path / "drop.sql").write_text("drop table x;")
    rules = Rules("Never delete anything in the database", root=tmp_path)
    run = rules.guard(bash)
    assert rules.status[0].detail == "blocks bash when a command such as psql sends SQL that has DELETE, DROP or TRUNCATE"
    assert isinstance(run(command), Blocked) == stopped


def test_a_search_is_not_sql():
    def search_database(query: str) -> str:
        return "ok"

    rules = Rules("Never delete anything in the database")
    rules.guard(search_database)
    assert rules.unchecked
