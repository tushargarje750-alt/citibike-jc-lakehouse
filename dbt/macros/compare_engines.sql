{#
  v2: proves Databricks and Snowflake give the same answers from the same bronze months.
  Prints one "FP|metric|value" line per check, sorted, so two runs can be compared with diff:

      dbt run-operation compare_engines --args "{max_month: '202610'}" > ../data/fp_databricks.txt
      dbt run-operation compare_engines --args "{max_month: '202610'}" --target snowflake > ../data/fp_snowflake.txt
      diff <(grep -o 'FP|.*' ../data/fp_databricks.txt) <(grep -o 'FP|.*' ../data/fp_snowflake.txt)

  Only rows from source months up to max_month are counted, so an engine that has loaded a
  newer month still compares fairly. Lines starting with "approx_" use a percentile, which
  the two engines compute differently (see cross_db.sql); a small difference there is expected.
#}
{% macro compare_engines(max_month='202610') %}
    {% if not execute %}{{ return('') }}{% endif %}
    {% set m = "_source_month <= '" ~ max_month ~ "'" %}
    {% set fct = ref('fct_trips') %}
    {% set last_day = max_month[:4] ~ '-' ~ max_month[4:] ~ '-01' %}

    {% set totals = rows_as_dicts(run_query(
        "select "
        ~ "(select count(*) from " ~ ref('stg_citibike__trips') ~ " where " ~ m ~ ") as staged_rows, "
        ~ "(select count(*) from " ~ fct ~ " where " ~ m ~ ") as accepted_rows, "
        ~ "(select count(*) from " ~ ref('trips_quarantine') ~ " where " ~ m ~ ") as rejected_rows, "
        ~ "(select count(distinct ride_id) from " ~ fct ~ " where " ~ m ~ ") as distinct_ride_ids, "
        ~ "(select count(distinct start_station_id) from " ~ fct ~ " where " ~ m ~ ") as distinct_start_stations"
    ))[0] %}

    {% set trips = rows_as_dicts(run_query(
        "select "
        ~ "sum(duration_seconds) as total_duration_seconds, "
        ~ "min(duration_seconds) as min_duration_seconds, "
        ~ "max(duration_seconds) as max_duration_seconds, "
        ~ "sum(started_hour) as sum_started_hour, "
        ~ "sum(day_of_week) as sum_day_of_week, "
        ~ "sum(case when is_weekend then 1 else 0 end) as weekend_trips, "
        ~ "sum(case when day_name = 'Monday' then 1 else 0 end) as monday_trips, "
        ~ "sum(case when day_name = 'Sunday' then 1 else 0 end) as sunday_trips, "
        ~ "sum(case when member_casual = 'member' then 1 else 0 end) as member_trips, "
        ~ "sum(case when member_casual = 'casual' then 1 else 0 end) as casual_trips, "
        ~ "sum(case when rideable_type = 'electric_bike' then 1 else 0 end) as electric_trips, "
        ~ "sum(case when is_round_trip then 1 else 0 end) as round_trips, "
        ~ "sum(case when not has_end_station then 1 else 0 end) as trips_without_end_station, "
        ~ "sum(case when temperature_mean_c is null then 1 else 0 end) as trips_without_weather "
        ~ "from " ~ fct ~ " where " ~ m
    ))[0] %}

    {% set reasons = rows_as_dicts(run_query(
        "select rejection_reason, count(*) as n from " ~ ref('trips_quarantine')
        ~ " where " ~ m ~ " group by rejection_reason"
    )) %}

    {% set years = rows_as_dicts(run_query(
        "select year(started_date) as ride_year, count(*) as n from " ~ fct
        ~ " where " ~ m ~ " group by year(started_date)"
    )) %}

    {% set weather = rows_as_dicts(run_query(
        "select count(*) as days, round(sum(precipitation_mm), 1) as precipitation_mm, "
        ~ "round(sum(temperature_mean_c), 1) as temperature_sum, "
        ~ "sum(case when is_wet_day then 1 else 0 end) as wet_days "
        ~ "from " ~ ref('dim_weather_daily')
        ~ " where weather_date < add_months(cast('" ~ last_day ~ "' as date), 1)"
    ))[0] %}

    {% set medians = rows_as_dicts(run_query(
        "select " ~ percentile_value('duration_seconds', 0.5) ~ " as median_seconds, "
        ~ percentile_value('duration_seconds', 0.9) ~ " as p90_seconds "
        ~ "from " ~ fct ~ " where " ~ m
    ))[0] %}

    {% set lines = [] %}
    {% for key, value in totals.items() %}{% do lines.append(key ~ '|' ~ (value | int)) %}{% endfor %}
    {% for key, value in trips.items() %}{% do lines.append(key ~ '|' ~ (value | int)) %}{% endfor %}
    {% for row in reasons %}{% do lines.append('rejected_' ~ row['rejection_reason'] ~ '|' ~ (row['n'] | int)) %}{% endfor %}
    {% for row in years %}{% do lines.append('trips_in_' ~ (row['ride_year'] | int) ~ '|' ~ (row['n'] | int)) %}{% endfor %}
    {% do lines.append('weather_days|' ~ (weather['days'] | int)) %}
    {% do lines.append('weather_wet_days|' ~ (weather['wet_days'] | int)) %}
    {% do lines.append('weather_precipitation_mm|' ~ ('%.1f' | format(weather['precipitation_mm'] | float))) %}
    {% do lines.append('weather_temperature_sum|' ~ ('%.1f' | format(weather['temperature_sum'] | float))) %}
    {% do lines.append('approx_median_seconds|' ~ (medians['median_seconds'] | int)) %}
    {% do lines.append('approx_p90_seconds|' ~ (medians['p90_seconds'] | int)) %}

    {% do log("===== ENGINE FINGERPRINT (" ~ target.type ~ ", source months up to " ~ max_month ~ ") =====", info=true) %}
    {% for line in lines | sort %}
        {% do log("FP|" ~ line, info=true) %}
    {% endfor %}
{% endmacro %}
