with shipments as (

    select * from {{ ref('stg_shipments') }}

),

parcels as (

    select * from {{ ref('int_parcel_billing') }}

),

parcel_status as (

    select * from {{ ref('int_parcel_status') }}

),

rates as (

    select * from {{ ref('stg_rate_card') }}

),

parcel_rollup as (

    select
        parcels.shipment_id,
        count(*) as parcel_count,
        sum(parcels.billed_weight_lb) as billed_weight_lb,
        count(parcel_status.delivered_at) as delivered_parcels,
        max(parcel_status.delivered_at) as last_delivered_at,
        coalesce(bool_or(parcel_status.last_scan_code = 'declared_lost'), false) as any_lost,
        coalesce(bool_or(parcel_status.last_scan_code = 'returned_to_shipper'), false) as any_returned,
        coalesce(sum(parcel_status.attempt_count), 0) as delivery_attempts
    from parcels
    left join parcel_status on parcels.parcel_id = parcel_status.parcel_id
    group by parcels.shipment_id

),

classified as (

    select
        shipments.shipment_id,
        shipments.shipper_id,
        shipments.service_level,
        shipments.origin_state,
        shipments.destination_state,
        shipments.created_on,
        shipments.promised_on,
        shipments.signature_required,
        parcel_rollup.parcel_count,
        parcel_rollup.billed_weight_lb,
        parcel_rollup.delivery_attempts,
        case
            when parcel_rollup.any_lost then 'lost'
            when parcel_rollup.any_returned then 'returned_to_shipper'
            when parcel_rollup.delivered_parcels = parcel_rollup.parcel_count then 'delivered'
            else 'in_transit'
        end as final_status,
        case
            when parcel_rollup.delivered_parcels = parcel_rollup.parcel_count then parcel_rollup.last_delivered_at
        end as delivered_at,
        rates.base_rate + rates.per_lb_rate * parcel_rollup.billed_weight_lb as charge_amount
    from shipments
    left join parcel_rollup on shipments.shipment_id = parcel_rollup.shipment_id
    left join rates on shipments.service_level = rates.service_level

),

final as (

    select
        *,
        coalesce(
            cast(delivered_at as date) <= promised_on + {{ var('on_time_grace_days') }},
            false
        ) as is_on_time
    from classified

)

select * from final
