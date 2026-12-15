"""
afc_polls.kol_judging - the KOL Awards judges' vote (owner, 11 Dec 2026, AFC inbox #671).

THE ASK
    Owner, 11 Dec 2026: "We need to build or add option for the judges of the kol awrds so they can also vote for their
    own nominees per category". Garena's process gives each winner's score as the numbers 40, the fans 30 and a panel
    of five BLIND judges 30. Owner's picks: "C", each judge RANKS ALL FIVE nominees in every award, 5 / 4 / 3 / 2 / 1
    points; and "1", a personal link and code per judge, no AFC account (the creators' code door, reused).
    Design: WEBSITE/tasks/kol-judges-design-2026-12-11.md. Plan: WEBSITE/tasks/plan-kol-judges-2026-12-11.md.

THE SHAPE (tables in afc_polls.models, bottom of the file)
    KolJudgingRound: one per KOL edition, owns the dates  ->  Poll (DRAFT, no edition, six RANKING questions)
    KolNominee: five per award, each a KolCreator of the edition  ->  PollOption (one per nominee per award)
    KolJudge: typed by an admin  ->  KolJudgeCode (hashed under "koljudge:", sealed; a new one revokes the old)
    A judge's ranking is ONE PollResponse with respondent = NULL and respondent_key = judge_key(round, judge), so the
    engine's unique (poll, respondent_key) index makes it one ballot per judge. Each ranked nominee is a PollAnswer
    whose value is {"position": n}, written through the engine's own answer check (views._validate_answers).

DECIDE ONCE (owner's hard rule: build through the model)
    The code alphabet, normalising, hashing, sealing, the door's per-connection limit, the cookie signing, the per-minute
    limit and CodeVoter all come from kol_nominations: a judge's code is the creators' code under another hash domain
    and another cookie, never a second implementation. The open / closed rule is KolNominationRound.state itself.
    POINTS, PANEL_SHARE and NOMINEES_PER_AWARD below are the only copies of those numbers.

WHY THE ENGINE'S OWN DOORS NEVER SEE THIS POLL
    The same reasons as the creators' poll (kol_nominations' header): a DRAFT with no edition is never listed, shown
    or voted on by a public door. The judges' door below is the only way in.

HOW THIS CONNECTS
    - models: AwardsEdition, Poll, PollQuestion, PollOption, PollResponse, PollAnswer, KolCreator (the nominees are
      creators of the edition's creators' round), KolJudgingRound, KolJudge, KolJudgeCode, KolNominee, KolEmail.
    - kol_nominations: AWARDS / AWARD_KEYS (the six awards and their order), the code, door, cookie and admin helpers.
    - kol_messages / kol_emails: the judge's invitation (copyable message and email).
    - Frontend: app/(user)/awards/[edition]/judge (the judge's page, lib/kolJudging.ts) and app/(a)/a/polls (the
      Judges tab, KolJudgesAdmin.tsx).
"""
import hashlib
import hmac

from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone
from rest_framework import status
from rest_framework.decorators import api_view, authentication_classes
from rest_framework.response import Response

from . import kol_nominations
from .kol_nominations import (
    AWARDS, CODE_LENGTH, CodeVoter, _code_hash, _cookie_seconds, _door_blocked, _door_failed, _minute_limited, _refuse,
    _seal, award_key, format_code, fresh_code_body, normalize_code, read_cookie_code_id, round_info, sign_cookie,
)
from .models import (
    AwardsEdition, KolCreator, KolJudgeCode, KolJudgingRound, KolNominee, Poll, PollAnswer, PollOption, PollQuestion,
    PollResponse,
)

# 1st place is worth 5 points down to 1 for 5th (owner's pick "C", 11 Dec 2026).
POINTS = (5, 4, 3, 2, 1)
NOMINEES_PER_AWARD = len(POINTS)
# The panel's share of each winner's score in Garena's process (numbers 40, fans 30, panel 30). A nominee put first by
# every judge who ranked in the award scores the whole share; one number if Garena counts it another way.
PANEL_SHARE = 30


class JudgingError(ValueError):
    """A refused change to the judges' round, carrying the refusal code the admin tab translates."""

    def __init__(self, message, code):
        super().__init__(message)
        self.code = code


def judging_poll_slug(edition):
    """The judges' poll slug. Never shown to anybody; it only has to be unique."""
    return f"kol-judging-{edition.slug}"[:140]


def judging_round_for_edition_slug(slug):
    """The judges' round of the edition with this slug, or None. Hidden editions included."""
    edition = AwardsEdition.objects.filter(slug=slug).first()
    if edition is None:
        return None
    return KolJudgingRound.objects.select_related("poll", "edition").filter(edition=edition).first()


def _nominee_counts(round_):
    """{question_id: how many nominees} for every award of the round (0 for an award with none)."""
    counts = {question_id: 0 for question_id in round_.poll.questions.values_list("question_id", flat=True)}
    for question_id in KolNominee.objects.filter(round=round_).values_list("question_id", flat=True):
        counts[question_id] = counts.get(question_id, 0) + 1
    return counts


def nominees_complete(round_):
    """True when every award has exactly NOMINEES_PER_AWARD nominees (design call 9: a judge never opens a
    half-built ballot)."""
    counts = _nominee_counts(round_)
    return bool(counts) and all(count == NOMINEES_PER_AWARD for count in counts.values())


@transaction.atomic
def ensure_judging_round(edition, opens_at=None, closes_at=None):
    """The judges' round of `edition`, created on first call with its DRAFT poll and six RANKING questions in the
    order of kol_nominations.AWARDS. Idempotent; dates are written only when given. Giving an opening date while any
    award lacks its five nominees raises JudgingError("kol_judging_nominees_incomplete"). Called by the admin tab
    (admin_round) and the tests."""
    round_ = KolJudgingRound.objects.select_for_update().select_related("poll").filter(edition=edition).first()
    if round_ is None:
        poll = Poll.objects.create(
            slug=judging_poll_slug(edition),
            title=f"{edition.title}: judges' ranking",
            kind=Poll.STANDARD,
            visibility=Poll.DRAFT,
            edition=None,
            results_visibility=Poll.ADMINS_ONLY,
            allow_edit_until_close=True,
        )
        round_ = KolJudgingRound.objects.create(edition=edition, poll=poll)

    have = set(round_.poll.questions.values_list("order", flat=True))
    for order, name in enumerate(AWARDS):
        if order not in have:
            PollQuestion.objects.create(
                poll=round_.poll, order=order, prompt=name,
                answer_type=PollQuestion.RANKING, config={"max_choices": NOMINEES_PER_AWARD},
            )

    if opens_at is not None and not nominees_complete(round_):
        raise JudgingError(f"Every award needs exactly {NOMINEES_PER_AWARD} nominees before judging can open.",
                           "kol_judging_nominees_incomplete")
    if opens_at is not None or closes_at is not None:
        if opens_at is not None:
            round_.opens_at = opens_at
        if closes_at is not None:
            round_.closes_at = closes_at
        round_.save(update_fields=["opens_at", "closes_at"])
    return round_


@transaction.atomic
def set_nominees(round_, question, creator_ids):
    """Replace the nominees of one award with `creator_ids`, in that order, and answer the new KolNominee rows.

    Refused (JudgingError) with kol_judging_nominees_locked once the round is open or closed (design call 3: a ranking
    can never point at a removed nominee); kol_judging_bad_nominees for anything that is not a list of distinct ids of
    switched-on creators of this edition, or more than five; kol_judging_nominees_incomplete for fewer than five once
    the round has an opening date (so a dated round always has its five everywhere). Each nominee gets a fresh
    PollOption labelled with the creator's name; pages read the name live off the creator."""
    locked = KolJudgingRound.objects.select_for_update().get(pk=round_.pk)
    if locked.state() != KolJudgingRound.NOT_OPEN:
        raise JudgingError("Nominees cannot change once judging has opened.", "kol_judging_nominees_locked")
    if question.poll_id != locked.poll_id:
        raise JudgingError("That award is not part of this round.", "kol_judging_bad_nominees")
    bad = JudgingError(f"Choose up to {NOMINEES_PER_AWARD} different creators of this edition.",
                       "kol_judging_bad_nominees")
    if not isinstance(creator_ids, list) or any(isinstance(value, bool) for value in creator_ids):
        raise bad
    try:
        ids = [int(value) for value in creator_ids]
    except (TypeError, ValueError):
        raise bad
    if len(ids) > NOMINEES_PER_AWARD or len(set(ids)) != len(ids):
        raise bad
    creators = {creator.pk: creator for creator in KolCreator.objects.filter(
        pk__in=ids, edition_id=locked.edition_id, active=True)}
    if len(creators) != len(ids):
        raise bad
    if locked.opens_at is not None and len(ids) != NOMINEES_PER_AWARD:
        raise JudgingError(f"Every award needs exactly {NOMINEES_PER_AWARD} nominees once judging has a date.",
                           "kol_judging_nominees_incomplete")

    # Deleting the options takes their KolNominee rows with them (one to one, CASCADE).
    PollOption.objects.filter(kol_nominee_link__question=question).delete()
    rows = []
    for order, creator_id in enumerate(ids):
        creator = creators[creator_id]
        option = PollOption.objects.create(question=question, order=order, label=creator.name)
        rows.append(KolNominee.objects.create(round=locked, question=question, creator=creator, option=option,
                                              order=order))
    return rows


# THE CODE (design 6.1). The creators' code exactly (kol_nominations: alphabet, normalising, hashing, sealing), under
# its own hash domain, so a creator's code typed at the judges' door is simply wrong, and the reverse.
JUDGE_CODE_DOMAIN = "koljudge"


@transaction.atomic
def new_judge_code(judge):
    """A fresh code for `judge`, in plain text ("KOL-XXXX-XXXX"). Revokes every live code the judge had, so a forwarded
    old code and its cookie stop at once; the ranking stays (it belongs to the judge: judge_key)."""
    KolJudgeCode.objects.filter(judge=judge, revoked_at__isnull=True).update(revoked_at=timezone.now())
    body, digest = fresh_code_body(KolJudgeCode, JUDGE_CODE_DOMAIN)
    KolJudgeCode.objects.create(judge=judge, code_hash=digest, code_sealed=_seal(body))
    return format_code(body)


def live_judge_code(round_, raw):
    """The live KolJudgeCode this text opens in `round_`, or None: wrong, revoked, another edition's, a creator's, or
    a switched-off judge's."""
    normalized = normalize_code(raw)
    if len(normalized) != CODE_LENGTH:
        return None
    return (
        KolJudgeCode.objects.select_related("judge")
        .filter(code_hash=_code_hash(normalized, JUDGE_CODE_DOMAIN), revoked_at__isnull=True,
                judge__edition_id=round_.edition_id, judge__active=True)
        .first()
    )


# THE COOKIE: the creators' cookie rule (kol_nominations.sign_cookie), with its own name, path and salt.
JUDGE_COOKIE_NAME = "kol_judge"
JUDGE_COOKIE_PATH = "/polls/kol-judging/"
JUDGE_COOKIE_SALT = "afc_polls.kol_judging"


def _set_judge_cookie(response, round_, code):
    return sign_cookie(response, name=JUDGE_COOKIE_NAME, path=JUDGE_COOKIE_PATH, salt=JUDGE_COOKIE_SALT,
                       code_id=code.code_id, seconds=_cookie_seconds(round_, timezone.now()))


def judge_from_cookie(request, round_):
    """(KolJudgeCode or None, refusal code). "" when the cookie opens a live code of an active judge of this round;
    "kol_code_replaced" when a newer code revoked it; else "kol_code_needed" (also for a judge switched off, whose
    codes stop at once)."""
    code_id = read_cookie_code_id(request, name=JUDGE_COOKIE_NAME, salt=JUDGE_COOKIE_SALT)
    if code_id is None:
        return None, "kol_code_needed"
    code = KolJudgeCode.objects.select_related("judge").filter(pk=code_id).first()
    if code is None or code.judge.edition_id != round_.edition_id or not code.judge.active:
        return None, "kol_code_needed"
    if code.revoked_at is not None:
        return None, "kol_code_replaced"
    return code, ""


def judge_key(round_, judge):
    """HMAC(the poll's tracking key, "koljudge:<id>"): the judge's PollResponse.respondent_key. Per JUDGE, never per
    code, so a reissued code opens the same ranking."""
    key = round_.poll.ensure_tracking_key().encode("utf-8")
    return hmac.new(key, f"koljudge:{judge.pk}".encode("utf-8"), hashlib.sha256).hexdigest()


# THE RANKING, as the page reads it. Speaks in nominee ids only: option ids never leave the server.
def _ranks_by_key(round_, keys=None):
    """{respondent_key: {question_id: [nominee_id, ...] in place order}} for the saved rankings of this round (only
    `keys` when given). The one reader of stored rankings: the judge's page (ballot_payload) and the results both
    read here, so the two can never disagree about what a judge ranked."""
    nominee_of = dict(KolNominee.objects.filter(round=round_).values_list("option_id", "nominee_id"))
    rows = PollAnswer.objects.filter(response__poll=round_.poll, response__status=PollResponse.SUBMITTED)
    if keys is not None:
        rows = rows.filter(response__respondent_key__in=list(keys))
    placed = {}
    for key, question_id, option_id, value in rows.values_list(
            "response__respondent_key", "question_id", "option_id", "value"):
        if option_id not in nominee_of:
            continue
        position = value.get("position") if isinstance(value, dict) else None
        placed.setdefault(key, {}).setdefault(question_id, []).append((position or 0, nominee_of[option_id]))
    return {
        key: {question_id: [nominee_id for _, nominee_id in sorted(entries)] for question_id, entries in awards.items()}
        for key, awards in placed.items()
    }


def _awards_done(ranks_by_question):
    """How many awards of one ranking have every nominee placed."""
    return sum(1 for ids in ranks_by_question.values() if len(ids) == NOMINEES_PER_AWARD)


def ballot_payload(round_, judge):
    """{round, me, awards, ranks, points, saved_at, complete, awards_done} for `judge`.

    Shown to the judge: their own name and ranking, the awards and their nominees (name, TikTok handle and photo,
    alphabetical: the page's "not ranked yet" order, so the admin's order never reads as a ranking). Never another
    judge, a count, the fans' vote or the numbers (design 6.2: the panel is blind)."""
    questions = list(round_.poll.questions.order_by("order"))
    nominees = {}
    for nominee in KolNominee.objects.filter(round=round_).select_related("creator"):
        nominees.setdefault(nominee.question_id, []).append(nominee)
    stored = _ranks_by_key(round_, [judge_key(round_, judge)]).get(judge_key(round_, judge), {})
    ranks = {str(question.question_id): stored.get(question.question_id, []) for question in questions}
    response = PollResponse.objects.filter(poll=round_.poll, respondent_key=judge_key(round_, judge)).first()
    done = _awards_done(stored)
    return {
        "round": round_info(round_),
        "me": {"name": judge.name},
        "awards": [
            {
                "question_id": question.question_id, "name": question.prompt, "key": award_key(question),
                "nominees": [
                    {"nominee_id": nominee.nominee_id, "name": nominee.creator.name,
                     "handle": nominee.creator.tiktok_handle,
                     "photo": kol_nominations.creator_photo_url(nominee.creator)}
                    for nominee in sorted(nominees.get(question.question_id, []),
                                          key=lambda row: (row.creator.name.lower(), row.nominee_id))
                ],
            }
            for question in questions
        ],
        "ranks": ranks,
        # What each place is worth (1st first), so the page shows "5 points" from this one copy, never its own.
        "points": list(POINTS),
        "saved_at": response.submitted_at if response is not None else None,
        # Progress only: every place a judge fills counts, complete or not (counted_judge_keys).
        "complete": bool(questions) and done == len(questions),
        "awards_done": done,
    }


# ENDPOINTS (afc_polls/urls.py, prefix polls/). No Bearer token: the judge is known by the code, then the cookie.
# @authentication_classes([]) for the reason kol_nominations gives above its own door (no CSRF demand from DRF's
# session auth; SameSite=Lax cookie and JSON bodies are the guard). Consumed by frontend
# app/(user)/awards/_kol/KolJudge.tsx through lib/kolJudging.ts.


def _no_judging():
    return _refuse("Judging not found", "kol_round_not_found", status.HTTP_404_NOT_FOUND)


def _code_needed(reason):
    return _refuse("Enter your code to open your ranking.", reason, status.HTTP_401_UNAUTHORIZED)


@api_view(["POST"])
@authentication_classes([])
def door(request, edition_slug):
    """POST polls/kol-judging/<edition_slug>/door/  {code}

    200 the judge's ballot payload + the kol_judge cookie; 400 kol_code_wrong (counted on the round); 429
    kol_code_too_many (10 wrong a connection a quarter hour, ONE bucket with the creators' door); 404
    kol_round_not_found. Answers in every state of the round so a judge can always see where things stand."""
    round_ = judging_round_for_edition_slug(edition_slug)
    if round_ is None:
        return _no_judging()
    if _door_blocked(request):
        return _refuse("Too many wrong codes. Try again in 15 minutes.", "kol_code_too_many",
                       status.HTTP_429_TOO_MANY_REQUESTS)
    code = live_judge_code(round_, request.data.get("code") if isinstance(request.data, dict) else None)
    if code is None:
        _door_failed(request)
        KolJudgingRound.objects.filter(pk=round_.pk).update(failed_attempts=F("failed_attempts") + 1)
        return _refuse("That code does not open a ranking. Check it and try again.", "kol_code_wrong")
    KolJudgeCode.objects.filter(pk=code.pk).update(last_used_at=timezone.now())
    return _set_judge_cookie(Response(ballot_payload(round_, code.judge), status=status.HTTP_200_OK), round_, code)


@api_view(["GET", "PUT"])
@authentication_classes([])
def ballot(request, edition_slug):
    """GET / PUT polls/kol-judging/<edition_slug>/ballot/  (kol_judge cookie)

    GET 200 the ballot payload. PUT {ranks: {"<question_id>": [nominee_id, ...] best first}, device_key?} saves the
    whole sheet (an award left out or empty is saved unranked; partial awards are kept) and answers the payload. 400
    kol_judging_bad_ranks, 403 kol_judging_not_open / kol_judging_closed, 429 kol_save_too_many. Both: 401
    kol_code_needed / kol_code_replaced; 404 kol_round_not_found."""
    round_ = judging_round_for_edition_slug(edition_slug)
    if round_ is None:
        return _no_judging()
    code, reason = judge_from_cookie(request, round_)
    if code is None:
        return _code_needed(reason)
    if request.method == "PUT":
        return _save(request, round_, code)
    return Response(ballot_payload(round_, code.judge), status=status.HTTP_200_OK)


@api_view(["POST"])
@authentication_classes([])
def signout(request, edition_slug):
    """POST polls/kol-judging/<edition_slug>/signout/: forgets the cookie ("Not you? Use another code")."""
    response = Response({"message": "Signed out of the ranking"}, status=status.HTTP_200_OK)
    response.delete_cookie(JUDGE_COOKIE_NAME, path=JUDGE_COOKIE_PATH, samesite="Lax")
    return response


# SAVING A RANKING. One PollResponse per judge (judge_key), the whole sheet replaced on each save, written through the
# engine's own answer check (views._validate_answers: a RANKING answer stores {"position": n} per row).
class _BadRanks(ValueError):
    pass


def _closed_refusal(round_):
    state = round_.state()
    if state == KolJudgingRound.CLOSED:
        return _refuse("Judging is closed.", "kol_judging_closed", status.HTTP_403_FORBIDDEN)
    if state == KolJudgingRound.NOT_OPEN:
        return _refuse("Judging has not opened yet.", "kol_judging_not_open", status.HTTP_403_FORBIDDEN)
    return None


def _clean_ranks(round_, raw):
    """{question_id: [nominee_id, ...]} from the posted ranks, or raise _BadRanks. Every id must be a whole number,
    a nominee OF THAT AWARD, at most once, at most five per award; an award not of this round is refused. Nothing is
    repaired silently: a ranking is a judge's decision, so a malformed one is refused whole and nothing is saved."""
    if not isinstance(raw, dict):
        raise _BadRanks()
    question_ids = set(round_.poll.questions.values_list("question_id", flat=True))
    award_of = dict(KolNominee.objects.filter(round=round_).values_list("nominee_id", "question_id"))
    cleaned = {}
    for key, values in raw.items():
        try:
            question_id = int(key)
        except (TypeError, ValueError):
            raise _BadRanks()
        if question_id not in question_ids or not isinstance(values, list):
            raise _BadRanks()
        if not all(isinstance(value, int) and not isinstance(value, bool) for value in values):
            raise _BadRanks()
        if (len(values) > NOMINEES_PER_AWARD or len(set(values)) != len(values)
                or any(award_of.get(value) != question_id for value in values)):
            raise _BadRanks()
        cleaned[question_id] = list(values)
    return cleaned


@transaction.atomic
def _write_ranks(request, round_, judge, ranks):
    """Write `ranks` ({question_id: [nominee_id]}) as this judge's one ballot. Refusals have all happened before."""
    from .views import _validate_answers       # the engine's own answer check; imported late, views imports a lot
    from . import vote_tracking

    poll = round_.poll
    questions = list(poll.questions.all())
    option_of = dict(KolNominee.objects.filter(round=round_).values_list("nominee_id", "option_id"))
    raw = [{"question_id": question_id, "option_ids": [option_of[nid] for nid in ids]}
           for question_id, ids in ranks.items() if ids]
    cleaned = {}
    if raw:
        cleaned, error_message = _validate_answers(poll, raw, questions)
        if error_message:                         # unreachable after _clean_ranks; kept as the engine's last word
            raise _BadRanks()

    key = judge_key(round_, judge)
    now = timezone.now()
    response = PollResponse.objects.select_for_update().filter(poll=poll, respondent_key=key).first()
    if response is None:
        try:
            with transaction.atomic():
                response = PollResponse.objects.create(poll=poll, respondent=None, respondent_key=key)
        except IntegrityError:                    # the same judge saving from two phones at once: last one wins
            response = PollResponse.objects.select_for_update().get(poll=poll, respondent_key=key)
    voter = CodeVoter(pk=f"koljudge:{judge.pk}")
    response.respondent = None
    response.status = PollResponse.SUBMITTED
    response.submitted_at = now
    response.path_snapshot = [question.question_id for question in questions]
    response.eligibility_snapshot = {}
    vote_tracking.capture(poll, request, voter, response, now)
    response.save()
    vote_tracking.record_sheet_open(poll, voter)
    response.answers.all().delete()
    PollAnswer.objects.bulk_create([
        PollAnswer(response=response, question_id=question_id, option_id=row["option_id"], value=row["value"],
                   created_at=now)
        for question_id, rows in cleaned.items()
        for row in rows
    ])


def _save(request, round_, code):
    """PUT body {ranks, device_key?} for the judge behind `code`."""
    refusal = _closed_refusal(round_)
    if refusal:
        return refusal
    # The creators' per-code save limit, read at call time (one number, decided once in kol_nominations).
    if _minute_limited("kol_judge_save", code, kol_nominations.SAVES_PER_MINUTE):
        return _refuse("Saving too fast. Wait a moment.", "kol_save_too_many", status.HTTP_429_TOO_MANY_REQUESTS)
    data = request.data if isinstance(request.data, dict) else {}
    try:
        if "ranks" not in data:
            raise _BadRanks()
        _write_ranks(request, round_, code.judge, _clean_ranks(round_, data.get("ranks")))
    except _BadRanks:
        return _refuse("That ranking is not on this ballot. Reload the page and try again.", "kol_judging_bad_ranks")
    KolJudgeCode.objects.filter(pk=code.pk).update(last_used_at=timezone.now())
    return Response(ballot_payload(round_, code.judge), status=status.HTTP_200_OK)


# RESULTS (design 6.3). Read at the moment of asking, never stored: a judge switched off simply does not count, and no
# flag can drift from the rankings.
# EVERY PICK COUNTS, from an unfinished ballot too (owner, 15 Dec 2026, inbox #674: "it should use what was picked").
# This replaced design call 2 (a ballot counted only with all six awards fully ranked), which threw away a judge's real
# picks. The unit is one judge in ONE AWARD: an award is scored over the judges who placed somebody in it, so an award a
# judge left empty costs its nominees nothing, and a nominee left out of an award they did rank gets no points there.
def _counted_rankings(round_):
    """{respondent_key: {question_id: [nominee_id, ...]}}: every pick that COUNTS, i.e. what an ACTIVE judge of this
    edition placed. A judge who saved nothing is not in it, nor is an award they left empty."""
    from .models import KolJudge

    return _ranks_by_key(round_, {
        judge_key(round_, judge) for judge in KolJudge.objects.filter(edition_id=round_.edition_id, active=True)})


def counted_judge_keys(round_):
    """The respondent keys of the judges whose picks count: active, with at least one nominee placed (#674)."""
    return set(_counted_rankings(round_))


def results(round_):
    """[{question_id, name, key, judges, nominees: [...]}] one per award in order. judges: how many judges placed at
    least one nominee in THIS award. Each nominee: {nominee_id, creator_id, name, handle, points, firsts,
    average_place, panel_score, place}, sorted by points, then firsts, then name.

    points: POINTS[place - 1] summed over the judges who placed them. panel_score: points / (5 x judges) x PANEL_SHARE
    (a nominee put first by every judge of the award scores the whole 30), 0 with no judge. average_place: over the
    judges who placed them, None when nobody did. place: by points only, so equal points share a place (design: ties
    shown as ties, no tie-break invented; Garena's rule sends a tie to the panel, then the numbers). Read by the admin
    tab and the CSV only."""
    counted = _counted_rankings(round_).values()
    out = []
    for question in round_.poll.questions.order_by("order"):
        rankings = [awards[question.question_id] for awards in counted if awards.get(question.question_id)]
        judges = len(rankings)
        best = POINTS[0] * judges
        rows = []
        for nominee in KolNominee.objects.filter(round=round_, question=question).select_related("creator"):
            places = [ids.index(nominee.nominee_id) + 1 for ids in rankings if nominee.nominee_id in ids]
            points = sum(POINTS[place - 1] for place in places)
            rows.append({
                "nominee_id": nominee.nominee_id, "creator_id": nominee.creator_id, "name": nominee.creator.name,
                "handle": nominee.creator.tiktok_handle, "points": points, "firsts": places.count(1),
                "average_place": round(sum(places) / len(places), 2) if places else None,
                "panel_score": round(points / best * PANEL_SHARE, 2) if best else 0,
            })
        rows.sort(key=lambda row: (-row["points"], -row["firsts"], row["name"].lower()))
        for index, row in enumerate(rows):
            row["place"] = rows[index - 1]["place"] if index and row["points"] == rows[index - 1]["points"] else index + 1
        out.append({"question_id": question.question_id, "name": question.prompt, "key": award_key(question),
                    "judges": judges, "nominees": rows})
    return out


# ADMIN (AFC poll admins, and Garena's KOL staff on an edition that has a creators' round: the creators' round's own
# gate, kol_nominations._admin_edition / permissions.can_run_kol_round). Consumed by frontend
# app/(a)/a/polls/_components/KolJudgesAdmin.tsx through lib/kolJudging.ts.
#   GET   polls/admin/kol-judging/<edition_slug>/                            the round, nominees, judges, results
#   POST  polls/admin/kol-judging/<edition_slug>/                            {opens_at?, closes_at?}: set judging up
#   PUT   polls/admin/kol-judging/<edition_slug>/nominees/<question_id>/     {creator_ids}: one award's five nominees
#   POST  polls/admin/kol-judging/<edition_slug>/candidates/                 {handle, name?}: a nominee not yet a creator
#   POST  polls/admin/kol-judging/<edition_slug>/judges/                     {name, email?, whatsapp?}: add a judge
#   PATCH polls/admin/kol-judging/<edition_slug>/judges/<judge_id>/          {name?, email?, whatsapp?, active?}
#   GET / POST polls/admin/kol-judging/<edition_slug>/judges/<judge_id>/code/   copy the live code / make a new one
#   POST  polls/admin/kol-judging/<edition_slug>/emails/                     {judge_ids}: email the invitations
#   GET   polls/admin/kol-judging/<edition_slug>/results.csv                 the points and every ranking (Garena's file)
# Admins see every judge's ranking (design call 5); a judge never does.
JUDGE_NAME_MAX = 120


def judge_link(edition, code):
    """A judge's personal link: the code after "#" so it never reaches a server log (as the creators' ballot_link)."""
    return f"{kol_nominations._frontend_origin()}/awards/{edition.slug}/judge#{code}"


def _admin_payload(edition):
    from .kol_emails import last_judge_emails
    from .models import KolJudge

    round_ = KolJudgingRound.objects.select_related("poll", "edition").filter(edition=edition).first()
    judges = list(KolJudge.objects.filter(edition=edition))
    live_codes = dict(KolJudgeCode.objects.filter(judge__edition=edition, revoked_at__isnull=True)
                      .values_list("judge_id", "code_id"))
    last_used = {}
    for judge_id, at in (KolJudgeCode.objects.filter(judge__edition=edition).exclude(last_used_at=None)
                         .values_list("judge_id", "last_used_at")):
        last_used[judge_id] = max(at, last_used.get(judge_id, at))
    emails = last_judge_emails([judge.pk for judge in judges])
    stored, counted, awards = {}, set(), []
    if round_ is not None:
        stored = _ranks_by_key(round_, [judge_key(round_, judge) for judge in judges])
        counted = counted_judge_keys(round_)
        nominees = {}
        for nominee in KolNominee.objects.filter(round=round_).select_related("creator").order_by("order"):
            nominees.setdefault(nominee.question_id, []).append(nominee)
        awards = [
            {"question_id": question.question_id, "name": question.prompt, "key": award_key(question),
             "nominees": [{"nominee_id": n.nominee_id, "creator_id": n.creator_id, "name": n.creator.name,
                           "handle": n.creator.tiktok_handle,
                           "photo": kol_nominations.creator_photo_url(n.creator)}
                          for n in nominees.get(question.question_id, [])]}
            for question in round_.poll.questions.order_by("order")
        ]

    def judge_row(judge):
        key = judge_key(round_, judge) if round_ is not None else ""
        ranks = stored.get(key, {})
        return {
            "judge_id": judge.pk, "name": judge.name, "email": judge.email, "whatsapp": judge.whatsapp,
            "active": judge.active, "code_id": live_codes.get(judge.pk), "last_used_at": last_used.get(judge.pk),
            "awards_done": _awards_done(ranks), "counts": key in counted,
            "ranks": {str(question_id): ids for question_id, ids in ranks.items()},
            "last_email": emails.get(judge.pk),
        }

    return {
        "edition": {"slug": edition.slug, "title": edition.title, "hidden": edition.hidden},
        "round": None if round_ is None else {
            "state": round_.state(), "opens_at": round_.opens_at, "closes_at": round_.closes_at,
            "failed_attempts": round_.failed_attempts,
        },
        "awards": awards,
        "judges": [judge_row(judge) for judge in judges],
        "results": results(round_) if round_ is not None else [],
        "counted": len(counted),
        "points": list(POINTS),
        "panel_share": PANEL_SHARE,
    }


def _admin(request, edition_slug):
    """(edition, refusal): the creators' round's own admin gate, never a second one."""
    return kol_nominations._admin_edition(request, edition_slug)


@api_view(["GET", "POST"])
def admin_round(request, edition_slug):
    """GET the judges' round, its nominees, the judges (progress, code, last email, their ranking) and the results.
    POST {opens_at?, closes_at?} sets judging up (idempotent, ensure_judging_round) and writes the dates given; 400
    kol_bad_dates (unreadable, or a close not after the open), kol_judging_nominees_incomplete (an opening date while
    an award lacks its five). Auth: AFC poll admins and KOL admins (401 need_signed, 403 kol_admin_only, 404
    awards_edition_not_found). Consumed by KolJudgesAdmin.tsx (kolJudgingAdminApi.get / setUp)."""
    edition, refusal = _admin(request, edition_slug)
    if refusal:
        return refusal
    if request.method == "POST":
        from .views import PollFieldError, _parse_moment

        data = request.data if isinstance(request.data, dict) else {}
        try:
            opens_at = _parse_moment(data.get("opens_at"), "opens_at")
            closes_at = _parse_moment(data.get("closes_at"), "closes_at")
        except PollFieldError as error:
            return _refuse(str(error), "kol_bad_dates")
        current = KolJudgingRound.objects.filter(edition=edition).first()
        effective_open = opens_at or (current.opens_at if current else None)
        effective_close = closes_at or (current.closes_at if current else None)
        if effective_open and effective_close and effective_close <= effective_open:
            return _refuse("Judging must close after it opens.", "kol_bad_dates")
        try:
            ensure_judging_round(edition, opens_at=opens_at, closes_at=closes_at)
        except JudgingError as error:
            return _refuse(str(error), error.code)
    return Response(_admin_payload(edition), status=status.HTTP_200_OK)


@api_view(["PUT"])
def admin_nominees(request, edition_slug, question_id):
    """PUT {creator_ids: [int]} -> the payload: one award's nominees, in that order (set_nominees). Sets judging up
    first when it is not yet. 400 kol_judging_bad_nominees / kol_judging_nominees_incomplete, 409
    kol_judging_nominees_locked (judging has opened), 404 kol_judging_award_not_found. Consumed by KolJudgesAdmin.tsx
    (kolJudgingAdminApi.setNominees)."""
    edition, refusal = _admin(request, edition_slug)
    if refusal:
        return refusal
    round_ = ensure_judging_round(edition)
    question = round_.poll.questions.filter(pk=question_id).first()
    if question is None:
        return _refuse("Award not found", "kol_judging_award_not_found", status.HTTP_404_NOT_FOUND)
    data = request.data if isinstance(request.data, dict) else {}
    try:
        set_nominees(round_, question, data.get("creator_ids"))
    except JudgingError as error:
        locked = error.code == "kol_judging_nominees_locked"
        return _refuse(str(error), error.code, status.HTTP_409_CONFLICT if locked else status.HTTP_400_BAD_REQUEST)
    return Response(_admin_payload(edition), status=status.HTTP_200_OK)


@api_view(["POST"])
def admin_candidates(request, edition_slug):
    """POST {handle, name?} -> {creator_id, name, handle, created} (design call 8: a nominee who was never on the list
    nor written in). The handle (or a pasted profile link) is looked up in the edition's creators' round; nobody has
    it -> a write-in is made through the round's own kol_nominations._create_write_in (the ONE way a candidate is made;
    added_by NULL: an admin added them). 400 kol_bad_handle, kol_handle_unavailable (switched off), kol_round_missing
    (the edition has no creators' round). Consumed by KolJudgesAdmin.tsx (kolJudgingAdminApi.addCandidate)."""
    from .models import KolNominationRound

    edition, refusal = _admin(request, edition_slug)
    if refusal:
        return refusal
    creators_round = KolNominationRound.objects.select_related("poll").filter(edition=edition).first()
    if creators_round is None:
        return _refuse("Set the creators' round up first.", "kol_round_missing")
    data = request.data if isinstance(request.data, dict) else {}
    handle = kol_nominations.handle_from_text(data.get("handle"))
    bad_handle = _refuse("Type their TikTok @handle: letters, numbers, _ and . only.", "kol_bad_handle")
    if not handle:
        return bad_handle
    candidate, unavailable = kol_nominations._candidate_for_handle(creators_round, handle)
    if unavailable:
        return _refuse("That person has been taken out of this round.", unavailable)
    created = False
    if candidate is None:
        if not kol_nominations.HANDLE_RE.match(handle):
            return bad_handle
        try:
            candidate = kol_nominations._create_write_in(
                creators_round, None, handle, kol_nominations._clean_name(data.get("name"), handle))
            created = True
        except IntegrityError:                       # added from two tabs in the same instant: one row
            candidate, unavailable = kol_nominations._candidate_for_handle(creators_round, handle)
            if candidate is None:
                return _refuse("That person has been taken out of this round.", "kol_handle_unavailable")
    return Response({"creator_id": candidate.pk, "name": candidate.name, "handle": candidate.tiktok_handle,
                     "created": created}, status=status.HTTP_200_OK)


def _clean_judge_name(raw):
    """A judge's name: control characters out, runs of spaces folded; "" when empty or longer than JUDGE_NAME_MAX
    (refused, never cut: a judge's name goes on Garena's file)."""
    text = kol_nominations._CONTROL_CHARS.sub("", raw) if isinstance(raw, str) else ""
    text = " ".join(text.split())
    return text if 0 < len(text) <= JUDGE_NAME_MAX else ""


def _judge_fields(data, partial):
    """({field: value}, refusal) for the judge fields in `data`. `partial` (PATCH) validates only the keys sent."""
    fields = {}
    if not partial or "name" in data:
        name = _clean_judge_name(data.get("name"))
        if not name:
            return None, _refuse(f"Type the judge's name (at most {JUDGE_NAME_MAX} characters).",
                                 "kol_judging_bad_name")
        fields["name"] = name
    for key, cleaner in (("email", kol_nominations.clean_email), ("whatsapp", kol_nominations.clean_whatsapp)):
        if key in data:
            value, problem = cleaner(data.get(key))
            if problem:
                return None, _refuse(kol_nominations.CONTACT_REFUSALS[problem], problem)
            fields[key] = value
    if "active" in data:
        if not isinstance(data.get("active"), bool):
            return None, _refuse("active must be true or false", "kol_bad_active")
        fields["active"] = data["active"]
    return fields, None


@api_view(["POST"])
def admin_judges(request, edition_slug):
    """POST {name, email?, whatsapp?} -> the payload with the new judge. Email and WhatsApp are validated like the
    creators' (kol_nominations.clean_email / clean_whatsapp). 400 kol_judging_bad_name, kol_bad_email,
    kol_bad_whatsapp, kol_whatsapp_country_code. Consumed by KolJudgesAdmin.tsx (kolJudgingAdminApi.addJudge)."""
    from .models import KolJudge

    edition, refusal = _admin(request, edition_slug)
    if refusal:
        return refusal
    data = request.data if isinstance(request.data, dict) else {}
    fields, refusal = _judge_fields({key: data.get(key) for key in ("name", "email", "whatsapp") if key in data},
                                    partial=False)
    if refusal:
        return refusal
    KolJudge.objects.create(edition=edition, **fields)
    return Response(_admin_payload(edition), status=status.HTTP_200_OK)


def _edition_judge(edition, judge_id):
    from .models import KolJudge

    return KolJudge.objects.filter(pk=judge_id, edition=edition).first()


def _no_judge():
    return _refuse("Judge not found", "kol_judge_not_found", status.HTTP_404_NOT_FOUND)


@api_view(["PATCH"])
def admin_judge(request, edition_slug, judge_id):
    """PATCH {name?, email?, whatsapp?, active?} -> the payload. Switching a judge off revokes their live codes at
    once (their cookie stops) and takes their ranking out of the results; switching them back on needs a new code.
    "" clears the email or WhatsApp. 400 as admin_judges plus kol_bad_active; 404 kol_judge_not_found (also for
    another edition's judge). Consumed by KolJudgesAdmin.tsx (kolJudgingAdminApi.updateJudge)."""
    edition, refusal = _admin(request, edition_slug)
    if refusal:
        return refusal
    judge = _edition_judge(edition, judge_id)
    if judge is None:
        return _no_judge()
    data = request.data if isinstance(request.data, dict) else {}
    fields, refusal = _judge_fields(data, partial=True)
    if refusal:
        return refusal
    for key, value in fields.items():
        setattr(judge, key, value)
    if fields:
        judge.save(update_fields=list(fields))
    if fields.get("active") is False:
        KolJudgeCode.objects.filter(judge=judge, revoked_at__isnull=True).update(revoked_at=timezone.now())
    return Response(_admin_payload(edition), status=status.HTTP_200_OK)


def _code_answer(edition, judge, plain):
    from .kol_messages import judge_message_for

    round_ = KolJudgingRound.objects.filter(edition=edition).first()
    link = judge_link(edition, plain)
    answer = Response({
        "code": plain, "link": link,
        "message": judge_message_for(judge, plain, link, round_.closes_at if round_ else None, edition.title),
    }, status=status.HTTP_200_OK)
    answer["Cache-Control"] = "no-store"
    return answer


@api_view(["GET", "POST"])
def admin_judge_code(request, edition_slug, judge_id):
    """GET / POST polls/admin/kol-judging/<edition_slug>/judges/<judge_id>/code/

    POST makes a NEW code for the judge (revoking the old one; their ranking stays) and answers {code, link, message}
    (message: the copyable invitation, kol_messages.judge_message_for).
    GET reads the live code back from its sealed copy, same answer. Cache-Control: no-store, never logged. 404
    kol_code_not_found (no live code) / kol_code_unreadable / kol_judge_not_found; 400 kol_judging_judge_off (a judge
    switched off gets no code). Consumed by KolJudgesAdmin.tsx (kolJudgingAdminApi.newCode / readCode)."""
    edition, refusal = _admin(request, edition_slug)
    if refusal:
        return refusal
    judge = _edition_judge(edition, judge_id)
    if judge is None:
        return _no_judge()
    if request.method == "POST":
        if not judge.active:
            return _refuse("Switch the judge back on first.", "kol_judging_judge_off")
        return _code_answer(edition, judge, new_judge_code(judge))
    code = (KolJudgeCode.objects.filter(judge=judge, revoked_at__isnull=True)
            .order_by("-created_at", "-code_id").first())
    if code is None:
        return _refuse("Code not found", "kol_code_not_found", status.HTTP_404_NOT_FOUND)
    plain = kol_nominations.unseal_code(code.code_sealed)
    if not plain:
        return _refuse("This code cannot be read back. Make a new one.", "kol_code_unreadable",
                       status.HTTP_404_NOT_FOUND)
    return _code_answer(edition, judge, plain)


def _cell(value):
    """A CSV cell that a spreadsheet will not run as a formula (a name typed as "=..." stays text)."""
    text = "" if value is None else str(value)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@") else text


@api_view(["GET"])
def admin_results_csv(request, edition_slug):
    """GET polls/admin/kol-judging/<edition_slug>/results.csv -> text/csv attachment (Garena's sign-off file). First
    block: per award per nominee, place, points, firsts, average place, panel score out of 30, and how many judges
    the award is scored over. A blank row. Second block: per judge with a saved ranking, per award, the names in place
    order and whether they count (yes: an active judge placed somebody in that award). 400
    kol_judging_missing before judging is set up. Consumed by KolJudgesAdmin.tsx (kolJudgingAdminApi.resultsCsv)."""
    import csv
    import io

    from django.http import HttpResponse

    from .models import KolJudge

    edition, refusal = _admin(request, edition_slug)
    if refusal:
        return refusal
    round_ = KolJudgingRound.objects.select_related("poll").filter(edition=edition).first()
    if round_ is None:
        return _refuse("Set judging up first.", "kol_judging_missing")
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["award", "place", "name", "tiktok_handle", "points", "firsts", "average_place",
                     f"panel_score_out_of_{PANEL_SHARE}", "judges_counted"])
    for award in results(round_):
        for row in award["nominees"]:
            writer.writerow([_cell(award["name"]), row["place"], _cell(row["name"]), _cell(row["handle"]),
                             row["points"], row["firsts"],
                             "" if row["average_place"] is None else row["average_place"], row["panel_score"],
                             award["judges"]])
    writer.writerow([])
    writer.writerow(["judge", "award", "1st", "2nd", "3rd", "4th", "5th", "counts"])
    counted = counted_judge_keys(round_)
    names = {nominee.nominee_id: nominee.creator.name
             for nominee in KolNominee.objects.filter(round=round_).select_related("creator")}
    judges = list(KolJudge.objects.filter(edition=edition))
    stored = _ranks_by_key(round_, [judge_key(round_, judge) for judge in judges])
    for judge in judges:
        key = judge_key(round_, judge)
        if key not in stored:
            continue
        for question in round_.poll.questions.order_by("order"):
            placed = [names.get(nid, "") for nid in stored[key].get(question.question_id, [])]
            counts = "yes" if key in counted and placed else "no"
            placed += [""] * (NOMINEES_PER_AWARD - len(placed))
            writer.writerow([_cell(judge.name), _cell(question.prompt), *[_cell(name) for name in placed],
                             counts])
    answer = HttpResponse("﻿" + buffer.getvalue(), content_type="text/csv; charset=utf-8")
    answer["Content-Disposition"] = f'attachment; filename="kol-judging-{edition.slug}.csv"'
    answer["Cache-Control"] = "no-store"
    return answer


@api_view(["POST"])
def admin_judge_emails(request, edition_slug):
    """POST polls/admin/kol-judging/<edition_slug>/emails/  {judge_ids: [int]}

    Email each chosen judge their invitation, personal code and link (kol_emails, the creators' paced sender). Only
    switched-on judges with an address are emailed; a judge with no live readable code gets one first; a judge whose
    invitation is still on its way is not queued twice; a judge's live code is never replaced by sending again.
    Answers at once {queued, no_email, not_active, already_sending}; the tab reads each judge's last_email. 400
    kol_judging_bad_judge_ids. The owner sees a preview before any judge is emailed (design 6.4: a ship step).
    Consumed by KolJudgesAdmin.tsx (kolJudgingAdminApi.sendEmails)."""
    from .kol_emails import judges_queued_now, queue_judge_emails
    from .models import KolJudge
    from .views import _user_from_request

    edition, refusal = _admin(request, edition_slug)
    if refusal:
        return refusal
    data = request.data if isinstance(request.data, dict) else {}
    raw = data.get("judge_ids")
    bad = _refuse("Choose at least one judge.", "kol_judging_bad_judge_ids")
    if not isinstance(raw, list) or not raw or not all(isinstance(v, int) and not isinstance(v, bool) for v in raw):
        return bad
    chosen = list(KolJudge.objects.filter(edition=edition, pk__in=set(raw)))
    active = [judge for judge in chosen if judge.active]
    with_address = [judge for judge in active if judge.email]
    sending = judges_queued_now(judge.pk for judge in with_address)
    ready = [judge for judge in with_address if judge.pk not in sending]
    for judge in ready:
        code = (KolJudgeCode.objects.filter(judge=judge, revoked_at__isnull=True)
                .order_by("-created_at", "-code_id").first())
        if code is None or not kol_nominations.unseal_code(code.code_sealed):
            new_judge_code(judge)
    queue_judge_emails(ready, _user_from_request(request))
    return Response({
        "queued": len(ready),
        "no_email": len(active) - len(with_address),
        "not_active": len(chosen) - len(active),
        "already_sending": len(sending),
    }, status=status.HTTP_200_OK)
