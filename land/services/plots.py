"""Finding one plot in all_features (12.8 million rows) by its gut, village, taluka and district"""
from common.db import fetch_one

# Uses the index on (guts, villages, talukas, districts)
EXACT = """
    guts = TRIM(%(gut)s) AND villages = TRIM(%(village)s)
    AND talukas = TRIM(%(taluka)s) AND districts = TRIM(%(district)s)
"""
# Also finds names stored with spaces around them, but PostgreSQL reads the whole table for it (over 20 seconds)
TRIMMED = """
    TRIM(guts) = TRIM(%(gut)s) AND TRIM(villages) = TRIM(%(village)s)
    AND TRIM(talukas) = TRIM(%(taluka)s) AND TRIM(districts) = TRIM(%(district)s)
"""


def same_plot(gut: str, village: str, taluka: str, district: str) -> str:
    """The WHERE condition for this plot: the fast one when it finds the plot, otherwise the slow one"""
    found = fetch_one("bpmc", f"SELECT 1 AS found FROM public.all_features WHERE {EXACT} LIMIT 1",
                      {"gut": gut, "village": village, "taluka": taluka, "district": district})
    return EXACT if found else TRIMMED
