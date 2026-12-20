import os
from datetime import datetime

from airflow import DAG
from airflow.operators.python import PythonOperator


def run_ingest():
    from app.ingest import ingest_documents

    kb_path = os.getenv("KNOWLEDGE_BASE_PATH", "/opt/airflow/knowledge-base")
    count = ingest_documents(kb_path)
    print(f"Ingest selesai: {count} chunk ter-index ke OpenSearch.")


with DAG(
    dag_id="ingest_documents",
    description="Scan backend/knowledge_base, chunk, embed, dan index ke OpenSearch (mathai-docs)",
    start_date=datetime(2026, 1, 1),
    schedule=None,
    catchup=False,
    tags=["mathai", "rag"],
) as dag:
    ingest_task = PythonOperator(
        task_id="ingest_documents",
        python_callable=run_ingest,
    )
