ffplay /dev/video0 > /dev/null 2>&1 &
# Sala (K1–K6): na żywo z ESP. K7 (sala konferencyjna): mapa stref + flagi z nagrania esp_workshop/data/pokaz z wideo w pętli.
# Wideo zaczyna się w 1,9 s nagrania CSI (znaczniki czasu iPhone'a i komputera); korekta: przyciski ±0,25 s w oknie mapy stref.
algorythmic/.venv/bin/python algorythmic/scan.py --panel \
  --mapa-csv esp_workshop/data/pokaz --mapa-wideo esp_workshop/IMG_3163_h264.mp4 --mapa-start 1.9
wait
