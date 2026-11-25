with source as (

    select * from {{ ref('raw_drivers') }}

),

renamed as (

    select
        driver_id,
        facility_id,
        cast(hired_on as date) as hired_on,
        employment as employment_type
    from source

)

select * from renamed
