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


# ── Task 2: codes, the door and the judge's ballot ──

from unittest import mock

from django.core.cache import cache

from .kol_judging import JUDGE_COOKIE_NAME, judge_key, new_judge_code
from .kol_nominations import new_code
from .models import KolJudge, KolJudgeCode, PollAnswer, PollResponse


def add_judge(edition, name="Judge One", **extra):
    return KolJudge.objects.create(edition=edition, name=name, **extra)


def judge_door(client, edition, code):
    return client.post(f"/polls/kol-judging/{edition.slug}/door/", {"code": code}, format="json")


def judge_ballot(client, edition):
    return client.get(f"/polls/kol-judging/{edition.slug}/ballot/")


def judge_save(client, edition, ranks, **extra):
    return client.put(f"/polls/kol-judging/{edition.slug}/ballot/", {"ranks": ranks, **extra}, format="json")


def nominee_ids(round_, question):
    """The nominee ids of one award, in the order the admin set them."""
    return list(KolNominee.objects.filter(round=round_, question=question).order_by("order")
                .values_list("nominee_id", flat=True))


def full_ranks(round_, awards=None):
    """{"<question_id>": [nominee ids]} ranking every nominee of the first `awards` awards in the admin's order."""
    questions = list(round_.poll.questions.order_by("order"))[:awards]
    return {str(question.question_id): nominee_ids(round_, question) for question in questions}


class KolJudgeBallotTests(TestCase):
    def setUp(self):
        cache.clear()
        self.edition = kol_edition()
        self.creators = five_creators(self.edition)
        self.round = open_judging(self.edition, self.creators)
        self.judge = add_judge(self.edition, email="judge@example.com")
        self.code = new_judge_code(self.judge)
        self.client = APIClient()

    def opened(self):
        answer = judge_door(self.client, self.edition, self.code)
        self.assertEqual(answer.status_code, 200, answer.content)
        return answer

    def test_door_opens_with_code_and_sets_cookie(self):
        answer = self.opened()
        cookie = answer.cookies[JUDGE_COOKIE_NAME]
        self.assertTrue(cookie["httponly"])
        self.assertEqual(cookie["samesite"], "Lax")
        self.assertEqual(cookie["path"], "/polls/kol-judging/")
        body = answer.json()
        self.assertEqual(len(body["awards"]), 6)
        for award in body["awards"]:
            self.assertEqual(len(award["nominees"]), 5)
            names = [nominee["name"] for nominee in award["nominees"]]
            self.assertEqual(names, sorted(names, key=str.lower))       # unranked list is alphabetical
            self.assertTrue(award["key"])
        self.assertEqual(body["ranks"], {str(a["question_id"]): [] for a in body["awards"]})
        self.assertFalse(body["complete"])
        self.assertEqual(body["awards_done"], 0)
        self.assertEqual(body["me"], {"name": "Judge One"})
        self.assertEqual(body["round"]["state"], "open")
        self.assertIsNotNone(KolJudgeCode.objects.get(judge=self.judge).last_used_at)
        # The cookie alone reads the same ballot afterwards.
        self.assertEqual(judge_ballot(self.client, self.edition).status_code, 200)

    def test_code_stored_hashed_and_sealed(self):
        row = KolJudgeCode.objects.get(judge=self.judge)
        stored = " ".join(str(value) for value in KolJudgeCode.objects.filter(pk=row.pk).values_list().first())
        self.assertNotIn(self.code, stored)
        self.assertNotIn(self.code.replace("KOL-", "").replace("-", ""), stored)
        self.assertEqual(len(row.code_hash), 64)
        self.assertRegex(self.code, r"^KOL-[A-HJKMNP-Z2-9]{4}-[A-HJKMNP-Z2-9]{4}$")

    def test_creator_code_does_not_open_judge_door_and_reverse(self):
        from .kol_nominations import ensure_round

        ensure_round(self.edition, opens_at=timezone.now() - timedelta(hours=1),
                     closes_at=timezone.now() + timedelta(days=1))
        creator_code = new_code(self.creators[0])
        answer = judge_door(APIClient(), self.edition, creator_code)
        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.json()["code"], "kol_code_wrong")
        answer = APIClient().post(f"/polls/kol-nominations/{self.edition.slug}/door/", {"code": self.code},
                                  format="json")
        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.json()["code"], "kol_code_wrong")
        self.round.refresh_from_db()
        self.assertEqual(self.round.failed_attempts, 1)

    def test_another_editions_judge_code_is_wrong(self):
        other = kol_edition(slug="kol-other")
        open_judging(other, five_creators(other))
        stranger = new_judge_code(add_judge(other, name="Elsewhere"))
        answer = judge_door(APIClient(), self.edition, stranger)
        self.assertEqual(answer.json()["code"], "kol_code_wrong")

    def test_wrong_codes_limited(self):
        for _ in range(10):
            self.assertEqual(judge_door(self.client, self.edition, "KOL-AAAA-AAAA").status_code, 400)
        answer = judge_door(self.client, self.edition, self.code)
        self.assertEqual(answer.status_code, 429)
        self.assertEqual(answer.json()["code"], "kol_code_too_many")
        # One bucket with the creators' door: the same connection is refused there too.
        answer = APIClient().post(f"/polls/kol-nominations/{self.edition.slug}/door/", {"code": "x"}, format="json")
        self.assertIn(answer.status_code, (404, 429))

    def test_unknown_edition_answers_not_found(self):
        self.assertEqual(judge_door(self.client, kol_edition(slug="kol-no-round"), self.code).json()["code"],
                         "kol_round_not_found")

    def test_no_cookie_refused(self):
        answer = judge_ballot(APIClient(), self.edition)
        self.assertEqual(answer.status_code, 401)
        self.assertEqual(answer.json()["code"], "kol_code_needed")

    def test_save_partial_then_complete(self):
        self.opened()
        answer = judge_save(self.client, self.edition, full_ranks(self.round, awards=3))
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(answer.json()["awards_done"], 3)
        self.assertFalse(answer.json()["complete"])
        ranks = full_ranks(self.round)
        first = self.round.poll.questions.order_by("order").first()
        ranks[str(first.question_id)] = list(reversed(ranks[str(first.question_id)]))
        answer = judge_save(self.client, self.edition, ranks)
        self.assertEqual(answer.status_code, 200, answer.content)
        body = answer.json()
        self.assertTrue(body["complete"])
        self.assertEqual(body["awards_done"], 6)
        self.assertEqual(body["ranks"], ranks)
        self.assertIsNotNone(body["saved_at"])
        response = PollResponse.objects.get(poll=self.round.poll)
        self.assertIsNone(response.respondent_id)
        self.assertEqual(response.respondent_key, judge_key(self.round, self.judge))
        stored = [
            (answer.option.kol_nominee_link.nominee_id, answer.value["position"])
            for answer in PollAnswer.objects.filter(response=response, question=first).select_related(
                "option__kol_nominee_link")
        ]
        self.assertEqual(sorted(stored, key=lambda row: row[1]),
                         [(nominee_id, place) for place, nominee_id in enumerate(ranks[str(first.question_id)], 1)])
        # Reading again gives the same ranking.
        self.assertEqual(judge_ballot(self.client, self.edition).json()["ranks"], ranks)

    def test_bad_ranks_refused_and_nothing_saved(self):
        self.opened()
        good = full_ranks(self.round, awards=2)
        self.assertEqual(judge_save(self.client, self.edition, good).status_code, 200)
        questions = list(self.round.poll.questions.order_by("order"))
        first, second = str(questions[0].question_id), str(questions[1].question_id)
        other_award = KolNominee.objects.filter(question=questions[1]).first().nominee_id
        ids = good[first]
        bad_sheets = [
            {first: ids[:4] + [other_award]},                  # another award's nominee
            {first: [ids[0], ids[0], ids[1]]},                 # a duplicate
            {first: ["x"]},                                    # not a number
            {first: [True]},                                   # a boolean is not an id
            {first: ids + [ids[0]]},                           # six ids
            {"999999": ids},                                   # an award that is not on this ballot
            {first: "1,2"},                                    # not a list
            [ids],                                             # not grouped by award
        ]
        for sheet in bad_sheets:
            answer = judge_save(self.client, self.edition, sheet)
            self.assertEqual(answer.status_code, 400, (sheet, answer.content))
            self.assertEqual(answer.json()["code"], "kol_judging_bad_ranks", sheet)
        self.assertEqual(judge_ballot(self.client, self.edition).json()["ranks"][second], good[second])
        self.assertEqual(judge_ballot(self.client, self.edition).json()["ranks"][first], good[first])

    def test_not_open_and_closed_refuse_saves_but_read(self):
        self.opened()
        for opens, closes, code in (
            (timezone.now() + timedelta(hours=2), timezone.now() + timedelta(days=1), "kol_judging_not_open"),
            (timezone.now() - timedelta(days=2), timezone.now() - timedelta(minutes=1), "kol_judging_closed"),
        ):
            KolJudgingRound.objects.filter(pk=self.round.pk).update(opens_at=opens, closes_at=closes)
            self.assertEqual(judge_ballot(self.client, self.edition).status_code, 200)
            answer = judge_save(self.client, self.edition, full_ranks(self.round))
            self.assertEqual(answer.status_code, 403)
            self.assertEqual(answer.json()["code"], code)
        self.assertFalse(PollResponse.objects.filter(poll=self.round.poll).exists())

    def test_new_code_keeps_ranking_and_old_cookie_replaced(self):
        self.opened()
        ranks = full_ranks(self.round)
        judge_save(self.client, self.edition, ranks)
        fresh = new_judge_code(self.judge)
        answer = judge_ballot(self.client, self.edition)
        self.assertEqual(answer.status_code, 401)
        self.assertEqual(answer.json()["code"], "kol_code_replaced")
        self.assertEqual(judge_door(self.client, self.edition, self.code).json()["code"], "kol_code_wrong")
        answer = judge_door(APIClient(), self.edition, fresh)
        self.assertEqual(answer.json()["ranks"], ranks)
        self.assertEqual(KolJudgeCode.objects.filter(judge=self.judge, revoked_at__isnull=True).count(), 1)

    def test_two_saves_one_ballot(self):
        other = APIClient()
        self.opened()
        self.assertEqual(judge_door(other, self.edition, self.code).status_code, 200)
        self.assertEqual(judge_save(self.client, self.edition, full_ranks(self.round, awards=1)).status_code, 200)
        self.assertEqual(judge_save(other, self.edition, full_ranks(self.round, awards=2)).status_code, 200)
        self.assertEqual(PollResponse.objects.filter(poll=self.round.poll).count(), 1)
        self.assertEqual(judge_ballot(self.client, self.edition).json()["awards_done"], 2)   # last save wins

    def test_saves_limited(self):
        self.opened()
        with mock.patch("afc_polls.kol_nominations.SAVES_PER_MINUTE", 2):
            for _ in range(2):
                self.assertEqual(judge_save(self.client, self.edition, full_ranks(self.round, 1)).status_code, 200)
            answer = judge_save(self.client, self.edition, full_ranks(self.round, 1))
        self.assertEqual(answer.status_code, 429)
        self.assertEqual(answer.json()["code"], "kol_save_too_many")

    def test_payload_never_shows_others(self):
        other = add_judge(self.edition, name="Secret Second", email="second@example.com", whatsapp="+2348011112222")
        other_client = APIClient()
        judge_door(other_client, self.edition, new_judge_code(other))
        judge_save(other_client, self.edition, full_ranks(self.round))
        body = self.opened().content.decode()
        for leak in ("Secret Second", "second@example.com", "+2348011112222", "judge@example.com", "points",
                     "panel", "count"):
            self.assertNotIn(leak, body)
        self.assertEqual(self.opened().json()["ranks"], {key: [] for key in full_ranks(self.round)})

    def test_signout_forgets_the_cookie(self):
        self.opened()
        answer = self.client.post(f"/polls/kol-judging/{self.edition.slug}/signout/")
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(judge_ballot(self.client, self.edition).status_code, 401)

    def test_creators_cookie_does_not_open_judge_ballot(self):
        """A creator's kol_ballot cookie is scoped to the creators' path and signed with another salt."""
        from .kol_nominations import COOKIE_NAME, COOKIE_SALT
        from django.core import signing

        code_id = KolJudgeCode.objects.get(judge=self.judge).pk
        self.client.cookies[JUDGE_COOKIE_NAME] = signing.dumps({"c": code_id}, salt=COOKIE_SALT)
        self.assertEqual(judge_ballot(self.client, self.edition).json()["code"], "kol_code_needed")
        self.client.cookies.pop(JUDGE_COOKIE_NAME)
        self.client.cookies[COOKIE_NAME] = signing.dumps({"c": code_id}, salt=COOKIE_SALT)
        self.assertEqual(judge_ballot(self.client, self.edition).json()["code"], "kol_code_needed")
