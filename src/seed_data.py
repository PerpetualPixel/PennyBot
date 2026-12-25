"""Sample data for the Charlottesville test store.

Everything here is placeholder data for exercising the ladder logic: the SKUs,
UPCs, prices and aisle/bay locations are made up and do not describe real store inventory.

History entries are ``(weeks_ago, price_cents[, available_online])``.
"""

SAMPLE_ITEMS = [
    # --- lighting ---
    {
        "sku": "1004571", "aisle": "12", "bay": "007", "upc": "000000100457", "category": "lighting",
        "name": "Hampton Bay 52 in. LED Ceiling Fan",
        "regular_price_cents": 12900,
        "history": [(16, 12900), (15, 9706), (11, 6404), (7, 3203), (3, 1302), (0, 1)],
    },
    {
        "sku": "1002238", "aisle": "11", "bay": "014", "upc": "000000100223", "category": "lighting",
        "name": "Commercial Electric 4 in. LED Recessed Kit (4-Pack)",
        "regular_price_cents": 3497,
        "history": [(13, 3497), (12, 2606), (8, 1704), (4, 903), (0, 903, False)],
    },
    {
        "sku": "1006612", "aisle": "28", "bay": "003", "upc": "000000100661", "category": "lighting",
        "name": "Hampton Bay Solar Path Light (6-Pack)",
        "regular_price_cents": 2998,
        "history": [(5, 2998), (4, 2206), (1, 1504)],
    },
    {
        "sku": "1003390", "aisle": "10", "bay": "009", "upc": "000000100339", "category": "lighting",
        "name": "Feit Electric 60W LED Bulb (8-Pack)",
        "regular_price_cents": 1297,
        "history": [(3, 1297), (1, 906)],
    },
    # --- plumbing ---
    {
        "sku": "1007725", "aisle": "35", "bay": "011", "upc": "000000100772", "category": "plumbing",
        "name": "Glacier Bay Single-Handle Kitchen Faucet",
        "regular_price_cents": 8900,
        "history": [(17, 8900), (16, 6706), (12, 4404), (8, 2203), (4, 902), (1, 1)],
        "verified_scan": True,  # seeded with a crowdsourced $0.01 register scan
    },
    {
        "sku": "1005148", "aisle": "33", "bay": "006", "upc": "000000100514", "category": "plumbing",
        "name": "SharkBite 1/2 in. Push-to-Connect Coupling (10-Pack)",
        "regular_price_cents": 5480,
        "history": [(9, 5480), (8, 4106), (5, 2704), (2, 1403)],
    },
    {
        "sku": "1008834", "aisle": "36", "bay": "002", "upc": "000000100883", "category": "plumbing",
        "name": "Glacier Bay Toilet Repair Kit",
        "regular_price_cents": 2497,
        "history": [(15, 2497), (14, 1906), (10, 1204), (6, 603), (2, 302, False)],
    },
    {
        "sku": "1009051", "aisle": "34", "bay": "018", "upc": "000000100905", "category": "plumbing",
        "name": "Everbilt 1/3 HP Submersible Sump Pump",
        "regular_price_cents": 15900,
        "history": [(2, 15900), (0, 15900)],  # control: never on clearance
    },
    # --- tools ---
    {
        "sku": "1001987", "aisle": "02", "bay": "005", "upc": "000000100198", "category": "tools",
        "name": "Husky 270-Piece Mechanics Tool Set",
        "regular_price_cents": 19900,
        "history": [(10, 19900), (9, 14906), (5, 9904), (1, 4903)],
    },
    {
        "sku": "1003456", "aisle": "01", "bay": "012", "upc": "000000100345", "category": "tools",
        "name": "Ryobi ONE+ 18V Drill/Driver Kit",
        "regular_price_cents": 9900,
        "history": [(15, 9900), (14, 7406), (9, 4904), (5, 2403), (2, 1002), (0, 1)],
    },
]
