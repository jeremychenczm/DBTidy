with scans as (

    select * from {{ ref('stg_scans') }}

),

ranked as (

    select
        *,
        row_number() over (partition by parcel_id order by scanned_at desc, scan_id desc) as recency
    from scans

),

latest as (

    select
        parcel_id,
        scan_code as last_scan_code,
        scanned_at as last_scanned_at
    from ranked
    where recency = 1

),

attempts as (

    select
        parcel_id,
        count(case when scan_code = 'out_for_delivery' then 1 end) as attempt_count,
        min(case when scan_code = 'out_for_delivery' then cast(scanned_at as date) end) as first_attempt_on,
        arg_min(facility_id, scanned_at) filter (where scan_code = 'out_for_delivery') as first_attempt_facility_id,
        min(case when scan_code = 'delivered' then scanned_at end) as delivered_at
    from scans
    group by parcel_id

),

final as (

    select
        latest.parcel_id,
        latest.last_scan_code,
        latest.last_scanned_at,
        attempts.attempt_count,
        attempts.first_attempt_on,
        attempts.first_attempt_facility_id,
        attempts.delivered_at,
        coalesce(attempts.attempt_count = 1 and attempts.delivered_at is not null, false) as delivered_first_attempt
    from latest
    left join attempts on latest.parcel_id = attempts.parcel_id

)

select * from final
