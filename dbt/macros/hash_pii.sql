{#
    Salted SHA-256 of a PII value, as hex. Null in, null out.

    The salt stops anyone from reversing the hash with a list of known emails. It comes from the
    DBT_PII_HASH_SALT environment variable (see vars in dbt_project.yml), which has no default on
    purpose: forgetting it should fail the run, not silently produce unsalted hashes.
    Changing it changes every hash.
#}
{% macro hash_pii(column) -%}
    to_hex(sha256(concat('{{ var("pii_hash_salt") }}', {{ column }})))
{%- endmacro %}
