"""Tests for checking and using the split the librarian approves.

Run from band_pdf_manager/:  python -m unittest discover -s tests -p "test_*.py"
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src", "endpoints"))

import splits  # noqa: E402


def seg(name, first, last, skip=False, folder=None):
    return {"name": name, "first": first, "last": last, "skip": skip, "folder": folder}


class CleanNameTest(unittest.TestCase):
    def test_whitespace_collapsed_and_trimmed(self):
        self.assertEqual(splits.clean_name("  Trumpet \t  1\n"), "Trumpet 1")

    def test_allowed_punctuation_kept(self):
        self.assertEqual(splits.clean_name("Horn in F (2nd & 4th), Cue's #3 - opt."),
                         "Horn in F (2nd & 4th), Cue's #3 - opt.")

    def test_other_characters_removed(self):
        self.assertEqual(splits.clean_name('Tuba/Euph: "solo"*?<>|_\\'), "TubaEuph solo")
        self.assertEqual(splits.clean_name("Flute / Piccolo"), "Flute Piccolo")

    def test_letters_from_other_languages_kept(self):
        self.assertEqual(splits.clean_name("Cor anglais – Hautbois d’amour"), "Cor anglais Hautbois damour")
        self.assertEqual(splits.clean_name("Flûte"), "Flûte")

    def test_accents_typed_as_two_characters_are_joined(self):
        decomposed = "Flu" + chr(0x302) + "te"  # u followed by a combining circumflex
        self.assertEqual(splits.clean_name(decomposed), "Fl" + chr(0xFB) + "te")
        self.assertEqual(splits.clean_name("x" + chr(0x302)), "x")  # no single character for this: dropped

    def test_capped_at_80_characters(self):
        self.assertEqual(len(splits.clean_name("x" * 200)), 80)
        self.assertEqual(splits.clean_name("a" * 79 + " b"), "a" * 79)

    def test_not_a_string(self):
        self.assertEqual(splits.clean_name(None), "")
        self.assertEqual(splits.clean_name(7), "")

    def test_name_key_ignores_case_and_ends(self):
        self.assertEqual(splits.name_key(" TRUMPET  1 "), splits.name_key("trumpet 1"))


class ValidateSplitTest(unittest.TestCase):
    def check(self, segments, page_count=6):
        return splits.validate_split({"segments": segments}, page_count)

    def messages(self, segments, page_count=6):
        cleaned, problems = self.check(segments, page_count)
        self.assertIsNone(cleaned)
        return [(p["segment"], p["message"]) for p in problems]

    def test_valid_split_is_cleaned(self):
        cleaned, problems = self.check([seg("Cover", 1, 1, True), seg("  Tuba ", 2, 5), seg("Horn", 6, 6)])
        self.assertEqual(problems, [])
        self.assertEqual(cleaned, [seg("Cover", 1, 1, True), seg("Tuba", 2, 5), seg("Horn", 6, 6)])

    def test_skip_defaults_to_false_and_skipped_parts_need_no_name(self):
        cleaned, problems = splits.validate_split(
            {"segments": [{"first": 1, "last": 1, "skip": True}, {"name": "Tuba", "first": 2, "last": 6}]}, 6)
        self.assertEqual(problems, [])
        self.assertEqual(cleaned, [seg("", 1, 1, True), seg("Tuba", 2, 6)])

    def test_folder_is_cleaned_and_empty_means_the_usual_one(self):
        cleaned, problems = self.check([seg("Tuba", 1, 2, folder="  Low   Brass "), seg("Horn", 3, 4, folder=" ?? "),
                                        {"name": "Flute", "first": 5, "last": 6}])
        self.assertEqual(problems, [])
        self.assertEqual(cleaned, [seg("Tuba", 1, 2, folder="Low Brass"), seg("Horn", 3, 4), seg("Flute", 5, 6)])

    def test_folder_must_be_a_name(self):
        self.assertEqual(self.messages([seg("Tuba", 1, 6, folder=["Brass"])]),
                         [(0, "'folder' must be a folder name, or null for the usual folder.")])

    def test_gap(self):
        self.assertEqual(self.messages([seg("Tuba", 1, 2), seg("Horn", 5, 6)]),
                         [(1, "Pages 3–4 are not in any part.")])
        self.assertEqual(self.messages([seg("Tuba", 1, 2), seg("Horn", 4, 6)]),
                         [(1, "Page 3 is not in any part.")])

    def test_must_start_at_page_1(self):
        self.assertEqual(self.messages([seg("Tuba", 2, 6)]), [(0, "Page 1 is not in any part.")])

    def test_overlap(self):
        self.assertEqual(self.messages([seg("Tuba", 1, 3), seg("Horn", 3, 6)]),
                         [(1, "This part starts at page 3, which is already in the part before it.")])

    def test_empty_segment(self):
        problems = self.messages([seg("Tuba", 1, 3), seg("Horn", 4, 3), seg("Flute", 4, 6)])
        self.assertEqual(problems, [(1, "This part must cover at least one page.")])

    def test_must_end_at_last_page(self):
        self.assertEqual(self.messages([seg("Tuba", 1, 5)]),
                         [(0, "The last part must end at page 6, the last page of the score.")])

    def test_past_the_last_page(self):
        self.assertEqual(self.messages([seg("Tuba", 1, 7)]),
                         [(0, "This part ends at page 7, but the score has 6 pages.")])

    def test_saved_part_needs_a_name(self):
        self.assertEqual(self.messages([seg("Tuba", 1, 3), seg("  ?? ", 4, 6)]),
                         [(1, "Give this part a name, or choose not to save its pages.")])

    def test_one_problem_per_part_is_reported_with_its_index(self):
        problems = self.messages([seg("", 1, 2), seg("Horn", 4, 6)])
        self.assertEqual([index for index, _ in problems], [0, 1])

    def test_at_least_one_part_saved(self):
        self.assertEqual(self.messages([seg("Cover", 1, 6, True)]), [(None, "Choose at least one part to save.")])

    def test_bad_shapes(self):
        for body in [None, [], {}, {"segments": "x"}, {"segments": []}]:
            cleaned, problems = splits.validate_split(body, 6)
            self.assertIsNone(cleaned, body)
            self.assertEqual(problems[0]["segment"], None, body)
        for bad in ["x", {"name": "Tuba", "first": "1", "last": 6}, {"name": "Tuba", "first": True, "last": 6},
                    {"name": "Tuba", "first": 1.0, "last": 6}, {"name": "Tuba", "first": 1, "last": 6, "skip": "no"}]:
            cleaned, problems = splits.validate_split({"segments": [bad]}, 6)
            self.assertIsNone(cleaned, bad)
            self.assertEqual(problems[0]["segment"], 0, bad)


class CleanTitleTest(unittest.TestCase):
    def test_whitespace_is_tidied_and_other_characters_kept(self):
        self.assertEqual(splits.clean_title("  What's  Up?\n(Op. 5/2) "), "What's Up? (Op. 5/2)")

    def test_titles_that_cannot_be_used(self):
        for bad in ("", "  \t", "x" * (splits.TITLE_MAX + 1), None, 5, ["Carol"]):
            self.assertIsNone(splits.clean_title(bad), bad)


class DriveFoldersTest(unittest.TestCase):
    def folders(self, segments):
        return list(zip([name for name, _ in splits.split_to_files(segments)], splits.drive_folders(segments)))

    def test_usual_folders_without_a_choice(self):
        self.assertEqual(self.folders([seg("Trumpet 1", 1, 1), seg("Trumpet 2", 2, 2), seg("Flute", 3, 3)]),
                         [("Trumpet 1", "Trumpet"), ("Trumpet 2", "Trumpet"), ("Flute", None)])

    def test_chosen_folder_wins(self):
        self.assertEqual(
            self.folders([seg("Flute", 1, 1, folder="Woodwinds"), seg("Trumpet 1", 2, 2),
                          seg("Trumpet 2", 3, 3, folder="Solo")]),
            [("Flute", "Woodwinds"), ("Trumpet 1", "Trumpet"), ("Trumpet 2", "Solo")])

    def test_folders_matching_ignoring_case_are_one_with_the_first_spelling(self):
        self.assertEqual(
            self.folders([seg("Flute", 1, 1, folder="Woodwinds"), seg("Oboe", 2, 2, folder="woodwinds"),
                          seg("Horn 1", 3, 3), seg("Horn 2", 4, 4), seg("Mellophone", 5, 5, folder="HORN")]),
            [("Flute", "Woodwinds"), ("Oboe", "Woodwinds"), ("Horn 1", "Horn"), ("Horn 2", "Horn"),
             ("Mellophone", "Horn")])

    def test_first_choice_for_a_file_of_several_parts_and_skipped_parts_ignored(self):
        self.assertEqual(
            self.folders([seg("Flute", 1, 1), seg("flute", 2, 2, folder="A"), seg("Flute", 3, 3, folder="B"),
                          seg("Oboe", 4, 4, True, "C"), seg("Oboe", 5, 5)]),
            [("Flute", "A"), ("Oboe", None)])

    def test_a_folder_for_each_section(self):
        names = ["Conductor", "Piccolo", "Flute 1", "Oboe", "Bass Clarinet", "Alto Saxophone 1", "Cornet", "Trumpet 2",
                 "Horn in E♭", "Trombone 1 & 2", "Euphonium T.C.", "Tuba", "Electric Bass", "Snare Drum", "Mallets",
                 "Kazoo 1", "Kazoo 2"]
        self.assertEqual(splits.section_folders(names), [
            None, "Flutes", "Flutes", "Double Reeds", "Clarinets", "Saxophones", "Trumpets", "Trumpets", "Horns",
            "Low Brass", "Low Brass", "Low Brass", "Rhythm Section", "Percussion", "Mallets", "Kazoo", "Kazoo"])
        segments = [seg(name, i, i) for i, name in enumerate(["Flute", "Trumpet 1", "Tuba"], 1)]
        segments[0]["folder"] = "low brass"
        self.assertEqual(splits.drive_folders(segments, sections=True), ["low brass", "Trumpets", "low brass"])
        self.assertEqual(splits.split_folders({"segments": segments, "flat": True, "sections": True}), [None] * 3)
        self.assertEqual(splits.split_folders({"segments": segments}), ["low brass", None, None])

    def test_every_instrument_has_a_section(self):
        import part_names
        self.assertEqual([i.name for i in part_names.INSTRUMENTS if not i.section], [])

    def test_flat_puts_no_file_in_a_folder(self):
        segments = [seg("Flute", 1, 1, folder="Woodwinds"), seg("Trumpet 1", 2, 2), seg("Trumpet 2", 3, 3),
                    seg("Cover", 4, 4, True)]
        self.assertEqual(splits.drive_folders(segments, flat=True), [None, None, None])

    def test_splits_saved_before_folders_could_be_chosen(self):
        old = [{"name": "Flute", "first": 1, "last": 1, "skip": False}]
        self.assertEqual(splits.drive_folders(old), [None])


class SplitToFilesTest(unittest.TestCase):
    def test_one_file_per_segment_with_zero_based_pages(self):
        self.assertEqual(splits.split_to_files([seg("Flute", 1, 2), seg("Tuba", 3, 3)]),
                         [("Flute", [0, 1]), ("Tuba", [2])])

    def test_skipped_segments_dropped(self):
        self.assertEqual(splits.split_to_files([seg("Cover", 1, 1, True), seg("Tuba", 2, 3)]),
                         [("Tuba", [1, 2])])

    def test_same_name_joined_in_page_order(self):
        files = splits.split_to_files([seg("Trumpet 1", 1, 2), seg("Horn", 3, 3), seg(" trumpet  1", 4, 5)])
        self.assertEqual(files, [("Trumpet 1", [0, 1, 3, 4]), ("Horn", [2])])

    def test_names_join_by_lower_case_like_the_browser_preview(self):
        files = splits.split_to_files([seg("Stra" + chr(0xDF) + "e", 1, 1), seg("STRASSE", 2, 2)])
        self.assertEqual(len(files), 2)

    def test_skipped_segment_does_not_join_a_saved_one(self):
        files = splits.split_to_files([seg("Tuba", 1, 1), seg("Tuba", 2, 2, True), seg("Tuba", 3, 3)])
        self.assertEqual(files, [("Tuba", [0, 2])])

    def test_numbered_parts_stay_separate(self):
        files = splits.split_to_files([seg("Trumpet 1", 1, 1), seg("Trumpet 2", 2, 2), seg("Trumpet 3", 3, 3)])
        self.assertEqual([name for name, _ in files], ["Trumpet 1", "Trumpet 2", "Trumpet 3"])

    def test_unnumbered_part_beside_numbered_ones_gets_a_number(self):
        files = splits.split_to_files([seg("Trumpet", 1, 1), seg("Trumpet 2", 2, 2), seg("Tuba", 3, 3),
                                       seg("trumpet", 4, 4)])
        self.assertEqual(files, [("Trumpet 1", [0, 3]), ("Trumpet 2", [1]), ("Tuba", [2])])

    def test_skipped_part_does_not_make_an_instrument_need_numbers(self):
        files = splits.split_to_files([seg("Trumpet", 1, 1), seg("Trumpet 2", 2, 2, True)])
        self.assertEqual(files, [("Trumpet", [0])])


class NumberPartsTest(unittest.TestCase):
    def test_instrument_of(self):
        self.assertEqual(splits.instrument_of("Trumpet 2"), ("Trumpet", [2]))
        self.assertEqual(splits.instrument_of("Horn in F 12"), ("Horn in F", [12]))
        self.assertEqual(splits.instrument_of("Tuba"), ("Tuba", None))
        self.assertEqual(splits.instrument_of("Suite 2019"), ("Suite 2019", None))  # not a part number
        self.assertEqual(splits.instrument_of("2"), ("2", None))

    def test_single_parts_are_left_alone(self):
        self.assertEqual(splits.number_parts(["Flute", "Tuba", "Horn 2"]), ["Flute", "Tuba", "Horn 2"])

    def test_the_part_without_a_number_gets_the_lowest_free_one(self):
        self.assertEqual(splits.number_parts(["Trumpet", "Trumpet 2"]), ["Trumpet 1", "Trumpet 2"])
        self.assertEqual(splits.number_parts(["Trumpet 1", "Trumpet", "Trumpet 3"]),
                         ["Trumpet 1", "Trumpet 2", "Trumpet 3"])
        self.assertEqual(splits.number_parts(["Horn 1", "Horn 2", "Horn"]), ["Horn 1", "Horn 2", "Horn 3"])

    def test_instruments_match_ignoring_case(self):
        self.assertEqual(splits.number_parts(["clarinet", "Clarinet 2"]), ["clarinet 1", "Clarinet 2"])

    def test_names_that_only_start_alike_are_different_instruments(self):
        self.assertEqual(splits.number_parts(["Clarinet", "Bass Clarinet 2"]), ["Clarinet", "Bass Clarinet 2"])

    def test_folders_only_for_instruments_with_several_parts(self):
        self.assertEqual(splits.instrument_folders(["Trumpet 1", "Flute", "trumpet 2", "Horn 2"]),
                         ["Trumpet", None, "Trumpet", None])
        self.assertEqual(splits.instrument_folders([]), [])

    def test_shared_and_solo_parts_go_in_their_instruments_folder(self):
        self.assertEqual(splits.instrument_folders(["Horn 1", "Horn 2", "Horn 3 & 4"]), ["Horn"] * 3)
        self.assertEqual(splits.instrument_folders(["Trombone 1 & 2", "Trombone 3"]), ["Trombone"] * 2)
        self.assertEqual(splits.instrument_folders(["Clarinet Solo", "Clarinet 1"]), ["Clarinet"] * 2)

    def test_parts_in_different_keys_share_their_instruments_folder(self):
        self.assertEqual(splits.instrument_folders(["Horn in F 1", "Horn in F 2", "Horn in E♭", "Tuba"]),
                         ["Horn", "Horn", "Horn", None])
        # however the librarian writes the key
        self.assertEqual(splits.instrument_folders(["Horn in Eb", "Horn in F"]), ["Horn", "Horn"])
        self.assertEqual(splits.instrument_folders(["Eb Clarinet", "Clarinet 1"]), ["Clarinet", "Clarinet"])

    def test_treble_and_bass_clef_parts_share_their_instruments_folder(self):
        self.assertEqual(splits.instrument_folders(["Euphonium T.C.", "Euphonium B.C.", "Tuba"]),
                         ["Euphonium", "Euphonium", None])

    def test_bass_clarinet_is_not_in_the_clarinet_folder(self):
        self.assertEqual(splits.instrument_folders(["Clarinet 1", "Clarinet 2", "Bass Clarinet"]),
                         ["Clarinet", "Clarinet", None])

    def test_parts_in_another_key_or_clef_are_numbered_on_their_own(self):
        self.assertEqual(splits.number_parts(["Horn in F", "Horn in F 2", "Horn in E♭"]),
                         ["Horn in F 1", "Horn in F 2", "Horn in E♭"])
        self.assertEqual(splits.number_parts(["Euphonium T.C.", "Euphonium B.C."]),
                         ["Euphonium T.C.", "Euphonium B.C."])

    def test_shared_and_solo_parts_count_as_numbered(self):
        self.assertEqual(splits.number_parts(["Horn 1 & 2", "Horn"]), ["Horn 1 & 2", "Horn 3"])
        self.assertEqual(splits.number_parts(["Clarinet Solo", "Clarinet"]), ["Clarinet Solo", "Clarinet 1"])

    def test_flat_signs_are_kept_and_match_b(self):
        self.assertEqual(splits.clean_name("Horn in E♭"), "Horn in E♭")
        self.assertEqual(splits.name_key("Horn in E♭"), splits.name_key("horn in Eb"))
        files = splits.split_to_files([seg("Horn in E♭", 1, 1), seg("Horn in Eb", 2, 2)])
        self.assertEqual(files, [("Horn in E♭", [0, 1])])


if __name__ == "__main__":
    unittest.main()
