CREATE TABLE reports (report_id TEXT, frequency TEXT);

SELECT report_id, frequency
FROM reports
WHERE frequency = 'Quarterly';
