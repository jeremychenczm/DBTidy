with source as (

    select * from {{ ref('raw_scans') }}

),

-- The scan feed repeats some events exactly; keep one copy of each.
deduplicated as (

    select distinct
        scan_id,
        parcel_id,
        cast(scanned_at as timestamp) as scanned_at,
        code as scan_code,
        facility_id,
        driver_id
    from source

)

select * from deduplicated
