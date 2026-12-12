"""
afc_polls.urls - route table for the poll engine.

Mounted at `polls/` in afc/urls.py. The literal `admin/` routes are declared BEFORE the
`<slug:slug>/` patterns so an admin route can never be swallowed by a poll whose slug happens to
be "admin". See views.py's header for request/response shapes and which frontend surface consumes
each endpoint.
"""
from django.urls import path

from . import kol_judging, kol_metrics, kol_nominations, views, views_hof, whatsapp_votes

urlpatterns = [
    # ── admin (declared first: literal prefix before the <slug:slug> patterns) ──
    path("admin/polls/", views.admin_polls, name="polls_admin_list_create"),           # GET, POST
    path("admin/polls/<slug:slug>/", views.admin_poll_detail,
         name="polls_admin_detail"),                                          # GET, PATCH, DELETE
    path("admin/polls/<slug:slug>/questions/", views.admin_save_questions,
         name="polls_admin_questions"),                                                      # PUT
    path("admin/polls/<slug:slug>/options/<int:option_id>/film/", views.admin_option_film,
         name="polls_admin_option_film"),                                              # POST, DELETE
    path("admin/polls/<slug:slug>/options/<int:option_id>/image/", views.admin_option_image,
         name="polls_admin_option_image"),                                             # POST, DELETE
    path("admin/polls/<slug:slug>/options/<int:option_id>/winner-film/", views.admin_option_film,
         {"field": "winner_film"}, name="polls_admin_option_winner_film"),             # POST, DELETE
    path("admin/polls/<slug:slug>/results/", views.admin_results,
         name="polls_admin_results"),                                                        # GET
    path("admin/polls/<slug:slug>/publish-winner/", views.admin_publish_winner,
         name="polls_admin_publish_winner"),                                                # POST
    path("admin/polls/<slug:slug>/announce/", views.admin_announce,
         name="polls_admin_announce"),                                                      # POST
    path("admin/editions/<slug:slug>/metrics/", views.admin_edition_metrics,
         name="polls_admin_edition_metrics"),                                        # GET
    # ── vote tracking (inbox #453 / #457): flags, review, Garena's live link ──
    path("admin/polls/<slug:slug>/flags/", views.admin_poll_flags,
         name="polls_admin_flags"),                                                          # GET
    path("admin/polls/<slug:slug>/responses/<int:response_id>/review/", views.admin_review_response,
         name="polls_admin_review_response"),                                               # POST
    path("admin/editions/<slug:slug>/live-link/", views.admin_edition_live_link,
         name="polls_admin_edition_live_link"),                                     # POST, DELETE
    path("admin/legacy-ballot-metrics/", views.admin_legacy_ballot_metrics,
         name="polls_admin_legacy_ballot_metrics"),                                  # GET
    # The KOL creators' nomination round, admin side (inbox #633 / #634). See kol_nominations.py.
    path("admin/kol-nominations/", kol_nominations.admin_editions,
         name="polls_admin_kol_editions"),                                         # GET: editions with a round (#641)
    path("admin/kol-nominations/<slug:edition_slug>/", kol_nominations.admin_round,
         name="polls_admin_kol_round"),                                                    # GET, POST
    path("admin/kol-nominations/<slug:edition_slug>/codes/", kol_nominations.admin_codes,
         name="polls_admin_kol_codes"),                                                         # POST
    path("admin/kol-nominations/<slug:edition_slug>/codes/<int:code_id>/", kol_nominations.admin_code,
         name="polls_admin_kol_code"),                                                        # GET, DELETE (#640)
    path("admin/kol-nominations/<slug:edition_slug>/creators/<int:creator_id>/", kol_nominations.admin_creator,
         name="polls_admin_kol_creator"),                                                      # PATCH
    path("admin/kol-nominations/<slug:edition_slug>/creators/<int:creator_id>/photo/",
         kol_nominations.admin_creator_photo, name="polls_admin_kol_creator_photo"),           # POST, DELETE (#671)
    path("admin/kol-nominations/<slug:edition_slug>/emails/", kol_nominations.admin_emails,
         name="polls_admin_kol_emails"),                                                        # POST (#646)
    path("admin/kol-nominations/<slug:edition_slug>/metrics/", kol_metrics.admin_metrics,
         name="polls_admin_kol_metrics"),                                                        # GET (#653)
    # The KOL judges' ranking, admin side (inbox #671). See kol_judging.py.
    path("admin/kol-judging/<slug:edition_slug>/", kol_judging.admin_round,
         name="polls_admin_kol_judging"),                                                       # GET, POST
    path("admin/kol-judging/<slug:edition_slug>/nominees/<int:question_id>/", kol_judging.admin_nominees,
         name="polls_admin_kol_judging_nominees"),                                              # PUT
    path("admin/kol-judging/<slug:edition_slug>/candidates/", kol_judging.admin_candidates,
         name="polls_admin_kol_judging_candidates"),                                            # POST
    path("admin/kol-judging/<slug:edition_slug>/judges/", kol_judging.admin_judges,
         name="polls_admin_kol_judging_judges"),                                                # POST
    path("admin/kol-judging/<slug:edition_slug>/judges/<int:judge_id>/", kol_judging.admin_judge,
         name="polls_admin_kol_judging_judge"),                                                 # PATCH
    path("admin/kol-judging/<slug:edition_slug>/judges/<int:judge_id>/code/", kol_judging.admin_judge_code,
         name="polls_admin_kol_judging_code"),                                                  # GET, POST
    path("admin/kol-judging/<slug:edition_slug>/emails/", kol_judging.admin_judge_emails,
         name="polls_admin_kol_judging_emails"),                                                # POST
    path("admin/kol-judging/<slug:edition_slug>/results.csv", kol_judging.admin_results_csv,
         name="polls_admin_kol_judging_csv"),                                                   # GET
    path("admin/editions/", views.admin_editions, name="polls_admin_editions"),        # GET, POST
    path("admin/editions/<slug:slug>/", views.admin_edition_detail,
         name="polls_admin_edition_detail"),                                          # PATCH, DELETE

    # ── awards editions, public. Declared before <slug:slug>/ for the same reason `admin/` is:
    #    a poll whose slug happened to be "editions" would otherwise swallow the route ──
    path("editions/", views.list_editions, name="polls_editions"),                           # GET
    # The hall of fame: every published winner of every released edition (inbox #445). See views_hof.py.
    path("hall-of-fame/", views_hof.hall_of_fame, name="polls_hall_of_fame"),                # GET
    # One WhatsApp number, one ballot (inbox #447 #449): prove a number before voting. See whatsapp_votes.py.
    path("whatsapp/", whatsapp_votes.whatsapp_status, name="polls_whatsapp_status"),         # GET
    path("whatsapp/start/", whatsapp_votes.whatsapp_start, name="polls_whatsapp_start"),     # POST
    path("whatsapp/send-code/", whatsapp_votes.whatsapp_send_code, name="polls_whatsapp_send_code"),  # POST
    path("whatsapp/verify/", whatsapp_votes.whatsapp_verify, name="polls_whatsapp_verify"),  # POST
    path("editions/<slug:slug>/", views.edition_detail, name="polls_edition_detail"),        # GET
    path("watch/", views.watch, name="polls_watch"),                                # POST, DELETE
    # Garena's private live page reads by its token (live_view). Two segments, so it could never be
    # a poll slug, but it sits with the other literal prefixes all the same.
    path("live/<str:token>/", views.live_view, name="polls_live_view"),                      # GET

    # The KOL creators' nomination round (inbox #633 / #634): a personal code, then a cookie. See kol_nominations.py.
    path("kol-nominations/<slug:edition_slug>/door/", kol_nominations.door, name="polls_kol_door"),       # POST
    path("kol-nominations/<slug:edition_slug>/ballot/", kol_nominations.ballot, name="polls_kol_ballot"),  # GET, PUT
    path("kol-nominations/<slug:edition_slug>/write-in/", kol_nominations.write_in,
         name="polls_kol_write_in"),                                                                  # POST (#637)
    path("kol-nominations/<slug:edition_slug>/claim/", kol_nominations.claim,
         name="polls_kol_claim"),                                                                     # POST (#639)
    path("kol-nominations/<slug:edition_slug>/signout/", kol_nominations.signout,
         name="polls_kol_signout"),                                                                   # POST
    path("kol-nominations/<slug:edition_slug>/contact/", kol_nominations.contact,
         name="polls_kol_contact"),                                                                   # PUT (#644)
    path("kol-nominations/<slug:edition_slug>/email-me/", kol_nominations.email_me,
         name="polls_kol_email_me"),                                                                  # POST (#648)
    path("kol-nominations/<slug:edition_slug>/search/", kol_metrics.search_log,
         name="polls_kol_search"),                                                                    # POST (#653)
    # The KOL judges' ranking (inbox #671): a personal code, then a cookie. See kol_judging.py.
    path("kol-judging/<slug:edition_slug>/door/", kol_judging.door, name="polls_kol_judging_door"),        # POST
    path("kol-judging/<slug:edition_slug>/ballot/", kol_judging.ballot,
         name="polls_kol_judging_ballot"),                                                            # GET, PUT
    path("kol-judging/<slug:edition_slug>/signout/", kol_judging.signout,
         name="polls_kol_judging_signout"),                                                           # POST

    # ── public ──
    path("", views.list_polls, name="polls_list"),                                           # GET
    path("<slug:slug>/", views.poll_detail, name="polls_detail"),                            # GET
    path("<slug:slug>/responses/", views.submit_response, name="polls_submit"),             # POST
    path("<slug:slug>/team-answer/", views.captain_override, name="polls_captain_override"),
    path("<slug:slug>/sheet-opened/", views.sheet_opened, name="polls_sheet_opened"),        # POST
]
