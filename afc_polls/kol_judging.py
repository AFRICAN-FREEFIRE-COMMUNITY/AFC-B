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
from django.db import transaction

from .kol_nominations import AWARDS
from .models import AwardsEdition, KolCreator, KolJudgingRound, KolNominee, Poll, PollOption, PollQuestion

# 1st place is worth 5 points down to 1 for 5th (owner's pick "C", 11 Dec 2026).
POINTS = (5, 4, 3, 2, 1)
NOMINEES_PER_AWARD = len(POINTS)
# The panel's share of each winner's score in Garena's process (numbers 40, fans 30, panel 30). A nominee every
# counted judge put first scores the whole share (design call 1); one number if Garena counts it another way.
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
