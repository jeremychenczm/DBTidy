with scans as (

    select * from {{ ref('stg_scans') }}

),

driver_scans as (

    select *
    from scans
    where driver_id is not null

),

daily as (

    select
        driver_id,
        cast(scanned_at as date) as work_on,
        count(case when scan_code = 'out_for_delivery' then 1 end) as stops,
        count(case when scan_code = 'delivered' then 1 end) as deliveries,
        count(case when scan_code = 'delivery_exception' then 1 end) as exceptions
    from driver_scans
    group by driver_id, cast(scanned_at as date)

)

select * from daily
