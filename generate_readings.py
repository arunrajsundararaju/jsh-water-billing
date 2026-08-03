import sys
import re
import pandas as pd
import openpyxl

USAGE = """
Generate Readings File from Vendor Bill
=======================================
Verifies the vendor bill's "Previous Reading" against last month's
internal readings file, then produces a new internal-format readings
file from the vendor's "Present reading" column.

Usage:
    python generate_readings.py <vendor_billing.xlsx> <previous_readings.xlsx> [output.xlsx]

If output.xlsx is omitted, it is auto-named from the vendor bill's title
(e.g. "Water meter Bills For July 2026" -> readings/JS-July-2026-Water-Meter-Readings.xlsx).

Example:
    python generate_readings.py misc/JS-17.xlsx readings/JS-June-2026-Water-Meter-Readings.xlsx
"""

# Vendor uses "A-Common"/"B-Common" for the common-area meters that the
# internal format calls "A-Common-1"/"B-Common-1".
NAME_MAP = {
    "A-Common": "A-Common-1",
    "B-Common": "B-Common-1",
}


def parse_month_year(vendor_path):
    """Extract (month_name, year) from the vendor bill subtitle."""
    raw = pd.read_excel(vendor_path, header=None, nrows=5)
    for i in range(len(raw)):
        cell = str(raw.iloc[i, 0])
        m = re.search(r"For\s+(\w+)\s+(\d{4})", cell, re.IGNORECASE)
        if m:
            return m.group(1), int(m.group(2))
    return None, None


def read_vendor_bill(path):
    """Read vendor billing xlsx. Returns DataFrame with Unit Name, Present reading, Previous Reading."""
    raw = pd.read_excel(path, header=None, nrows=10)
    header_row = None
    for i in range(len(raw)):
        if str(raw.iloc[i, 0]).strip() == "Flat No":
            header_row = i
            break
    if header_row is None:
        raise ValueError("Could not find 'Flat No' header row in vendor file")

    df = pd.read_excel(path, skiprows=header_row)
    df.columns = df.columns.str.strip()
    df = df[df["Flat No"].astype(str).str.strip() != "Total"].copy()
    df["Flat No"] = df["Flat No"].astype(str).str.strip()
    for c in ["Present reading", "Previous Reading"]:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["Unit Name"] = df["Flat No"].replace(NAME_MAP)
    return df


def read_internal_readings(path):
    """Read internal readings xlsx. Returns DataFrame with Unit Name, Current Reading."""
    df = pd.read_excel(path)
    df.columns = df.columns.str.strip()
    df = df[["Unit Name", "Current Reading"]].copy()
    df["Unit Name"] = df["Unit Name"].astype(str).str.strip()
    df["Current Reading"] = pd.to_numeric(df["Current Reading"], errors="coerce")
    return df


def write_internal_readings(output_path, readings_df, template_path):
    """Write internal-format readings xlsx by cloning the template file's
    styling and sort order, then overwriting only the reading values.

    Using the previous month's file as a template preserves all formatting
    (header fill, alternating row banding, freeze panes, column widths) and
    the unit sort order without having to re-create them by hand.
    """
    wb = openpyxl.load_workbook(template_path)
    ws = wb.active

    # Read the unit names already in the template (defines sort order)
    template_units = []
    for r in range(2, ws.max_row + 1):
        v = ws.cell(row=r, column=1).value
        if v is not None and str(v).strip():
            template_units.append((r, str(v).strip()))

    # Build {unit_name: new_reading} lookup from the vendor data
    new_readings = dict(
        zip(readings_df["Unit Name"], readings_df["Current Reading"])
    )

    # Overwrite column B for each template row, in the template's order
    written = 0
    missing_in_vendor = []
    for row, unit in template_units:
        if unit in new_readings:
            ws.cell(row=row, column=2).value = int(new_readings[unit])
            written += 1
        else:
            missing_in_vendor.append(unit)

    # Check for vendor units not present in the template
    template_unit_names = {u for _, u in template_units}
    extra_in_vendor = [
        u for u in new_readings if u not in template_unit_names
    ]

    if missing_in_vendor:
        print(f"  WARNING: {len(missing_in_vendor)} units in template but not in vendor:")
        for u in missing_in_vendor:
            print(f"    {u}")
    if extra_in_vendor:
        print(f"  WARNING: {len(extra_in_vendor)} units in vendor but not in template (not written):")
        for u in extra_in_vendor:
            print(f"    {u}")

    wb.save(output_path)
    return written


def main():
    if len(sys.argv) < 3:
        print(USAGE)
        sys.exit(1)

    vendor_path = sys.argv[1]
    prev_path = sys.argv[2]
    output_path = sys.argv[3] if len(sys.argv) > 3 else None

    print(f"Vendor bill      : {vendor_path}")
    print(f"Previous readings: {prev_path}")
    print()

    if output_path is None:
        month_name, year = parse_month_year(vendor_path)
        if month_name and year:
            output_path = f"readings/JS-{month_name}-{year}-Water-Meter-Readings.xlsx"
            print(f"Detected period  : {month_name} {year}")
        else:
            print("ERROR: Could not detect month/year from vendor bill title.")
            print("       Please provide output path as the third argument.")
            sys.exit(1)

    print(f"Output file      : {output_path}")
    print()

    vendor = read_vendor_bill(vendor_path)
    prev = read_internal_readings(prev_path)

    # ---------------------------------------------------------------
    # Step 1: Verify vendor "Previous Reading" == prev "Current Reading"
    # ---------------------------------------------------------------
    print("=" * 60)
    print("  STEP 1: Verify Previous Readings Match")
    print("=" * 60)

    merged = vendor.merge(
        prev, on="Unit Name", how="outer", suffixes=("_vendor", "_prev")
    )
    merged["Previous Reading"] = pd.to_numeric(merged["Previous Reading"], errors="coerce")
    merged["Current Reading"] = pd.to_numeric(merged["Current Reading"], errors="coerce")

    unpaired = merged[merged["Previous Reading"].isna() | merged["Current Reading"].isna()]
    paired = merged.dropna(subset=["Previous Reading", "Current Reading"])
    mismatches = paired[paired["Previous Reading"] != paired["Current Reading"]]

    print(f"  Vendor units : {len(vendor)}")
    print(f"  Prev units   : {len(prev)}")
    print(f"  Paired       : {len(paired)}")
    print(f"  Matched      : {len(paired) - len(mismatches)}")
    print(f"  Mismatches   : {len(mismatches)}")
    print(f"  Unpaired     : {len(unpaired)}")
    print()

    if len(unpaired):
        print("  UNPAIRED UNITS (in one file but not the other):")
        for _, r in unpaired.iterrows():
            print(f"    {r['Unit Name']:<15} vendor_prev={r['Previous Reading']}  prev_curr={r['Current Reading']}")
        print()

    if len(mismatches):
        print("  MISMATCHES (vendor Previous Reading != prev Current Reading):")
        for _, r in mismatches.iterrows():
            v = int(r["Previous Reading"])
            p = int(r["Current Reading"])
            print(f"    {r['Unit Name']:<15} vendor={v:>8}  prev={p:>8}  diff={v - p:>+6}")
        print()
        print("  VERIFICATION FAILED. Fix discrepancies before generating readings.")
        sys.exit(1)

    print("  >>> All previous readings match. Verification passed. <<<")
    print()

    # ---------------------------------------------------------------
    # Step 2: Generate new readings file from vendor "Present reading"
    # ---------------------------------------------------------------
    print("=" * 60)
    print("  STEP 2: Generate New Readings File")
    print("=" * 60)

    new_readings = vendor[["Unit Name", "Present reading"]].rename(
        columns={"Present reading": "Current Reading"}
    )

    written = write_internal_readings(output_path, new_readings, prev_path)

    print(f"  Units written : {written}")
    print(f"  Template      : {prev_path}")
    print(f"  Written to    : {output_path}")
    print()
    print("  >>> New readings file generated successfully. <<<")


if __name__ == "__main__":
    main()
