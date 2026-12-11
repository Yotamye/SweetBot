SET @sweetbot_user_ddl = IF(
    EXISTS (SELECT 1 FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = 'app_user'),
    'RENAME TABLE app_user TO `user`',
    'DO 0'
);
PREPARE sweetbot_user_ddl FROM @sweetbot_user_ddl;
EXECUTE sweetbot_user_ddl;
DEALLOCATE PREPARE sweetbot_user_ddl;
