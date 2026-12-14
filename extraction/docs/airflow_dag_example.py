"""Example Airflow DAG: one BashOperator per pipeline step. Copy to the dags folder and adjust PROJECT.

Not run as part of this project. Exit code 99 (nothing changed) marks `extract` as skipped, and
Airflow then skips check, publish and sample. Exit code 2 (quality gate) fails `check` without retry.
"""
from datetime import datetime, timedelta

from airflow import DAG
from airflow.operators.bash import BashOperator

PROJECT = '/Users/vthai/Documents/NCKH/extraction'
STEPS = ['crawl', 'export', 'test', 'streets', 'extract', 'check', 'publish', 'sample']

with DAG(
    dag_id='real_estate_extraction',
    start_date=datetime(2026, 11, 1),
    schedule=None,          # run by hand; set a cron expression later
    catchup=False,
    max_active_runs=1,      # steps share one lock and one published state
    default_args={'retries': 1, 'retry_delay': timedelta(minutes=5)},
) as dag:
    previous = None
    for name in STEPS:
        task = BashOperator(
            task_id=name,
            bash_command=f"cd {PROJECT} && python3 main.py step {name} --run-id '{{{{ run_id }}}}'",
            skip_on_exit_code=99,
            retries=0 if name in {'crawl', 'test', 'check'} else 1,
        )
        if previous:
            previous >> task
        previous = task
