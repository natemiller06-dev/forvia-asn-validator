import re
import io
import csv
from collections import Counter
from datetime import datetime

import pandas as pd
import streamlit as st
from hu_rules import check_hu

# ============================================================
# APP CONFIG
# ============================================================

st.set_page_config(
    page_title="ASN Packaging Compliance Validator",
    page_icon="📦",
    layout="wide"
)

# ============================================================
# BASIC HELPERS
# ============================================================

def clean_text(value):
    if value is None:
        return ""
    return str(value).strip()


def safe_display_value(value, fallback="UNKNOWN"):
    """Return a UI-safe value so Streamlit never displays Python None."""
    value = clean_text(value)
    if value == "" or value.lower() == "none":
        return fallback
    return value


def normalize_vendor(value):
    value = clean_text(value)
    if value == "":
        return ""
    if value.isdigit():
        return str(int(value))
    return value.lstrip("0")


def normalize_pack(value):
    return clean_text(value).upper()


def normalize_label(value):
    """Normalize HU/master labels for matching RFF+AAT to GIN+ML.

    Suppliers may send the same HU with leading zeros in GIN, for example:
        RFF+AAT:1255783
        GIN+ML+001255783
    These should match for proposed ASN correction and GIN validation.
    """
    value = clean_text(value)
    if value == "":
        return ""
    if value.isdigit():
        return str(int(value))
    return value.lstrip("0")


def normalize_plant_from_loc(value):
    value = clean_text(value)
    match = re.match(r"(\d{4})", value)
    if match:
        return match.group(1)
    return value


def validate_murn_format(value):
    """Validate MURN / Manifest reference from RFF+MA.

    Current business rule:
    - MURN is read from RFF+MA
    - Missing MURN is allowed and reported as INFO only
    - If provided, expected format is exactly 10 numeric digits, for example 0255887357
    """
    value = clean_text(value)
    if value == "":
        return "INFO", "MURN / Manifest is missing. This is allowed, but no manifest number was available in RFF+MA."
    if re.fullmatch(r"\d{10}", value):
        return "PASS", "MURN / Manifest format is valid."
    return "FAIL", f"Invalid MURN / Manifest format. Expected RFF+MA with exactly 10 numeric digits, received: {value}"


def parse_number(value):
    value = clean_text(value)
    if value == "":
        return None
    value = value.replace(",", "")
    try:
        return float(value)
    except Exception:
        return None


def quantity_is_not_exceeded(asn_value, sap_value):
    asn_num = parse_number(asn_value)
    sap_num = parse_number(sap_value)
    if asn_num is None or sap_num is None:
        return True, "Quantity not compared because ASN or SAP quantity is blank/non-numeric."
    if asn_num <= sap_num:
        return True, f"ASN quantity {asn_num:g} is less than or equal to SAP max {sap_num:g}."
    return False, f"ASN quantity {asn_num:g} exceeds SAP max {sap_num:g}."


def package_exists(expected_package, actual_package_list):
    expected = normalize_pack(expected_package)
    return any(normalize_pack(actual) == expected for actual in actual_package_list)


def display_list(values):
    values = [clean_text(v) for v in values if clean_text(v)]
    return ", ".join(values) if values else "NONE"

# ============================================================
# SAP PACKAGING MASTER LOADER
# ============================================================

def load_sap_master(uploaded_file):
    """Load SAP ZPP_PACK_1409 as CSV or Excel.

    Uses fixed column positions from the user's SAP extract:
    0 Vendor
    1 Material to be packed
    3 Plant
    5 Pack Material Main
    7 Target quantity Main
    8 Unit of measure Main
    9 Handling unit gr. 1 main
    12 Pack Material 2nd
    14 Target quantity 2nd
    15 Unit of measure 2nd
    16 Handling unit gr. 1 second
    """
    name = uploaded_file.name.lower()

    if name.endswith(".csv"):
        uploaded_file.seek(0)
        df = pd.read_csv(uploaded_file, dtype=str, keep_default_na=False)
    elif name.endswith(".xlsx") or name.endswith(".xls"):
        uploaded_file.seek(0)
        df = pd.read_excel(uploaded_file, dtype=str, keep_default_na=False, engine="openpyxl")
    else:
        raise ValueError("SAP file must be .csv or .xlsx")

    if df.shape[1] < 17:
        raise ValueError("SAP packaging file does not have the expected ZPP_PACK_1409 column layout.")

    rows = []
    for _, r in df.iterrows():
        row = {
            "vendor": clean_text(r.iloc[0]),
            "material": clean_text(r.iloc[1]),
            "plant": clean_text(r.iloc[3]),
            "pack_main": clean_text(r.iloc[5]),
            "qty_main": clean_text(r.iloc[7]),
            "uom_main": clean_text(r.iloc[8]),
            "hu_main": clean_text(r.iloc[9]).upper(),
            "pack_2nd": clean_text(r.iloc[12]),
            "qty_2nd": clean_text(r.iloc[14]),
            "uom_2nd": clean_text(r.iloc[15]),
            "hu_2nd": clean_text(r.iloc[16]).upper(),
        }
        if row["material"]:
            rows.append(row)
    return rows


def find_sap_row(sap_rows, vendor, material, plant):
    vendor_norm = normalize_vendor(vendor)
    material = clean_text(material)
    plant = clean_text(plant)
    for row in sap_rows:
        if (
            normalize_vendor(row["vendor"]) == vendor_norm
            and clean_text(row["material"]) == material
            and clean_text(row["plant"]) == plant
        ):
            return row
    return None

# ============================================================
# ASN PARSER
# ============================================================

def split_segments(edi_text):
    """Split EDIFACT into segments.

    Supports:
    - Standard apostrophe-terminated EDIFACT
    - Pasted text containing literal <br> tags
    - Pasted text where each segment is on a separate line
    """
    edi_text = clean_text(edi_text)
    edi_text = edi_text.replace("’", "'")

    # Convert HTML line break tags that may appear when copy/pasting from email,
    # Teams, browsers, or web forms.
    edi_text = re.sub(r"<\s*br\s*/?\s*>", "\n", edi_text, flags=re.IGNORECASE)
    edi_text = re.sub(r"</?div[^>]*>", "\n", edi_text, flags=re.IGNORECASE)
    edi_text = re.sub(r"</?p[^>]*>", "\n", edi_text, flags=re.IGNORECASE)

    # Standard EDI case: segment terminator apostrophe is present.
    if "'" in edi_text:
        parts = edi_text.replace("\r", "").replace("\n", "").split("'")
        return [seg.strip() for seg in parts if seg.strip()]

    # Paste-friendly case: no apostrophes, but one segment per line.
    lines = []
    for line in edi_text.replace("\r", "\n").split("\n"):
        line = line.strip()
        if line:
            lines.append(line)
    return lines


def parse_pac(segment):
    parts = segment.split("+")
    count = clean_text(parts[1]) if len(parts) > 1 else ""
    qualifier = clean_text(parts[2]) if len(parts) > 2 else ""
    code = clean_text(parts[3]).split(":")[0] if len(parts) > 3 else ""
    return {
        "count": count,
        "qualifier": qualifier,
        "code": code,
        "qty_per_pack": "",
        "uom": "",
        "raw": segment,
    }


def parse_qty(segment):
    parts = segment.split("+")
    if len(parts) < 2:
        return None
    details = parts[1].split(":")
    if len(details) < 2:
        return None
    return {
        "qualifier": clean_text(details[0]),
        "qty": clean_text(details[1]),
        "uom": clean_text(details[2]) if len(details) > 2 else "",
        "raw": segment,
    }


def resolve_supplier(header):
    version = header.get("version", "")
    if version == "D96A":
        priority = [("supplier_ade", "RFF+ADE"), ("supplier_se", "NAD+SE"), ("supplier_cz", "NAD+CZ"), ("supplier_su", "NAD+SU")]
    else:
        priority = [("supplier_su", "NAD+SU"), ("supplier_ade", "RFF+ADE"), ("supplier_se", "NAD+SE"), ("supplier_cz", "NAD+CZ")]
    for key, source in priority:
        if header.get(key):
            header["supplier"] = header[key]
            header["supplier_source"] = source
            return header
    return header


def parse_asn_text(edi_text, file_name="ASN"):
    segments = split_segments(edi_text)
    header = {
        "file": file_name,
        "version": "UNKNOWN",
        "asn_number": "",
        "supplier": "",
        "supplier_source": "",
        "supplier_su": "",
        "supplier_se": "",
        "supplier_cz": "",
        "supplier_ade": "",
        "plant": "",
        "manifest": "",
    }
    cps_blocks = []
    current_block = None
    current_package = None
    current_master = None

    for seg in segments:
        if seg.startswith("UNH+"):
            if "DESADV:D:97A" in seg:
                header["version"] = "D97A"
            elif "DESADV:D:96A" in seg:
                header["version"] = "D96A"
        elif seg.startswith("BGM+351+"):
            parts = seg.split("+")
            if len(parts) > 2:
                header["asn_number"] = clean_text(parts[2])
        elif seg.startswith("NAD+SU+"):
            parts = seg.split("+")
            if len(parts) > 2:
                header["supplier_su"] = clean_text(parts[2]).split(":")[0]
        elif seg.startswith("NAD+SE+"):
            parts = seg.split("+")
            if len(parts) > 2:
                header["supplier_se"] = clean_text(parts[2]).split(":")[0]
        elif seg.startswith("NAD+CZ+"):
            parts = seg.split("+")
            if len(parts) > 2:
                header["supplier_cz"] = clean_text(parts[2]).split(":")[0]
        elif seg.startswith("RFF+ADE:"):
            header["supplier_ade"] = clean_text(seg.split(":", 1)[1])
        elif seg.startswith("LOC+11+"):
            parts = seg.split("+")
            if len(parts) > 2:
                header["plant"] = normalize_plant_from_loc(parts[2])
        elif seg.startswith("RFF+MA:"):
            header["manifest"] = clean_text(seg.split(":", 1)[1])
        elif seg.startswith("UNT+") or seg.startswith("UNZ+"):
            # Trailer segments are message/interchange trailers and should not be
            # included inside the previous CPS packaging loop.
            pass
        elif seg.startswith("CPS+"):
            parts = seg.split("+")
            level = clean_text(parts[3]) if len(parts) >= 4 else ""
            current_block = {
                "level": level,
                "packages": [],
                "masters": [],
                "gin_labels": [],
                "material": "",
                "po": "",
                "ship_qty": "",
                "ship_uom": "",
                "raw_segments": [seg],
            }
            cps_blocks.append(current_block)
            current_package = None
            current_master = None
        elif current_block is not None:
            current_block["raw_segments"].append(seg)
            if seg.startswith("PAC+"):
                package = parse_pac(seg)
                if package["qualifier"] == ":37":
                    package["package_level"] = "AUX"
                elif current_block["level"] == "3":
                    package["package_level"] = "UM"
                elif current_block["level"] == "1":
                    package["package_level"] = "UC_OR_UMS"
                else:
                    package["package_level"] = "UNKNOWN"
                current_block["packages"].append(package)
                current_package = package
            elif seg.startswith("QTY+"):
                qty = parse_qty(seg)
                if qty:
                    if qty["qualifier"] == "52" and current_package is not None:
                        current_package["qty_per_pack"] = qty["qty"]
                        current_package["uom"] = qty["uom"]
                    elif qty["qualifier"] in ["12", "1"]:
                        current_block["ship_qty"] = qty["qty"]
                        current_block["ship_uom"] = qty["uom"]
            elif seg.startswith("RFF+AAT:"):
                label = clean_text(seg.split(":", 1)[1])
                current_master = {"label": label, "boxes": []}
                current_block["masters"].append(current_master)
            elif seg.startswith("GIR+3+"):
                parts = seg.split("+")
                for p in parts[2:]:
                    box = clean_text(p).split(":")[0]
                    if box:
                        if current_master is None:
                            current_master = {"label": "UNKNOWN_MASTER", "boxes": []}
                            current_block["masters"].append(current_master)
                        current_master["boxes"].append(box)
            elif seg.startswith("GIN+ML+"):
                parts = seg.split("+")
                for p in parts[2:]:
                    label = clean_text(p).split(":")[0]
                    if label:
                        current_block["gin_labels"].append(label)
            elif seg.startswith("LIN+++"):
                match = re.search(r"LIN\+\+\+([^:]+):IN", seg)
                if match:
                    current_block["material"] = clean_text(match.group(1))
            elif seg.startswith("RFF+ON:"):
                current_block["po"] = clean_text(seg.split(":", 1)[1])

    header = resolve_supplier(header)
    return {"header": header, "segments": segments, "cps_blocks": cps_blocks}

# ============================================================
# ASN DATA HELPERS
# ============================================================

def get_material_blocks(asn_data):
    return [b for b in asn_data["cps_blocks"] if b.get("level") == "1" and b.get("material")]


def get_inner_packages_for_material(asn_data, material):
    packages = []
    for block in asn_data["cps_blocks"]:
        if block.get("level") == "1" and block.get("material") == material:
            for package in block["packages"]:
                if package.get("package_level") == "UC_OR_UMS":
                    packages.append(package)
    return packages


def get_all_inner_packages(asn_data):
    return [p for b in asn_data["cps_blocks"] if b.get("level") == "1" for p in b["packages"] if p.get("package_level") == "UC_OR_UMS"]


def get_all_outer_packages(asn_data):
    return [p for b in asn_data["cps_blocks"] if b.get("level") == "3" for p in b["packages"] if p.get("package_level") == "UM"]


def get_master_labels(asn_data):
    return [m["label"] for b in asn_data["cps_blocks"] for m in b["masters"]]


def get_box_labels(asn_data):
    return [box for b in asn_data["cps_blocks"] for m in b["masters"] for box in m["boxes"]]


def get_gin_labels(asn_data):
    return [label for b in asn_data["cps_blocks"] for label in b["gin_labels"]]


def get_cps_levels(asn_data):
    return [b["level"] for b in asn_data["cps_blocks"]]



def count_cps_levels(asn_data):
    """Return a count of CPS blocks by CPS level."""
    return Counter(get_cps_levels(asn_data))


def get_outer_gin_label_count(asn_data):
    """Count only GIN+ML labels inside CPS level 3 outer/master loops."""
    return sum(len(block.get("gin_labels", [])) for block in asn_data["cps_blocks"] if block.get("level") == "3")


def get_inner_master_label_count(asn_data):
    """Count RFF+AAT master/handling unit labels inside CPS level 1 loops."""
    return sum(len(block.get("masters", [])) for block in asn_data["cps_blocks"] if block.get("level") == "1")


def get_outer_package_count(asn_data):
    """Count PAC segments classified as UM inside CPS level 3 loops."""
    return len(get_all_outer_packages(asn_data))


def get_inner_package_count(asn_data):
    """Count PAC segments classified as UC_OR_UMS inside CPS level 1 loops."""
    return len(get_all_inner_packages(asn_data))



def get_expected_box_count_for_block(block):
    """Expected box count for a CPS+...++1 block from inner PAC segment counts.

    For an inner/material loop, the sum of PAC counts should match the number of
    GIR+3 box labels attached to RFF+AAT handling unit references.
    """
    total = 0
    for package in block.get("packages", []):
        if package.get("package_level") != "UC_OR_UMS":
            continue
        count_value = parse_number(package.get("count", ""))
        if count_value is not None:
            total += int(count_value)
    return total


def get_actual_box_count_for_block(block):
    """Actual box count for a CPS block from GIR+3 box labels."""
    return sum(len(master.get("boxes", [])) for master in block.get("masters", []))


def get_cps_block_material(block):
    return block.get("material", "") or "N/A"


def validate_gir_box_counts(asn_data):
    """Validate that inner PAC count equals GIR+3 box label count per CPS+...++1 block.

    Example failure:
        PAC+16 says there should be 16 box labels, but only 12 GIR+3 labels exist.
    """
    results = []
    for position, block in enumerate(asn_data.get("cps_blocks", []), start=1):
        if block.get("level") != "1":
            continue
        expected = get_expected_box_count_for_block(block)
        actual = get_actual_box_count_for_block(block)
        raw_cps = block.get("raw_segments", [""])[0] if block.get("raw_segments") else ""
        material = get_cps_block_material(block)
        if expected == 0 and actual == 0:
            status = "INFO"
            message = "No inner PAC count and no GIR+3 box labels found for this CPS+...++1 block."
        elif expected == actual:
            status = "PASS"
            message = f"PAC count {expected} matches GIR+3 box label count {actual}."
        elif actual < expected:
            status = "FAIL"
            message = f"Not enough GIR+3 box labels. PAC count requires {expected} box label(s), but ASN contains {actual}. Missing {expected - actual}."
        else:
            status = "FAIL"
            message = f"Too many GIR+3 box labels. PAC count requires {expected} box label(s), but ASN contains {actual}. Extra {actual - expected}."
        results.append({
            "status": status,
            "position": position,
            "raw_cps": raw_cps,
            "material": material,
            "expected": expected,
            "actual": actual,
            "message": message,
        })
    return results



def get_expected_outer_master_count_for_block(block):
    """Expected number of outer/master HUs from CPS+...++3 PAC counts."""
    total = 0
    for package in block.get("packages", []):
        if package.get("package_level") != "UM":
            continue
        count_value = parse_number(package.get("count", ""))
        if count_value is not None:
            total += int(count_value)
    return total


def get_actual_outer_master_count_for_block(block):
    """Actual number of outer/master HUs from GIN+ML labels in a CPS+...++3 block."""
    normalized = []
    for label in block.get("gin_labels", []):
        norm = normalize_label(label)
        if norm:
            normalized.append(norm)
    return len(normalized), normalized


def validate_outer_master_counts(asn_data):
    """Validate CPS+...++3 PAC count equals GIN+ML master label count.

    Example failure:
        PAC+4 means 4 outer/master HUs are expected, but only 3 GIN+ML labels exist.
    """
    results = []
    for position, block in enumerate(asn_data.get("cps_blocks", []), start=1):
        if block.get("level") != "3":
            continue
        expected = get_expected_outer_master_count_for_block(block)
        actual, labels = get_actual_outer_master_count_for_block(block)
        raw_cps = block.get("raw_segments", [""])[0] if block.get("raw_segments") else ""
        if expected == 0 and actual == 0:
            status = "INFO"
            message = "No outer PAC count and no GIN+ML master labels found for this CPS+...++3 block."
        elif expected == actual:
            status = "PASS"
            message = f"Outer PAC count {expected} matches GIN+ML master label count {actual}."
        elif actual < expected:
            status = "FAIL"
            message = f"Not enough GIN+ML master labels. Outer PAC count requires {expected} master label(s), but ASN contains {actual}. Missing {expected - actual}."
        else:
            status = "FAIL"
            message = f"Too many GIN+ML master labels. Outer PAC count requires {expected} master label(s), but ASN contains {actual}. Extra {actual - expected}."
        results.append({
            "status": status,
            "position": position,
            "raw_cps": raw_cps,
            "expected": expected,
            "actual": actual,
            "labels": labels,
            "message": message,
        })
    return results



def get_trailer_segments(asn_data):
    """Return UNT and UNZ segments from the ASN."""
    segments = asn_data.get("segments", [])
    unt_segments = [seg for seg in segments if seg.startswith("UNT+")]
    unz_segments = [seg for seg in segments if seg.startswith("UNZ+")]
    return unt_segments, unz_segments


def build_clean_trailer_segments(original_segments):
    """Build a clean trailer with exactly one UNT and one UNZ.

    If duplicate UNT/UNZ segments exist, keep the first UNT reference and first UNZ.
    The UNT count is recalculated later by update_unt_segment().
    """
    first_unt = next((seg for seg in original_segments if seg.startswith("UNT+")), "")
    first_unz = next((seg for seg in original_segments if seg.startswith("UNZ+")), "")

    trailer = []
    if first_unt:
        trailer.append(first_unt)
    if first_unz:
        trailer.append(first_unz)
    return trailer


def find_trailer_before_cps_issue(asn_data):
    """Detect if UNT/UNZ appears before any later CPS segment."""
    segments = asn_data.get("segments", [])
    first_trailer_index = next((i for i, seg in enumerate(segments) if seg.startswith("UNT+") or seg.startswith("UNZ+")), None)
    if first_trailer_index is None:
        return False
    return any(seg.startswith("CPS+") for seg in segments[first_trailer_index + 1:])

# ============================================================
# CPS ORDER ANALYSIS AND PROPOSED ASN
# ============================================================

def analyze_cps_order(cps_blocks):
    """Analyze CPS packaging level order.

    Accepted structures:
    1. Inner-first structure:
       CPS+...++1, CPS+...++1, then CPS+...++3 summary loops.

    2. Outer-first structure:
       CPS+...++3 summary loops, then CPS+...++1 inner/material loops.
       This allows supplier files where master packaging is declared first.

    Invalid structure:
       Alternating or mixed CPS order with more than one transition between
       levels 1 and 3, for example 1,3,1 or 3,1,3.
    """
    cps_sequence = []
    issues = []
    relevant_levels = []

    for index, block in enumerate(cps_blocks, start=1):
        level = block.get("level", "")
        material = block.get("material", "")
        raw_cps = block["raw_segments"][0] if block.get("raw_segments") else ""
        cps_sequence.append({"position": index, "level": level, "material": material, "raw": raw_cps})
        if level in ["1", "3"]:
            relevant_levels.append({"position": index, "level": level, "material": material, "raw": raw_cps})

    # A valid sequence has zero or one transition between CPS levels 1 and 3.
    # Examples:
    #   1,1,3,3 = valid
    #   3,3,1,1 = valid
    #   1,3,1   = invalid
    #   3,1,3   = invalid
    transitions = []
    for prev, curr in zip(relevant_levels, relevant_levels[1:]):
        if prev["level"] != curr["level"]:
            transitions.append({"from": prev, "to": curr})

    if len(transitions) > 1:
        for transition in transitions[1:]:
            issues.append({
                "position": transition["to"]["position"],
                "raw": transition["to"]["raw"],
                "material": transition["to"].get("material", ""),
                "first_outer_position": transitions[0]["to"]["position"],
                "first_outer_raw": transitions[0]["to"]["raw"],
                "message": "Invalid alternating CPS structure. CPS levels 1 and 3 transition more than once.",
            })

    return cps_sequence, issues


def chunk_list(values, size):
    for i in range(0, len(values), size):
        yield values[i:i + size]


def replace_cps_number(new_number, level):
    return f"CPS+{new_number}++{level}"


def make_pac_segment(count, qualifier, package_code):
    count = clean_text(count)
    qualifier = clean_text(qualifier)
    package_code = clean_text(package_code)
    if qualifier:
        return f"PAC+{count}+{qualifier}+{package_code}::92"
    return f"PAC+{count}++{package_code}::92"


def update_unt_segment(segments):
    unh_index = None
    unt_index = None
    unt_ref = ""
    for i, seg in enumerate(segments):
        if seg.startswith("UNH+") and unh_index is None:
            unh_index = i
        if seg.startswith("UNT+") and unt_index is None:
            unt_index = i
    if unt_index is not None:
        parts = segments[unt_index].split("+")
        if len(parts) > 2:
            unt_ref = parts[2]
    if not unt_ref:
        for seg in segments:
            if seg.startswith("UNH+"):
                parts = seg.split("+")
                if len(parts) > 1:
                    unt_ref = parts[1]
                break
    if unh_index is not None and unt_index is not None:
        count = unt_index - unh_index + 1
        segments[unt_index] = f"UNT+{count}+{unt_ref}"
    return segments



def get_expected_packaging_for_material(sap_rows, supplier, plant, material):
    """Return expected packaging from SAP for proposed ASN correction."""
    sap_row = find_sap_row(sap_rows, supplier, material, plant)
    if sap_row is None:
        return {"found": False, "hu_main": "", "hu_2nd": "", "expected_inner": "", "expected_outer": ""}
    hu_main = sap_row["hu_main"]
    hu_2nd = sap_row["hu_2nd"]
    if hu_main == "UMS":
        return {"found": True, "hu_main": hu_main, "hu_2nd": hu_2nd, "expected_inner": sap_row["pack_main"], "expected_outer": ""}
    if hu_main == "UM" and hu_2nd == "UC":
        return {"found": True, "hu_main": hu_main, "hu_2nd": hu_2nd, "expected_inner": sap_row["pack_2nd"], "expected_outer": sap_row["pack_main"]}
    if hu_main == "UC":
        return {"found": True, "hu_main": hu_main, "hu_2nd": hu_2nd, "expected_inner": "", "expected_outer": ""}
    return {"found": True, "hu_main": hu_main, "hu_2nd": hu_2nd, "expected_inner": "", "expected_outer": ""}


def replace_pac_package_code(segment, new_package_code):
    """Replace the packaging material code inside a PAC segment."""
    new_package_code = clean_text(new_package_code)
    if not segment.startswith("PAC+") or not new_package_code:
        return segment
    parts = segment.split("+")
    if len(parts) < 4:
        return segment
    old_detail = parts[3]
    if ":" in old_detail:
        suffix = old_detail[old_detail.find(":"):]
        parts[3] = new_package_code + suffix
    else:
        parts[3] = new_package_code
    return "+".join(parts)

def build_proposed_asn_text(asn_data, sap_rows):
    """Build a proposed corrected ASN.

    Corrections included:
    1. Moves all CPS+...++1 inner loops before CPS+...++3 outer loops.
    2. Corrects inner packaging material based on SAP:
       - UMS = Pack Material Main
       - UM + UC = Pack Material 2nd
    3. Corrects or creates outer packaging based on SAP:
       - UM + UC = Pack Material Main
       - If supplier omitted CPS+...++3 but SAP expects UM, create CPS+...++3 from RFF+AAT labels.
    4. Summarizes outer CPS+...++3 loops by corrected outer package code.
    5. Trims leading zeros from proposed GIN+ML labels.
    6. Removes duplicate UNT/UNZ trailers and recalculates UNT count.
    """
    original_segments = asn_data["segments"]
    cps_blocks = asn_data["cps_blocks"]
    header = asn_data["header"]
    supplier = header.get("supplier", "")
    plant = header.get("plant", "")
    if not original_segments or not cps_blocks:
        return ""

    first_cps_index = next((i for i, seg in enumerate(original_segments) if seg.startswith("CPS+")), None)
    if first_cps_index is None:
        return ""

    header_segments = original_segments[:first_cps_index]
    trailer_segments = build_clean_trailer_segments(original_segments)

    inner_blocks = [b for b in cps_blocks if b.get("level") == "1"]
    outer_blocks = [b for b in cps_blocks if b.get("level") == "3"]

    proposed_segments = []
    proposed_segments.extend(header_segments)
    new_cps_number = 1

    # Map master HU labels from inner loops back to material, and collect
    # expected outer packaging directly from SAP for each inner HU.
    master_label_to_material = {}
    expected_outer_by_label = {}
    expected_outer_qualifier_by_label = {}

    for block in inner_blocks:
        material = block.get("material", "")
        expected = get_expected_packaging_for_material(sap_rows, supplier, plant, material)
        expected_outer = expected.get("expected_outer", "")
        for master in block.get("masters", []):
            label = master.get("label", "")
            if label:
                norm_label = normalize_label(label)
                master_label_to_material[norm_label] = material
                if expected_outer:
                    expected_outer_by_label[norm_label] = expected_outer
                    # Use :41 as default UM qualifier when SAP expects an outer package
                    # and the supplier omitted CPS+3.
                    expected_outer_qualifier_by_label[norm_label] = ":41"

    # Add all inner CPS+...++1 blocks first and correct inner PAC package codes.
    for block in inner_blocks:
        material = block.get("material", "")
        expected = get_expected_packaging_for_material(sap_rows, supplier, plant, material)
        expected_inner = expected.get("expected_inner", "")
        raw_segments = [
            seg for seg in list(block.get("raw_segments", []))
            if not (seg.startswith("UNT+") or seg.startswith("UNZ+"))
        ]
        if not raw_segments:
            continue
        raw_segments[0] = replace_cps_number(new_cps_number, "1")

        corrected_segments = []
        for seg in raw_segments:
            if seg.startswith("PAC+") and expected_inner:
                pac = parse_pac(seg)
                if pac.get("qualifier") != ":37":
                    seg = replace_pac_package_code(seg, expected_inner)
            corrected_segments.append(seg)
        proposed_segments.extend(corrected_segments)
        new_cps_number += 1

    # Build outer groups from supplier CPS+3 loops when present.
    outer_groups = {}
    labels_seen_in_outer = set()
    for block in outer_blocks:
        original_outer_package = next((p for p in block.get("packages", []) if p.get("package_level") == "UM"), None)
        if original_outer_package is None:
            continue
        original_qualifier = clean_text(original_outer_package.get("qualifier", "")) or ":41"
        original_package_code = clean_text(original_outer_package.get("code", ""))
        for label in block.get("gin_labels", []):
            label = clean_text(label)
            if not label:
                continue
            norm_label = normalize_label(label)
            labels_seen_in_outer.add(norm_label)
            material = master_label_to_material.get(norm_label, "")
            expected = get_expected_packaging_for_material(sap_rows, supplier, plant, material)
            expected_outer = expected.get("expected_outer", "")
            corrected_outer_code = expected_outer if expected_outer else original_package_code
            key = (original_qualifier, corrected_outer_code)
            if key not in outer_groups:
                outer_groups[key] = {"qualifier": original_qualifier, "code": corrected_outer_code, "labels": []}
            outer_groups[key]["labels"].append(norm_label)

    # If SAP expects UM but supplier completely omitted CPS+3/GIN+ML, create
    # outer loops from inner RFF+AAT labels. If supplier already sent any
    # GIN+ML labels, do NOT invent additional outer labels from every RFF+AAT.
    # This prevents child/single-pack HU labels from being added incorrectly.
    has_supplier_outer_gin = len(labels_seen_in_outer) > 0
    if not has_supplier_outer_gin:
        for norm_label, expected_outer in expected_outer_by_label.items():
            qualifier = expected_outer_qualifier_by_label.get(norm_label, ":41")
            key = (qualifier, expected_outer)
            if key not in outer_groups:
                outer_groups[key] = {"qualifier": qualifier, "code": expected_outer, "labels": []}
            outer_groups[key]["labels"].append(norm_label)

    # Add corrected/summarized outer loops at the end.
    for _, group in outer_groups.items():
        labels = []
        seen = set()
        for label in group["labels"]:
            norm_label = normalize_label(label)
            if norm_label and norm_label not in seen:
                labels.append(norm_label)
                seen.add(norm_label)
        if not labels:
            continue
        proposed_segments.append(replace_cps_number(new_cps_number, "3"))
        proposed_segments.append(make_pac_segment(len(labels), group["qualifier"], group["code"]))
        proposed_segments.append("PCI+17")
        for label_chunk in chunk_list(labels, 5):
            proposed_segments.append("GIN+ML+" + "+".join(label_chunk))
        new_cps_number += 1

    proposed_segments.extend(trailer_segments)
    proposed_segments = update_unt_segment(proposed_segments)
    return "'".join(proposed_segments) + "'"

# ============================================================
# VALIDATION ENGINE
# ============================================================

def validate_asn(asn_data, sap_rows):
    header = asn_data["header"]
    cps_blocks = asn_data["cps_blocks"]
    supplier = header["supplier"]
    supplier_norm = normalize_vendor(supplier)
    plant = header["plant"]

    errors = []
    warnings = []
    report = []

    material_blocks = get_material_blocks(asn_data)
    cps_levels = get_cps_levels(asn_data)
    cps_level_counts = count_cps_levels(asn_data)
    inner_packages_all = get_all_inner_packages(asn_data)
    outer_packages_all = get_all_outer_packages(asn_data)
    outer_codes_all = [p["code"] for p in outer_packages_all if p["code"]]
    master_labels = get_master_labels(asn_data)
    box_labels = get_box_labels(asn_data)
    gin_labels = get_gin_labels(asn_data)
    unt_segments, unz_segments = get_trailer_segments(asn_data)
    trailer_before_cps_issue = find_trailer_before_cps_issue(asn_data)
    cps_sequence, cps_order_issues = analyze_cps_order(cps_blocks)
    gir_box_count_results = validate_gir_box_counts(asn_data)
    outer_master_count_results = validate_outer_master_counts(asn_data)
    proposed_asn = ""

    if not supplier:
        errors.append("Missing supplier/vendor. Expected NAD+SU, RFF+ADE, NAD+SE, or NAD+CZ depending on DESADV version.")
    if supplier:
        if not supplier.isdigit():
            errors.append(f"Supplier code must be numeric. Received: {supplier}")
        if len(supplier) > 10:
            errors.append(f"Supplier code exceeds 10 characters. Received: {supplier}")
    if not plant:
        errors.append("Missing plant. Expected LOC+11.")
    if plant and not re.fullmatch(r"\d{4}", plant):
        errors.append(f"Plant code must be 4 digits. Received: {plant}")

    murn_status, murn_msg = validate_murn_format(header.get("manifest", ""))
    if murn_status == "FAIL":
        errors.append(murn_msg)
    elif murn_status == "INFO":
        warnings.append(murn_msg)

    if not material_blocks:
        errors.append("No material lines found. Expected LIN+++...:IN inside CPS+...++1.")
    if "1" not in cps_levels:
        errors.append("Missing CPS+...++1. CPS+1 is mandatory for all materials.")
    if len(unt_segments) > 1:
        errors.append(f"Duplicate UNT trailer segments found. Expected exactly one UNT segment, ASN contains {len(unt_segments)}.")
    if len(unz_segments) > 1:
        errors.append(f"Duplicate UNZ trailer segments found. Expected exactly one UNZ segment, ASN contains {len(unz_segments)}.")
    if trailer_before_cps_issue:
        errors.append("Invalid trailer placement. UNT/UNZ trailer segments appear before a later CPS loop. UNT and UNZ must be the final message/interchange trailer segments.")
    if cps_order_issues:
        errors.append("Invalid CPS order. Supplier alternated between CPS+...++1 inner loops and CPS+...++3 outer loops more than once.")

    # Handling unit validation:
    # If the supplier does not send any RFF+AAT master/handling unit labels,
    # the app cannot safely build a proposed corrected ASN because outer GIN
    # labels cannot be tied back to inner material/package loops.
    missing_handling_units = len(master_labels) == 0
    if missing_handling_units:
        errors.append(
            "Missing handling unit numbers. ASN does not contain any RFF+AAT master/handling unit labels, so a proposed corrected ASN cannot be generated."
        )

    for gir_result in gir_box_count_results:
        if gir_result["status"] == "FAIL":
            errors.append(
                f"GIR box count mismatch in {gir_result['raw_cps']} for material {gir_result['material']}. {gir_result['message']}"
            )

    for outer_result in outer_master_count_results:
        if outer_result["status"] == "FAIL":
            errors.append(
                f"Outer master count mismatch in {outer_result['raw_cps']}. {outer_result['message']}"
            )

    duplicate_master_labels = [k for k, v in Counter(master_labels).items() if v > 1]
    duplicate_box_labels = [k for k, v in Counter(box_labels).items() if v > 1]
    duplicate_gin_labels = [k for k, v in Counter(gin_labels).items() if v > 1]
    if duplicate_master_labels:
        errors.append("Duplicate RFF+AAT master labels found: " + ", ".join(duplicate_master_labels))
    if duplicate_box_labels:
        errors.append("Duplicate GIR box labels found: " + ", ".join(duplicate_box_labels))
    if duplicate_gin_labels:
        errors.append("Duplicate GIN labels found: " + ", ".join(duplicate_gin_labels))
    for gin_label in gin_labels:
        if normalize_label(gin_label) not in {normalize_label(x) for x in master_labels}:
            errors.append(f"GIN label {gin_label} does not exist as an RFF+AAT master label.")

    report.append("FORVIA ASN PACKAGING COMPLIANCE VALIDATION")
    report.append("=" * 110)
    report.append("")
    report.append("ASN HEADER")
    report.append("-" * 110)
    report.append(f"ASN Number        : {header['asn_number'] or 'UNKNOWN'}")
    report.append(f"DESADV Version    : {header['version'] or 'UNKNOWN'}")
    report.append(f"Supplier/Vendor   : {supplier or 'UNKNOWN'}")
    report.append(f"Supplier Source   : {header['supplier_source'] or 'UNKNOWN'}")
    report.append(f"Supplier Normal   : {supplier_norm or 'UNKNOWN'}")
    report.append(f"Plant LOC+11      : {plant or 'UNKNOWN'}")
    report.append(f"Manifest RFF+MA   : {header['manifest'] or 'N/A'}")
    murn_status_report, murn_msg_report = validate_murn_format(header.get("manifest", ""))
    report.append(f"MURN Format       : {murn_status_report} - {murn_msg_report}")
    report.append("")
    report.append("D96A / D97A SUPPLIER SOURCE DETAILS")
    report.append("-" * 110)
    report.append(f"NAD+SU            : {header.get('supplier_su') or 'N/A'}")
    report.append(f"NAD+SE            : {header.get('supplier_se') or 'N/A'}")
    report.append(f"NAD+CZ            : {header.get('supplier_cz') or 'N/A'}")
    report.append(f"RFF+ADE           : {header.get('supplier_ade') or 'N/A'}")
    report.append("")
    report.append("ASN SUMMARY")
    report.append("-" * 110)
    report.append(f"CPS Blocks        : {len(cps_blocks)}")
    report.append(f"  CPS Level 1     : {cps_level_counts.get('1', 0)} inner/material loop(s)")
    report.append(f"  CPS Level 3     : {cps_level_counts.get('3', 0)} outer/master loop(s)")
    other_cps_levels = sorted([level for level in cps_level_counts.keys() if level not in ['1', '3']])
    if other_cps_levels:
        for level in other_cps_levels:
            report.append(f"  CPS Level {level:<5}: {cps_level_counts.get(level, 0)} loop(s)")
    report.append(f"Material Lines    : {len(material_blocks)}")
    report.append(f"Inner PAC Packages: {len(inner_packages_all)}")
    report.append(f"Outer PAC Packages: {len(outer_packages_all)}")
    report.append(f"RFF+AAT Labels    : {len(master_labels)} total")
    report.append(f"  Inner RFF+AAT   : {get_inner_master_label_count(asn_data)} label(s) inside CPS+...++1")
    report.append(f"Box Labels GIR    : {len(box_labels)}")
    failed_gir_blocks = sum(1 for r in gir_box_count_results if r["status"] == "FAIL")
    report.append(f"GIR Count Checks  : {len(gir_box_count_results)} CPS+...++1 block(s), {failed_gir_blocks} failure(s)")
    report.append(f"GIN+ML Labels     : {len(gin_labels)} total")
    report.append(f"  Outer GIN+ML    : {get_outer_gin_label_count(asn_data)} label(s) inside CPS+...++3")
    failed_outer_blocks = sum(1 for r in outer_master_count_results if r["status"] == "FAIL")
    report.append(f"Outer Master Checks: {len(outer_master_count_results)} CPS+...++3 block(s), {failed_outer_blocks} failure(s)")
    report.append(f"UNT Segments      : {len(unt_segments)}")
    report.append(f"UNZ Segments      : {len(unz_segments)}")
    report.append("")

    if len(unt_segments) > 1 or len(unz_segments) > 1 or trailer_before_cps_issue:
        report.append("TRAILER VALIDATION")
        report.append("=" * 110)
        report.append("TRAILER RESULT    : FAIL")
        report.append("The ASN contains duplicate or misplaced trailer segments. A valid interchange/message should have one UNT message trailer and one UNZ interchange trailer at the very end.")
        report.append("The proposed corrected ASN will remove duplicate/misplaced UNT/UNZ trailer segments and recalculate the UNT segment count.")
        report.append("")

    report.append("CPS ORDER ANALYSIS")
    report.append("=" * 110)
    report.append("Accepted CPS packaging structures:")
    report.append("  Option A. Inner-first: all CPS+...++1 inner packaging/product loops first, then CPS+...++3 outer packaging summary loops.")
    report.append("  Option B. Outer-first: CPS+...++3 outer packaging summary loops first, then CPS+...++1 inner packaging/product loops.")
    report.append("  Rule: Do not alternate back and forth between Inner and Outer levels, such as Inner / Outer / Inner or Outer / Inner / Outer.")
    report.append("")
    report.append("Actual CPS sequence found in ASN:")
    report.append("-" * 110)
    for item in cps_sequence:
        level_desc = "Inner Packaging" if item["level"] == "1" else "Outer Packaging" if item["level"] == "3" else "Unknown"
        material_desc = item["material"] if item["material"] else "N/A"
        report.append(f"Position {item['position']:>3} | CPS Level {item['level']} | {level_desc:<17} | Material: {material_desc:<20} | Segment: {item['raw']}")
    report.append("")
    if cps_order_issues:
        report.append("CPS ORDER RESULT : FAIL")
        report.append("-" * 110)
        report.append("The supplier sent an alternating/mixed CPS structure with more than one transition between CPS+...++1 and CPS+...++3.")
        report.append("Allowed structures are Inner-first then Outer summary, or Outer summary first then Inner loops. Alternating back and forth is not allowed.")
        for issue in cps_order_issues:
            report.append("")
            report.append(f"  First outer packaging appeared at position {issue['first_outer_position']}: {issue['first_outer_raw']}")
            report.append(f"  But another inner packaging loop appeared later at position {issue['position']}: {issue['raw']}")
            report.append(f"  Material on later inner loop: {issue['material'] or 'N/A'}")
        report.append("")
        report.append("Supplier correction needed: Group CPS levels so there is only one transition between CPS+...++1 and CPS+...++3. Either use Inner-first then Outer summary, or Outer summary first then Inner loops.")
    else:
        report.append("CPS ORDER RESULT : PASS")
        report.append("CPS levels are grouped without alternating between CPS+...++1 and CPS+...++3.")
    report.append("")

    report.append("ASN PACKAGING EXTRACT")
    report.append("=" * 110)
    report.append("INNER PACKAGING, CPS+...++1")
    report.append("-" * 110)
    if inner_packages_all:
        for package in inner_packages_all:
            report.append(f"Package={package['code']} | QtyPerPack={package['qty_per_pack']} | UOM={package['uom']} | Count={package['count']} | Raw={package['raw']}")
    else:
        report.append("No inner packages found.")
    report.append("")
    report.append("OUTER PACKAGING, CPS+...++3")
    report.append("-" * 110)
    if outer_packages_all:
        for package in outer_packages_all:
            report.append(f"Package={package['code']} | Count={package['count']} | Raw={package['raw']}")
    else:
        report.append("No outer packages found.")
    report.append("")

    material_pass = 0
    material_fail = 0
    material_ignored = 0
    asn_requires_cps3 = False
    report.append("SAP PACKAGING VALIDATION BY MATERIAL")
    report.append("=" * 110)
    for block in material_blocks:
        material = block["material"]
        po = block.get("po", "")
        shipped_qty = block.get("ship_qty", "")
        shipped_uom = block.get("ship_uom", "")
        material_errors = []
        material_infos = []
        sap_row = find_sap_row(sap_rows, supplier, material, plant)
        report.append("-" * 110)
        report.append(f"PART NUMBER       : {material}")
        report.append(f"PO NUMBER         : {po or 'UNKNOWN'}")
        report.append(f"ASN SHIP QTY      : {shipped_qty or 'UNKNOWN'} {shipped_uom}")
        report.append("")
        if sap_row is None:
            material_fail += 1
            msg = f"Material {material} not found in SAP file for vendor {supplier} and plant {plant}."
            errors.append(msg)
            report.append("RESULT            : FAIL")
            report.append(f"ERROR             : {msg}")
            report.append("")
            continue
        structure_errors = check_hu(material, sap_row["hu_main"], sap_row["hu_2nd"],
            block.get("masters", []), get_expected_box_count_for_block(block),
            block["raw_segments"][0] if block.get("raw_segments") else "CPS")
        material_errors.extend(structure_errors)
        hu_main = sap_row["hu_main"]
        hu_2nd = sap_row["hu_2nd"]
        pack_main = sap_row["pack_main"]
        pack_2nd = sap_row["pack_2nd"]
        qty_main = sap_row["qty_main"]
        qty_2nd = sap_row["qty_2nd"]
        inner_packages = get_inner_packages_for_material(asn_data, material)
        inner_codes = [p["code"] for p in inner_packages if p["code"]]
        outer_codes = outer_codes_all
        report.append("SAP EXPECTED")
        report.append(f"  SAP Vendor       : {sap_row['vendor']}")
        report.append(f"  SAP Material     : {sap_row['material']}")
        report.append(f"  SAP Plant        : {sap_row['plant']}")
        report.append(f"  HU Main          : {hu_main}")
        report.append(f"  Pack Main        : {pack_main}")
        report.append(f"  Target Qty Main  : {qty_main} {sap_row['uom_main']}")
        report.append(f"  HU 2nd           : {hu_2nd}")
        report.append(f"  Pack 2nd         : {pack_2nd}")
        report.append(f"  Target Qty 2nd   : {qty_2nd} {sap_row['uom_2nd']}")
        report.append("")
        report.append("ASN RECEIVED")
        report.append(f"  Inner Packages   : {display_list(inner_codes)}")
        report.append(f"  Outer Packages   : {display_list(outer_codes)}")
        report.append("")
        if hu_main == "UC":
            material_ignored += 1
            report.append("RULE APPLIED")
            report.append("  Structure        : UC-only")
            report.append("  Action           : IGNORED")
            report.append("  Reason           : UC-only rows in SAP file are not correct for this validation.")
            report.append("")
            report.append("RESULT            : IGNORED")
            report.append("")
            continue
        elif hu_main == "UMS":
            report.append("RULE APPLIED")
            report.append("  Structure        : UMS")
            report.append("  Expected Package : Pack Material Main")
            report.append("  CPS+3 Required   : No")
            if not package_exists(pack_main, inner_codes):
                material_errors.append(f"UMS package mismatch. Expected {pack_main}, ASN sent {display_list(inner_codes)}.")
            for package in inner_packages:
                if normalize_pack(package["code"]) == normalize_pack(pack_main):
                    qty_ok, qty_msg = quantity_is_not_exceeded(package["qty_per_pack"], qty_main)
                    material_infos.append(qty_msg) if qty_ok else material_errors.append(qty_msg)
        elif hu_main == "UM" and hu_2nd == "UC":
            asn_requires_cps3 = True
            report.append("RULE APPLIED")
            report.append("  Structure        : UM + UC")
            report.append("  Expected UM      : Pack Material Main")
            report.append("  Expected UC      : Pack Material 2nd")
            report.append("  CPS+3 Required   : Yes")
            if "3" not in cps_levels:
                material_errors.append("Missing CPS+...++3. SAP expects UM packaging, therefore outer packaging is required.")
            if not package_exists(pack_main, outer_codes):
                material_errors.append(f"UM package mismatch. Expected {pack_main}, ASN sent {display_list(outer_codes)}.")
            if not package_exists(pack_2nd, inner_codes):
                material_errors.append(f"UC package mismatch. Expected {pack_2nd}, ASN sent {display_list(inner_codes)}.")
            for package in inner_packages:
                if normalize_pack(package["code"]) == normalize_pack(pack_2nd):
                    qty_ok, qty_msg = quantity_is_not_exceeded(package["qty_per_pack"], qty_2nd)
                    material_infos.append(qty_msg) if qty_ok else material_errors.append(qty_msg)
        else:
            material_errors.append(f"Unsupported SAP structure. HU Main={hu_main}, HU 2nd={hu_2nd}.")
        if not inner_packages:
            material_errors.append(f"No inner PAC package found for material {material}.")
        if material_errors:
            material_fail += 1
            report.append("RESULT            : FAIL")
            for err in material_errors:
                report.append(f"ERROR             : {err}")
                errors.append(f"{material}: {err}")
            for inf in material_infos:
                report.append(f"INFO              : {inf}")
        else:
            material_pass += 1
            report.append("RESULT            : PASS")
            for inf in material_infos:
                report.append(f"INFO              : {inf}")
        report.append("")
    if asn_requires_cps3 and "3" not in cps_levels:
        errors.append("At least one SAP material expects UM packaging, but ASN has no CPS+...++3.")

    report.append("")
    report.append("OUTER MASTER COUNT VALIDATION")
    report.append("=" * 110)
    report.append("Rule: For each CPS+...++3 outer/master loop, the sum of outer PAC counts should match the number of GIN+ML master labels in that loop.")
    if outer_master_count_results:
        for result in outer_master_count_results:
            report.append("-" * 110)
            report.append(f"CPS Segment       : {result['raw_cps']}")
            report.append(f"Expected Masters  : {result['expected']} from outer PAC count(s)")
            report.append(f"Actual GIN Masters: {result['actual']} from GIN+ML labels")
            report.append(f"GIN Labels        : {display_list(result['labels'])}")
            report.append(f"Result            : {result['status']}")
            report.append(f"Detail            : {result['message']}")
    else:
        report.append("No CPS+...++3 outer/master loops found to validate outer master counts.")

    report.append("")
    report.append("GIR BOX COUNT VALIDATION")
    report.append("=" * 110)
    report.append("Rule: For each CPS+...++1 inner/material loop, the sum of inner PAC counts should match the number of GIR+3 box labels in that loop.")
    if gir_box_count_results:
        for result in gir_box_count_results:
            report.append("-" * 110)
            report.append(f"CPS Segment       : {result['raw_cps']}")
            report.append(f"Material          : {result['material']}")
            report.append(f"Expected Boxes    : {result['expected']} from PAC count(s)")
            report.append(f"Actual GIR Boxes  : {result['actual']} from GIR+3 labels")
            report.append(f"Result            : {result['status']}")
            report.append(f"Detail            : {result['message']}")
    else:
        report.append("No CPS+...++1 inner/material loops found to validate GIR box counts.")

    report.append("")
    report.append("PACKAGING LABEL HIERARCHY")
    report.append("=" * 110)
    hierarchy_found = False
    for block in cps_blocks:
        if block["masters"]:
            hierarchy_found = True
            report.append("")
            report.append(f"CPS Level         : {block['level']}")
            report.append(f"Material          : {block['material'] or 'N/A'}")
            for master in block["masters"]:
                report.append(f"  Pallet/Master   : {master['label']}")
                if master["boxes"]:
                    for box in master["boxes"]:
                        report.append(f"    Box Label     : {box}")
                else:
                    report.append("    Box Label     : NONE")
    if not hierarchy_found:
        report.append("No RFF+AAT / GIR label hierarchy found.")
        report.append("")
        report.append("HANDLING UNIT RESULT : FAIL")
        report.append("-" * 110)
        report.append("The supplier did not send any RFF+AAT master/handling unit numbers.")
        report.append("A proposed corrected ASN will not be generated because the tool cannot safely link outer packaging GIN labels to inner material loops without handling unit numbers.")
    report.append("")
    report.append("GIN VALIDATION")
    report.append("=" * 110)
    if gin_labels:
        for label in gin_labels:
            if normalize_label(label) in {normalize_label(x) for x in master_labels}:
                report.append(f"PASS              : GIN {label} exists as RFF+AAT.")
            else:
                report.append(f"FAIL              : GIN {label} does not exist as RFF+AAT.")
    else:
        report.append("No GIN labels found.")
    report.append("")

    report.append("FINAL VALIDATION SUMMARY")
    report.append("=" * 110)
    report.append(f"Material PASS     : {material_pass}")
    report.append(f"Material FAIL     : {material_fail}")
    report.append(f"Material IGNORED  : {material_ignored}")
    report.append(f"Warnings          : {len(warnings)}")
    report.append(f"Errors            : {len(errors)}")
    report.append("")
    report.append("OVERALL RESULT    : FAIL" if errors else "OVERALL RESULT    : PASS")
    report.append("")
    if errors:
        report.append("ERROR DETAILS")
        report.append("-" * 110)
        for err in errors:
            report.append(f"ERROR             : {err}")
        report.append("")

    if warnings:
        report.append("WARNING / INFO DETAILS")
        report.append("-" * 110)
        for warn in warnings:
            report.append(f"INFO              : {warn}")
        report.append("")

    # Build proposed ASN when validation errors exist, unless handling unit numbers
    # are missing. Without RFF+AAT master/handling unit labels, the app cannot
    # safely connect outer GIN labels to material loops.
    if errors and not missing_handling_units:
        if not any('HU STRUCTURE ERROR' in e for e in errors):
            proposed_asn = build_proposed_asn_text(asn_data, sap_rows)
        # Do not invent replacement supplier HU identifiers for a structural failure.
    elif missing_handling_units:
        proposed_asn = ""

    # Move FINAL VALIDATION SUMMARY to the top of the detailed report so the user sees the result first.
    if "FINAL VALIDATION SUMMARY" in report:
        final_idx = report.index("FINAL VALIDATION SUMMARY")
        report = report[final_idx:] + [""] + report[:final_idx]

    return "\n".join(report), proposed_asn, errors, warnings, {
        "pass": material_pass,
        "fail": material_fail,
        "ignored": material_ignored,
        "errors": len(errors),
        "warnings": len(warnings),
    }

# ============================================================
# STREAMLIT UI
# ============================================================

st.title("📦 ASN Packaging Compliance Validator v10.3")
st.caption("Validate supplier DESADV/ASN packaging structure against SAP packaging master data.")


def clear_asn_state():
    """Clear ASN input widgets and all ASN-dependent results while keeping SAP rows loaded."""
    st.session_state.asn_data = None
    st.session_state.report = ""
    st.session_state.proposed_asn = ""
    st.session_state.counts = {}
    st.session_state.last_asn_source_key = ""
    st.session_state.asn_widget_reset_counter = st.session_state.get("asn_widget_reset_counter", 0) + 1


def render_app_button_style():
    st.markdown(
        """
        <style>
        div.stButton > button {
            background-color: #1565C0 !important;
            color: white !important;
            border: 1px solid #1565C0 !important;
            border-radius: 8px !important;
            font-weight: 600 !important;
        }
        div.stButton > button:hover {
            background-color: #0D47A1 !important;
            color: white !important;
            border: 1px solid #0D47A1 !important;
        }
        div.stDownloadButton > button {
            background-color: #1565C0 !important;
            color: white !important;
            border: 1px solid #1565C0 !important;
            border-radius: 8px !important;
            font-weight: 600 !important;
        }
        div.stDownloadButton > button:hover {
            background-color: #0D47A1 !important;
            color: white !important;
            border: 1px solid #0D47A1 !important;
        }

        /* Make Streamlit metric values smaller and less likely to truncate. */
        [data-testid="stMetricValue"] {
            font-size: 1.15rem !important;
            white-space: normal !important;
            overflow-wrap: anywhere !important;
        }
        [data-testid="stMetricLabel"] {
            white-space: normal !important;
            overflow-wrap: anywhere !important;
        }

        /* Header markdown table compacting */
        div[data-testid="stMarkdownContainer"] table {
            font-size: 0.86rem !important;
            width: 100% !important;
        }
        div[data-testid="stMarkdownContainer"] table td,
        div[data-testid="stMarkdownContainer"] table th {
            white-space: normal !important;
            overflow-wrap: anywhere !important;
            word-break: break-word !important;
            padding: 0.35rem 0.45rem !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_header_cards(header):
    """Render ASN header fields without ellipses and without raw HTML.

    This uses plain Markdown so Streamlit does not display return values like None.
    """
    def display_value(value, fallback="N/A"):
        value = safe_display_value(value, fallback)
        if value is None:
            return fallback
        value = str(value).strip()
        if value == "" or value.lower() in ["none", "nan", "null", "unknown"]:
            return fallback
        return value

    def md_cell(value):
        value = display_value(value)
        # Escape characters that can break Markdown tables.
        return value.replace("|", "\\|").replace("`", "")

    asn_number = md_cell(header.get("asn_number"))
    version = md_cell(header.get("version"))
    supplier = md_cell(header.get("supplier"))
    supplier_source = md_cell(header.get("supplier_source"))
    plant = md_cell(header.get("plant"))
    manifest = md_cell(header.get("manifest"))

    st.markdown("**ASN Header**")
    st.markdown(
        f"""
| ASN | Version | Supplier | Supplier Source | Plant | Manifest |
|---|---|---|---|---|---|
| `{asn_number}` | `{version}` | `{supplier}` | `{supplier_source}` | `{plant}` | `{manifest}` |
"""
    )



def render_color_legend():
    st.markdown(
        """
        <div style="display:flex; gap:12px; align-items:center; flex-wrap:wrap; margin:6px 0 14px 0;">
          <span style="font-weight:600; color:#0B1F3A;">Color legend:</span>
          <span style="background:#E6F4EA; color:#0B6B2B; padding:6px 10px; border-radius:8px;">Green = loaded / ready / pass</span>
          <span style="background:#E8F1FF; color:#1557A8; padding:6px 10px; border-radius:8px;">Blue = information / action button / not loaded</span>
          <span style="background:#FFF4E5; color:#8A5A00; padding:6px 10px; border-radius:8px;">Yellow = waiting / warning</span>
          <span style="background:#FFE7E7; color:#B00020; padding:6px 10px; border-radius:8px;">Red = fail / error</span>
        </div>
        """,
        unsafe_allow_html=True,
    )

# Apply button styling only after the styling function is defined.
render_app_button_style()

with st.sidebar:
    st.header("1. Load files")
    sap_file = st.file_uploader("SAP Packaging Master (.csv or .xlsx)", type=["csv", "xlsx", "xls"])

    reset_key = st.session_state.get("asn_widget_reset_counter", 0)
    asn_file = st.file_uploader(
        "Supplier ASN / DESADV (.txt or .edi)",
        type=["txt", "edi"],
        key=f"asn_file_uploader_{reset_key}",
    )
    pasted_asn = st.text_area(
        "Or paste ASN / DESADV message here",
        height=260,
        placeholder="Paste UNB...UNZ EDI content here. If text is pasted here, the app will use this instead of the uploaded ASN file.",
        key=f"asn_paste_box_{reset_key}",
    )
    if st.button("Clear ASN / Reset Results", use_container_width=True):
        clear_asn_state()
        st.rerun()
    st.divider()
    st.markdown("**Validation rules included**")
    st.markdown("- D97A vendor from NAD+SU")
    st.markdown("- D96A vendor fallback from RFF+ADE, NAD+SE, NAD+CZ, NAD+SU")
    st.markdown("- SAP key: Vendor + Material + Plant")
    st.markdown("- UM + UC and UMS packaging validation")
    st.markdown("- UC-only SAP rows ignored")
    st.markdown("- CPS order analysis")
    st.markdown("- Duplicate label checks")

if "sap_rows" not in st.session_state:
    st.session_state.sap_rows = []
if "asn_data" not in st.session_state:
    st.session_state.asn_data = None
if "report" not in st.session_state:
    st.session_state.report = ""
if "proposed_asn" not in st.session_state:
    st.session_state.proposed_asn = ""
if "counts" not in st.session_state:
    st.session_state.counts = {}
if "last_asn_source_key" not in st.session_state:
    st.session_state.last_asn_source_key = ""
if "asn_widget_reset_counter" not in st.session_state:
    st.session_state.asn_widget_reset_counter = 0

col_status1, col_status2, col_status3 = st.columns(3)

if sap_file is not None:
    try:
        st.session_state.sap_rows = load_sap_master(sap_file)
        col_status1.success(f"SAP loaded: {len(st.session_state.sap_rows):,} rows")
    except Exception as e:
        col_status1.error(f"SAP load error: {e}")
else:
    col_status1.info("SAP file not loaded")

asn_source_name = ""
asn_text_to_parse = ""
asn_source_key = ""

if pasted_asn and pasted_asn.strip():
    asn_text_to_parse = pasted_asn.strip()
    asn_source_name = "Pasted ASN Message"
    asn_source_key = "pasted:" + str(hash(asn_text_to_parse))
elif asn_file is not None:
    asn_text_to_parse = asn_file.getvalue().decode("utf-8", errors="ignore")
    asn_source_name = asn_file.name
    asn_source_key = "file:" + asn_file.name + ":" + str(asn_file.size)

# If ASN input is removed, clear the old ASN, report, proposed ASN, and summary data immediately.
if not asn_text_to_parse:
    st.session_state.asn_data = None
    st.session_state.report = ""
    st.session_state.proposed_asn = ""
    st.session_state.counts = {}
    st.session_state.last_asn_source_key = ""
    col_status2.info("ASN not loaded")
else:
    # If a different ASN is selected/pasted, clear previous validation results before parsing the new ASN.
    if st.session_state.last_asn_source_key != asn_source_key:
        st.session_state.report = ""
        st.session_state.proposed_asn = ""
        st.session_state.counts = {}
        st.session_state.last_asn_source_key = asn_source_key

    try:
        st.session_state.asn_data = parse_asn_text(asn_text_to_parse, asn_source_name)
        h = st.session_state.asn_data["header"]
        if pasted_asn and pasted_asn.strip():
            col_status2.success(f"Pasted ASN loaded: {safe_display_value(h.get('asn_number'), 'UNKNOWN')}")
        else:
            col_status2.success(f"ASN file loaded: {safe_display_value(h.get('asn_number'), 'UNKNOWN')}")
    except Exception as e:
        st.session_state.asn_data = None
        st.session_state.report = ""
        st.session_state.proposed_asn = ""
        st.session_state.counts = {}
        col_status2.error(f"ASN load error: {e}")

ready = bool(st.session_state.sap_rows) and st.session_state.asn_data is not None
if ready:
    col_status3.success("Ready to validate")
else:
    col_status3.warning("Waiting for files")

render_color_legend()

st.divider()

if ready:
    h = st.session_state.asn_data["header"]
    missing_header_fields = [
        name for name, value in {
            "DESADV version": h.get("version"),
            "supplier": h.get("supplier"),
            "supplier source": h.get("supplier_source"),
            "plant": h.get("plant"),
        }.items()
        if safe_display_value(value) == "UNKNOWN"
    ]
    if missing_header_fields:
        st.warning(
            "Some ASN header fields could not be parsed: " + ", ".join(missing_header_fields) +
            ". If the ASN was pasted, make sure the message includes either apostrophe segment terminators or one segment per line. Literal <br> tags are supported in this version."
        )
    render_header_cards(h)

    if st.button("Validate ASN", use_container_width=True):
        report, proposed_asn, errors, warnings, counts = validate_asn(st.session_state.asn_data, st.session_state.sap_rows)
        st.session_state.report = report
        st.session_state.proposed_asn = proposed_asn
        st.session_state.counts = counts

if st.session_state.report:
    counts = st.session_state.get("counts", {})
    st.subheader("Validation Summary")
    s1, s2, s3, s4, s5 = st.columns(5)
    s1.metric("Material PASS", counts.get("pass", 0))
    s2.metric("Material FAIL", counts.get("fail", 0))
    s3.metric("Material IGNORED", counts.get("ignored", 0))
    s4.metric("Errors", counts.get("errors", 0))
    s5.metric("Warnings", counts.get("warnings", 0))

    if counts.get("errors", 0):
        st.error("Overall Result: FAIL")
    else:
        st.success("Overall Result: PASS")

    if st.session_state.asn_data is not None:
        level_counts_ui = count_cps_levels(st.session_state.asn_data)
        b1, b2, b3, b4, b5 = st.columns(5)
        b1.metric("CPS Blocks", len(st.session_state.asn_data["cps_blocks"]))
        b2.metric("CPS Level 1", level_counts_ui.get("1", 0))
        b3.metric("CPS Level 3", level_counts_ui.get("3", 0))
        b4.metric("Outer GIN+ML", get_outer_gin_label_count(st.session_state.asn_data))
        b5.metric("RFF+AAT", len(get_master_labels(st.session_state.asn_data)))

    st.download_button(
        "Download Validation Report TXT",
        data=st.session_state.report.encode("utf-8"),
        file_name=f"ASN_Validation_Report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt",
        mime="text/plain",
        use_container_width=True,
    )

    if st.session_state.proposed_asn:
        st.download_button(
            "Download Proposed Corrected ASN TXT",
            data=st.session_state.proposed_asn.encode("utf-8"),
            file_name=f"Proposed_Corrected_ASN_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt",
            mime="text/plain",
            use_container_width=True,
        )
    elif counts.get("errors", 0):
        st.warning("Proposed corrected ASN is not available when required handling unit numbers are missing or the ASN cannot be safely reconstructed.")

    with st.expander("View full detailed audit report", expanded=True):
        st.text(st.session_state.report)
else:
    st.info("Load SAP packaging master and either upload an ASN file or paste the ASN message, then click **Validate ASN**.")
