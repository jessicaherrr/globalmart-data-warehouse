{#
    Deterministic surrogate key from one or more columns: md5 of the values joined with '|'.
    Nulls are replaced with a marker so (null, 'a') and ('', 'a') produce different keys.
    Because the key is computed from the natural key, facts can derive it without joining the
    dimension, which keeps fact models independent of dimension build order.
#}
{% macro surrogate_key(columns) -%}
    to_hex(md5(concat(
        {%- for column in columns %}
        coalesce(cast({{ column }} as string), '_null_'){% if not loop.last %}, '|',{% endif %}
        {%- endfor %}
    )))
{%- endmacro %}
