FROM astrocrpublic.azurecr.io/runtime:3.4-2

# dbt and the Snowflake driver get their own virtualenv, so their dependencies can never
# clash with Airflow's. Tasks call /usr/local/airflow/dbt_venv/bin/dbt and .../bin/python.
# The Astro base image has already copied this project into /usr/local/airflow (owned by the
# astro user), so the requirements file is read from there.
RUN python -m venv /usr/local/airflow/dbt_venv \
    && /usr/local/airflow/dbt_venv/bin/pip install --no-cache-dir -r /usr/local/airflow/dbt-requirements.txt
