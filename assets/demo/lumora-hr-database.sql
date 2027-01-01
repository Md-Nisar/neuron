-- The synthetic HR database of the "connect your database" demo. Lumora Systems and everyone in it
-- are made up. Run it in an empty PostgreSQL database; it always gives the same data.
--
-- 907 people: 800 active, and 107 who resigned in 2026, 35 of them regretted.

CREATE TABLE departments (
    department_id integer PRIMARY KEY,
    name          text NOT NULL UNIQUE
);
CREATE TABLE employees (
    employee_id   integer PRIMARY KEY,
    full_name     text NOT NULL,
    department_id integer NOT NULL REFERENCES departments,
    hired_on      date NOT NULL,
    salary        integer NOT NULL
);
CREATE TABLE resignations (
    employee_id   integer PRIMARY KEY REFERENCES employees,
    left_on       date NOT NULL,
    reason        text NOT NULL,
    regretted     boolean NOT NULL
);
COMMENT ON COLUMN resignations.regretted IS 'A strong performer the company wanted to keep';

INSERT INTO departments VALUES
    (1, 'Engineering'), (2, 'Customer Support'), (3, 'Sales'),
    (4, 'Marketing'), (5, 'Finance'), (6, 'People');

-- How many people are active in each department.
CREATE TEMP TABLE active (department_id integer, people integer);
INSERT INTO active VALUES (1, 310), (2, 180), (3, 150), (4, 70), (5, 50), (6, 40);

-- How many resigned, by department, reason and whether they were regretted.
CREATE TEMP TABLE leavers (department_id integer, reason text, regretted boolean, people integer);
INSERT INTO leavers VALUES
    (1, 'Career growth', true, 8), (1, 'Pay', true, 4), (1, 'Workload', true, 2),
    (1, 'Relocation', false, 6), (1, 'Pay', false, 5), (1, 'Career growth', false, 3),
    (2, 'Workload', true, 7), (2, 'Pay', true, 3), (2, 'Career growth', true, 2),
    (2, 'Workload', false, 11), (2, 'Pay', false, 8), (2, 'Relocation', false, 6),
    (3, 'Pay', true, 4), (3, 'Career growth', true, 2),
    (3, 'Pay', false, 13), (3, 'Workload', false, 7), (3, 'Relocation', false, 5),
    (4, 'Career growth', true, 2), (4, 'Relocation', false, 4),
    (5, 'Pay', true, 1), (5, 'Workload', false, 2),
    (6, 'Relocation', false, 2);

CREATE TEMP TABLE people AS
SELECT row_number() OVER (ORDER BY md5(concat(department_id, reason, regretted, n)))::integer AS id,
       department_id, reason, regretted
FROM (
    SELECT department_id, NULL AS reason, NULL::boolean AS regretted, people FROM active
    UNION ALL
    SELECT department_id, reason, regretted, people FROM leavers
) AS groups, generate_series(1, people) AS n;

INSERT INTO employees
SELECT id,
       (ARRAY['Ada', 'Ben', 'Chloe', 'Dev', 'Elif', 'Femi', 'Grace', 'Hugo', 'Ines', 'Jonas',
              'Kira', 'Liam', 'Mina', 'Noor', 'Omar', 'Priya', 'Quinn', 'Rosa', 'Sven', 'Tara'])
           [1 + id % 20] || ' ' ||
       (ARRAY['Abbott', 'Becker', 'Costa', 'Dahl', 'Evans', 'Fischer', 'Garcia', 'Haddad', 'Ito',
              'Jensen', 'Kaya', 'Lopez', 'Moreau', 'Novak', 'Okafor', 'Patel', 'Reyes', 'Silva',
              'Tanaka', 'Weber'])[1 + id / 20 % 20],
       department_id,
       date '2016-01-04' + id * 7919 % 3600,
       38000 + id * 6151 % 70 * 1000
FROM people;

INSERT INTO resignations
SELECT id, date '2026-01-09' + id * 7907 % 350, reason, regretted
FROM people WHERE reason IS NOT NULL;
