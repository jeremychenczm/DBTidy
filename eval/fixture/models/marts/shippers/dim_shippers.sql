with shippers as (

    select * from {{ ref('stg_shippers') }}

),

shipments as (

    select * from {{ ref('int_shipments') }}

),

volume as (

    select
        shipper_id,
        count(*) as shipments,
        count(case when final_status = 'delivered' then 1 end) as delivered_shipments,
        avg(case when final_status = 'delivered' then case when is_on_time then 1.0 else 0.0 end end) as on_time_rate,
        count(case when final_status = 'lost' then 1 end) as lost_shipments
    from shipments
    group by shipper_id

),

final as (

    select
        shippers.shipper_id,
        shippers.shipper_name,
        shippers.account_tier,
        shippers.home_state,
        coalesce(volume.shipments, 0) as shipments,
        coalesce(volume.delivered_shipments, 0) as delivered_shipments,
        round(volume.on_time_rate, 4) as on_time_rate,
        coalesce(volume.lost_shipments, 0) as lost_shipments
    from shippers
    left join volume on shippers.shipper_id = volume.shipper_id

)

select * from final
