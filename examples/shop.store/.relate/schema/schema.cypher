CREATE FULLTEXT INDEX `value_words` FOR (n:`Value`) ON EACH [n.`text`] OPTIONS {indexConfig: {`fulltext.analyzer`: 'standard-no-stop-words',`fulltext.eventually_consistent`: false}};
CREATE CONSTRAINT `column_key` FOR (n:`Column`) REQUIRE (n.`key`) IS UNIQUE;
CREATE CONSTRAINT `source_id` FOR (n:`Source`) REQUIRE (n.`id`) IS UNIQUE;
CREATE CONSTRAINT `table_name` FOR (n:`Table`) REQUIRE (n.`name`) IS UNIQUE;
CREATE CONSTRAINT `value_text` FOR (n:`Value`) REQUIRE (n.`text`) IS UNIQUE;
