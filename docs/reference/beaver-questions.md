# The development database and questions

**Status: measured on 7 December 2026 against a local MySQL 8.4 container holding BEAVER's `dw` database.**

BEAVER (https://beaverbench.github.io) is a text-to-SQL benchmark over anonymised enterprise data warehouses. Its questions and data are obtained from its authors' release; none of it is committed to this repository until the licence has been read (see [../PROBLEM_STATEMENT.md](../PROBLEM_STATEMENT.md)). Reference SQL is therefore not reproduced here: only question identifiers, a short description, and facts measured on the database.

## The database

| Fact | Value |
|---|---|
| Database | `dw`, an anonymised university data warehouse: courses and subjects, academic terms, buildings and rooms, the organisation hierarchy, people, library reserves |
| Tables | 97, of which 5 are empty |
| Columns | 1,530: 1,366 `varchar`, 107 `int`, 57 `float`. Dates and codes are stored as text |
| Rows | about 414,000 in total; the largest tables hold about 10,000 |
| Declared primary keys | 0 |
| Declared foreign keys | 0 |
| Column names in two or more tables | 306 |
| Most shared names | `WAREHOUSE_LOAD_DATE` (80 tables), `TERM_CODE` (16), `SUBJECT_ID` (13), `DLC_KEY` (12), `DEPARTMENT_NAME` (12) |
| Near-duplicate table families | `FAC_*` and `FCLT_*`; `*_HIST` copies; `ACADEMIC_TERMS` and `ACADEMIC_TERMS_ALL` |

## The five questions

All five reference queries run on the container and return rows.

| ID | What it asks, in short | Tables in the reference SQL | Rows |
|---|---|---|---|
| `dw_5769` | Minimum academic year and total units for fall-term Mathematics subjects, for library reserve material with status 'U' | 3 | 1 |
| `dw_2694` | Subjects offered in the 2012 summer term by the Harvard Cross-Enrollment Program, with offering counts, units and enrolment | 3 | 270 |
| `dw_1566` | Academic buildings owned by MIT with more than 1,000 area of "RESIDENT" or "LABS" rooms, excluding the Stata building | 3 | 2,121 |
| `dw_663` | Students in department 6 (Electrical Engineering and Computer Science), with a variation figure for their department's units | 4 | 25 |
| `dw_4101` | Departments and organisations in the Provost Area, with space-unit counts and a holder category | 4 | 152 |

## What each one tests

**`dw_5769`: one word, many homes.** The exact value `Mathematics` is stored in 54 columns. The one the reference SQL filters on is `COURSE_CATALOG_SUBJECT_OFFERED.DEPARTMENT_NAME`. Status `U` is a code; the table `LIBRARY_MATERIAL_STATUS` says it means "Unknown". "Fall term" is a `Y` in a flag column, not a value to look up.

**`dw_2694`: the question's wording is not the stored value.** The data holds `Harvard Cross-Enrollment Prog`, in 9 columns. "2012 summer term" is the code `2012SU`, in 17 columns; `ACADEMIC_TERMS` describes it as "Summer Term 2012".

**`dw_1566`: a name that resolves to a key.** "Stata building" is `STATA CENTER`, building key `32`, and the reference SQL filters on the key. A `STATA CENTER GARAGE` with key `32P` must not match. `RESIDENT` is stored both as a building type and as a room use (9 columns in all), so the column chosen matters. Text containing "STATA" appears in 20 columns, including library titles.

**`dw_663`: an abbreviation, and a join no name suggests.** The department is stored as `Electrical Eng & Computer Sci`, in 18 columns. The two person tables are joined on `FULL_NAME`. `Student` as an employee type is in 3 columns.

**`dw_4101`: which level of a hierarchy.** `Provost Area` is stored in 11 columns across three hierarchy tables, at different levels. The reference SQL uses `MASTER_DEPT_HIERARCHY.MASTER_DEPT_HIER_LEVEL_2_NAME`.

## How they will be used

These five were written by BEAVER's authors, not generated here. They serve as a yardstick from outside the product:

- **For the graph** (slices E3 and E4): does it hold the stored values these questions filter on, and the joins their reference SQL uses? No model is involved.
- **For the generator** (slices E6 to E9): are generated tasks hard in the same ways? Each of the five shows a facet the design names: value ambiguity, spelling, a code needing a lookup, a join no name suggests.
- **For the solvers** (slice E10): execution accuracy of each built-in solver on the five, beside its accuracy on generated tasks.

Five questions are enough to develop against and far too few to claim a score. A claim needs the benchmark's full split.
