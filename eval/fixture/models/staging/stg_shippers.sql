with source as (

    select * from {{ ref('raw_shippers') }}

),

renamed as (

    select
        shipper_id,
        shipper_name,
        account_tier,
        home_state
    from source

)

select * from renamed
