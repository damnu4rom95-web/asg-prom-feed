# ASG → Prom.ua

Каждый день около 05:00 по Киеву GitHub Actions берёт прайс ASG по API, добавляет наценку,
оставляет запас по наличию и публикует YML-фид в ветку `feed`:

https://raw.githubusercontent.com/damnu4rom95-web/asg-prom-feed/feed/prom.yml

Эту ссылку указывают в Проме: Товари → Імпорт → за посиланням, с автооновленням.
Товары ASG в фиде имеют id и артикул `ASG-…`, группы «ASG / …».

Секреты (Settings → Secrets and variables → Actions → Secrets): `ASG_LOGIN`, `ASG_PASSWORD`, `ASG_SALT`.
Переменные (там же → Variables, необязательно): `MARKUP_PERCENT` (35), `MIN_MARGIN` (50 грн),
`MIN_STOCK` (1), `STOCK_RESERVE` (0), `ROUND_TO_9` (1), `MIN_PRICE` (500 грн, цена на Проме), `MAX_OFFERS` (9000).

Запустить вручную: Actions → «Фид ASG для Prom» → Run workflow.
