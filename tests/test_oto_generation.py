import unittest

from src.oto_generation import (
    Interval,
    Mora,
    Phrase,
    Timing,
    aligned_phrases,
    estimate_bpm,
    generate_timings,
)


class OtoGenerationTest(unittest.TestCase):
    def setUp(self):
        self.dictionary = {"あ": ["a"], "きゃ": ["ky", "a"], "い": ["i"], "ん": ["N"]}
        self.phones = [
            Interval("a", 500, 1000),
            Interval("ky", 1000, 1100),
            Interval("a", 1100, 1800),
            Interval("i", 1800, 2500),
            Interval("N", 2500, 2800),
        ]
        self.words = [
            Interval("あ", 500, 1000),
            Interval("きゃ", 1000, 1800),
            Interval("い", 1800, 2500),
            Interval("ん", 2500, 2800),
        ]

    def test_cv_and_vcv_anchor_at_vowel_start(self):
        phrases = aligned_phrases(self.phones, self.words, self.dictionary, 3000)
        cv = list(generate_timings(phrases, "cv", 120))
        self.assertEqual([row.alias for row in cv], ["あ", "きゃ", "い", "ん"])
        self.assertEqual(cv[1], Timing("きゃ", 1000, 100, 0, 200, -800))
        vcv = list(generate_timings(phrases, "vcv", 120))
        self.assertEqual(
            [row.alias for row in vcv], ["- あ", "a きゃ", "a い", "i ん", "n R"]
        )
        self.assertEqual(vcv[1].offset, 850)
        self.assertEqual(vcv[1].preutterance, 250)
        self.assertAlmostEqual(vcv[1].overlap, 83.3333, places=4)

    def test_cvvc_generates_vc_vv_nasal_and_release(self):
        phrases = aligned_phrases(self.phones, self.words, self.dictionary, 3000)
        rows = list(generate_timings(phrases, "cvvc", 120))
        self.assertEqual(
            [row.alias for row in rows],
            ["あ", "きゃ", "a ky", "い", "a い", "ん", "i n", "n R"],
        )
        vc = rows[2]
        self.assertEqual(vc.offset + vc.preutterance, 1000)
        self.assertEqual(vc.offset - vc.cutoff, 1100)
        for row in rows:
            self.assertLessEqual(0, row.overlap)
            self.assertLessEqual(row.overlap, row.preutterance)
            self.assertLessEqual(row.preutterance, row.consonant)
            self.assertLess(row.consonant, -row.cutoff)
            self.assertLessEqual(row.offset - row.cutoff, 3000)

    def test_phrase_break_limits_release_and_resets_vcv_alias(self):
        for boundary in ("BND", "SP", "AP"):
            with self.subTest(boundary=boundary):
                words = [self.words[0], Interval(boundary, 1000, 1000), *self.words[1:]]
                phrases = aligned_phrases(self.phones, words, self.dictionary, 3000)
                rows = list(generate_timings(phrases, "vcv", 120))
                self.assertEqual(
                    [row.alias for row in rows],
                    ["- あ", "- きゃ", "a い", "i ん", "n R"],
                )

    def test_short_previous_vowel_constrains_continuous_overlap(self):
        phones = [Interval("a", 970, 1000), *self.phones[1:]]
        phrases = aligned_phrases(phones, self.words, self.dictionary, 3000)
        row = list(generate_timings(phrases, "vcv", 120))[1]
        self.assertEqual((row.offset, row.overlap, row.preutterance), (970, 30, 130))

    def test_short_vowel_retains_a_stretchable_region(self):
        first = Interval("k", 0, 100)
        vowel = Interval("a", 100, 120)
        phrase = Phrase([Mora("か", first, vowel)], 120)
        row = next(iter(generate_timings([phrase], "cv", 120)))
        self.assertEqual(
            (row.preutterance, row.consonant, row.cutoff), (100, 110, -120)
        )

    def test_does_not_use_the_wrong_phone_for_an_alias(self):
        with self.assertRaisesRegex(ValueError, "disagree at きゃ"):
            wrong_phones = [self.phones[0], Interval("k", 1000, 1100), *self.phones[2:]]
            aligned_phrases(wrong_phones, self.words, self.dictionary, 3000)

    def test_geminate_closure_belongs_to_the_following_consonant(self):
        phones = [
            Interval("a", 0, 200),
            Interval("cl", 200, 260),
            Interval("k", 260, 320),
            Interval("a", 320, 500),
        ]
        words = [
            Interval("あ", 0, 200),
            Interval("っ", 200, 260),
            Interval("か", 260, 500),
        ]
        dictionary = {"あ": ["a"], "っ": ["cl"], "か": ["k", "a"]}
        phrases = aligned_phrases(phones, words, dictionary, 600)
        cvvc = list(generate_timings(phrases, "cvvc", 120))
        cv, vc = cvvc[1:3]
        self.assertEqual((cv.alias, cv.offset, cv.preutterance), ("か", 200, 120))
        self.assertEqual((vc.alias, vc.offset + vc.preutterance), ("a k", 200))
        vcv = list(generate_timings(phrases, "vcv", 120))
        self.assertEqual(vcv[1].alias, "a か")

    def test_bpm_estimate_uses_beat_spaced_vowels(self):
        morae = []
        for index, symbol in enumerate("aiueoai"):
            vowel = Interval(symbol, 400 * index, 400 * (index + 1))
            morae.append(Mora(symbol, vowel, vowel))
        self.assertEqual(estimate_bpm([[Phrase(morae, 2900)]]), 150)
        self.assertIsNone(estimate_bpm([[Phrase(morae[:3], 1200)]]))
