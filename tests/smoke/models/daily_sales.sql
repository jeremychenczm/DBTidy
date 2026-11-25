with bookings as (

    select * from {{ ref('raw_bookings') }}

),

valid as (

    select *
    from bookings
    where status in ('confirmed', 'attended')

),

final as (

    select booked_on, sum(amount) as revenue
    from valid
    group by booked_on

)

select * from final
