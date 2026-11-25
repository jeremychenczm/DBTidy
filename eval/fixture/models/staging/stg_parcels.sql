with source as (

    select * from {{ ref('raw_parcels') }}

),

renamed as (

    select
        parcel_id,
        shipment_id,
        weight_lb,
        length_in,
        width_in,
        height_in
    from source

)

select * from renamed
