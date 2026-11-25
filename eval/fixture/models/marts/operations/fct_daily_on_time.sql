with shipments as (

    select * from {{ ref('int_shipments') }}

),

delivered as (

    select *
    from shipments
    where final_status in {{ delivered_statuses() }}

),

daily as (

    select
        promised_on,
        count(*) as delivered_shipments,
        count(case when is_on_time then 1 end) as on_time_shipments,
        round(count(case when is_on_time then 1 end) / count(*), 4) as on_time_rate
    from delivered
    group by promised_on

)

select * from daily
