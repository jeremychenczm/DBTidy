with shipments as (

    select * from {{ ref('int_shipments') }}

),

billable as (

    select *
    from shipments
    where final_status in {{ billable_statuses() }}

),

monthly as (

    select
        shipper_id,
        cast(date_trunc('month', created_on) as date) as billing_month,
        count(*) as shipments,
        sum(billed_weight_lb) as billed_weight_lb,
        round(sum(charge_amount), 2) as charges
    from billable
    group by shipper_id, cast(date_trunc('month', created_on) as date)

)

select * from monthly
