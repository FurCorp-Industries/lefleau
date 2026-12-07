import unittest

from utils.draftbot_import import DraftBotImportError, parse_draftbot_levels_page, parse_mapping, parse_xp_import


class DraftBotImportTests(unittest.TestCase):
    def test_csv_merges_duplicates_without_regression(self):
        preview = parse_xp_import(
            "discord_id,xp,level\n123456789012345,20,2\n123456789012345,10,3\n",
            "draftbot.csv",
        )
        self.assertEqual(preview.duplicates, 1)
        self.assertEqual(preview.records[0].xp, 20)
        self.assertEqual(preview.records[0].level, 3)

    def test_json_uses_mapping_for_external_ids(self):
        mapping = parse_mapping("draftbot_id,discord_id\na,123456789012345\n", "mapping.csv")
        preview = parse_xp_import('[{"draftbot_id":"a","experience":42,"niveau":4}]', "export.json", mapping)
        self.assertEqual(preview.mapped_rows, 1)
        self.assertEqual(preview.records[0].user_id, 123456789012345)

    def test_rejects_unmapped_external_identifier(self):
        with self.assertRaises(DraftBotImportError):
            parse_xp_import("draftbot_id,xp\na,10\n", "draftbot.csv")

    def test_public_draftbot_page_reads_discord_id_level_and_total_xp(self):
        preview = parse_draftbot_levels_page(
            '<div data-user="123456789012345"><span>1</span><span>52</span><span>303,3 k Total</span><span>4,1 k Actuel</span></div>'
        )
        self.assertEqual((preview.records[0].user_id, preview.records[0].level, preview.records[0].xp), (123456789012345, 52, 303_300))
