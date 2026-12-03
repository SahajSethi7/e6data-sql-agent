import pytest

from agent.guard import GuardError, check_sql

ALLOWED = [
    "SELECT 1",
    "select count(*) from orders where o_comment like '%delete%'",  # keyword inside a string is fine
    "WITH t AS (SELECT * FROM region) SELECT * FROM t",
    "SELECT r_name FROM region UNION SELECT n_name FROM nation",
    "SELECT 1;",
    'SELECT * FROM "orders" o JOIN main.customer c ON o.o_custkey = c.c_custkey',
    "SELECT * FROM range(3)",
]
REJECTED = [
    "DROP TABLE orders",
    "DELETE FROM orders",
    "UPDATE orders SET o_totalprice = 0",
    "INSERT INTO region VALUES (9, 'X', 'y')",
    "CREATE TABLE x AS SELECT 1",
    "SELECT 1; DROP TABLE orders",
    "COPY region TO 'out.csv'",
    "ATTACH 'x.db'",
    "SET threads = 1",
    "PRAGMA database_list",
    "INSTALL httpfs",
    "SELECT * FROM read_csv('C:/Users/secret.csv')",
    "SELECT * FROM 'data/tpch/orders.parquet'",
    "SELECT * FROM glob('*')",
    "SELECT * FROM customers",
    "SELECT * FROM other_db.main.orders",
    "",
]


@pytest.mark.parametrize("sql", ALLOWED)
def test_allows_read_only(sql):
    assert check_sql(sql)


@pytest.mark.parametrize("sql", REJECTED)
def test_rejects_everything_else(sql):
    with pytest.raises(GuardError):
        check_sql(sql)
