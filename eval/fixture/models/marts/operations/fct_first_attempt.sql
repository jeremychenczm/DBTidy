with parcels as (

    select * from {{ ref('int_parcel_status') }}

),

attempted as (

    select *
    from parcels
    where attempt_count > 0

),

by_station_day as (

    select
        first_attempt_facility_id as facility_id,
        first_attempt_on as attempt_on,
        count(*) as parcels_attempted,
        count(case when delivered_first_attempt then 1 end) as delivered_first_attempt,
        round(count(case when delivered_first_attempt then 1 end) / count(*), 4) as first_attempt_rate
    from attempted
    group by first_attempt_facility_id, first_attempt_on

)

select * from by_station_day
