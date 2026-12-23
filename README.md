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
