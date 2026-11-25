with source as (

    select * from {{ ref('raw_facilities') }}

),

renamed as (

    select
        facility_id,
        facility_name,
        facility_type,
        state,
        zip as zip_code
    from source

)

select * from renamed
