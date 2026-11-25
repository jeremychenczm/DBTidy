with facilities as (

    select * from {{ ref('stg_facilities') }}

),

drivers as (

    select * from {{ ref('stg_drivers') }}

),

headcount as (

    select
        facility_id,
        count(*) as driver_count,
        count(case when employment_type = 'contractor' then 1 end) as contractor_count
    from drivers
    group by facility_id

),

final as (

    select
        facilities.facility_id,
        facilities.facility_name,
        facilities.facility_type,
        facilities.state,
        facilities.zip_code,
        coalesce(headcount.driver_count, 0) as driver_count,
        coalesce(headcount.contractor_count, 0) as contractor_count
    from facilities
    left join headcount on facilities.facility_id = headcount.facility_id

)

select * from final
