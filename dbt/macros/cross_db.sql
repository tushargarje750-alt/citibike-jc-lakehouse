{#
  v2: the same models run on Databricks (Spark SQL) and on Snowflake.

  Each macro below wraps one expression that is spelled differently on the two
  engines. dbt picks the right version for the current target with
  adapter.dispatch: snowflake__x on Snowflake, default__x everywhere else
  (Databricks falls through databricks__x and spark__x to default__x).

  The default__ versions are exactly the Spark SQL the models used before v2,
  so the Databricks build compiles to the same SQL as v1.
#}


{# 1 = Monday ... 7 = Sunday #}
{% macro day_of_week_iso(ts) -%}
    {{ return(adapter.dispatch('day_of_week_iso')(ts)) }}
{%- endmacro %}

{% macro default__day_of_week_iso(ts) -%}
    weekday({{ ts }}) + 1
{%- endmacro %}

{% macro snowflake__day_of_week_iso(ts) -%}
    dayofweekiso({{ ts }})
{%- endmacro %}


{# true for Saturday and Sunday #}
{% macro is_weekend(ts) -%}
    {{ return(adapter.dispatch('is_weekend')(ts)) }}
{%- endmacro %}

{% macro default__is_weekend(ts) -%}
    weekday({{ ts }}) >= 5
{%- endmacro %}

{% macro snowflake__is_weekend(ts) -%}
    dayofweekiso({{ ts }}) >= 6
{%- endmacro %}


{# full English day name: Monday, Tuesday, ... (Snowflake's DAYNAME only gives Mon, Tue, ...) #}
{% macro day_name(ts) -%}
    {{ return(adapter.dispatch('day_name')(ts)) }}
{%- endmacro %}

{% macro default__day_name(ts) -%}
    date_format({{ ts }}, 'EEEE')
{%- endmacro %}

{% macro snowflake__day_name(ts) -%}
    decode(dayofweekiso({{ ts }}), 1, 'Monday', 2, 'Tuesday', 3, 'Wednesday', 4, 'Thursday',
           5, 'Friday', 6, 'Saturday', 7, 'Sunday')
{%- endmacro %}


{#
  Whole seconds from start_ts to end_ts, fractions cut off toward zero (Spark's rule).
  Snowflake's TIMESTAMPDIFF(second, ...) counts second boundaries crossed instead, so
  08:00:00.900 -> 08:00:01.100 would be 1 there but 0 on Spark. Computing in
  microseconds and truncating gives Spark's answer on both engines.
#}
{% macro seconds_between(start_ts, end_ts) -%}
    {{ return(adapter.dispatch('seconds_between')(start_ts, end_ts)) }}
{%- endmacro %}

{% macro default__seconds_between(start_ts, end_ts) -%}
    timestampdiff(SECOND, {{ start_ts }}, {{ end_ts }})
{%- endmacro %}

{% macro snowflake__seconds_between(start_ts, end_ts) -%}
    cast(trunc(timestampdiff(microsecond, {{ start_ts }}, {{ end_ts }}) / 1000000) as bigint)
{%- endmacro %}


{#
  A percentile that is an actual value from the data.
  Spark: percentile_approx (a real value at an approximately right rank).
  Snowflake: percentile_disc, the exact value at that rank. Snowflake's own
  APPROX_PERCENTILE interpolates between values, so it is further from Spark's answer.
#}
{% macro percentile_value(expr, fraction) -%}
    {{ return(adapter.dispatch('percentile_value')(expr, fraction)) }}
{%- endmacro %}

{% macro default__percentile_value(expr, fraction) -%}
    percentile_approx({{ expr }}, {{ fraction }})
{%- endmacro %}

{% macro snowflake__percentile_value(expr, fraction) -%}
    percentile_disc({{ fraction }}) within group (order by {{ expr }})
{%- endmacro %}


{# true if any row in the group is true (Snowflake has no MAX for booleans) #}
{% macro bool_or_agg(expr) -%}
    {{ return(adapter.dispatch('bool_or_agg')(expr)) }}
{%- endmacro %}

{% macro default__bool_or_agg(expr) -%}
    max({{ expr }})
{%- endmacro %}

{% macro snowflake__bool_or_agg(expr) -%}
    boolor_agg({{ expr }})
{%- endmacro %}


{#
  run_query() results as a list of dicts with lower-case keys. Snowflake returns
  column names in upper case, Databricks in lower case; the summary macros use this
  so the same code reads both.
#}
{% macro rows_as_dicts(result) -%}
    {% set names = result.column_names | map('lower') | list %}
    {% set out = [] %}
    {% for row in result.rows %}
        {% set item = {} %}
        {% for name in names %}
            {% do item.update({name: row[loop.index0]}) %}
        {% endfor %}
        {% do out.append(item) %}
    {% endfor %}
    {{ return(out) }}
{%- endmacro %}
