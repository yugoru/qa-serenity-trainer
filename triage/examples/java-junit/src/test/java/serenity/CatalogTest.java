package serenity;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.net.http.HttpResponse;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Test;

class CatalogTest {

    @Test
    @DisplayName("Каталог: список товаров - ответ 200")
    void productListReturns200() throws Exception {
        HttpResponse<String> response = Api.get(Api.BASE_URL, "/catalog/products");
        assertEquals(200, response.statusCode());
    }

    @Test
    @DisplayName("Карточка товара: есть поле name")
    void productCardHasNameField() throws Exception {
        HttpResponse<String> response = Api.get(Api.BASE_URL, "/catalog/products/SR-1001");
        assertEquals(200, response.statusCode());
        assertTrue(response.body().contains("\"name\""),
                "в карточке товара нет поля name: " + response.body());
    }

    @Test
    @DisplayName("Варианты доставки: справочник доступен")
    void deliveryOptionsAvailable() throws Exception {
        // Адрес стенда доставки из старого окружения
        HttpResponse<String> response = Api.get("http://localhost:1", "/delivery/options");
        assertEquals(200, response.statusCode());
    }
}
