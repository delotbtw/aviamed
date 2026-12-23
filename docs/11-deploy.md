# 11. Развёртывание на сервере

Ubuntu 24.04, код в `/opt/aviamed`, сайт по адресу из `DOMAIN` в `.env`. Нужна A-запись домена на сервер (IPv6 не используется).

## Первая установка

На сервере (root):

1. Docker Engine и Compose из официального репозитория ([инструкция](https://docs.docker.com/engine/install/ubuntu/)), затем `apt-get install -y git make openssl`.
2. Файрвол, сначала разрешить SSH:
   ```bash
   ufw allow OpenSSH && ufw allow 80/tcp && ufw allow 443/tcp && ufw --force enable
   ```
3. Код. На своей машине: `git bundle create aviamed.bundle HEAD && scp aviamed.bundle root@<сервер>:/root/`. На сервере: `git clone /root/aviamed.bundle /opt/aviamed`.
4. Настройки и сертификат:
   ```bash
   cd /opt/aviamed
   deploy/server-init.sh <домен>
   deploy/cert.sh staging
   deploy/cert.sh issue
   deploy/cert.sh test-renew
   ```
5. Демо-данные (пароль вводит владелец): `deploy/seed-demo.sh`. Повторный запуск не меняет пароли уже созданных аккаунтов. Вернуть демо-данные к исходным (копия базы, затем всё стирается и создаётся заново, пароль вводится снова): `deploy/reset-demo.sh`.

Вход на просмотр без пароля (кнопки ролей на главной) включает `GUEST_VIEW=demo` в `.env`, `server-init.sh` ставит его сам. `GUEST_VIEW=off` убирает кнопки и сразу закрывает открытые так сеансы (после `docker compose up -d app`).

Пока сертификата нет, nginx отвечает только на проверку Let's Encrypt. Сертификат продлевает контейнер `certbot` (раз в 12 часов проверка), nginx перечитывает его раз в 6 часов без остановки.

## Каждый день

С машины владельца (другой сервер: `SERVER=user@host`):

| Команда | Что делает |
|---|---|
| `make deploy-update` | копия базы, затем выкатка текущего коммита |
| `make deploy-backup` | копия базы в `/var/backups/aviamed` на сервере |
| `make deploy-rollback` | версия и база, как до последнего обновления (спросит подтверждение) |
| `make deploy-reset-demo` | демо-данные на сервере заново, например перед показом |

На сервере: `deploy/restore.sh verify <файл>` проверяет копию, не трогая рабочую базу; `deploy/restore.sh <файл>` заменяет рабочую базу. Логи: `docker compose logs -f app nginx`.

`make reset` на сервере не запускать: удаляет базу и сертификаты.

Копии сами не создаются по расписанию и остаются на том же сервере: забирайте их к себе.

## Ключи

Скопируйте `/opt/aviamed/.env` с сервера и храните отдельно от копий базы:

```bash
scp root@<сервер>:/opt/aviamed/.env ~/aviamed-keys.env
```

Без `FIELD_ENCRYPTION_KEYS` и `FINGERPRINT_KEY` данные из копии восстановить нельзя. В копии базы ключей нет.

## Файрвол и порты

Docker публикует порты в обход `ufw`. Наружу порты открывает только nginx (80 и 443); добавлять `ports` другим сервисам нельзя. Проверять снаружи, например `nmap -Pn <сервер>`: должны быть только 22, 80, 443.

Агенты мониторинга хостинга (например zabbix на 10050) тоже закрыты файрволом: если нужны графики из панели хостера, откройте порт только для его адресов.
