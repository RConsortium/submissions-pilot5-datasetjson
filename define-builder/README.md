# Define builder

This Python tool builds an ADaM Define-XML 2.0 document from the Pilot 5
metadata workbook. It does not call Pinnacle 21 or use the reference XML as
input. SDTM generation is deferred: the repository contains an SDTM Define-XML
1.0 file and a validation report, but no SDTM specifications workbook.

## Setup and generation

Run these commands from the repository root with Python 3.10 or later:

```sh
python3 -m venv define-builder/.venv
define-builder/.venv/bin/python -m pip install -r define-builder/requirements.txt
mkdir -p define-builder/build
define-builder/.venv/bin/python define-builder/define_builder.py \
  --spec pilot5-submission/pilot5-input/adamdata/adam-pilot-5.xlsx \
  --output define-builder/build/define.xml \
  --creation-datetime 2025-08-26T08:47:57+02:00
```

The timestamp is optional; without it the current UTC time is used. Supply a
fixed timestamp for reproducible output. A failed workbook validation exits
nonzero without replacing existing outputs. Both output directories must exist.
The builder also writes a static, browser-viewable `define.html` beside the XML;
use `--html-output` to choose another path. These commands can be used as
workflow steps; do not overwrite submission artifacts until both outputs have
been reviewed and validated.

The generated XML refers to `define2-0-0.xsl`, each dataset's lowercase
`<dataset>.json`, and the workbook's supplemental documents. Place the
stylesheet, datasets, and documents at those relative locations when packaging
the define. For the stylesheet, for example:

```sh
cp pilot5-submission/pilot5-output/pilot5-datasetjson/define2-0-0.xsl define-builder/build/
```

Use `--stylesheet` to change the stylesheet href. The builder does not copy or
check the linked files, verify the datasets against the metadata, or perform a
complete regulatory validation.

The `Generate ADaM Define` GitHub Actions workflow runs daily, after relevant
workbook or Dataset-JSON changes on `main`, or when manually dispatched. It
runs the regression tests, regenerates `define.xml` and `define.html` in the
Dataset-JSON output directory, checks that each dataset referenced by the
define has a corresponding JSON file, and commits changed outputs. Its
creation timestamp comes from the latest commit affecting the builder,
workbook, or Dataset-JSON inputs, so unchanged daily runs do not create
timestamp-only commits. Dataset contents are not validated against the
metadata by this workflow.

## Updating metadata

Edit the input workbook, retaining its existing sheet names and column headers.
Add a dataset in `Datasets` and its variables in `Variables`; names must be
valid SAS names of at most eight characters. Each dataset must have at least
one variable, and key variables must exist in that dataset. Dataset archive
links are generated as lowercase `.json` filenames.

Add controlled terms in `Codelists`, one per row with a shared ID, name, data
type and NCI codelist code, unique term and order, and either decoded values
for every term or none. Add external dictionaries in `Dictionaries`. Reference
their IDs from variables or value-level rows. Methods, comments, value-level
metadata, and supplemental documents come from their corresponding sheets.
`Documents` entries are all treated as supplemental documents. Text marked
`Language` in `Define` becomes the `xml:lang` of translated text; `Legend` is
workbook guidance, not output metadata.

The supported value-level condition syntax is a single `VARIABLE EQ VALUE`
with an unquoted alphanumeric, underscore, or hyphen value. Origins supported
are `Predecessor`, `Derived`, and `Assigned`; a predecessor requires its
description in the `Predecessor` column. Supported data types are `text`,
`integer`, `float`, `date`, `datetime`, and `time`. Method types are
`Computation` and `Imputation`.

The builder rejects unknown sheets or columns, formulas, missing or duplicate
required metadata, dangling references, and unsupported populated fields. It
does not support analysis results, free-form developer notes, variable roles,
assigned-value or common fields, CRF page references, or method/comment
document and expression fields. Extend the mapping and tests before using
those features; do not remove their content merely to get a successful build.

## Tests and validation

```sh
define-builder/.venv/bin/python -m unittest discover -s define-builder/tests -v
```

The regression tests compare the generated dataset definitions, variables,
controlled terms, methods, comments, and value-level metadata with the existing
ADaM define. The reference workbook and defines in `reference/` are fixed
snapshots; edit the live workbook rather than these fixtures. Tests also build
the live workbook and exercise adding a dataset and controlled term, and
rejecting invalid references. Intentional workbook changes therefore do not
require rewriting the baseline comparison.

For optional XSD validation, obtain the CDISC Define-XML 2.0 schema and its
relative ODM dependencies (for example from
[`cdisc-org/data-definition-engine`](https://github.com/cdisc-org/data-definition-engine/tree/main/schemas))
and install `lxml` in the same environment. Then run:

```sh
define-builder/.venv/bin/python -m pip install lxml==6.2.1
DEFINE_XML_SCHEMA=/path/to/schemas/define/2.0/define2-0-0.xsd \
  define-builder/.venv/bin/python -m unittest discover -s define-builder/tests -v
```

The schema test validates the reference, generated live workbook, and an edited
workbook. Without `DEFINE_XML_SCHEMA` it is skipped. XSD validity alone is not
CDISC conformance or submission readiness: review the generated define and
run the appropriate standards, terminology, and dataset consistency checks.

## Known reference differences

The live workbook and existing ADaM define are not identical. The builder
uses the workbook: `ADADAS.BASE`, `CHG`, and `PCHG` are `float` there versus
`integer` in the reference. `ADADAS.AVAL` and its 15 value-level items have
length 8 and no significant digits in the workbook, versus length 16 and 13
significant digits in the reference. Reconcile these choices with the data
before submission.

The existing Dataset-JSON files also use `studyOID` `Pilot 5`, whereas the
reference ADaM define uses `TDF_ADaM.ADaM-IG.1.1`. The generated define
preserves the latter convention. Check identifier and metadata consistency
across the submission package before replacing the existing define.
