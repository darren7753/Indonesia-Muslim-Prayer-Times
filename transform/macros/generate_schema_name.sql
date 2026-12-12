{#
  Use the configured schema name as-is (bronze, silver, gold, ...) instead of
  dbt's default "<target_schema>_<custom>". There is only one environment, and
  the Supabase project's `public` schema belongs to another app, so every model
  must land in an explicitly named schema.
#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}
        {{ target.schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}
