"""Phase 2. Fetch hourly Open-Meteo archive data for each 0.25° weather cell (design.md §2, D2).

Caches one file per cell in data/raw/weather/, pauses 2 s between cells, never fetches a cached cell twice.
"""
