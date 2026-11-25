{% macro billable_statuses() -%}
    ('delivered', 'in_transit', 'returned_to_shipper')
{%- endmacro %}
