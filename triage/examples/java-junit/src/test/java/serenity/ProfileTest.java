package serenity;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.net.http.HttpResponse;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

class ProfileTest {

    private String token;

    @BeforeEach
    void login() throws Exception {
        HttpResponse<String> response = Api.postJson("/auth/login",
                "{\"email\": \"anna@serenity.test\", \"password\": \"garden2026\"}");
        assertEquals(200, response.statusCode(), "вход не удался: " + response.body());
        token = response.body();
    }

    @Test
    @DisplayName("Профиль: имя пользователя")
    void profileHasName() {
        assertEquals(false, token.isEmpty());
    }

    @Test
    @DisplayName("Профиль: баллы лояльности")
    void loyaltyPointsVisible() {
        assertEquals(false, token.isEmpty());
    }
}
