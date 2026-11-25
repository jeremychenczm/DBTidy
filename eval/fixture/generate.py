"""Generate the parcel-network fixture's raw seed data, deterministically.

Usage: python eval/fixture/generate.py [output_dir]   (default: eval/fixture/seeds)

A regional US parcel carrier in eight western states. The data carries realistic
quirks on purpose: exact duplicate scans, repeat delivery attempts, returns after
three failed attempts, lost parcels, dimensional weight above actual weight,
multi-parcel shipments delivered on different days, and shipments still in
transit at the data cutoff.
"""

import csv
import random
import sys
from datetime import date, datetime, time, timedelta
from pathlib import Path

SEED = 11
START = date(2025, 1, 2)
END = date(2025, 12, 30)
CUTOFF = datetime(2025, 12, 31, 23, 59, 59)
HOLIDAYS = {  # US federal holidays: no pickups or deliveries
    date(2025, 1, 1), date(2025, 1, 20), date(2025, 2, 17), date(2025, 5, 26), date(2025, 6, 19),
    date(2025, 7, 4), date(2025, 9, 1), date(2025, 10, 13), date(2025, 11, 11), date(2025, 11, 27),
    date(2025, 12, 25), date(2026, 1, 1), date(2026, 1, 19),
}
ZIPS = {
    "OR": ["97201", "97301", "97401"], "WA": ["98101", "98402", "99201"], "CA": ["94103", "95814", "90012"],
    "NV": ["89101", "89501", "89701"], "ID": ["83702", "83402", "83301"], "AZ": ["85004", "85701", "86001"],
    "UT": ["84101", "84601", "84401"], "CO": ["80202", "80903", "80521"],
}
# Must match the accepted service_level values documented for stg_shipments.
SERVICES = [("ground", 70), ("two_day", 20), ("overnight", 10)]
ON_TIME = {"ground": 0.94, "two_day": 0.95, "overnight": 0.96}
# Linehaul hours after label creation: (to pickup, to hub arrival, to hub departure).
LEG_HOURS = {"overnight": ((1, 3), (2, 4), (1, 2)), "two_day": ((1, 4), (2, 6), (1, 3)), "ground": ((2, 8), (4, 12), (2, 6))}
RATES = [("overnight", 24.00, 1.80), ("two_day", 14.50, 0.95), ("ground", 8.75, 0.45)]
TIERS = [("standard", 70), ("preferred", 22), ("enterprise", 8)]


def pick(rng, weighted):
    return rng.choices([w[0] for w in weighted], weights=[w[1] for w in weighted])[0]


def business_day(day):
    return day.weekday() < 5 and day not in HOLIDAYS


def add_business_days(day, n):
    while n > 0:
        day += timedelta(days=1)
        if business_day(day):
            n -= 1
    return day


def at(day, rng, start_hour, end_hour):
    return datetime.combine(day, time()) + timedelta(seconds=rng.randrange(start_hour * 3600, end_hour * 3600))


def network(rng):
    facilities, hubs, stations = [], {}, {}
    for state, zips in ZIPS.items():
        hubs[state] = len(facilities) + 1
        facilities.append({"facility_id": hubs[state], "facility_name": f"{state} Regional Hub",
                           "facility_type": "hub", "state": state, "zip": zips[0]})
        for i, zip_code in enumerate(zips, start=1):
            stations[zip_code] = len(facilities) + 1
            facilities.append({"facility_id": stations[zip_code], "facility_name": f"{state} Station {i}",
                               "facility_type": "station", "state": state, "zip": zip_code})
    station_ids = list(stations.values())
    drivers = []
    for driver_id in range(1, 2 * len(station_ids) + 1):
        # The first drivers cover every station once; the rest are spread at random.
        station = station_ids[driver_id - 1] if driver_id <= len(station_ids) else rng.choice(station_ids)
        drivers.append({"driver_id": driver_id, "facility_id": station,
                        "hired_on": START - timedelta(days=rng.randrange(1500)),
                        "employment": "contractor" if rng.random() < 0.35 else "employee"})
    return facilities, hubs, stations, drivers


def parcel_scans(rng, shipment, origin_station, origin_hub, dest_station, drivers_at):
    scans = []

    def scan(when, code, facility=None, driver=None):
        scans.append({"scanned_at": when, "code": code, "facility_id": facility, "driver_id": driver})

    to_pickup, to_hub, to_departure = LEG_HOURS[shipment["service_level"]]
    t = shipment["created_at"]
    scan(t, "label_created", origin_station)
    t += timedelta(hours=rng.randint(*to_pickup))
    scan(t, "picked_up", origin_station, rng.choice(drivers_at[origin_station]))
    t += timedelta(hours=rng.randint(*to_hub))
    scan(t, "arrived_at_hub", origin_hub)
    t += timedelta(hours=rng.randint(*to_departure))
    scan(t, "departed_hub", origin_hub)

    promised = shipment["promised_on"]
    if rng.random() < 0.005:
        scan(at(promised + timedelta(days=10), rng, 9, 17), "declared_lost")
        return scans
    day = promised if rng.random() < ON_TIME[shipment["service_level"]] else add_business_days(promised, rng.randint(1, 3))
    if day <= t.date():
        day = add_business_days(t.date(), 1)
    success = 0.86 if shipment["signature_required"] == "true" else 0.94
    driver = rng.choice(drivers_at[dest_station])
    for _ in range(3):
        scan(at(day, rng, 7, 10), "out_for_delivery", dest_station, driver)
        if rng.random() < success:
            scan(at(day, rng, 10, 20), "delivered", dest_station, driver)
            return scans
        scan(at(day, rng, 11, 20), "delivery_exception", dest_station, driver)
        day = add_business_days(day, 1)
    scan(at(add_business_days(day, 4), rng, 9, 17), "returned_to_shipper", origin_hub)
    return scans


def generate(rng):
    facilities, hubs, stations, drivers = network(rng)
    drivers_at = {}
    for d in drivers:
        drivers_at.setdefault(d["facility_id"], []).append(d["driver_id"])

    states = list(ZIPS)
    shippers = [{"shipper_id": i, "shipper_name": f"Shipper {i:03d}", "account_tier": pick(rng, TIERS),
                 "home_state": rng.choice(states)} for i in range(1, 301)]
    span = (END - START).days
    shipments, parcels, scans = [], [], []
    parcel_id = scan_id = 1
    for shipment_id in range(1, 10001):
        shipper = rng.choice(shippers)
        day = START + timedelta(days=rng.randrange(span))
        while not business_day(day):
            day += timedelta(days=1)
        origin_state = shipper["home_state"]
        dest_state = origin_state if rng.random() < 0.45 else rng.choice(states)
        service = pick(rng, SERVICES)
        if service == "ground":
            days = 2 if dest_state == origin_state else 3 + (abs(ord(origin_state[0]) - ord(dest_state[0])) % 3)
        else:
            days = {"two_day": 2, "overnight": 1}[service]
        shipment = {
            "shipment_id": shipment_id, "shipper_id": shipper["shipper_id"], "service_level": service,
            "origin_zip": rng.choice(ZIPS[origin_state]), "origin_state": origin_state,
            "destination_zip": rng.choice(ZIPS[dest_state]), "destination_state": dest_state,
            "created_at": at(day, rng, 9, 14 if service == "overnight" else 18), "promised_on": add_business_days(day, days),
            "signature_required": "true" if rng.random() < 0.12 else "false",
        }
        shipments.append(shipment)
        for _ in range(rng.choices([1, 2, 3, 4], weights=[75, 17, 6, 2])[0]):
            bulky = rng.random() < 0.15
            parcels.append({
                "parcel_id": parcel_id, "shipment_id": shipment_id,
                "weight_lb": round(min(70.0, max(0.2, rng.lognormvariate(1.3, 0.8) / (3 if bulky else 1))), 1),
                "length_in": rng.randint(20, 36) if bulky else rng.randint(4, 16),
                "width_in": rng.randint(16, 30) if bulky else rng.randint(4, 12),
                "height_in": rng.randint(12, 24) if bulky else rng.randint(2, 8),
            })
            events = parcel_scans(rng, shipment, stations[shipment["origin_zip"]], hubs[origin_state],
                                  stations[shipment["destination_zip"]], drivers_at)
            for event in events:
                if event["scanned_at"] > CUTOFF:  # not yet scanned at the data cutoff
                    continue
                scans.append({"scan_id": scan_id, "parcel_id": parcel_id, **event})
                scan_id += 1
            parcel_id += 1

    duplicates = rng.sample(scans, k=len(scans) // 100)  # the scan feed repeats some events exactly
    scans = sorted(scans + duplicates, key=lambda s: s["scan_id"])

    return {
        "raw_shippers": shippers,
        "raw_facilities": facilities,
        "raw_drivers": drivers,
        "raw_rate_card": [{"service_level": s, "base_rate": b, "per_lb_rate": p} for s, b, p in RATES],
        "raw_shipments": shipments,
        "raw_parcels": parcels,
        "raw_scans": scans,
    }


def write(tables, out):
    out.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        with (out / f"{name}.csv").open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "seeds"
    tables = generate(random.Random(SEED))
    write(tables, out)
    print(", ".join(f"{name}={len(rows)}" for name, rows in tables.items()))


if __name__ == "__main__":
    main()
