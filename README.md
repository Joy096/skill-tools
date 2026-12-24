# skill-tools

Скрипты для скиллов Claude. Здесь только код, без документов и личных данных.

## scan-to-clean-pdf

| Файл | Что делает |
|---|---|
| `scan.py` | Фото документа превращает в ровный чистый скан A4 (300 dpi, PDF и JPG). Готовый скан чистит. Текст не перенабирает, пиксели берёт из оригинала. |
| `digi.py` | Помощник оцифровки: вырезает печати и подписи со скана и сверяет набранную страницу с оригиналом. |
| `digi.md` | Инструкция к `digi.py`. |

### Что нужно

- Python 3 и библиотеки `cv2`, `numpy`, `scipy`, `Pillow`:

  ```
  python3 -m pip install opencv-python-headless numpy scipy Pillow
  ```

- Программа `pdftoppm` (пакет `poppler-utils`), чтобы читать PDF.

### Примеры

Фото в скан:

```
python3 scan-to-clean-pdf/scan.py фото.jpg -o "документ (скан)"
```

Чистка готового скана:

```
python3 scan-to-clean-pdf/scan.py скан.jpg -o "документ (чистка)" --flat
```

Вырезать печать (рамка в точках скана):

```
python3 scan-to-clean-pdf/digi.py cut скан.jpg 1200,2500,1800,3100 -o печать.png
```

Сверить набранную страницу с оригиналом:

```
python3 scan-to-clean-pdf/digi.py compare скан.jpg готово.pdf -o сверка
```

## sheet-music-to-dorico

Ноты для классической гитары в MusicXML для Dorico.

| Файл | Что делает |
|---|---|
| `dorico.py` | Собирает MusicXML из короткой записи нот, проверяет его и сравнивает с экспортом из Dorico. |
| `dorico.md` | Как записывать ноты для `dorico.py`. |
| `crops.py` | Режет фото или PDF нот на увеличенные строки. |
| `musicxml.md` | Что Dorico импортирует из MusicXML, а что нет. |
| `pamyatka.md` | Памятка по ручному вводу в Dorico. |

Нужны Python 3, `xmllint` (пакет `libxml2-utils`), для `crops.py` ещё `cv2`, `numpy` и `pdftoppm`, для просмотра `verovio` и `cairosvg`.
Сами ноты сюда не класть.
