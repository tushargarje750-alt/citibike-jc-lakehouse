# Airflow (v2 Phase 2)

Runs the Snowflake side of the pipeline on a schedule with Apache Airflow 3.4 (Astro Runtime 3.4-2),
locally in Docker through the Astro CLI.

| DAG | What it does |
|---|---|
| `citibike_snowflake` | `load_bronze` → `dbt_run` → `dbt_test` on the Snowflake target. Mondays 07:00 New York time; 2 retries per task, 5 minutes apart; time limits of 30, 20 and 15 minutes per task and 1 hour per run; e-mail when a task fails for the last time. |
| `alert_test` | Fails on purpose so the failure e-mail can be checked. Manual only. |

## Run it

```bash
cd orchestration/airflow
cp .env.example .env        # then fill it in (git-ignored)
astro dev start             # builds the image, then opens Airflow at http://localhost:8080
astro dev pytest            # DAG and alert tests, inside the Airflow image
astro dev stop
```

- dbt and the Snowflake driver live in their own virtualenv in the image (`dbt-requirements.txt`).
- `docker-compose.override.yml` mounts the repo at `/usr/local/airflow/repo` and
  `~/.snowflake/keys` read-only at `/usr/local/airflow/snowflake_keys`.
- Alerts use plain SMTP (`include/alerts.py`); with Gmail that needs an app password.
