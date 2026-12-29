-- Runs after every Flyway migrate, so a changed password takes effect on the next start.
-- Lets sevak_app and sevak_agent log in with the passwords the app is configured with. For a role with no
-- password configured, this does nothing and whoever manages the database sets the login themselves.
--
-- Flyway doesn't replace placeholders inside dollar-quoted text such as a DO block, so each
-- password reaches the block through a setting, which is cleared straight after. It must not contain a quote (').
-- SET, not SELECT set_config(...): Flyway prints the rows a callback's SELECT returns, which put the
-- password in the application log on every start.
SET sevak.app_password = '${app_password}';
SET sevak.agent_password = '${agent_password}';

DO $do$
BEGIN
    IF current_setting('sevak.app_password') <> '' THEN
        EXECUTE format('ALTER ROLE sevak_app WITH LOGIN PASSWORD %L', current_setting('sevak.app_password'));
    END IF;
    IF current_setting('sevak.agent_password') <> '' THEN
        EXECUTE format('ALTER ROLE sevak_agent WITH LOGIN PASSWORD %L', current_setting('sevak.agent_password'));
    END IF;
END
$do$;

RESET sevak.app_password;
RESET sevak.agent_password;
