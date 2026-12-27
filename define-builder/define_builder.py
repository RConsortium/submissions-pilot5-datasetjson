"""Build Define-XML 2.0 for ADaM from the pilot's metadata workbook."""

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import html
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import xml.etree.ElementTree as ET

from openpyxl import load_workbook


ODM = "http://www.cdisc.org/ns/odm/v1.3"
DEF = "http://www.cdisc.org/ns/def/v2.0"
XLINK = "http://www.w3.org/1999/xlink"
ET.register_namespace("", ODM)
ET.register_namespace("def", DEF)
ET.register_namespace("xlink", XLINK)

SHEETS = {
    "Define": ("Attribute", "Value"),
    "Datasets": ("Dataset", "Label", "Class", "Structure", "Key Variables", "Repeating", "Reference Data", "Comment", "Developer Notes"),
    "Variables": ("Order", "Dataset", "Variable", "Label", "Data Type", "Length", "Significant Digits", "Format", "Mandatory", "Assigned Value", "Codelist", "Common", "Origin", "Pages", "Method", "Predecessor", "Role", "Comment", "Developer Notes"),
    "ValueLevel": ("Order", "Dataset", "Variable", "Where Clause", "Label", "Data Type", "Length", "Significant Digits", "Format", "Mandatory", "Assigned Value", "Codelist", "Origin", "Pages", "Method", "Predecessor", "Comment", "Developer Notes"),
    "Codelists": ("ID", "Name", "NCI Codelist Code", "Data Type", "Order", "Term", "NCI Term Code", "Decoded Value"),
    "Dictionaries": ("ID", "Name", "Data Type", "Dictionary", "Version"),
    "Methods": ("ID", "Name", "Type", "Description", "Expression Context", "Expression Code", "Document", "Pages"),
    "Comments": ("ID", "Description", "Document", "Pages"),
    "Documents": ("ID", "Title", "Href"),
    "Analysis Displays": ("ID", "Title", "Document", "Pages"),
    "Analysis Results": ("Display", "ID", "Description", "Variables", "Reason", "Purpose", "Selection Criteria", "Join Comment", "Documentation", "Documentation Refs", "Programming Context", "Programming Code", "Programming Document", "Pages"),
}
UNSUPPORTED = {
    "Datasets": ("Developer Notes",),
    "Variables": ("Assigned Value", "Common", "Pages", "Role", "Developer Notes"),
    "ValueLevel": ("Assigned Value", "Pages", "Developer Notes"),
    "Methods": ("Expression Context", "Expression Code", "Document", "Pages"),
    "Comments": ("Document", "Pages"),
}


class SpecError(ValueError):
    """The workbook contains missing, inconsistent, or unsupported metadata."""


def q(ns, name):
    return f"{{{ns}}}{name}"


def child(parent, name, attrs=None, ns=ODM):
    return ET.SubElement(parent, q(ns, name), attrs or {})


def text_child(parent, name, text, ns=ODM):
    element = child(parent, name, ns=ns)
    element.text = text
    return element


def description(parent, value):
    text_child(child(parent, "Description"), "TranslatedText", re.sub(r"\s+", " ", value).strip())


def read_workbook(path):
    workbook = load_workbook(path, read_only=True, data_only=False)
    try:
        missing = set(SHEETS) - set(workbook.sheetnames)
        if missing:
            raise SpecError(f"Missing worksheets: {', '.join(sorted(missing))}")
        extra = set(workbook.sheetnames) - set(SHEETS)
        if extra:
            raise SpecError(f"Unsupported worksheets: {', '.join(sorted(extra))}")
        result = {}
        for name, columns in SHEETS.items():
            rows = workbook[name].iter_rows()
            headers = [str(c.value).strip() if c.value is not None else "" for c in next(rows)]
            nonempty = [h for h in headers if h]
            if len(nonempty) != len(set(nonempty)) or set(nonempty) != set(columns):
                raise SpecError(f"{name}: expected columns {', '.join(columns)}")
            records = []
            for number, cells in enumerate(rows, start=2):
                record = {}
                for header, cell in zip(headers, cells):
                    if cell.data_type == "f":
                        raise SpecError(f"{name} row {number}: formulas are not supported")
                    value = str(cell.value).strip() if cell.value is not None else ""
                    if not header and value:
                        raise SpecError(f"{name} row {number}: value in unnamed column")
                    if header:
                        record[header] = value
                if not any(record.values()):
                    continue
                record["_location"] = f"{name} row {number}"
                for col in UNSUPPORTED.get(name, ()):
                    if record[col]:
                        raise SpecError(f"{record['_location']}: {col} is not supported")
                if name in ("Analysis Displays", "Analysis Results"):
                    raise SpecError(f"{record['_location']}: analysis results metadata is not supported")
                records.append(record)
            result[name] = records
        return result
    finally:
        workbook.close()


def required(row, *fields):
    for field in fields:
        if not row.get(field):
            raise SpecError(f"{row['_location']}: {field} is required")


def identifier(value, location):
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_.-]*", value):
        raise SpecError(f"{location}: unsupported identifier {value!r}")
    return value


def unique(rows, key):
    result = {}
    for row in rows:
        required(row, key)
        value = identifier(row[key], row["_location"])
        if value in result:
            raise SpecError(f"{row['_location']}: duplicate {key} {value!r}")
        result[value] = row
    return result


def number(row, field, optional=False, minimum=1):
    value = row.get(field, "")
    if optional and not value:
        return ""
    if not re.fullmatch(r"[0-9]+", value) or int(value) < minimum:
        raise SpecError(f"{row['_location']}: {field} must be an integer >= {minimum}")
    return str(int(value))


def yes_no(row, field):
    required(row, field)
    if row[field] not in ("Yes", "No"):
        raise SpecError(f"{row['_location']}: {field} must be Yes or No")
    return row[field]


def lookup(row, field, values):
    value = row.get(field)
    if value and value not in values:
        raise SpecError(f"{row['_location']}: unknown {field} {value!r}")
    return value


def make_item(parent, row, oid, name, value_list=None):
    required(row, "Variable", "Label", "Data Type", "Length", "Origin")
    if row["Data Type"] not in ("text", "integer", "float", "date", "datetime", "time"):
        raise SpecError(f"{row['_location']}: unsupported data type {row['Data Type']!r}")
    attrs = {"OID": oid, "Name": name, "DataType": row["Data Type"],
             "Length": number(row, "Length"), "SASFieldName": row["Variable"]}
    digits = number(row, "Significant Digits", optional=True, minimum=0)
    if digits:
        attrs["SignificantDigits"] = digits
    if row["Format"]:
        attrs[q(DEF, "DisplayFormat")] = row["Format"]
    if row["Comment"]:
        attrs[q(DEF, "CommentOID")] = "COM." + row["Comment"]
    item = child(parent, "ItemDef", attrs)
    description(item, row["Label"])
    if row["Codelist"]:
        child(item, "CodeListRef", {"CodeListOID": "CL." + row["Codelist"]})
    if row["Origin"] not in ("Predecessor", "Derived", "Assigned"):
        raise SpecError(f"{row['_location']}: unsupported origin {row['Origin']!r}")
    origin = child(item, "Origin", {"Type": row["Origin"]}, DEF)
    if row["Origin"] == "Predecessor":
        required(row, "Predecessor")
        description(origin, row["Predecessor"])
    elif row["Predecessor"]:
        raise SpecError(f"{row['_location']}: Predecessor requires Predecessor origin")
    if value_list:
        child(item, "ValueListRef", {"ValueListOID": value_list}, DEF)


def parse_where(row):
    required(row, "Where Clause")
    match = re.fullmatch(r"([A-Za-z_][A-Za-z0-9_]*)\s+EQ\s+([A-Za-z0-9_-]+)", row["Where Clause"])
    if not match:
        raise SpecError(f"{row['_location']}: only 'VARIABLE EQ VALUE' where clauses are supported")
    return match.groups()


def build(spec, creation_datetime):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", creation_datetime):
        raise SpecError("Creation datetime must be an ISO 8601 date and time with seconds and timezone")
    try:
        datetime.fromisoformat(creation_datetime.replace("Z", "+00:00"))
    except ValueError as exc:
        raise SpecError(f"Invalid creation datetime: {creation_datetime}") from exc
    define = {}
    for row in spec["Define"]:
        required(row, "Attribute", "Value")
        key = row["Attribute"]
        if key in define:
            raise SpecError(f"{row['_location']}: duplicate attribute {key!r}")
        if key not in ("StudyName", "StudyDescription", "ProtocolName", "StandardName", "StandardVersion", "Language", "Legend"):
            raise SpecError(f"{row['_location']}: unsupported define attribute {key!r}")
        define[key] = row["Value"]
    for key in ("StudyName", "StudyDescription", "ProtocolName", "StandardName", "StandardVersion"):
        if not define.get(key):
            raise SpecError(f"Define: {key} is required")
    study_oid = identifier(define["StudyName"], "Define StudyName")
    version_oid = identifier(define["StandardName"] + "." + define["StandardVersion"], "Define standard")
    if not define["StandardName"].lower().startswith("adam"):
        raise SpecError("Define: only ADaM specifications are supported")
    file_oid = study_oid + "." + version_oid
    datasets = unique(spec["Datasets"], "Dataset")
    methods = unique(spec["Methods"], "ID")
    comments = unique(spec["Comments"], "ID")
    documents = unique(spec["Documents"], "ID")
    dictionaries = unique(spec["Dictionaries"], "ID")
    if not datasets:
        raise SpecError("Datasets: at least one dataset is required")
    if len({name.casefold() for name in datasets}) != len(datasets):
        raise SpecError("Datasets: names must be unique regardless of case")
    for dataset, row in datasets.items():
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,7}", dataset):
            raise SpecError(f"{row['_location']}: dataset name must be a SAS name of at most 8 characters")
    if set(documents) & set(datasets):
        raise SpecError("Documents and Datasets contain duplicate leaf IDs")
    terms = defaultdict(list)
    for row in spec["Codelists"]:
        required(row, "ID", "Name", "Data Type", "Term", "Order")
        identifier(row["ID"], row["_location"])
        terms[row["ID"]].append(row)
    if set(terms) & set(dictionaries):
        raise SpecError("Codelists and Dictionaries contain duplicate IDs")
    codelists = set(terms) | set(dictionaries)
    variables = {}
    variable_names = set()
    per_dataset = defaultdict(list)
    for row in spec["Variables"]:
        required(row, "Dataset", "Variable", "Order")
        lookup(row, "Dataset", datasets)
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,7}", row["Variable"]):
            raise SpecError(f"{row['_location']}: variable name must be a SAS name of at most 8 characters")
        key = (row["Dataset"], row["Variable"])
        case_insensitive_key = (row["Dataset"].casefold(), row["Variable"].casefold())
        if case_insensitive_key in variable_names:
            raise SpecError(f"{row['_location']}: duplicate variable {'.'.join(key)}")
        variable_names.add(case_insensitive_key)
        number(row, "Order")
        yes_no(row, "Mandatory")
        for field, mapping in (("Codelist", codelists), ("Method", methods), ("Comment", comments)):
            lookup(row, field, mapping)
        variables[key] = row
        per_dataset[row["Dataset"]].append(row)
    value_rows = defaultdict(list)
    where_clauses = {}
    for row in spec["ValueLevel"]:
        required(row, "Dataset", "Variable", "Order")
        key = (row["Dataset"], row["Variable"])
        if key not in variables:
            raise SpecError(f"{row['_location']}: unknown variable {'.'.join(key)}")
        number(row, "Order")
        yes_no(row, "Mandatory")
        for field, mapping in (("Codelist", codelists), ("Method", methods), ("Comment", comments)):
            lookup(row, field, mapping)
        var, value = parse_where(row)
        if (row["Dataset"], var) not in variables:
            raise SpecError(f"{row['_location']}: unknown where-clause variable {var!r}")
        wc = f"WC.{row['Dataset']}.{var}.EQ.{value}"
        where_clauses[wc] = (row["Dataset"], var, value)
        row["_wc"] = wc
        value_rows[key].append(row)
    for dataset, rows in per_dataset.items():
        orders = [number(r, "Order") for r in rows]
        if len(orders) != len(set(orders)):
            raise SpecError(f"{dataset}: duplicate variable order")
    for key, rows in value_rows.items():
        if len({r["_wc"] for r in rows}) != len(rows) or len({number(r, "Order") for r in rows}) != len(rows):
            raise SpecError(f"{'.'.join(key)}: duplicate value-level condition or order")
    root = ET.Element(q(ODM, "ODM"), {"ODMVersion": "1.3.2", "FileType": "Snapshot",
                      "FileOID": file_oid, "CreationDateTime": creation_datetime,
                      "SourceSystem": "define-builder"})
    study = child(root, "Study", {"OID": file_oid})
    globals_ = child(study, "GlobalVariables")
    for field in ("StudyName", "StudyDescription", "ProtocolName"):
        text_child(globals_, field, define[field])
    md = child(study, "MetaDataVersion", {"OID": "MDV." + file_oid,
               "Name": "Study " + study_oid + " Data Definitions",
               q(DEF, "DefineVersion"): "2.0.0", q(DEF, "StandardName"): define["StandardName"],
               q(DEF, "StandardVersion"): define["StandardVersion"]})
    if documents:
        supp = child(md, "SupplementalDoc", ns=DEF)
        for doc in documents:
            child(supp, "DocumentRef", {"leafID": "LF." + doc}, DEF)
    for key, rows in value_rows.items():
        vl = child(md, "ValueListDef", {"OID": "VL." + ".".join(key)}, DEF)
        for row in sorted(rows, key=lambda x: int(x["Order"])):
            suffix = row["_wc"][3:]
            attrs = {"ItemOID": "IT." + ".".join(key) + "." + suffix,
                     "OrderNumber": number(row, "Order"), "Mandatory": yes_no(row, "Mandatory")}
            if row["Method"]:
                attrs["MethodOID"] = "MT." + row["Method"]
            ref = child(vl, "ItemRef", attrs)
            child(ref, "WhereClauseRef", {"WhereClauseOID": row["_wc"]}, DEF)
    for oid, (dataset, var, value) in where_clauses.items():
        wc = child(md, "WhereClauseDef", {"OID": oid}, DEF)
        check = child(wc, "RangeCheck", {"SoftHard": "Soft", q(DEF, "ItemOID"): f"IT.{dataset}.{var}", "Comparator": "EQ"})
        text_child(check, "CheckValue", value)
    for dataset, row in datasets.items():
        required(row, "Label", "Class", "Structure")
        if not per_dataset[dataset]:
            raise SpecError(f"{row['_location']}: dataset has no variables")
        keys = [x.strip() for x in row["Key Variables"].split(",") if x.strip()]
        if len(keys) != len(set(keys)) or any((dataset, key) not in variables for key in keys):
            raise SpecError(f"{row['_location']}: duplicate or unknown key variable")
        lookup(row, "Comment", comments)
        attrs = {"OID": "IG." + dataset, "Name": dataset, "Repeating": yes_no(row, "Repeating"),
                 "IsReferenceData": yes_no(row, "Reference Data"), "SASDatasetName": dataset,
                 "Purpose": "Analysis", q(DEF, "Structure"): row["Structure"],
                 q(DEF, "Class"): row["Class"], q(DEF, "ArchiveLocationID"): "LF." + dataset}
        if row["Comment"]:
            attrs[q(DEF, "CommentOID")] = "COM." + row["Comment"]
        group = child(md, "ItemGroupDef", attrs)
        description(group, row["Label"])
        for var in sorted(per_dataset[dataset], key=lambda x: int(x["Order"])):
            attrs = {"ItemOID": f"IT.{dataset}.{var['Variable']}", "Mandatory": yes_no(var, "Mandatory"),
                     "OrderNumber": number(var, "Order")}
            if var["Variable"] in keys:
                attrs["KeySequence"] = str(keys.index(var["Variable"]) + 1)
            if var["Method"]:
                attrs["MethodOID"] = "MT." + var["Method"]
            child(group, "ItemRef", attrs)
        filename = dataset.lower() + ".json"
        leaf = child(group, "leaf", {"ID": "LF." + dataset, q(XLINK, "href"): filename}, DEF)
        text_child(leaf, "title", filename, DEF)
    for key, row in variables.items():
        make_item(md, row, "IT." + ".".join(key), key[1],
                  "VL." + ".".join(key) if key in value_rows else None)
    for key, rows in value_rows.items():
        for row in rows:
            suffix = row["_wc"][3:]
            make_item(md, row, "IT." + ".".join(key) + "." + suffix, key[1] + "." + suffix)
    for cid, rows in terms.items():
        first = rows[0]
        if first["Data Type"] not in ("text", "integer", "float", "date", "datetime", "time"):
            raise SpecError(f"Codelists: unsupported data type for {cid}")
        if any((r["Name"], r["Data Type"], r["NCI Codelist Code"]) !=
               (first["Name"], first["Data Type"], first["NCI Codelist Code"]) for r in rows):
            raise SpecError(f"Codelists: inconsistent metadata for {cid}")
        if len({r["Term"] for r in rows}) != len(rows) or len({number(r, "Order") for r in rows}) != len(rows):
            raise SpecError(f"Codelists: duplicate term or order in {cid}")
        if len({bool(r["Decoded Value"]) for r in rows}) != 1:
            raise SpecError(f"Codelists: cannot mix decoded and enumerated terms in {cid}")
        cl = child(md, "CodeList", {"OID": "CL." + cid, "Name": first["Name"], "DataType": first["Data Type"]})
        for row in sorted(rows, key=lambda x: int(x["Order"])):
            term = child(cl, "CodeListItem" if row["Decoded Value"] else "EnumeratedItem",
                         {"CodedValue": row["Term"], "OrderNumber": number(row, "Order")})
            if row["Decoded Value"]:
                text_child(child(term, "Decode"), "TranslatedText", row["Decoded Value"])
            if row["NCI Term Code"]:
                child(term, "Alias", {"Name": row["NCI Term Code"], "Context": "nci:ExtCodeID"})
        if first["NCI Codelist Code"]:
            child(cl, "Alias", {"Name": first["NCI Codelist Code"], "Context": "nci:ExtCodeID"})
    for cid, row in dictionaries.items():
        required(row, "Name", "Data Type", "Dictionary", "Version")
        if row["Data Type"] not in ("text", "integer", "float", "date", "datetime", "time"):
            raise SpecError(f"{row['_location']}: unsupported data type {row['Data Type']!r}")
        cl = child(md, "CodeList", {"OID": "CL." + cid, "Name": row["Name"], "DataType": row["Data Type"]})
        child(cl, "ExternalCodeList", {"Dictionary": row["Dictionary"], "Version": row["Version"]})
    for mid, row in methods.items():
        required(row, "Name", "Type", "Description")
        if row["Type"] not in ("Computation", "Imputation"):
            raise SpecError(f"{row['_location']}: unsupported method type {row['Type']!r}")
        description(child(md, "MethodDef", {"OID": "MT." + mid, "Name": row["Name"], "Type": row["Type"]}), row["Description"])
    for cid, row in comments.items():
        required(row, "Description")
        description(child(md, "CommentDef", {"OID": "COM." + cid}, DEF), row["Description"])
    for doc, row in documents.items():
        required(row, "Title", "Href")
        leaf = child(md, "leaf", {"ID": "LF." + doc, q(XLINK, "href"): row["Href"]}, DEF)
        text_child(leaf, "title", row["Title"], DEF)
    if define.get("Language"):
        for element in root.iter(q(ODM, "TranslatedText")):
            element.set(q("http://www.w3.org/XML/1998/namespace", "lang"), define["Language"])
    return root


def render_html(root):
    def escaped(value):
        return html.escape(value or "", quote=True)

    def translated(element):
        text = element.find(f"{q(ODM, 'Description')}/{q(ODM, 'TranslatedText')}")
        return text.text if text is not None and text.text else ""

    def table(headers, rows):
        result = ["<table><thead><tr>"]
        result.extend(f"<th>{escaped(header)}</th>" for header in headers)
        result.append("</tr></thead><tbody>")
        for row in rows:
            result.append("<tr>")
            result.extend(f"<td>{escaped(value)}</td>" for value in row)
            result.append("</tr>")
        result.append("</tbody></table>")
        return "".join(result)

    item_defs = {
        item.get("OID"): item for item in root.findall(f".//{q(ODM, 'ItemDef')}")
    }
    study_name = root.findtext(f".//{q(ODM, 'StudyName')}", "")
    sections = [
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">",
        f"<title>{escaped(study_name)}</title>",
        "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">",
        "<style>body{font:16px system-ui,sans-serif;line-height:1.5;margin:2rem auto;"
        "max-width:1200px;padding:0 1rem;color:#222}table{border-collapse:collapse;"
        "width:100%;margin:1rem 0 2rem}th,td{border:1px solid #bbb;padding:.45rem;"
        "text-align:left;vertical-align:top}th{background:#eee}h2{margin-top:2rem}"
        "code{overflow-wrap:anywhere}</style></head><body>",
        f"<h1>{escaped(study_name)}</h1>",
    ]
    study_description = root.findtext(f".//{q(ODM, 'StudyDescription')}")
    if study_description:
        sections.append(f"<p>{escaped(study_description)}</p>")

    for group in root.findall(f".//{q(ODM, 'ItemGroupDef')}"):
        dataset = group.get("Name", "")
        label = translated(group)
        sections.append(f"<h2>{escaped(dataset)} — {escaped(label)}</h2>")
        sections.append(table(
            ("Variable", "Label", "Data type", "Length", "Required", "Origin", "Codelist"),
            [
                (
                    item.get("Name", ""),
                    translated(item),
                    item.get("DataType", ""),
                    item.get("Length", ""),
                    ref.get("Mandatory", ""),
                    (item.find(q(DEF, "Origin")).get("Type", "")
                     if item.find(q(DEF, "Origin")) is not None else ""),
                    (item.find(q(ODM, "CodeListRef")).get("CodeListOID", "")
                     if item.find(q(ODM, "CodeListRef")) is not None else ""),
                )
                for ref in group.findall(q(ODM, "ItemRef"))
                if (item := item_defs.get(ref.get("ItemOID"))) is not None
            ],
        ))

    value_lists = {
        value_list.get("OID"): value_list
        for value_list in root.findall(f".//{q(DEF, 'ValueListDef')}")
    }
    where_clauses = {
        where_clause.get("OID"): where_clause
        for where_clause in root.findall(f".//{q(DEF, 'WhereClauseDef')}")
    }
    group_datasets = {
        ref.get("ItemOID"): group.get("Name", "")
        for group in root.findall(f".//{q(ODM, 'ItemGroupDef')}")
        for ref in group.findall(q(ODM, "ItemRef"))
    }
    value_rows = []
    for parent in item_defs.values():
        value_list_ref = parent.find(q(DEF, "ValueListRef"))
        if value_list_ref is None:
            continue
        value_list = value_lists.get(value_list_ref.get("ValueListOID"))
        if value_list is None:
            continue
        for ref in value_list.findall(q(ODM, "ItemRef")):
            item = item_defs.get(ref.get("ItemOID"))
            where_ref = ref.find(q(DEF, "WhereClauseRef"))
            where_clause = where_clauses.get(
                where_ref.get("WhereClauseOID") if where_ref is not None else None
            )
            if item is None or where_clause is None:
                continue
            check = where_clause.find(q(ODM, "RangeCheck"))
            if check is None:
                continue
            condition_item = item_defs.get(check.get(q(DEF, "ItemOID")))
            condition = " ".join((
                condition_item.get("Name", "") if condition_item is not None else "",
                check.get("Comparator", ""),
                check.findtext(q(ODM, "CheckValue"), ""),
            ))
            origin = item.find(q(DEF, "Origin"))
            codelist = item.find(q(ODM, "CodeListRef"))
            value_rows.append((
                group_datasets.get(parent.get("OID"), ""),
                parent.get("Name", ""),
                condition,
                item.get("Name", ""),
                translated(item),
                item.get("DataType", ""),
                item.get("Length", ""),
                ref.get("Mandatory", ""),
                origin.get("Type", "") if origin is not None else "",
                codelist.get("CodeListOID", "") if codelist is not None else "",
            ))
    if value_rows:
        sections.append("<h2>Value-level definitions</h2>")
        sections.append(table(
            ("Dataset", "Parent variable", "Condition", "Variable", "Label", "Data type",
             "Length", "Required", "Origin", "Codelist"),
            value_rows,
        ))

    code_lists = root.findall(f".//{q(ODM, 'CodeList')}")
    if code_lists:
        sections.append("<h2>Controlled terminology</h2>")
        sections.append(table(
            ("Codelist", "Term", "Decoded value", "Data type"),
            [
                (cl.get("Name", cl.get("OID", "")),
                 term.get("CodedValue", ""),
                 term.findtext(q(ODM, "Decode") + "/" + q(ODM, "TranslatedText"), ""),
                 cl.get("DataType", ""))
                for cl in code_lists
                for term in cl if term.tag in (q(ODM, "CodeListItem"), q(ODM, "EnumeratedItem"))
            ],
        ))

    definitions = []
    for tag, name in (("MethodDef", "Methods"), ("CommentDef", "Comments")):
        definitions.extend(
            (name, element.get("Name", element.get("OID", "")), translated(element))
            for element in root.findall(f".//{q(ODM, tag)}")
        )
    if definitions:
        sections.append("<h2>Methods and comments</h2>")
        sections.append(table(("Type", "Name", "Description"), definitions))

    documents = root.findall(f".//{q(DEF, 'leaf')}")
    if documents:
        sections.append("<h2>Supplemental documents</h2>")
        sections.append(table(
            ("Title", "Location"),
            [
                (element.findtext(q(DEF, "title"), ""),
                 element.get(q(XLINK, "href"), ""))
                for element in documents
            ],
        ))
    sections.append("</body></html>")
    return "\n".join(sections)


def write_outputs(outputs):
    staged = {}
    backups = {}
    replaced = []
    try:
        for output, content in outputs:
            with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as stream:
                staged[output] = Path(stream.name)
                stream.write(content)
            if output.exists():
                os.chmod(staged[output], stat.S_IMODE(output.stat().st_mode))
        for output, _ in outputs:
            if output.exists():
                with tempfile.NamedTemporaryFile(dir=output.parent, delete=False) as stream:
                    backups[output] = Path(stream.name)
                    stream.write(output.read_bytes())
                os.chmod(backups[output], stat.S_IMODE(output.stat().st_mode))
            else:
                backups[output] = None
        for output, _ in outputs:
            os.replace(staged[output], output)
            replaced.append(output)
    except BaseException:
        for output in reversed(replaced):
            backup = backups[output]
            if backup is None:
                output.unlink(missing_ok=True)
            else:
                os.replace(backup, output)
                backups[output] = None
        raise
    finally:
        for temporary in (*staged.values(), *(path for path in backups.values() if path is not None)):
            temporary.unlink(missing_ok=True)


def generate(workbook, output, html_output, creation_datetime, stylesheet):
    if not stylesheet or any(c in stylesheet for c in ('"', "'", "<", ">", "?", "&", "\n", "\r")):
        raise SpecError("Invalid stylesheet href")
    root = build(read_workbook(workbook), creation_datetime)
    ET.indent(root, space="  ")
    xml = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    declaration, body = xml.split(b"\n", 1)
    pi = f'<?xml-stylesheet type="text/xsl" href="{stylesheet}"?>\n'.encode("utf-8")
    html_document = render_html(root)
    if not output.parent.is_dir() or not html_output.parent.is_dir():
        raise SpecError("Output directories must exist")
    write_outputs((
        (output, declaration + b"\n" + pi + body + b"\n"),
        (html_output, html_document.encode("utf-8")),
    ))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", required=True, type=Path, help="ADaM specification workbook")
    parser.add_argument("--output", required=True, type=Path, help="output define.xml")
    parser.add_argument("--html-output", type=Path, help="output HTML define (default: define.html beside define.xml)")
    parser.add_argument("--creation-datetime", help="ISO 8601 timestamp (default: current UTC time)")
    parser.add_argument("--stylesheet", default="define2-0-0.xsl", help="stylesheet href")
    args = parser.parse_args(argv)
    try:
        timestamp = args.creation_datetime or datetime.now(timezone.utc).isoformat(timespec="seconds")
        html_output = args.html_output or args.output.with_name("define.html")
        if args.spec.resolve() in (args.output.resolve(), html_output.resolve()):
            raise SpecError("Output must not overwrite the specification")
        if args.output.resolve() == html_output.resolve():
            raise SpecError("XML and HTML outputs must be different files")
        generate(args.spec, args.output, html_output, timestamp, args.stylesheet)
    except (SpecError, ValueError, OSError) as exc:
        print(f"define-builder: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
