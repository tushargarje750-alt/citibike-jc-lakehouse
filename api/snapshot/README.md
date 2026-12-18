# Gold-table snapshot

A saved copy of the two gold tables the API serves (`daily_ridership`, `top_stations`), written by
`python -m app.export_snapshot`. The API answers from it when Snowflake cannot be reached, so the
demo keeps working after the Snowflake trial ends. `manifest.json` records when it was exported.
