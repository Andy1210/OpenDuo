import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from duosettings import fingerprint as fp  # noqa: E402


class Fingers(unittest.TestCase):
    def test_a_new_fingerprint_takes_the_first_free_slot(self):
        self.assertEqual(fp.next_finger([]), "right-thumb")
        self.assertEqual(fp.next_finger(["right-thumb"]), "left-index-finger")
        self.assertEqual(fp.next_finger(["left-index-finger"]), "right-thumb")

    def test_at_most_five_like_android(self):
        self.assertIsNone(fp.next_finger(list(fp.FINGERS[:5])))
        self.assertEqual(fp.next_finger(list(fp.FINGERS[:4]) + ["unknown"]), fp.FINGERS[4])

    def test_labels_and_order(self):
        self.assertEqual(fp.finger_label("right-thumb"), "Fingerprint 1")
        self.assertEqual(fp.finger_label("left-index-finger"), "Fingerprint 2")
        self.assertEqual(fp.finger_label("left-little-finger"), "Fingerprint 10")
        self.assertEqual(
            fp.sort_fingers(["right-index-finger", "right-thumb"]),
            ["right-thumb", "right-index-finger"],
        )


class Enrol(unittest.TestCase):
    KEEP = "Keep touching the sensor. Move your finger a little each time."

    def test_a_whole_enrolment(self):
        e = fp.Enrolment(25)  # fprintd: the TA's 24 at most + its duplicate check
        self.assertEqual(e.progress_label(), "0%")
        self.assertEqual(e.text, "Touch the sensor.")
        self.assertEqual(e.status("enroll-stage-passed", False), "touch")
        self.assertEqual(e.progress_label(), "4%")
        self.assertEqual(e.text, self.KEEP)
        e.status("enroll-remove-and-retry", False)
        self.assertEqual(e.text, "Lift your finger, then touch the sensor.")
        self.assertEqual(e.progress_label(), "4%")
        for _i in range(12):  # the touches the TA takes
            e.status("enroll-stage-passed", False)
        self.assertEqual(e.progress_label(), "52%")
        self.assertAlmostEqual(e.fraction(), 0.52)
        # The TA has enough of the finger before its maximum: done at once.
        self.assertEqual(e.status("enroll-completed", True), "done")
        self.assertEqual(e.fraction(), 1.0)
        self.assertEqual(e.text, "Fingerprint enrolled.")
        self.assertEqual(e.progress_label(), "Fingerprint added")

    def test_only_taken_touches_count(self):
        e = fp.Enrolment(25)
        e.status("enroll-stage-passed", False)  # the duplicate check
        for result in (
            "enroll-retry-scan",
            "enroll-finger-not-centered",
            "enroll-remove-and-retry",
        ):
            e.status(result, False)
        self.assertEqual(e.passed, 1)
        self.assertEqual(e.progress_label(), "4%")

    def test_the_total_follows_fprintd(self):
        e = fp.Enrolment(13)
        e.status("enroll-stage-passed", False)
        e.set_stages(9)  # a TA that takes 8 at most
        for _i in range(7):
            e.status("enroll-stage-passed", False)
        self.assertEqual(e.progress_label(), "88%")
        self.assertLess(e.fraction(), 1.0)

    def test_never_back_never_100_before_stored(self):
        e = fp.Enrolment(10)
        for _i in range(5):
            e.status("enroll-stage-passed", False)
        self.assertEqual(e.percent(), 50)
        e.set_stages(20)  # a larger total: the bar does not go back
        self.assertEqual(e.percent(), 50)
        for _i in range(30):  # more touches than announced: held below 100
            e.status("enroll-stage-passed", False)
        self.assertEqual(e.percent(), 99)
        self.assertEqual(e.progress_label(), "99%")
        e.status("enroll-completed", True)
        self.assertEqual(e.percent(), 100)

    def test_every_retry_has_its_instruction(self):
        texts = {
            "enroll-swipe-too-short": "You removed your finger too fast. Hold it on the sensor.",
            "enroll-finger-not-centered": "Partial fingerprint detected. Center your finger.",
            "enroll-retry-scan": "Couldn't read it. Clean the sensor or move your finger slightly, and try again.",
            "enroll-remove-and-retry": "Lift your finger, then touch the sensor.",
        }
        for result, text in texts.items():
            e = fp.Enrolment(10)
            self.assertEqual(e.status(result, False), "touch")
            self.assertEqual(e.text, text)
            self.assertEqual(e.passed, 0)

    def test_the_ends(self):
        for result, text in (
            ("enroll-failed", "Fingerprint not saved. Try again."),
            ("enroll-unknown-error", "Something went wrong. Try again."),
            ("enroll-disconnected", "Something went wrong. Try again."),
            ("enroll-data-full", "No room for another fingerprint."),
            ("enroll-duplicate", "This fingerprint is already added."),
        ):
            e = fp.Enrolment(10)
            e.status("enroll-stage-passed", False)
            self.assertEqual(e.status(result, True), "failed")
            self.assertEqual(e.text, text)
            self.assertEqual(e.progress_label(), "Fingerprint not added")
        e = fp.Enrolment(10)
        e.timed_out()
        self.assertEqual((e.state, e.text), ("timeout", "No finger detected. Timed out."))
        self.assertEqual(e.progress_label(), "Fingerprint not added")

    def test_no_hardware_unavailable_text(self):
        # A failure during an enrolment or a test asks to try again.
        for result in ("enroll-disconnected", "enroll-unknown-error", "enroll-too-hot"):
            e = fp.Enrolment(10)
            e.status(result, True)
            self.assertNotIn("unavailable", e.text)
        for result in ("verify-disconnected", "verify-unknown-error"):
            self.assertNotIn("unavailable", fp.verify_view(result)[1])

    def test_a_bad_stage_count_is_ignored(self):
        e = fp.Enrolment(0)
        self.assertEqual(e.stages, 1)
        e.set_stages(-1)
        self.assertEqual(e.stages, 1)
        e.status("enroll-stage-passed", False)
        e.status("enroll-stage-passed", False)
        self.assertEqual(e.progress_label(), "99%")


class Verify(unittest.TestCase):
    def test_results(self):
        self.assertEqual(
            fp.verify_view("verify-match"), ("Recognized", "Fingerprint recognized.", True)
        )
        self.assertEqual(
            fp.verify_view("verify-no-match"),
            ("Not recognized", "Not recognized. Try again.", False),
        )
        self.assertIsNone(fp.verify_view("verify-retry-scan")[2])
        self.assertIsNone(fp.verify_view("verify-swipe-too-short")[2])
        for result in ("verify-disconnected", "verify-unknown-error"):
            self.assertEqual(
                fp.verify_view(result),
                ("Couldn't check", "Something went wrong. Try again.", False),
            )


class Reader(unittest.TestCase):
    def test_the_reader_needs_the_sensor_and_the_ta(self):
        both = {fp.SENSOR_DEV, fp.TA_FILE}
        self.assertTrue(fp.reader_present(both.__contains__))
        self.assertFalse(fp.reader_present({fp.SENSOR_DEV}.__contains__))  # no TA imported
        self.assertFalse(fp.reader_present({fp.TA_FILE}.__contains__))  # no kernel driver

    def test_the_pin_of_the_visit_covers_an_add_only_a_while(self):
        self.assertFalse(fp.pin_fresh(None, 100))
        self.assertTrue(fp.pin_fresh(100, 100 + fp.PIN_FRESH_S))
        self.assertFalse(fp.pin_fresh(100, 101 + fp.PIN_FRESH_S))
        self.assertFalse(fp.pin_fresh(100, 99))  # a clock gone back


if __name__ == "__main__":
    unittest.main()
