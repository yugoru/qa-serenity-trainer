# Триаж прогона

Красных тестов: **4**, причин после группировки: **3**

Отчёт: `examples/reports/java-allure-results` (allure), модель: gemma4:12b, из кэша: 0

## продукт - причин: 1

### INC-2af0ed71: Ответ API не содержит обязательного поля 'name', которое ожидается в карточке товара согласно логике теста.
- тесты (1): serenity.CatalogTest.productCardHasNameField
- уверенность: 1.00
- улики: AssertionFailedError: в карточке товара нет поля name: {"id":"SR-1001","title":"Перчатки садовые хлопковые","category":"Сад","description":"Хлопковые перчатки с латексным покрытием ладони.","price":100.0,"discount_price":null,"in_stock":true,"bulky":false,"reviews":[]} ==> expected: <true> but was: <false>
- действие: Проверить логику формирования JSON в сервисе каталога и убедиться, что поле 'name' включено в ответ для эндпоинта /catalog/products/{product_id}.

## код_автотеста - причин: 1

### INC-c38eb238: Тест использует учетные данные (email/password), которые не являются валидными для текущего окружения или были изменены, что приводит к ожидаемому по контракту ответу 401 вместо 200.
- тесты (2): serenity.ProfileTest.loyaltyPointsVisible, serenity.ProfileTest.profileHasName
- уверенность: 1.00
- улики: В методе @BeforeEach login() отправляется JSON {"email": "anna@serenity.test", "password": "garden2026"}, который возвращает 401 INVALID_CREDENTIALS. Контракт подтверждает, что 401 - это корректный ответ при неверных данных.
- действие: Обновить тестовые данные (email/password) в методе login() на актуальные валидные учетные данные.

## инфраструктура - причин: 1

### INC-270f3ebd: Невозможно установить соединение с целевым хостом (ConnectException).
- тесты (1): serenity.CatalogTest.deliveryOptionsAvailable
- уверенность: 1.00
- улики: java.net.ConnectException при попытке обращения к http://localhost:1. Трейсбек указывает на ошибку на уровне сетевого стека (PlainHttpConnection.connectAsync).
- действие: Проверить доступность сервиса по адресу localhost:1. Вероятно, сервис не запущен или порт закрыт.
