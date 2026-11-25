with parcels as (

    select * from {{ ref('stg_parcels') }}

),

weighed as (

    select
        parcel_id,
        shipment_id,
        weight_lb,
        round(length_in * width_in * height_in / {{ var('dim_divisor') }}, 2) as dim_weight_lb
    from parcels

),

billed as (

    select
        parcel_id,
        shipment_id,
        weight_lb,
        dim_weight_lb,
        ceil(greatest(weight_lb, dim_weight_lb)) as billed_weight_lb
    from weighed

)

select * from billed
