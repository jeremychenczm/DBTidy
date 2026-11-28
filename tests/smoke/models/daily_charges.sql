with shipments as (

    select * from {{ ref('raw_shipments') }}

),

billable as (

    select *
    from shipments
    where status in ('delivered', 'returned')

),

final as (

    select shipped_on, sum(charge) as charges
    from billable
    group by shipped_on

)

select * from final
