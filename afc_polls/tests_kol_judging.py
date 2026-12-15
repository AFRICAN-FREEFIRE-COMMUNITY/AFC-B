"""
afc_polls.tests_kol_judging - the KOL Awards judges' vote (AFC inbox #671, owner 11 Dec 2026).

Design: WEBSITE/tasks/kol-judges-design-2026-12-11.md. Plan: WEBSITE/tasks/plan-kol-judges-2026-12-11.md.

WHAT IS WORTH TESTING HERE
  1. THE JUDGES' POLL IS INVISIBLE TO EVERY PUBLIC DOOR, like the creators' poll: a DRAFT with no edition.
  2. FIVE NOMINEES PER AWARD, locked once judging opens, and the round cannot open until all six awards have five.
  3. A JUDGE'S CODE OPENS ONLY A JUDGE'S BALLOT, and a creator's code never opens it (and the reverse).
  4. EVERY PICK COUNTS, from an unfinished ballot too (owner, 15 Dec 2026, #674: "it should use what was picked");
     points 5 / 4 / 3 / 2 / 1; panel score out of 30, over the judges who ranked in THAT award.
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
        for leak in ("Secret Second", "second@example.com", "+2348011112222", "judge@example.com", "firsts",
                     "panel", "count", "average"):
            self.assertNotIn(leak, body)
        # The only numbers about scoring a judge sees are what each place is worth (the server's one copy).
        self.assertEqual(self.opened().json()["points"], [5, 4, 3, 2, 1])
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


# ── Task 3: results and the admin endpoints ──

import csv
import io

from .kol_judging import counted_judge_keys, results
from .tests import make_user
from .tests_kol_nominations import client_for, kol_admin_user


def ranked_by(round_, edition, judge, order_of=None, awards=None):
    """Open `judge`'s ranking and save every award ranked in the admin's order (or `order_of(question)`)."""
    client = APIClient()
    judge_door(client, edition, new_judge_code(judge))
    ranks = full_ranks(round_, awards=awards)
    if order_of:
        for question in round_.poll.questions.order_by("order"):
            if str(question.question_id) in ranks:
                ranks[str(question.question_id)] = order_of(question)
    answer = judge_save(client, edition, ranks)
    assert answer.status_code == 200, answer.content
    return client


class KolJudgingResultsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.edition = kol_edition()
        self.creators = five_creators(self.edition)
        self.round = open_judging(self.edition, self.creators)
        self.first_award = self.round.poll.questions.order_by("order").first()

    def award(self, question=None):
        question = question or self.first_award
        return next(entry for entry in results(self.round) if entry["question_id"] == question.question_id)

    def test_points_and_panel_score(self):
        one, two = add_judge(self.edition, name="A"), add_judge(self.edition, name="B")
        ranked_by(self.round, self.edition, one)
        ranked_by(self.round, self.edition, two)
        self.assertEqual(len(counted_judge_keys(self.round)), 2)
        rows = self.award()["nominees"]
        ids = nominee_ids(self.round, self.first_award)
        by_id = {row["nominee_id"]: row for row in rows}
        self.assertEqual(by_id[ids[0]]["points"], 10)
        self.assertEqual(by_id[ids[0]]["firsts"], 2)
        self.assertEqual(by_id[ids[0]]["average_place"], 1.0)
        self.assertEqual(by_id[ids[0]]["panel_score"], 30.0)
        self.assertEqual(by_id[ids[4]]["points"], 2)
        self.assertEqual(by_id[ids[4]]["panel_score"], 6.0)
        self.assertEqual([row["nominee_id"] for row in rows], ids)        # sorted by points
        self.assertEqual([row["place"] for row in rows], [1, 2, 3, 4, 5])
        self.assertEqual(len(results(self.round)), 6)

    def test_split_panel_and_ties(self):
        """Two judges who disagree: points add up, a tie stays a tie (no tie-break is invented)."""
        one, two = add_judge(self.edition, name="A"), add_judge(self.edition, name="B")
        ids = nominee_ids(self.round, self.first_award)
        ranked_by(self.round, self.edition, one)
        ranked_by(self.round, self.edition, two, order_of=lambda q: (
            list(reversed(ids)) if q.pk == self.first_award.pk else nominee_ids(self.round, q)))
        rows = {row["nominee_id"]: row for row in self.award()["nominees"]}
        for nominee_id in ids:
            self.assertEqual(rows[nominee_id]["points"], 6)               # 5+1, 4+2, 3+3, ...
            self.assertEqual(rows[nominee_id]["panel_score"], 18.0)
        self.assertEqual(rows[ids[0]]["firsts"], 1)
        self.assertEqual(rows[ids[2]]["average_place"], 3.0)
        self.assertEqual({row["place"] for row in rows.values()}, {1})          # all five share 1st place

    def save_picks(self, judge, picks):
        """Save exactly `picks` ({question: [nominee_id, ...]}) as `judge`'s ballot, the rest left empty."""
        client = APIClient()
        judge_door(client, self.edition, new_judge_code(judge))
        answer = judge_save(client, self.edition, {str(question.pk): ids for question, ids in picks.items()})
        self.assertEqual(answer.status_code, 200, answer.content)

    def test_unfinished_ballot_counts_for_what_was_picked(self):
        """#674: the awards a judge ranked count, and the award they left empty is scored over the other judges."""
        full, partial = add_judge(self.edition, name="Full"), add_judge(self.edition, name="Half")
        ranked_by(self.round, self.edition, full)
        ranked_by(self.round, self.edition, partial, awards=5)
        self.assertEqual(counted_judge_keys(self.round),
                         {judge_key(self.round, full), judge_key(self.round, partial)})
        self.assertEqual(self.award()["judges"], 2)
        self.assertEqual(self.award()["nominees"][0]["points"], 10)
        self.assertEqual(self.award()["nominees"][0]["panel_score"], 30.0)
        empty = self.award(self.round.poll.questions.order_by("order").last())
        self.assertEqual(empty["judges"], 1)                              # 5 of 5 points, never 5 of 10
        self.assertEqual(empty["nominees"][0]["points"], 5)
        self.assertEqual(empty["nominees"][0]["panel_score"], 30.0)

    def test_unfinished_award_gives_points_only_to_the_picked(self):
        full, partial = add_judge(self.edition, name="Full"), add_judge(self.edition, name="Half")
        ids = nominee_ids(self.round, self.first_award)
        ranked_by(self.round, self.edition, full)
        self.save_picks(partial, {self.first_award: [ids[2], ids[0]]})
        rows = {row["nominee_id"]: row for row in self.award()["nominees"]}
        self.assertEqual([rows[nominee_id]["points"] for nominee_id in ids], [9, 4, 8, 2, 1])
        self.assertEqual([rows[nominee_id]["panel_score"] for nominee_id in ids], [27.0, 12.0, 24.0, 6.0, 3.0])
        self.assertEqual([rows[nominee_id]["firsts"] for nominee_id in ids], [1, 0, 1, 0, 0])
        # the average is over the judges who placed them: a nominee left out was given no place
        self.assertEqual([rows[nominee_id]["average_place"] for nominee_id in ids], [1.5, 2.0, 2.0, 4.0, 5.0])

    def test_unfinished_ballot_in_the_admin_tab_and_the_csv(self):
        admin = client_for(make_user("koljudgehalf", role="admin"))
        partial, empty = add_judge(self.edition, name="Half"), add_judge(self.edition, name="Nothing")
        ids = nominee_ids(self.round, self.first_award)
        self.save_picks(partial, {self.first_award: ids[:2]})
        self.save_picks(empty, {})
        base = f"/polls/admin/kol-judging/{self.edition.slug}/"
        body = admin.get(base).json()
        rows = {row["name"]: row for row in body["judges"]}
        self.assertEqual((rows["Half"]["counts"], rows["Half"]["awards_done"]), (True, 0))
        self.assertFalse(rows["Nothing"]["counts"])                       # opened and saved, picked nobody
        self.assertEqual(body["counted"], 1)
        sheet = list(csv.reader(io.StringIO(admin.get(f"{base}results.csv").content.decode("utf-8-sig"))))
        self.assertEqual(sheet[0][-1], "judges_counted")
        self.assertEqual(sheet[1][-1], "1")                               # the award they ranked in
        self.assertEqual(sheet[6][-1], "0")                               # the next award: nobody ranked in it
        blank = sheet.index([])
        self.assertEqual([row[-1] for row in sheet[blank + 2:]], ["yes"] + ["no"] * 5)

    def test_switched_off_judge_leaves_results_and_cookie(self):
        admin = client_for(make_user("koljudgeboss", role="admin"))
        keep, gone = add_judge(self.edition, name="Keep"), add_judge(self.edition, name="Gone")
        ranked_by(self.round, self.edition, keep)
        gone_client = ranked_by(self.round, self.edition, gone)
        self.assertEqual(len(counted_judge_keys(self.round)), 2)
        answer = admin.patch(f"/polls/admin/kol-judging/{self.edition.slug}/judges/{gone.pk}/", {"active": False},
                             format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(counted_judge_keys(self.round), {judge_key(self.round, keep)})
        self.assertEqual(judge_ballot(gone_client, self.edition).status_code, 401)
        self.assertFalse(KolJudgeCode.objects.filter(judge=gone, revoked_at__isnull=True).exists())
        self.assertEqual(max(row["points"] for row in self.award()["nominees"]), 5)

    def test_no_counted_judges_scores_zero(self):
        for row in self.award()["nominees"]:
            self.assertEqual(row["points"], 0)
            self.assertEqual(row["panel_score"], 0)
            self.assertIsNone(row["average_place"])


class KolJudgingAdminTests(TestCase):
    def setUp(self):
        cache.clear()
        self.edition = kol_edition()
        self.creators = five_creators(self.edition)
        self.admin = client_for(make_user("koljudgeadmin", role="admin"))
        self.base = f"/polls/admin/kol-judging/{self.edition.slug}/"

    def set_up_round(self):
        answer = self.admin.post(self.base, {}, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        return KolJudgingRound.objects.get(edition=self.edition)

    def test_admin_auth(self):
        from .kol_nominations import ensure_round

        self.assertEqual(APIClient().get(self.base).status_code, 401)
        self.assertEqual(client_for(make_user("koljudgeplayer")).get(self.base).json()["code"], "kol_admin_only")
        garena = client_for(kol_admin_user("koljudgegarena"))
        self.assertEqual(garena.get(self.base).status_code, 404)            # no KOL round on this edition yet
        ensure_round(self.edition)
        self.assertEqual(garena.get(self.base).status_code, 200)
        answer = self.admin.get(self.base)
        self.assertEqual(answer.status_code, 200)
        self.assertIsNone(answer.json()["round"])

    def test_set_up_dates_and_nominees_through_the_tab(self):
        round_ = self.set_up_round()
        body = self.admin.get(self.base).json()
        self.assertEqual(len(body["awards"]), 6)
        self.assertEqual(body["round"]["state"], "not_open")
        opens = (timezone.now() - timedelta(hours=1)).isoformat()
        closes = (timezone.now() + timedelta(days=1)).isoformat()
        answer = self.admin.post(self.base, {"opens_at": opens, "closes_at": closes}, format="json")
        self.assertEqual(answer.json()["code"], "kol_judging_nominees_incomplete")
        for award in body["awards"]:
            answer = self.admin.put(f"{self.base}nominees/{award['question_id']}/",
                                    {"creator_ids": [c.pk for c in self.creators]}, format="json")
            self.assertEqual(answer.status_code, 200, answer.content)
        answer = self.admin.post(self.base, {"opens_at": opens, "closes_at": closes}, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(answer.json()["round"]["state"], "open")
        award = answer.json()["awards"][0]
        self.assertEqual([n["creator_id"] for n in award["nominees"]], [c.pk for c in self.creators])
        self.assertEqual(self.admin.post(self.base, {"opens_at": closes, "closes_at": opens}, format="json")
                         .json()["code"], "kol_bad_dates")
        round_.refresh_from_db()
        self.assertEqual(round_.state(), "open")

    def test_nominees_put_locked_after_open(self):
        round_ = open_judging(self.edition, self.creators)
        question = round_.poll.questions.order_by("order").first()
        answer = self.admin.put(f"{self.base}nominees/{question.question_id}/",
                                {"creator_ids": [c.pk for c in self.creators]}, format="json")
        self.assertEqual(answer.status_code, 409)
        self.assertEqual(answer.json()["code"], "kol_judging_nominees_locked")
        bad = self.admin.put(f"{self.base}nominees/999999/", {"creator_ids": []}, format="json")
        self.assertEqual(bad.status_code, 404)

    def test_nominees_put_refuses_bad_list(self):
        question = self.set_up_round().poll.questions.order_by("order").first()
        answer = self.admin.put(f"{self.base}nominees/{question.question_id}/", {"creator_ids": "all"},
                                format="json")
        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.json()["code"], "kol_judging_bad_nominees")

    def test_add_judge_and_contact_validation(self):
        answer = self.admin.post(f"{self.base}judges/", {"name": "  Ada  Judge ", "email": "ada@example.com",
                                                         "whatsapp": "+234 801 234 5678"}, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        judge = KolJudge.objects.get(edition=self.edition)
        self.assertEqual((judge.name, judge.email, judge.whatsapp), ("Ada Judge", "ada@example.com", "+2348012345678"))
        for body, code in (({"name": ""}, "kol_judging_bad_name"), ({"name": "x" * 121}, "kol_judging_bad_name"),
                           ({"name": "B", "whatsapp": "08012345678"}, "kol_whatsapp_country_code"),
                           ({"name": "B", "email": "nope"}, "kol_bad_email")):
            answer = self.admin.post(f"{self.base}judges/", body, format="json")
            self.assertEqual(answer.status_code, 400, body)
            self.assertEqual(answer.json()["code"], code)
        answer = self.admin.patch(f"{self.base}judges/{judge.pk}/", {"whatsapp": "0801"}, format="json")
        self.assertEqual(answer.json()["code"], "kol_whatsapp_country_code")
        answer = self.admin.patch(f"{self.base}judges/{judge.pk}/", {"name": "Ada J", "email": ""}, format="json")
        self.assertEqual(answer.status_code, 200)
        judge.refresh_from_db()
        self.assertEqual((judge.name, judge.email), ("Ada J", ""))
        self.assertEqual(self.admin.patch(f"{self.base}judges/999999/", {"active": False}, format="json").status_code,
                         404)
        other = kol_edition(slug="kol-elsewhere")
        stranger = add_judge(other, name="Not Here")
        self.assertEqual(self.admin.patch(f"{self.base}judges/{stranger.pk}/", {"name": "x"}, format="json")
                         .status_code, 404)

    def test_code_copy_and_csv(self):
        round_ = open_judging(self.edition, self.creators)
        judge = add_judge(self.edition, name="Ada")
        made = self.admin.post(f"{self.base}judges/{judge.pk}/code/")
        self.assertEqual(made.status_code, 200, made.content)
        self.assertEqual(made["Cache-Control"], "no-store")
        code = made.json()["code"]
        self.assertTrue(made.json()["link"].endswith(f"/awards/{self.edition.slug}/judge#{code}"))
        read = self.admin.get(f"{self.base}judges/{judge.pk}/code/")
        self.assertEqual(read.json()["code"], code)
        self.assertEqual(read["Cache-Control"], "no-store")
        nobody = add_judge(self.edition, name="No Code")
        self.assertEqual(self.admin.get(f"{self.base}judges/{nobody.pk}/code/").json()["code"], "kol_code_not_found")
        client = APIClient()
        judge_door(client, self.edition, code)
        judge_save(client, self.edition, full_ranks(round_))
        body = self.admin.get(self.base).json()
        row = next(entry for entry in body["judges"] if entry["judge_id"] == judge.pk)
        self.assertTrue(row["counts"])
        self.assertEqual(row["awards_done"], 6)
        self.assertEqual(row["ranks"], full_ranks(round_))
        self.assertEqual(body["counted"], 1)
        answer = self.admin.get(f"{self.base}results.csv")
        self.assertEqual(answer.status_code, 200)
        self.assertIn("text/csv", answer["Content-Type"])
        rows = list(csv.reader(io.StringIO(answer.content.decode("utf-8-sig"))))
        self.assertEqual(rows[0][0], "award")
        blank = rows.index([])
        self.assertEqual(blank - 1, 6 * 5)
        self.assertEqual(rows[blank + 1][0], "judge")
        self.assertEqual(len(rows) - blank - 2, 6)                          # one judge, one row per award
        self.assertIn("Ada", rows[blank + 2][0])

    def test_add_candidate_by_handle(self):
        from .kol_nominations import ensure_round

        ensure_round(self.edition)
        answer = self.admin.post(f"{self.base}candidates/", {"handle": "@New.Voice", "name": "New Voice"},
                                 format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        body = answer.json()
        self.assertTrue(body["created"])
        made = KolCreator.objects.get(pk=body["creator_id"])
        self.assertEqual((made.origin, made.added_by_id, made.tiktok_handle), (KolCreator.WRITE_IN, None, "new.voice"))
        again = self.admin.post(f"{self.base}candidates/", {"handle": "https://www.tiktok.com/@new.voice"},
                                format="json").json()
        self.assertEqual((again["creator_id"], again["created"]), (made.pk, False))
        listed = self.admin.post(f"{self.base}candidates/", {"handle": self.creators[0].tiktok_handle},
                                 format="json").json()
        self.assertEqual((listed["creator_id"], listed["created"]), (self.creators[0].pk, False))
        self.assertEqual(self.admin.post(f"{self.base}candidates/", {"handle": "x"}, format="json").json()["code"],
                         "kol_bad_handle")
        KolCreator.objects.filter(pk=made.pk).update(active=False)
        self.assertEqual(self.admin.post(f"{self.base}candidates/", {"handle": "new.voice"}, format="json")
                         .json()["code"], "kol_handle_unavailable")

    def test_add_candidate_needs_the_creators_round(self):
        answer = self.admin.post(f"{self.base}candidates/", {"handle": "someone"}, format="json")
        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.json()["code"], "kol_round_missing")

    def test_rename_creator(self):
        from .kol_nominations import ensure_round

        ensure_round(self.edition)
        round_ = open_judging(self.edition, self.creators)
        target = self.creators[0]
        answer = self.admin.patch(f"/polls/admin/kol-nominations/{self.edition.slug}/creators/{target.pk}/",
                                  {"name": "JOKKIE"}, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        judge = add_judge(self.edition)
        client = APIClient()
        payload = judge_door(client, self.edition, new_judge_code(judge)).json()
        self.assertIn("JOKKIE", [n["name"] for n in payload["awards"][0]["nominees"]])
        self.assertEqual(PollOption.objects.get(kol_nominee_link__creator=target,
                                                question=round_.poll.questions.order_by("order").first()).label,
                         "JOKKIE")
        answer = self.admin.patch(f"/polls/admin/kol-nominations/{self.edition.slug}/creators/{target.pk}/",
                                  {"name": "  "}, format="json")
        self.assertEqual(answer.status_code, 400)
        self.assertEqual(answer.json()["code"], "kol_bad_name")


# ── Task 4: the invitation (message and email) ──

import html as html_lib
import re

from afc_auth import outbox

from . import kol_emails
from .kol_messages import judge_code_email, judge_message_for
from .models import KolEmail

DASHES = re.compile("[\u2013\u2014]")


def inline_judge_sender():
    """kol_emails.start_sender replaced by an inline send with no waits (no thread in a test)."""
    return mock.patch.object(kol_emails, "start_sender",
                             lambda ids: kol_emails.send_code_emails(ids, sleep=lambda s: None))


class KolJudgeInvitationTests(TestCase):
    def setUp(self):
        cache.clear()
        outbox.drain()
        self.edition = kol_edition()
        self.creators = five_creators(self.edition)
        self.closes = timezone.now().replace(year=2026, month=12, day=13, hour=22, minute=59, second=0, microsecond=0)
        self.round = open_judging(self.edition, self.creators, closes_at=self.closes)
        self.admin = client_for(make_user("koljudgemailer", role="admin"))
        self.base = f"/polls/admin/kol-judging/{self.edition.slug}/"

    def test_judge_message_words(self):
        judge = add_judge(self.edition, name="Ada")
        text = judge_message_for(judge, "KOL-AAAA-BBBB", "https://x.test/awards/kol-2026/judge#KOL-AAAA-BBBB",
                                 self.closes, self.edition.title)
        for word in ("Hi Ada", "official invitation to judge", "Garena KOL Awards 2026", "not a third-party award",
                     "all five nominees", "5 points", "Every place you fill counts", "KOL-AAAA-BBBB",
                     "https://x.test/awards/kol-2026/judge#KOL-AAAA-BBBB", "13 December 2026, 22:59 (UTC)",
                     "yours alone", "private"):
            self.assertIn(word, text)
        self.assertNotIn("AFC", text)
        self.assertNotIn("African", text)
        self.assertIsNone(DASHES.search(text))
        undated = judge_message_for(judge, "KOL-AAAA-BBBB", "https://x.test/l", None, self.edition.title)
        self.assertIn("until judging closes", undated)

    def test_judge_email_words(self):
        judge = add_judge(self.edition, name="Ada", email="ada@example.com")
        link = "https://x.test/awards/kol-2026/judge#KOL-AAAA-BBBB"
        subject, body, language = judge_code_email(judge, "KOL-AAAA-BBBB", link, self.closes, self.edition.title)
        self.assertEqual(subject, "Official invitation: judge the Garena KOL Awards 2026")
        self.assertEqual(language, "en")
        text = html_lib.unescape(re.sub(r"<[^>]+>", " ", body))
        for word in ("Hi Ada,", "KOL-AAAA-BBBB", "Open my ranking", "5 points", "13 December 2026, 22:59 (UTC)",
                     "not a third-party award", "no other judge"):
            self.assertIn(word, " ".join(text.split()))
        self.assertIn(f'href="{link}"', body)
        self.assertIsNone(DASHES.search(body))
        from .kol_messages import JUDGE_HOSTED

        without_hosted = " ".join(text.split()).replace(" ".join(JUDGE_HOSTED.split()), "")
        self.assertNotIn("AFC", without_hosted.replace("African Free Fire Community", ""))

    def test_code_endpoint_answers_the_message(self):
        judge = add_judge(self.edition, name="Ada")
        made = self.admin.post(f"{self.base}judges/{judge.pk}/code/").json()
        self.assertIn(made["code"], made["message"])
        self.assertIn(made["link"], made["message"])
        self.assertEqual(self.admin.get(f"{self.base}judges/{judge.pk}/code/").json()["message"], made["message"])

    def test_judge_emails_queue_and_send(self):
        ada = add_judge(self.edition, name="Ada", email="ada@example.com")
        with inline_judge_sender():
            answer = self.admin.post(f"{self.base}emails/", {"judge_ids": [ada.pk]}, format="json")
        self.assertEqual(answer.status_code, 200, answer.content)
        self.assertEqual(answer.json(), {"queued": 1, "no_email": 0, "not_active": 0, "already_sending": 0})
        [mail] = outbox.drain()
        self.assertEqual(mail["to"], "ada@example.com")
        code = KolJudgeCode.objects.get(judge=ada, revoked_at__isnull=True)
        from .kol_nominations import unseal_code

        self.assertIn(unseal_code(code.code_sealed), mail["body"])
        row = KolEmail.objects.get(judge=ada)
        self.assertEqual((row.kind, row.status, row.creator_id), (KolEmail.JUDGE_CODE, KolEmail.SENT, None))
        body = self.admin.get(self.base).json()
        self.assertEqual(body["judges"][0]["last_email"]["status"], KolEmail.SENT)
        # A second send keeps the same code (an emailed code is not replaced behind the judge's back).
        with inline_judge_sender():
            self.admin.post(f"{self.base}emails/", {"judge_ids": [ada.pk]}, format="json")
        self.assertEqual(KolJudgeCode.objects.filter(judge=ada).count(), 1)

    def test_judge_without_email_not_queued(self):
        nobody = add_judge(self.edition, name="No Mail")
        off = add_judge(self.edition, name="Off", email="off@example.com", active=False)
        with inline_judge_sender():
            answer = self.admin.post(f"{self.base}emails/", {"judge_ids": [nobody.pk, off.pk]}, format="json")
        self.assertEqual(answer.json(), {"queued": 0, "no_email": 1, "not_active": 1, "already_sending": 0})
        self.assertEqual(outbox.drain(), [])
        self.assertFalse(KolEmail.objects.exists())
        for bad in ({}, {"judge_ids": []}, {"judge_ids": [True]}, {"judge_ids": "1"}):
            self.assertEqual(self.admin.post(f"{self.base}emails/", bad, format="json").json()["code"],
                             "kol_judging_bad_judge_ids")

    def test_email_after_code_revoked_fails_cleanly(self):
        ada = add_judge(self.edition, name="Ada", email="ada@example.com")
        new_judge_code(ada)
        row = KolEmail.objects.create(judge=ada, kind=KolEmail.JUDGE_CODE, to_address=ada.email)
        KolJudgeCode.objects.filter(judge=ada).update(revoked_at=timezone.now())
        kol_emails.send_code_emails([row.pk], sleep=lambda s: None)
        row.refresh_from_db()
        self.assertEqual((row.status, row.error), (KolEmail.FAILED, "kol_code_gone"))
        self.assertEqual(outbox.drain(), [])

    def test_creators_code_emails_untouched(self):
        """The creators' sender still sends a creator's code (the widened sender keeps their path)."""
        from .kol_nominations import ensure_round

        ensure_round(self.edition, opens_at=timezone.now() - timedelta(hours=1),
                     closes_at=timezone.now() + timedelta(days=1))
        new_code(self.creators[0])
        row = KolEmail.objects.create(creator=self.creators[0], kind=KolEmail.CODE, to_address="jokkie@example.com")
        kol_emails.send_code_emails([row.pk], sleep=lambda s: None)
        row.refresh_from_db()
        self.assertEqual(row.status, KolEmail.SENT)
        [mail] = outbox.drain()
        self.assertIn("/nominate#", mail["body"])


# ── Found in the Chrome walk, 12 Dec 2026: the judges' poll was listed in /a/polls (the creators' poll had the same
# hole on 26 Nov). A published judging poll would take votes through the ordinary submit door with no code. ──

from .tests import token_for


class KolJudgingPollIsSealedTests(TestCase):
    def setUp(self):
        cache.clear()
        self.edition = kol_edition()
        self.round = open_judging(self.edition, five_creators(self.edition))
        self.poll = self.round.poll
        self.admin = client_for(make_user("koljudgeseal", role="admin"))

    def test_not_in_admin_poll_list(self):
        answer = self.admin.get("/polls/admin/polls/?limit=100")
        self.assertEqual(answer.status_code, 200)
        self.assertNotIn(self.poll.slug, [row["slug"] for row in answer.json()["results"]])

    def test_poll_builder_cannot_reach_it(self):
        base = f"/polls/admin/polls/{self.poll.slug}/"
        self.assertEqual(self.admin.get(base).status_code, 404)
        self.assertEqual(self.admin.patch(base, {"visibility": "public"}, format="json").status_code, 404)
        self.assertEqual(self.admin.put(f"{base}questions/", {"questions": []}, format="json").status_code, 404)
        self.assertEqual(self.admin.delete(base).status_code, 404)
        self.poll.refresh_from_db()
        self.assertEqual(self.poll.visibility, Poll.DRAFT)
        self.assertEqual(self.poll.questions.count(), 6)

    def test_published_by_hand_it_still_takes_no_ordinary_vote(self):
        Poll.objects.filter(pk=self.poll.pk).update(visibility=Poll.PUBLIC, opens_at=timezone.now() - timedelta(hours=1))
        question = self.poll.questions.order_by("order").first()
        option = question.options.first()
        answer = APIClient().post(
            f"/polls/{self.poll.slug}/responses/",
            {"answers": [{"question_id": question.question_id, "option_ids": [option.option_id]}]},
            format="json", **token_for(make_user("koljudgesealvoter")),
        )
        self.assertEqual(answer.status_code, 404)
        self.assertFalse(PollResponse.objects.filter(poll=self.poll).exists())


class KolCodeDoorPollsCatcherTests(TestCase):
    """THE CATCHER (owner rule R28: a fault seen twice gets a check). Every table that owns a poll behind a code door
    (a one to one from a Kol* model to Poll) must be named in views.KOL_POLL_LINKS, which _ordinary_polls() excludes,
    so a third kind of KOL round cannot be added and forgotten. Read off the models (R47), never by regex."""

    def test_every_kol_poll_owner_is_sealed(self):
        from django.db.models import OneToOneRel

        from .views import KOL_POLL_LINKS

        owners = {
            rel.get_accessor_name()
            for rel in Poll._meta.related_objects
            if isinstance(rel, OneToOneRel) and rel.related_model.__name__.startswith("Kol")
        }
        self.assertEqual(owners, set(KOL_POLL_LINKS))

    def test_ordinary_polls_exclude_each(self):
        from .kol_nominations import ensure_round
        from .views import _ordinary_polls

        edition = kol_edition()
        creators = five_creators(edition)
        sealed = {ensure_round(edition).poll.pk, open_judging(edition, creators).poll.pk}
        plain = Poll.objects.create(slug="plain-judging-check", title="Plain")
        ids = set(_ordinary_polls().values_list("pk", flat=True))
        self.assertFalse(sealed & ids)
        self.assertIn(plain.pk, ids)


# ── Nominee photos (#671 follow-up, owner 12 Dec 2026: "build everything else left"; design call 4 had left them out
# for time). One picture per CREATOR, owned by kol_nominations (admin_creator_photo), read live by the judge's ballot
# and the admin tab, so a creator nominated in three awards is uploaded once. ──

import shutil
import tempfile
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

PHOTO_ROOT = tempfile.mkdtemp(prefix="kol-photos-")


def png_upload(name="face.png", size=(64, 64), colour=(30, 160, 90)):
    from PIL import Image

    buffer = BytesIO()
    Image.new("RGB", size, colour).save(buffer, format="PNG")
    return SimpleUploadedFile(name, buffer.getvalue(), content_type="image/png")


@override_settings(MEDIA_ROOT=PHOTO_ROOT)
class KolCreatorPhotoTests(TestCase):
    def setUp(self):
        cache.clear()
        self.edition = kol_edition()
        self.creators = five_creators(self.edition)
        self.round = open_judging(self.edition, self.creators)
        self.admin = client_for(make_user("kolphotoadmin", role="admin"))
        self.creator = self.creators[0]
        self.url = f"/polls/admin/kol-nominations/{self.edition.slug}/creators/{self.creator.pk}/photo/"

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(PHOTO_ROOT, ignore_errors=True)

    def upload(self, upload=None, client=None, url=None):
        return (client or self.admin).post(url or self.url, {"photo": upload or png_upload()}, format="multipart")

    def test_upload_stores_one_reencoded_opaque_picture(self):
        answer = self.upload(png_upload("../../evil.php.png"))
        self.assertEqual(answer.status_code, 200, answer.content)
        self.creator.refresh_from_db()
        name = self.creator.photo.name
        self.assertRegex(name, r"^kol/creators/[0-9a-f]{32}\.jpg$")          # opaque, re-encoded as JPEG (R87)
        self.assertTrue(self.creator.photo.storage.exists(name))
        body = answer.json()
        self.assertEqual(body["creator_id"], self.creator.pk)
        self.assertTrue(body["photo"].startswith("http"))
        self.assertTrue(body["photo"].endswith(name))

    def test_ballot_and_admin_tab_read_the_photo_live(self):
        photo = self.upload().json()["photo"]
        judge = add_judge(self.edition, email="photojudge@example.com")
        client = APIClient()
        self.assertEqual(judge_door(client, self.edition, new_judge_code(judge)).status_code, 200)
        for award in judge_ballot(client, self.edition).json()["awards"]:
            for nominee in award["nominees"]:
                expected = photo if nominee["name"] == self.creator.name else ""
                self.assertEqual(nominee["photo"], expected)
        tab = self.admin.get(f"/polls/admin/kol-judging/{self.edition.slug}/").json()
        for award in tab["awards"]:
            for nominee in award["nominees"]:
                self.assertEqual(nominee["photo"], photo if nominee["creator_id"] == self.creator.pk else "")

    def test_replace_removes_the_old_file_and_delete_clears(self):
        self.upload()
        self.creator.refresh_from_db()
        first = self.creator.photo.name
        self.assertEqual(self.upload(png_upload(colour=(200, 40, 40))).status_code, 200)
        self.creator.refresh_from_db()
        second = self.creator.photo.name
        self.assertNotEqual(first, second)
        self.assertFalse(self.creator.photo.storage.exists(first))
        gone = self.admin.delete(self.url)
        self.assertEqual(gone.status_code, 200, gone.content)
        self.assertEqual(gone.json()["photo"], "")
        self.creator.refresh_from_db()
        self.assertFalse(self.creator.photo)
        self.assertFalse(self.creator.photo.storage.exists(second))

    def test_refusals_carry_codes(self):
        bad = self.upload(SimpleUploadedFile("face.png", b"<html><script>x</script></html>", content_type="image/png"))
        self.assertEqual(bad.status_code, 400)
        self.assertEqual(bad.json()["code"], "not_an_image")
        empty = self.admin.post(self.url, {}, format="multipart")
        self.assertEqual(empty.status_code, 400)
        self.assertEqual(empty.json()["code"], "kol_photo_required")
        self.creator.refresh_from_db()
        self.assertFalse(self.creator.photo)

    def test_only_kol_admins_and_only_this_editions_creators(self):
        self.assertEqual(self.upload(client=APIClient()).status_code, 401)
        player = self.upload(client=client_for(make_user("kolphotoplayer")))
        self.assertEqual(player.status_code, 403)
        self.assertEqual(player.json()["code"], "kol_admin_only")
        other = kol_edition(slug="kol-photo-other")
        stranger = add_creators(other, names=("Elsewhere",))[0]
        wrong = self.upload(url=f"/polls/admin/kol-nominations/{self.edition.slug}/creators/{stranger.pk}/photo/")
        self.assertEqual(wrong.status_code, 404)
        self.assertEqual(wrong.json()["code"], "kol_creator_not_found")
        self.creator.refresh_from_db()
        stranger.refresh_from_db()
        self.assertFalse(self.creator.photo)
        self.assertFalse(stranger.photo)

    def test_service_is_the_one_writer(self):
        from .kol_nominations import clear_creator_photo, set_creator_photo

        self.assertEqual(set_creator_photo(self.creator, None), ("", "kol_photo_required"))
        url, code = set_creator_photo(self.creator, png_upload())
        self.assertIsNone(code)
        self.creator.refresh_from_db()
        self.assertTrue(url.endswith(self.creator.photo.name))
        name = self.creator.photo.name
        clear_creator_photo(self.creator)
        self.creator.refresh_from_db()
        self.assertFalse(self.creator.photo)
        self.assertFalse(self.creator.photo.storage.exists(name))
