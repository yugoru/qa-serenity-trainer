# Сертификаты

Сюда кладутся корневые сертификаты для провайдеров со своим удостоверяющим центром. Папка монтируется в контейнер knowledge (`/app/certs`), поэтому один и тот же путь работает и в Docker, и у triage на хосте.

## GigaChat

GigaChat использует сертификат НУЦ Минцифры (Russian Trusted Root CA). Без него запросы падают с ошибкой сертификата.

1. Скачай корневой сертификат по инструкции Сбера: https://developers.sber.ru/docs/ru/gigachat/certificates
2. Положи его сюда как `certs/russian_trusted_root_ca.pem` (формат PEM; если скачался `.cer` в DER - `openssl x509 -inform der -in файл.cer -out certs/russian_trusted_root_ca.pem`).
3. В `.env`: `GIGACHAT_CA_BUNDLE=certs/russian_trusted_root_ca.pem`
4. Проверка: `make llm-check`.

Только для отладки и на свой риск: `GIGACHAT_VERIFY_SSL=false` отключает проверку сертификата.

Файлы `*.pem`, `*.cer`, `*.crt` в git не попадают.
