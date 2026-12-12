"""
afc_polls.tests_kol_judging - the KOL Awards judges' vote (AFC inbox #671, owner 11 Dec 2026).

Design: WEBSITE/tasks/kol-judges-design-2026-12-11.md. Plan: WEBSITE/tasks/plan-kol-judges-2026-12-11.md.

WHAT IS WORTH TESTING HERE
  1. THE JUDGES' POLL IS INVISIBLE TO EVERY PUBLIC DOOR, like the creators' poll: a DRAFT with no edition.
  2. FIVE NOMINEES PER AWARD, locked once judging opens, and the round cannot open until all six awards have five.
  3. A JUDGE'S CODE OPENS ONLY A JUDGE'S BALLOT, and a creator's code never opens it (and the reverse).
  4. A RANKING COUNTS ONLY WHEN ALL SIX AWARDS ARE FULLY RANKED; points 5 / 4 / 3 / 2 / 1; panel score out of 30.
  5. BLIND: a judge's payload never names another judge or holds a count.

Run (memory reference_backend_tests_in_worktree):
    DB_PORT=3397 AFC_TEST_DB_NAME=test_afc_koljudge TURNSTILE_SECRET_KEY= PYTHONPATH=<scratchpad> \
        python manage.py test afc_polls.tests_kol_judging --settings=locmem_settings --noinput
"""
from datetime import timedelta

from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .kol_judging import JudgingError, ensure_judging_round, judging_round_for_edition_slug, set_nominees
from .kol_nominations import AWARDS
from .models import KolCreator, KolJudgingRound, KolNominee, Poll, PollOption, PollQuestion
from .tests_kol_nominations import add_creators, kol_edition

NOMINEE_NAMES = ("Jokkie", "Lord Rex", "Ama Plays", "Kwame FF", "Zara Clips")


def five_creators(edition, names=NOMINEE_NAMES):
    return add_creators(edition, names=names)


def seat_nominees(round_, creators):
    """The same five creators nominated in every award (enough for every test that is not about the picker)."""
    for question in round_.poll.questions.order_by("order"):
        set_nominees(round_, question, [creator.pk for creator in creators])


def open_judging(edition, creators, **dates):
    """A judging round with five nominees in every award, open now unless dates are given."""
    now = timezone.now()
    round_ = ensure_judging_round(edition)
    seat_nominees(round_, creators)
    return ensure_judging_round(
        edition,
        opens_at=dates.get("opens_at", now - timedelta(hours=1)),
        closes_at=dates.get("closes_at", now + timedelta(days=2)),
    )


# ── Task 1: the round, its poll and the nominees ──

class KolJudgingRoundTests(TestCase):
    def setUp(self):
        self.edition = kol_edition()
        self.creators = five_creators(self.edition)

    def test_round_poll_is_a_draft_with_six_ranking_awards(self):
        round_ = ensure_judging_round(self.edition)
        poll = round_.poll
        self.assertEqual(poll.visibility, Poll.DRAFT)
        self.assertIsNone(poll.edition_id)
        self.assertEqual(poll.results_visibility, Poll.ADMINS_ONLY)
        questions = list(poll.questions.order_by("order"))
        self.assertEqual([q.prompt for q in questions], list(AWARDS))
        for question in questions:
            self.assertEqual(question.answer_type, PollQuestion.RANKING)
            self.assertEqual(question.config.get("max_choices"), 5)
        again = ensure_judging_round(self.edition)
        self.assertEqual(again.pk, round_.pk)
        self.assertEqual(again.poll.questions.count(), 6)
        self.assertEqual(KolJudgingRound.objects.filter(edition=self.edition).count(), 1)
        self.assertEqual(judging_round_for_edition_slug(self.edition.slug).pk, round_.pk)
        self.assertIsNone(judging_round_for_edition_slug("no-such-edition"))

    def test_cannot_open_until_every_award_has_five(self):
        round_ = ensure_judging_round(self.edition)
        seat_nominees(round_, self.creators)
        last = round_.poll.questions.order_by("order").last()
        set_nominees(round_, last, [creator.pk for creator in self.creators[:4]])
        with self.assertRaises(JudgingError) as caught:
            ensure_judging_round(self.edition, opens_at=timezone.now())
        self.assertEqual(caught.exception.code, "kol_judging_nominees_incomplete")
        round_.refresh_from_db()
        self.assertIsNone(round_.opens_at)
        set_nominees(round_, last, [creator.pk for creator in self.creators])
        opened = ensure_judging_round(self.edition, opens_at=timezone.now())
        self.assertIsNotNone(opened.opens_at)
        # A close date alone never needs the five (an admin may set the close first).
        self.assertIsNotNone(ensure_judging_round(self.edition, closes_at=timezone.now() + timedelta(days=1)).closes_at)

    def test_set_nominees_replaces_and_orders(self):
        extra = add_creators(self.edition, names=("Nia Voice", "Tobi Laughs"))
        round_ = ensure_judging_round(self.edition)
        question = round_.poll.questions.order_by("order").first()
        set_nominees(round_, question, [creator.pk for creator in self.creators])
        second = [extra[0], extra[1], self.creators[4], self.creators[0], self.creators[2]]
        rows = set_nominees(round_, question, [creator.pk for creator in second])
        self.assertEqual([row.creator_id for row in rows], [creator.pk for creator in second])
        self.assertEqual([row.order for row in rows], [0, 1, 2, 3, 4])
        options = PollOption.objects.filter(question=question)
        self.assertEqual(options.count(), 5)
        self.assertEqual(sorted(options.values_list("label", flat=True)), sorted(c.name for c in second))
        self.assertEqual(KolNominee.objects.filter(question=question).count(), 5)

    def test_set_nominees_refuses_after_open(self):
        round_ = open_judging(self.edition, self.creators)
        question = round_.poll.questions.order_by("order").first()
        with self.assertRaises(JudgingError) as caught:
            set_nominees(round_, question, [creator.pk for creator in self.creators])
        self.assertEqual(caught.exception.code, "kol_judging_nominees_locked")

    def test_set_nominees_refuses_bad_lists(self):
        round_ = ensure_judging_round(self.edition)
        question = round_.poll.questions.order_by("order").first()
        other = kol_edition(slug="kol-other")
        stranger = add_creators(other, names=("Far Away",))[0]
        off = add_creators(self.edition, names=("Gone Quiet",))[0]
        KolCreator.objects.filter(pk=off.pk).update(active=False)
        sixth = add_creators(self.edition, names=("Sixth One",))[0]
        ids = [creator.pk for creator in self.creators]
        for bad in (ids + [sixth.pk], ids[:4] + [ids[0]], ids[:4] + [stranger.pk], ids[:4] + [off.pk], ["x"], "1,2"):
            with self.assertRaises(JudgingError) as caught:
                set_nominees(round_, question, bad)
            self.assertEqual(caught.exception.code, "kol_judging_bad_nominees", bad)
        self.assertEqual(KolNominee.objects.filter(question=question).count(), 0)

    def test_fewer_than_five_refused_once_dated(self):
        """A round with an opening date in the future is still editable, but never back below five."""
        round_ = open_judging(self.edition, self.creators, opens_at=timezone.now() + timedelta(hours=5))
        self.assertEqual(round_.state(), KolJudgingRound.NOT_OPEN)
        question = round_.poll.questions.order_by("order").first()
        with self.assertRaises(JudgingError) as caught:
            set_nominees(round_, question, [creator.pk for creator in self.creators[:4]])
        self.assertEqual(caught.exception.code, "kol_judging_nominees_incomplete")
        self.assertEqual(KolNominee.objects.filter(question=question).count(), 5)

    def test_judging_poll_invisible_to_public_doors(self):
        round_ = open_judging(self.edition, self.creators)
        listed = APIClient().get("/polls/")
        self.assertEqual(listed.status_code, 200)
        self.assertNotIn(round_.poll.slug, listed.content.decode())
        self.assertEqual(APIClient().get(f"/polls/{round_.poll.slug}/").status_code, 404)
