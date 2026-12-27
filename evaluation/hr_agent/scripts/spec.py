# Copyright 2026 Md Nisar Ahmed
# SPDX-License-Identifier: Apache-2.0
"""One description of the client's HR database. The DDL, the row-level security, the Data
Gateway's source registry and its semantic model are all derived from it, so they cannot drift.

Table: (domain, description, primary key, {column: (type, tag, description, synonyms)}).
Domain decides who sees a row: "org" is every mapped role; any other is `hr_admin.role_scope`.
"""

T, I, N, D, B = "text", "integer", "numeric", "date", "boolean"
CAT, PII, FREE = "category", "pii", "free_text"
EMP = (T, CAT, "Employee ID, such as EMP6.", ["employee", "staff ID"])

TABLES = {
    "business_units": (
        "org",
        "Business units of the company.",
        ["bu_id"],
        {"bu_id": (T, CAT, "", []), "bu_name": (T, CAT, "", ["business unit", "division"])},
    ),
    "departments": (
        "org",
        "Departments, each in one business unit.",
        ["department_id"],
        {
            "department_id": (T, CAT, "", []),
            "department_name": (T, CAT, "", ["department", "team", "function"]),
            "bu_id": (T, CAT, "", []),
            "head_employee_id": (T, CAT, "Employee ID of the department head.", ["HOD"]),
            "budgeted_headcount": (I, None, "Approved positions for 2026.", ["headcount budget"]),
        },
    ),
    "locations": (
        "org",
        "Office locations.",
        ["location_id"],
        {
            "location_id": (T, CAT, "", []),
            "city": (T, CAT, "", ["location", "office", "site"]),
            "state": (T, CAT, "", []),
        },
    ),
    "holidays": (
        "org",
        "Public holidays observed in 2026.",
        ["holiday_date"],
        {"holiday_date": (D, None, "", []), "holiday_name": (T, CAT, "", ["public holiday"])},
    ),
    "open_positions": (
        "org",
        "Requisitions opened in 2026.",
        ["requisition_id"],
        {
            "requisition_id": (T, CAT, "", []),
            "department_id": (T, CAT, "", []),
            "designation": (T, CAT, "", []),
            "opened_on": (D, None, "", []),
            "filled_on": (D, None, "Empty while the role is open.", []),
            "status": (T, CAT, "Open, Filled or On hold.", []),
        },
    ),
    "grade_bands": (
        "company_pay",
        "Annual pay band of each job grade, in INR.",
        ["grade"],
        {
            "grade": (T, CAT, "", ["job grade"]),
            "band_min_inr": (N, None, "", []),
            "band_max_inr": (N, None, "", []),
        },
    ),
    "statutory_filings": (
        "company_pay",
        "Monthly statutory payments and returns.",
        ["filing_id"],
        {
            "filing_id": (T, CAT, "", []),
            "filing_type": (
                T,
                CAT,
                "Provident Fund, Professional Tax or TDS.",
                ["compliance type"],
            ),
            "period_month": (D, None, "First day of the month it covers.", []),
            "due_date": (D, None, "", []),
            "filed_on": (D, None, "Empty if not yet filed.", []),
            "amount_inr": (N, None, "", []),
            "status": (T, CAT, "Filed on time, Filed late or Pending.", []),
        },
    ),
    "employees": (
        "core",
        "One row per employee, current and former.",
        ["employee_id"],
        {
            "employee_id": EMP,
            "full_name": (T, CAT, "", ["name"]),
            "department_id": (T, CAT, "", []),
            "designation": (T, CAT, "", ["job title", "role", "position"]),
            "grade": (T, CAT, "Job grade, G1 (entry) to G8 (executive).", ["job grade", "level"]),
            "location_id": (T, CAT, "", []),
            "employment_type": (T, CAT, "Permanent, Fixed-term or Intern.", []),
            "hire_date": (D, None, "", ["joining date", "date of joining", "start date"]),
            "confirmation_date": (
                D,
                None,
                "End of probation; empty while on probation.",
                ["probation end"],
            ),
            "employment_status": (
                T,
                CAT,
                "Active or Exited. Headcount counts Active only.",
                ["status"],
            ),
            "supervisor_id": (
                T,
                CAT,
                "Employee ID of the supervisor.",
                ["manager", "reporting manager"],
            ),
            "supervisor_name": (T, CAT, "", ["manager name"]),
            "verifier_id": (T, CAT, "Employee ID of the second-level verifier.", ["verifier"]),
        },
    ),
    "employee_personal": (
        "personal",
        "Personal details. Identity and contact data are never readable.",
        ["employee_id"],
        {
            "employee_id": EMP,
            "gender": (T, CAT, "Female or Male.", ["sex"]),
            "date_of_birth": (D, PII, "", []),
            "personal_phone": (T, PII, "", []),
            "home_address": (T, PII, "", []),
            "tax_id": (T, PII, "", []),
            "bank_account": (T, PII, "", []),
            "emergency_contact": (T, PII, "", []),
        },
    ),
    "contracts": (
        "contract",
        "Employment contracts.",
        ["contract_id"],
        {
            "contract_id": (T, CAT, "", []),
            "employee_id": EMP,
            "contract_type": (T, CAT, "", []),
            "start_date": (D, None, "", []),
            "end_date": (D, None, "Empty for permanent contracts.", ["expiry"]),
            "notice_days": (I, None, "", ["notice period"]),
        },
    ),
    "job_changes": (
        "contract",
        "Promotions, transfers and role changes.",
        ["change_id"],
        {
            "change_id": (T, CAT, "", []),
            "employee_id": EMP,
            "effective_date": (D, None, "", []),
            "change_type": (T, CAT, "Promotion or Transfer.", []),
            "from_designation": (T, CAT, "", []),
            "to_designation": (T, CAT, "", []),
            "from_grade": (T, CAT, "", []),
            "to_grade": (T, CAT, "", []),
            "from_department_id": (T, CAT, "", []),
            "to_department_id": (T, CAT, "", []),
        },
    ),
    "attendance_daily": (
        "time",
        "One row per employee per working day of 2026.",
        ["employee_id", "work_date"],
        {
            "employee_id": EMP,
            "work_date": (D, None, "", ["date"]),
            "shift": (T, CAT, "General, Morning or Evening.", []),
            "attendance_status": (T, CAT, "Present, Remote, On leave or Absent (unapproved).", []),
            "minutes_late": (I, None, "0 when on time.", ["late arrival"]),
            "hours_worked": (N, None, "", []),
        },
    ),
    "overtime": (
        "time",
        "Overtime claims.",
        ["overtime_id"],
        {
            "overtime_id": (T, CAT, "", []),
            "employee_id": EMP,
            "work_date": (D, None, "", []),
            "hours": (N, None, "", ["overtime hours"]),
            "approval_status": (T, CAT, "Approved, Rejected or Pending.", []),
        },
    ),
    "leave_balances": (
        "leave",
        "Leave position per employee and type for 2026.",
        ["employee_id", "leave_type"],
        {
            "employee_id": EMP,
            "leave_type": (T, CAT, "Annual, Sick or Casual.", []),
            "entitled_days": (N, None, "", ["entitlement"]),
            "carried_forward_days": (N, None, "", []),
            "used_days": (N, None, "Approved days taken.", ["leave taken"]),
            "balance_days": (
                N,
                None,
                "Entitled plus carried forward minus used.",
                ["remaining leave", "leave balance"],
            ),
        },
    ),
    "leave_requests": (
        "leave",
        "Leave requests with dates in 2026.",
        ["request_id"],
        {
            "request_id": (T, CAT, "", []),
            "employee_id": EMP,
            "leave_type": (T, CAT, "Annual, Sick, Casual, Maternity or Paternity.", []),
            "start_date": (D, None, "", []),
            "end_date": (D, None, "", []),
            "days": (N, None, "Working days.", []),
            "request_status": (T, CAT, "Approved, Rejected or Pending.", []),
        },
    ),
    "salary_structures": (
        "pay",
        "Annual pay in INR, one row per revision.",
        ["employee_id", "effective_from"],
        {
            "employee_id": EMP,
            "effective_from": (D, None, "", []),
            "effective_to": (D, None, "Empty for the current salary.", []),
            "annual_ctc_inr": (
                N,
                None,
                "Annual cost to company.",
                ["salary", "CTC", "pay", "compensation"],
            ),
            "basic_inr": (N, None, "Annual basic pay.", []),
            "hra_inr": (N, None, "Annual house rent allowance.", ["HRA"]),
            "allowances_inr": (N, None, "Annual other allowances.", []),
            "is_current": (B, None, "True for the salary in force.", ["current salary"]),
        },
    ),
    "payslips": (
        "pay",
        "Monthly payslips from January 2025 to November 2026, in INR.",
        ["payslip_id"],
        {
            "payslip_id": (T, CAT, "", []),
            "employee_id": EMP,
            "pay_month": (D, None, "First day of the month paid.", ["month"]),
            "gross_pay_inr": (N, None, "Monthly pay plus overtime pay.", ["gross salary"]),
            "overtime_pay_inr": (N, None, "", []),
            "provident_fund_inr": (N, None, "", ["PF"]),
            "professional_tax_inr": (N, None, "", []),
            "income_tax_inr": (N, None, "Tax deducted at source.", ["TDS"]),
            "insurance_inr": (N, None, "", []),
            "total_deductions_inr": (N, None, "", ["deductions"]),
            "net_pay_inr": (
                N,
                None,
                "Gross minus total deductions.",
                ["take-home pay", "net salary"],
            ),
        },
    ),
    "tax_declarations": (
        "pay",
        "Tax-saving declarations for tax year 2026-27, in INR.",
        ["declaration_id"],
        {
            "declaration_id": (T, CAT, "", []),
            "employee_id": EMP,
            "section": (T, CAT, "80C, 80D or HRA.", []),
            "declared_inr": (N, None, "", []),
            "approved_inr": (N, None, "", []),
            "proof_status": (T, CAT, "Verified, Submitted or Missing.", []),
        },
    ),
    "benefit_enrollments": (
        "pay",
        "Benefit and insurance enrolments.",
        ["enrollment_id"],
        {
            "enrollment_id": (T, CAT, "", []),
            "employee_id": EMP,
            "plan": (
                T,
                CAT,
                "Group medical, Group life or Wellness allowance.",
                ["benefit", "insurance"],
            ),
            "coverage_inr": (N, None, "", ["sum insured"]),
            "dependents_covered": (I, None, "", []),
            "enrolled_on": (D, None, "", []),
        },
    ),
    "performance_reviews": (
        "performance",
        "Performance reviews, rated 1 (low) to 5 (high).",
        ["review_id"],
        {
            "review_id": (T, CAT, "", []),
            "employee_id": EMP,
            "review_cycle": (T, CAT, "FY2024, FY2025 or H1-2026 (the latest).", ["cycle"]),
            "rating": (
                N,
                None,
                "Empty when the review was not submitted.",
                ["performance rating", "score"],
            ),
            "review_status": (T, CAT, "Completed or Not submitted.", []),
            "reviewer_id": (T, CAT, "", []),
        },
    ),
    "goals": (
        "performance",
        "Goals for 2026.",
        ["goal_id"],
        {
            "goal_id": (T, CAT, "", []),
            "employee_id": EMP,
            "goal_title": (T, CAT, "", ["objective"]),
            "weight_pct": (I, None, "", []),
            "progress_pct": (I, None, "", ["completion"]),
            "goal_status": (T, CAT, "On track, At risk or Completed.", []),
        },
    ),
    "training_records": (
        "learning",
        "Training in 2026.",
        ["training_id"],
        {
            "training_id": (T, CAT, "", []),
            "employee_id": EMP,
            "course": (T, CAT, "", ["training"]),
            "is_mandatory": (B, None, "", []),
            "hours": (N, None, "Hours credited; 0 until completed.", ["training hours"]),
            "completed_on": (D, None, "Empty until completed.", []),
            "training_status": (T, CAT, "Completed or Overdue.", []),
        },
    ),
    "certifications": (
        "learning",
        "Skills and professional certifications.",
        ["certification_id"],
        {
            "certification_id": (T, CAT, "", []),
            "employee_id": EMP,
            "certification": (T, CAT, "", ["skill"]),
            "issued_on": (D, None, "", []),
            "expires_on": (D, None, "", ["expiry date"]),
        },
    ),
    "grievances": (
        "relations",
        "Employee relations cases. The narrative is never readable.",
        ["case_id"],
        {
            "case_id": (T, CAT, "", ["grievance"]),
            "employee_id": EMP,
            "case_category": (T, CAT, "", ["grievance type"]),
            "severity": (T, CAT, "Low, Medium or High.", []),
            "opened_on": (D, None, "", []),
            "closed_on": (D, None, "Empty while open.", []),
            "case_status": (T, CAT, "Open or Closed.", []),
            "narrative": (T, FREE, "", []),
        },
    ),
    "disciplinary_actions": (
        "relations",
        "Disciplinary actions.",
        ["action_id"],
        {
            "action_id": (T, CAT, "", []),
            "employee_id": EMP,
            "action_type": (T, CAT, "Verbal warning, Written warning or Final warning.", []),
            "issued_on": (D, None, "", []),
            "reason_code": (T, CAT, "", ["reason"]),
        },
    ),
    "asset_allocations": (
        "assets",
        "Company assets issued to employees.",
        ["asset_tag"],
        {
            "asset_tag": (T, CAT, "", ["asset"]),
            "employee_id": EMP,
            "asset_type": (T, CAT, "Laptop, Monitor, Phone or Access card.", []),
            "issued_on": (D, None, "", []),
            "returned_on": (D, None, "Empty while held.", []),
            "acknowledged": (
                B,
                None,
                "Whether the employee signed the acknowledgement.",
                ["signed"],
            ),
        },
    ),
    "exits": (
        "exits",
        "Leavers.",
        ["employee_id"],
        {
            "employee_id": EMP,
            "resignation_date": (D, None, "", []),
            "last_working_day": (D, None, "", ["exit date"]),
            "exit_type": (T, CAT, "Voluntary or Involuntary.", []),
            "exit_reason": (T, CAT, "", ["reason for leaving"]),
            "regretted": (B, None, "", ["regretted leaver"]),
            "clearance_status": (T, CAT, "Complete or Pending.", ["clearance"]),
            "settlement_paid_on": (
                D,
                None,
                "Empty until final settlement is paid.",
                ["full and final settlement"],
            ),
        },
    ),
}

RELATIONSHIPS = [
    ("departments", "business_units", "bu_id", "bu_id"),
    ("open_positions", "departments", "department_id", "department_id"),
    ("employees", "departments", "department_id", "department_id"),
    ("employees", "locations", "location_id", "location_id"),
    ("employees", "grade_bands", "grade", "grade"),
] + [
    (t, "employees", "employee_id", "employee_id")
    for t, v in TABLES.items()
    if "employee_id" in v[3] and t != "employees"
]

# (name, dataset, SQL, type, description, synonyms)
METRICS = [
    (
        "headcount",
        "employees",
        "COUNT(employee_id) FILTER (WHERE employment_status = 'Active')",
        "Integer",
        "Active employees.",
        ["number of employees", "staff count", "headcount"],
    ),
    (
        "leaver_count",
        "exits",
        "COUNT(employee_id)",
        "Integer",
        "Employees who left.",
        ["leavers", "exits"],
    ),
    (
        "voluntary_leaver_count",
        "exits",
        "COUNT(employee_id) FILTER (WHERE exit_type = 'Voluntary')",
        "Integer",
        "Employees who resigned.",
        ["resignations", "voluntary leavers"],
    ),
    (
        "absent_days",
        "attendance_daily",
        "COUNT(employee_id) FILTER (WHERE attendance_status = 'Absent')",
        "Integer",
        "Days of unapproved absence.",
        ["absence", "absenteeism"],
    ),
    (
        "late_arrivals",
        "attendance_daily",
        "COUNT(employee_id) FILTER (WHERE minutes_late > 0)",
        "Integer",
        "Days an employee arrived late.",
        ["late marks"],
    ),
    (
        "approved_overtime_hours",
        "overtime",
        "SUM(hours) FILTER (WHERE approval_status = 'Approved')",
        "Decimal",
        "Approved overtime hours.",
        ["overtime"],
    ),
    (
        "average_rating",
        "performance_reviews",
        "AVG(rating)",
        "Decimal",
        "Mean performance rating.",
        ["average performance"],
    ),
    (
        "training_hours",
        "training_records",
        "SUM(hours)",
        "Decimal",
        "Completed training hours.",
        ["learning hours"],
    ),
    (
        "total_net_pay",
        "payslips",
        "SUM(net_pay_inr)",
        "Decimal",
        "Net pay in INR.",
        ["net payroll"],
    ),
    (
        "total_gross_pay",
        "payslips",
        "SUM(gross_pay_inr)",
        "Decimal",
        "Gross pay in INR.",
        ["payroll cost", "gross payroll"],
    ),
]

# Data role -> (own-record domains, {domain: which employees}). Least privilege per persona.
SELF = ["core", "personal", "contract", "time", "leave", "pay", "performance", "learning", "assets"]
LINE = ["core", "time", "leave", "performance", "learning", "assets"]
OPS = ["core", "personal", "contract", "time", "leave", "learning", "assets", "exits"]
ROLES = {  # role: (persona, employee, scope SQL over hr.employees e, domains in that scope, company_pay)
    "employee": ("Employee", "EMP6", "false", [], False),
    "manager": ("Manager", "EMP4", "e.supervisor_id = 'EMP4'", LINE, False),
    "dept_head": ("Department Head", "EMP5", "e.department_id = 'D01'", [*LINE, "exits"], False),
    "hr_exec": ("HR Executive", "EMP12", "true", OPS, False),
    "hr_manager": ("HR Manager", "EMP11", "true", [*OPS, "performance", "relations"], True),
    "payroll": (
        "Payroll Administrator",
        "EMP14",
        "true",
        ["core", "time", "leave", "pay", "exits"],
        True,
    ),
    "hrbp": (
        "HRBP",
        "EMP13",
        "e.department_id IN (SELECT department_id FROM hr.departments WHERE bu_id = 'BU1')",
        ["core", "personal", "contract", "leave", "time", "performance", "learning", "exits"],
        False,
    ),
    "chro": ("CHRO", "EMP3", "true", sorted({*OPS, *SELF, "relations"}), True),
    "sysadmin": ("System Administrator", "EMP1", "true", ["assets"], False),
}
SOURCE_ID = "core_hr"
