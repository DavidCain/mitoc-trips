from datetime import date, datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup
from django.template import Context, Template
from django.test import SimpleTestCase, TestCase
from freezegun import freeze_time

import ws.utils.dates as date_utils
from ws import enums, models
from ws.templatetags import signup_tags
from ws.tests import factories, strip_whitespace


@freeze_time("11 Dec 2025 12:00:00 EST")
class SignupForTripTests(TestCase):
    @staticmethod
    def _make_trip(**kwargs):
        """Create an upcoming FCFS trip."""
        trip_kwargs = {
            "program": enums.Program.CLIMBING.value,
            "name": "Some Cool Upcoming Trip",
            "trip_date": date(2025, 12, 14),
            "signups_open_at": datetime(
                2025, 12, 10, 12, 0, tzinfo=ZoneInfo("America/New_York")
            ),
            "signups_close_at": datetime(
                2025, 12, 13, 21, 30, tzinfo=ZoneInfo("America/New_York")
            ),
            "algorithm": "fcfs",
            **kwargs,
        }
        return factories.TripFactory.create(**trip_kwargs)

    @staticmethod
    def _leader(activity):
        participant = factories.ParticipantFactory.create()
        participant.leaderrating_set.add(
            factories.LeaderRatingFactory.create(
                participant=participant, activity=activity
            )
        )
        return participant

    def _render(self, participant, trip=None):
        trip = trip or self._make_trip()
        existing_signup = trip.signup_set.filter(participant=participant).first()
        context = Context(
            {
                "trip": trip,
                "participant": participant,
                "user": participant.user,
                "existing_signup": existing_signup,
            }
        )
        html_template = Template(
            "{% load signup_tags %}{% signup_for_trip trip participant existing_signup %}"
        )
        raw_html = html_template.render(context)
        return BeautifulSoup(raw_html, "html.parser")

    def test_participant_with_problems_must_correct_them_first(self):
        # Make a Participant without a full name (we require one)
        participant = factories.ParticipantFactory.create(name="Houdini")
        trip = self._make_trip()

        self.assertIn(
            enums.TripIneligibilityReason.PROFILE_PROBLEM,
            participant.reasons_cannot_attend(trip),
        )
        self.assertCountEqual(
            participant.problems_with_profile, [enums.ProfileProblem.MISSING_FULL_NAME]
        )

        soup = self._render(participant, trip)

        text = soup.find(class_="alert-danger").get_text(" ", strip=True)
        self.assertIn("update your personal information", text)

    def test_wimp_cannot_sign_up_for_trip(self):
        """You can't be the emergency contact while attending a trip."""
        wimp_participant = factories.ParticipantFactory.create()
        trip = self._make_trip(wimp=wimp_participant)
        self.assertCountEqual(
            wimp_participant.reasons_cannot_attend(trip),
            [enums.TripIneligibilityReason.IS_TRIP_WIMP],
        )

        soup = self._render(wimp_participant, trip)

        info = soup.find(class_="alert-info").get_text(" ", strip=True)
        self.assertEqual(info, "Signups are open!")

        self.assertEqual(
            strip_whitespace(soup.find(class_="alert-danger").text),
            "In order to participate on this trip, you must be replaced in your role as the trip WIMP.",
        )
        self.assertIsNone(soup.find("form"))

    def test_leader_signup_allowed_for_open_activities(self):
        """Any leader can sign up as a leader for open program trips."""
        circus_trip = self._make_trip(
            allow_leader_signups=True,
            activity=models.LeaderRating.CIRCUS,
            program=enums.Program.CIRCUS.value,
        )
        self.assertTrue(circus_trip.signups_open)
        leader = self._leader(models.LeaderRating.CLIMBING)

        # Leader can attend, so we can expect the signup flow!
        self.assertFalse(any(leader.reasons_cannot_attend(circus_trip)))

        soup = self._render(leader, circus_trip)
        self.assertTrue(
            soup.find("button", type="submit", string="Sign up as participant")
        )
        self.assertTrue(soup.find("button", type="submit", string="Sign up as leader"))

    def test_leaders_with_rating_can_sign_up(self):
        """Leaders with an active rating in the activity can sign up as leaders."""
        climbing_trip = self._make_trip(
            allow_leader_signups=True,
            activity=models.LeaderRating.CLIMBING,
            program=enums.Program.CLIMBING.value,
        )
        climbing_leader = self._leader(models.LeaderRating.CLIMBING)

        climbing_soup = self._render(climbing_leader, climbing_trip)
        climbing_form = climbing_soup.find("form", attrs={"action": "/trips/signup/"})
        self.assertTrue(
            climbing_form.find(
                "button",
                type="submit",
                string="Sign up as participant",
                attrs={"formaction": None},  # Uses default form `action`
            )
        )
        self.assertTrue(
            climbing_form.find(
                "button",
                type="submit",
                string="Sign up as leader",
                attrs={"formaction": "/trips/signup/leader/"},
            )
        )

        hiking_leader = self._leader(models.LeaderRating.HIKING)
        soup = self._render(hiking_leader, climbing_trip)
        self.assertTrue(soup.find("button", type="submit", string="Sign up"))
        self.assertFalse(soup.find("button", type="submit", string="Sign up as leader"))

    def test_not_yet_open(self):
        trip = self._make_trip(
            signups_open_at=datetime(
                2025, 12, 12, 13, 45, tzinfo=ZoneInfo("America/New_York")
            ),
            signups_close_at=datetime(
                2025, 12, 13, 23, 59, tzinfo=ZoneInfo("America/New_York")
            ),
            allow_leader_signups=True,
            activity=models.LeaderRating.BIKING,
            program=enums.Program.BIKING.value,
        )
        self.assertTrue(trip.signups_not_yet_open)

        # The participant may attend this trip, signups just aren't open.
        participant = factories.ParticipantFactory.create()
        self.assertFalse(any(participant.reasons_cannot_attend(trip)))
        soup = self._render(participant, trip)
        self.assertEqual(
            soup.find(class_="alert-info").get_text(" ", strip=True),
            "Signups for this trip are not yet open.",
        )
        self.assertIsNone(soup.find("form"))

        # Make that same participant into a leader!
        rating = factories.LeaderRatingFactory.create(
            participant=participant, activity=models.LeaderRating.BIKING
        )
        participant.leaderrating_set.add(rating)
        leader_soup = self._render(participant, trip)
        self.assertEqual(
            leader_soup.find(class_="alert-info").get_text(" ", strip=True),
            "Signups for this trip are not yet open.",
        )
        self.assertTrue(participant.is_leader)

        # The trip is upcoming, allows leader signups, and the participant can lead biking trips!
        self.assertEqual(
            leader_soup.find(class_="alert-success").get_text(" ", strip=True),
            "However, you can sign up early as a leader!",
        )
        self.assertTrue(leader_soup.find("form"))

    def test_closed_trip(self):
        """Nobody may sign up after signups close."""
        trip = self._make_trip(
            signups_close_at=datetime(
                2025, 12, 11, 11, 11, tzinfo=ZoneInfo("America/New_York")
            )
        )
        self.assertTrue(trip.signups_closed)
        soup = self._render(factories.ParticipantFactory.create(), trip)
        self.assertEqual(
            soup.find(class_="alert-info").get_text(" ", strip=True),
            "Signups for this trip are closed.",
        )
        self.assertIsNone(soup.find("form"))

    def test_already_signed_up(self):
        """We prohibit people from signing up twice."""
        trip = self._make_trip()
        signup = factories.SignUpFactory.create(trip=trip, on_trip=True)
        self.assertTrue(trip.upcoming)

        soup = self._render(signup.participant, trip)
        self.assertIsNone(soup.find("form"))
        self.assertEqual(
            soup.find(class_="alert-success").get_text(" ", strip=True),
            "You are signed up for this trip.",
        )
        self.assertTrue(
            soup.find(
                "p",
                string="If you can no longer attend this trip, let your leaders know.",
            )
        )

    def test_signed_up_for_lottery_trip_but_may_drop(self):
        """Participants can always drop off of lottery trips."""
        trip = self._make_trip(algorithm="lottery", let_participants_drop=False)
        signup = factories.SignUpFactory.create(trip=trip, on_trip=False)

        soup = self._render(signup.participant, trip)

        msg = soup.find(class_="alert-success").get_text(" ", strip=True)
        self.assertIn("You're signed up for this trip's lottery.", msg)
        self.assertIn("You'll find out if you have a spot after the lottery runs.", msg)

        self.assertIsNone(soup.find("form"))
        self.assertTrue(soup.find("delete", attrs={"data-label": "Drop off trip"}))

    def test_signed_up_for_fcfs_trip_but_may_drop(self):
        """FCFS trips can optionally support dropping off."""
        trip = self._make_trip(algorithm="fcfs", let_participants_drop=True)
        signup = factories.SignUpFactory.create(trip=trip, on_trip=True)

        soup = self._render(signup.participant, trip)
        self.assertIsNone(soup.find("form"))
        self.assertTrue(soup.find("delete", attrs={"data-label": "Drop off trip"}))

    def test_signed_up_for_another_trip_that_day(self):
        trip = self._make_trip(name="Some Trip That Same Day")

        signup = factories.SignUpFactory.create(trip=trip, on_trip=True)

        same_day_trip = self._make_trip()
        self.assertEqual(same_day_trip.trip_date, trip.trip_date)

        # The participant is warned if trying to sign up that they have a trip that day!
        soup = self._render(signup.participant, same_day_trip)
        danger = soup.find(class_="alert alert-danger")
        self.assertEqual(
            strip_whitespace(danger.text),
            "Are you sure you can attend? You're also attending Some Trip That Same Day.",
        )
        # They can still sign up, though!
        self.assertTrue(soup.find("form"))

    def test_leading_another_trip_that_day(self):
        trip = self._make_trip(name="Some Trip That Same Day")
        leader = self._leader(trip.activity)
        trip.leaders.add(leader)

        same_day_trip = self._make_trip()
        self.assertEqual(same_day_trip.trip_date, trip.trip_date)

        # The leader is warned that they have a trip that day!
        soup = self._render(leader, same_day_trip)
        danger = soup.find(class_="alert alert-danger")
        self.assertEqual(
            strip_whitespace(danger.text),
            "Are you sure you can attend? You're also attending Some Trip That Same Day.",
        )
        # They can still sign up, though!
        self.assertTrue(soup.find("form"))

    def test_same_day_but_no_warning(self):
        trip = self._make_trip(name="foo")

        # We only look at signups where you're *on* the trip
        signup = factories.SignUpFactory.create(trip=trip, on_trip=False)
        # TODO: Fix this weird bug. Why is `on_trip` becoming `True` when `trip` is present?
        # self.assertFalse(signup.on_trip)
        signup.on_trip = False
        signup.save()

        off_trip = signup.participant

        # Leading a trip or participating the previous day does not count!
        yesterday = self._make_trip(trip_date=trip.trip_date - timedelta(days=1))
        leader = self._leader(trip.activity)
        yesterday.leaders.add(leader)
        yesterday_par = factories.SignUpFactory.create(
            trip=yesterday, on_trip=True
        ).participant

        # None of these participants will be warned about same-day trips.
        same_day_trip = self._make_trip(name="Same Day")
        self.assertEqual(same_day_trip.trip_date, trip.trip_date)
        for par in [off_trip, leader, yesterday_par]:
            soup = self._render(par, same_day_trip)
            self.assertFalse(soup.find(class_="alert alert-danger"))
            self.assertTrue(soup.find("form"))


class MembershipActiveTests(TestCase):
    @staticmethod
    def _render(participant):
        context = Context({"participant": participant})
        html_template = Template(
            "{% load signup_tags %}{% if participant|dues_active %}Active!{% endif %}"
        )
        return html_template.render(context).strip()

    def test_no_cached_membership(self):
        """The filter just naively treats a lacking cached membership as not active."""
        raw_html = self._render(factories.ParticipantFactory.create(membership=None))
        self.assertEqual(raw_html, "")

    def test_current_dues(self):
        """Active memberships return True."""
        active_membership = factories.MembershipFactory.create()
        self.assertTrue(active_membership.dues_active)
        par = factories.ParticipantFactory.create(membership=active_membership)
        self.assertTrue(par.dues_active)

        self.assertEqual(self._render(par), "Active!")

    @freeze_time("11 Dec 2025 12:00:00 EST")
    def test_lapsed_dues(self):
        """Lapsed dues return False."""
        lapsed_dues = factories.MembershipFactory.create(
            membership_expires=date(2023, 11, 15)  # In the past.
        )
        self.assertFalse(lapsed_dues.dues_active)
        par = factories.ParticipantFactory.create(membership=lapsed_dues)
        self.assertFalse(par.dues_active)

        self.assertEqual(self._render(par), "")


class MissedLecturesForTest(TestCase):
    @staticmethod
    def _render(participant, trip):
        context = Context({"participant": participant, "trip": trip})
        html_template = Template(
            "{% load signup_tags %}{% if participant|missed_lectures_for:trip %}Missed!{% endif %}"
        )
        return html_template.render(context).strip()

    def test_no_participant(self):
        raw_html = self._render(participant=None, trip=factories.TripFactory.create())
        self.assertEqual(raw_html, "")

    def test_not_a_ws_trip(self):
        """WS trips don't regard participants as having 'missed'"""
        trip = factories.TripFactory.create(program=enums.Program.BIKING.value)
        par = factories.ParticipantFactory.create()
        self.assertEqual(self._render(par, trip), "")

    @freeze_time("Thu Jan 18 2018 12:00:00 EST")
    def test_missed(self):
        """We conditionally render content if the participant missed lectures."""
        par = factories.ParticipantFactory.create()
        trip = factories.TripFactory.create(
            program=enums.Program.WINTER_SCHOOL.value, trip_date=date(2018, 1, 20)
        )
        with mock.patch.object(date_utils, "ws_lectures_complete") as lectures_complete:
            lectures_complete.return_value = True
            self.assertEqual(self._render(par, trip), "Missed!")


class PairingInfoTest(TestCase):
    @staticmethod
    def _render(participant, user_viewing):
        context = Context({"participant": participant, "user_viewing": user_viewing})
        html_template = Template(
            "{% load signup_tags %}{% pairing_info participant user_viewing %}"
        )
        raw_html = html_template.render(context).strip()
        return BeautifulSoup(raw_html, "html.parser")

    def test_nothing_to_report(self):
        par = factories.ParticipantFactory.create()
        soup = self._render(par, user_viewing=True)
        self.assertFalse(strip_whitespace(soup.text))

    def test_unrequited_requests(self):
        """We tell participants if others have requested to be paired with them."""
        par = factories.ParticipantFactory.create()
        factories.LotteryInfoFactory.create(paired_with=par, participant__name="Bob Li")
        soup = self._render(par, user_viewing=True)
        self.assertEqual(
            strip_whitespace(soup.text),
            "Bob Li has requested to be paired with you. Change your pairing preferences",
        )

        # Add one more request, note that they're alphabetized
        factories.LotteryInfoFactory.create(paired_with=par, participant__name="Ana Ng")
        soup = self._render(par, user_viewing=True)
        self.assertEqual(
            [strip_whitespace(tag.text) for tag in soup.find_all("li")],
            [
                "Ana Ng has requested to be paired with you.",
                "Bob Li has requested to be paired with you.",
            ],
        )
        # We don't link to any participant, since normal users cannot see that
        self.assertEqual(soup.find("a").text, "Change your pairing preferences")

    def test_made_unrequited_requests(self):
        """We warn users if they requested to be paired with somebody else."""
        par = factories.ParticipantFactory.create()
        ringo = factories.ParticipantFactory.create(name="Ringo Starr")
        factories.LotteryInfoFactory.create(participant=par, paired_with=ringo)
        soup = self._render(par, user_viewing=True)
        self.assertEqual(
            strip_whitespace(soup.text),
            "Requested to be paired with Ringo Starr. "
            "Until Ringo Starr does the same, no effort will be made to place you both on the same trip. "
            "Change your pairing preferences",
        )

        self.assertEqual(
            strip_whitespace(self._render(par, user_viewing=False).text),
            "Requested to be paired with Ringo Starr.",
        )

    def test_user_is_not_viewing(self):
        """We render links to other participants (for leaders and admins)."""
        arthur = factories.ParticipantFactory.create(name="King Arthur")

        # Bob (and bob's pairing request) come first, but we'll sort for consistency
        bob = factories.ParticipantFactory.create(name="Bob Li")
        ana = factories.ParticipantFactory.create(name="Ana Ng")
        factories.LotteryInfoFactory.create(paired_with=arthur, participant=ana)
        factories.LotteryInfoFactory.create(paired_with=arthur, participant=bob)

        soup = self._render(arthur, user_viewing=False)
        self.assertEqual(
            [strip_whitespace(tag.text) for tag in soup.find_all("li")],
            [
                "Ana Ng has requested to be paired with King Arthur.",
                "Bob Li has requested to be paired with King Arthur.",
            ],
        )

        # We just link to the requesting users, no "change your preferences"
        self.assertEqual(
            [tag["href"] for tag in soup.find_all("a")],
            [f"/participants/{ana.pk}/", f"/participants/{bob.pk}/"],
        )

    def test_reciprocally_paired(self):
        """A successful pairing just warns users about what to expect."""
        bert = factories.ParticipantFactory.create(name="Bert B")
        ernie = factories.ParticipantFactory.create(name="Ernie E")

        factories.LotteryInfoFactory.create(paired_with=bert, participant=ernie)
        factories.LotteryInfoFactory.create(paired_with=ernie, participant=bert)

        soup = self._render(bert, user_viewing=True)
        self.assertEqual(
            [strip_whitespace(tag.text) for tag in soup.find_all("p")],
            [
                "Paired with Ernie E",
                "When lotteries run, either both of you will be placed on a trip or neither will.",
                "Change your pairing preferences",
            ],
        )


class CountAffiliationsTest(SimpleTestCase):
    def test_nothing_to_count(self) -> None:
        self.assertEqual(signup_tags.count_affiliations([]), "")

    def test_affiliations(self) -> None:
        participants = [
            # 3 MIT students
            factories.ParticipantFactory.build(affiliation="MU"),
            factories.ParticipantFactory.build(affiliation="MG"),
            factories.ParticipantFactory.build(affiliation="MG"),
            # 1 affiliate
            factories.ParticipantFactory.build(affiliation="MA"),
            # Others!
            factories.ParticipantFactory.build(affiliation="NU"),
            factories.ParticipantFactory.build(affiliation="NG"),
            factories.ParticipantFactory.build(affiliation="NG"),
            # MIT *alumni*
            factories.ParticipantFactory.build(affiliation="ML"),
            factories.ParticipantFactory.build(affiliation="ML"),
            # Legacy students, not specified
            factories.ParticipantFactory.build(affiliation="S"),
        ]
        self.assertEqual(
            signup_tags.count_affiliations(participants),
            (
                "3 MIT students, 1 MIT affiliate, 6 others "
                # We report *in order* of the three main groups:
                "(1 MIT undergrad, 2 MIT grad students, 1 MIT affiliate, 1 Non-MIT undergrad, 2 Non-MIT grad students, 2 MIT alumni, 1 Unspecified student)"
            ),
        )

    # TODO: We *should* have this behavior...
    # def test_affiliations_when_major_group_is_zero(self) -> None:
    #     participants = [
    #         factories.ParticipantFactory.build(affiliation="MA"),
    #         factories.ParticipantFactory.build(affiliation="NA"),
    #     ]
    #     self.assertEqual(
    #         signup_tags.count_affiliations(participants),
    #         (
    #             "0 MIT students, 1 MIT affiliate, 1 other "
    #             "(1 MIT affiliate, 1 Non-affiliate)"
    #         ),
    #     )
