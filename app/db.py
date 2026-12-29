import os
import psycopg2

POSTGRES_READONLY_DSN = os.environ.get(
    "POSTGRES_READONLY_DSN",
    "postgresql://mathai_readonly:readonly_dev_only@localhost:5432/mathai_operasional",
)
POSTGRES_WRITER_DSN = os.environ.get(
    "POSTGRES_WRITER_DSN",
    "postgresql://mathai_writer:writer_dev_only@localhost:5432/mathai_operasional",
)
POSTGRES_APP_DSN = os.environ.get(
    "POSTGRES_APP_DSN",
    "postgresql://mathai_app:app_dev_only@localhost:5432/mathai_operasional",
)

def get_connection():
    return psycopg2.connect(POSTGRES_READONLY_DSN, connect_timeout=5)

def get_write_connection():
    return psycopg2.connect(POSTGRES_WRITER_DSN, connect_timeout=5)

def get_app_connection():
    return psycopg2.connect(POSTGRES_APP_DSN, connect_timeout=5)