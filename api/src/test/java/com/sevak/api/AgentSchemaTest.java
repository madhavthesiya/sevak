package com.sevak.api;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;

import com.sevak.api.admin.DemoResetService;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.List;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

/** What the support agent's own login can and can't do (V16). */
@Transactional(propagation = Propagation.NOT_SUPPORTED)
class AgentSchemaTest extends IntegrationTest {

    private static final String DENIED = "42501"; // insufficient_privilege, also raised for a policy violation

    @Value("${spring.flyway.placeholders.agent_password}")
    private String agentPassword;

    @Autowired
    private DemoResetService demoReset;

    private Connection agent;

    @BeforeEach
    void logInAsTheAgent() throws SQLException {
        agent = DriverManager.getConnection(POSTGRES.getJdbcUrl(), "sevak_agent", agentPassword);
    }

    @AfterEach
    void cleanUp() throws SQLException {
        agent.close();
        jdbc.update("DELETE FROM agent.conversations");
        jdbc.update("DELETE FROM agent.daily_usage");
    }

    private void run(String sql) throws SQLException {
        try (Statement statement = agent.createStatement()) {
            statement.execute(sql);
        }
    }

    private int count(String table) throws SQLException {
        try (Statement statement = agent.createStatement();
                var rows = statement.executeQuery("SELECT COUNT(*) FROM agent." + table)) {
            rows.next();
            return rows.getInt(1);
        }
    }

    private void assertDenied(String sql) {
        assertThatThrownBy(() -> run(sql))
                .as(sql)
                .isInstanceOfSatisfying(
                        SQLException.class, ex -> assertThat(ex.getSQLState()).isEqualTo(DENIED));
    }

    /** One conversation of customer 1's, with a message, a proposal and a step. */
    private void startConversation() throws SQLException {
        run("SET agent.user_id = '1'");
        run("INSERT INTO agent.conversations (user_id, model, prompt_version) VALUES (1, 'test', 'v1')");
        run("INSERT INTO agent.messages SELECT conversation_id, 0, 'user', '{}' FROM agent.conversations");
        run("INSERT INTO agent.proposed_actions"
                + " (conversation_id, position, kind, subject, arguments, card, expires_at)"
                + " SELECT conversation_id, 0, 'cancel', 'booking 1', '{}', '{}', now() + interval '5 minutes'"
                + " FROM agent.conversations");
        run("INSERT INTO agent.steps (conversation_id, kind, name, outcome, duration_ms)"
                + " SELECT conversation_id, 'tool', 'list_my_bookings', 'ok', 5 FROM agent.conversations");
    }

    @Test
    void theAgentCannotReachAnyTableOrFunctionOfTheApi() {
        List<String> tables = jdbc.queryForList(
                "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
                        + " WHERE n.nspname = 'sevak' AND c.relkind IN ('r', 'v', 'm')",
                String.class);
        assertThat(tables).hasSizeGreaterThan(30);
        for (String table : tables) {
            assertDenied("SELECT 1 FROM sevak." + table);
        }
        assertDenied("SELECT sevak.fn_reschedule_booking(1, now(), now())");
        assertDenied("SELECT * FROM sevak.fn_login_credentials('aarav.sharma@gmail.com')");
        assertDenied("SET ROLE sevak_app");
        assertDenied("CREATE TABLE agent.extra (id INT)");
    }

    @Test
    void theApiCannotReadTheChats() {
        for (String table : List.of("conversations", "messages", "proposed_actions", "steps", "daily_usage")) {
            assertThat(jdbc.queryForObject(
                            "SELECT has_schema_privilege('sevak_app', 'agent', 'USAGE')"
                                    + " OR has_table_privilege('sevak_app', ?, 'SELECT')",
                            Boolean.class,
                            "agent." + table))
                    .as(table)
                    .isFalse();
        }
    }

    @Test
    void aCustomerSeesOnlyTheirOwnChats() throws SQLException {
        startConversation();
        List<String> tables = List.of("conversations", "messages", "proposed_actions", "steps");
        for (String table : tables) {
            assertThat(count(table)).as(table).isEqualTo(1);
        }
        for (String someoneElse : List.of("2", "")) {
            run("SET agent.user_id = '" + someoneElse + "'");
            for (String table : tables) {
                assertThat(count(table))
                        .as(table + " for '" + someoneElse + "'")
                        .isZero();
            }
        }
        assertDenied("INSERT INTO agent.conversations (user_id, model, prompt_version) VALUES (1, 'test', 'v1')");
    }

    @Test
    void historyCannotBeRewrittenAndAProposalCannotChange() throws SQLException {
        startConversation();
        assertDenied("UPDATE agent.messages SET content = '{\"forged\": true}'");
        assertDenied("DELETE FROM agent.messages");
        assertDenied("UPDATE agent.steps SET outcome = 'ok'");
        assertDenied("UPDATE agent.proposed_actions SET arguments = '{\"bookingId\": 2}'");
        assertDenied("UPDATE agent.proposed_actions SET card = '{}'");
        assertDenied("UPDATE agent.proposed_actions SET expires_at = now() + interval '1 day'");
        assertDenied("UPDATE agent.conversations SET user_id = 2");
        run("UPDATE agent.proposed_actions SET state = 'executing', executing_since = now()");
    }

    @Test
    void theDemoResetEmptiesTheChatsButKeepsTheDaysUsage() throws SQLException {
        startConversation();
        run("INSERT INTO agent.daily_usage VALUES (CURRENT_DATE, 'test', 3, 100)");

        demoReset.reset();

        assertThat(jdbc.queryForObject("SELECT COUNT(*) FROM agent.conversations", Integer.class))
                .isZero();
        assertThat(jdbc.queryForObject("SELECT COUNT(*) FROM agent.messages", Integer.class))
                .isZero();
        assertThat(jdbc.queryForObject("SELECT requests FROM agent.daily_usage", Integer.class))
                .isEqualTo(3);
    }
}
