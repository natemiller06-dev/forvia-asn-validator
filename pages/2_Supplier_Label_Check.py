import re
from collections import Counter
from datetime import datetime

import pandas as pd
import streamlit as st
from hu_rules import check_hu

st.set_page_config(page_title="FORVIA Supplier Label Check", page_icon="📱", layout="wide")

st.markdown(
    """
<style>
.block-container {max-width: 1200px; padding-top: 1rem; padding-bottom: 3rem;}
[data-testid="stTextInput"] input, [data-testid="stTextArea"] textarea {font-size: 1.05rem;}
div.stButton > button {min-height: 3rem; font-weight: 700; border-radius: .65rem;}
.pass-banner {background:#e9f7ed; border-left:8px solid #16883e; padding:18px; border-radius:10px; color:#0b5125;}
.fail-banner {background:#ffebee; border-left:8px solid #c62828; padding:18px; border-radius:10px; color:#7f1111;}
.info-banner {background:#eaf2ff; border-left:8px solid #2563eb; padding:15px; border-radius:10px; color:#153e75;}
.small-note {font-size:.86rem; color:#5b6475;}
</style>
""",
    unsafe_allow_html=True,
)

# Table 2 layout from the uploaded GTL guideline page. The app intentionally
# validates only the pilot-required subset while displaying the broader field table.
SPEC_ROWS = [
    {"Sequence of data fields": "Identification of specification", "DI": "12P", "Master": "X", "Mixed": "X", "Single": "X", "Requirement": "M", "Remarks": "Constant 12PGTL3"},
    {"Sequence of data fields": "Specification version", "DI": "9K", "Master": "X", "Mixed": "X", "Single": "X", "Requirement": "M", "Remarks": "Example: 9K14 for version 1.4"},
    {"Sequence of data fields": "Supplier No.", "DI": "3L", "Master": "X", "Mixed": "X", "Single": "X", "Requirement": "M", "Remarks": "Supplier number"},
    {"Sequence of data fields": "Country of origin", "DI": "4L", "Master": "X", "Mixed": "X", "Single": "X", "Requirement": "M", "Remarks": "ISO 3166-2 alpha code"},
    {"Sequence of data fields": "FORVIA plant code", "DI": "8V", "Master": "X", "Mixed": "X", "Single": "X", "Requirement": "M", "Remarks": "From ship-to"},
    {"Sequence of data fields": "FORVIA unloading point", "DI": "2L", "Master": "X", "Mixed": "X", "Single": "X", "Requirement": "M", "Remarks": "From ship-to"},
    {"Sequence of data fields": "FORVIA internal destination 2", "DI": "22L", "Master": "X", "Mixed": "X", "Single": "X", "Requirement": "C", "Remarks": "From ship-to"},
    {"Sequence of data fields": "Delivery note", "DI": "2S", "Master": "X", "Mixed": "X", "Single": "X", "Requirement": "M", "Remarks": "FORVIA reference"},
    {"Sequence of data fields": "Supplier number at FORVIA", "DI": "V", "Master": "X", "Mixed": "X", "Single": "X", "Requirement": "M", "Remarks": "FORVIA supplier reference"},
    {"Sequence of data fields": "Quantity", "DI": "Q", "Master": "X", "Mixed": "", "Single": "X", "Requirement": "M", "Remarks": "Full stop as separator"},
    {"Sequence of data fields": "Unit of measure", "DI": "3Q", "Master": "X", "Mixed": "", "Single": "X", "Requirement": "M", "Remarks": "Example: 3QKG"},
    {"Sequence of data fields": "Gross weight", "DI": "2Q", "Master": "X", "Mixed": "X", "Single": "X", "Requirement": "M", "Remarks": "Example: 2Q9999"},
    {"Sequence of data fields": "FORVIA article number", "DI": "P", "Master": "X", "Mixed": "", "Single": "X", "Requirement": "M", "Remarks": "No hyphen or blanks"},
    {"Sequence of data fields": "Package ID / serial", "DI": "S, G or M", "Master": "X (M)", "Mixed": "X (G)", "Single": "X (S)", "Requirement": "M", "Remarks": "Identifier plus up to 9 numeric serial digits"},
    {"Sequence of data fields": "Packaging type", "DI": "B", "Master": "X", "Mixed": "X", "Single": "X", "Requirement": "M", "Remarks": "Packaging code"},
    {"Sequence of data fields": "Production / manufacturing date", "DI": "16D", "Master": "X", "Mixed": "", "Single": "X", "Requirement": "M", "Remarks": "CCYYMMDD"},
    {"Sequence of data fields": "Batch", "DI": "1T", "Master": "X", "Mixed": "", "Single": "X", "Requirement": "C", "Remarks": "Conditional"},
    {"Sequence of data fields": "Engineering change ID", "DI": "2P", "Master": "X", "Mixed": "", "Single": "X", "Requirement": "C", "Remarks": "Conditional"},
]

SOURCE_MAP = {
    "12P": {"DELFOR D96A": "n/a", "DELJIT D96A": "n/a", "DESADV D96A": "n/a"},
    "9K": {"DELFOR D96A": "n/a", "DELJIT D96A": "n/a", "DESADV D96A": "n/a"},
    "3L": {"DELFOR D96A": "SG1-RFF+ADE (1154)", "DELJIT D96A": "SG1-RFF+ADE (1154)", "DESADV D96A": "SG1-RFF+ADE (1154)"},
    "4L": {"DELFOR D96A": "n/a", "DELJIT D96A": "n/a", "DESADV D96A": "SG15-ALI (3239)"},
    "8V": {"DELFOR D96A": "SG4-NAD+CN (3039)", "DELJIT D96A": "SG4-NAD+CN (3039)", "DESADV D96A": "SG2-NAD+CN (3039)"},
    "2L": {"DELFOR D96A": "SG4-SEG8-LOC+11 (3225)", "DELJIT D96A": "SG4-SEQ-LOC+11 (3225)", "DESADV D96A": "SG2-NAD+CN-LOC+11 (3225)"},
    "22L": {"DELFOR D96A": "n/a", "DELJIT D96A": "LIN-SG9-LOC+159 (3225)", "DESADV D96A": "Not required"},
    "2S": {"DELFOR D96A": "n/a", "DELJIT D96A": "SG12-RFF+MA (1154)", "DESADV D96A": "SG1-RFF+MA (1154)"},
    "V": {"DELFOR D96A": "SG1-RFF+ADE (1154)", "DELJIT D96A": "SG1-RFF+ADE (1154)", "DESADV D96A": "SG1-RFF+ADE (1154)"},
    "Q": {"DELFOR D96A": "LIN-SG14-QTY+52 (6060)", "DELJIT D96A": "LIN-SG11-QTY+52 (6060)", "DESADV D96A": "SG11-PAC-QTY+52 (6060)"},
    "3Q": {"DELFOR D96A": "LIN-SG14-QTY+52 (6411)", "DELJIT D96A": "LIN-SG11-QTY+52 (6411)", "DESADV D96A": "SG11-PAC-QTY+52 (6411)"},
    "2Q": {"DELFOR D96A": "n/a", "DELJIT D96A": "n/a", "DESADV D96A": "n/a"},
    "P": {"DELFOR D96A": "LIN (7140)", "DELJIT D96A": "LIN (7140)", "DESADV D96A": "LIN (7140)"},
    "S, G or M": {"DELFOR D96A": "n/a", "DELJIT D96A": "n/a", "DESADV D96A": "n/a"},
    "B": {"DELFOR D96A": "LIN-PAC (7065)", "DELJIT D96A": "LIN-PAC (7065)", "DESADV D96A": "SG11-PAC (7065)"},
    "16D": {"DELFOR D96A": "n/a", "DELJIT D96A": "n/a", "DESADV D96A": "n/a"},
    "1T": {"DELFOR D96A": "n/a", "DELJIT D96A": "n/a", "DESADV D96A": "n/a"},
    "2P": {"DELFOR D96A": "n/a", "DELJIT D96A": "n/a", "DESADV D96A": "n/a"},
}

for spec_row in SPEC_ROWS:
    spec_row.update(SOURCE_MAP.get(spec_row["DI"], {}))

KNOWN_IDENTIFIERS = [
    "22LA", "22L", "16D", "12P", "9K", "3L", "4L", "8V", "2L", "2S",
    "3Q", "2Q", "1T", "2P", "RP", "P", "S", "G", "M", "B", "V", "Q",
]

# Pilot requirement requested by the user. Package ID and serial are represented
# by the S/G/M field: the DI is S/G/M and the serial is its data portion.
PILOT_REQUIRED = {
    "Q": "Quantity",
    "P": "Part number",
    "PACKAGE_ID": "Package ID",
    "SERIAL": "Serial",
}


def normalize_scan(raw: str) -> str:
    value = str(raw or "")
    # Line breaks are display/scanner wrapping, not barcode data fields.
    value = value.replace("\r", "").replace("\n", "")
    replacements = {
        "<GS>": "\x1d", "<RS>": "\x1e", "<EOT>": "\x04",
        "\\x1d": "\x1d", "\\x1e": "\x1e", "\\x04": "\x04",
        "\\u001d": "\x1d", "\\u001e": "\x1e", "\\u0004": "\x04",
    }
    for visible, actual in replacements.items():
        value = value.replace(visible, actual)
    return value.strip()


def split_identifier(field: str):
    field = str(field or "").strip()
    for identifier in sorted(KNOWN_IDENTIFIERS, key=len, reverse=True):
        if field.startswith(identifier):
            return identifier, field[len(identifier):]
    return "UNKNOWN", field


def parse_matrix(raw: str):
    normalized = normalize_scan(raw)
    expected_header = "[)>\x1e06\x1d"
    expected_trailer = "\x1e\x04"
    header_ok = normalized.startswith(expected_header)
    trailer_ok = normalized.endswith(expected_trailer)
    errors = []
    if not header_ok:
        errors.append("Invalid header. Expected [)> + RS + 06 + GS.")
    if not trailer_ok:
        errors.append("Invalid trailer. Expected RS + EOT.")

    body = normalized[len(expected_header):] if header_ok else normalized
    body = body[:-len(expected_trailer)] if trailer_ok else body
    parsed = []
    by_identifier = {}
    for sequence, raw_field in enumerate(body.split("\x1d"), start=1):
        if not raw_field:
            continue
        identifier, data = split_identifier(raw_field)
        parsed.append({"Sequence": sequence, "Data Identifier": identifier, "Data": data, "Complete field": raw_field})
        by_identifier.setdefault(identifier, []).append(data)
        if identifier == "UNKNOWN":
            errors.append(f"Unknown data identifier: {raw_field}")
        elif not data:
            # The published Single-label example includes a trailing 12P marker
            # after 2P with no value. Accept that specific marker. Other empty
            # identifiers remain visible in the table but do not fail unless
            # they are one of the three validator-required fields checked below.
            if identifier != "12P":
                pass

    return {
        "normalized": normalized,
        "header_ok": header_ok,
        "trailer_ok": trailer_ok,
        "records": parsed,
        "by_identifier": by_identifier,
        "errors": errors,
    }


def first_value(parsed, identifiers):
    for identifier in identifiers:
        values = parsed["by_identifier"].get(identifier, [])
        if values:
            return identifier, values[0]
    return "", ""


def determine_label_type(parsed):
    if parsed["by_identifier"].get("M"):
        return "Master", "M"
    if parsed["by_identifier"].get("G"):
        return "Mixed", "G"
    if parsed["by_identifier"].get("S"):
        return "Single", "S"
    return "Unknown", ""


def validate_pilot_fields(parsed, one_d):
    checks = []
    quantity = first_value(parsed, ["Q"])[1]
    part = first_value(parsed, ["P"])[1]
    package_di, serial = first_value(parsed, ["S", "G", "M"])
    complete_package = f"{package_di}{serial}" if package_di else ""
    one_d = str(one_d or "").strip()

    checks.append({"Required field": "Quantity", "Expected DI": "Q", "Found DI": "Q" if quantity else "", "Data": quantity or "N/A", "Status": "PASS" if quantity else "FAIL", "Reason": "Present" if quantity else "Missing mandatory quantity"})
    checks.append({"Required field": "Part number", "Expected DI": "P", "Found DI": "P" if part else "", "Data": part or "N/A", "Status": "PASS" if part else "FAIL", "Reason": "Present" if part else "Missing mandatory part number"})
    checks.append({"Required field": "Package ID", "Expected DI": "S / G / M", "Found DI": package_di or "", "Data": complete_package or "N/A", "Status": "PASS" if package_di else "FAIL", "Reason": "Present" if package_di else "Missing mandatory package ID"})
    serial_ok = bool(serial)
    checks.append({"Required field": "Serial", "Expected DI": "Data after S/G/M", "Found DI": package_di or "", "Data": serial or "N/A", "Status": "PASS" if serial_ok else "FAIL", "Reason": "Identifier separated from serial" if serial_ok else "Missing serial data after package identifier"})

    one_d_ok = bool(one_d) and bool(complete_package) and one_d == complete_package
    return checks, {
        "quantity": quantity,
        "part": part,
        "package_di": package_di,
        "serial": serial,
        "complete_package": complete_package,
        "one_d": one_d,
        "one_d_ok": one_d_ok,
    }


def build_spec_table(parsed):
    rows = []
    for spec in SPEC_ROWS:
        row = dict(spec)
        row.pop("Requirement", None)
        di_text = spec["DI"]
        if di_text == "S, G or M":
            found_di, value = first_value(parsed, ["S", "G", "M"])
        else:
            found_di, value = first_value(parsed, [di_text])
        row["Found DI"] = found_di or ""
        row["Scanned data"] = value or ""
        # Only the pilot-required fields are blocking at this stage.
        is_pilot_required = di_text in ["Q", "P"] or di_text == "S, G or M"
        if value:
            row["Validation status"] = "PASS"
        elif is_pilot_required:
            row["Validation status"] = "FAIL"
        else:
            row["Validation status"] = "OPTIONAL"
        rows.append(row)
    return rows




def normalize_hu(value):
    value = str(value or "").strip().upper()
    if value[:1] in ["S", "G", "M"] and len(value) > 1:
        value = value[1:]
    if value.isdigit():
        return str(int(value))
    return value.lstrip("0") or "0"


def split_edi_segments(raw):
    text = re.sub(r"<\s*br\s*/?\s*>", "\n", str(raw or ""), flags=re.IGNORECASE)
    text = text.replace("’", "'").replace("‘", "'")
    if "'" in text:
        return [x.strip() for x in text.replace("\r", "").replace("\n", "").split("'") if x.strip()]
    return [x.strip() for x in text.replace("\r", "\n").split("\n") if x.strip()]



def clean_column_name(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").strip().lower())


def find_column(columns, aliases):
    normalized = {clean_column_name(c): c for c in columns}
    for alias in aliases:
        key = clean_column_name(alias)
        if key in normalized:
            return normalized[key]
    for key, original in normalized.items():
        if any(clean_column_name(alias) in key for alias in aliases):
            return original
    return None


def load_zpp_pack(uploaded_file):
    """Load ZPP_PACK CSV/XLSX/XLS and map common vendor/material/plant columns."""
    name = uploaded_file.name.lower()
    if name.endswith(".csv"):
        df = pd.read_csv(uploaded_file, dtype=str, keep_default_na=False)
    elif name.endswith(".xlsx"):
        df = pd.read_excel(uploaded_file, dtype=str, engine="openpyxl", keep_default_na=False)
    elif name.endswith(".xls"):
        df = pd.read_excel(uploaded_file, dtype=str, engine="xlrd", keep_default_na=False)
    else:
        raise ValueError("Unsupported ZPP_PACK file type.")

    df.columns = [str(c).strip() for c in df.columns]
    vendor_col = find_column(df.columns, ["vendor", "supplier", "supplier number", "vendor number", "lifnr"])
    material_col = find_column(df.columns, ["material", "material number", "part number", "customer part", "matnr"])
    plant_col = find_column(df.columns, ["plant", "plant code", "werks"])
    package_col = find_column(df.columns, ["packaging material", "package code", "packaging code", "pack material", "vhilm"])
    hu_col = find_column(df.columns, ["Handling unit gr. 1", "HU gr. 1", "HU Group 1"])
    hu2_col = find_column(df.columns, ["Handling unit gr. 2", "HU gr. 2", "HU Group 2"])
    quantity_col = find_column(df.columns, ["quantity", "pack quantity", "pieces per package", "target quantity", "qty"])

    missing = []
    if not vendor_col: missing.append("Vendor/Supplier")
    if not material_col: missing.append("Material/Part Number")
    if not plant_col: missing.append("Plant")
    if missing:
        raise ValueError("Required ZPP_PACK column(s) not found: " + ", ".join(missing))

    rows = []
    for _, row in df.iterrows():
        vendor = normalize_hu(row.get(vendor_col, ""))
        material = str(row.get(material_col, "")).strip().upper().replace(" ", "")
        plant = str(row.get(plant_col, "")).strip().upper()
        if not vendor or not material or not plant:
            continue
        rows.append({
            "vendor": vendor,
            "material": material,
            "plant": plant,
            "package": str(row.get(package_col, "")).strip().upper() if package_col else "",
            "quantity": str(row.get(quantity_col, "")).strip() if quantity_col else "",
            "hu_group": str(row.get(hu_col, "")).strip().upper() if hu_col else "",
            "hu_group_2": str(row.get(hu2_col, "")).strip().upper() if hu2_col else "",
        })
    if not rows:
        raise ValueError("ZPP_PACK contains no usable Vendor + Material + Plant rows.")
    return {"rows": rows, "count": len(rows), "name": uploaded_file.name, "columns": {"vendor": vendor_col, "material": material_col, "plant": plant_col, "package": package_col, "quantity": quantity_col}}


def validate_asn_against_zpp(asn_data, zpp_data):
    """Return material-master errors for the ASN supplier, plant, and LIN materials."""
    if not zpp_data:
        return ["ZPP_PACK is not loaded. Load ZPP_PACK before validating an ASN."]
    vendor = normalize_hu(asn_data["header"].get("supplier"))
    plant = str(asn_data["header"].get("plant", "")).strip().upper()
    key_rows = [r for r in zpp_data["rows"] if r["vendor"] == vendor and r["plant"] == plant]
    errors = []
    if not key_rows:
        errors.append(f"No ZPP_PACK rows found for supplier {asn_data['header'].get('supplier')} and plant {plant}.")
        return errors
    available = {r["material"] for r in key_rows}
    for material in sorted(asn_data.get("parts", set())):
        normalized_material = str(material).strip().upper().replace(" ", "")
        if normalized_material not in available:
            errors.append(f"Material {material} was not found in ZPP_PACK for supplier {asn_data['header'].get('supplier')} and plant {plant}.")
    return errors


def validate_and_parse_asn(raw):
    """Strict ASN quality gate for label matching."""
    segs = split_edi_segments(raw)
    header = {"asn": "N/A", "version": "N/A", "supplier": "N/A", "plant": "N/A"}
    errors = []
    blocks, current = [], None
    for seg in segs:
        if seg.startswith("UNH+"):
            m = re.search(r"DESADV:D:(96A|97A):UN", seg)
            if m: header["version"] = m.group(1)
        elif seg.startswith("BGM+351+"):
            parts=seg.split("+")
            if len(parts)>2: header["asn"] = parts[2]
        elif seg.startswith("RFF+ADE:") and header["supplier"] == "N/A":
            header["supplier"] = seg.split(":",1)[1]
        elif seg.startswith("NAD+SU+") or (seg.startswith("NAD+SE+") and header["supplier"] == "N/A"):
            header["supplier"] = seg.split("+")[2].split(":")[0]
        elif seg.startswith("LOC+11+"):
            header["plant"] = seg.split("+")[2].split("-")[0]
        if seg.startswith("CPS+"):
            parts=seg.split("+")
            current={"cps":seg,"level":parts[3] if len(parts)>3 else "","segments":[]}
            blocks.append(current)
        elif current is not None:
            current["segments"].append(seg)

    if not segs: errors.append("ASN is empty or unreadable.")
    if header["version"] not in ["96A","97A"]: errors.append("Missing or unsupported DESADV version.")
    if header["asn"] == "N/A": errors.append("Missing ASN number in BGM+351.")
    if header["supplier"] == "N/A": errors.append("Missing supplier identification.")
    if header["plant"] == "N/A": errors.append("Missing LOC+11 plant/unloading location.")
    if not any(x.startswith("UNT+") for x in segs): errors.append("Missing UNT trailer.")
    if not any(x.startswith("UNZ+") for x in segs): errors.append("Missing UNZ trailer.")
    if not blocks: errors.append("No CPS packaging blocks found.")

    levels=[b["level"] for b in blocks]
    bad=sorted({x or "blank" for x in levels if x not in ["1","3"]})
    if bad: errors.append("Unsupported CPS level(s): "+", ".join(bad))
    compressed=[]
    for x in levels:
        if x and (not compressed or compressed[-1]!=x): compressed.append(x)
    if len(compressed)>2: errors.append("Invalid alternating CPS level order.")

    outer=[]; masters={}; child_to_master={}; parts=set()
    for b in blocks:
        material="N/A"
        for seg in b["segments"]:
            if seg.startswith("LIN+++"):
                material=seg.split("+++")[1].split(":")[0]; parts.add(material)
        if b["level"]=="3":
            expected=0
            for seg in b["segments"]:
                if seg.startswith("PAC+") and seg.split("+")[1].isdigit(): expected += int(seg.split("+")[1])
                elif seg.startswith("GIN+ML+"):
                    outer.extend(normalize_hu(x) for x in seg.split("+")[2:] if x.strip())
            if expected != len([x for x in outer]) and expected:
                errors.append(f"{b['cps']}: outer PAC count {expected} does not match GIN+ML count {len(outer)}.")
        elif b["level"]=="1":
            pac_count=0; pack_qty=None; master=""
            for seg in b["segments"]:
                if seg.startswith("PAC+"):
                    pac_count=int(seg.split("+")[1]) if seg.split("+")[1].isdigit() else 0
                elif seg.startswith("QTY+52:"):
                    try: pack_qty=float(seg.split(":")[1])
                    except: pack_qty=None
                elif seg.startswith("RFF+AAT:"):
                    rawm=seg.split(":",1)[1]; master=normalize_hu(rawm)
                    masters[master]={"raw":rawm,"material":material,"expected":pac_count,"qty":pack_qty,"children":set()}
                elif seg.startswith("GIR+3+") and master:
                    for item in seg.split("+")[2:]:
                        if item.endswith(":ML") and item.split(":",1)[0].strip():
                            child=normalize_hu(item.split(":",1)[0]); masters[master]["children"].add(child); child_to_master[child]=master
            for mid,d in masters.items():
                if d["expected"] != len(d["children"]):
                    errors.append(f"Master {d['raw']}: PAC count {d['expected']} does not match GIR+3 count {len(d['children'])}.")

    missing=sorted(set(masters)-set(outer)) if outer else []
    extra=sorted(set(outer)-set(masters)) if outer else []
    if missing: errors.append("Masters missing from GIN+ML: "+", ".join(missing))
    if extra: errors.append("GIN+ML values missing from RFF+AAT: "+", ".join(extra))
    for name,values in [
        ("RFF+AAT",[normalize_hu(x.split(":",1)[1]) for x in segs if x.startswith("RFF+AAT:")]),
        ("GIR+3",[normalize_hu(item.split(":",1)[0]) for x in segs if x.startswith("GIR+3+") for item in x.split("+")[2:] if item.endswith(":ML")]),
        ("GIN+ML",outer),
    ]:
        dup=[k for k,v in Counter(values).items() if v>1]
        if dup: errors.append(f"Duplicate {name} label(s): "+", ".join(dup))
    if not masters: errors.append("No RFF+AAT master labels found.")
    if not child_to_master: errors.append("No GIR+3 child labels found.")
    return {"header":header,"errors":list(dict.fromkeys(errors)),"masters":masters,"outer":set(outer),"children":child_to_master,"parts":parts,"blocks":blocks}



def validate_hu_groups(asn,zpp):
    if not zpp: return []
    vendor=normalize_hu(asn['header'].get('supplier'))
    plant=str(asn['header'].get('plant','')).strip().upper()
    lookup={(r['vendor'],r['plant'],r['material']):r for r in zpp['rows']}
    errors=[]
    for block in asn.get('blocks',[]):
        if block['level']!='1': continue
        material=next((s.split('+++',1)[1].split(':')[0].strip().upper() for s in block['segments'] if s.startswith('LIN+++')),'')
        row=lookup.get((vendor,plant,material))
        if not row: continue
        masters=[]; pac=0
        for seg in block['segments']:
            if seg.startswith('PAC+') and seg.split('+')[1].isdigit(): pac+=int(seg.split('+')[1])
            elif seg.startswith('RFF+AAT:'): masters.append({'label':seg.split(':',1)[1].split(':')[0],'boxes':[]})
            elif seg.startswith('GIR+3+'):
                if not masters: masters.append({'label':'','boxes':[]})
                masters[-1]['boxes'].extend(x.split(':')[0] for x in seg.split('+')[2:] if x.endswith(':ML'))
        errors.extend(check_hu(material,row.get('hu_group'),row.get('hu_group_2'),masters,pac,block['cps']))
    return errors

def berrywing_eot(raw, enabled=False, replacement=''):
    raw=str(raw or '')
    if not enabled or len(replacement)!=1 or replacement=='\x04': return raw
    if raw.endswith('\x1e'+replacement): return raw[:-1]+'\x04'
    if raw.endswith('<RS>'+replacement): return raw[:-1]+'<EOT>'
    return raw

def trailing_codes(raw):
    return ' '.join(f'U+{ord(c):04X}' for c in str(raw or '')[-5:]) or '(empty)'

BUILD_ID = "V10.6.1-BERRYWING-VISIBLE-FIELDS"


def strict_asn_label_validation(values, approved_asn):
    if approved_asn is None:
        return [], True
    checks = []
    di = values.get("package_di", "")
    raw_serial = str(values.get("serial", "") or "").strip()
    serial = normalize_hu(raw_serial)
    part = str(values.get("part", "") or "").strip().upper().replace(" ", "")
    quantity = str(values.get("quantity", "") or "").strip()
    master_id = None

    if di == "M":
        in_rff = serial in approved_asn["masters"]
        in_gin = not approved_asn["outer"] or serial in approved_asn["outer"]
        checks.append({"ASN check":"Master serial in RFF+AAT","Expected":", ".join(sorted(v["raw"] for v in approved_asn["masters"].values())),"Actual":raw_serial,"Status":"PASS" if in_rff else "FAIL"})
        checks.append({"ASN check":"Master serial in GIN+ML","Expected":", ".join(sorted(approved_asn["outer"])) or "No GIN+ML","Actual":raw_serial,"Status":"PASS" if in_gin else "FAIL"})
        if in_rff and in_gin:
            master_id = serial
    elif di in ["S", "G"]:
        master_id = approved_asn["children"].get(serial)
        checks.append({"ASN check":"Child serial in GIR+3","Expected":"One of the ASN GIR+3 serials","Actual":raw_serial,"Status":"PASS" if master_id else "FAIL"})
    else:
        checks.append({"ASN check":"Package identifier","Expected":"M, S, or G","Actual":di or "Missing","Status":"FAIL"})

    if not master_id:
        checks.append({"ASN check":"HU membership gate","Expected":"Scanned HU must exist in ASN","Actual":f"{di}{raw_serial}","Status":"FAIL"})
        return checks, False

    master = approved_asn["masters"][master_id]
    expected_part = str(master["material"]).strip().upper().replace(" ", "")
    checks.append({"ASN check":"Part for matched HU","Expected":expected_part,"Actual":part or "Missing P","Status":"PASS" if part == expected_part else "FAIL"})
    if master.get("qty") is not None:
        # Child labels S/G carry the quantity per child package from QTY+52.
        # Master labels M carry the total quantity across all GIR+3 children.
        child_count = len(master.get("children", set()))
        if di == "M":
            expected_label_qty = float(master["qty"]) * child_count
            qty_rule = f"QTY+52 {master['qty']:g} x {child_count} GIR+3 child labels"
        else:
            expected_label_qty = float(master["qty"])
            qty_rule = "QTY+52 quantity per child package"
        try:
            qty_ok = abs(float(quantity) - expected_label_qty) < 0.0001
        except (TypeError, ValueError):
            qty_ok = False
        checks.append({
            "ASN check": "Master total quantity" if di == "M" else "Child package quantity",
            "Expected": f"{expected_label_qty:g}",
            "Actual": quantity or "Missing Q",
            "Calculation": qty_rule,
            "Status": "PASS" if qty_ok else "FAIL",
        })
    return checks, all(row["Status"] == "PASS" for row in checks)


def zpp_vendor_plant_part_only(values, approved_asn, zpp_data):
    if zpp_data is None:
        return [], True
    part = str(values.get("part", "") or "").strip().upper().replace(" ", "")
    vendor = normalize_hu(approved_asn["header"].get("supplier")) if approved_asn else ""
    plant = str(approved_asn["header"].get("plant", "")).strip().upper() if approved_asn else ""
    matches = [row for row in zpp_data["rows"] if (not vendor or row["vendor"] == vendor) and (not plant or row["plant"] == plant) and row["material"] == part]
    checks = [{"ZPP check":"Vendor + Plant + Part","Expected":f"{vendor or 'N/A'} + {plant or 'N/A'} + {part or 'N/A'}","Actual":f"{len(matches)} matching row(s)","Status":"PASS" if matches else "FAIL"}]
    return checks, bool(matches)


st.title("FORVIA Supplier Label Check v10.6.1")
st.caption(f"Build ID: {BUILD_ID} | Dedicated test port: 8521")
st.info("Required 2D fields: Quantity (Q), Part Number (P), and Package ID/Serial (S, G, or M). For M master labels, expected Q = ASN QTY+52 multiplied by the number of GIR+3 child labels. For S/G child labels, expected Q = ASN QTY+52.")

for key, default in {
    "approved_asn": None,
    "asn_errors": [],
    "rejected_header": None,
    "zpp_data": None,
    "zpp_error": "",
    "zpp_upload_counter": 0,
    "asn_upload_counter": 0,
    "asn_paste_counter": 0,
}.items():
    if key not in st.session_state:
        st.session_state[key] = default

st.subheader("1. Load ZPP_PACK (required for ASN approval)")
zpp_file = st.file_uploader(
    "ZPP_PACK packaging master (.csv, .xlsx, or .xls)",
    type=["csv", "xlsx", "xls"],
    key=f"zpp_upload_{st.session_state.zpp_upload_counter}",
)
z1, z2 = st.columns(2)
if z1.button("Load ZPP_PACK", type="primary", use_container_width=True):
    if zpp_file is None:
        st.error("Select a ZPP_PACK file first.")
    else:
        try:
            st.session_state.zpp_data = load_zpp_pack(zpp_file)
            st.session_state.zpp_error = ""
        except Exception as exc:
            st.session_state.zpp_data = None
            st.session_state.zpp_error = str(exc)
        st.rerun()
clear_zpp_disabled = zpp_file is None and st.session_state.zpp_data is None and not st.session_state.zpp_error
if z2.button("Clear ZPP_PACK", use_container_width=True, disabled=clear_zpp_disabled):
    # Incrementing the uploader key removes the selected filename from the widget.
    st.session_state.zpp_upload_counter += 1
    st.session_state.zpp_data = None
    st.session_state.zpp_error = ""
    # The approved ASN may have been validated against the old ZPP data, so clear it too.
    st.session_state.approved_asn = None
    st.session_state.asn_errors = []
    st.session_state.rejected_header = None
    st.session_state.asn_upload_counter += 1
    st.session_state.asn_paste_counter += 1
    st.rerun()
if st.session_state.zpp_data:
    z = st.session_state.zpp_data
    st.success(f"ZPP_PACK loaded: {z['name']} | {z['count']} usable row(s)")
    with st.expander("ZPP_PACK column mapping"):
        st.json(z["columns"])
elif st.session_state.zpp_error:
    st.error("ZPP_PACK load failed: " + st.session_state.zpp_error)
else:
    st.info("ZPP_PACK is required to approve an ASN for label matching. For label PASS/FAIL, ZPP checks only Vendor + Plant + Part. Label B, packaging material, and ZPP quantity are ignored.")

with st.expander("Scanner setup", expanded=False):
    st.write("Use a USB scanner in HID keyboard mode with an Enter suffix. Scan the 2D Data Matrix first, then the 1D Code 128 Package ID.")

st.subheader("2. Validate ASN for label matching")
asn_file = st.file_uploader(
    "Supplier ASN / DESADV",
    type=["txt", "edi", "dat"],
    key=f"asn_upload_{st.session_state.asn_upload_counter}",
)
asn_file_selected = asn_file is not None
asn_paste = st.text_area(
    "Or paste ASN / DESADV",
    height=120,
    key=f"asn_paste_{st.session_state.asn_paste_counter}",
    disabled=asn_file_selected,
    placeholder="Disabled while an ASN file is selected." if asn_file_selected else "Paste ASN / DESADV here",
)
if asn_file_selected:
    st.caption("A file is selected, so pasted ASN input is disabled. Remove the file or select Clear ASN to paste a message.")
asn_source = asn_file.getvalue().decode("utf-8", errors="ignore") if asn_file_selected else asn_paste
c1,c2=st.columns(2)
if c1.button("Validate and Load ASN", type="primary", use_container_width=True):
    if not asn_source.strip():
        st.error("Upload or paste the ASN first.")
    elif st.session_state.zpp_data is None:
        st.error("Load ZPP_PACK before approving the ASN for label matching.")
    else:
        candidate=validate_and_parse_asn(asn_source)
        candidate["errors"].extend(validate_asn_against_zpp(candidate, st.session_state.zpp_data))
        candidate["errors"].extend(validate_hu_groups(candidate, st.session_state.zpp_data))
        candidate["errors"] = list(dict.fromkeys(candidate["errors"]))
        st.session_state.asn_errors=candidate["errors"]
        if candidate["errors"]:
            st.session_state.approved_asn=None
            st.session_state.rejected_header=candidate["header"]
        else:
            st.session_state.approved_asn=candidate
            st.session_state.rejected_header=None
        st.rerun()
asn_clear_disabled = (
    asn_file is None
    and not asn_paste.strip()
    and st.session_state.approved_asn is None
    and not st.session_state.asn_errors
    and st.session_state.rejected_header is None
)
if c2.button("Clear ASN", use_container_width=True, disabled=asn_clear_disabled):
    # A new uploader key removes the selected filename from Streamlit's uploader.
    st.session_state.asn_upload_counter += 1
    # A new text-area key clears pasted text without modifying an instantiated widget.
    st.session_state.asn_paste_counter += 1
    st.session_state.approved_asn = None
    st.session_state.asn_errors = []
    st.session_state.rejected_header = None
    st.rerun()

if st.session_state.approved_asn:
    h=st.session_state.approved_asn["header"]
    st.success(f"ASN VALIDATION PASS. ASN {h['asn']} is approved for label matching. Supplier {h['supplier']} | Plant {h['plant']} | Version {h['version']}")
elif st.session_state.asn_errors:
    h=st.session_state.rejected_header or {}
    st.error(f"ASN VALIDATION FAIL. ASN {h.get('asn','N/A')} was rejected and cannot be used for label matching.")
    with st.expander("ASN validation errors", expanded=True):
        for e in st.session_state.asn_errors: st.error(e)
else:
    st.info("No ASN is active. Standalone label validation remains available.")

st.subheader("3. Scan label")
if st.session_state.approved_asn:
    st.success("Approved ASN is active. Label scans will also be checked against the ASN.")
else:
    st.info("Standalone label check is active. Load a passing ASN above to add ASN matching.")

# BerryWing may set a DOM input value without firing the input event that
# Streamlit text widgets require. This v2 component reads the DOM value directly
# when the user taps Capture, and transfers it to Python through a trigger.
# No external JS libraries, third-party service, or browser storage are used.
for key in ('saved_2d', 'saved_1d'):
    st.session_state.setdefault(key, '')
st.session_state.setdefault('scan_component_generation', 0)

def clear_saved_scans():
    st.session_state['saved_2d'] = ''
    st.session_state['saved_1d'] = ''
    st.session_state['scan_component_generation'] += 1

BERRYWING_HTML = """
<div class="bw-wrap">
 <p class="bw-instructions">Tap the desired barcode field before scanning in BerryWing, then tap its <b>Capture</b> button. The captured value is sent directly to the validator.</p>
 <label for="bw-2d">1. 2D Data Matrix</label>
 <textarea id="barcode_2d" name="barcode_2d" aria-label="2D Data Matrix barcode result" rows="5" spellcheck="false" autocomplete="off" autocapitalize="off" placeholder="Scan 2D Data Matrix here"></textarea>
 <button type="button" id="bw-save2d">Capture 2D</button>
 <output id="bw-status2d" aria-live="polite"></output>
 <label for="bw-1d">2. 1D Code 128</label>
 <input id="barcode_1d" name="barcode_1d" aria-label="1D Code 128 barcode result" type="text" spellcheck="false" autocomplete="off" autocapitalize="off" placeholder="Scan 1D barcode here" />
 <button type="button" id="bw-save1d">Capture 1D</button>
 <output id="bw-status1d" aria-live="polite"></output>
 <p class="bw-small">Manual typing and pasting also work. Captured values stay saved when switching fields.</p>
</div>
"""
BERRYWING_CSS = """
.bw-wrap {font-family:system-ui,sans-serif; display:grid;gap:9px;color:var(--st-text-color,#222);}
.bw-wrap label{font-weight:700;margin-top:8px}
.bw-wrap textarea,.bw-wrap input{box-sizing:border-box;width:100%;padding:12px;border:1px solid #808080;border-radius:7px;font:16px system-ui,sans-serif;color:var(--st-text-color,#222);background:var(--st-background-color,#fff)}
.bw-wrap button{min-height:46px;background:#1769aa;color:white;border:0;border-radius:8px;font-size:16px;font-weight:700;cursor:pointer}
.bw-wrap button:focus-visible,.bw-wrap textarea:focus-visible,.bw-wrap input:focus-visible{outline:3px solid #f9a825;outline-offset:2px}
.bw-wrap output{min-height:1.4em;font-size:14px}
.bw-small,.bw-instructions{font-size:14px;line-height:1.5;margin:4px 0}
"""
BERRYWING_JS = """
export default function(component) {
 const root=component.parentElement;
 const two=root.querySelector('#barcode_2d'), one=root.querySelector('#barcode_1d');
 const status2=root.querySelector('#bw-status2d'), status1=root.querySelector('#bw-status1d');
 const saved=component.data || {};
 if(saved.two && !two.value) two.value=saved.two;
 if(saved.one && !one.value) one.value=saved.one;
 const update=()=>{
   const n2=two.value.length,n1=one.value.length;
   status2.textContent=n2 ? n2+' characters in 2D field' : (saved.two ? '2D saved on server' : 'Waiting for 2D scan');
   status1.textContent=n1 ? n1+' characters in 1D field' : (saved.one ? '1D saved on server' : 'Waiting for 1D scan');
 };
 const capture=(kind,el,status)=>{
   // Read the actual DOM property; do not depend on input/change events.
   const text=el.value;
   if(!text.trim()){status.textContent='No barcode text found. Tap field and scan first.';return;}
   status.textContent='Sending '+text.length+' characters to validator...';
   component.setTriggerValue('captured',{kind:kind,text:text,nonce:Date.now()});
 };
 const b2=root.querySelector('#bw-save2d'), b1=root.querySelector('#bw-save1d');
 const c2=()=>capture('2d',two,status2),c1=()=>capture('1d',one,status1);
 b2.addEventListener('click',c2);b1.addEventListener('click',c1);
 two.addEventListener('input',update);one.addEventListener('input',update);
 // Some scanner apps set .value programmatically without an input event.
 const timer=setInterval(update,300);update();
 return ()=>{clearInterval(timer);b2.removeEventListener('click',c2);b1.removeEventListener('click',c1)};
}
"""

with st.expander('BerryWing EOT compatibility', expanded=False):
    st.caption('Leave this disabled if the scanner sends the actual ASCII EOT. Only substitute a confirmed character immediately after the final RS.')
    berry_mode = st.checkbox('Enable confirmed EOT substitution', key='berry_mode')
    berry_char = st.text_input('Paste confirmed replacement character', key='berry_char', max_chars=1)
    st.caption('Saved 2D final codes: ' + trailing_codes(st.session_state['saved_2d']))

st.markdown('**Scan with BerryWing (or enter manually)**')
berrywing_capture = st.components.v2.component(
    'forvia_berrywing_capture_v1061', html=BERRYWING_HTML, css=BERRYWING_CSS, js=BERRYWING_JS, isolate_styles=False
)
scan_result = berrywing_capture(
    key=f'berrywing_capture_{st.session_state.scan_component_generation}',
    data={'two': st.session_state['saved_2d'], 'one': st.session_state['saved_1d']},
)
scan_event = scan_result.captured
if isinstance(scan_event, dict):
    kind = scan_event.get('kind')
    text = scan_event.get('text')
    if isinstance(text, str) and text.strip():
        if kind == '2d':
            st.session_state['saved_2d'] = text
        elif kind == '1d':
            st.session_state['saved_1d'] = text.strip()
if st.session_state['saved_2d']:
    st.success(f"2D captured: {len(st.session_state['saved_2d'])} characters retained.")
if st.session_state['saved_1d']:
    st.success('1D captured: ' + st.session_state['saved_1d'])
ready_scans=bool(st.session_state['saved_2d'] and st.session_state['saved_1d'])
do_validate=st.button('Validate Both Barcodes', type='primary', disabled=not ready_scans, use_container_width=True)
st.button('Clear Scans', on_click=clear_saved_scans, use_container_width=True)
if do_validate:
    raw_2d=berrywing_eot(st.session_state['saved_2d'], berry_mode, berry_char)
    one_d=st.session_state['saved_1d']
    parsed=parse_matrix(raw_2d)
    required_checks, values = validate_pilot_fields(parsed, one_d)
    structure_ok = parsed["header_ok"] and parsed["trailer_ok"] and not parsed["errors"]
    mandatory_ok = all(row["Status"] == "PASS" for row in required_checks)
    one_d_structure_ok = bool(values["one_d"]) and values["one_d"][0:1] in ["S", "G", "M"] and len(values["one_d"]) > 1
    barcode_pass = structure_ok and mandatory_ok and one_d_structure_ok and values["one_d_ok"]
    label_type, label_di = determine_label_type(parsed)
    asn_checks, asn_pass = strict_asn_label_validation(values, st.session_state.approved_asn)
    zpp_checks, zpp_pass = zpp_vendor_plant_part_only(values, st.session_state.approved_asn, st.session_state.zpp_data)
    asn_active = st.session_state.approved_asn is not None
    zpp_active = st.session_state.zpp_data is not None
    overall = barcode_pass and (asn_pass if asn_active else True) and (zpp_pass if zpp_active else True)

    banner = "pass-banner" if overall else "fail-banner"
    title = "LABEL PASS" if overall else "LABEL FAIL"
    detail = "Required pilot checks passed." if overall else "One or more required checks failed."
    st.markdown(f'<div class="{banner}"><h2>{title}</h2><div>{detail}</div></div>', unsafe_allow_html=True)

    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("2D Structure", "PASS" if structure_ok else "FAIL")
    c2.metric("Mandatory 2D", "PASS" if mandatory_ok else "FAIL")
    c3.metric("1D Structure", "PASS" if one_d_structure_ok else "FAIL")
    c4.metric("1D = 2D", "PASS" if values["one_d_ok"] else "FAIL")
    c5.metric("ASN Match", "PASS" if asn_active and asn_pass else "FAIL" if asn_active else "N/A")
    c6.metric("ZPP Part", "PASS" if zpp_active and zpp_pass else "FAIL" if zpp_active else "N/A")

    if asn_active:
        st.subheader("ASN serial, part, and quantity validation")
        st.dataframe(pd.DataFrame(asn_checks), use_container_width=True, hide_index=True)
    if zpp_active:
        st.subheader("ZPP_PACK validation: Vendor + Plant + Part only")
        st.caption("No comparison is made against label B, ASN PAC packaging part, ZPP packaging material, or ZPP quantity.")
        st.dataframe(pd.DataFrame(zpp_checks), use_container_width=True, hide_index=True)

    st.subheader("Package ID comparison")
    comparison = pd.DataFrame([
        {"Check": "Label type", "Data Identifier": label_di or "N/A", "Data": label_type, "Status": "PASS" if label_di else "FAIL"},
        {"Check": "2D package identifier", "Data Identifier": values["package_di"] or "N/A", "Data": values["package_di"] or "N/A", "Status": "PASS" if values["package_di"] else "FAIL"},
        {"Check": "2D serial", "Data Identifier": values["package_di"] or "N/A", "Data": values["serial"] or "N/A", "Status": "PASS" if values["serial"] else "FAIL"},
        {"Check": "Complete 2D Package ID", "Data Identifier": values["package_di"] or "N/A", "Data": values["complete_package"] or "N/A", "Status": "PASS" if values["complete_package"] else "FAIL"},
        {"Check": "1D Package ID", "Data Identifier": values["one_d"][0:1] if values["one_d"] else "N/A", "Data": values["one_d"] or "N/A", "Status": "PASS" if one_d_structure_ok else "FAIL"},
        {"Check": "Complete ID comparison", "Data Identifier": "", "Data": f"{values['one_d'] or 'N/A'} = {values['complete_package'] or 'N/A'}", "Status": "PASS" if values["one_d_ok"] else "FAIL"},
    ])
    st.dataframe(comparison, use_container_width=True, hide_index=True)

    st.subheader("Required barcode checks")
    st.caption("Only Quantity (Q), Part Number (P), and Package ID/Serial (S, G, or M) are required. Other fields are optional.")
    st.dataframe(pd.DataFrame(required_checks), use_container_width=True, hide_index=True)

    st.subheader("Table 2: Data elements in the Data Matrix Code 1, Label Area A3")
    st.caption("Only Quantity (Q), Part Number (P), and Package ID/Serial (S, G, or M) are required by this validator. Other fields are optional reference information.")
    spec_df = pd.DataFrame(build_spec_table(parsed))
    st.dataframe(
        spec_df,
        use_container_width=True,
        hide_index=True,
        column_order=[
            "Sequence of data fields", "DI", "Scanned data", "Found DI", "Validation status",
            "Remarks", "DELFOR D96A", "DELJIT D96A", "DESADV D96A"
        ],
        column_config={
            "Sequence of data fields": st.column_config.TextColumn("Sequence of data fields", width="medium"),
            "DI": st.column_config.TextColumn("Data Identifier (DI)", width="small"),
            "Remarks": st.column_config.TextColumn("Remarks", width="large"),
            "DELFOR D96A": st.column_config.TextColumn("DELFOR D96A", width="medium"),
            "DELJIT D96A": st.column_config.TextColumn("DELJIT D96A", width="medium"),
            "DESADV D96A": st.column_config.TextColumn("DESADV D96A", width="medium"),
            "Found DI": st.column_config.TextColumn("Found DI", width="small"),
            "Scanned data": st.column_config.TextColumn("Scanned data", width="medium"),
            "Validation status": st.column_config.TextColumn("Validation status", width="small"),
        },
        height=720,
    )

    with st.expander("Raw parsed fields"):
        st.dataframe(pd.DataFrame(parsed["records"]), use_container_width=True, hide_index=True)

    if parsed["errors"]:
        st.subheader("2D errors")
        for error in parsed["errors"]:
            st.error(error)

    st.caption(f"Validated at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
else:
    st.markdown('<div class="info-banner"><b>Ready to scan.</b><br>Scan the 2D Data Matrix and the 1D package ID, then select Validate Label.</div>', unsafe_allow_html=True)

with st.expander("View GTL Table 2 reference", expanded=False):
    reference_rows = []
    for spec in SPEC_ROWS:
        row = dict(spec)
        row.pop("Requirement", None)
        row["Scanned data"] = ""
        reference_rows.append(row)
    st.caption("GTL Data Matrix reference. Only Quantity (Q), Part Number (P), and Package ID/Serial (S, G, or M) are required by this validator.")
    st.dataframe(
        pd.DataFrame(reference_rows),
        use_container_width=True,
        hide_index=True,
        column_order=[
            "Sequence of data fields", "DI", "Scanned data", "Remarks", "DELFOR D96A", "DELJIT D96A", "DESADV D96A"
        ],
        height=650,
    )
