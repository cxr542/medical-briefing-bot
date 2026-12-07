import copy
import json
import os
from pathlib import Path
import resource
import unittest

from collector_keyword_boundary import KeywordBoundaryClient
from collector_keyword_enrichment import enrich_saved_article
from keyword_boundary_contract import Morph, boundary_decision, lexical_tokens, parse_decisions

FIXTURE = json.loads((Path(__file__).parent / "fixtures/keyword_boundary_challenge.json").read_text())


class GuardTests(unittest.TestCase):
    def test_frozen_38_gold_contract_without_loading_model(self):
        self.assertEqual(len(FIXTURE), 38)
        for row in FIXTURE:
            with self.subTest(token=row["token"]):
                parts = [Morph(**part) for part in row["morphology"]]
                result = boundary_decision(row["token"], parts)
                expected = row["token"] if row["gold"]["label"] == "AMBIGUOUS" else row["gold"]["normalized"]
                self.assertEqual(result["normalized"], expected)
                self.assertEqual(result["decision"], row["decision"])

    def test_unicode_lexical_pool_preserves_connectors_and_nfkc(self):
        self.assertEqual(lexical_tokens("[환자안전] ＡＩ의 GLP-1 COVID-19 환자안전"),
                         ["환자안전", "AI의", "GLP-1", "COVID-19"])

    def test_stored_and_excluded_records_never_enter_kiwi_path(self):
        client = KeywordBoundaryClient(["must-not-spawn"])
        for keywords in ("[질병군], 별도보상, 코드목록", ["GLP-1"], "null", {"unexpected": True}):
            row = {"title": "간호사는", "url": "https://example.test/a", "status": "UPDATE", "keywords": keywords}
            original = copy.deepcopy(row)
            enrich_saved_article(row, client, lambda *_: self.fail("must not write"))
            self.assertEqual(row, original)
        for source in ("데일리메디", "국가법령정보센터", "보건복지부 법령"):
            enrich_saved_article({"title": "간호사는", "url": "https://example.test/a", "status": "NEW", "keywords": None, "source": source},
                                 client, lambda *_: self.fail("must not write"))
        self.assertEqual(client.starts, 0)

    def test_contraction_with_zero_positions_keeps_token_and_parses(self):
        # Kiwi는 축약형의 형태소 위치를 모두 0으로 보고한다('땐' = '때' + 'ᆫ').
        # 예전에는 접두사가 비어 NORMALIZE_NOUN 계약을 어겼고, 그 응답 한 건이
        # malformed(invalid_schema)로 처리돼 두 번이면 분석기가 꺼졌다.
        cases = {
            "땐": [Morph("때", "NNG", 0, 1), Morph("ᆫ", "JX", 0, 1)],
            "내": [Morph("나", "NP", 0, 1), Morph("의", "JKG", 0, 1)],
            "전": [Morph("저", "NP", 0, 1), Morph("ᆫ", "JX", 0, 1)],
        }
        for token, parts in cases.items():
            with self.subTest(token=token):
                decision = boundary_decision(token, parts)
                self.assertEqual((decision["decision"], decision["normalized"]), ("KEEP", token))
                self.assertEqual(parse_decisions([decision], [token]), [decision])

    def test_unavailable_child_keeps_article_and_original_keywords(self):
        client = KeywordBoundaryClient(["nonexistent-keyword-child"])
        self.addCleanup(client.close)
        row = {"title": "간호사는", "url": "https://example.test/a", "status": "NEW", "keywords": None}
        original = copy.deepcopy(row)
        writes = []
        enrich_saved_article(row, client, lambda *values: writes.append(values))
        self.assertEqual(row, original)
        self.assertEqual(writes, [])


@unittest.skipUnless(os.environ.get("KIWI_NATIVE_SMOKE") == "1", "optional pinned native smoke")
class NativeSmokeTests(unittest.TestCase):
    def test_actual_child_frozen_gold_and_memory_observation(self):
        client = KeywordBoundaryClient()
        self.addCleanup(client.close)
        for row in FIXTURE:
            with self.subTest(token=row["token"]):
                result = client.analyze_title(row["token"])
                self.assertIsNotNone(result)
                self.assertEqual(result["decisions"][0]["decision"], row["decision"])
                self.assertEqual(result["decisions"][0]["normalized"], row["normalized"])
        self.assertEqual(client.starts, 1)
        if Path("/proc").exists():
            status = Path(f"/proc/{client.process.pid}/status").read_text()
            rss = next(line for line in status.splitlines() if line.startswith("VmRSS:"))
            print(f"Kiwi child memory observed: {rss}; parent peak KiB={resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}")

    def test_contraction_titles_keep_the_analyzer_enabled(self):
        client = KeywordBoundaryClient()
        self.addCleanup(client.close)
        for title in ("건강보험 적용 땐 내년부터", "의료기기 허가 전 제도", "병원 건 전국 실태"):
            with self.subTest(title=title):
                metadata = client.analyze_title(title)
                self.assertIsNotNone(metadata)
        self.assertEqual((client.failures, client.disabled), (0, False))


if __name__ == "__main__":
    unittest.main()
