package com.sevak.api;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.header;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.context.TestPropertySource;

@TestPropertySource(properties = {"sevak.rate-limit.strict-per-minute=2", "sevak.rate-limit.agent-secret=agent-test"})
class RateLimitTest extends IntegrationTest {

    private org.springframework.test.web.servlet.ResultActions attemptLogin() throws Exception {
        return mvc.perform(post("/api/v1/auth/login")
                .contentType(MediaType.APPLICATION_JSON)
                .content("{\"email\":\"nobody@example.com\",\"password\":\"whatever\"}"));
    }

    /** An empty booking: 422 or 400 once past the limit, and it counts towards the strict one. */
    private int attemptBooking(String token, String agentSecret, String address) throws Exception {
        return mvc.perform(post("/api/v1/bookings")
                        .with(request -> {
                            request.setRemoteAddr(address);
                            return request;
                        })
                        .header(AUTH, token)
                        .header("X-Sevak-Agent", agentSecret)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{}"))
                .andReturn()
                .getResponse()
                .getStatus();
    }

    @Test
    void theSupportAgentsCustomersEachHaveTheirOwnLimit() throws Exception {
        for (String token : new String[] {customer(1), customer(2)}) {
            assertThat(attemptBooking(token, "agent-test", "10.0.0.1")).isEqualTo(400);
            assertThat(attemptBooking(token, "agent-test", "10.0.0.1")).isEqualTo(400);
            assertThat(attemptBooking(token, "agent-test", "10.0.0.1")).isEqualTo(429);
        }
    }

    @Test
    void aWrongAgentSecretStillCountsPerAddress() throws Exception {
        assertThat(attemptBooking(customer(1), "guess", "10.0.0.2")).isEqualTo(400);
        assertThat(attemptBooking(customer(2), "guess", "10.0.0.2")).isEqualTo(400);
        assertThat(attemptBooking(customer(3), "guess", "10.0.0.2")).isEqualTo(429);
    }

    @Test
    void tooManyLoginsAreBlockedButBrowsingStillWorks() throws Exception {
        attemptLogin().andExpect(status().isUnauthorized());
        attemptLogin().andExpect(status().isUnauthorized());

        attemptLogin()
                .andExpect(status().isTooManyRequests())
                .andExpect(header().exists("Retry-After"))
                .andExpect(jsonPath("$.type").value("urn:sevak:error:rate-limited"));

        mvc.perform(get("/api/v1/services")).andExpect(status().isOk());
    }
}
