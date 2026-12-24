"""Create the two sample files. Everything in them is invented.

Run from backend/: python -m evals.make_fixtures
If the files change, update cases.json too. The unit tests compare them.
"""
import csv
import random
from itertools import product
from pathlib import Path

import pymupdf

FIXTURES_DIR = Path(__file__).parent / "fixtures"

QUARTERS = ["2024-Q1", "2024-Q2", "2024-Q3", "2024-Q4", "2025-Q1"]
REGIONS = ["North", "South", "East", "West", "Central"]
PRODUCTS = [
    "Alloy Pump", "Cargo Rack", "City Lock", "Disc Brake", "Gel Saddle",
    "Mud Guard", "Repair Stand", "Steel Bell", "Trail Helmet", "Winter Glove",
]

# One title and body per page. Each page holds one fact that no other page repeats.
PAGES = [
    ("Northwind Cycles Annual Report 2024", """
        Written by Mara Ellison-Voss.

        Northwind Cycles makes and sells bicycle parts. This report describes the company's
        work during the year, for its staff, suppliers and customers.

        Document reference: NWC-7731.
     """),
    ("Table of Contents", """
        Our History ........ 3
        The Factory ........ 4
        Our People ........ 5
        Product Testing ........ 6
        Energy and Waste ........ 7
        Looking Ahead ........ 8

        Printed copies of this report are limited to 1,450. A digital copy is free to download.
     """),
    ("Our History", """
        Northwind Cycles was founded in 1987 in a rented boat shed. The first product was a
        hand-made steel bell, sold at weekend markets.

        The company later moved into brakes, pumps and saddles. It has stayed independent, and
        the founding family still owns most of the shares.
     """),
    ("The Factory", """
        All assembly takes place in a single factory in the town of Harrowgate Bay. It has its
        own paint shop, so that parts do not need to be sent elsewhere for finishing.

        The building was extended during the year to make room for a larger packing area and a
        quieter staff canteen.
     """),
    ("Our People", """
        At the end of the year Northwind Cycles had 612 employees. Most work in assembly and
        packing, and the rest in design, sales and support.

        Every new starter spends the first week on the assembly line, whatever their role. Staff
        surveys show that this is one of the most popular parts of joining the company.
     """),
    ("Product Testing", """
        Every helmet design is tested before it goes on sale. In the main impact test, a helmet
        is dropped from a height of 2.75 metres onto a steel plate.

        Designs that crack are sent back to the design team. Brakes are tested separately, on a
        wet rolling road.
     """),
    ("Energy and Waste", """
        Solar panels on the factory roof supplied 38% of the electricity used during the year.
        The rest came from the national grid.

        Metal offcuts are collected and melted down by a local foundry. Cardboard packaging has
        replaced plastic for all small parts.
     """),
    ("Looking Ahead", """
        The main project for the coming year is an electric cargo bicycle, developed under the
        code name Kestrel. Early versions are already being ridden by delivery companies.

        The company also plans to repair more parts instead of replacing them, and to publish
        its repair guides for anyone to use.
     """),
]


def make_pdf(path: Path) -> None:
    pdf = pymupdf.open()
    for title, body in PAGES:
        page = pdf.new_page()
        page.insert_text((72, 90), title, fontsize=20)
        paragraphs = [" ".join(p.split()) for p in body.strip().split("\n\n")]
        if title == "Table of Contents":
            entries = body.strip().split("\n\n")[0].splitlines()
            paragraphs[0] = "\n".join(line.strip() for line in entries)
        page.insert_textbox(pymupdf.Rect(72, 120, 523, 700), "\n\n".join(paragraphs), fontsize=12)
    pdf.set_metadata({"title": PAGES[0][0], "author": "Mara Ellison-Voss"})
    # Without a new ID, the same content always gives the same file
    pdf.save(path, deflate=True, garbage=4, no_new_id=True)
    pdf.close()


def make_csv(path: Path) -> None:
    rng = random.Random(20241228)
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["region", "product", "quarter", "units", "revenue", "margin_pct"])
        # Each region, product and quarter appears together once: 5 x 10 x 5 = 250 rows
        for number, (quarter, region, item) in enumerate(product(QUARTERS, REGIONS, PRODUCTS), start=1):
            units = rng.randint(120, 4800)
            revenue = units * rng.randint(9, 60)
            if number > 100:
                # Decimals start late, which used to make Weave read the column as whole numbers
                revenue = f"{revenue}.{rng.randint(1, 99):02d}"
            writer.writerow([region, item, quarter, units, revenue, f"{rng.uniform(8, 46):.1f}"])


if __name__ == "__main__":
    FIXTURES_DIR.mkdir(exist_ok=True)
    make_pdf(FIXTURES_DIR / "northwind_report.pdf")
    make_csv(FIXTURES_DIR / "northwind_sales.csv")
