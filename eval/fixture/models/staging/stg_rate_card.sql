with source as (

    select * from {{ ref('raw_rate_card') }}

),

renamed as (

    select
        service_level,
        base_rate,
        per_lb_rate
    from source

)

select * from renamed
