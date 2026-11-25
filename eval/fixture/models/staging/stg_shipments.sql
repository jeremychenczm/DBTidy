with source as (

    select * from {{ ref('raw_shipments') }}

),

renamed as (

    select
        shipment_id,
        shipper_id,
        service_level,
        origin_zip,
        origin_state,
        destination_zip,
        destination_state,
        cast(created_at as timestamp) as created_at,
        cast(created_at as date) as created_on,
        cast(promised_on as date) as promised_on,
        signature_required
    from source

)

select * from renamed
