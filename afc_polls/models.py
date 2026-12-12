"""
afc_polls.models - ONE poll engine, with award ballots as a preset of it.

Spec: WEBSITE/tasks/polls-spec.md (all ten decisions settled 2026-08-07).
Mockup: WEBSITE/mockups/polls-system.html (owner approved).

THE ONE IDEA THIS RESTS ON
    An award ballot IS a questionnaire. "Best Esports Player" with eight nominees is a
    single-choice question whose options are the nominees. So there is ONE set of tables, and
    `Poll.kind = 'award'` is styling plus a place on the Polls page, not a second code path.
    The alternative (afc_awards kept alive beside a new poll app) means two vote-counting paths,
    two results pages, two eligibility models, and two places for the same bug to live.

THE SHAPE

    Poll  ── has ordered ──▶  PollSection (optional heading)
      │                          │
      │      ── has ordered ──▶  PollQuestion  ── has ordered ──▶  PollOption
      │
      ├── has one ──────────▶  PollEligibilityRule   (who may answer: an extended AudienceSpec)
      ├── collects ─────────▶  PollParticipation     (WHO took part. Never their answers)
      └── collects ─────────▶  PollResponse          (ONE answer sheet)
                                   └── has ──────▶  PollAnswer  (one row per question per option)

WHY PARTICIPATION AND RESPONSE ARE TWO TABLES (decision 8, spec 1.7)
    "Admins cannot see who gave which answer" cannot be a permission check on a table holding
    both facts, because a permission check is one `if` away from being wrong and a CSV export is
    one query away from bypassing it. On an anonymous poll the LINK has to be absent from the
    data, not merely hidden. So "did this person take part" lives in PollParticipation and "what
    was answered" lives in PollResponse, and on an anonymous poll the second one has no
    respondent at all. This is why the split ships in Phase 1 even though the builder switch does
    not: a poll engine that writes `respondent` on every response can never retroactively promise
    anonymity for what it has already collected.

HOW THIS CONNECTS TO THE REST OF THE SYSTEM
    - Users:      afc_auth.User via PollParticipation.user, PollResponse.respondent, Poll.created_by.
    - Teams:      afc_team.Team via PollResponse.team (Phase 4 team voting stamps it at submit).
    - Events:     afc_tournament_and_scrims.Event via Poll.event. That FK is also what lets an event
                  ORGANIZER own a poll (afc_polls.permissions.can_manage_poll composes
                  afc_tournament_and_scrims.views._is_event_admin with
                  afc_organizers.permissions.org_can_event).
    - Eligibility: PollEligibilityRule.spec is an extended afc_auth.audience AudienceSpec, resolved
                  by afc_auth.audience.resolve_audience and explained per requirement by
                  afc_polls.eligibility.check_eligibility.
    - Read/written by afc_polls.views; routes mounted at `polls/` in afc/urls.py.
    - Frontend:   app/(user)/polls/page.tsx (listing), app/(user)/polls/[slug]/page.tsx (ballot),
                  app/(a)/a/polls/... (builder + results). /awards and /a/votes redirect in.

THE LATER PHASES, NOW LANDED
    PollBranchRule (Phase 2, an answer decides the next question) and PollTeamResult (Phase 4, a
    team casts one vote through its members) are NEW TABLES rather than columns on the old ones.
    Adding a table later is safe; adding a column to a table that already holds responses is the
    thing this file is arranged to avoid, which is why every Poll-level switch from the spec was
    already here before the phase that reads it.

    AwardsEdition and PollWatch come from WEBSITE/tasks/awards-grand-design.md, which is the
    OWNER-APPROVED presentation layer for award ballots. An edition is what a marquee, a countdown,
    a phase timeline and a "you have voted in 12 of 28" progress bar are all properties OF: none of
    them belong to one Poll, because an edition is several polls (see Poll's own docstring).
"""
import secrets

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.core.exceptions import ValidationError
from django.core.validators import FileExtensionValidator
from django.utils.text import slugify

from afc_team.models import Team
from afc_tournament_and_scrims.models import Event


# A nominee film is about ten seconds, landscape 16:9. 25 MB is generous for that at 1080p and keeps a
# wrong file (a whole stream recording) out of the media folder. The upload address
# (views.admin_option_film) enforces the same cap with a coded refusal and reads the real type from the
# file's bytes; these validators say the same thing for any other way a row gets written (the Django
# admin, a shell) and are what the upload rule R70 expects to find on a FileField.
FILM_MAX_BYTES = 25 * 1024 * 1024
FILM_EXTENSIONS = ["mp4", "webm"]


def validate_film_size(upload):
    if upload.size > FILM_MAX_BYTES:
        raise ValidationError("A nominee film must be 25 MB or smaller.")


class AwardsEdition(models.Model):
    """One awards SEASON, e.g. "NFCA 2025". Several Poll rows hang off it.

    WHY THIS IS A TABLE AND NOT THE `Poll.awards_edition` STRING IT REPLACES
        The string can group ballots and nothing else. An awards season has a ceremony date, a
        tagline, a hero image, an order, and four moments that each want a different page
        (nominations, nominees revealed, voting, winners). Those are facts about the EDITION, so a
        char column would have meant storing them on whichever poll happened to be first, or
        typing them into the frontend, which is where the 2025 winners ended up and is exactly the
        mistake this whole lane exists to undo.

    THE FOUR MOMENTS, and why they are four datetimes rather than a status column
        `status` is derived from the clock by `phase()` below, the same way Poll.is_open() is. A
        stored status plus a set of dates drift apart the first time somebody edits one without the
        other, and then the countdown says "voting opens in 3 days" on a page with a live ballot.
        `status` exists ONLY as an admin override for the cases a clock cannot express (an edition
        that was abandoned, or one held back for a manual reveal).

    HOW THIS CONNECTS
        Poll.edition FK (below). Read by afc_polls.views.edition_detail, which is what
        frontend/app/(user)/awards/page.tsx renders: the marquee, the countdown, the phase
        timeline, and the per-poll progress for the signed-in viewer.
    """

    # Derived from the dates by phase(). `status` overrides it only when set to something other
    # than AUTO, which is the normal value.
    AUTO = "auto"
    ANNOUNCED = "announced"      # nominees are public, voting has not opened
    VOTING = "voting"
    COUNTING = "counting"        # voting closed, winners not yet published
    WINNERS = "winners"
    ARCHIVED = "archived"
    STATUS_CHOICES = [
        (AUTO, "Follow the dates"),
        (ANNOUNCED, "Nominees announced"),
        (VOTING, "Voting open"),
        (COUNTING, "Counting"),
        (WINNERS, "Winners announced"),
        (ARCHIVED, "Archived"),
    ]

    edition_id = models.AutoField(primary_key=True)
    # The public URL is /awards/<slug>. Stable once published, for the same bookmark reason
    # Poll.slug is.
    slug = models.SlugField(max_length=140, unique=True)
    title = models.CharField(max_length=200)
    year = models.PositiveIntegerField(null=True, blank=True)
    tagline = models.CharField(max_length=300, blank=True, default="")
    hero_image = models.URLField(blank=True, default="")

    # ── the four moments. All UTC; every one of them renders through the frontend LocalTime
    #    component, because a countdown in the wrong timezone is worse than no countdown ──
    nominations_close = models.DateTimeField(null=True, blank=True)
    voting_opens_at = models.DateTimeField(null=True, blank=True)
    voting_closes_at = models.DateTimeField(null=True, blank=True)
    # THE ONE THE SPEC WAS MISSING. `results_visibility = after_close` reveals winners the instant
    # voting closes, which is exactly wrong for an awards night: counting takes days and the
    # announcement is itself the event. 2025's own page carried a "we are now tallying" screen.
    # Poll.AFTER_ANNOUNCEMENT is gated on this.
    winners_announced_at = models.DateTimeField(null=True, blank=True)

    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=AUTO)
    # HOW THE EDITION IS DRAWN on /awards/<slug> (inbox #419, 2 Nov 2026). "default" is the site's own
    # awards surface (AwardsExperience). "detty-royale" is Garena's KOL Awards identity inside the
    # Detty Royale Showdown event: landing, one page per award, one page per nominee, a vote sheet.
    # Same edition, same polls, same votes: only the frontend component that renders it changes, so
    # a themed edition is never a second awards system. Read by frontend app/(user)/awards/[edition].
    THEME_DEFAULT = "default"
    THEME_DETTY_ROYALE = "detty-royale"
    THEME_CHOICES = [
        (THEME_DEFAULT, "AFC awards"),
        (THEME_DETTY_ROYALE, "Detty Royale KOL Awards"),
    ]
    theme = models.CharField(max_length=24, choices=THEME_CHOICES, default=THEME_DEFAULT)
    # GARENA'S LIVE LINK (inbox #453 / #457, owner 2 Nov 2026: "Private link, no sign-in"). An opaque
    # token ("lv_" + 32 hex) behind the read-only page /awards/live/<token>, which shows votes per
    # nominee with country and region while voting runs. Empty means the link is OFF. Rotating writes
    # a new token, so a forwarded old link stops working at once. Never serialised to the public
    # edition answers; only the admin metrics endpoint (afc_polls.views.admin_edition_metrics) and
    # admin_edition_live_link return it, and afc_polls.views.live_view reads by it.
    live_view_token = models.CharField(max_length=40, blank=True, default="", db_index=True)
    # HIDDEN UNTIL RELEASE (owner, 11 Nov 2026, AFC inbox #543: "the awards page you will build should be hidden
    # thouh till we are ready to release it"). While True the edition, its ballots and its pages answer 404 to
    # everybody except an AFC poll admin (who previews it signed in), it is left out of /awards and the sitemap,
    # and nobody can vote in it. A themed (detty-royale) edition is created hidden; an admin switches it off on
    # release (frontend app/(a)/a/polls/editions). Existing editions keep showing (default False).
    hidden = models.BooleanField(default=False)
    # ONE WHATSAPP NUMBER, ONE BALLOT (owner, 2 Nov 2026, inbox #447 #449; round 6 approved 11 Nov, #537). When
    # True a voter proves a WhatsApp number before the ballot is accepted (VoterWhatsApp below), and one number
    # backs one account. Off by default: an edition opts in from the admin editions page.
    whatsapp_required = models.BooleanField(default=False)
    # Display order on /awards. Newest edition first by default, but an owner running two at once
    # needs to say which leads.
    order = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["order", "-year", "-edition_id"]

    def __str__(self):
        return self.slug

    def phase(self, now=None):
        """Which of the four moments this edition is in, right now.

        Returns one of ANNOUNCED / VOTING / COUNTING / WINNERS / ARCHIVED. Never AUTO: AUTO is the
        instruction "work it out", so it can never be an answer.

        The order of the tests runs BACKWARDS through the season on purpose. Each moment is
        recognised by the latest date that has already passed, so a missing date simply means the
        season has not reached that moment, and an edition with no dates at all reads as
        ANNOUNCED (nominees are up, nothing else has happened) rather than crashing or claiming a
        ballot is open.
        """
        from django.utils import timezone

        if self.status != self.AUTO:
            return self.status
        now = now or timezone.now()
        if self.winners_announced_at and self.winners_announced_at <= now:
            return self.WINNERS
        if self.voting_closes_at and self.voting_closes_at <= now:
            return self.COUNTING
        if self.voting_opens_at and self.voting_opens_at <= now:
            return self.VOTING
        return self.ANNOUNCED

    def winners_are_public(self, now=None):
        """True once the winners have been ANNOUNCED, which is not the same as voting having
        closed. This is the gate behind Poll.AFTER_ANNOUNCEMENT."""
        from django.utils import timezone

        if self.status in (self.WINNERS, self.ARCHIVED):
            return True
        if self.status != self.AUTO:
            return False
        return bool(
            self.winners_announced_at and self.winners_announced_at <= (now or timezone.now())
        )


class Poll(models.Model):
    """The container. One row per ballot or questionnaire.

    An award EDITION (for example "NFCA 2025") is several Poll rows sharing `awards_edition`, not
    one. That is deliberate and it preserves history: the old afc_awards.submit_votes enforced one
    submission PER SECTION per user, so collapsing "Content Creators" and "Esports Awards" into a
    single poll would silently change what those historical submissions meant. See spec 7.1.
    """

    # ── kind: which section of /polls this lands in, and whether it gets award styling ──
    AWARD = "award"
    STANDARD = "standard"
    KIND_CHOICES = [(AWARD, "Award ballot"), (STANDARD, "Standard poll")]

    # ── subject: who casts the vote. `team` is Phase 4; the builder only offers `individual` now ──
    INDIVIDUAL = "individual"
    TEAM = "team"
    SUBJECT_CHOICES = [(INDIVIDUAL, "Individual"), (TEAM, "Team")]

    # ── visibility: `link_only` and `preview_only` are Phase 3, the columns ship now ──
    DRAFT = "draft"
    PUBLIC = "public"
    LINK_ONLY = "link_only"
    PREVIEW_ONLY = "preview_only"
    VISIBILITY_CHOICES = [
        (DRAFT, "Draft"),                 # only people who can manage the poll can see it
        (PUBLIC, "Public"),               # listed on /polls
        (LINK_ONLY, "Link only"),         # reachable at its URL, never listed
        (PREVIEW_ONLY, "Preview only"),   # visible to everyone, answerable by nobody
    ]

    ADMINS_ONLY = "admins_only"
    AFTER_CLOSE = "after_close"
    # "Closed" and "announced" are DIFFERENT STATES (awards-grand-design.md item 3). after_close
    # publishes the winners the instant voting stops, which is exactly wrong for an awards night:
    # counting takes days, the announcement is itself the event, and 2025's own page carried a "we
    # are now tallying" screen for it. Gated on AwardsEdition.winners_announced_at, so the window
    # between closing and announcing is its own page state rather than an accident.
    AFTER_ANNOUNCEMENT = "after_announcement"
    ALWAYS = "always"
    RESULTS_VISIBILITY_CHOICES = [
        (ADMINS_ONLY, "Admins only"),
        (AFTER_CLOSE, "Everyone, after the poll closes"),
        (AFTER_ANNOUNCEMENT, "Everyone, once the winners are announced"),
        (ALWAYS, "Everyone, always"),
    ]

    # ── team voting (Phase 4). Defaults are decisions 5 and 6, recorded here so the column and
    #    the decision cannot drift apart ──
    QUORUM_ANY = "any"
    QUORUM_HALF = "half"
    QUORUM_ALL = "all"
    QUORUM_CHOICES = [
        (QUORUM_ANY, "Any one member"),
        (QUORUM_HALF, "More than half of the playing roles"),
        (QUORUM_ALL, "Every playing role"),
    ]

    TIE_CAPTAIN = "captain"
    TIE_NONE = "none"
    TIE_EARLIEST = "earliest"
    TIE_POLICY_CHOICES = [
        (TIE_CAPTAIN, "The captain's own answer wins"),
        (TIE_NONE, "No team vote, recorded as no consensus"),
        (TIE_EARLIEST, "The option that reached the winning count first"),
    ]

    poll_id = models.AutoField(primary_key=True)
    # The public URL is /polls/<slug>. Stable once published: the old awards anchors
    # (#content-creators, #esports-awards) are redirected onto specific slugs, so renaming one
    # breaks a bookmark that the SEO work on this site went out of its way to keep alive.
    slug = models.SlugField(max_length=140, unique=True)
    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    kind = models.CharField(max_length=12, choices=KIND_CHOICES, default=STANDARD, db_index=True)
    # THE LABEL, kept. "NFCA 2025" as free text, which is all the listing needs and all this
    # column has ever held. It is NOT deleted now that `edition` exists: it is the fallback for a
    # poll whose edition row has not been created yet, and dropping a populated column in a repo
    # that generates its migrations on the server is a needless way to lose data.
    awards_edition = models.CharField(max_length=120, blank=True, default="", db_index=True)
    # THE EDITION ITSELF, added for the grand awards surface. Null on a standard poll, and null on
    # an award poll until somebody creates the edition row. `manage.py backfill_awards_editions`
    # creates one per distinct `awards_edition` string and links them, so the two never have to be
    # kept in step by hand. Read afc_polls.views.edition_detail for what hangs off it.
    edition = models.ForeignKey(
        "AwardsEdition", on_delete=models.SET_NULL, null=True, blank=True, related_name="polls",
    )
    subject = models.CharField(max_length=12, choices=SUBJECT_CHOICES, default=INDIVIDUAL)

    visibility = models.CharField(
        max_length=14, choices=VISIBILITY_CHOICES, default=DRAFT, db_index=True,
    )
    results_visibility = models.CharField(
        # 24, not 14: "after_announcement" is 18 characters, and a max_length under the longest
        # choice is a system-check ERROR that stops the whole server from starting, not a warning.
        max_length=24, choices=RESULTS_VISIBILITY_CHOICES, default=ADMINS_ONLY,
    )

    # ── anonymity (decision 8) ──
    # When True the respondent is NEVER written onto PollResponse. See the module header and
    # spec 1.7. One-way switch: it may be turned on while the poll is a draft and turned off only
    # while no response exists, because turning it off later would leave the responses already
    # collected with no respondent to restore, which is a half-anonymous data set and worse than
    # either honest answer. Enforced in afc_polls.views, not by the database.
    anonymous = models.BooleanField(default=False)
    # Per-poll HMAC key behind PollResponse.respondent_key. Generated on first save of an
    # anonymous poll (see save() below) and NEVER serialised out of this app. Not a secret in the
    # cryptographic sense: it lives in the same database as the responses, which is exactly the
    # limit spec 1.7 states out loud rather than papering over.
    pseudonym_key = models.CharField(max_length=64, blank=True, default="")
    # Per-poll HMAC key behind the vote tracking hashes (inbox #453): PollResponse.connection_hash,
    # PollResponse.device_hash and the voter_key that joins a ballot to its PollSheetOpen row. One
    # key per poll so a hash on one poll cannot be matched against another poll's. Generated in
    # save() for every poll (and by ensure_tracking_key for polls saved before it existed), never
    # serialised out of this app. Same limit as pseudonym_key: it lives in the same database.
    tracking_key = models.CharField(max_length=64, blank=True, default="")
    # Publish usernames under each option. MUTUALLY EXCLUSIVE with `anonymous` (decision 9 keeps
    # this per poll, not per question, so the voter can hold "my name is on this" as ONE fact).
    show_voter_list = models.BooleanField(default=False)
    # Decision 3: the admin decides per poll. Off means the first submission is final, which is
    # what today's awards do. On is the default because an accidental final answer is a worse
    # failure than a changed mind. The write path has to know this from the FIRST response, which
    # is why it is Phase 1 and not later.
    allow_edit_until_close = models.BooleanField(default=True)

    # UTC, like everything else in this backend. Rendered per viewer through the frontend
    # LocalTime component (lib/i18n/time.ts), never with a server-side format.
    opens_at = models.DateTimeField(null=True, blank=True)
    closes_at = models.DateTimeField(null=True, blank=True)

    # Scopes an event eligibility rule AND is what lets an event organizer own this poll
    # (spec 1.11). Null means a site-wide poll, which only an AFC event admin may create.
    event = models.ForeignKey(
        Event, on_delete=models.SET_NULL, null=True, blank=True, related_name="polls",
    )

    # ── team voting settings (Phase 4 reads these; the columns ship now) ──
    team_quorum = models.CharField(max_length=8, choices=QUORUM_CHOICES, default=QUORUM_HALF)
    team_tie_policy = models.CharField(
        max_length=10, choices=TIE_POLICY_CHOICES, default=TIE_CAPTAIN,
    )
    # Decision 6: default OFF, and always visible to the roster when used. An override the roster
    # cannot see is a trust problem, not a feature.
    captain_override_allowed = models.BooleanField(default=False)
    show_rollup_while_open = models.BooleanField(default=True)

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="polls_created",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        # Newest first: both the admin list and the public listing read top-down.
        ordering = ["-created_at", "-poll_id"]
        indexes = [
            # The public listing filters on visibility and kind and sorts by recency.
            models.Index(fields=["visibility", "kind", "-created_at"]),
        ]

    def __str__(self):
        return f"{self.slug} ({self.get_kind_display()})"

    # ── open / closed, derived from the dates rather than stored ────────────────────────────────
    # There is no `status` column on purpose: a stored status and a pair of dates drift apart the
    # first time somebody edits one without the other, and then the ballot is answerable on a page
    # that says "closed". These two methods are the ONLY definition of open, and both the API and
    # the write path call them.
    #
    # `opens_at` is REQUIRED for a poll to be answerable. That is what lets the imported NFCA 2025
    # ballots be public and readable while being answerable by nobody: we do not know when they
    # opened, so we do not claim a date. The builder stamps opens_at = now when an admin publishes
    # a poll, so a normal poll is never accidentally un-answerable.
    def is_open(self, now=None):
        """True when this poll accepts answers right now."""
        from django.utils import timezone

        now = now or timezone.now()
        if self.visibility not in (self.PUBLIC, self.LINK_ONLY):
            return False
        if not self.opens_at or self.opens_at > now:
            return False
        return not self.closes_at or self.closes_at > now

    def is_closed(self, now=None):
        """True when this poll HAS run and is now finished. A draft that never opened is neither
        open nor closed, which is why this is not `not is_open()`."""
        from django.utils import timezone

        now = now or timezone.now()
        return bool(self.closes_at and self.closes_at <= now)

    def results_are_public(self, now=None):
        """Whether ANY visitor may see this poll's numbers, ignoring who is asking.

        The one non-obvious branch is AFTER_ANNOUNCEMENT, which asks the EDITION rather than the
        clock: voting closing and the winners being announced are different events, and the days
        between them are the "we are counting" state that an awards night needs and a plain poll
        does not. An after_announcement poll with no edition row falls back to after_close, because
        the alternative is results that can never be published by any route the admin can see.

        AN AWARD BALLOT NEVER SHOWS ITS NUMBERS WHILE IT IS OPEN (owner, 2 Nov 2026, inbox #454: "the
        votes shouldn't be made public, as it's happening"). That holds even when an admin picked
        ALWAYS, because a running count on an awards ballot changes how the rest of the public
        votes. A closed award ballot with ALWAYS (the imported NFCA 2025 ballots, which have no
        dates and so are never open) keeps showing its numbers as before."""
        is_award = self.kind == self.AWARD or bool(self.edition_id)
        if is_award and self.is_open(now):
            return False
        if self.results_visibility == self.ALWAYS:
            return True
        if self.results_visibility == self.AFTER_CLOSE:
            return not self.is_open(now)
        if self.results_visibility == self.AFTER_ANNOUNCEMENT:
            if self.edition_id and self.edition:
                return self.edition.winners_are_public(now)
            return not self.is_open(now)
        return False

    def save(self, *args, **kwargs):
        # An anonymous poll needs its pseudonym key BEFORE the first response is written, and the
        # only moment guaranteed to be before that is here. Generated once and never rotated:
        # rotating it would orphan every respondent_key already stored, so nobody could edit their
        # own answer any more.
        if self.anonymous and not self.pseudonym_key:
            self.pseudonym_key = secrets.token_hex(32)
        if not self.tracking_key:
            self.tracking_key = secrets.token_hex(32)
        super().save(*args, **kwargs)

    def ensure_tracking_key(self):
        """The tracking key, created and saved on the spot for a poll that predates the field."""
        if not self.tracking_key:
            self.tracking_key = secrets.token_hex(32)
            Poll.objects.filter(pk=self.pk, tracking_key="").update(tracking_key=self.tracking_key)
            self.refresh_from_db(fields=["tracking_key"])
        return self.tracking_key


class PollSection(models.Model):
    """Optional grouping inside a poll: a heading and a page break in a long questionnaire.

    Presentational, with one exception that makes it a real row rather than a label on a question:
    a Phase 2 branch rule can target a whole section.

    `max_selections` carries the old afc_awards.Section.max_votes. Read spec 7.2 trap 1 before
    writing any code that trusts it: the equivalent check in afc_awards has been COMMENTED OUT
    since before the live votes were cast, so migrated rows may violate it. It is enforced on NEW
    polls only and never backfill-validated.
    """

    section_id = models.AutoField(primary_key=True)
    poll = models.ForeignKey(Poll, on_delete=models.CASCADE, related_name="sections")
    title = models.CharField(max_length=200)
    order = models.PositiveIntegerField(default=0)
    max_selections = models.PositiveIntegerField(null=True, blank=True)

    class Meta:
        ordering = ["order", "section_id"]

    def __str__(self):
        return f"{self.poll.slug} / {self.title}"


class PollQuestion(models.Model):
    """One question. Every award category is one of these with `answer_type = single_choice`.

    NOTE, and it is load-bearing: `prompt` is NOT unique, unlike the afc_awards.Category.name it
    replaces. The live 2025 data contains "Favorite DUO (Male)" and "Favorite DUO (MALE)" as two
    separate categories with different winners, so a unique constraint here would reject real,
    published history at import time.
    """

    SINGLE_CHOICE = "single_choice"
    MULTIPLE_CHOICE = "multiple_choice"
    RATING = "rating"                 # Phase 2
    RANKING = "ranking"               # Phase 2
    SHORT_TEXT = "short_text"         # Phase 2
    LONG_TEXT = "long_text"           # Phase 2
    ANSWER_TYPE_CHOICES = [
        (SINGLE_CHOICE, "Single choice"),
        (MULTIPLE_CHOICE, "Multiple choice"),
        (RATING, "Rating"),
        (RANKING, "Ranking"),
        (SHORT_TEXT, "Short text"),
        (LONG_TEXT, "Long text"),
    ]

    # Where the options come from. `manual` is the default; the others are what make an award
    # ballot pleasant to build (say "the teams in this event" instead of typing eight names).
    # Only `manual` and `nominees` are generated in Phase 1.
    SOURCE_MANUAL = "manual"
    SOURCE_NOMINEES = "nominees"
    SOURCE_EVENT_TEAMS = "event_teams"
    SOURCE_EVENT_PLAYERS = "event_players"
    OPTION_SOURCE_CHOICES = [
        (SOURCE_MANUAL, "Typed by the admin"),
        (SOURCE_NOMINEES, "Nominees"),
        (SOURCE_EVENT_TEAMS, "Teams in the event"),
        (SOURCE_EVENT_PLAYERS, "Players in the event"),
    ]

    question_id = models.AutoField(primary_key=True)
    poll = models.ForeignKey(Poll, on_delete=models.CASCADE, related_name="questions")
    # A STABLE ANCHOR, so /awards/2025#best-esports-player survives a reorder. Unique per poll,
    # not globally, because two editions legitimately both have a "best-esports-player".
    #
    # UNIQUENESS IS ENFORCED IN `ensure_slug`, NOT BY A DATABASE CONSTRAINT, and that is a
    # deliberate trade rather than an omission. A unique_together (poll, slug) is correct in
    # principle and undeployable in practice here: every question row that already exists carries
    # "", MySQL treats empty strings as equal, and this repo GENERATES ITS MIGRATIONS ON THE
    # SERVER. So `makemigrations && migrate` on production would fail on the second question of
    # every poll, which is a deploy-time landmine bought for a constraint the only writer already
    # respects. `manage.py backfill_question_slugs` fills the existing rows; save() fills every new
    # one. If the blanks are ever all gone, the constraint can be added then, safely.
    #
    # De-duplication needs to see its siblings: the live 2025 data holds "Favorite DUO (Male)" and
    # "Favorite DUO (MALE)", which slugify to the same string.
    slug = models.SlugField(max_length=160, blank=True, default="", db_index=True)
    section = models.ForeignKey(
        PollSection, on_delete=models.SET_NULL, null=True, blank=True, related_name="questions",
    )
    order = models.PositiveIntegerField(default=0)
    prompt = models.CharField(max_length=300)
    help_text = models.CharField(max_length=300, blank=True, default="")
    answer_type = models.CharField(
        max_length=20, choices=ANSWER_TYPE_CHOICES, default=SINGLE_CHOICE,
    )
    required = models.BooleanField(default=False)
    # {max_choices, scale_points, scale_labels, max_length, allow_other}. A JSON blob rather than
    # five nullable columns because each key belongs to exactly one answer_type, so five columns
    # would be four NULLs on every row. Shape is validated in the views before anything is written,
    # the same way afc_feedback validates its answers blob.
    config = models.JSONField(default=dict, blank=True)
    option_source = models.CharField(
        max_length=16, choices=OPTION_SOURCE_CHOICES, default=SOURCE_MANUAL,
    )

    # ── published result (spec 7.2 trap 2) ──
    # The winner AS PUBLISHED, which is not always the winner a tally would recompute. For the
    # NFCA 2025 import these two fields are the whole point of Phase 0: the vote-count validation
    # in afc_awards has been commented out since before those votes were cast, so a tally
    # recomputed from the Vote table may disagree with what the site has been showing for a year.
    # Where they disagree, THIS is the published claim and the recomputed one is a discrepancy for
    # a human to look at. Null on a normal poll, where the tally is the result.
    published_winner_option = models.ForeignKey(
        "PollOption", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="published_for_questions",
    )
    published_winner_votes = models.PositiveIntegerField(null=True, blank=True)
    # Provenance, so a reader a year from now knows the number above was transcribed from a page
    # file rather than counted. Set by `manage.py import_awards_winners`.
    published_result_source = models.CharField(max_length=64, blank=True, default="")
    # WHEN the winner was announced. Publishing is an editorial act with a date on it, not a
    # side effect of the clock passing closes_at, and the reveal page needs to be able to say
    # "announced on" without inferring it from an edition that may cover several polls.
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["order", "question_id"]

    def __str__(self):
        return f"{self.poll.slug} Q{self.order}: {self.prompt}"

    def save(self, *args, **kwargs):
        # Fill the anchor before the row exists, so nothing can be written slugless. One extra
        # SELECT on an admin write, which is not a hot path: questions are saved when somebody
        # presses save in the builder, never on a read.
        if not self.slug:
            self.ensure_slug()
        super().save(*args, **kwargs)

    def ensure_slug(self, taken=None):
        """Fill `slug` from `prompt`, avoiding collisions inside this poll.

        `taken` is an optional set of slugs already handed out in this same save pass, so a caller
        writing a whole question list at once does not need a query per row. Existing slugs are
        left alone: a slug that has been published is a bookmark, and renaming a category should
        not break a link that names it.
        """
        if self.slug:
            return self.slug
        base = slugify(self.prompt)[:140] or f"question-{self.order + 1}"
        used = set(taken or ())
        if self.poll_id:
            used |= set(
                PollQuestion.objects.filter(poll_id=self.poll_id)
                .exclude(pk=self.pk)
                .values_list("slug", flat=True)
            )
        slug, counter = base, 2
        while slug in used:
            slug = f"{base}-{counter}"
            counter += 1
        self.slug = slug
        return slug


class PollOption(models.Model):
    """One answer option. Replaces afc_awards.Nominee plus the CategoryNominee join table.

    THE DELIBERATE CHANGE: an option belongs to exactly ONE question. In afc_awards a Nominee was
    a globally unique reusable row joined to many categories, which meant two awards could not
    both have a nominee called "JOKKIE" without fighting the unique-name constraint. Reuse is now
    expressed by pointing several options at the same `linked_id`, which is also what lets an
    option carry a real avatar and deep-link to /players/<uid> or /teams/<id>.
    """

    LINK_NONE = "none"
    LINK_USER = "user"
    LINK_TEAM = "team"
    LINKED_TYPE_CHOICES = [
        (LINK_NONE, "Not linked"),
        (LINK_USER, "A player"),
        (LINK_TEAM, "A team"),
    ]

    option_id = models.AutoField(primary_key=True)
    question = models.ForeignKey(PollQuestion, on_delete=models.CASCADE, related_name="options")
    # The nominee's address segment (R22: /awards/<edition>/<award>/<nominee>). Unique inside its
    # question, filled from `label` on first save and then LEFT ALONE, because a published slug is a
    # bookmark. Rows that predate the column carry "" until `backfill_option_slugs` runs; the
    # serializer falls back to `option_slug()` for them so a link never breaks in between.
    slug = models.SlugField(max_length=160, blank=True, default="", db_index=True)
    order = models.PositiveIntegerField(default=0)
    label = models.CharField(max_length=200)
    description = models.CharField(max_length=300, blank=True, default="")
    image_url = models.URLField(blank=True, default="")
    video_url = models.URLField(blank=True, default="")
    # Soft link, not a FK, because an option must survive the player or team it names being
    # deleted: a published award winner cannot vanish from the record because somebody closed
    # their account. `label` is the durable copy of the name and is what renders.
    linked_type = models.CharField(max_length=8, choices=LINKED_TYPE_CHOICES, default=LINK_NONE)
    linked_id = models.PositiveIntegerField(null=True, blank=True)
    # Migration only: which afc_awards.Nominee this option came from, so a later phase can attach
    # the historical Vote rows to the right option. Null for anything created in the new engine.
    legacy_nominee_id = models.PositiveIntegerField(null=True, blank=True, db_index=True)
    # The nominee's own film, uploaded by an admin (inbox #419/#424: landscape 16:9, about ten
    # seconds). A FILE, not `video_url`, so a film is something AFC hosts and can sniff, cap and
    # rename (R70/R87) rather than a link to anywhere. Written ONLY by admin_option_film
    # (afc_polls/views.py), which stores it under an opaque name; read as `film_url` by every
    # serializer. Empty means "no film yet" and the nominee page says so in words.
    film = models.FileField(
        upload_to="awards/films/", blank=True, default="",
        validators=[FileExtensionValidator(FILM_EXTENSIONS), validate_film_size],
    )
    # The WINNER film (inbox #430): a second film per nominee, shown on the winner surfaces once
    # winners are public. Same rules as `film`; the frontend falls back to `film` when it is empty.
    winner_film = models.FileField(
        upload_to="awards/films/", blank=True, default="",
        validators=[FileExtensionValidator(FILM_EXTENSIONS), validate_film_size],
    )

    class Meta:
        ordering = ["order", "option_id"]

    def __str__(self):
        return f"{self.question_id}: {self.label}"

    def save(self, *args, **kwargs):
        # Nothing is written slugless. One SELECT on an admin write, never on a read.
        if not self.slug:
            self.ensure_slug()
        super().save(*args, **kwargs)

    def ensure_slug(self, taken=None):
        """Fill `slug` from `label`, avoiding collisions inside this question. Existing slugs are
        left alone (a published slug is a bookmark); `taken` is the set already handed out in the
        same save pass, as PollQuestion.ensure_slug does."""
        if self.slug:
            return self.slug
        base = slugify(self.label)[:150] or f"nominee-{self.order + 1}"
        used = set(taken or ())
        if self.question_id:
            used |= set(
                PollOption.objects.filter(question_id=self.question_id)
                .exclude(pk=self.pk)
                .values_list("slug", flat=True)
            )
        slug, counter = base, 2
        while slug in used:
            slug = f"{base}-{counter}"
            counter += 1
        self.slug = slug
        return slug


def option_slug(option):
    """The slug to SHOW for an option: the stored one, or for a row the backfill has not reached
    yet, a deterministic fallback from the label. Used by the serializers and the lookups so that
    both sides agree about a legacy row. Collisions inside one question are not resolved here (that
    is what the stored slug is for), the fallback is only a bridge."""
    return option.slug or slugify(option.label)[:150] or f"nominee-{option.option_id}"


class PollBranchRule(models.Model):
    """BRANCHING: one sentence that watches an answer and shows or hides a question or a section.

    RULES, NOT A NODE GRAPH (spec 1.10), and the reasoning is worth keeping next to the table:
      1. The whole logic of a poll is a list of readable sentences ("When Q1 is 'Double
         elimination', show Q3"). A graph is not comprehensible without a diagram editor, and the
         owner would need one before building their first branching poll.
      2. It is auditable. "Why was this player asked Q4" answers with a rule id and the value that
         satisfied it, both stored. A graph answers by replaying a traversal.
      3. Adding a question touches one row. Adding a node means re-wiring the edges either side.
      4. The storage is two foreign keys and a JSON value. A graph needs an edge table and cycle
         detection, and cycle detection is exactly the sort of thing that ships with a bug.

    The cost, stated plainly: no loop back to an earlier question, and no "two paths merge and then
    diverge again differently". Neither has come up. If one ever does, the fix is a `skip_to`
    action rather than a rewrite.

    A question no rule TARGETS is always shown, so a poll with zero rules is simply linear, which
    is the common case and costs nothing.

    EVALUATED TWICE, and that is deliberate. The client evaluates live so the form reacts as you
    answer; the server re-evaluates at submit, computes the canonical path and DISCARDS answers to
    questions that are not on it (afc_polls.branching.canonical_path). Without the second pass,
    somebody who answers Q3, changes their mind on Q1 and submits would contribute a Q3 answer they
    were never supposed to be asked, and the Q3 totals would be wrong in a way nobody would notice.
    """

    IS = "is"
    IS_NOT = "is_not"
    IS_ANY_OF = "is_any_of"
    GTE = "gte"
    LTE = "lte"
    OPERATOR_CHOICES = [
        (IS, "is"),
        (IS_NOT, "is not"),
        (IS_ANY_OF, "is any of"),
        (GTE, "is at least"),
        (LTE, "is at most"),
    ]

    SHOW = "show"
    HIDE = "hide"
    ACTION_CHOICES = [(SHOW, "Show"), (HIDE, "Hide")]

    rule_id = models.AutoField(primary_key=True)
    poll = models.ForeignKey(Poll, on_delete=models.CASCADE, related_name="branch_rules")
    order = models.PositiveIntegerField(default=0)
    when_question = models.ForeignKey(
        PollQuestion, on_delete=models.CASCADE, related_name="branch_rules_watching",
    )
    operator = models.CharField(max_length=12, choices=OPERATOR_CHOICES, default=IS)
    # {"option_ids": [4, 7]} for a choice question, {"rating": 3} for a rating one. JSON because
    # the two shapes are genuinely different and a single nullable column for each would be four
    # NULLs per row. Branching deliberately reads single choice, multiple choice and RATING only:
    # an option id and a scale number are stable things to write a rule against, and a rule like
    # "if the answer contains 'double'" over free text is a bug waiting to happen.
    value = models.JSONField(default=dict, blank=True)
    action = models.CharField(max_length=6, choices=ACTION_CHOICES, default=SHOW)
    target_question = models.ForeignKey(
        PollQuestion, on_delete=models.CASCADE, null=True, blank=True,
        related_name="branch_rules_targeting",
    )
    target_section = models.ForeignKey(
        PollSection, on_delete=models.CASCADE, null=True, blank=True,
        related_name="branch_rules_targeting",
    )

    class Meta:
        ordering = ["order", "rule_id"]

    def __str__(self):
        target = self.target_question_id or f"section {self.target_section_id}"
        return f"rule {self.rule_id}: {self.action} {target} when Q{self.when_question_id}"


class PollTeamResult(models.Model):
    """A TEAM'S vote on one question, rolled up from its members' answers.

    Set Poll.subject = 'team' and only roster members may answer; their PollResponse.team is
    stamped at submit and this row is what the team as a whole is recorded as having said.

    TWO ROSTER COUNTS, NOT ONE, AND THE NAMES SAY WHICH IS WHICH (spec 1.9). Quorum is a fraction
    of the PLAYING roles (captain, vice captain, player), never of the whole roster, because
    counting coaches, managers and analysts gives the better-staffed team the harder quorum: a
    five-player roster needs three answers while the same five plus three staff would need five.
    A team should not fail quorum because its analyst is on holiday. `playing_roster_size` is the
    quorum denominator and `full_roster_size` is what the team actually had on its books. A single
    field called `roster_size` would be read as the second and used as the first by whoever touches
    this next. Storing both also means a result can be explained a year later without re-deriving
    who was a coach at the time, which is the same argument as PollResponse.eligibility_snapshot.

    `no_consensus` IS ITS OWN BUCKET, not a missing row. A team that was SPLIT is not the same
    event as a team that was SILENT and not the same as one led by somebody who never opened the
    poll, and each calls for a different follow-up. Collapsing all three into "no result" takes
    that distinction away from the admin reading the results.

    Computed by afc_polls.team_voting.recompute_team_result on every member submit (one grouped
    count over that team's responses, so it is cheap and the roll-up panel can be live), and frozen
    at close against the roster AS IT STANDS THEN.
    """

    PLURALITY = "plurality"
    TIE_BROKEN_BY_CAPTAIN = "tie_broken_by_captain"
    NO_CONSENSUS = "no_consensus"
    CAPTAIN_OVERRIDE = "captain_override"
    BELOW_QUORUM = "below_quorum"
    RESOLUTION_CHOICES = [
        (PLURALITY, "Most member answers"),
        (TIE_BROKEN_BY_CAPTAIN, "Tied, so the captain decided"),
        (NO_CONSENSUS, "Tied with no captain answer, so no team vote"),
        (CAPTAIN_OVERRIDE, "Set directly by the captain"),
        (BELOW_QUORUM, "Not enough of the team answered"),
    ]

    result_id = models.AutoField(primary_key=True)
    poll = models.ForeignKey(Poll, on_delete=models.CASCADE, related_name="team_results")
    question = models.ForeignKey(
        PollQuestion, on_delete=models.CASCADE, related_name="team_results",
    )
    team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name="poll_team_results")
    winning_option = models.ForeignKey(
        PollOption, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="team_wins",
    )
    # {option_id: count} as it stood when this row was computed. Kept even on a captain override,
    # because decision 6 says the members' tally stays VISIBLE beside the override: an override the
    # roster cannot see is a trust problem, not a feature.
    tally = models.JSONField(default=dict, blank=True)
    playing_roster_size = models.PositiveIntegerField(default=0)
    full_roster_size = models.PositiveIntegerField(default=0)
    answered_count = models.PositiveIntegerField(default=0)
    quorum_met = models.BooleanField(default=False)
    resolution = models.CharField(max_length=24, choices=RESOLUTION_CHOICES, default=PLURALITY)
    set_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name="poll_team_results_set",
    )
    computed_at = models.DateTimeField(auto_now=True)
    # Stamped by the close-time freeze. A frozen row is what results and exports read, so a roster
    # change after the poll closed cannot rewrite history.
    frozen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ("poll", "question", "team")
        ordering = ["poll_id", "question_id", "team_id"]

    def __str__(self):
        return f"{self.team_id} on Q{self.question_id}: {self.resolution}"


class PollWatch(models.Model):
    """"Tell me when this changes." One row per person per poll or edition per reason.

    Three reasons, and each one exists because it sits on a screen where the person can do NOTHING
    ELSE. A refused voter, somebody looking at a countdown, and somebody waiting for a result are
    all being asked to come back later, and "come back later" without a reminder is how a poll
    loses the responses it should have had.

      opens        - tell me when voting opens (the nominees-announced screen).
      eligibility  - tell me if I become able to vote (the refusal screen, spec 2.3 item 5).
      results      - tell me when the winners land (the counting screen).

    Feeds the existing Notifications table with target_type='poll', so "Take me there" deep links
    through afc_auth.notification_links.build_notification_link with no new delivery code.
    """

    OPENS = "opens"
    ELIGIBILITY = "eligibility"
    RESULTS = "results"
    REASON_CHOICES = [
        (OPENS, "When voting opens"),
        (ELIGIBILITY, "If I become eligible"),
        (RESULTS, "When the winners are announced"),
    ]

    watch_id = models.AutoField(primary_key=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="poll_watches",
    )
    # Exactly one of these is set. A watch on an EDITION is what the awards countdown writes, and
    # it survives the individual ballots being added or renamed; a watch on a POLL is what the
    # refusal screen writes, because eligibility is a property of one ballot.
    poll = models.ForeignKey(
        Poll, on_delete=models.CASCADE, null=True, blank=True, related_name="watches",
    )
    edition = models.ForeignKey(
        AwardsEdition, on_delete=models.CASCADE, null=True, blank=True, related_name="watches",
    )
    reason = models.CharField(max_length=12, choices=REASON_CHOICES, default=OPENS)
    created_at = models.DateTimeField(auto_now_add=True)
    # Set when the reminder actually went out, so the sweep never notifies the same person twice.
    notified_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = [("user", "poll", "reason"), ("user", "edition", "reason")]
        ordering = ["-watch_id"]

    def __str__(self):
        return f"{self.user_id} watches {self.poll_id or self.edition_id} for {self.reason}"


class PollEligibilityRule(models.Model):
    """WHO may answer. One row per poll, holding an extended AudienceSpec.

    `spec` is the same dict shape afc_auth.audience parses for broadcasts, plus the poll-only keys
    (event_ids, team_roles, rank_range, season_tiers, require_profile_fields). That reuse is the
    point: the audience an admin picks for a poll is literally the audience they would pick for a
    broadcast, so "announce this poll" in Phase 3 reaches exactly the people who may vote.

    `snapshot_at` is stamped when the poll opens and records WHEN the afc_rankings-derived filters
    (rank, season tier) were frozen. The frozen id sets themselves live inside `spec`, under the
    block they belong to (`rank_range.frozen_team_ids` and so on), written by
    afc_auth.audience.freeze_ranking_filters. They are kept there rather than in a column of their
    own so that `spec` stays a COMPLETE, self-contained description of an audience: one dict in,
    one queryset out, resolvable by afc_auth.audience.resolve_audience with no side table to
    remember to pass alongside it.

    The rule, from spec 2.4: anything afc_rankings COMPUTES is frozen, anything a human can FIX
    stays live. That line falls exactly where the fix does. A frozen country rule would make "add
    your country and try again" a lie; a live rank rule would show somebody a ballot on Monday and
    refuse their submission on Tuesday.
    """

    rule_id = models.AutoField(primary_key=True)
    poll = models.OneToOneField(Poll, on_delete=models.CASCADE, related_name="eligibility")
    spec = models.JSONField(default=dict, blank=True)
    snapshot_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"eligibility for {self.poll.slug}"


class PollParticipation(models.Model):
    """THE ROLL: this person took part. It carries nothing about WHAT they answered.

    It exists for every poll, anonymous or not, and it is what:
      - enforces one response per person,
      - the Phase 3 close-soon reminder reads to find eligible non-responders,
      - the turnout number counts.

    `user` is NOT nullable (decision 4: login is always required). That is the one real difference
    from the afc_awards.Vote.user it replaces, which was nullable although submit_votes always
    required an authenticated user anyway.
    """

    participation_id = models.AutoField(primary_key=True)
    poll = models.ForeignKey(Poll, on_delete=models.CASCADE, related_name="participations")
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="poll_participations",
    )
    submitted_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("poll", "user")
        ordering = ["poll_id", "participation_id"]

    def __str__(self):
        return f"{self.user_id} took part in {self.poll_id}"


class PollResponse(models.Model):
    """THE ANSWER SHEET: one per respondent per poll.

    Normal poll  (anonymous = False): `respondent` is set, `respondent_key` is blank.
    Anonymous poll (anonymous = True): `respondent` is NULL and never written; `respondent_key`
    holds HMAC(Poll.pseudonym_key, user_id), which lets the server find YOUR response so you can
    edit it without storing a column anybody can join on.

    What that actually protects against, stated as honestly as the spec does: it defeats the admin
    UI, the CSV export and every accidental join, which is where a leak realistically comes from.
    It does NOT defeat somebody holding both the database and the application code, because the
    HMAC key is in the same database. Only `anonymous` together with allow_edit_until_close=False
    is unlinkable in principle, and the builder says so in place.
    """

    IN_PROGRESS = "in_progress"
    SUBMITTED = "submitted"
    STATUS_CHOICES = [(IN_PROGRESS, "In progress"), (SUBMITTED, "Submitted")]

    response_id = models.AutoField(primary_key=True)
    poll = models.ForeignKey(Poll, on_delete=models.CASCADE, related_name="responses")
    respondent = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True,
        related_name="poll_responses",
    )
    # NULL on a normal poll, not blank. The unique index below pairs this with `poll`, and MySQL
    # treats NULLs as distinct but empty strings as equal, so a default of "" would make the
    # SECOND person to answer any non-anonymous poll collide with the first. Storing NULL is what
    # makes the constraint apply to anonymous polls and stand down on the others.
    respondent_key = models.CharField(
        max_length=64, null=True, blank=True, default=None, db_index=True,
    )
    # Phase 4: stamped at submit on a team poll so the roll-up can group by team.
    team = models.ForeignKey(
        Team, on_delete=models.SET_NULL, null=True, blank=True, related_name="poll_responses",
    )
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=IN_PROGRESS)
    started_at = models.DateTimeField(auto_now_add=True)
    # NULL until submitted. On an ANONYMOUS poll this is stored rounded down to the hour: a
    # response timestamped to the second sitting beside a participation row timestamped to the
    # second is a join with extra steps, and it would undo the whole arrangement above.
    submitted_at = models.DateTimeField(null=True, blank=True)
    # The eligibility verdict AS IT WAS at submit (country, tier, role, rank). Without it a result
    # set is indefensible six weeks later when half the voters have changed tier. On an anonymous
    # poll it is stored stripped to BUCKET VALUES ONLY, never ids, because a snapshot carrying a
    # team id and a role is a name.
    eligibility_snapshot = models.JSONField(default=dict, blank=True)
    # Which questions the SERVER decided were on this person's path (Phase 2 branching).
    path_snapshot = models.JSONField(default=list, blank=True)

    # ── VOTE TRACKING (inbox #453 / #457, owner 2 Nov 2026) ────────────────────────────────────────
    # Written by afc_polls.views.submit_response through afc_polls.vote_tracking.capture, read by the
    # awards Metrics tab (admin_edition_metrics, admin_poll_flags) and Garena's live link (live_view).
    # Where the vote came FROM, at the moment it was cast. The raw IP address is NEVER stored: only
    # the country code and region the local DB-IP file resolves it to (afc_polls.geo), and a keyed
    # hash that can say "these ballots came over the same connection" and nothing else.
    ip_country = models.CharField(max_length=2, blank=True, default="")
    ip_region = models.CharField(max_length=100, blank=True, default="")
    # HMAC(Poll.tracking_key, ip) and HMAC(Poll.tracking_key, device key). The device key is a random
    # id the browser keeps for itself (frontend lib/voteDevice.ts); clearing site data resets it,
    # so a shared device hash is a signal for review, never proof.
    connection_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    device_hash = models.CharField(max_length=64, blank=True, default="", db_index=True)
    # "phone", "tablet", "computer" or "" (no User-Agent), from afc_polls.vote_tracking.device_type.
    device_type = models.CharField(max_length=10, blank=True, default="")
    # Days between the account's creation and this vote. On an ANONYMOUS poll it is the lower
    # bound of a bucket (0, 1, 3, 7, 30, 365), the same bucket-only rule as eligibility_snapshot.
    account_age_days = models.IntegerField(null=True, blank=True)
    # The nominee whose page this visit started on (the voter followed that nominee's link), sent
    # by the KOL pages and checked against this poll's own options. Null when the visit started
    # anywhere else.
    referrer_option = models.ForeignKey(
        "PollOption", on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    # HMAC(Poll.tracking_key, user id): joins this ballot to its PollSheetOpen row (started vs
    # finished, failed checks) without storing a user id on an anonymous poll.
    voter_key = models.CharField(max_length=64, blank=True, default="", db_index=True)

    # ── REVIEW (the safety flags) ─────────────────────────────────────────────────────────────────
    # "" = never reviewed, "cleared" = an admin looked and it is fine, "removed" = taken out of every
    # count. A removed ballot stays in the table (so the voter cannot simply vote again) and every
    # review is also written to PollReviewLog, which is the record of why.
    REVIEW_CLEARED = "cleared"
    REVIEW_REMOVED = "removed"
    REVIEW_CHOICES = [("", "Not reviewed"), (REVIEW_CLEARED, "Looks fine"), (REVIEW_REMOVED, "Removed from the count")]
    review_state = models.CharField(max_length=10, choices=REVIEW_CHOICES, blank=True, default="")
    review_reason = models.TextField(blank=True, default="")
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        # MySQL treats NULLs as distinct in a unique index, so this constrains named respondents
        # (one sheet each) and simply does not apply on an anonymous poll, where every respondent
        # is NULL. The anonymous side is constrained by (poll, respondent_key) below.
        unique_together = [("poll", "respondent"), ("poll", "respondent_key")]
        ordering = ["-response_id"]

    def __str__(self):
        who = self.respondent_id if self.respondent_id else "anonymous"
        return f"response {self.response_id} on {self.poll_id} by {who}"


class PollAnswer(models.Model):
    """One answer. A single-choice question produces one row; a multiple-choice question produces
    one row per pick, which is what makes the tally a plain GROUP BY rather than JSON arithmetic.

    `option` is null for the Phase 2 free-text and rating types, where the answer lives in `value`
    ({"text": ...} or {"rating": n}). unique_together (response, question, option) lets a
    multiple-choice question hold several rows while making a duplicate pick impossible.
    """

    answer_id = models.AutoField(primary_key=True)
    response = models.ForeignKey(PollResponse, on_delete=models.CASCADE, related_name="answers")
    question = models.ForeignKey(PollQuestion, on_delete=models.CASCADE, related_name="answers")
    option = models.ForeignKey(
        PollOption, on_delete=models.CASCADE, null=True, blank=True, related_name="answers",
    )
    value = models.JSONField(default=dict, blank=True)
    # WHEN THIS PICK WAS MADE (votes per hour and per day, inbox #453). A plain default rather than
    # auto_now_add so submit_response can carry an UNCHANGED pick's original time across a re-save,
    # which deletes and re-creates the rows. Rounded down to the hour on an anonymous poll, like
    # PollResponse.submitted_at, so it cannot be joined against the participation row.
    created_at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        unique_together = ("response", "question", "option")
        indexes = [
            # The tally: count answers per option for one question. This index is what keeps it a
            # single grouped read rather than a scan of every answer on the poll.
            models.Index(fields=["question", "option"]),
        ]

    def __str__(self):
        return f"answer {self.answer_id} (response {self.response_id}, question {self.question_id})"


# ── VOTE TRACKING TABLES (inbox #453 / #457, owner 2 Nov 2026) ─────────────────────────────────────
# Three small tables beside the answer sheet. None of them stores a user id or an IP address, so an
# anonymous poll stays as unlinkable as the PollResponse docstring promises. Written by
# afc_polls.views (submit_response, sheet_opened, admin_review_response), read by the awards Metrics
# tab (admin_edition_metrics, admin_poll_flags).


class PollPickSwitch(models.Model):
    """A voter changed their pick in one award: from `from_option` to `to_option`.

    Written by submit_response when a re-save replaces a pick with a different one. It answers "how
    often did people switch away from, or to, each nominee", which is the honest version of
    "momentum". No voter identity on purpose: the count is what matters, and a row naming who
    switched would turn an anonymous poll into a named one. `at` is rounded to the hour on an
    anonymous poll, like PollResponse.submitted_at.
    """

    switch_id = models.AutoField(primary_key=True)
    poll = models.ForeignKey(Poll, on_delete=models.CASCADE, related_name="pick_switches")
    question = models.ForeignKey(PollQuestion, on_delete=models.CASCADE, related_name="pick_switches")
    from_option = models.ForeignKey(
        PollOption, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    to_option = models.ForeignKey(
        PollOption, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        indexes = [models.Index(fields=["poll", "question"])]

    def __str__(self):
        return f"switch on {self.question_id}: {self.from_option_id} -> {self.to_option_id}"


class PollSheetOpen(models.Model):
    """A voter OPENED the vote sheet on this poll (a started ballot), once per voter per poll.

    Started vs finished is this table's row count against the submitted PollResponse rows.
    `failed_checks` counts the times this voter was refused at submit by the eligibility check (the
    in-game UID requirement among them) plus the failed UID links the vote sheet reports itself
    (frontend KolVoteSheet). A self-report can only ever add a flag to the reporter's own ballot, so
    trusting it costs nothing. `voter_key` is HMAC(Poll.tracking_key, user id), the same value
    stamped on PollResponse.voter_key, so the two join without a user id on either side.
    """

    open_id = models.AutoField(primary_key=True)
    poll = models.ForeignKey(Poll, on_delete=models.CASCADE, related_name="sheet_opens")
    voter_key = models.CharField(max_length=64)
    opened_at = models.DateTimeField(default=timezone.now)
    failed_checks = models.PositiveIntegerField(default=0)

    class Meta:
        unique_together = ("poll", "voter_key")

    def __str__(self):
        return f"sheet opened on {self.poll_id}"


class PollReviewLog(models.Model):
    """Append-only record of every review of a flagged ballot: who decided, when, what, and why.

    PollResponse.review_state holds the CURRENT decision; this table keeps every one, so a ballot
    removed and later restored still shows both steps. A removal without a reason is refused by
    admin_review_response before anything is written ("the reason for every removal is recorded",
    deck Revision 9 slide 06).
    """

    ACTION_CLEAR = "clear"
    ACTION_REMOVE = "remove"
    ACTION_RESTORE = "restore"
    ACTION_CHOICES = [(ACTION_CLEAR, "Looks fine"), (ACTION_REMOVE, "Removed"), (ACTION_RESTORE, "Restored")]

    log_id = models.AutoField(primary_key=True)
    response = models.ForeignKey(PollResponse, on_delete=models.CASCADE, related_name="review_log")
    action = models.CharField(max_length=10, choices=ACTION_CHOICES)
    reason = models.TextField(blank=True, default="")
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name="+",
    )
    at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-log_id"]

    def __str__(self):
        return f"{self.action} on response {self.response_id}"


class VoterWhatsApp(models.Model):
    """The WhatsApp number a voter has PROVED is theirs, for editions with whatsapp_required (owner, 2 Nov 2026,
    inbox #447 #449: "people who vote to have a Whatsapp number saved and then they must verify it to vote").

    One row per account, and a number belongs to one account (unique): the point is that one person counts
    once. Proved either way (afc_polls.whatsapp_votes): the voter SENDS US the code from the number
    (method "inbound", free for them and for AFC, the number is the message's sender), or AFC sends a code
    to a number they type and they type it back (method "code"). Never shown in full on any page: the vote
    sheet shows the last four digits.
    """

    INBOUND = "inbound"
    CODE = "code"
    METHOD_CHOICES = [(INBOUND, "They sent us the code"), (CODE, "We sent them a code")]

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="voter_whatsapp")
    number = models.CharField(max_length=20, unique=True)        # E.164, "+2348012345678"
    method = models.CharField(max_length=8, choices=METHOD_CHOICES)
    verified_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return "VoterWhatsApp(user=%s, ...%s)" % (self.user_id, self.number[-4:])


class VoterWhatsAppCode(models.Model):
    """A code waiting to prove a number (afc_polls.whatsapp_votes). `number` is empty for an INBOUND code (the
    voter sends it to us, so the number is whatever WhatsApp says sent it) and set for a CODE code (we sent it
    there). Stored HASHED (R63): a live code never sits readable in the database."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="voter_whatsapp_codes")
    kind = models.CharField(max_length=8, choices=VoterWhatsApp.METHOD_CHOICES)
    code_hash = models.CharField(max_length=64, db_index=True)
    number = models.CharField(max_length=20, blank=True, default="")
    attempts = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["user", "kind", "-created_at"])]



# THE KOL CREATORS' NOMINATION ROUND (owner, 25 to 26 Nov 2026, AFC inbox #633 / #634)
# Design: WEBSITE/tasks/kol-nominations-design-2026-11-25.md. The creators on Garena's KOL List nominate each other
# (up to 6 per award, themselves allowed, and anybody they add by TikTok handle: #637) with a PERSONAL CODE each:
# no account. The round's ballots are an ordinary
# Poll (six multiple-choice questions), written only through afc_polls.kol_nominations, which owns every rule below.


class KolNominationRound(models.Model):
    """The nomination round of one KOL edition.

    WHY THE POLL HAS NO EDITION: every public door reads `edition.polls` (edition_detail, list_editions,
    hall of fame, metrics, live_view, announce). A nomination poll linked there would show up as an award
    ballot, so `poll.edition` stays NULL and `poll.visibility` stays DRAFT, and this row is the only link.

    WHY ITS OWN DATES: the KOL edition stays HIDDEN until the public release (#543), and the creators nominate
    before that, so open / closed here never reads `edition.hidden` or `Poll.is_open()`.
    """

    NOT_OPEN = "not_open"
    OPEN = "open"
    CLOSED = "closed"

    round_id = models.AutoField(primary_key=True)
    edition = models.OneToOneField(AwardsEdition, on_delete=models.CASCADE, related_name="kol_round")
    poll = models.OneToOneField(Poll, on_delete=models.CASCADE, related_name="kol_round")
    opens_at = models.DateTimeField(null=True, blank=True)
    closes_at = models.DateTimeField(null=True, blank=True)
    # Wrong codes typed at the door, all connections together. Shown on the admin tab; never locks anybody out
    # (a global lock would let one stranger shut all 110 creators out). The per-connection limit is in the door.
    failed_attempts = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"kol round {self.edition_id}"

    def state(self, now=None):
        """NOT_OPEN, OPEN or CLOSED, from the round's own dates. No opens_at means not open."""
        now = now or timezone.now()
        if self.closes_at and self.closes_at <= now:
            return self.CLOSED
        if not self.opens_at or self.opens_at > now:
            return self.NOT_OPEN
        return self.OPEN


# Where KolCreator.photo files live under MEDIA_ROOT (one folder, so nginx's media rules and a backup read it whole).
KOL_PHOTO_DIR = "kol/creators/"


class KolCreator(models.Model):
    """A candidate of the round. Two origins:

    - LIST: a creator on Garena's KOL List, a voter AND a candidate. Imported by `manage.py kol_import_creators`
      from a JSON made out of the private sheet (tools/kol_sheet_to_json.py).
    - WRITE_IN: somebody a creator typed in by TikTok handle (owner, 26 Nov 2026, #636 / #637: "creators can add and
      nominate anybody ... everyone else should be able to see that person"). A candidate on EVERY creator's ballot,
      never a voter: no code is made for them and the door refuses one (kol_nominations.live_code).

    `active = False` switches a candidate off: their code stops working, the ballot stops listing them, and picks of
    them leave the tally. A duplicate write-in is MERGED into the person it duplicates (kol_nominations.merge_write_in):
    its picks move there, it is switched off, and `merged_into` remembers where they went.

    CONTACT (owner, 27 Nov 2026, #644: "a field for email and Whatsapp number for us to reach them", "Both, required
    on ballot"; reverses the design's "no email on the server"). `email` and `whatsapp` are typed by an admin (or
    loaded from Garena's sheet by `manage.py kol_import_contacts`) and asked of the creator once on the ballot
    (kol_nominations.contact); `contact_given_at` says the creator gave them, which the ballot requires before any
    pick is saved. Read only by the admin tab (poll admins and Garena's KOL admins) and the code emails
    (kol_emails); never sent back to a code holder, so a leaked code never leaks a number."""

    LIST = "list"
    WRITE_IN = "write-in"
    ORIGIN_CHOICES = [(LIST, "On Garena's KOL List"), (WRITE_IN, "Added by a creator")]

    creator_id = models.AutoField(primary_key=True)
    edition = models.ForeignKey(AwardsEdition, on_delete=models.CASCADE, related_name="kol_creators")
    name = models.CharField(max_length=200)
    # Lower case, no "@": the key the import upserts on and the ballot searches by.
    tiktok_handle = models.CharField(max_length=100)
    country = models.CharField(max_length=80, blank=True, default="")
    sheet_status = models.CharField(max_length=20, blank=True, default="")    # the sheet's Added / Probation / ...
    tiktok_id = models.CharField(max_length=40, blank=True, default="")      # the sheet's TT ID, for the stats join
    active = models.BooleanField(default=True)
    origin = models.CharField(max_length=10, choices=ORIGIN_CHOICES, default=LIST)
    # The list creator who typed this write-in in. Kept for the per-creator cap on additions; never shown to anybody,
    # because who added whom says who nominated whom (the admin sees only a count per creator).
    added_by = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="write_ins")
    merged_into = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="merged_from")
    # #644: how AFC and Garena reach the creator. `whatsapp` is "+<country code><number>", digits only after the "+".
    email = models.EmailField(max_length=254, blank=True, default="")
    whatsapp = models.CharField(max_length=20, blank=True, default="")
    contact_given_at = models.DateTimeField(null=True, blank=True)
    # #657 (owner, 27 Nov 2026: "do a separate switch for that"): whether this creator's OWN saved ballot counts. Separate
    # from `active` (which takes them out as a voter AND as a nominee, but leaves a ballot already saved counting). Off:
    # their ballot stays saved and visible to admins, but leaves the tally, "Have nominated" and Garena's live page.
    ballot_counts = models.BooleanField(default=True)
    # #671 follow-up (owner, 12 Dec 2026: "build everything else left"; the judges' design had left faces out for
    # time): ONE picture of the creator, shown beside their name on the judges' ballot and the admin Judges tab. It
    # belongs to the creator, never to a nominee, so a creator nominated in three awards is uploaded once and every
    # award shows the same face. Written only by kol_nominations.admin_creator_photo (bytes decoded, re-encoded to
    # JPEG, opaque name: R70 / R87); read only through kol_nominations.creator_photo_url.
    photo = models.ImageField(upload_to=KOL_PHOTO_DIR, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ("edition", "tiktok_handle")
        ordering = ["name", "creator_id"]

    def __str__(self):
        return f"{self.name} (@{self.tiktok_handle})"


class KolCreatorOption(models.Model):
    """Which PollOption stands for which creator: one per creator per award. Option ids never leave the server;
    the ballot speaks in creator ids and kol_nominations maps them here."""

    creator = models.ForeignKey(KolCreator, on_delete=models.CASCADE, related_name="options")
    option = models.OneToOneField(PollOption, on_delete=models.CASCADE, related_name="kol_creator_link")

    def __str__(self):
        return f"{self.creator_id} -> {self.option_id}"


class KolVoterCode(models.Model):
    """A creator's personal code. Found by a keyed hash (R63); also kept ENCRYPTED (code_sealed, its own Fernet key)
    so a poll admin can copy it from the site (owner, 26 Nov 2026, #640: "Should be able to copy codes from the
    site"). A new code revokes the old one; the ballot belongs to the creator, not the code, so the picks survive
    (kol_nominations.respondent_key_for).

    SPARE codes (#639: "codes that are not linked to anybody in case of we find creators who should be able to vote,
    but are not on the list") are made with no creator (`spare = True`, `creator = NULL`); the first person to open
    one says who they are (kol_nominations.claim) and the code is theirs from then on. `edition` says which round a
    code belongs to, which a spare code cannot read off a creator."""

    code_id = models.AutoField(primary_key=True)
    creator = models.ForeignKey(KolCreator, on_delete=models.CASCADE, related_name="codes", null=True, blank=True)
    edition = models.ForeignKey(AwardsEdition, on_delete=models.CASCADE, related_name="kol_codes", null=True,
                                blank=True)
    spare = models.BooleanField(default=False)
    code_hash = models.CharField(max_length=64, unique=True)
    code_sealed = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"code {self.code_id} of {self.creator_id}"


class KolEmail(models.Model):
    """One email to a KOL creator (owner, 27 Nov 2026): their personal code (#646: "send individually or ... selected
    ... or to send to all", queued from the admin tab) or their own picks (#648: "request to send their own votes to
    their mails", from the ballot). Written by afc_polls.kol_emails, which sends on a paced thread and records how it
    went here; the admin tab shows the latest CODE email per creator. Never holds the code itself: the sender reads it
    from the creator's live KolVoterCode when the message goes out.

    JUDGES (#671, owner 11 Dec 2026): a JUDGE_CODE row is the invitation to a KOL judge (KolJudge) with their personal
    code; `creator` is then NULL and `judge` set. One table and one sender (kol_emails) own every KOL email, so the
    judges' invitations are paced and retried exactly like the creators' codes."""

    CODE = "code"
    PICKS = "picks"
    JUDGE_CODE = "judge_code"
    KIND_CHOICES = [(CODE, "Personal code"), (PICKS, "Their own picks"), (JUDGE_CODE, "A judge's invitation")]
    QUEUED = "queued"
    SENT = "sent"
    FAILED = "failed"
    STATUS_CHOICES = [(QUEUED, "Queued"), (SENT, "Sent"), (FAILED, "Failed")]

    email_id = models.AutoField(primary_key=True)
    # Exactly one of creator / judge is set: a creator's code or picks, or a judge's invitation (#671).
    creator = models.ForeignKey(KolCreator, on_delete=models.CASCADE, related_name="emails", null=True, blank=True)
    judge = models.ForeignKey("KolJudge", on_delete=models.CASCADE, related_name="emails", null=True, blank=True)
    kind = models.CharField(max_length=12, choices=KIND_CHOICES, default=CODE)
    to_address = models.EmailField(max_length=254)
    status = models.CharField(max_length=8, choices=STATUS_CHOICES, default=QUEUED)
    # Why a FAILED one failed, as a code the tab translates (kol_email_send_failed, kol_code_gone, ...).
    error = models.CharField(max_length=40, blank=True, default="")
    # The admin who pressed send (NULL for a creator's own request, or once that admin account is gone).
    sent_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="kol_emails_sent")
    queued_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-queued_at", "-email_id"]

    def __str__(self):
        return f"kol email {self.email_id} ({self.kind}, {self.status})"


class KolBallotEvent(models.Model):
    """One moment on a KOL nomination ballot that the saved picks cannot tell afterwards (inbox #653, owner 27 Nov
    2026: "the metrics page should show very very detailed info, who was most searched (how many times), average time
    to nominate, stuff like that"). Four kinds:

    - OPENED: the ballot was opened with a code (the door, or the cookie's GET), at most once per code per
      OPEN_GAP so a visit is one row however many times the page reloads. Gives first open and visits.
    - SEARCH: the creator searched the candidates in one award. `query` is what they typed (trimmed, lower case,
      at most 60 characters), `result_count` how many names came up, `picked` who they then picked from the results
      (NULL when they picked nobody). Sent by the ballot page when a search ends (afc_polls.kol_metrics.search_log).
    - COMPLETE: the first save after which the ballot counted (every award holds somebody other than the voter).
    - CHANGED: a save that swapped or removed picks; `result_count` is how many (the same count as the
      PollPickSwitch rows it wrote, which carry no ballot). Gives changes per ballot and changes after counting.

    Written by afc_polls.kol_metrics (record_open / record_complete / search_log); read only by
    kol_metrics.metrics for the admin Metrics tab (GET polls/admin/kol-nominations/<edition>/metrics/). Never shown
    to a creator. Holds no address and no device id: the device TYPE only, like PollResponse.device_type."""

    OPENED = "opened"
    SEARCH = "search"
    COMPLETE = "complete"
    CHANGED = "changed"
    KIND_CHOICES = [(OPENED, "Opened"), (SEARCH, "Searched"), (COMPLETE, "Counted"), (CHANGED, "Changed picks")]

    event_id = models.AutoField(primary_key=True)
    edition = models.ForeignKey(AwardsEdition, on_delete=models.CASCADE, related_name="kol_ballot_events")
    # The code that made the call, and the creator behind it (NULL for a spare code nobody has claimed yet).
    code = models.ForeignKey(KolVoterCode, on_delete=models.SET_NULL, null=True, blank=True, related_name="events")
    creator = models.ForeignKey(KolCreator, on_delete=models.CASCADE, null=True, blank=True,
                                related_name="ballot_events")
    kind = models.CharField(max_length=8, choices=KIND_CHOICES)
    question = models.ForeignKey(PollQuestion, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    query = models.CharField(max_length=60, blank=True, default="")
    result_count = models.IntegerField(null=True, blank=True)
    picked = models.ForeignKey(KolCreator, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    device_type = models.CharField(max_length=10, blank=True, default="")
    at = models.DateTimeField(default=timezone.now, db_index=True)

    class Meta:
        ordering = ["at", "event_id"]
        indexes = [models.Index(fields=["edition", "kind", "at"])]

    def __str__(self):
        return f"kol ballot event {self.event_id} ({self.kind})"


# ── The KOL Awards judges' vote (inbox #671, owner 11 Dec 2026) ──
# Design: WEBSITE/tasks/kol-judges-design-2026-12-11.md. Garena's process gives a panel of five blind judges 30 of each
# KOL Award winner's score. Each judge opens a personal link (a code, no AFC account, like the creators' round) and
# RANKS the five nominees of every award; 1st is worth 5 points down to 1 for 5th. The rankings are an ordinary Poll
# (six ranking questions), written only through afc_polls.kol_judging, which owns every rule below.


class KolJudgingRound(models.Model):
    """The judges' round of one KOL edition. The creators' round's sibling: its poll has no edition and stays a DRAFT
    for the same reason (KolNominationRound's docstring), its dates are its own, and open / closed follows the SAME
    rule (state is KolNominationRound.state itself, never a copy)."""

    NOT_OPEN = KolNominationRound.NOT_OPEN
    OPEN = KolNominationRound.OPEN
    CLOSED = KolNominationRound.CLOSED

    round_id = models.AutoField(primary_key=True)
    edition = models.OneToOneField(AwardsEdition, on_delete=models.CASCADE, related_name="kol_judging")
    poll = models.OneToOneField(Poll, on_delete=models.CASCADE, related_name="kol_judging")
    opens_at = models.DateTimeField(null=True, blank=True)
    closes_at = models.DateTimeField(null=True, blank=True)
    # Wrong codes typed at the judges' door, all connections together (shown on the admin tab, never a lock).
    failed_attempts = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    state = KolNominationRound.state            # DECIDE ONCE: the creators' round's own open / closed rule

    def __str__(self):
        return f"kol judging {self.edition_id}"


class KolJudge(models.Model):
    """One judge of a KOL edition, typed in by an admin on the Judges tab. Never shown to another judge (the panel is
    BLIND, and its members never know each other): their name, email and WhatsApp number are read only by the admin
    tab and the invitation email (kol_emails). `active = False` takes a judge off the panel: their code stops at once
    and their ranking leaves the results."""

    judge_id = models.AutoField(primary_key=True)
    edition = models.ForeignKey(AwardsEdition, on_delete=models.CASCADE, related_name="kol_judges")
    name = models.CharField(max_length=120)
    email = models.EmailField(max_length=254, blank=True, default="")
    whatsapp = models.CharField(max_length=20, blank=True, default="")      # "+<country code><number>"
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name", "judge_id"]

    def __str__(self):
        return f"judge {self.judge_id} of {self.edition_id}"


class KolJudgeCode(models.Model):
    """A judge's personal code: found by a keyed hash under its own domain (so a creator's code can never open a
    judge's ballot), kept sealed for the admin's Copy code (R63), like KolVoterCode. A new code revokes the old one;
    the ranking belongs to the judge, not the code (kol_judging.judge_key)."""

    code_id = models.AutoField(primary_key=True)
    judge = models.ForeignKey(KolJudge, on_delete=models.CASCADE, related_name="codes")
    code_hash = models.CharField(max_length=64, unique=True)
    code_sealed = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"judge code {self.code_id} of {self.judge_id}"


class KolNominee(models.Model):
    """One of the five nominees of one award in the judges' round: which creator of the edition (KolCreator) the
    award's PollOption stands for. Option ids never leave the server; the judge's page speaks in nominee ids and
    kol_judging maps them here. Set by an admin (kol_judging.set_nominees) only while judging has not opened."""

    nominee_id = models.AutoField(primary_key=True)
    round = models.ForeignKey(KolJudgingRound, on_delete=models.CASCADE, related_name="nominees")
    question = models.ForeignKey(PollQuestion, on_delete=models.CASCADE, related_name="kol_nominees")
    creator = models.ForeignKey(KolCreator, on_delete=models.CASCADE, related_name="judging_nominations")
    option = models.OneToOneField(PollOption, on_delete=models.CASCADE, related_name="kol_nominee_link")
    order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        unique_together = ("question", "creator")
        ordering = ["question_id", "order", "nominee_id"]

    def __str__(self):
        return f"nominee {self.creator_id} in {self.question_id}"
