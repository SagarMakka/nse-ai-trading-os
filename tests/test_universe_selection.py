import unittest

from nse_v2.universe_selection import deterministic_rank, replace_failed_intraday, select_with_sector_cap


def candidate(symbol, sector, metric, history=True, liquidity=True, instrument=True):
    return {
        "symbol": symbol,
        "sector": sector,
        "liquidity_metric": metric,
        "history_eligible": history,
        "liquidity_eligible": liquidity,
        "instrument_eligible": instrument,
    }


class UniverseSelectionTests(unittest.TestCase):
    def test_ranking_is_metric_descending_then_symbol(self):
        ranked = deterministic_rank([candidate("BBB", "A", 100), candidate("AAA", "A", 100), candidate("CCC", "A", 90)])
        self.assertEqual([row["symbol"] for row in ranked], ["AAA", "BBB", "CCC"])

    def test_sector_cap_is_hard_and_deterministic(self):
        selected, excluded = select_with_sector_cap([
            candidate("AAA", "BANKS", 300), candidate("BBB", "BANKS", 200), candidate("CCC", "BANKS", 100), candidate("DDD", "TECH", 90)
        ], target_size=3, sector_cap=2)
        self.assertEqual([row["symbol"] for row in selected], ["AAA", "BBB", "DDD"])
        self.assertEqual(excluded[0]["exclusion_reason"], "SECTOR_CAP")

    def test_failed_intraday_candidate_uses_next_ranked_replacement(self):
        selected, excluded = select_with_sector_cap([
            candidate("AAA", "BANKS", 300), candidate("BBB", "TECH", 200), candidate("CCC", "TECH", 100)
        ], target_size=2, sector_cap=2)
        replaced, unresolved = replace_failed_intraday(selected, excluded + [candidate("CCC", "TECH", 100)], {"AAA"}, sector_cap=2)
        self.assertEqual([row["symbol"] for row in replaced], ["BBB", "CCC"])
        self.assertEqual(unresolved, [])


if __name__ == "__main__":
    unittest.main()
