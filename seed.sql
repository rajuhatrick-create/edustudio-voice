INSERT OR IGNORE INTO boards(id,name) VALUES
 ('cbse','CBSE'),('icse_isc','ICSE / ISC'),('tn_state','Tamil Nadu State Board');
INSERT OR IGNORE INTO classes(board_id,class_number) SELECT id,n FROM boards CROSS JOIN
 (SELECT 1 n UNION SELECT 2 UNION SELECT 3 UNION SELECT 4 UNION SELECT 5 UNION SELECT 6 UNION SELECT 7 UNION SELECT 8 UNION SELECT 9 UNION SELECT 10 UNION SELECT 11 UNION SELECT 12);

-- Development sample only. Validate every title/order against the official syllabus before use.
INSERT OR IGNORE INTO subjects(id,board_id,class_number,name) VALUES
 (1,'cbse',12,'Physics'),(2,'cbse',12,'Chemistry'),(3,'cbse',12,'Mathematics'),(4,'cbse',12,'Biology'),
 (5,'cbse',12,'English'),(6,'cbse',12,'Computer Science'),(7,'cbse',12,'Accountancy'),(8,'cbse',12,'Business Studies'),(9,'cbse',12,'Economics');
INSERT OR IGNORE INTO chapters(id,subject_id,chapter_number,title) VALUES
 (1,1,1,'Electric Charges and Fields'),(2,1,2,'Electrostatic Potential and Capacitance'),
 (3,2,1,'Solutions'),(4,2,2,'Electrochemistry'),(5,2,3,'Chemical Kinetics'),
 (6,3,1,'Relations and Functions'),(7,3,2,'Inverse Trigonometric Functions'),
 (8,4,1,'Sexual Reproduction in Flowering Plants'),(9,4,2,'Human Reproduction'),
 (10,5,1,'Flamingo: The Last Lesson'),(11,6,1,'Python Programming Fundamentals'),
 (12,7,1,'Accounting for Partnership Firms'),(13,8,1,'Nature and Significance of Management'),
 (14,9,1,'Introduction to Macroeconomics');
